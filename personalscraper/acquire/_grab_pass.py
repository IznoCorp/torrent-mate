"""The GRAB pass — claim, orchestrate the add, persist + emit (D6 split).

Extracted VERBATIM from ``acquire/service.py``: same cutoff gate, same claim,
same disposition routing, the same two-phase hash claim (D2 intent BEFORE the
add, ``mark_grabbed`` as confirmation), the same emit-after-persist contract and
the same fail-soft obligation write. Only the module boundary moved.

Mixed into :class:`~personalscraper.acquire.service.AcquisitionService`, so the
moved bodies keep resolving ``self._store`` / ``self._orchestrator`` /
``self._event_bus`` / ``self._config`` exactly as they did inline.
"""

from __future__ import annotations

import sqlite3
import time
from functools import partial
from typing import TYPE_CHECKING

from personalscraper.acquire._pass_gates import MOST_PROFILE_MOVES, PassGatesMixin
from personalscraper.acquire._search_record import SearchRecordMixin, set_aside_of
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_FAILED,
    CHOSEN_RELEASE_GONE,
    HOLD_REASONS,
    unhashable_token,
)
from personalscraper.acquire.events import GrabFailed, GrabSucceeded, SeedObligationRecorded
from personalscraper.acquire.grab_obligation import ObligationUnwritten, confirm, reserve, withdraw
from personalscraper.acquire.obligation_backfill import obligation_row
from personalscraper.acquire.orchestrator import GrabOutcome
from personalscraper.acquire.ratio_cost import GrabCost, RatioCost
from personalscraper.acquire.season import SeasonRecovery
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.cadence import Cadence
    from personalscraper.acquire.desired import QualityProfile
    from personalscraper.acquire.domain import SeedObligation, WantedItem, WantedStatus
    from personalscraper.acquire.orchestrator import GrabOrchestrator
    from personalscraper.acquire.service import _ItemOutcome
    from personalscraper.conf.models.api_config import TrackerEconomyConfig
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

log = get_logger("acquire.service")

#: The reason left on a request whose release was not added: its seeding obligation could not be written.
OBLIGATION_UNWRITTEN = "obligation_unwritten"


class GrabClaimLost(Exception):
    """The row this grab claimed is no longer its claim: another writer moved or removed it.

    Raised from the intent hook, so the orchestrator's contract holds (a raise there means the
    add never runs): no torrent is handed to the client for a row the claim no longer covers.
    """


class ProfileMoved(Exception):
    """The acquisition's profile changed since the grab read it: the release was chosen under the old one.

    Raised from the intent hook, just before the add, which then never runs.
    """


class GrabPassMixin(SearchRecordMixin, PassGatesMixin):
    """The grab pass: one available item in, one torrent added + recorded."""

    _store: AcquireStore
    _orchestrator: GrabOrchestrator
    _event_bus: EventBus
    _config: Config
    # F3 run-linkage: the grab command's pipeline_run.run_uid (set on the service at run()
    # entry from its CliRunRecorder). None outside a recorded grab run.
    _grab_run_uid: str | None

    def _process_item(
        self,
        item: WantedItem,
        now: int,
        *,
        cadence: Cadence,
        release: str | None = None,
        release_id: str | None = None,
    ) -> _ItemOutcome:
        """Claim, grab and persist the result for ONE queued item.

        Extracted so :meth:`run` can wrap each item in error isolation
        (DESIGN §6.2) without an over-broad try around the whole loop body.

        Before claiming, an episode of a season under recovery is absorbed into
        its season row and returns ``"absorbed"`` (SR3), then ONE gate runs
        (:meth:`_apply_cutoff_gate`): a season past the cadence cutoff falls back
        to its episodes → ``"abandoned"``, NO claim. There is deliberately NO
        cadence gate here (it belongs to the search pass) and NO attempts cap: no
        request is abandoned for its age or its attempts (operator, 2026-12-12).

        Args:
            item: The queued :class:`WantedItem` (``item.id`` is non-None — the
                SELECTs in :meth:`run` populate it).
            now: Unix epoch seconds (stamps the atomic claim; also the cutoff
                reference clock).
            cadence: Effective cadence policy for this item (resolved in
                :meth:`run` — series override over the global default); only its
                cutoff is consulted on this path.
            release: The release a person named (K3 P9c, DESIGN O-14), or ``None`` for the
                engine's own choice. Handed to :meth:`GrabOrchestrator.grab`; when it is no longer
                offered the outcome is ``"gone"``, the row records ``chosen_release_gone`` and keeps
                the status its recorded verdict claims — never a substitute.
            release_id: The handle of the very release picked, beside *release*, handed on likewise.

        Returns:
            A one-word outcome tag mapped onto a :class:`RunSummary` counter by
            :meth:`run`.

        Raises:
            sqlite3.OperationalError: On a DB lock (RETRYABLE — :meth:`run`
                isolates it and leaves the row for the stale-searching sweep).
            json.JSONDecodeError: On corrupt criteria/profile JSON (:meth:`run`
                isolates it and leaves the row queued).
        """
        assert item.id is not None  # ensured by the SELECTs in run()
        wanted_id = item.id

        # SR3 — a season asked after this episode's search concluded governs it
        # now: absorb the episode rather than grab it. Before the cutoff gate, so
        # a covered row is absorbed rather than abandoned on its own clock.
        if SeasonRecovery(self._store).absorb_if_covered(item, event_bus=self._event_bus, door="grab"):
            return "absorbed"

        # A release a person named is their own choice, whatever comes: it is taken.
        if release is None and self._comes_already(item, door="grab"):
            return "skipped"

        gate = self._apply_cutoff_gate(item, now, cadence=cadence)
        if gate != "proceed":
            return gate

        # Two claim paths, one per queue: an 'available' row is the grab pass's
        # own (claim_for_grab matches 'available'), while a stale 'searching'
        # row was just recovered to 'pending' by the gate and claims through
        # claim_for_search (which matches 'pending'). Using the wrong one would
        # silently no-op and skip every row of that queue.
        #
        # Both stamp a FRESH clock (never the pass-start `now`): `last_search_at`
        # is the staleness reference other runners read, so a long pass stamping
        # its start clock would make its own in-flight rows look stale.
        claim_now = int(time.time())
        if item.status in ("searching", "pending"):
            # 'pending': a row kept for a person's choice (``takes_a_pick``), which this pass was handed by name.
            won = self._store.wanted.claim_for_search(wanted_id, claim_now)
            if won and item.status == "pending":
                self._store.wanted.refund_search_attempt(wanted_id)  # a grab is no search pass
        else:
            won = self._store.wanted.claim_for_grab(wanted_id, claim_now)
        if not won:
            # Lost the atomic claim (concurrent winner) — skip, do NOT proceed.
            log.debug("acquire.service.claim_lost", wanted_id=wanted_id)
            return "skipped"

        # Re-fetch so the profile is resolved from the post-claim row.
        current = self._store.wanted.get(wanted_id)
        if current is None:
            return "skipped"

        # Hash-guard consultation (DESIGN §7 / §11(d)): if the row already
        # carries a persisted info-hash it was grabbed before (e.g. force-reset
        # to 'available' while retaining grabbed_hash, or re-listed by an
        # external producer). Short-circuit — NO re-grab, NO re-emit. The
        # primary defence is that the claim only matches an 'available' (or
        # recovered 'pending') row, so a 'grabbed' row is normally never
        # re-claimed; this consults the persisted hash as the belt-and-suspenders
        # guard.
        if current.status == "grabbed" or current.grabbed_hash is not None:
            log.info("acquire.service.already_grabbed_skipped", wanted_id=wanted_id)
            return "skipped"

        # reswitch #342 — exclude releases already grabbed-and-failed for this
        # item (dead swarm / broken payload), so a re-grab after an auto-reswitch
        # never re-picks the same dead release. Empty on the ordinary first grab.
        tried = frozenset(self._store.wanted.list_tried_hashes(wanted_id))
        # D2 — the orchestrator writes the chosen hash onto this still
        # 'searching' row through the hook, immediately before its ``add()``.
        # A crash in the add→``mark_grabbed`` window then leaves an INTENT the
        # reconciliation can replay against the client, not an orphan torrent.
        # ``release`` reaches the orchestrator only when a person named one: every other grab calls it as ever.
        grab = self._orchestrator.grab
        if release is not None:
            grab = partial(grab, release=release)
        if release_id is not None:
            grab = partial(grab, release_id=release_id)
        moves = 0
        while True:
            # The obligation this grab wrote before its add, announced once the torrent is in the client.
            owed: list[SeedObligation] = []
            # READ AGAIN JUST BEFORE THE ADD: a release the profile stopped accepting while it was fetched is not
            # added. The grab starts over under the new profile, which may take another, or say why it takes none.
            profile = self._resolve_profile(current)
            try:
                outcome = grab(
                    current,
                    profile,
                    on_intent=partial(self._reserve_under, current, profile, owed),
                    exclude_hashes=tried,
                )
            except ProfileMoved:
                moves += 1
                log.info("acquire.service.grab_profile_moved", wanted_id=wanted_id, moves=moves)
                if moves < MOST_PROFILE_MOVES:
                    continue
                # Nothing was reserved nor added: the row waits for the next pass as it was.
                back: WantedStatus = "available" if current.last_search_outcome == "available" else "pending"
                if self._hand_back(wanted_id, back) and release is not None:
                    # A person's pick is still unmet: the row is held for it, never left to the engine's own choice.
                    self._store.wanted.record_grab_failure(wanted_id, CHOSEN_RELEASE_FAILED, int(time.time()))
                return "retried"
            except GrabClaimLost:
                # Another writer owns the row (a season want absorbed it, or it was deleted): the add never ran,
                # and every status write below would be over the other writer's row.
                return "skipped"
            except ObligationUnwritten as exc:
                # Never a torrent that owes its seeding with nothing saying so: it was not added. An error, not a
                # warning: the health check pushes it. The row goes back as after any other failed grab, below.
                log.error("acquire.service.obligation_write_failed", wanted_id=wanted_id, exc_info=True)
                self._event_bus.emit(
                    GrabFailed(
                        media_ref=current.media_ref,
                        source_tracker=str(exc),
                        reason=OBLIGATION_UNWRITTEN,
                        code=OBLIGATION_UNWRITTEN,
                    )
                )
                outcome = GrabOutcome(disposition="retryable", reason=OBLIGATION_UNWRITTEN)
            break

        if outcome.disposition == "success":
            return self._persist_success(current, outcome, owed)
        # D2 (release half) — the grab did NOT hand a torrent to the client, so
        # the hash reserved before ``add()`` must go back. Done HERE, once, for
        # every non-success disposition and BEFORE any status write: the store
        # guard matches ``status='searching'``, which is what the row still
        # reads at this point and stops reading the moment a branch below calls
        # ``set_status``. Leaving the hash on strands the row — see
        # ``clear_grab_intent`` for the full list of actors it locks out.
        self._release_grab_intent(wanted_id)
        # What was written of a torrent the client refused goes with it. Not proven refused, it stays: the
        # obligation sweep ends it once the client is read twice without the torrent, or keeps it.
        if outcome.not_added:
            for obligation in owed:
                withdraw(self._store, obligation.info_hash)
        if outcome.reason == "hash_underivable" and outcome.chosen is not None:
            # No hash to exclude this release on: remembered by its tracker and id, so the next pass
            # takes the next ranked release instead of fetching the same payload again.
            self._store.wanted.append_tried_hash(
                wanted_id, unhashable_token(outcome.chosen.provider, outcome.chosen.tracker_id)
            )

        # §8 (rien en silence): a grab that FAILED leaves its reason ON the row
        # so the card can explain a frozen « À récupérer » — the operator
        # watched four identical fetch failures with zero on-screen trace.
        # ``not_found`` is deliberately excluded: it is the grab's own
        # re-search concluding « nothing takeable right now », a SEARCH verdict
        # the row already records. Calling that « récupération en échec » would
        # name the wrong thing.
        if outcome.disposition != "not_found":
            reason = outcome.reason or outcome.disposition
            if release is not None and outcome.disposition in ("retryable", "terminal") and reason not in HOLD_REASONS:
                # A person's pick that ended any other way (an outage, a dead swarm, an add failure, a refused
                # key) is still unmet: hold the row as for a gone release, the cause stays in the grab's own
                # log and event. A terminal grab no longer abandons the row, so it must be held here too. A
                # limit, a profile or a copy in place that refuses the release still offered keeps its OWN reason
                # on the row, which holds it as well: the screens say what refused the pick.
                log.warning("acquire.service.chosen_release_failed", wanted_id=wanted_id, reason=reason)
                reason = CHOSEN_RELEASE_FAILED
            self._store.wanted.record_grab_failure(wanted_id, reason, int(time.time()))

        if outcome.disposition == "terminal":
            # A terminal grab (broken tracker credential, already signalled by
            # the orchestrator's TrackerAuthFailed) does not drop the request:
            # only the operator does (2026-12-12). Verdict first, then the row
            # goes back to 'pending' to be searched again once the credential
            # is fixed (same write order as the search pass).
            self._store.wanted.record_search_outcome(wanted_id, outcome.reason or "terminal", None)
            return "retried" if self._hand_back(wanted_id, "pending") else "skipped"
        if outcome.disposition == "not_found":
            # The torrent vanished between the two passes: the grab's own
            # re-search concluded with nothing takeable. Revert honestly to
            # 'pending' with the new verdict (found=0 — this search DID
            # conclude) rather than adding something else or freezing the row on
            # « À récupérer ». Recorded as the search pass records its own conclusion: what refused the
            # releases, and those it left for a person's pick, which are the ones the picker then offers.
            searched = outcome.searched
            self._store.wanted.record_search_outcome(
                wanted_id,
                outcome.reason or "no_candidates",
                0,
                refusals=None
                if searched is None
                else self._refusals_with_alone(
                    current, profile, searched, until=current.enqueued_at + cadence.cutoff_s
                ),
            )
            # This re-search concluded (found = 0), so the stored candidates are stale as the search
            # pass would have cleared them: the release picker must never offer a set the grab found
            # empty. After the verdict, before the status (the #320 order).
            self._store_candidates(current, () if searched is None else searched.ranked)
            if not self._hand_back(wanted_id, "pending"):
                return "skipped"
            if release is not None:
                # Nothing is offered at all, so what a person named is gone: hold the row, its verdict stands.
                self._store.wanted.record_grab_failure(wanted_id, CHOSEN_RELEASE_GONE, int(time.time()))
                return "gone"
            self._due_if_profile_moved(current, profile)
            return "retried"
        # "retryable" — the grab's own search did NOT conclude (circuit, API
        # error, add failure). The SEARCH pass's verdict stands untouched:
        # overwriting it would replace a real conclusion with an outage.
        #
        # The status follows that verdict rather than being forced to
        # 'available'. Only a row whose recorded verdict IS 'available' goes
        # back to « À récupérer » — that is the state its own evidence claims.
        # A row that reached this pass WITHOUT that verdict (the stale
        # 'searching' sweep recovers rows whose last search never concluded, or
        # never ran at all) would otherwise be PROMOTED to 'available' by a
        # failed grab: the UI would announce a takeable item on the strength of
        # an outage, and the search pass — which only walks 'pending' — would
        # never re-verify it. Back to 'pending' is the honest place for it.
        if not self._hand_back(wanted_id, "available" if current.last_search_outcome == "available" else "pending"):
            return "skipped"
        self._due_if_profile_moved(current, profile)
        return "gone" if outcome.reason == CHOSEN_RELEASE_GONE else "retried"

    def _hand_back(self, wanted_id: int, status: WantedStatus) -> bool:
        """Put a claimed row back in the queue, only while it is still the claim's (row 986).

        The grab ran tracker and client I/O since the claim: a season want may have absorbed the
        row meanwhile, or a person abandoned it. An unguarded write would reopen a row another
        writer closed, and the next pass would grab for it.

        Args:
            wanted_id: Rowid of the claimed ``wanted`` row.
            status: The queue status the failed grab hands the row back in.

        Returns:
            Whether the row was written; ``False`` when it no longer reads ``searching``.
        """
        if self._store.wanted.set_status_from(wanted_id, status, expected="searching"):
            return True
        log.info("acquire.service.grab_hand_back_lost", wanted_id=wanted_id, status=status)
        return False

    def _reserve_under(
        self,
        item: WantedItem,
        profile: QualityProfile,
        owed: list[SeedObligation],
        info_hash: str,
        source_tracker: str,
    ) -> None:
        """Reserve the release about to be added, while the acquisition's profile is the one it was chosen under.

        The intent and the seeding obligation are one transaction: both are written, or the add does not run.

        Args:
            item: The claimed row (``item.id`` non-None).
            profile: The profile the grab read.
            owed: Given the obligation this call wrote; left as it is when one already stood for the hash.
            info_hash: Info-hash of the release about to be added.
            source_tracker: The tracker it is taken from.

        Raises:
            ProfileMoved: The profile changed since.
            GrabClaimLost: The store refuses the intent (:meth:`_record_grab_intent`).
            ObligationUnwritten: The seeding obligation could not be written.
        """
        assert item.id is not None  # claimed by id
        if self._resolve_profile(item) != profile:
            raise ProfileMoved(item.id)
        with self._store.transaction():
            self._record_grab_intent(item.id, info_hash)
            try:
                row = self._obligation_of(info_hash, source_tracker)
                written = reserve(self._store, row)
            except Exception as exc:
                raise ObligationUnwritten(source_tracker) from exc
        if written:
            owed.append(row)

    def _record_grab_intent(self, wanted_id: int, info_hash: str) -> None:
        """Reserve *info_hash* on the claimed row before the torrent is added (D2).

        Called by the orchestrator through its ``on_intent`` hook. A ``False``
        return from the store means the row is no longer a hash-less 'searching'
        row: a concurrent runner reserved or completed it, a season want absorbed
        it, or it was deleted. The claim is lost, so :class:`GrabClaimLost` is raised
        and the add does NOT run (the hook's contract): the torrent would be added
        for a row somebody else now owns. A store EXCEPTION (lock) does propagate
        likewise: the add must not run when nothing recorded the intent.

        Args:
            wanted_id: Rowid of the claimed ``wanted`` row.
            info_hash: Info-hash of the release about to be added.

        Raises:
            GrabClaimLost: When the store refuses the intent.
        """
        if not self._store.wanted.record_grab_intent(wanted_id, info_hash):
            log.warning(
                "acquire.service.grab_intent_not_reserved",
                wanted_id=wanted_id,
                info_hash=info_hash,
            )
            raise GrabClaimLost(wanted_id)

    def _release_grab_intent(self, wanted_id: int) -> None:
        """Give back the hash reserved for a grab that failed (D2).

        Fail-soft on the ``False`` return, which is not an anomaly here: the
        row legitimately carries no reservation when the chain failed BEFORE
        ``resolve_source`` (no candidate was ever chosen, so ``on_intent`` never
        fired). Only the release of an actual reservation is logged.

        A store EXCEPTION (lock) propagates to :meth:`run`'s per-item isolation,
        which leaves the row 'searching' for the stale sweep — the same
        treatment every other persistence failure on this path gets.

        Args:
            wanted_id: Rowid of the claimed ``wanted`` row.
        """
        if self._store.wanted.clear_grab_intent(wanted_id):
            log.info("acquire.service.grab_intent_released", wanted_id=wanted_id)

    def _persist_success(self, item: WantedItem, outcome: GrabOutcome, owed: list[SeedObligation]) -> _ItemOutcome:
        """Persist a successful grab then emit ``GrabSucceeded`` (emit-after-persist).

        DESIGN §15 / §11(d): the orchestrator does NOT emit ``GrabSucceeded`` —
        the service persists the info-hash via ``mark_grabbed`` FIRST, then emits
        the event. So a crash AFTER ``mark_grabbed`` cannot double-emit: the
        persisted hash is on the row, and every later pass short-circuits on it.
        Emit follows persistence.

        THE add() → mark_grabbed WINDOW (D2, closed): the hash is no longer
        first written here. ``_record_grab_intent`` reserves it on the still
        'searching' row BEFORE the orchestrator's ``add()``, and this method is
        the CONFIRMATION half of that two-phase claim. A crash in the window
        therefore leaves an intent row, and the reconciliation replays it:

        * torrent present in the client ⇒ ``confirm_grab_intent`` promotes the
          row to 'grabbed'; its seed obligation was written with the intent —
          no orphan, nothing unprotected from the deletion authority;
        * torrent absent ⇒ ``requeue_missing`` clears the hash, the obligation is withdrawn and the row is
          searchable again — the add never landed, so re-searching is honest.

        What the recovery is NOT is a fresh decision: it confirms the release
        already chosen rather than re-ranking today's trackers, so the window can
        no longer swap the release or add a second torrent for the same item.

        The ``'grabbed'`` verdict (with the re-search's takeable count) is
        recorded BEFORE ``mark_grabbed``: recording it after would open a window
        where the row reads 'grabbed' while its verdict still describes the
        previous search, and a lock on that second write would strand a grabbed
        row that no sweep re-visits (``list_stale_searching`` only sees
        'searching').

        Args:
            item: The claimed item (``item.id`` non-None).
            outcome: The success :class:`GrabOutcome` carrying the
                ``GrabSucceeded`` payload (``info_hash`` / ``category`` /
                ``tags``) and the ``found`` count of its re-search.
            owed: The obligation this grab wrote before the add, none when one already stood.

        Returns:
            The ``"grabbed"`` outcome tag; ``"skipped"`` when the row was no longer this grab's claim
            (the torrent's own records are written all the same).

        Raises:
            sqlite3.OperationalError: If a persist loses the DB lock — the emit
                is then skipped (no double-emit on the eventual re-grab).
        """
        assert item.id is not None  # caller fetched it by id
        info_hash = outcome.info_hash or ""
        if not info_hash:
            # A 'success' disposition with no hash is a contract violation upstream
            # (the orchestrator only reaches success after add() returns a hash).
            # Persist + emit with an empty hash rather than silently swallow it,
            # but log loudly so the anomaly is observable (m3).
            log.warning("acquire.service.success_without_hash", wanted_id=item.id)
        # Persist FIRST — if this raises (lock), the emit below is skipped and the
        # re-grab on the next run emits exactly once.
        # With what the grab's own search left aside: it is the one that chose, so a tracker that did not answer it
        # is said beside the release taken.
        self._store.wanted.record_search_outcome(
            item.id, "grabbed", outcome.found, refusals=set_aside_of(outcome.searched)
        )
        confirmed = self._store.wanted.mark_grabbed(item.id, info_hash)
        if info_hash:
            confirm(self._store, info_hash)
        if not confirmed:
            # The add succeeded but another writer owns the row now (a season want absorbed it during an add
            # that reserved no intent, or it was deleted): its status stands. The TORRENT is in the client
            # whoever owns the row, so everything that describes the torrent is still written below: its
            # provenance (the filing follows it by hash) and its seed obligation (never a torrent in the
            # client owing nothing). Nothing removes the torrent.
            log.warning("acquire.service.grab_confirm_superseded", wanted_id=item.id, info_hash=info_hash)
        # What the tracker stated of the release AT THE GRAB: the torrent's screen says its freeleech as a fact
        # of the grab, and the stored candidate held the search pass's reading, which a window closed or opened
        # since makes false. Best-effort like the records below: the torrent is added and the row committed.
        # Its ratio cost is fixed at the same instant, on the torrent's hash (migration 054). A torrent the
        # client already held downloaded nothing: no cost is added, and what its tracker states of it today is
        # no fact of the take that paid for it. When the client could not say, the cost is unknown.
        if info_hash and outcome.chosen is not None and outcome.already_held is not True:
            taken, taken_at = outcome.chosen, int(time.time())
            factor = None if outcome.already_held is None else taken.download_factor
            try:
                self._store.grab_costs.record(
                    GrabCost(info_hash, taken_at, taken.provider, RatioCost(taken.size.bytes, factor))
                )
                self._store.candidates.record_taken(
                    item.id,
                    info_hash,
                    freeleech=taken.freeleech,
                    download_factor=taken.download_factor,
                    read_at=taken_at,
                )
            except sqlite3.Error:
                log.warning(
                    "acquire.service.taken_reading_not_kept", wanted_id=item.id, info_hash=info_hash, exc_info=True
                )
        # Provenance seed (feature provenance / #30): record the grabbed identity so
        # the scrape can later resolve it DETERMINISTICALLY (via staging_path → hash →
        # this row → media_ref) instead of re-inferring it from the renamed folder.
        # This is the grab pass over FOLLOW-DRIVEN wanted items, so a manual/direct
        # grab never reaches here → no row (ACC-06). The write is best-effort (the
        # store swallows any error), so it never affects the grab persist/emit contract.
        if info_hash:
            self._store.provenance.upsert_grab(
                info_hash,
                followed_id=item.followed_id,
                media_ref=item.media_ref,
                kind=item.kind,
                grabbed_at=int(time.time()),
                # Identité AFFICHABLE (017) : sans elle, deux épisodes du même feuilleton
                # donnent deux cartes identiques dans « Parcours ».
                season=item.season,
                episode=item.episode,
                # F3: the grab command's OWN pipeline_run.run_uid (from its CliRunRecorder,
                # NOT the ContextVar — grab's correlation is a misaligned fresh uuid). None
                # when grab runs with no run row.
                run_uid=self._grab_run_uid,
                # 021 — the journey's displayable name during grab→ingest,
                # before any staging path exists (« Nom de release non
                # enregistré » was on screen for the whole download).
                release_name=(outcome.chosen.title if outcome.chosen is not None else None),
            )
        # The seeding obligation was written before the add (``_reserve_under``): the torrent is in the client
        # now, so it is said. An orchestrator that reserved nothing leaves it to be written here.
        for obligation in owed:
            self._announce_obligation(obligation)
        source_tracker = outcome.chosen.provider if outcome.chosen is not None else ""
        if info_hash and source_tracker and not owed:
            try:
                self._record_seed_obligation(info_hash, source_tracker)
            except Exception:  # the torrent is added: the sweep's back-fill writes the row
                log.error(
                    "acquire.service.obligation_write_failed", wanted_id=item.id, info_hash=info_hash, exc_info=True
                )
        self._event_bus.emit(
            GrabSucceeded(
                media_ref=item.media_ref,
                info_hash=info_hash,
                source_tracker=outcome.chosen.provider if outcome.chosen is not None else "",
                category=outcome.category,
                tags=outcome.tags,
            )
        )
        return "grabbed" if confirmed else "skipped"

    def _obligation_of(self, info_hash: str, source_tracker: str) -> SeedObligation:
        """Build what a grabbed torrent owes its tracker: a grab ALWAYS owes a row (row 1015).

        The row snapshots the floors AND the rule that meets them (``seed_rule``, migration 041), built by
        the one builder (:func:`~personalscraper.acquire.obligation_backfill.obligation_row`). A tracker that
        declares no ``economy`` block (or is no longer configured) still gets its row, with the rule
        ``unknown`` and floors 0: its rules are not written, and unknown is never free (operator ruling O-3
        B).

        Args:
            info_hash: The torrent's info-hash.
            source_tracker: Tracker name from the winning search result.

        Returns:
            The row, not yet written.
        """
        economy = self._economy_of(source_tracker)
        return obligation_row(info_hash, source_tracker, economy, added_at=int(time.time()), dispatched_path=None)

    def _record_seed_obligation(self, info_hash: str, source_tracker: str) -> None:
        """Record the obligation of a torrent already in the client, and say it.

        Nothing is written when an active obligation for this hash already exists (stale-recovery re-grabs
        are idempotent).

        Args:
            info_hash: The grabbed torrent's info-hash.
            source_tracker: Tracker name from the winning search result.
        """
        # One write transaction checks and inserts: the sweep's back-fill may list a torrent that
        # completes at once and record it between a read and a write here (row 873).
        row = self._obligation_of(info_hash, source_tracker)
        if self._store.seed.add_if_absent(row) is not None:
            self._announce_obligation(row)

    def _announce_obligation(self, row: SeedObligation) -> None:
        """Say an obligation just written, its torrent in the client.

        A tracker whose rules are not written gets one line that says so, with no duration.

        Args:
            row: The obligation.
        """
        self._event_bus.emit(
            SeedObligationRecorded(
                info_hash=row.info_hash,
                source_tracker=row.source_tracker,
                min_seed_time_s=row.min_seed_time_s,
                dispatched_path=None,
            )
        )
        if self._economy_of(row.source_tracker) is None:
            log.info("acquire.grab.obligation_rules_not_written", info_hash=row.info_hash, tracker=row.source_tracker)
            return
        log.info(
            "acquire.grab.obligation_recorded",
            info_hash=row.info_hash,
            tracker=row.source_tracker,
            min_seed_time_s=row.min_seed_time_s,
            min_ratio=row.min_ratio,
        )

    def _economy_of(self, source_tracker: str) -> TrackerEconomyConfig | None:
        """Return the economy a tracker declares.

        Args:
            source_tracker: The tracker's name.

        Returns:
            Its economy block; ``None`` when it declares none or is no longer configured.
        """
        provider = self._config.tracker.providers.get(source_tracker)
        return None if provider is None else getattr(provider, "economy", None)


__all__ = ["GrabPassMixin"]

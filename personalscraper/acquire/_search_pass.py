"""The SEARCH pass — gate, claim, search, persist the verdict (D6 split).

Extracted VERBATIM from ``acquire/service.py``: same gates, same claim, same
verdict persistence (verdict BEFORE status, the #320 order), same log events.
Only the module boundary moved.

The pass answers ONE question per item — « is this takeable? » — and writes what
it concluded. It never touches the torrent client: the grab pass
(``_grab_pass.py``) is what acts on an ``available`` verdict.

Mixed into :class:`~personalscraper.acquire.service.AcquisitionService`, so the
moved bodies keep resolving ``self._store`` / ``self._orchestrator`` /
``self._event_bus`` exactly as they did inline.
"""

from __future__ import annotations

import time
from datetime import date
from typing import TYPE_CHECKING, Literal

from personalscraper.acquire._pass_gates import MOST_PROFILE_MOVES, PassGatesMixin
from personalscraper.acquire._search_record import SearchRecordMixin, refusals_of, set_aside_of
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_GONE,
    HOLD_REASONS,
    OPEN_WANTED_STATUSES,
    WantedItem,
    is_unhashable_token,
)
from personalscraper.acquire.events import (
    SeasonAbsorbedEpisodes,
    SeasonEscalatedAfterEpisodeFailures,
    TrackerAuthFailed,
    WantedEnqueued,
)
from personalscraper.acquire.orchestrator import CAUSE_OF_OUTCOME, INCONCLUSIVE_OUTCOMES
from personalscraper.acquire.reconcile import season_ownership
from personalscraper.acquire.season import SeasonRecovery
from personalscraper.core.ownership import OwnershipUnknown, reason_of
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import release_key

if TYPE_CHECKING:
    from collections import Counter

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.cadence import Cadence
    from personalscraper.acquire.desired import QualityProfile
    from personalscraper.acquire.domain import WantedStatus
    from personalscraper.acquire.orchestrator import GrabOrchestrator, SearchVerdict, UnreadCause
    from personalscraper.acquire.service import _SearchItemOutcome
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.core.event_bus import EventBus

log = get_logger("acquire.service")

#: Status the service applies per named search outcome. MUST cover
#: ``orchestrator.SEARCH_OUTCOMES`` EXACTLY — the set-equality test fails when a
#: new outcome ships without a mapping, so a « forgotten exit path » cannot
#: silently reopen the founding defect (an item reading « En attente » because
#: nobody wrote down what the last search actually concluded).
#:
#: Every INCONCLUSIVE outcome maps to ``'pending'``: an outage is not knowledge,
#: so the item goes back in the queue rather than claiming a conclusion.
SEARCH_OUTCOME_STATUS: dict[str, str] = {
    "available": "available",
    "no_candidates": "pending",
    "no_matching_episode": "pending",
    "no_matching_season": "pending",
    "all_filtered": "pending",
    "trackers_unavailable": "pending",
    "trackers_degraded": "pending",
    "circuit_open": "pending",
    "search_api_error": "pending",
    "no_seeders": "pending",
    # A broken passkey is not the operator's decision to drop the request
    # (operator, 2026-12-12): the row stays queued, its verdict says why.
    "tracker_auth": "pending",
}

#: Outcomes whose attempt is REFUNDED — re-exported from the orchestrator rather
#: than restated, so the two can never drift into disagreeing about what « did
#: not conclude » means.
#:
#: ``claim_for_search`` increments ``attempts`` before the verdict is known, so a
#: search that never concluded would otherwise count. It must not: ``attempts``
#: is « recherches CONCLUES », the counter the starvation escalation reads, and a
#: week of tracker outages must never push an episode toward (or past) a
#: threshold it never actually earned.
_REFUNDED_OUTCOMES = INCONCLUSIVE_OUTCOMES

#: Concluded not_found verdicts that can arm the starvation escalation (D1).
#: All mean « the trackers answered and carried nothing TAKEABLE for THIS episode »:
#: no result, results of other episodes, or the episode in copies every one of which was
#: refused (its language, its size). The season pack is the answer to each: an English copy
#: of every episode on one tracker hid the French pack of another, never asked for.
_STARVATION_OUTCOMES: frozenset[str] = frozenset({"no_candidates", "no_matching_episode", "all_filtered"})

#: Concluded searches an episode must burn before it probes for a season pack.
#:
#: Two, not one: a single failure can still be an unlucky tracker moment, and one
#: extra season query per starved episode would be paid on every first miss. Two
#: is honest here because EVERY inconclusive search refunds its attempt (see
#: :data:`_REFUNDED_OUTCOMES`), so this counter is never inflated by an outage —
#: it really does mean « twice, the trackers answered and had nothing ».
_STARVATION_THRESHOLD = 2


#: The status of a season row whose request goes on episode by episode.
_SPLIT_SEASON = "fallback_episodes"


class SearchPassMixin(SearchRecordMixin, PassGatesMixin):
    """The search pass: one item in, one persisted verdict out."""

    _store: AcquireStore
    _orchestrator: GrabOrchestrator
    _event_bus: EventBus
    #: Per-pass latch: a search-time auth refusal has been signalled this pass.
    _auth_signalled: bool
    #: Per-pass count of the searches that did not conclude, by what stopped them.
    _unread_causes: Counter[UnreadCause]

    def _search_item(
        self,
        item: WantedItem,
        now: int,
        *,
        cadence: Cadence,
        season_probed: set[tuple[int, int]],
        at_once: bool = False,
        moves: int = 0,
    ) -> _SearchItemOutcome:
        """Gate, claim and search ONE queued item, persisting its verdict.

        Extracted so :meth:`run_search` can wrap each item in error isolation
        (DESIGN §6.2) without an over-broad try around the whole loop body.

        The torrent client is never referenced on this path — the orchestrator's
        :meth:`~personalscraper.acquire.orchestrator.GrabOrchestrator.search`
        runs the search→filter→rank chain and returns a pure verdict.

        Args:
            item: The queued :class:`WantedItem` (``item.id`` is non-None).
            now: Unix epoch seconds (stamps the atomic claim; also the cadence
                reference clock).
            cadence: Effective cadence policy for this item.
            season_probed: Per-PASS memo of ``(followed_id, season)`` pairs already
                probed for a season pack. Bounds the starvation escalation (D1) to
                ONE extra tracker query per season per pass — ten starved siblings
                must not produce ten identical season searches.
            at_once: The pass was asked for this item's follow: its cadence holds nothing back.
            moves: How many times this pass already started the row over because its profile moved.

        Returns:
            A one-word outcome tag mapped onto a :class:`SearchRunSummary`
            counter by :meth:`run_search`.

        Raises:
            sqlite3.OperationalError: On a DB lock (RETRYABLE — :meth:`run_search`
                isolates it and leaves the row for the stale-searching sweep).
            json.JSONDecodeError: On corrupt criteria/profile JSON
                (:meth:`run_search` isolates it and abandons the row).
        """
        assert item.id is not None  # ensured by the SELECTs in run_search()
        wanted_id = item.id

        # SR3 — an episode of a season under recovery is the season row's to
        # fetch: absorb it rather than search it. Before the gates, so a row the
        # cadence would hold back is absorbed now rather than at its next turn.
        if SeasonRecovery(self._store).absorb_if_covered(item, event_bus=self._event_bus, door="search"):
            return "absorbed"

        gate = self._apply_cadence_gates(item, now, cadence=cadence, at_once=at_once)
        if gate != "proceed":
            return gate

        # The claim stamps `last_search_at`, which is the STALENESS clock other
        # runners read — so it must be the time of the claim, not of the pass
        # start. A long pass stamping its start clock makes its own in-flight
        # rows read as stale to a concurrent sweep, which then reclaims them.
        # (The gates above deliberately keep `now`: cadence and cutoff want one
        # consistent snapshot for the whole pass.)
        won = self._store.wanted.claim_for_search(wanted_id, int(time.time()))
        if not won:
            # Lost the atomic claim (concurrent winner) — skip, do NOT proceed.
            log.debug("acquire.service.claim_lost", wanted_id=wanted_id)
            return "skipped"

        # Re-fetch so the profile is resolved from the post-claim row (mirrors
        # _process_item) and a row deleted between listing and claim is skipped.
        current = self._store.wanted.get(wanted_id)
        if current is None:
            return "skipped"

        profile = self._resolve_profile(current)
        # reswitch #342 (review M1) — exclude releases already grabbed-and-failed
        # for this item so a reswitched row does not count its known-dead release
        # as an « À récupérer » candidate (which would bounce it at 'available'
        # forever). Empty on the ordinary first search.
        tried = frozenset(self._store.wanted.list_tried_hashes(wanted_id))
        verdict = self._orchestrator.search(current, profile, exclude_hashes=tried)

        # Episode → season escalation (R2 and D1). ONE rule says whether this episode MAY escalate
        # (:meth:`_may_escalate`); only the proof that a covering pack exists differs by how the search
        # concluded, and it is asked only once the rule said yes.
        if self._may_escalate(current, verdict, now):
            proof = self._season_pack_proof(current, verdict, profile, season_probed)
            if proof is not None:
                # Verdict BEFORE status (the #320 order): an absorbed episode must still state WHY its own
                # search concluded (review F12). ``found`` is 0 — both outcomes are concluded not_found,
                # never an outage.
                self._store.wanted.record_search_outcome(wanted_id, verdict.outcome, 0, refusals=refusals_of(verdict))
                self._store_candidates(current, verdict.ranked)
                season_wid = self._enqueue_season_from_conversion(current, now)
                # ``None``: terminal season row (post-R6 fallback) — the conversion is refused and the
                # episode falls through to the ordinary verdict path, staying live.
                if season_wid is not None:
                    if proof == "probe":
                        assert current.season is not None  # _may_escalate
                        self._event_bus.emit(
                            SeasonEscalatedAfterEpisodeFailures(
                                season_wanted_id=season_wid,
                                media_ref=current.media_ref,
                                season=current.season,
                                trigger_outcome=verdict.outcome,
                                starved_episode_ids=(wanted_id,),
                            ),
                        )
                        log.info(
                            "acquire.service.starvation_escalated",
                            wanted_id=wanted_id,
                            season=current.season,
                            season_wanted_id=season_wid,
                            trigger=verdict.outcome,
                            attempts=current.attempts,
                        )
                    return "waiting"

        outcome = self._apply_search_verdict(current, verdict)
        if outcome in ("waiting", "unverified") and self._due_if_profile_moved(current, profile):
            # Its profile changed while it was searched: the verdict answered the old one. Searched again at once.
            again = self._store.wanted.get(wanted_id)
            if again is not None and moves + 1 < MOST_PROFILE_MOVES:
                return self._search_item(
                    again,
                    int(time.time()),
                    cadence=cadence,
                    season_probed=season_probed,
                    at_once=at_once,
                    moves=moves + 1,
                )
        return outcome

    def _may_escalate(self, item: WantedItem, verdict: SearchVerdict, now: int) -> bool:
        """Answer the ONE rule — may this episode escalate to its season? — that R2 and D1 both ask.

        Armed by evidence rather than by the calendar, so it deliberately bypasses the DETECT gates
        ``last_air >= 7 days`` and ``owned <= total/2`` (both blocked the real cases, the latter is
        anti-correlated with the need). It asks, in order, and every answer must be yes:

        1. the search concluded a MISS (:data:`_STARVATION_OUTCOMES`): the trackers answered and carried
           nothing takeable for this episode;
        2. it is the episode's second concluded search (:data:`_STARVATION_THRESHOLD`; ``item.attempts``
           is read after the claim, so it includes this one): a single miss can be an unlucky tracker
           moment, and ``attempts`` counts concluded searches only (inconclusive ones are refunded, a
           grab claim adds none);
        3. the season is fully aired (:meth:`_season_fully_aired`): a pack seen while the season runs is
           a pack in progress;
        4. the row is not HELD for a person's choice: the engine's season want never replaces it.

        Args:
            item: The claimed item, as re-read after the claim.
            verdict: What the search concluded for it.
            now: Unix epoch seconds (the reference day for « fully aired »).

        Returns:
            True when the episode may escalate; the proof that a pack exists is asked after.
        """
        if item.kind != "episode" or item.season is None:  # the second clause only narrows the type
            return False
        if verdict.outcome not in _STARVATION_OUTCOMES:
            return False
        if item.attempts < _STARVATION_THRESHOLD:
            return False
        if not self._season_fully_aired(item.followed_id, item.season, date.fromtimestamp(now)):
            return False
        return item.id not in self._store.wanted.ids_with_grab_reason(HOLD_REASONS)

    def _season_pack_proof(
        self,
        item: WantedItem,
        verdict: SearchVerdict,
        profile: QualityProfile,
        season_probed: set[tuple[int, int]],
    ) -> Literal["raw", "probe"] | None:
        """Prove that a covering season pack exists, for an episode the rule let escalate.

        Two proofs, the free one first. ``"raw"`` (R2): the episode search returned releases the episode
        filter dropped, and one of them is a whole-season pack (no tracker call). ``"probe"`` (D1): one
        season-scoped search per (follow, season) per pass concluded ``available`` (the memo keeps ten
        starved siblings from firing ten identical queries).

        A season that already ended once (:meth:`_season_ended`) is reopened by the probe alone: a pack
        seen by its name passed neither the filters nor what the season tried before, and reopening on it
        would open and split the same season for ever. No tracker is asked for a season nothing may reopen.

        Args:
            item: The episode that may escalate (``item.season`` is not None).
            verdict: Its concluded miss.
            profile: The effective quality profile (the probe applies it).
            season_probed: Per-pass memo of the (follow, season) pairs already probed.

        Returns:
            Which proof held, or ``None`` when no pack covers the season.
        """
        assert item.season is not None  # _may_escalate
        ended = self._season_ended(item)
        # Only a « no matching episode » verdict carries the results the filter dropped.
        if verdict.raw_results and not ended:
            from personalscraper.acquire._filters import release_year
            from personalscraper.acquire._query import show_year_of
            from personalscraper.acquire.orchestrator import filter_to_season, season_year_window

            # F4 — verify pack coverage against the aired-episode count; an empty cache yields None and the
            # filter rejects episode-marker releases conservatively. The same cache gives the season's year
            # window: a pack of another season must not spawn a season wanted (prod audit 2026-12-12).
            expected_count = len(self._aired_episodes_for_season(item.followed_id, item.season)) or None
            year_window = season_year_window(self._store.aired.list_for_followed(item.followed_id), item.season)
            # Series-identity guard: the raw results of an episode search can carry a WRONG show's season pack.
            titles = self._follow_titles(item.followed_id)
            packs = filter_to_season(
                list(verdict.raw_results),
                item.season,
                expected_count=expected_count,
                titles=titles,
                year_window=year_window,
            )
            # One of a show whose title carries its year proves nothing by a name that does not state it: the probe,
            # which knows the other shows of the title, tells.
            own_year = show_year_of(titles)
            if any(own_year is None or release_year(pack.title) == own_year for pack in packs):
                return "raw"
        key = (item.followed_id, item.season)
        if key in season_probed:
            return None
        season_probed.add(key)
        if ended and not self._may_reopen(item, ended):
            return None
        return "probe" if self._probe_season_pack(item, profile, self._tried_by(ended)) else None

    def _season_ended(self, item: WantedItem) -> tuple[WantedItem, ...]:
        """List the closed rows of an episode's season, when none of its rows is open.

        Args:
            item: The episode (``item.season`` is not None).

        Returns:
            The closed season rows, oldest first; empty when the season was never asked, or is being asked.
        """
        rows = [
            row
            for row in self._store.wanted.list_for_followed(item.followed_id, kind="season")
            if row.season == item.season
        ]
        return () if any(row.status in OPEN_WANTED_STATUSES for row in rows) else tuple(rows)

    def _tried_by(self, seasons: tuple[WantedItem, ...]) -> frozenset[str]:
        """Collect every pack some season rows took: those that failed, and the last one each held.

        The tried ones are read row by row: a follow's listing leaves them empty.

        Args:
            seasons: The rows, read from the store.

        Returns:
            Their info-hashes, lowercase.
        """
        tried = {one for row in seasons if row.id is not None for one in self._store.wanted.list_tried_hashes(row.id)}
        return frozenset(tried | {row.grabbed_hash.lower() for row in seasons if row.grabbed_hash is not None})

    def _may_reopen(self, item: WantedItem, ended: tuple[WantedItem, ...]) -> bool:
        """Say whether a season that ended may be asked whole again, should a pack be there.

        Only a season split into its episodes (``fallback_episodes``) may: its request goes on through them.
        One abandoned or acquired stays ended. The pack must bring back nothing the season has or is getting:

        - no person's answer is awaited on it: a pick of theirs that was not taken and may still be offered is
          theirs to make again (``HOLD_REASONS``). The mark of a pack GONE awaits nothing more: it says nothing
          of the pack found now, and the reopening clears it;
        - no episode of it is under way, and no pack of it is still being filed;
        - the library answers, and holds half of the aired episodes at most, the rule by which the detection
          asks a season whole (:meth:`~personalscraper.acquire.detect.DetectService._detect_seasons`).

        Args:
            item: The episode that may escalate.
            ended: Its season's closed rows (:meth:`_season_ended`), at least one.

        Returns:
            Whether a pack found now may reopen it.
        """
        refused = None
        if any(row.status != _SPLIT_SEASON for row in ended):
            refused = "ended"
        elif ended[-1].id in self._store.wanted.ids_with_grab_reason(HOLD_REASONS - {CHOSEN_RELEASE_GONE}):
            refused = "choice_awaited"
        elif any(
            row.season == item.season and row.grabbed_hash is not None and row.status in OPEN_WANTED_STATUSES
            for row in self._store.wanted.list_for_followed(item.followed_id, kind="episode")
        ):
            refused = "episode_under_way"
        elif any(self._pack_under_way(row) for row in ended):
            refused = "pack_under_way"
        elif not self._library_holds_half_at_most(ended[-1]):
            refused = "mostly_held"
        if refused is not None:
            log.info(
                "acquire.service.season_reopening_refused",
                followed_id=item.followed_id,
                season=item.season,
                reason=refused,
            )
        return refused is None

    def _pack_under_way(self, season: WantedItem) -> bool:
        """Tell whether the pack a closed season row took is known and not filed yet.

        Args:
            season: The season row.

        Returns:
            ``False`` when it took none, when it was filed, or when nothing is known of it (a v0 row).
        """
        journey = self._store.provenance.by_hash(season.grabbed_hash) if season.grabbed_hash is not None else None
        return journey is not None and journey.dispatched_at is None

    def _library_holds_half_at_most(self, season: WantedItem) -> bool:
        """Tell whether the library holds at most half of a season's aired episodes.

        Args:
            season: The season row.

        Returns:
            ``False`` when it holds more, and when it or the aired catalogue gives no answer: a blind library
            reopens nothing.
        """
        if self._ownership is None:
            return False
        try:
            held = season_ownership(self._store, self._ownership, season)
        except OwnershipUnknown as exc:
            log.warning("acquire.service.season_reopening_library_unread", wanted_id=season.id, reason=reason_of(exc))
            return False
        return held.missing is not None and held.aired - len(held.missing) <= held.aired / 2

    def _apply_search_verdict(self, item: WantedItem, verdict: SearchVerdict) -> _SearchItemOutcome:
        """Persist ONE :class:`SearchVerdict` — verdict first, then status.

        Write order is deliberate. Recording the verdict BEFORE the status
        transition means a crash in between leaves the row 'searching' with a
        fresh verdict: the stale sweep re-searches it and overwrites. The
        reverse order would leave a row displaying a NEW status alongside the
        PREVIOUS search's verdict — the exact « status says one thing, the
        evidence says another » incoherence this feature removes.

        ``found`` is normalised from the disposition rather than trusted
        verbatim, so an inconclusive path can never persist ``0``
        (panne ≠ absence) even if a future orchestrator path passes one.

        Args:
            item: The claimed item (``item.id`` non-None).
            verdict: The orchestrator's verdict for this item.

        Returns:
            The outcome tag for the :class:`SearchRunSummary` bucket.

        Raises:
            sqlite3.OperationalError: On a DB lock (isolated by
                :meth:`run_search`).
        """
        assert item.id is not None  # caller claimed it by id
        wanted_id = item.id

        status = SEARCH_OUTCOME_STATUS.get(verdict.outcome)
        if status is None:
            # Unreachable while the set-equality test holds; if it ever fires,
            # keep the item queued rather than inventing a conclusion.
            log.warning("acquire.service.unmapped_search_outcome", wanted_id=wanted_id, outcome=verdict.outcome)
            status = "pending"

        if verdict.disposition == "available":
            found = verdict.found
        elif verdict.disposition == "not_found":
            found = 0  # concluded: « I looked, nothing takeable yet »
        else:
            found = None  # NOT concluded (outage / circuit / dead swarm / auth)

        self._store.wanted.record_search_outcome(
            wanted_id,
            verdict.outcome,
            found,
            best=_chosen_summary(verdict.chosen),
            # A search that read releases says why it left those it left (row 857): one that concluded with
            # nothing takeable, a dead swarm, and one that kept a release while a filter refused others, so a
            # screen can say the size ceiling refused them, or that a tracker did not answer. An outage read nothing.
            refusals=set_aside_of(verdict)
            if verdict.disposition == "available"
            else refusals_of(verdict)
            if verdict.disposition == "not_found" or verdict.outcome == "no_seeders"
            else None,
        )
        # Right after the verdict, before the status (the #320 order): a crash in between
        # leaves a 'searching' row the stale sweep re-searches, never a status over old candidates.
        if found is not None:
            self._store_candidates(item, verdict.ranked)

        # Only over the claim: another writer may have closed the row during the tracker I/O (the
        # pipeline's reconciliation, a season ask absorbing it or abandoning a removed follow's rows),
        # and its status stands (V-5 of row 667).
        written: WantedStatus = "available" if status == "available" else "pending"
        if not self._store.wanted.set_status_from(wanted_id, written, expected="searching"):
            log.info("acquire.service.search_status_superseded", wanted_id=wanted_id, status=written)
            return "skipped"

        if status == "available":
            log.info("acquire.service.search_available", wanted_id=wanted_id, found=found)
            return "available"

        # A search that never concluded gives back the attempt claim_for_search
        # consumed BEFORE the verdict was known, so ``attempts`` keeps meaning
        # « searches that concluded » — the counter the starvation escalation reads.
        # After the status write, so a crash in between leaves the row queued with a
        # fresh verdict rather than a silently discounted one.
        if verdict.outcome in _REFUNDED_OUTCOMES:
            self._store.wanted.refund_search_attempt(wanted_id)

        # A broken key no longer abandons the row, so this is the operator's only
        # signal that the credential needs fixing — once per pass, not per row.
        if verdict.outcome == "tracker_auth" and not self._auth_signalled:
            self._auth_signalled = True
            log.warning("acquire.service.search_tracker_auth", wanted_id=wanted_id)
            self._event_bus.emit(TrackerAuthFailed(tracker="all", media_ref=item.media_ref))

        # not_found concluded « nothing yet » (waiting); everything else did not
        # conclude at all (unverified) — never merge the two.
        if verdict.disposition == "not_found":
            return "waiting"
        self._unread_causes[verdict.unread_cause or CAUSE_OF_OUTCOME.get(verdict.outcome, "failed")] += 1
        return "unverified"

    # ------------------------------------------------------------------
    # R2: Episode→Season Conversion
    # ------------------------------------------------------------------

    def _enqueue_season_from_conversion(self, episode_item: WantedItem, now: int) -> int | None:
        """Enqueue/reuse a season wanted for the episode's season (R2 and D1).

        Called from :meth:`_search_item` on both season-escalation paths: the R2
        conversion (a ``no_matching_episode`` verdict revealed a pack in the raw
        results) and the D1 starvation escalation (repeated concluded failures plus
        a positive season probe). Both have ALREADY established that a covering pack
        exists, so this method only owns the enqueue + absorption; it does not
        re-examine candidates. Absorption is idempotent — if an OPEN season wanted
        already exists, only absorption runs.

        The dedup consults the LIVE season row FIRST (counter-review F-A):
        the status-agnostic ``find()`` returns the OLDEST row, so a stale
        terminal season row would otherwise mask a NEWER live one (e.g.
        re-minted by the manual web re-grab, review F5) and starve it of
        absorption. A live row always wins and absorption proceeds onto it.

        Only when NO live row exists does a TERMINAL season row count. One split into its
        episodes (``fallback_episodes``) is REOPENED, its clock started again: the caller has
        just found a pack it never tried (:meth:`_season_pack_proof`), where the episodes used
        to go on alone for ever beside it. No ping-pong: it is open for a whole cadence window
        again, and the pack it took before is remembered. An ``abandoned`` or ``done`` row
        refuses the conversion entirely (review F1): absorbing live episodes onto a dead
        season row would empty the queue permanently.

        The season wanted is enqueued as ``pending`` (not advanced to available
        in this tick) so the next pass evaluates it cleanly.

        Args:
            episode_item: The episode wanted whose search zeroed on
                ``filter_to_episode``.
            now: Unix epoch seconds (stamps ``enqueued_at``).

        Returns:
            The season ``wanted`` rowid when the conversion ran (season
            enqueued/reused and absorption attempted); ``None`` when it was refused
            because the existing season row is terminal — the caller then applies
            the ordinary search verdict so the episode stays live.
        """
        assert episode_item.season is not None
        fid = episode_item.followed_id
        season_num = episode_item.season

        # A season holding an episode a person stopped waiting for is never asked whole (its pack would
        # bring that episode back), and no row of it is absorbed onto a season row no pass would claim.
        if self._store.set_aside.holds(fid, season_num, None):
            log.info("acquire.service.season_conversion_skipped_set_aside", followed_id=fid, season=season_num)
            return None

        # Dedup: one season wanted per follow+season. Consult the LIVE row
        # FIRST (counter-review F-A) — the status-agnostic find() returns the
        # OLDEST row, so an old terminal season row (post-R6 fallback) would
        # mask a newer live one (manual web re-grab, review F5) and the
        # conversion would refuse absorption the live row is entitled to.
        existing = self._store.wanted.find(
            followed_id=fid,
            kind="season",
            season=season_num,
            episode=None,
            statuses=tuple(sorted(OPEN_WANTED_STATUSES)),
        )
        ended = self._season_ended(episode_item) if existing is None else ()
        if ended:
            terminal = ended[-1]
            assert terminal.id is not None  # read from the store
            if all(row.status == _SPLIT_SEASON for row in ended) and self._store.wanted.reopen_season(
                terminal.id, self._tried_by(ended), now
            ):
                existing = self._store.wanted.get(terminal.id)
                log.info(
                    "acquire.service.season_reopened",
                    wanted_id=episode_item.id,
                    season=season_num,
                    season_wanted_id=terminal.id,
                )
            else:
                # Abandoned, acquired, or taken by another pass meanwhile: never
                # absorb live episodes onto a dead row, never re-mint the season.
                log.info(
                    "acquire.service.season_conversion_skipped_terminal",
                    wanted_id=terminal.id,
                    status=terminal.status,
                    season=season_num,
                )
                return None
        season_wid = existing.id if existing is not None else None

        if season_wid is None:
            season_wid = self._store.wanted.add(
                WantedItem(
                    media_ref=episode_item.media_ref,
                    kind="season",
                    status="pending",
                    enqueued_at=now,
                    followed_id=fid,
                    season=season_num,
                    episode=None,
                    trigger="automatic",
                ),
            )
            self._event_bus.emit(
                WantedEnqueued(
                    media_ref=episode_item.media_ref,
                    kind="season",
                    season=season_num,
                    episode=None,
                    trigger="automatic",
                ),
            )
            log.info(
                "acquire.service.season_conversion_enqueued",
                wanted_id=episode_item.id,
                season=season_num,
                season_wanted_id=season_wid,
            )

        # Absorb the triggering episode + its live siblings. The statuses
        # filter targets the LIVE row directly: after an R6 fallback an older
        # 'absorbed' row shares the coordinates of the freshly re-enqueued one,
        # and the status-agnostic find would return that dead shadow (review F1).
        # A sibling already holding a torrent (grabbed, or live with a hash) is
        # not absorbed: it runs to its end and only receives the season pointer
        # (SR2 under Q9).
        live_episode_ids: list[int] = []
        pointed_ids: list[int] = []
        for ep_num in self._aired_episodes_for_season(fid, season_num):
            ep_wanted = self._store.wanted.find(
                followed_id=fid,
                kind="episode",
                season=season_num,
                episode=ep_num,
                statuses=("pending", "searching", "available"),
            )
            if ep_wanted is not None and ep_wanted.id is not None:
                if ep_wanted.grabbed_hash is None:
                    live_episode_ids.append(ep_wanted.id)
                else:
                    pointed_ids.append(ep_wanted.id)
                continue
            grabbed = self._store.wanted.find(
                followed_id=fid,
                kind="episode",
                season=season_num,
                episode=ep_num,
                statuses=("grabbed",),
            )
            if grabbed is not None and grabbed.id is not None:
                pointed_ids.append(grabbed.id)

        # Always absorb the TRIGGERING episode: it is live by construction (it
        # was just claimed to 'searching'), but an empty aired-episode cache
        # leaves the loop above blind to it — without this it would bounce
        # back through conversion forever with a stale verdict (review F12).
        if episode_item.id is not None and episode_item.id not in live_episode_ids:
            live_episode_ids.append(episode_item.id)

        if pointed_ids:
            self._store.wanted.absorb_episodes(season_wid, tuple(pointed_ids))
            log.info(
                "acquire.service.season_conversion_pointed_grabbed",
                season_wanted_id=season_wid,
                pointed_count=len(pointed_ids),
            )
        # The event names what the STORE absorbed: a sibling held for a person's choice is left live by it.
        absorbed_ids = self._store.wanted.absorb_episodes(season_wid, tuple(live_episode_ids))
        if absorbed_ids:
            self._event_bus.emit(
                SeasonAbsorbedEpisodes(
                    season_wanted_id=season_wid,
                    media_ref=episode_item.media_ref,
                    season=season_num,
                    absorbed_ids=absorbed_ids,
                ),
            )
            log.info(
                "acquire.service.season_conversion_absorbed",
                episode_count=len(absorbed_ids),
            )

        return season_wid

    def _follow_titles(self, followed_id: int) -> list[str | None]:
        """Resolve a follow's known titles (display + original) for the season identity guard.

        Args:
            followed_id: FK to the ``followed_series`` row.

        Returns:
            ``[title, original_title]`` of the follow row, or ``[None, None]``
            when the row is absent — an all-empty sequence leaves the guard
            inactive (an unknown wanted identity must not drop every pack).
        """
        row = self._store.follow.get(followed_id)
        if row is None:
            return [None, None]
        return [row.title, row.original_title]

    def _season_fully_aired(self, followed_id: int, season: int, today: date) -> bool:
        """Return True when every catalogued episode of the season has aired.

        A season with a future episode cannot be covered by a complete pack, so
        probing for one would be wasted and could grab a partial release. Mirrors
        DETECT gate (a), deliberately WITHOUT its calendar quarantine (b) and
        ownership gate (c): this path is armed by proven search failure, and those
        two gates are exactly what blocked the four real cases.

        An empty catalog answers False — unknown coverage is never treated as
        complete, the same conservative reading ``filter_to_season`` applies.

        ``AiredEpisodeRow.air_date`` is a plain ``str`` from an ADVISORY cache
        table, so an unparseable value is possible and must NOT escape: this runs
        inside the per-item search loop, whose isolation only catches
        ``sqlite3.OperationalError`` and ``json.JSONDecodeError``. A ``ValueError``
        here would abort the entire pass and leave every remaining item
        unsearched — one malformed row silencing the whole queue. It is therefore
        read fail-closed, as « coverage unknown » (no probe, no escalation), which
        is the same answer an empty catalog gives.

        Args:
            followed_id: FK to the ``followed_series`` row.
            season: Season number to test.
            today: Reference date (injected — no hidden clock).

        Returns:
            True iff the catalog lists at least one episode for the season, every
            air date parses, and none of them airs after *today*.
        """
        rows = [r for r in self._store.aired.list_for_followed(followed_id) if r.season == season]
        if not rows:
            return False
        if season in self._store.aired.undated_seasons(followed_id):
            # The provider lists an episode of the season with no date (row 706): on a break, not over.
            return False
        for row in rows:
            try:
                aired_on = date.fromisoformat(str(row.air_date))
            except ValueError:
                log.warning(
                    "acquire.service.unparseable_air_date",
                    followed_id=followed_id,
                    season=season,
                    episode=row.episode,
                    air_date=str(row.air_date),
                )
                return False
            if aired_on > today:
                return False
        return True

    def _probe_season_pack(
        self, episode_item: WantedItem, profile: QualityProfile, tried: frozenset[str] = frozenset()
    ) -> bool:
        """Ask the trackers whether a COVERING season pack exists for this season.

        Runs ONE season-scoped search through the ordinary orchestrator path, using
        a transient (never persisted) season-shaped item so the query builder, the
        aired-count resolver and ``filter_to_season`` all behave exactly as they
        would for a real season row. Nothing is written and nothing is grabbed — the
        verdict only decides whether enqueuing a season row is worthwhile.

        Args:
            episode_item: The starved episode row (supplies media_ref, followed_id,
                season and the enqueue clock).
            profile: The effective quality profile for the search.
            tried: The packs the season already took: none of them is a proof.

        Returns:
            True iff the season search concluded ``available`` — at least one pack
            survived coverage verification, hard filters and ranking — with a pack
            that is surely none of *tried* (:meth:`_surely_untried`).
        """
        probe = WantedItem(
            media_ref=episode_item.media_ref,
            kind="season",
            status="pending",
            enqueued_at=episode_item.enqueued_at,
            followed_id=episode_item.followed_id,
            season=episode_item.season,
            episode=None,
        )
        verdict = self._orchestrator.search(probe, profile, exclude_hashes=tried)
        if verdict.outcome != "available":
            return False
        return not tried or self._surely_untried([one for one, _score in verdict.ranked], tried)

    def _surely_untried(self, offered: list[TrackerResult], tried: frozenset[str]) -> bool:
        """Tell whether one of the packs offered is surely none of those a season already took.

        The search left out the ones it knows by their hash, or by their tracker's own id. A tracker that
        publishes no hash (digitalcore) offers the pack taken there as a new one, which the grab refuses once it
        reads its payload: such a pack is told by the release name its journey kept, on any tracker. When a pack
        taken has no name left, one with no hash proves nothing.

        Args:
            offered: The packs the search kept.
            tried: What the season took: info-hashes, and the tokens of the packs that have none.

        Returns:
            Whether a new pack is there.
        """
        if any(one.info_hash for one in offered):
            return True
        names: set[str] = set()
        for one in tried:
            if is_unhashable_token(one):
                continue
            journey = self._store.provenance.by_hash(one)
            if journey is None or not journey.release_name:
                return False
            names.add(release_key(journey.release_name))
        return any(release_key(one.title) not in names for one in offered)


def _chosen_summary(chosen: TrackerResult | None) -> dict[str, object] | None:
    """Snapshot the top-ranked candidate for the web layer (addition A).

    Returns:
        The display facts of the chosen release, or ``None`` when the search
        chose nothing — the store then CLEARS the persisted summary so it
        always describes the last pass.
    """
    if chosen is None:
        return None
    return {
        "title": chosen.title,
        "resolution": chosen.resolution,
        "source": chosen.source,
        "codec": chosen.codec,
        "language": chosen.language,
        "seeders": chosen.seeders,
    }

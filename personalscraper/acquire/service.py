"""Acquisition service — search pass + batch grab loop + atomic-claim state machine.

Two passes over the wanted queue (acq-states phase 2 splits what used to be one
atomic operation — see :mod:`personalscraper.acquire.orchestrator`):

- :meth:`AcquisitionService.run_search` — the SEARCH pass. Claims each item,
  asks the orchestrator for a :class:`~personalscraper.acquire.orchestrator.SearchVerdict`
  and persists it (status + ``last_search_outcome`` + ``last_search_found``).
  It **never touches the torrent client**, and it carries the cadence gates:
  cadence is what spaces the re-verification of an unavailable episode.
  ``found`` is a count only where the search concluded — an outage persists
  ``NULL``, never ``0`` (panne ≠ absence).
- :meth:`AcquisitionService.run` — the GRAB pass, described below.

:meth:`AcquisitionService.run` iterates ``list_available`` +
``list_stale_searching`` — **never** ``list_pending``. It consumes only the
items a search already concluded takeable; bounding it there is what keeps the
operator's « always re-search at grab time » choice cheap (a handful of
known-available items instead of the whole backlog — NE-DOIT-PAS-8). It claims
each item atomically (``BEGIN IMMEDIATE`` UPDATE — the single serialisation
point) via :meth:`WantedSubStore.claim_for_grab` for an 'available' row, or via
:meth:`WantedSubStore.claim_for_search` for a stale 'searching' row the sweep
recovered to 'pending'. It then resolves the effective
:class:`~personalscraper.acquire.desired.QualityProfile`, delegates to
:meth:`GrabOrchestrator.grab`, and maps the returned :class:`GrabOutcome`
disposition onto a wanted status:

- ``"success"``   → the ``'grabbed'`` verdict then
  :meth:`WantedSubStore.mark_grabbed` (persists status + the info-hash for the
  idempotence guard), THEN emit ``GrabSucceeded`` (emit-after-persist —
  DESIGN §15 / §11(d): a ``mark_grabbed`` crash means NO emit happened, so the
  stale-recovery re-grab emits exactly once).
- ``"not_found"`` → verdict ``(reason, 0)`` + back to ``'pending'``: the honest
  revert when the torrent vanished between the two passes — never an
  add-anyway, never a row frozen on « À récupérer ».
- ``"retryable"`` → the verdict is left UNTOUCHED (the grab's own re-search did
  not conclude) and the status FOLLOWS it: back to ``'available'`` when the
  recorded verdict is ``available``, otherwise back to ``'pending'``. A row
  whose last search never concluded must not be promoted to « À récupérer » by
  a failed grab — status and verdict stay in sync either way.
- ``"terminal"``  → ``'pending'`` + verdict ``(reason, NULL)`` (a broken
  credential; only the operator drops a request, 2026-12-12).

The grab pass carries NO cadence gate — cadence spaces the re-verification of
an UNAVAILABLE episode, which is the search pass's job; an already-available
item is taken at the next tick regardless of its tier. Its cutoff gate only
falls a season pack back to its episodes: no request is abandoned for its age
or its attempts (operator, 2026-12-12).

The orchestrator emits the FAILURE events (``GrabFailed`` / ``TrackerAuthFailed``)
itself; ``GrabSucceeded`` is emitted by the SERVICE after ``mark_grabbed``
persists (DESIGN §15 / §11(d)). The service owns the status transitions and the
success emit. Per-item store/decode failures are isolated (DESIGN §6.2) so ONE
bad row never aborts the batch — a DB lock leaves the row for the
stale-searching sweep; corrupt criteria JSON leaves just that row queued, logged.

``GrabCore`` is a frozen sub-handle (service + orchestrator) attached to
``AcquireContext`` via ONE new field; it is constructed inside
``_factory.build_acquire_context`` (the only frame holding registry +
``config.ranking`` + ``torrent_client`` + ``event_bus`` + store together).

Invariant: a release is handed to the client only once its seeding obligation is written, in the
transaction that writes the intent (:mod:`personalscraper.acquire.grab_obligation`); one that cannot be
written stops the grab.

Import direction: ``acquire/`` imports ``api/`` / ``core/`` / ``conf/`` /
``events/`` downward only — never the triage packages (layering guard).
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from typing import TYPE_CHECKING, Literal

from personalscraper.acquire._grab_pass import GrabPassMixin
from personalscraper.acquire._pass_gates import _STALE_THRESHOLD_S, resolve_effective_profile
from personalscraper.acquire._search_pass import SEARCH_OUTCOME_STATUS, SearchPassMixin, search_part
from personalscraper.acquire._season_fallback import fall_back_to_episodes
from personalscraper.acquire.cadence import Cadence
from personalscraper.acquire.desired import (
    cadence_from_config,
    cadence_from_json,
    effective_cadence,
)
from personalscraper.acquire.domain import CHOSEN_RELEASE_FAILED, HOLD_REASONS, takes_a_pick
from personalscraper.acquire.events import AcquisitionChanged
from personalscraper.acquire.film_release import SEARCH_LEAD_DAYS, followed_film_can_exist
from personalscraper.acquire.season import SeasonRecovery
from personalscraper.acquire.stored_criteria import left_in_queue
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.arriving import ReadsArriving
    from personalscraper.acquire.domain import FollowedSeries, WantedItem
    from personalscraper.acquire.orchestrator import GrabOrchestrator, UnreadCause
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.ownership import OwnershipChecker

log = get_logger("acquire.service")

#: The statuses of a wanted row still waiting for a release: a person's pick unmet on one holds it.
_WAITING_STATUSES = ("pending", "searching")

# Per-item outcome tag (maps onto a RunSummary counter in run()).
_ItemOutcome = Literal["grabbed", "retried", "abandoned", "absorbed", "skipped", "gone"]

# Per-item outcome tag of the SEARCH pass (maps onto a SearchRunSummary counter).
_SearchItemOutcome = Literal["available", "waiting", "unverified", "abandoned", "absorbed", "skipped"]

# Verdict of the pre-claim gates. The cutoff gate
# (:meth:`AcquisitionService._apply_cutoff_gate`) is shared by both passes; the
# cadence gate on top of it (:meth:`AcquisitionService._apply_cadence_gates`)
# belongs to the search pass alone.
_GateVerdict = Literal["proceed", "abandoned", "skipped"]


@dataclass(frozen=True, kw_only=True)
class RunSummary:
    """Counts for one :meth:`AcquisitionService.run` call.

    Attributes:
        grabbed: Items successfully grabbed (orchestrator ``success``).
        retried: Items left queued for another attempt — ``retryable`` (kept
            'available', verdict untouched) or ``not_found`` (reverted to
            'pending' with the new verdict). Both mean « not taken this pass,
            still wanted ».
        abandoned: Season rows past the cadence cutoff that fell back to their
            episodes (no request is abandoned otherwise, operator 2026-12-12).
        absorbed: Episode items absorbed into the open season wanted covering
            their season instead of being grabbed (SR3) — status ``'absorbed'``.
        skipped: Items not grabbed without a status change — the atomic claim was
            lost to a concurrent process, the row was already grabbed (hash-guard
            short-circuit), or a DB lock left it for the stale-searching sweep
            (DESIGN §6.2).
        release_gone: Items whose NAMED release (K3 P9c, DESIGN O-14) was no longer offered at
            grab time: nothing was added and ``chosen_release_gone`` is on the row. Always 0 when no
            release was named.
        refused_category: The torrent category that refusal is about; ``None`` when the pass ran.
        refused: Why the whole pass did not run: its torrent scope's category is not fit to receive adds
            (``category_missing``, ``category_save_path``) or the client could not be read
            (``category_check_failed``). ``None`` when the pass ran. Every count is then 0, and a zero
            count with a reason is no « nothing to grab ».
    """

    grabbed: int = 0
    retried: int = 0
    abandoned: int = 0
    skipped: int = 0
    absorbed: int = 0
    release_gone: int = 0
    refused: str | None = None
    refused_category: str | None = None


@dataclass(frozen=True)
class SearchRunSummary:
    """Counts for one :meth:`AcquisitionService.run_search` call.

    The buckets keep « nothing is takeable » and « I could not tell » apart —
    the whole point of the search pass. Collapsing them would reintroduce the
    lie the feature removes (panne ≠ absence).

    Attributes:
        available: Items the search concluded takeable → status ``'available'``
            (the grab pass's queue).
        waiting: Items the search concluded on with nothing takeable YET → stay
            ``'pending'`` with a ``found=0`` verdict recorded.
        waiting_tried: Those of them that found nothing but releases already tried, which are not taken again.
        waiting_removed: Those of them that found nothing but releases somebody removed, which are not either.
        unverified: Items whose search did NOT conclude (outage / open circuit /
            dead swarm) → stay ``'pending'`` with ``found=NULL``. Never counted
            as waiting: we do not know that there is nothing.
        unverified_causes: How many of those each cause stopped (``UnreadCause``); a cause that stopped none is absent.
        abandoned: Season rows past the cadence cutoff that fell back to their
            episodes (no request is abandoned otherwise, operator 2026-12-12).
        absorbed: Episode items absorbed into the open season wanted covering
            their season instead of being searched (SR3) — status ``'absorbed'``.
        skipped: Items not searched without a status change — cadence-gated, the
            atomic claim lost to a concurrent process, or a DB lock left the row
            for the stale-searching sweep.
    """

    available: int = 0
    waiting: int = 0
    waiting_tried: int = 0
    waiting_removed: int = 0
    unverified: int = 0
    unverified_causes: Mapping[UnreadCause, int] = field(default_factory=dict)
    abandoned: int = 0
    skipped: int = 0
    absorbed: int = 0


@dataclass(frozen=True, kw_only=True)
class GrabCore:
    """Single sub-handle bundling the grab orchestrator + service.

    Attached as ``AcquireContext.grab`` (ONE new field). Built inside
    ``_factory.build_acquire_context`` — the only frame holding registry +
    ``config.ranking`` + ``torrent_client`` + ``event_bus`` + store together
    (transports via ``TrackerRegistry.transports()``).

    ``GrabCore is None`` when ``torrent_client is None`` (read-only / dry-run
    commands can still search+filter+rank via the registry, but cannot add).
    Owns no closeable resource of its own — the bus is borrowed and the store /
    registry lifecycles are owned by ``AcquireContext``.

    Attributes:
        service: Batch acquisition loop (atomic-claim state machine).
        orchestrator: Single-item grab chain (also reachable for CLI ``--dry-run``).
    """

    service: AcquisitionService
    orchestrator: GrabOrchestrator


@dataclass(frozen=True, kw_only=True)
class _PassQueue:
    """One pass's queue, with the follow map the pass reads its cadences from.

    Built by :meth:`AcquisitionService._build_queue`, which loads the map first because the
    pause gate needs it (DESIGN § 2.4): the callers never load it themselves.

    Attributes:
        items: The takeable rows, pause-gated, scoped and capped, in pass order.
        follow_map: ``followed_id → FollowedSeries`` for the rows the gate considered.
        paused: How many rows the pause gate dropped; the pass counts them ``skipped``.
    """

    items: list[WantedItem]
    follow_map: dict[int, FollowedSeries]
    paused: int


@dataclass(frozen=True)
class GrabPreview:
    """What a grab would do with its queue (:meth:`AcquisitionService.preview`).

    Attributes:
        asked: The rows it would ask the trackers for, and take a release of.
        absorbed: The episodes the open request of their season would absorb.
        falling_back: The seasons it would send back to their episodes.
    """

    asked: tuple[WantedItem, ...]
    absorbed: tuple[WantedItem, ...]
    falling_back: tuple[WantedItem, ...]


def _each(
    queue: list[WantedItem], on_item: Callable[[], None] | None, behind: Callable[[WantedItem], None] | None = None
) -> Iterator[WantedItem]:
    """Yield a pass's items one by one, and say when each is behind.

    Args:
        queue: The items.
        on_item: Called once the pass is done with an item, before the next; ``None`` tells nobody.
        behind: Called with that item just before, what the pass itself does of it.

    Yields:
        The items, in order.
    """
    for item in queue:
        yield item
        if behind is not None:
            behind(item)
        if on_item is not None:
            on_item()


class AcquisitionService(SearchPassMixin, GrabPassMixin):
    """Search pass + batch grab loop over the wanted queue (RP5b).

    The facade owns the RUN loops (queue building, per-item error isolation,
    summaries) and inherits the per-item work from the two pass mixins —
    :class:`~personalscraper.acquire._search_pass.SearchPassMixin` and
    :class:`~personalscraper.acquire._grab_pass.GrabPassMixin`, which share the
    pre-claim gates of
    :class:`~personalscraper.acquire._pass_gates.PassGatesMixin` (D6 split). The
    public surface is unchanged: constructor, :meth:`run`, :meth:`run_search`,
    the two summaries and ``SEARCH_OUTCOME_STATUS`` all still live here.

    Attributes:
        _store: Acquire store (queue reads + ``wanted`` status writes only).
        _orchestrator: Single-item search + grab chains.
        _event_bus: Bus for the ``WantedAbandoned`` events the orchestrator
            cannot emit (it never sees the queue, so it knows nothing of the
            cadence cutoff or of a terminal search verdict). Required, per the
            project's no-optional-event_bus contract (fire-and-forget).
        _config: Typed JSON5 configuration; ``config.acquire.cadence`` is the
            global cadence policy resolved once per pass.
    """

    def __init__(
        self,
        *,
        store: AcquireStore,
        orchestrator: GrabOrchestrator,
        event_bus: EventBus,
        config: Config,
        ownership: OwnershipChecker | None = None,
        on_its_way: ReadsArriving | None = None,
    ) -> None:
        """Initialise the service with injected narrow deps (NOT AppContext).

        Args:
            store: Acquire store.
            orchestrator: Single-item grab chain.
            event_bus: In-process event bus for emitting the attempts-cap
                ``WantedAbandoned`` (fire-and-forget).
            config: Typed JSON5 configuration; the service reads
                ``config.acquire.cadence`` to build the global cadence policy
                (DESIGN §7) — the per-run cadence-gating + cutoff floor.
            ownership: What the library holds, so a season split into its episodes leaves out the held ones;
                ``None`` splits it into every aired one.
            on_its_way: Reads what comes already, a torrent added by hand included: neither pass asks it again.
                ``None`` for a caller that knows no journey.
        """
        self._on_its_way = on_its_way
        self._store = store
        self._orchestrator = orchestrator
        self._event_bus = event_bus
        self._config = config
        self._ownership = ownership
        # F3 run-linkage: the grab-stage run_uid, set per-run at run() entry from the
        # command's CliRunRecorder (grab's ContextVar is a misaligned fresh uuid).
        self._grab_run_uid: str | None = None
        self._unread_causes: Counter[UnreadCause] = Counter()  # per-search-pass (run_search)
        self._only_tried = 0  # idem
        self._only_removed = 0  # idem
        self._auth_signalled = False  # per-search-pass TrackerAuthFailed latch (run_search)
        self._searched: set[object] = set()  # per-search-pass: what was searched and its end not said yet

    def run(
        self,
        *,
        limit: int | None = None,
        followed_id: int | None = None,
        run_uid: str | None = None,
        release: str | None = None,
        wanted_id: int | None = None,
        release_id: str | None = None,
        wanted_ids: frozenset[int] | None = None,
        on_item: Callable[[], None] | None = None,
    ) -> RunSummary:
        """Run the GRAB pass over the available + stale-searching queue.

        Takes the items a search already concluded takeable — and ONLY those.
        The pending backlog is invisible to this pass: bounding grab to
        ``list_available()`` is what makes the operator's « always re-search at
        grab time » choice affordable, since it re-queries a handful of
        known-available items instead of the whole queue (NE-DOIT-PAS-8).

        For each item: age it out if it is past the cadence cutoff (the only
        gate left here — there is NO cadence gate, an available item is taken at
        the next tick regardless of its tier), then atomically claim it. If the
        claim is lost (concurrent process, or the row is no longer
        'available'/recoverable), skip. Otherwise resolve the effective profile,
        delegate to the orchestrator, and map the disposition onto a status. A
        grabbed row is never re-claimed on a later run (it is no longer
        'available' and not stale) — the idempotence hash-guard.

        Args:
            limit: Maximum number of items to attempt this run; ``None`` = all
                available + stale items.
            followed_id: When set, restrict the run to wanted items belonging to
                that followed series (webui-overhaul OBJ3 per-series manual
                trigger). Items with a different — or ``None`` — ``followed_id``
                are skipped. Applied BEFORE ``limit`` so the cap counts only the
                targeted series' items.
            run_uid: The grab command's ``pipeline_run.run_uid`` (hex, from its
                ``CliRunRecorder``), stamped onto each grabbed item's provenance row
                (F3). ``None`` when grab runs with no run row.
            release: The name of a release a person chose (K3 P9c, DESIGN O-14); needs
                *followed_id*. Only the follow's available rows whose stored candidates carry that
                name are grabbed, and only that release is taken: a row where it is no longer offered
                adds nothing and records ``chosen_release_gone`` (counted in
                :attr:`RunSummary.release_gone`) and is held. When no row's stored set carries the
                name (the set was replaced since the choice), no row is asked and none is held (see
                :meth:`_rows_of_release`). A picked row the pause gate or the scope refusal keeps from
                being asked is held too (:meth:`_hold_unasked`). ``None`` (default) is the engine's
                own choice, as ever, except that a held row (:data:`HOLD_REASONS`) is left alone until
                a person's new pick for it is grabbed (see :meth:`_without_held`).
            wanted_id: The row the person's pick was made on; needs *release*. That one row is asked,
                when it is an available row of the follow, whatever its stored set now carries (a set
                replaced since the choice: the release is then « gone » on that row, which is held);
                otherwise no row is, and the row is held when it is still waiting
                (:meth:`_bound_row`). ``None`` finds the rows by the name (:meth:`_rows_of_release`).
            release_id: The handle of the very release picked on *wanted_id*'s row; needs *wanted_id*.
                Only that release is taken, never another published under its name.
            wanted_ids: The only rows the pass may take, a stale claim included; ``None`` for the whole queue.
                Applied BEFORE ``limit``.
            on_item: Called after each item, whatever became of it.

        Returns:
            A :class:`RunSummary` of outcome counts.

        Raises:
            ValueError: If *release* is named with no *followed_id*, *wanted_id* with no *release*, or
                *release_id* with no *wanted_id*.
        """
        if release is not None and followed_id is None:
            raise ValueError("a named release is grabbed for one follow: it needs a followed_id")
        if wanted_id is not None and release is None:
            raise ValueError("a wanted row binds a named release: it needs a release")
        if release_id is not None and wanted_id is None:
            raise ValueError("a release handle names a release on one wanted row: it needs a wanted_id")
        self._grab_run_uid = run_uid  # F3: per-run grab-stage run stamp (see _persist_success)
        # O4/D5: re-assert global transfer caps at every run start — idempotent,
        # self-healing (a client restart that lost the limits gets them back here).
        self._orchestrator.apply_global_caps()
        if wanted_ids is not None:
            wanted_ids = self._with_split_episodes(wanted_ids)
        # A scoped instance whose category cannot receive adds skips the whole pass
        # (one logged cause) rather than searching trackers for every item to refuse each.
        if not self._orchestrator.scope_allows_grab():
            if release is not None:
                now = int(time.time())
                self._hold_unasked(
                    self._picked_rows(release, followed_id=followed_id, wanted_id=wanted_id, now=now), now
                )
            return RunSummary(
                refused=self._orchestrator.scope_refusal, refused_category=self._orchestrator.scope_category
            )
        now = int(time.time())
        if release is not None:
            picked = self._picked_rows(release, followed_id=followed_id, wanted_id=wanted_id, now=now)
            keep = {item.id for item in picked if item.id is not None}
            pass_queue, unreleased = self._grab_queue(
                picked, now=now, limit=limit, followed_id=followed_id, wanted_ids=wanted_ids
            )
            # The queue adds the follow's stale-'searching' rows after the head: a named run asks only the rows
            # the release was chosen for.
            queue = [item for item in pass_queue.items if item.id in keep]
            asked = {item.id for item in queue}
            self._hold_unasked([item for item in picked if item.id not in asked], now)
        else:
            pass_queue, unreleased = self._takeable_queue(
                now=now, limit=limit, followed_id=followed_id, wanted_ids=wanted_ids
            )
            queue = pass_queue.items
        follow_map = pass_queue.follow_map
        global_cadence = cadence_from_config(self._config.acquire.cadence)

        # A paused follow's rows were dropped by the queue: they count as skipped, untouched.
        grabbed = retried = abandoned = absorbed = release_gone = 0
        skipped = pass_queue.paused + unreleased

        for item in _each(queue, on_item):
            assert item.id is not None  # ensured by the SELECTs above
            wanted_id = item.id

            cadence = self._cadence_for(item, follow_map, global_cadence)

            if left_in_queue(self._store, item, self._store.follow.get(item.followed_id), now):
                skipped += 1
                continue

            # Per-item error isolation (DESIGN §6.2): ONE item's store/decode
            # failure must never abort the batch — the run_complete summary MUST
            # still fire. We catch only the specific store-lock / corrupt-JSON
            # errors (NOT a bare ``except Exception`` — a genuine programming bug
            # must still surface and crash loudly).
            try:
                outcome_tag = self._process_item(item, now, cadence=cadence, release=release, release_id=release_id)
            except sqlite3.OperationalError as exc:
                # DB lock (RETRYABLE, §6.2): leave the row for the stale-searching
                # sweep to recover (do NOT abort the run). Count as skipped.
                log.warning("acquire.service.item_db_locked", wanted_id=wanted_id, error=str(exc))
                skipped += 1
                continue
            except json.JSONDecodeError as exc:
                # Corrupt criteria_json / quality_profile_json: one bad row must
                # not kill the batch.
                # Not the operator's decision to drop it (2026-12-12): the row
                # goes back to the queue and the warning names it for repair.
                log.warning("acquire.service.item_bad_criteria_json", wanted_id=wanted_id, error=str(exc))
                try:
                    self._store.wanted.set_status_from(wanted_id, "pending", expected="searching")
                except sqlite3.OperationalError as set_exc:
                    # The write lost the lock — leave it for the stale sweep.
                    log.warning("acquire.service.item_db_locked", wanted_id=wanted_id, error=str(set_exc))
                skipped += 1
                continue

            if outcome_tag == "grabbed":
                grabbed += 1
            elif outcome_tag == "retried":
                retried += 1
            elif outcome_tag == "abandoned":
                abandoned += 1
            elif outcome_tag == "absorbed":
                absorbed += 1
            elif outcome_tag == "gone":
                release_gone += 1
            else:  # "skipped"
                skipped += 1

        log.info(
            "acquire.service.run_complete",
            grabbed=grabbed,
            retried=retried,
            abandoned=abandoned,
            skipped=skipped,
            absorbed=absorbed,
            release_gone=release_gone,
        )
        return RunSummary(
            grabbed=grabbed,
            retried=retried,
            abandoned=abandoned,
            skipped=skipped,
            absorbed=absorbed,
            release_gone=release_gone,
        )

    def _grab_queue(
        self,
        head: list[WantedItem],
        *,
        now: int,
        limit: int | None,
        followed_id: int | None,
        wanted_ids: frozenset[int] | None,
    ) -> tuple[_PassQueue, int]:
        """Build a grab's queue from the rows it may take.

        A FILM NOT OUT HAS NOTHING TO TAKE, whatever an older search kept for it: what the trackers name after it is
        another film, or a fake. A person's own search may have found one a little early.

        Args:
            head: The rows.
            now: Unix epoch seconds.
            limit: Maximum number of items; ``None`` = no cap.
            followed_id: When set, that followed series' rows alone.
            wanted_ids: When set, these rows alone.

        Returns:
            The queue (:meth:`_build_queue`), and how many films not out were left out of it.
        """
        head, unreleased = self._without_unreleased_films(head, date.fromtimestamp(now), lead_days=SEARCH_LEAD_DAYS)
        queue = self._build_queue(head, now=now, limit=limit, followed_id=followed_id, wanted_ids=wanted_ids)
        return queue, unreleased

    def _takeable_queue(
        self,
        *,
        now: int,
        limit: int | None,
        followed_id: int | None,
        wanted_ids: frozenset[int] | None = None,
    ) -> tuple[_PassQueue, int]:
        """Build the queue of a grab that names no release: what a search found, the held rows left alone.

        Args:
            now: Unix epoch seconds.
            limit: Maximum number of items; ``None`` = no cap.
            followed_id: When set, that followed series' rows alone.
            wanted_ids: When set, these rows alone.

        Returns:
            As :meth:`_grab_queue`.
        """
        held = self._store.wanted.ids_with_grab_reason(HOLD_REASONS)
        head = self._without_held(self._store.wanted.list_available(), held)
        queue, unreleased = self._grab_queue(head, now=now, limit=limit, followed_id=followed_id, wanted_ids=wanted_ids)
        # The stale-'searching' rows come after the head: a held one is left alone too.
        return replace(queue, items=[item for item in queue.items if item.id not in held]), unreleased

    def preview(self, *, limit: int | None, followed_id: int | None) -> GrabPreview:
        """Say what :meth:`run` would do with its queue, asking no tracker and writing nothing.

        Args:
            limit: As :meth:`run`.
            followed_id: As :meth:`run`.

        Returns:
            The rows a grab would take a release for, and those it would send elsewhere.
        """
        now = int(time.time())
        queue, _unreleased = self._takeable_queue(now=now, limit=limit, followed_id=followed_id)
        global_cadence = cadence_from_config(self._config.acquire.cadence)
        recovery = SeasonRecovery(self._store)
        asked: list[WantedItem] = []
        absorbed: list[WantedItem] = []
        falling_back: list[WantedItem] = []
        for item in queue.items:
            if item.grabbed_hash is not None:
                continue  # it holds a torrent: the grab leaves it to the reconciliation
            if item.kind == "episode" and recovery.covering(item.followed_id, item.season) is not None:
                absorbed.append(item)
            elif self._comes_already(item, door="preview"):
                continue
            elif self._falls_back(item, now, cadence=self._cadence_for(item, queue.follow_map, global_cadence)):
                falling_back.append(item)
            else:
                asked.append(item)
        return GrabPreview(tuple(asked), tuple(absorbed), tuple(falling_back))

    def _without_held(self, queue: list[WantedItem], held: frozenset[int]) -> list[WantedItem]:
        """Drop the rows held until a person chooses a release again.

        A row whose person-named release was gone or failed carries a hold reason and waits (the
        operator, DESIGN O-14: « c'est moi qui dois refaire ce choix, donc on attend »): a grab that
        names no release, scheduled or not, never takes the engine's pick for it. Only a grab naming
        a release asks it again, and only a person's pick that is grabbed clears the hold.

        Args:
            queue: The available rows.
            held: The ids of the held rows (:data:`HOLD_REASONS`).

        Returns:
            *queue* without the held rows.
        """
        for item in queue:
            if item.id in held:
                log.info("acquire.service.grab_held_for_chosen_release", wanted_id=item.id)
        return [item for item in queue if item.id not in held]

    def _picked_rows(
        self, release: str, *, followed_id: int | None, wanted_id: int | None, now: int
    ) -> list[WantedItem]:
        """Read the rows a person's pick was made on: takeable, or kept for their choice (:func:`takes_a_pick`).

        Args:
            release: The release name a person chose.
            followed_id: The follow the pick is of.
            wanted_id: The row the pick names; ``None`` finds the rows by the release's name.
            now: The epoch a hold is stamped with.

        Returns:
            The bound row (:meth:`_bound_row`) or the rows carrying the name (:meth:`_rows_of_release`).
        """
        rows = [*self._store.wanted.list_available(), *self._store.wanted.list_pending()]
        own = [item for item in rows if item.followed_id == followed_id and takes_a_pick(item)]
        if wanted_id is None:
            return self._rows_of_release(own, release)
        return self._bound_row(own, wanted_id, followed_id=followed_id, now=now)

    def _hold_unasked(self, rows: list[WantedItem], now: int) -> None:
        """Hold the rows of a person's pick that this pass does not ask.

        A paused follow's rows leave the queue (O-3 A) and a scope refusal skips the whole pass: the row
        keeps its status, but the pick is unmet, so it waits for the person as any unmet pick does
        (DESIGN O-14) and the engine's own choice never stands in once the gate opens.

        Args:
            rows: The picked rows the pass does not ask.
            now: The epoch the hold is stamped with.
        """
        for item in rows:
            assert item.id is not None  # read from the store
            log.warning("acquire.service.pick_held_unasked", wanted_id=item.id)
            self._store.wanted.record_grab_failure(item.id, CHOSEN_RELEASE_FAILED, now)

    def _bound_row(
        self, queue: list[WantedItem], wanted_id: int, *, followed_id: int | None, now: int
    ) -> list[WantedItem]:
        """Keep the one row a person's pick was made on.

        The pick was accepted on an available row; one that stopped being available before the pass ran
        (a search put it back to waiting) leaves the pick unmet. While the row still waits it is held,
        as for any other unmet pick (DESIGN O-14), so no later grab takes the engine's own choice.

        Args:
            queue: The follow's available rows.
            wanted_id: The row the pick names.
            followed_id: The follow the pick is of.
            now: The epoch the hold is stamped with.

        Returns:
            That row alone; empty when it is not among them (logged): no other row stands in for it.
        """
        bound = [item for item in queue if item.id == wanted_id]
        if not bound:
            log.warning("acquire.service.release_row_unavailable", wanted_id=wanted_id, open_rows=len(queue))
            row = self._store.wanted.get(wanted_id)
            if row is not None and row.followed_id == followed_id and row.status in _WAITING_STATUSES:
                self._store.wanted.record_grab_failure(wanted_id, CHOSEN_RELEASE_FAILED, now)
        return bound

    def _rows_of_release(self, queue: list[WantedItem], release: str) -> list[WantedItem]:
        """Keep the rows a person's named release was chosen for.

        A release belongs to the row whose stored candidates (the last concluded search's ranked
        survivors) carry its name. When no row's set carries it (a set replaced since the choice),
        nothing says which row it was: no row is asked and none is held, since a hold on a row no
        person chose would stop its scheduled grabs. The pass logs it and the request ends 1.
        A job that names the row (``wanted_id``) never comes here (:meth:`_bound_row`).

        Args:
            queue: The follow's available rows.
            release: The release name a person chose.

        Returns:
            The rows that carry it; empty when none does.
        """
        owners = [
            item
            for item in queue
            if item.id is not None and any(c.title == release for c in self._store.candidates.list_for(item.id))
        ]
        if not owners:
            log.warning("acquire.service.release_unlocated", release=release, open_rows=len(queue))
        return owners

    def run_search(
        self,
        *,
        limit: int | None = None,
        followed_id: int | None = None,
        before_release: bool = False,
        wanted_ids: frozenset[int] | None = None,
        on_item: Callable[[], None] | None = None,
    ) -> SearchRunSummary:
        """Run the SEARCH pass over the pending + stale-searching queue.

        States availability without downloading anything: for each item it
        claims the row, asks the orchestrator for a :class:`SearchVerdict`, and
        persists the verdict + the resulting status. **This pass never touches
        the torrent client** — the service holds no client reference at all and
        :meth:`GrabOrchestrator.search` adds nothing, so a deployment with
        ``torrent_client=None`` runs the search pass normally. That separation
        is the whole feature: while search and grab were one atomic call,
        « À récupérer » existed for milliseconds inside a single function and
        the operator could never see what was available but not yet taken.

        The cadence gates (tier interval + 30-day cutoff, DESIGN §7) belong to
        THIS pass, run over the whole queue — cadence is what spaces the re-verification of an episode the
        trackers do not have yet. The grab pass takes a known-available item at
        its next tick regardless of cadence.

        Verdict mapping (contract, per disposition):

        - ``available``  → status ``'available'`` + verdict ``(outcome, found)``
        - ``not_found``  → status ``'pending'``   + verdict ``(outcome, 0)``
        - ``retryable``  → status ``'pending'``   + verdict ``(outcome, NULL)``
        - ``terminal``   → status ``'abandoned'`` + verdict ``(outcome, NULL)``

        ``found`` is a COUNT only where the search actually concluded. ``0``
        means « I looked, there is nothing »; on an outage that statement is
        false, so those paths persist ``NULL`` (panne ≠ absence). Writing ``0``
        by convenience would move the founding lie one level down instead of
        removing it.

        Per-item failures are isolated exactly like :meth:`run` (DESIGN §6.2):
        a DB lock leaves the row for the stale-searching sweep (counted
        ``skipped``), corrupt criteria JSON abandons just that row.

        Args:
            limit: Maximum number of items to search this pass; ``None`` = all
                pending + stale items.
            followed_id: When set, restrict the pass to wanted items belonging
                to that followed series. Applied BEFORE ``limit`` so the cap
                counts only the targeted series' items. Such a pass is a person's ask (« Chercher », a follow
                begun or resumed), never the schedule's: it searches each of its rows at once, whatever their
                cadence. The trackers' own rate limits and rests hold as for any search.
            before_release: Search a film whose release date is a little ahead (row 813), up to
                :data:`~personalscraper.acquire.film_release.SEARCH_LEAD_DAYS`. Off for every pass
                the schedule or a follow's amorce runs: no tracker holds a film that is not out, and
                each such search is a request on the operator's accounts for nothing. On only for the
                search a person asks of one acquisition by hand; a film further ahead, or announced
                with no date, is not searched even then: every release found is another film's.
            wanted_ids: The only rows the pass may take, a stale claim included; ``None`` for the whole queue.
                Applied BEFORE ``limit``.
            on_item: Called after each item, whatever became of it.

        Returns:
            A :class:`SearchRunSummary` of outcome counts.
        """
        now = int(time.time())
        head = self._store.wanted.list_pending()
        unreleased = 0
        if wanted_ids is not None:
            head = [item for item in head if item.id in wanted_ids]
        head, unreleased = self._without_unreleased_films(
            head, date.fromtimestamp(now), lead_days=SEARCH_LEAD_DAYS if before_release else 0
        )
        pass_queue = self._build_queue(
            head,
            now=now,
            limit=limit,
            followed_id=followed_id,
            wanted_ids=wanted_ids,
        )
        queue, follow_map = pass_queue.items, pass_queue.follow_map
        global_cadence = cadence_from_config(self._config.acquire.cadence)

        # A paused follow's rows were dropped by the queue: they count as skipped, untouched. So do the
        # films not released yet: their rows keep waiting, unsearched, until the date.
        available = waiting = unverified = abandoned = absorbed = 0
        skipped = pass_queue.paused + unreleased
        # One search-time TrackerAuthFailed per pass, however many rows it refuses.
        self._auth_signalled = False
        self._unread_causes = Counter()
        self._only_tried = 0
        self._only_removed = 0
        self._searched = set()

        # D1 — per-PASS memo bounding the starvation season probe to ONE extra
        # tracker query per (follow, season). Ten starved siblings of the same
        # season would otherwise fire ten identical season searches, every pass.
        season_probed: set[tuple[int, int]] = set()

        # THE END OF EACH SEASON'S SEARCH IS SAID, once none of its rows is left in the pass: a search that takes
        # nothing published nothing, and the screens said « searching » until the whole pass had ended.
        done: set[int | None] = set()

        def behind(item: WantedItem) -> None:
            """Say the end of what an item belongs to, once the pass is done with all of it."""
            done.add(item.id)
            part = search_part(item)
            if part in self._searched and all(one.id in done for one in queue if search_part(one) == part):
                self._searched.discard(part)
                self._event_bus.emit(AcquisitionChanged(media_ref=item.media_ref))

        for item in _each(queue, on_item, behind):
            assert item.id is not None  # ensured by the SELECTs above
            wanted_id = item.id

            cadence = self._cadence_for(item, follow_map, global_cadence)

            if left_in_queue(self._store, item, self._store.follow.get(item.followed_id), now):
                skipped += 1
                continue

            # Per-item error isolation (DESIGN §6.2), identical to run(): ONE
            # item's store/decode failure must never abort the pass — the
            # search_run_complete summary MUST still fire.
            try:
                outcome_tag = self._search_item(
                    item, now, cadence=cadence, season_probed=season_probed, at_once=followed_id is not None
                )
            except sqlite3.OperationalError as exc:
                # DB lock (RETRYABLE, §6.2): leave the row for the stale-searching
                # sweep to recover (do NOT abort the pass). Count as skipped.
                log.warning("acquire.service.item_db_locked", wanted_id=wanted_id, error=str(exc))
                skipped += 1
                continue
            except json.JSONDecodeError as exc:
                # Corrupt criteria_json / quality_profile_json: one bad row must
                # not kill the batch.
                # Not the operator's decision to drop it (2026-12-12): the row
                # goes back to the queue and the warning names it for repair.
                log.warning("acquire.service.item_bad_criteria_json", wanted_id=wanted_id, error=str(exc))
                try:
                    self._store.wanted.set_status_from(wanted_id, "pending", expected="searching")
                except sqlite3.OperationalError as set_exc:
                    # The write lost the lock — leave it for the stale sweep.
                    log.warning("acquire.service.item_db_locked", wanted_id=wanted_id, error=str(set_exc))
                skipped += 1
                continue

            if outcome_tag == "available":
                available += 1
            elif outcome_tag == "waiting":
                waiting += 1
            elif outcome_tag == "unverified":
                unverified += 1
            elif outcome_tag == "abandoned":
                abandoned += 1
                # Read by ``_each`` as the list grows: what the split queued is searched in this very pass. Left
                # to the next one, a person's « Chercher » split the season and asked no tracker anything.
                try:
                    queue.extend(self._split_rows(item, queue, limit=limit))
                except sqlite3.OperationalError as exc:
                    # The split is written: its episodes wait for the next pass, and this one goes on.
                    log.warning("acquire.service.item_db_locked", wanted_id=wanted_id, error=str(exc))
            elif outcome_tag == "absorbed":
                absorbed += 1
            else:  # "skipped"
                skipped += 1

        log.info(
            "acquire.service.search_run_complete",
            available=available,
            waiting=waiting,
            unverified=unverified,
            abandoned=abandoned,
            skipped=skipped,
            absorbed=absorbed,
        )
        return SearchRunSummary(
            available=available,
            waiting=waiting,
            unverified=unverified,
            abandoned=abandoned,
            skipped=skipped,
            absorbed=absorbed,
            unverified_causes=dict(self._unread_causes),
            waiting_tried=self._only_tried,
            waiting_removed=self._only_removed,
        )

    def offers_other_release(self, wanted_id: int, dead_hash: str, dead_name: str) -> bool | None:
        """Say whether the trackers offer another release than a dead download, writing nothing.

        Args:
            wanted_id: The grabbed row.
            dead_hash: The dead torrent's hash, excluded like those tried before.
            dead_name: The dead torrent's name: a release with no published hash and that very title is it.

        Returns:
            ``True`` when one is offered, ``False`` when the search concluded there is none takeable,
            ``None`` when it did not conclude.
        """
        item = self._store.wanted.get(wanted_id)
        if item is None:
            return None
        tried = frozenset(self._store.wanted.list_tried_hashes(wanted_id)) | {dead_hash.lower()}
        verdict = self._orchestrator.search(item, self._resolve_profile(item), exclude_hashes=tried)
        if verdict.disposition == "available":

            def plain(title: str) -> str:
                return "".join(one for one in title.casefold() if one.isalnum())

            return any(one.info_hash or plain(one.title) != plain(dead_name) for one, _score in verdict.ranked)
        return False if verdict.disposition == "not_found" or verdict.outcome == "no_seeders" else None

    def _split_rows(self, season: WantedItem, queue: list[WantedItem], *, limit: int | None) -> list[WantedItem]:
        """The episode rows a season just split into, that the pass does not hold yet.

        Args:
            season: The season row, closed by its split.
            queue: The pass's rows, the ones done with included.
            limit: The most items the pass attempts; the split season gives its own place back.

        Returns:
            The pending episode rows of that season, in the order of their numbers.
        """
        held = {row.id for row in queue}
        rows = [
            row
            for row in self._store.wanted.list_for_followed(season.followed_id, kind="episode")
            if row.season == season.season and row.status == "pending" and row.id not in held
        ]
        rows.sort(key=lambda row: row.episode or 0)
        return rows if limit is None else rows[: max(0, limit + 1 - len(queue))]

    def _with_split_episodes(self, wanted_ids: frozenset[int]) -> frozenset[int]:
        """Add to the rows a pass is held to the episodes of each season among them that fell back to them.

        Args:
            wanted_ids: The rows the pass is held to.

        Returns:
            Them, and those episode rows: a season tapped that has no pack is its episodes, taken by the same pass.
        """
        found = set(wanted_ids)
        for row in (self._store.wanted.get(one) for one in wanted_ids):
            if row is not None and row.kind == "season" and row.status == "fallback_episodes":
                found.update(
                    one.id
                    for one in self._store.wanted.list_for_followed(row.followed_id, kind="episode")
                    if one.season == row.season and one.id is not None
                )
        return frozenset(found)

    def _without_unreleased_films(
        self, head: list[WantedItem], today: date, *, lead_days: int
    ) -> tuple[list[WantedItem], int]:
        """Drop from a queue the films no release can exist of yet (row 813).

        The row is not written: it stays as it is and is taken by the first pass on or after the
        date. A film whose release is unknown, today or past is taken as before
        (:func:`~personalscraper.acquire.film_release.release_can_exist`).

        Args:
            head: The rows of the pass.
            today: The reference day.
            lead_days: How many days before its date a film is taken all the same.

        Returns:
            The rows kept, and how many films were dropped.
        """
        kept: list[WantedItem] = []
        dropped = 0
        out: dict[int, bool] = {}
        for item in head:
            if item.kind != "movie":
                kept.append(item)
                continue
            if item.followed_id not in out:
                out[item.followed_id] = followed_film_can_exist(
                    self._store, item.followed_id, today, lead_days=lead_days
                )
            if out[item.followed_id]:
                kept.append(item)
                continue
            log.info("acquire.service.film_unreleased_skip", wanted_id=item.id, followed_id=item.followed_id)
            dropped += 1
        return kept, dropped

    # ------------------------------------------------------------------
    # Shared queue / cadence plumbing (both passes)
    # ------------------------------------------------------------------

    def _build_queue(
        self,
        head: list[WantedItem],
        *,
        now: int,
        limit: int | None,
        followed_id: int | None,
        wanted_ids: frozenset[int] | None = None,
    ) -> _PassQueue:
        """Return ``head`` + the stale-searching sweep as one pass queue, pause gate applied.

        Shared by :meth:`run` and :meth:`run_search` so both passes apply the
        SAME ordering, de-duplication, pause gate and scoping semantics. Only the head
        differs, and that difference IS the split: the search pass passes
        ``list_pending()`` (items whose availability is unknown), the grab pass
        passes ``list_available()`` (items a search already concluded takeable).
        Both then pick up the stale-'searching' rows, which belong to whichever
        pass runs next — a process killed mid-claim leaves no orphan.

        The follow map is loaded HERE, first, because the pause gate needs it (DESIGN § 2.4,
        O-3 A): a row whose follow is inactive — paused, or removed (the projection writes
        ``active = 0`` for both) — is dropped from the queue, counted in
        :attr:`_PassQueue.paused` and logged ``acquire.service.follow_paused_skip`` (at DEBUG when
        the follow is removed, INFO when paused). The row
        itself is NOT written: it keeps its ``pending``/``available``/``searching`` status and
        resumes with its follow. A row whose follow row is gone is untouched. The gate runs BEFORE
        ``limit``, so a capped pass counts takeable rows only.

        Args:
            head: The pass's own queue (``list_pending`` or ``list_available``).
            now: Unix epoch seconds (the stale-searching threshold's clock).
            limit: Maximum number of items to return; ``None`` = no cap.
            followed_id: When set, keep only items of that followed series.
                Applied BEFORE ``limit`` so the cap counts the series' items.
            wanted_ids: When set, keep only these rows, stale claims included.

        Returns:
            The :class:`_PassQueue`: the queued :class:`WantedItem` list (possibly empty),
            de-duplicated by id, ``head`` rows first; the follow map of the rows that were
            considered; the count of rows the pause gate dropped.
        """
        stale_threshold = now - _STALE_THRESHOLD_S

        stale = self._store.wanted.list_stale_searching(older_than=stale_threshold)

        # Merge head + stale, de-duplicated by id (a stale row is in neither
        # list_pending nor list_available, but the guard keeps the merge total).
        seen_ids: set[int] = set()
        queue: list[WantedItem] = []
        for item in [*head, *stale]:
            if item.id is not None and item.id not in seen_ids:
                seen_ids.add(item.id)
                queue.append(item)

        # Per-series scoping (OBJ3): keep only this series' items. The wanted
        # queue is small, so an in-memory filter avoids a bespoke scoped store
        # query. Applied before the gate so a scoped run counts, and loads, only
        # its own series (the filter commutes with the gate: the queue is the same
        # whatever their order) and before the limit so `limit` caps the series.
        if followed_id is not None:
            queue = [item for item in queue if item.followed_id == followed_id]
            # What a person asked comes before what the follow waits for by itself: the season tapped was searched
            # after every other. Stable: each keeps its own order. Never over the whole queue, where a `limit`
            # would leave the follows' own rows out at every pass.
            queue.sort(key=lambda item: item.trigger != "manual")
        if wanted_ids is not None:
            queue = [item for item in queue if item.id in wanted_ids]

        # The pause gate (O-3 A), before the cap: a paused follow's row is neither searched nor
        # grabbed and takes no slot of the `limit`.
        follow_map = self._load_follow_map(queue)
        takeable: list[WantedItem] = []
        paused = 0
        for item in queue:
            fs = follow_map.get(item.followed_id)
            if fs is not None and not fs.active:
                # A removed follow is gone for good: its kept rows are skipped every pass, which is
                # noise at INFO. A paused follow is the operator's own pause, kept visible at INFO.
                if fs.removed_at is not None:
                    log.debug("acquire.service.follow_paused_skip", wanted_id=item.id, followed_id=item.followed_id)
                else:
                    log.info("acquire.service.follow_paused_skip", wanted_id=item.id, followed_id=item.followed_id)
                paused += 1
                continue
            takeable.append(item)

        if limit is not None:
            takeable = takeable[:limit]
        return _PassQueue(items=takeable, follow_map=follow_map, paused=paused)

    def _load_follow_map(self, queue: list[WantedItem]) -> dict[int, FollowedSeries]:
        """Load each queued item's followed series ONCE (DESIGN §7).

        Each distinct ``followed_id`` is looked up once, so the
        per-item cadence resolution in :meth:`_cadence_for` is a dict hit rather
        than a store read.

        Args:
            queue: The rows to look up the follows of (the pass's merged, scoped rows).

        Returns:
            A ``followed_id → FollowedSeries`` map (missing rows are absent).
        """
        follow_map: dict[int, FollowedSeries] = {}
        for item in queue:
            if item.followed_id not in follow_map:
                fs = self._store.follow.get(item.followed_id)
                if fs is not None:
                    follow_map[item.followed_id] = fs
        return follow_map

    def _cadence_for(
        self,
        item: WantedItem,
        follow_map: dict[int, FollowedSeries],
        global_cadence: Cadence,
    ) -> Cadence:
        """Resolve the effective cadence for one item (series override > global).

        Args:
            item: The queued item.
            follow_map: The map built by :meth:`_load_follow_map`.
            global_cadence: The config-level default cadence.

        Returns:
            The effective :class:`Cadence` for this item.
        """
        fs = follow_map.get(item.followed_id)
        override = None
        if fs is not None and fs.cadence_json is not None:
            override = cadence_from_json(fs.cadence_json)
            if override is None:
                log.warning(
                    "acquire.service.cadence_override_dropped",
                    followed_id=fs.id,
                    title=fs.shown_title,
                )  # malformed per-series cadence_json → fell back to the global default
        return effective_cadence(override, global_cadence)


__all__ = [
    "SEARCH_OUTCOME_STATUS",
    "AcquisitionService",
    "GrabCore",
    "RunSummary",
    "SearchRunSummary",
    "fall_back_to_episodes",
    "resolve_effective_profile",
]

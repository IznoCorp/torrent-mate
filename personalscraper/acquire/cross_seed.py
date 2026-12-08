"""Cross-seeding engine — thin orchestration over RP10a+b + existing ports.

This module lives in ``acquire/`` per DESIGN §Architecture: it depends
downward on ``api/`` ports + ``acquire.db``, never importing triage packages.
"""

from __future__ import annotations

import time as _time_module
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

from personalscraper.acquire._cross_seed_support import (
    CrossSeedResult,
    SweepResult,
    _build_local_layout,
    _candidate_id,
    _media_type_for,
)
from personalscraper.acquire.domain import CrossSeedOutcome, CrossSeedReason, SeedObligation
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.events import CrossSeedInjected, CrossSeedRejected, CrossSeedSearched
from personalscraper.acquire.title_ids import AcquireTitleIds, TitleIds
from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent._base import (
    TorrentItem,
    _bencode_info_hash,
    category_refusal,
    is_under_download_root,
    parse_torrent_layout,
    scoped,
    triage_skip_reason,
)
from personalscraper.api.torrent._layout import MatchVerdict, TorrentLayout, structural_match
from personalscraper.api.tracker._errors import TorrentFetchError, TrackerAuthError
from personalscraper.api.tracker._fetch import resolve_source
from personalscraper.core._contracts import CircuitOpenError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.tags import SEED_PURE
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._dedup import SearchOutcome
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.api._contracts import MediaType
    from personalscraper.api.torrent._contracts import (
        TorrentController,
        TorrentInjector,
        TorrentLister,
        TorrentTagger,
    )
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.api.tracker._registry import TrackerRegistry
    from personalscraper.conf.models.config import Config

logger = get_logger(__name__)

# Recheck verification poll interval (seconds).
_VERIFY_POLL_INTERVAL_S = 2

# A candidate whose published size is further than this from the origin's is not downloaded: the margin
# covers a site that rounds, the exact comparison stays ``structural_match``.
_SIZE_TOLERANCE: Final = 0.01

# The engine's refusals the contract's closed list does not name, as a pair stores them. All are possible
# only in a shared client; the result, the event and the log keep the precise code.
_STORED_REFUSALS: Final[dict[str, CrossSeedReason]] = {
    "shared_hash": "self_candidate",
    "category_missing": "inject_failed",
    "category_save_path": "inject_failed",
    "save_path_outside_root": "inject_failed",
    "hash_underivable": "inject_failed",
}

# The reasons that are a failure; every other one is a mismatch. A pair keeps a failure over a mismatch.
_FAILURES: Final[frozenset[str]] = frozenset(
    {
        "fetch_failed",
        "magnet_not_supported",
        "parse_failed",
        "inject_failed",
        "obligation_write_failed",
        "verify_timeout",
        "recheck_failed",
    }
)


@dataclass(frozen=True)
class _PairOutcome:
    """What a pass found on one tracker.

    Attributes:
        state: ``active``, ``error`` or ``noMatch``.
        reason: The code of a failure or a mismatch.
        candidate: The release name of the candidate the state is about.
        entry_hash: The cross-seed's own client entry, on ``active``.
    """

    state: CrossSeedOutcome
    reason: CrossSeedReason | None = None
    candidate: str | None = None
    entry_hash: str | None = None


class _ScopeRefusal(Exception):
    """A scoped injection refused before anything reached the client.

    Attributes:
        reason: The rejection reason code: ``category_missing``, ``category_save_path``,
            ``shared_hash`` or ``hash_underivable``.
    """

    def __init__(self, reason: str) -> None:
        """Keep the reason code.

        Args:
            reason: The rejection reason code.
        """
        super().__init__(reason)
        self.reason = reason


class CrossSeedService:
    """Orchestrates cross-seed matching + injection for completed torrents.

    One instance per process lifetime, built in :func:`build_app_context`.
    Depends on *ports* (protocols), not concrete tracker/transport
    implementations — inject fakes for testing.

    Attributes:
        _registry: Multi-tracker search coordinator.
        _lister: Torrent listing capability (read-only).
        _injector: Torrent injection capability.
        _controller: Torrent lifecycle control (resume, delete).
        _tagger: Torrent tagging capability.
        _store: The acquire store (cross_seed history + seed obligations).
        _config: The loaded application configuration.
        _event_bus: In-process event bus — ``CrossSeedInjected``, ``CrossSeedRejected`` and
            ``CrossSeedSearched`` are emitted unconditionally per the
            emit-after-persist convention.
        _title_ids: The title keys of a torrent, which the title exclusions are read by.
        _entry_tracker: Resolves the tracker a client entry runs on.
        _clock: Monotonic clock callable (default: :func:`time.monotonic`).
        _sleep: Sleep callable (default: :func:`time.sleep`).
    """

    def __init__(
        self,
        registry: TrackerRegistry,
        lister: TorrentLister,
        injector: TorrentInjector,
        controller: TorrentController,
        tagger: TorrentTagger,
        store: ConcreteAcquireStore,
        config: Config,
        event_bus: EventBus,
        clock: Callable[[], float] = _time_module.monotonic,
        sleep: Callable[[float], None] = _time_module.sleep,
        title_ids: TitleIds | None = None,
    ) -> None:
        """Initialise with injected narrow dependencies.

        Args:
            registry: Multi-tracker search coordinator.
            lister: Torrent listing capability.
            injector: Torrent injection capability.
            controller: Torrent lifecycle control (resume, delete).
            tagger: Torrent tagging capability.
            store: The acquire store.
            config: The loaded application configuration.
            event_bus: In-process event bus for typed emission.
            clock: Monotonic clock callable (injectable for tests).
            sleep: Sleep callable (injectable for tests).
            title_ids: What names a torrent's title; ``None`` reads what ``acquire.db`` knows. A caller
                holding ``app.db`` adds the tunnel's ids.
        """
        self._registry = registry
        self._lister = lister
        self._injector = injector
        self._controller = controller
        self._tagger = tagger
        self._store = store
        self._config = config
        self._event_bus = event_bus
        self._clock = clock
        self._sleep = sleep
        self._title_ids = title_ids or AcquireTitleIds(store)
        self._entry_tracker = EntryTracker(config)

    def check(
        self,
        info_hash: str,
        *,
        trackers: Collection[str] | None = None,
        by_hand: bool = False,
    ) -> CrossSeedResult:
        """Cross-seed one torrent on every tracker still due (X1 — D3, K6 DESIGN § 2.2).

        Implements the DESIGN §"Cross-seed engine flow":

        1. Global kill-switch check.
        2. Locate source torrent via :meth:`TorrentLister.get_completed`.
        3. Skip a torrent the triage leaves alone (``triage_skip_reason``):
           ``SEED_PURE`` unscoped; under a scope, another instance's or an
           untagged torrent and an own ``seed-only`` cross-seed.
        4. Read local layout via :meth:`TorrentInjector.list_files` +
           :meth:`TorrentInjector.properties`.
        5. Take the trackers still due (:meth:`due_trackers`).
        6. Search candidates by release name, on those trackers alone.
        7. On each tracker, try its candidates until one verifies: fetch → parse → structural_match →
           inject → verify → resume + tag + obligation. The pair's outcome is written, then the search
           history, then the event.

        A tracker that did not answer is left as it was and not recorded, so the next pass asks again;
        a hand search writes it ``error`` / ``fetch_failed`` instead.

        Args:
            info_hash: V1 info-hash of the completed source torrent.
            trackers: The only trackers this pass may search, among the due ones; ``None`` for all.
            by_hand: A person asked: the re-search window is ignored, nothing else is.

        Returns:
            A :class:`CrossSeedResult` describing injected/rejected/skipped.
        """
        result = CrossSeedResult()

        # 1. Global kill-switch.
        if not self._config.cross_seed.enabled:
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason="disabled")
            result.skipped = True
            result.skip_reason = "disabled"
            return result

        # 2. Locate source TorrentItem.
        item = self._find_completed(info_hash)
        if item is None:
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason="not_found")
            result.skipped = True
            result.skip_reason = "not_found"
            return result

        # 3. Skip what the triage leaves alone (a seed-pure / seed-only torrent IS a cross-seed already).
        skip_reason = triage_skip_reason(item, self._config.torrent.active_scope())
        if skip_reason is not None:
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason=skip_reason)
            result.skipped = True
            result.skip_reason = skip_reason
            return result

        # 4. Read local layout.
        local_layout = _build_local_layout(self._injector, item)
        if local_layout is None:
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason="no_piece_size")
            result.skipped = True
            result.skip_reason = "no_piece_size"
            return result

        # Reject non-v1 local — can never structurally match under v1 semantics.
        if local_layout.meta_version != 1:
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason="v2_hybrid")
            result.skipped = True
            result.skip_reason = "v2_hybrid"
            return result

        # 4b. Refuse to inject when no save_path is available (D10 — write-then-resume
        # requires a data directory to seed from).
        if not item.save_path:
            logger.info(
                "acquire.cross_seed.skip",
                info_hash=info_hash,
                reason="no_save_path",
            )
            result.skipped = True
            result.skip_reason = "no_save_path"
            return result

        # 5. The trackers still due.
        media_type = _media_type_for(item.name)
        due, skip_reason = self._due(item, media_type, trackers=trackers, by_hand=by_hand)
        if skip_reason is not None:
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason=skip_reason)
            result.skipped = True
            result.skip_reason = skip_reason
            return result

        # 6. One search by release name (D7 — strongest signal), on the due trackers alone.
        search: SearchOutcome = self._registry.search_candidates(item.name, media_type, only=due)
        candidates_by_provider: dict[str, list[TrackerResult]] = {}
        for r in search.results:
            candidates_by_provider.setdefault(r.provider, []).append(r)

        errored = set(search.errored_names)
        answered = set(search.queried_names) - errored
        if errored:
            logger.warning(
                "acquire.cross_seed.search_partial_outage",
                info_hash=info_hash,
                errored_trackers=sorted(errored),
            )

        # 7. Every due tracker, each to its own outcome. ``held`` are the entries this origin already
        # has in the client: none of them is injected, rechecked or deleted again.
        held = {info_hash.lower()}
        held.update(p.entry_hash for p in self._store.cross_seed_pairs.of_source(info_hash) if p.entry_hash)
        for tracker in due:
            if tracker in answered:
                candidates = candidates_by_provider.get(tracker, [])
                outcome = self._try_tracker(result, item, local_layout, tracker, candidates, held)
                self._settle(item, tracker, outcome, searched=True)
            elif by_hand and tracker in errored:
                # The person who asked gets an answer; no search ran, so none is recorded.
                self._settle(item, tracker, _PairOutcome("error", "fetch_failed"), searched=False)

        return result

    def due_trackers(
        self,
        item: TorrentItem,
        *,
        trackers: Collection[str] | None = None,
        by_hand: bool = False,
    ) -> list[str]:
        """Return the trackers a pass on *item* would search, in priority order (K6 DESIGN § 2.2).

        A due tracker is enabled, switched on (``cross_seed``), in ``tracker.priority``, queryable for
        the medium (so not held off by a failure) and not the origin's. A pair that is active or
        excluded (itself, or its title) is not due; nor, unless *by_hand*, is one searched within
        ``exclude_recent_search_days``. The engine's own switch is not read here.

        Args:
            item: The origin torrent.
            trackers: Narrows the answer to those names; ``None`` for all.
            by_hand: A person asked: the re-search window is ignored.

        Returns:
            The due tracker names.
        """
        return self._due(item, _media_type_for(item.name), trackers=trackers, by_hand=by_hand)[0]

    def _due(
        self,
        item: TorrentItem,
        media_type: MediaType,
        *,
        trackers: Collection[str] | None,
        by_hand: bool,
    ) -> tuple[list[str], str | None]:
        """Return the due trackers, or why there is none (:meth:`due_trackers`).

        Args:
            item: The origin torrent.
            media_type: The medium the registry is asked about.
            trackers: Narrows the answer to those names; ``None`` for all.
            by_hand: A person asked: the re-search window is ignored.

        Returns:
            The due trackers and ``None``; else ``[]`` and the skip reason:
            ``not_queryable_for_media_type``, ``all_excluded_recent`` or ``nothing_due``.
        """
        # _eligible_trackers uses the flat media-type-AGNOSTIC priority list, but search_candidates
        # honours the per-media-type override: a tracker absent from it is never queried, so it is no
        # target here either, or it would stay due for ever.
        eligible = self._eligible_trackers(self._resolve_origin(item))
        queryable = self._registry.queryable_for(str(media_type))
        for tracker in eligible:
            if tracker not in queryable:
                logger.debug(
                    "cross_seed_tracker_not_queryable_for_type",
                    tracker=tracker,
                    media_type=str(media_type),
                )
        targets = [t for t in eligible if t in queryable]
        if not targets:
            return [], "not_queryable_for_media_type"
        if trackers is not None:
            targets = [t for t in targets if t in trackers]

        pairs = self._store.cross_seed_pairs
        active = {p.tracker for p in pairs.of_source(item.hash) if p.state == "active"}
        keys = self._title_ids.keys_of(item.hash)
        days = self._config.cross_seed.exclude_recent_search_days
        recent = {t for t in targets if self._store.cross_seed.was_searched_recently(item.hash, t, days)}
        due = [
            t
            for t in targets
            if t not in active and not pairs.is_excluded(item.hash, t, keys) and (by_hand or t not in recent)
        ]
        if due:
            return due, None
        all_recent = bool(targets) and not by_hand and recent.issuperset(targets)
        return [], "all_excluded_recent" if all_recent else "nothing_due"

    def _try_tracker(
        self,
        result: CrossSeedResult,
        item: TorrentItem,
        local_layout: TorrentLayout,
        tracker: str,
        candidates: list[TrackerResult],
        held: set[str],
    ) -> _PairOutcome:
        """Try one tracker's candidates until one verifies.

        Args:
            result: The pass's result, which takes the injection or the rejections.
            item: The origin torrent.
            local_layout: The origin's file layout.
            tracker: The tracker.
            candidates: Its search results.
            held: Lower-case hashes the client already holds for this origin; the injection is added.

        Returns:
            ``active`` on the first verified candidate; ``noMatch`` with no candidate; else ``error``
            with the last failure, or the last mismatch when nothing failed.
        """
        if not candidates:
            logger.debug("acquire.cross_seed.no_candidates", info_hash=item.hash, tracker=tracker)
            return _PairOutcome("noMatch")
        failed: _PairOutcome | None = None
        mismatched: _PairOutcome | None = None
        for candidate in candidates:
            reason, entry_hash = self._try_candidate(result, item, local_layout, tracker, candidate, held)
            if entry_hash is not None:
                held.add(entry_hash.lower())
                return _PairOutcome("active", candidate=candidate.title, entry_hash=entry_hash)
            assert reason is not None  # a candidate that did not verify was rejected
            stored = _STORED_REFUSALS.get(reason, cast("CrossSeedReason", reason))
            refused = _PairOutcome("error", stored, candidate.title)
            if stored in _FAILURES:
                failed = refused
            else:
                mismatched = refused
        outcome = failed or mismatched
        assert outcome is not None  # the loop ran at least once
        return outcome

    def _try_candidate(
        self,
        result: CrossSeedResult,
        item: TorrentItem,
        local_layout: TorrentLayout,
        tracker: str,
        candidate: TrackerResult,
        held: set[str],
    ) -> tuple[str | None, str | None]:
        """Download, compare and, on a match, inject one candidate.

        Args:
            result: The pass's result, which takes the injection or the rejection.
            item: The origin torrent.
            local_layout: The origin's file layout.
            tracker: The tracker the candidate comes from.
            candidate: The search result.
            held: Lower-case hashes the client already holds for this origin, never injected nor deleted.

        Returns:
            ``(None, entry hash)`` for a verified injection, else ``(rejection code, None)``.
        """
        info_hash = item.hash

        def rejected(rejected_id: str, reason: str) -> tuple[str, None]:
            """Record the rejection and hand its code back."""
            self._reject(result, rejected_id, tracker, reason, info_hash)
            return reason, None

        # The published size is enough to refuse another release; 0 is unknown.
        published = candidate.size.bytes
        if published and item.size_bytes and abs(published - item.size_bytes) > item.size_bytes * _SIZE_TOLERANCE:
            logger.debug(
                "acquire.cross_seed.rejected",
                info_hash=info_hash,
                tracker=tracker,
                reason="file_list_mismatch",
                published_size=published,
            )
            return rejected(_candidate_id(candidate), "file_list_mismatch")

        # Fetch .torrent bytes (fail-soft per candidate).
        try:
            source = resolve_source(candidate, self._registry.transports())
        except (TorrentFetchError, TrackerAuthError, CircuitOpenError, ApiError) as exc:
            logger.warning(
                "acquire.cross_seed.rejected",
                info_hash=info_hash,
                tracker=tracker,
                reason="fetch_failed",
                error=str(exc),
            )
            return rejected(_candidate_id(candidate), "fetch_failed")

        # Cross-seed only works with .torrent file bytes (not magnets).
        if source.file_bytes is None:
            logger.debug(
                "acquire.cross_seed.rejected",
                info_hash=info_hash,
                tracker=tracker,
                reason="magnet_not_supported",
            )
            return rejected(_candidate_id(candidate), "magnet_not_supported")

        # Parse candidate layout.
        try:
            candidate_layout = parse_torrent_layout(source.file_bytes)
        except ValueError as exc:
            logger.warning(
                "acquire.cross_seed.rejected",
                info_hash=info_hash,
                tracker=tracker,
                reason="parse_failed",
                error=str(exc),
            )
            return rejected(_candidate_id(candidate), "parse_failed")

        # Self-candidate guard: a candidate whose v1 info-hash the client already holds for this origin
        # (the origin itself, cross-posted byte for byte, or the entry of another tracker's pair) is
        # never injected: that is a no-op at best and a recheck/delete hazard at worst.
        # Wrapped in try/except ValueError — proceed without the guard but log hash_uncomputable
        # (the belt-and-braces delete guard still protects the held entries).
        try:
            candidate_hash = _bencode_info_hash(source.file_bytes)
        except ValueError:
            logger.debug(
                "acquire.cross_seed.hash_uncomputable",
                info_hash=info_hash,
                tracker=tracker,
            )
        else:
            if candidate_hash.lower() in held:
                logger.info(
                    "acquire.cross_seed.rejected",
                    info_hash=info_hash,
                    tracker=tracker,
                    reason="self_candidate",
                )
                return rejected(_candidate_id(candidate), "self_candidate")

        # Structural match — strict full-match only (D4).
        verdict = structural_match(local_layout, candidate_layout)
        if verdict != MatchVerdict.MATCH:
            logger.debug(
                "acquire.cross_seed.rejected",
                info_hash=info_hash,
                tracker=tracker,
                reason=verdict.value,
            )
            return rejected(_candidate_id(candidate), verdict.value)

        # MATCH → inject → verify → resume + tag + obligation.
        assert item.save_path  # a torrent with no save path never reaches the search
        try:
            injected_hash = self._inject(source.file_bytes, item.save_path)
        except _ScopeRefusal as refusal:
            # Nothing was sent: the client is left exactly as it was.
            return rejected(_candidate_id(candidate), refusal.reason)
        except (ValueError, ApiError) as exc:
            logger.warning(
                "acquire.cross_seed.rejected",
                info_hash=info_hash,
                tracker=tracker,
                reason="inject_failed",
                error=str(exc),
                exc_info=True,
            )
            return rejected(_candidate_id(candidate), "inject_failed")

        verify_failure = self._verify_injection(injected_hash)
        if verify_failure is not None:
            # Verification failed → remove injection, NO obligation (D10).
            # *verify_failure* is the rejection reason:
            #   "verify_timeout" — deadline passed, no definitive verdict
            #     (the recheck may still be running or may have finished
            #     with non-1.0 progress — the current progress-only poll
            #     cannot distinguish).
            #   "recheck_failed" — reserved for a future definitive
            #     check-failed observation.
            self._remove_injection(injected_hash, tracker, held, "acquire.cross_seed.recheck_failed_delete_error")
            logger.warning(
                "acquire.cross_seed.rejected",
                info_hash=info_hash,
                injected_hash=injected_hash,
                tracker=tracker,
                reason=verify_failure,
            )
            return rejected(injected_hash, verify_failure)

        # D10 — write-then-resume finalization:
        # (i) persist obligation FIRST (abort on failure);
        # (ii) resume (log but keep obligation on failure);
        # (iii) tag (best-effort). The pair and the events follow (:meth:`_settle`).
        try:
            self._write_obligation(injected_hash, tracker, item)
        except Exception as exc:  # caller handles
            logger.error(
                "acquire.cross_seed.obligation_write_failed",
                info_hash=injected_hash,
                tracker=tracker,
                error=str(exc),
                consequence="hit_and_run_risk — deleting injection",
                exc_info=True,
            )
            self._remove_injection(injected_hash, tracker, held, "acquire.cross_seed.obligation_delete_failed")
            return rejected(injected_hash, "obligation_write_failed")

        try:
            self._controller.resume(injected_hash)
        except Exception as exc:  # state is recoverable
            logger.error(
                "acquire.cross_seed.stranded_paused_injection",
                info_hash=injected_hash,
                save_path=item.save_path,
                error=str(exc),
                hint="manual_resume_required",
                exc_info=True,
            )

        try:
            # Unscoped, an untagged cross-seed is reprocessed as new work until it is
            # tagged. Under a scope it has no instance tag, so the triage predicate
            # answers ``not_own`` and skips it: it fails closed, it is not triaged.
            self._tagger.add_tags(injected_hash, self._cross_seed_tags())
        except Exception as exc:  # noqa: BLE001 — best-effort tagging
            logger.warning(
                "acquire.cross_seed.tag_failed",
                info_hash=injected_hash,
                error=str(exc),
                consequence="will_be_reprocessed_as_new_work_until_tagged",
            )

        logger.info(
            "acquire.cross_seed.injected",
            info_hash=info_hash,
            injected_hash=injected_hash,
            tracker=tracker,
        )
        result.injected.append(injected_hash)
        return None, injected_hash

    def _remove_injection(self, injected_hash: str, tracker: str, held: set[str], failure_event: str) -> None:
        """Remove an injection that is not kept, never an entry the client already held for the origin.

        Belt-and-braces: a self-candidate can slip through the early guard (its hash could not be
        computed, or the client answered the add with a hash it held). Deleting the origin, or another
        tracker's running cross-seed, would be a data-loss bug.

        Args:
            injected_hash: The hash the injection answered.
            tracker: The tracker it was meant for.
            held: Lower-case hashes the client already holds for this origin.
            failure_event: The log event of a delete that fails (best-effort cleanup).
        """
        if injected_hash.lower() in held:
            logger.error("acquire.cross_seed.self_delete_averted", injected_hash=injected_hash, tracker=tracker)
            return
        try:
            self._controller.delete(injected_hash, delete_files=False)
        except Exception as exc:  # best-effort cleanup
            logger.error(failure_event, info_hash=injected_hash, error=str(exc), exc_info=True)

    def _settle(self, item: TorrentItem, tracker: str, outcome: _PairOutcome, *, searched: bool) -> None:
        """Write a pair's outcome, then the search history, then the events.

        An outcome that injected nothing leaves a pair another process claimed to that claim, and says
        nothing of it. The earlier row is read before it is replaced: the event says whether the pair
        entered a failure.

        Args:
            item: The origin torrent.
            tracker: The other tracker.
            outcome: What the pass found.
            searched: The tracker answered the search, which the re-search window counts.
        """
        before = self._store.cross_seed_pairs.get(item.hash, tracker)
        was_failing = before is not None and before.state == "error" and before.reason in _FAILURES
        entered_failure = outcome.reason if outcome.reason in _FAILURES and not was_failing else None
        written = self._store.cross_seed_pairs.write_outcome(
            item.hash,
            tracker,
            state=outcome.state,
            at=_time_module.time(),
            reason=outcome.reason,
            candidate=outcome.candidate,
            via="search",
            entry_hash=outcome.entry_hash,
            keep_claim=outcome.state != "active",
        )
        if not written:
            logger.info("acquire.cross_seed.pair_claimed", info_hash=item.hash, tracker=tracker)
            return
        if searched:
            self._store.cross_seed.record_search(item.hash, tracker)
        if outcome.entry_hash is not None:
            self._event_bus.emit(
                CrossSeedInjected(
                    info_hash=outcome.entry_hash,
                    tracker=tracker,
                    source_tracker=tracker,
                    source_hash=item.hash,
                    save_path=item.save_path or "",
                )
            )
        self._event_bus.emit(
            CrossSeedSearched(
                info_hash=item.hash,
                tracker=tracker,
                state=outcome.state,
                entered_failure=entered_failure,
                origin_tracker=self._entry_tracker.of(item),
            )
        )

    def _reject(self, result: CrossSeedResult, rejected_id: str, tracker: str, reason: str, source_hash: str) -> None:
        """Record a per-candidate rejection AND emit its ``CrossSeedRejected`` event.

        The single owner of the reject bookkeeping that ``check`` repeated 8×
        verbatim (ACQUIRE-05): append the ``(id, tracker, reason)`` tuple to
        ``result.rejected`` and emit the matching event (emit-after-record). The
        per-site ``logger`` call stays inline — its level and extra fields vary
        by rejection cause; only the record+emit pair was identical.

        Args:
            result: The in-progress :class:`CrossSeedResult` to append to.
            rejected_id: The rejected torrent's id — ``_candidate_id(candidate)``
                for a pre-injection reject, or the ``injected_hash`` for a
                post-injection one (obligation-write / verify failure).
            tracker: The target tracker the candidate came from.
            reason: The rejection reason string (also the event ``reason``).
            source_hash: The source torrent's info-hash (the event ``source_hash``).
        """
        result.rejected.append((rejected_id, tracker, reason))
        self._event_bus.emit(
            CrossSeedRejected(
                info_hash=rejected_id,
                tracker=tracker,
                reason=reason,
                source_hash=source_hash,
            )
        )

    def sweep(self) -> SweepResult:
        """Throttled back-catalog sweep over all completed torrents (X2 — D6).

        Iterates every completed torrent via :meth:`TorrentLister.get_completed`,
        skipping the items the triage leaves alone (``triage_skip_reason``).  For each eligible torrent:

        * **Quota gate** — checks
          :meth:`~personalscraper.acquire.store._CrossSeedSubStore.daily_searches_remaining`
          against ``max_searches_per_day``; stops early when quota is exhausted.
        * Calls :meth:`check` for the torrent.
        * Only counts a **quota unit** when :meth:`check` actually searched
          (i.e. the result was NOT skipped) — one unit per source torrent,
          even when ``check()`` queries several trackers.  This is documented
          in the :class:`~personalscraper.conf.models.watch_seed.CrossSeedConfig`
          docstring: the quota is per-source-torrent sweep operation.
        * Honours ``min_delay_between_searches_s`` by sleeping between
          quota-counted ``check()`` calls (not after skipped ones, not after
          the last).

        Per-completion searches (``check()`` called standalone) are
        **quota-exempt** — only the back-catalog sweep counts toward the
        daily cap.

        Global kill-switch: when ``cross_seed.enabled`` is ``False``, returns
        immediately with all fields zero and ``quota_exhausted=False``.

        Returns:
            A :class:`SweepResult` with counts for checked, injected, and
            whether the sweep stopped early due to quota exhaustion.
        """
        # Global kill-switch.
        if not self._config.cross_seed.enabled:
            logger.info("acquire.cross_seed.sweep.skip", reason="disabled")
            return SweepResult()

        logger.info("acquire.cross_seed.sweep.started")

        checked = 0
        injected = 0
        item_errors = 0
        quota_exhausted = False
        max_per_day = self._config.cross_seed.max_searches_per_day
        delay = self._config.cross_seed.min_delay_between_searches_s
        need_sleep = False  # Set after a quota-counted check(); never cleared.

        try:
            completed = scoped(self._lister.get_completed(), self._config.torrent.active_scope())
        except Exception as exc:  # noqa: BLE001 — fail-soft, logged
            logger.error(
                "acquire.cross_seed.sweep.lister_error",
                error=str(exc),
            )
            return SweepResult(lister_failed=True)

        scope = self._config.torrent.active_scope()
        for item in completed:
            # Skip what the triage leaves alone (cheap tag check — avoids wasted check() call).
            if triage_skip_reason(item, scope) is not None:
                continue

            # Quota gate — stop if no daily searches remain.
            remaining = self._store.cross_seed.daily_searches_remaining(max_per_day)
            if remaining <= 0:
                quota_exhausted = True
                logger.info(
                    "acquire.cross_seed.sweep.quota_exhausted",
                    checked=checked,
                    injected=injected,
                    max_per_day=max_per_day,
                )
                break

            # Honour inter-search delay between quota-counted calls.
            if need_sleep:
                self._sleep(delay)

            try:
                result = self.check(item.hash)
            except Exception as exc:  # per-item isolation
                logger.error(
                    "acquire.cross_seed.sweep_item_error",
                    info_hash=item.hash,
                    error=str(exc),
                    exc_info=True,
                )
                item_errors += 1
                # Consume quota + set sleep even on error — the search was
                # attempted and the throttle must hold (throttle-hole fix:
                # per-item errors used to bypass both, allowing an unbounded
                # fast-iterate error loop with no inter-call delay).
                self._store.cross_seed.increment_daily_count()
                need_sleep = True
                continue
            checked += 1
            injected += len(result.injected)

            if not result.skipped:
                # Count ONE quota unit per source torrent that was actually
                # searched (even if check() queried several trackers).
                self._store.cross_seed.increment_daily_count()
                need_sleep = True
            # If skipped, need_sleep stays as-is — no sleep before the next item.

        logger.info(
            "acquire.cross_seed.sweep.finished",
            checked=checked,
            injected=injected,
            item_errors=item_errors,
            quota_exhausted=quota_exhausted,
        )
        return SweepResult(
            checked=checked,
            injected=injected,
            quota_exhausted=quota_exhausted,
            item_errors=item_errors,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _find_completed(self, info_hash: str) -> TorrentItem | None:
        """Return the completed :class:`TorrentItem` for *info_hash*, or ``None``.

        Args:
            info_hash: V1 info-hash to locate.

        Returns:
            The matching :class:`TorrentItem` if found in completed torrents,
            else ``None``.
        """
        try:
            completed = scoped(self._lister.get_completed(), self._config.torrent.active_scope())
        except Exception as exc:  # noqa: BLE001 — fail-soft, logged
            logger.warning(
                "acquire.cross_seed.lister_error",
                info_hash=info_hash,
                error=str(exc),
            )
            return None
        for item in completed:
            if item.hash == info_hash:
                return item
        return None

    def _resolve_origin(self, item: TorrentItem) -> str | None:
        """Resolve the tracker *item* came from: by its tags, then by its announce host.

        Args:
            item: The source :class:`TorrentItem`.

        Returns:
            The origin tracker name, or ``None`` if unresolved.
        """
        origin = self._entry_tracker.of(item)
        if origin is None:
            logger.warning(
                "acquire.cross_seed.origin_unresolved",
                info_hash=item.hash,
                tags=item.tags,
            )
        return origin

    def _eligible_trackers(self, origin: str | None) -> list[str]:
        """Return ordered list of eligible target tracker names.

        A tracker is eligible when it is enabled, has ``cross_seed=True``,
        and is not the origin tracker.  Order follows the configured
        ``tracker.priority`` list.

        Args:
            origin: The origin tracker name, or ``None``.

        Returns:
            Ordered list of eligible tracker names.
        """
        providers = self._config.tracker.providers
        eligible: list[str] = []
        for name in self._config.tracker.priority:
            provider_cfg = providers.get(name)
            if provider_cfg is None:
                continue
            if not provider_cfg.enabled:
                continue
            if not provider_cfg.cross_seed:
                continue
            if name == origin:
                continue
            eligible.append(name)
        return eligible

    def _inject(self, torrent_bytes: bytes, save_path: str) -> str:
        """Inject a candidate, filed under the active scope's category and tags when there is one.

        Same convention as a scoped grab: the scope's ``category``, with its ``cross_seed_tags`` (the
        instance tags, ``seed-only`` so its own triage skips it, ``seed-pure`` per the v0 flag). Without a
        scope the call is the plain injection, no category and no tags, and the client is not asked
        about the hash.

        Under a scope the client is shared, and an injection of a hash it already holds is idempotent:
        the torrent would be rechecked, then deleted if it failed to verify under this instance's
        category. So the rule of a scoped grab applies (``_scope_refusal``): a hash the client holds
        outside the scope's category is never injected, rechecked nor deleted.

        A scoped injection also needs the scope's category to exist (``category_refusal``; a client
        without categories keeps today's path). The category's own save path is not checked: the
        injection sends an explicit *save_path*, which is what decides where the data lands, so
        that one must lie under the scope's ``download_root``.

        Args:
            torrent_bytes: Raw ``.torrent`` bytes of the candidate.
            save_path: The source torrent's save directory.

        Returns:
            The info-hash of the injected torrent.

        Raises:
            _ScopeRefusal: Under a scope, the category is missing (``category_missing``), *save_path*
                is outside the scope's ``download_root`` (``save_path_outside_root``), the candidate's
                hash cannot be derived (``hash_underivable``) or is held outside the scope's category
                (``shared_hash``); nothing was sent to the client.
        """
        scope = self._config.torrent.active_scope()
        if scope is None:
            return self._injector.inject(torrent_bytes, save_path=save_path, recheck=True, paused=True)
        category_reason = category_refusal(self._injector, scope, check_save_path=False)
        if category_reason is not None:
            raise _ScopeRefusal(category_reason)
        if not is_under_download_root(save_path, scope):
            logger.warning(
                "acquire.cross_seed.save_path_outside_root",
                save_path=save_path,
                download_root=str(scope.download_root),
            )
            raise _ScopeRefusal("save_path_outside_root")
        try:
            candidate_hash = _bencode_info_hash(torrent_bytes).lower()
        except ValueError:
            logger.warning("acquire.cross_seed.hash_underivable", category=scope.category)
            raise _ScopeRefusal("hash_underivable") from None
        held = self._lister.get_by_hashes({candidate_hash})
        if any(h.hash.lower() == candidate_hash and h.category != scope.category for h in held):
            logger.info("acquire.cross_seed.shared_hash", info_hash=candidate_hash, category=scope.category)
            raise _ScopeRefusal("shared_hash")
        return self._injector.inject(
            torrent_bytes,
            save_path=save_path,
            recheck=True,
            paused=True,
            category=scope.category,
            tags=scope.cross_seed_tags,
        )

    def _cross_seed_tags(self) -> list[str]:
        """Return the tags a verified cross-seed is given.

        Unscoped, ``seed-pure`` (the v0 rule). Under a scope, the scope's cross-seed tags (instance
        tags, ``seed-only``, and ``seed-pure`` while ``v0_seed_pure`` is on): the injection already
        carries them, and tagging again covers a client that dropped tags on a duplicate add.

        Returns:
            The tags to add to the injected torrent.
        """
        scope = self._config.torrent.active_scope()
        return [SEED_PURE] if scope is None else list(scope.cross_seed_tags)

    def _verify_injection(self, injected_hash: str) -> str | None:
        """Poll until *injected_hash* appears verified or the configurable timeout.

        Args:
            injected_hash: The info-hash of the injected torrent.

        Returns:
            ``None`` when the injection was verified (progress >= 1.0).
            A rejection reason string otherwise:

            * ``"verify_timeout"`` — the ``verify_timeout_s`` deadline
              passed without a definitive verdict.  The recheck may still
              be running, or may have finished with a non-1.0 progress that
              the current poll cannot observe — we cannot distinguish with
              the data available from ``get_completed()``.
            * ``"recheck_failed"`` — **reserved** for a future poll
              observation of a definitive check-failed state (e.g. torrent
              present, progress stuck, and qBit reports the recheck
              finished).  Not reachable with the current ``progress``-only
              poll; all timeouts return ``"verify_timeout"``.
        """
        timeout_s = self._config.cross_seed.verify_timeout_s
        deadline = self._clock() + timeout_s
        while self._clock() < deadline:
            try:
                completed = scoped(self._lister.get_completed(), self._config.torrent.active_scope())
            except Exception as exc:  # noqa: BLE001 — fail-soft poll error
                logger.warning(
                    "acquire.cross_seed.verify_poll_error",
                    injected_hash=injected_hash,
                    error=str(exc),
                )
                self._sleep(_VERIFY_POLL_INTERVAL_S)
                continue
            for item in completed:
                if item.hash == injected_hash and item.progress >= 1.0:
                    return None
            self._sleep(_VERIFY_POLL_INTERVAL_S)
        logger.warning(
            "acquire.cross_seed.verify_timeout",
            injected_hash=injected_hash,
            timeout_s=timeout_s,
        )
        return "verify_timeout"

    def _write_obligation(self, injected_hash: str, tracker: str, source_item: TorrentItem) -> None:
        """Write a :class:`SeedObligation` for the verified cross-seed injection.

        Raises the original exception on store write failure so the caller
        can abort finalization (delete the injection, reject the candidate)
        rather than silently seeding with no obligation row (hit-and-run risk).
        The caller is responsible for logging the ERROR with the H&R consequence.

        Obligation fields (D10): ``source_tracker`` is the *target* tracker
        (where the cross-seed was injected), ``min_seed_time_s`` /
        ``min_ratio`` are read from that tracker's
        :class:`TrackerEconomyConfig`, defaulting to 0 when absent (same
        convention as the delete authority). ``cross_seed_of`` is the source
        torrent's hash: the origin this copy was cross-seeded from.

        Args:
            injected_hash: The info-hash of the injected torrent.
            tracker: The target tracker name.
            source_item: The source :class:`TorrentItem` (for content path).

        Raises:
            Exception: The store write error, re-raised for the caller to handle.
        """
        provider_cfg = self._config.tracker.providers.get(tracker)
        economy = provider_cfg.economy if provider_cfg else None
        min_seed_time_s = economy.min_seed_time if economy else 0
        min_ratio = economy.min_ratio if economy else 0.0

        dispatched_path = str(source_item.content_path) if source_item.content_path else source_item.save_path

        obligation = SeedObligation(
            info_hash=injected_hash,
            source_tracker=tracker,
            min_seed_time_s=min_seed_time_s,
            min_ratio=min_ratio,
            added_at=int(_time_module.time()),
            dispatched_path=dispatched_path,
            cross_seed_of=source_item.hash,
        )
        self._store.seed.add(obligation)


__all__ = ["CrossSeedResult", "CrossSeedService", "SweepResult"]

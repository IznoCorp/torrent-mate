"""Cross-seeding engine — thin orchestration over RP10a+b + existing ports.

This module lives in ``acquire/`` per DESIGN §Architecture: it depends
downward on ``api/`` ports + ``acquire.db``, never importing triage packages.
"""

from __future__ import annotations

import time as _time_module
from collections.abc import Callable, Collection, Mapping
from typing import TYPE_CHECKING, Final, cast

from personalscraper.acquire._cross_seed_injection import CrossSeedInjection, PairOutcome, Placement
from personalscraper.acquire._cross_seed_quota import take_search_turn
from personalscraper.acquire._cross_seed_support import (
    CrossSeedResult,
    SweepResult,
    _build_local_layout,
    _candidate_id,
    _media_type_for,
    _searched_name,
    same_files,
)
from personalscraper.acquire.domain import CrossSeedReason, CrossSeedWrite
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.events import CrossSeedInjected, CrossSeedRejected, CrossSeedSearched
from personalscraper.acquire.title_ids import AcquireTitleIds, TitleIds
from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent._base import (
    TorrentItem,
    _bencode_info_hash,
    parse_torrent_layout,
    scoped,
    triage_skip_reason,
)
from personalscraper.api.torrent._layout import MatchVerdict, TorrentLayout, structural_match
from personalscraper.api.tracker._errors import TorrentFetchError, TrackerAuthError
from personalscraper.api.tracker._fetch import resolve_source
from personalscraper.core._contracts import CircuitOpenError
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._dedup import SearchOutcome
    from personalscraper.acquire.publication import PublicationClient, PublicationService
    from personalscraper.acquire.publication_sheet import FileStreams, SheetMediumReader
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.api._contracts import MediaType
    from personalscraper.api.torrent._contracts import (
        TorrentController,
        TorrentInjector,
        TorrentLister,
        TorrentTagger,
    )
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.api.tracker._publish import TorrentPublisher
    from personalscraper.api.tracker._registry import TrackerRegistry
    from personalscraper.conf.models.config import Config

logger = get_logger(__name__)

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
        # A publication's two, which its service writes on the pair.
        "creation_failed",
        "publish_failed",
    }
)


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
        _wall_clock: Epoch clock the shared search delay and quota day are read on (default:
            :func:`time.time`).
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
        wall_clock: Callable[[], float] = _time_module.time,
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
            wall_clock: Epoch clock callable (injectable for tests).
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
        self._wall_clock = wall_clock
        self._title_ids = title_ids or AcquireTitleIds(store)
        self._switches: Callable[[], Config] = lambda: self._config
        self._entry_tracker = EntryTracker(config)

    def use_title_ids(self, title_ids: TitleIds) -> None:
        """Name the torrents' titles by *title_ids* from now on.

        For a caller that holds what the composition of the engine does not: the tunnels of ``app.db``.

        Args:
            title_ids: The title keys the title exclusions are read by.
        """
        self._title_ids = title_ids

    def use_switches(self, switches: Callable[[], Config]) -> None:
        """Read the trackers' cross-seed switches by *switches* from now on, not as they were at the start.

        Args:
            switches: The configuration with its cross-seed switches as the files say them now.
        """
        self._switches = switches

    def check(
        self,
        info_hash: str,
        *,
        trackers: Collection[str] | None = None,
        by_hand: bool = False,
        release_name: str | None = None,
    ) -> CrossSeedResult:
        """Cross-seed one torrent on every tracker still due (X1 — D3, K6 DESIGN § 2.2).

        Implements the DESIGN §"Cross-seed engine flow":

        1. Global kill-switch check.
        2. Settle the attempts a dead process left; locate source torrent via
           :meth:`TorrentLister.get_completed`.
        3. Skip a torrent the triage leaves alone (``triage_skip_reason``):
           ``SEED_PURE`` unscoped; under a scope, a torrent that is not the
           instance's and an own ``seed-only`` cross-seed.
        4. Read local layout via :meth:`TorrentInjector.list_files` +
           :meth:`TorrentInjector.properties`.
        5. Take the trackers still due (:meth:`due_trackers`).
        6. Wait out the shared delay and count one unit of the daily quota
           (:func:`~personalscraper.acquire._cross_seed_quota.take_search_turn`); with the quota
           spent the torrent is skipped as ``quota_spent``. A torrent skipped earlier costs nothing.
        7. Search candidates by release name, on those trackers alone.
        8. On each tracker, try its candidates until one verifies: fetch → parse → structural_match →
           claim → inject → verify → obligation + resume + tag
           (:class:`~personalscraper.acquire._cross_seed_injection.CrossSeedInjection`). The pair's
           outcome is written, then the search history, then the event.

        A tracker that did not answer is left as it was and not recorded, so the next pass asks again;
        a hand search writes it ``error`` / ``fetch_failed`` instead.

        Args:
            info_hash: V1 info-hash of the completed source torrent.
            trackers: The only trackers this pass may search, among the due ones; ``None`` for all.
            by_hand: A person asked: the re-search window is ignored, nothing else is.
            release_name: The name to search under; ``None`` reads the client's display name,
                less the extension of a single file.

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

        # 2. Settle what a dead process left, then locate the source TorrentItem.
        injection = self.injection()
        with injection.locks:
            injection.settle_attempts(self._settle)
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

        # 4. Read local layout; a torrent no check can search is skipped here.
        local_layout = self._local_layout(item)
        if isinstance(local_layout, str):
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason=local_layout)
            result.skipped = True
            result.skip_reason = local_layout
            return result

        # 5. The trackers still due.
        name = release_name or _searched_name(item.name, local_layout)
        media_type = _media_type_for(name)
        due, skip_reason = self._due(item, media_type, trackers=trackers, by_hand=by_hand)
        if skip_reason is not None:
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason=skip_reason)
            result.skipped = True
            result.skip_reason = skip_reason
            return result

        # 6. Every search takes its turn, whoever asked: one unit per torrent, whatever the trackers.
        if not take_search_turn(
            self._store.cross_seed, self._config.cross_seed, wall_clock=self._wall_clock, sleep=self._sleep
        ):
            logger.info("acquire.cross_seed.skip", info_hash=info_hash, reason="quota_spent")
            result.skipped = True
            result.skip_reason = "quota_spent"
            return result

        # 7. One search by release name (D7 — strongest signal), on the due trackers alone.
        search: SearchOutcome = self._registry.search_candidates(name, media_type, only=due)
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

        # 8. Every due tracker, each to its own outcome. ``held`` are the entries this origin already
        # has in the client, and the origins it is itself the cross-seed of: none is a candidate again.
        held = {info_hash.lower()} | self._copied_from(info_hash)
        held.update(p.entry_hash for p in self._store.cross_seed_pairs.of_source(info_hash) if p.entry_hash)
        origin_tracker = self._entry_tracker.of(item)
        for tracker in due:
            if tracker in answered:
                candidates = candidates_by_provider.get(tracker, [])
                # The claim's lock is held until the outcome is written.
                with injection.locks:
                    outcome = self._try_tracker(result, injection, item, local_layout, tracker, candidates, held)
                    if outcome is not None:
                        result.searched.add(tracker)
                        self._settle(item.hash, tracker, item.save_path, outcome, origin_tracker)
            elif by_hand and tracker in errored:
                # The person who asked gets an answer; no search ran, so none is recorded.
                failed = PairOutcome("error", "fetch_failed")
                self._settle(item.hash, tracker, item.save_path, failed, origin_tracker, searched=False)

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
        the medium (so not held off by a failure) and not the origin's. A pair that is active, that has
        an open draft, or is excluded (itself, or its title) is not due; nor, unless *by_hand*, is one
        searched within ``exclude_recent_search_days``. The engine's own switch is not read here.

        Args:
            item: The origin torrent.
            trackers: Narrows the answer to those names; ``None`` for all.
            by_hand: A person asked: the re-search window is ignored.

        Returns:
            The due tracker names.
        """
        return self._due(item, _media_type_for(item.name), trackers=trackers, by_hand=by_hand)[0]

    def backlog(self, limit: int, *, asked: Collection[str] = ()) -> list[str]:
        """Return the next torrents of the back-catalogue a check would search (K6 DESIGN § 2.6).

        Never searched first, then the oldest search first. A torrent is taken when the triage keeps it,
        a tracker is due and its layout can be read: one a check skips records no search, so taken it
        would head the list at every pass. Nothing is searched and no quota is read.

        Args:
            limit: How many at most.
            asked: Lower-case hashes already asked of a check, left out.

        Returns:
            Their info-hashes, as the client names them.

        Raises:
            Exception: The last failure, when something failed and no torrent could be read at all.
        """
        scope = self._config.torrent.active_scope()
        completed = scoped(self._lister.get_completed(), scope)
        last = self._store.cross_seed.last_searches()
        chosen: list[str] = []
        failure: Exception | None = None
        read = False
        for item in sorted(completed, key=lambda one: last.get(one.hash.lower(), 0.0)):
            if len(chosen) >= limit:
                break
            if item.hash.lower() in asked or triage_skip_reason(item, scope) is not None:
                continue
            try:
                if not self.due_trackers(item):
                    continue
                layout = self._local_layout(item)
            except Exception as exc:  # noqa: BLE001 — one torrent never costs the others their pass
                failure = exc
                logger.warning("acquire.cross_seed.backlog_item_error", info_hash=item.hash, error=str(exc))
                continue
            read = True
            if not isinstance(layout, str):
                chosen.append(item.hash)
        if failure is not None and not read:
            raise failure
        return chosen

    def _local_layout(self, item: TorrentItem) -> TorrentLayout | str:
        """Read the origin's layout, or why no candidate can be compared with it.

        Args:
            item: The origin torrent.

        Returns:
            Its layout; else the skip reason: ``no_piece_size``, ``v2_hybrid`` (a non-v1 torrent never
            matches under v1 semantics) or ``no_save_path`` (D10: an injection seeds from the origin's
            data directory).
        """
        layout = _build_local_layout(self._injector, item)
        if layout is None:
            return "no_piece_size"
        if layout.meta_version != 1:
            return "v2_hybrid"
        if not item.save_path:
            return "no_save_path"
        return layout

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
        # A draft holds the pair's one attempt: a search could only spend quota.
        origin = item.hash.lower()
        drafted = {d.tracker for d in self._store.publications.open_drafts() if d.source_hash == origin}
        keys = self._title_ids.keys_of(item.hash)
        days = self._config.cross_seed.exclude_recent_search_days
        recent = {t for t in targets if self._store.cross_seed.was_searched_recently(item.hash, t, days)}
        due = [
            t
            for t in targets
            if t not in active | drafted and not pairs.is_excluded(item.hash, t, keys) and (by_hand or t not in recent)
        ]
        if due:
            return due, None
        all_recent = bool(targets) and not by_hand and recent.issuperset(targets)
        return [], "all_excluded_recent" if all_recent else "nothing_due"

    def _copied_from(self, info_hash: str) -> set[str]:
        """Return the hashes this torrent is itself a cross-seed of, however far.

        Torrents the operator grabbed with the same files on several trackers could adopt each other in a
        ring: every one would then read as a copy and none as an origin.

        Args:
            info_hash: The origin of this pass.

        Returns:
            Their lower-case hashes.
        """
        found: set[str] = set()
        wanted = [info_hash]
        while wanted:
            for pair in self._store.cross_seed_pairs.by_entry(wanted.pop()):
                if pair.source_hash not in found:
                    found.add(pair.source_hash)
                    wanted.append(pair.source_hash)
        return found

    def publication_service(
        self,
        *,
        publishers: Callable[[EventBus], Mapping[str, TorrentPublisher]],
        medium: Callable[[ConcreteAcquireStore], SheetMediumReader],
        streams: FileStreams,
        read_config: Callable[[], Config],
    ) -> PublicationService:
        """Compose the publication service over the engine's own dependencies.

        It reads the title exclusions by the same keys as the engine, those of :meth:`use_title_ids`.

        Args:
            publishers: Builds a publisher per tracker over the engine's event bus.
            medium: Builds what names an origin's medium over the engine's store.
            streams: Reads a file's headers.
            read_config: Reads the configuration as it is now.

        Returns:
            The service.
        """
        from personalscraper.acquire.publication import PublicationService  # noqa: PLC0415 — it imports this module's

        return PublicationService(
            cross_seed=self,
            registry=self._registry,
            # The engine is built only over a client that can inject, which is one that can publish.
            client=cast("PublicationClient", self._lister),
            publishers=publishers(self._event_bus),
            medium=medium(self._store),
            streams=streams,
            store=self._store,
            read_config=read_config,
            event_bus=self._event_bus,
            title_ids=self._title_ids,
            clock=self._clock,
            sleep=self._sleep,
            wall_clock=self._wall_clock,
        )

    def injection(self) -> CrossSeedInjection:
        """Build the client side of one pass on the engine's current dependencies."""
        return CrossSeedInjection(
            lister=self._lister,
            injector=self._injector,
            controller=self._controller,
            tagger=self._tagger,
            store=self._store,
            config=self._config,
            event_bus=self._event_bus,
            title_ids=self._title_ids,
            entry_tracker=self._entry_tracker,
            clock=self._clock,
            sleep=self._sleep,
            switches=self._switches,
        )

    def _try_tracker(
        self,
        result: CrossSeedResult,
        injection: CrossSeedInjection,
        item: TorrentItem,
        local_layout: TorrentLayout,
        tracker: str,
        candidates: list[TrackerResult],
        held: set[str],
    ) -> PairOutcome | None:
        """Try one tracker's candidates until one verifies.

        Args:
            result: The pass's result, which takes the injection or the rejections.
            injection: The client side of the pass.
            item: The origin torrent.
            local_layout: The origin's file layout.
            tracker: The tracker.
            candidates: Its search results.
            held: Lower-case hashes the client already holds for this origin; a new entry is added.

        Returns:
            ``active`` on the first verified candidate; ``stopped`` when the pair was excluded or its
            tracker switched off during its check; ``noMatch`` with no candidate; else ``error`` with the
            last failure, or the last mismatch when nothing failed. ``None`` leaves the pair to what holds it.
        """
        if not candidates:
            logger.debug("acquire.cross_seed.no_candidates", info_hash=item.hash, tracker=tracker)
            return PairOutcome("noMatch")
        failed: PairOutcome | None = None
        mismatched: PairOutcome | None = None
        for candidate in candidates:
            placement = self._try_candidate(result, injection, item, local_layout, tracker, candidate, held)
            if placement.stopped:
                return PairOutcome("stopped")
            if placement.entry_hash is not None:
                held.add(placement.entry_hash.lower())
                return PairOutcome(
                    "active", candidate=candidate.title, entry_hash=placement.entry_hash, added=placement.added
                )
            if placement.reason is None:
                return None
            stored = _STORED_REFUSALS.get(placement.reason, cast("CrossSeedReason", placement.reason))
            refused = PairOutcome("error", stored, candidate.title)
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
        injection: CrossSeedInjection,
        item: TorrentItem,
        local_layout: TorrentLayout,
        tracker: str,
        candidate: TrackerResult,
        held: set[str],
    ) -> Placement:
        """Download, compare and, on a match, place one candidate.

        Args:
            result: The pass's result, which takes the injection or the rejection.
            injection: The client side of the pass.
            item: The origin torrent.
            local_layout: The origin's file layout.
            tracker: The tracker the candidate comes from.
            candidate: The search result.
            held: Lower-case hashes the client already holds for this origin, never injected again.

        Returns:
            What became of the candidate.
        """
        info_hash = item.hash

        def rejected(rejected_id: str, reason: str) -> Placement:
            """Record the rejection and hand its code back."""
            self._reject(result, rejected_id, tracker, reason, info_hash)
            return Placement(reason=reason)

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

        # Said before anything refuses the candidate: a publication must know the files are there.
        if same_files(local_layout, candidate_layout):
            result.same_files.add(tracker)

        # The hash is computed before anything is sent. Self-candidate guard: a candidate whose v1
        # info-hash the client already holds for this origin (the origin itself, cross-posted byte for
        # byte, or the entry of another tracker's pair) is never injected.
        candidate_hash: str | None = None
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

        # MATCH → the client side: left alone, adopted, or injected and checked.
        placement = injection.place(item, tracker, source.file_bytes, candidate_hash)
        if placement.reason is not None:
            rejected_id = placement.injected_hash or _candidate_id(candidate)
            self._reject(result, rejected_id, tracker, placement.reason, info_hash)
        elif placement.entry_hash is not None and placement.added:
            result.injected.append(placement.entry_hash)
        return placement

    def _settle(
        self,
        source_hash: str,
        tracker: str,
        save_path: str,
        outcome: PairOutcome,
        origin_tracker: str | None,
        *,
        searched: bool = True,
    ) -> None:
        """Write a pair's outcome, then the search history, then the events.

        An outcome that injected nothing leaves a pair that is active, or that another process claimed,
        as it is, and says nothing of it. A ``stopped`` pair is already written. The write itself says
        whether the pair entered a failure, which the event carries.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
            save_path: The data directory the pair shares.
            outcome: What the pass or the settlement found.
            origin_tracker: The tracker the origin torrent runs on, ``None`` when nothing says it.
            searched: The tracker answered the search, which the re-search window counts.
        """
        written: CrossSeedWrite | None = None
        if outcome.state != "stopped":
            adopted = outcome.state == "active" and not outcome.added
            if adopted and outcome.entry_hash is not None:
                # Taken from another origin's pair, which injected it: not the operator's own torrent.
                holders = self._store.cross_seed_pairs.by_entry(outcome.entry_hash)
                adopted = not any(one.state == "active" and not one.adopted for one in holders)
            written = self._store.cross_seed_pairs.write_outcome(
                source_hash,
                tracker,
                state=outcome.state,
                at=_time_module.time(),
                reason=outcome.reason,
                candidate=outcome.candidate,
                via="search",
                entry_hash=outcome.entry_hash,
                keep_claim=not outcome.added,
                failures=_FAILURES,
                adopted=adopted,
            )
            if not written:
                logger.info("acquire.cross_seed.pair_claimed", info_hash=source_hash, tracker=tracker)
                return
        if searched:
            self._store.cross_seed.record_search(source_hash, tracker)
        if outcome.added and outcome.entry_hash is not None:
            self._event_bus.emit(
                CrossSeedInjected(
                    info_hash=outcome.entry_hash,
                    tracker=tracker,
                    source_tracker=tracker,
                    source_hash=source_hash,
                    save_path=save_path,
                )
            )
        self._event_bus.emit(
            CrossSeedSearched(
                info_hash=source_hash,
                tracker=tracker,
                state=outcome.state,
                entered_failure=outcome.reason if written is CrossSeedWrite.ENTERED_FAILURE else None,
                origin_tracker=origin_tracker,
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
        skipping the items the triage leaves alone (``triage_skip_reason``), and
        calls :meth:`check` for each.  The sweep counts and waits nothing itself:
        :meth:`check` takes each search's turn on the shared quota and delay.  It
        stops at the first torrent :meth:`check` skips as ``quota_spent``.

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
                continue

            if result.skip_reason == "quota_spent":
                quota_exhausted = True
                logger.info(
                    "acquire.cross_seed.sweep.quota_exhausted",
                    checked=checked,
                    injected=injected,
                    max_per_day=self._config.cross_seed.max_searches_per_day,
                )
                break
            checked += 1
            injected += len(result.injected)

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


__all__ = ["CrossSeedResult", "CrossSeedService", "SweepResult"]

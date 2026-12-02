"""Cross-seeding engine — thin orchestration over RP10a+b + existing ports.

This module lives in ``acquire/`` per DESIGN §Architecture: it depends
downward on ``api/`` ports + ``acquire.db``, never importing triage packages.
"""

from __future__ import annotations

import time as _time_module
from collections.abc import Callable
from typing import TYPE_CHECKING

from personalscraper.acquire._cross_seed_support import (
    CrossSeedResult,
    SweepResult,
    _candidate_id,
    _media_type_for,
    _normalize_qbit_files,
)
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import CrossSeedInjected, CrossSeedRejected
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
    from personalscraper.acquire.store import ConcreteAcquireStore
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
        _event_bus: In-process event bus — ``CrossSeedInjected`` and
            ``CrossSeedRejected`` are emitted unconditionally per the
            emit-after-persist convention.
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

    def check(self, info_hash: str) -> CrossSeedResult:
        """Per-completion cross-seed for a single torrent (X1 — D3).

        Implements the DESIGN §"Cross-seed engine flow":

        1. Global kill-switch check.
        2. Locate source torrent via :meth:`TorrentLister.get_completed`.
        3. Skip a torrent the triage leaves alone (``triage_skip_reason``):
           ``SEED_PURE`` unscoped; under a scope, another instance's or an
           untagged torrent and an own ``seed-only`` cross-seed.
        4. Read local layout via :meth:`TorrentInjector.list_files` +
           :meth:`TorrentInjector.properties`.
        5. Determine eligible target trackers (``cross_seed=true``, enabled,
           not origin, not recently searched).
        6. Search candidates by release name via
           :meth:`TrackerRegistry.search_candidates`, grouped by provider.
        7. For each candidate: fetch → parse → structural_match → inject →
           verify → resume + tag + obligation.

        Args:
            info_hash: V1 info-hash of the completed source torrent.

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
        local_layout = self._build_local_layout(item)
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

        # 5. Determine eligible target trackers, excluding origin + recently searched.
        origin_tracker = self._resolve_origin(item)
        eligible = self._eligible_trackers(origin_tracker)
        exclude_days = self._config.cross_seed.exclude_recent_search_days
        remaining = [
            t for t in eligible if not self._store.cross_seed.was_searched_recently(info_hash, t, exclude_days)
        ]

        # 5b. Scope remaining to trackers actually queryable for this media type.
        # _eligible_trackers uses the flat media-type-AGNOSTIC priority list, but
        # search_candidates honours the per-media-type priority_by_media_type
        # override.  A tracker in eligible but absent from the per-media-type
        # override is not a target for this media type — crossing it off
        # remaining prevents a perpetual re-search storm where a never-queried
        # tracker keeps remaining non-empty, the all_excluded_recent
        # short-circuit never fires, and check() runs a full network search on
        # every call.
        media_type = _media_type_for(item.name)
        queryable = self._registry.queryable_for(str(media_type))
        not_queryable = [t for t in remaining if t not in queryable]
        if not_queryable:
            for tracker in not_queryable:
                logger.debug(
                    "cross_seed_tracker_not_queryable_for_type",
                    tracker=tracker,
                    media_type=str(media_type),
                )
            remaining = [t for t in remaining if t in queryable]

        if not remaining:
            # Distinguish two emptiness causes (observability polish, phase 13):
            # (a) all_excluded_recent — there ARE queryable trackers in
            #     eligible but they were excluded by the recent-search
            #     window (the storm-prevention path from 12.1).
            # (b) not_queryable_for_media_type — NO eligible tracker is
            #     queryable for this media type at all (the per-media-type
            #     priority override dropped them all).
            eligible_queryable = any(t in queryable for t in eligible)
            reason = "all_excluded_recent" if eligible_queryable else "not_queryable_for_media_type"
            logger.info(
                "acquire.cross_seed.skip",
                info_hash=info_hash,
                reason=reason,
                eligible_count=len(eligible),
            )
            result.skipped = True
            result.skip_reason = reason
            return result

        # 6. Search candidates by release name (D7 — strongest signal).
        # The registry does not support per-tracker restriction, so we search
        # all managed trackers once and group results by provider.
        search_outcome = self._registry.search_candidates(item.name, media_type)
        candidates_by_provider: dict[str, list[TrackerResult]] = {}
        for r in search_outcome.results:
            candidates_by_provider.setdefault(r.provider, []).append(r)

        # Record search history ONLY for trackers that were actually queried
        # AND succeeded.  A tracker absent from queried_names was never
        # reached (not in the per-media-type priority override, or its
        # client was None) — recording it as "searched" would produce a
        # false 3-day lockout.  An errored tracker is NOT recorded — retry
        # is possible on the next check (within the exclude_recent_search_days
        # window).  A tracker that succeeded but returned zero hits IS
        # recorded (no candidates for the exclude window = don't re-search
        # the same query fruitlessly).
        errored_names = set(search_outcome.errored_names)
        queried_set = set(search_outcome.queried_names)
        for tracker in remaining:
            if tracker in queried_set and tracker not in errored_names:
                self._store.cross_seed.record_search(info_hash, tracker)

        if errored_names:
            logger.warning(
                "acquire.cross_seed.search_partial_outage",
                info_hash=info_hash,
                errored_trackers=sorted(errored_names),
            )

        # 7. Per-tracker → per-candidate loop.
        # ONE injection per source torrent max (first match wins).
        for tracker in remaining:
            candidates = candidates_by_provider.get(tracker, [])
            if not candidates:
                logger.debug("acquire.cross_seed.no_candidates", info_hash=info_hash, tracker=tracker)
                continue

            for candidate in candidates:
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
                    self._reject(result, _candidate_id(candidate), tracker, "fetch_failed", info_hash)
                    continue

                # Cross-seed only works with .torrent file bytes (not magnets).
                if source.file_bytes is None:
                    logger.debug(
                        "acquire.cross_seed.rejected",
                        info_hash=info_hash,
                        tracker=tracker,
                        reason="magnet_not_supported",
                    )
                    self._reject(result, _candidate_id(candidate), tracker, "magnet_not_supported", info_hash)
                    continue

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
                    self._reject(result, _candidate_id(candidate), tracker, "parse_failed", info_hash)
                    continue

                # Self-candidate guard: compute the candidate's v1 info-hash
                # and reject when it equals the source info_hash.  This covers
                # byte-identical same-hash releases cross-posted on other
                # trackers (injecting the same hash is always a no-op at best
                # and a recheck/delete hazard at worst) and the case where the
                # origin tracker is unresolvable and the search returns the
                # source torrent itself.
                # Wrapped in try/except ValueError — proceed without the guard
                # but log hash_uncomputable (belt-and-braces delete guard below
                # still protects against self-deletion when inject returns the
                # source hash).
                try:
                    candidate_hash = _bencode_info_hash(source.file_bytes)
                except ValueError:
                    logger.debug(
                        "acquire.cross_seed.hash_uncomputable",
                        info_hash=info_hash,
                        tracker=tracker,
                    )
                else:
                    if candidate_hash.lower() == info_hash.lower():
                        logger.info(
                            "acquire.cross_seed.rejected",
                            info_hash=info_hash,
                            tracker=tracker,
                            reason="self_candidate",
                        )
                        self._reject(result, _candidate_id(candidate), tracker, "self_candidate", info_hash)
                        continue

                # Structural match — strict full-match only (D4).
                verdict = structural_match(local_layout, candidate_layout)
                if verdict != MatchVerdict.MATCH:
                    logger.debug(
                        "acquire.cross_seed.rejected",
                        info_hash=info_hash,
                        tracker=tracker,
                        reason=verdict.value,
                    )
                    self._reject(result, _candidate_id(candidate), tracker, verdict.value, info_hash)
                    continue

                # MATCH → inject → verify → resume + tag + obligation.
                try:
                    injected_hash = self._inject(source.file_bytes, item.save_path)
                except _ScopeRefusal as refusal:
                    # Nothing was sent: the client is left exactly as it was.
                    self._reject(result, _candidate_id(candidate), tracker, refusal.reason, info_hash)
                    continue
                except (ValueError, ApiError) as exc:
                    logger.warning(
                        "acquire.cross_seed.rejected",
                        info_hash=info_hash,
                        tracker=tracker,
                        reason="inject_failed",
                        error=str(exc),
                        exc_info=True,
                    )
                    self._reject(result, _candidate_id(candidate), tracker, "inject_failed", info_hash)
                    continue

                verify_failure = self._verify_injection(injected_hash)
                if verify_failure is None:
                    # D10 — write-then-resume finalization:
                    # (i) persist obligation FIRST (abort on failure);
                    # (ii) resume (log but keep obligation on failure);
                    # (iii) tag (best-effort); (iv) emit event.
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
                        # Belt-and-braces: guard the delete when injected_hash
                        # equals the source info_hash (self-candidate that
                        # slipped through the early guard because
                        # _bencode_info_hash raised ValueError →
                        # hash_uncomputable, or qBit Conflict409 dedup
                        # returned the source hash).  Deleting the source
                        # torrent itself would be a catastrophic data-loss
                        # bug.  The same guard also exists in the
                        # verify-failure branch below.
                        if injected_hash.lower() == info_hash.lower():
                            logger.error(
                                "acquire.cross_seed.self_delete_averted",
                                info_hash=info_hash,
                                injected_hash=injected_hash,
                                tracker=tracker,
                            )
                        else:
                            try:
                                self._controller.delete(injected_hash, delete_files=False)
                            except Exception as del_exc:  # best-effort cleanup
                                logger.error(
                                    "acquire.cross_seed.obligation_delete_failed",
                                    info_hash=injected_hash,
                                    error=str(del_exc),
                                    exc_info=True,
                                )
                        self._reject(result, injected_hash, tracker, "obligation_write_failed", info_hash)
                        continue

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

                    self._event_bus.emit(
                        CrossSeedInjected(
                            info_hash=injected_hash,
                            source_tracker=tracker,
                            source_hash=info_hash,
                            save_path=item.save_path,
                        )
                    )
                    logger.info(
                        "acquire.cross_seed.injected",
                        info_hash=info_hash,
                        injected_hash=injected_hash,
                        tracker=tracker,
                    )
                    result.injected.append(injected_hash)
                    # ONE injection per source torrent max — first match wins.
                    return result
                else:
                    # Verification failed → remove injection, NO obligation (D10).
                    # *verify_failure* is the rejection reason:
                    #   "verify_timeout" — deadline passed, no definitive verdict
                    #     (the recheck may still be running or may have finished
                    #     with non-1.0 progress — the current progress-only poll
                    #     cannot distinguish).
                    #   "recheck_failed" — reserved for a future definitive
                    #     check-failed observation.
                    # Belt-and-braces: guard the delete when injected_hash equals
                    # the source info_hash (self-candidate that slipped through
                    # the early guard because _bencode_info_hash raised ValueError
                    # → hash_uncomputable).  Deleting the source torrent itself
                    # would be a catastrophic data-loss bug.  The same guard
                    # also exists in the obligation_write_failed branch above.
                    if injected_hash.lower() == info_hash.lower():
                        logger.error(
                            "acquire.cross_seed.self_delete_averted",
                            info_hash=info_hash,
                            injected_hash=injected_hash,
                            tracker=tracker,
                        )
                    else:
                        try:
                            self._controller.delete(injected_hash, delete_files=False)
                        except Exception as exc:  # best-effort cleanup
                            logger.error(
                                "acquire.cross_seed.recheck_failed_delete_error",
                                info_hash=injected_hash,
                                error=str(exc),
                                exc_info=True,
                            )
                    logger.warning(
                        "acquire.cross_seed.rejected",
                        info_hash=info_hash,
                        injected_hash=injected_hash,
                        tracker=tracker,
                        reason=verify_failure,
                    )
                    self._reject(result, injected_hash, tracker, verify_failure, info_hash)
                    # Continue to next candidate in this tracker.

        return result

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

    def _build_local_layout(self, item: TorrentItem) -> TorrentLayout | None:
        """Build a :class:`TorrentLayout` from the local torrent's metadata.

        Normalizes the qBittorrent :meth:`list_files` output to the same
        root-excluded frame that :func:`~personalscraper.api.torrent._base.parse_torrent_layout`
        produces (see :func:`_normalize_qbit_files` for the convention).

        Args:
            item: The source :class:`TorrentItem`.

        Returns:
            A :class:`TorrentLayout` built from the local torrent's file list
            and properties, or ``None`` if ``piece_size`` is missing from
            properties or if the layout construction raises
            :class:`ValueError` (e.g., empty file list or invalid
            ``piece_size``).
        """
        files = self._injector.list_files(item.hash)
        props = self._injector.properties(item.hash)
        piece_size_raw = props.get("piece_size")
        if piece_size_raw is None:
            logger.warning(
                "acquire.cross_seed.no_piece_size",
                info_hash=item.hash,
                properties_keys=list(props.keys()),
            )
            return None
        if isinstance(piece_size_raw, int):
            piece_length = piece_size_raw
        elif isinstance(piece_size_raw, str):
            piece_length = int(piece_size_raw)
        else:
            logger.warning(
                "acquire.cross_seed.no_piece_size",
                info_hash=item.hash,
                piece_size_type=type(piece_size_raw).__name__,
            )
            return None
        # Read meta_version from properties when available.
        # qBittorrent does not expose this in ``torrents/properties``, but
        # the fake injector in tests can inject it so the v2/hybrid skip is
        # exercised — and a future qBit API that DOES include it Just Works.
        meta_version_raw = props.get("meta_version")
        if meta_version_raw is not None:
            if isinstance(meta_version_raw, int):
                meta_version = meta_version_raw
            elif isinstance(meta_version_raw, str):
                meta_version = int(meta_version_raw)
            else:
                meta_version = 1
        else:
            meta_version = 1

        # Normalize qBit list_files output to the candidate frame: qBittorrent
        # ``torrents/files`` returns names INCLUDING the root folder for
        # multi-file torrents, while parse_torrent_layout yields root-excluded
        # paths.  Stripping the shared prefix and using it as the layout name
        # makes the two frames comparable.
        normalized_files, layout_name = _normalize_qbit_files(files, item.name)
        total_size = sum(size for _, size in normalized_files)
        try:
            return TorrentLayout(
                name=layout_name,
                piece_length=piece_length,
                files=normalized_files,
                total_size=total_size,
                meta_version=meta_version,
            )
        except ValueError:
            logger.warning(
                "acquire.cross_seed.no_piece_size",
                info_hash=item.hash,
                reason="layout_construction_failed",
                file_count=len(normalized_files),
            )
            return None

    def _resolve_origin(self, item: TorrentItem) -> str | None:
        """Resolve the origin tracker from *item*'s tags.

        Intersects ``item.tags`` with the known tracker provider names from
        config. The first tag that names a configured tracker wins — same
        convention as :class:`DeleteAuthority._resolve_tracker`.

        Args:
            item: The source :class:`TorrentItem`.

        Returns:
            The origin tracker name, or ``None`` if unresolved.
        """
        known_trackers = set(self._config.tracker.providers.keys())
        for tag in item.tags:
            if tag in known_trackers:
                return tag
        logger.warning(
            "acquire.cross_seed.origin_unresolved",
            info_hash=item.hash,
            tags=item.tags,
        )
        return None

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

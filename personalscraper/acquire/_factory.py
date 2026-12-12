"""Config-driven factory for AcquireContext — acquire-lobe RP5c.

Mirrors ``api/tracker/_factory.py``: thin assembler at the composition-root
boundary. Delegates tracker construction entirely to the unchanged
``build_tracker_registry`` from RP5a. Adds no new validation — boot
validation remains RP5a's; ``TrackerConfigError`` still surfaces at the same
boundary.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from personalscraper.acquire.context import AcquireContext
from personalscraper.acquire.delete_authority import build_delete_authority
from personalscraper.acquire.standing import RatioStanding, tracker_economies
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.tracker._factory import build_tracker_registry
from personalscraper.core.ownership import NullOwnershipChecker
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.acquire.domain import WantedItem
    from personalscraper.acquire.service import AcquisitionService
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.api.torrent.transmission import TransmissionClient
    from personalscraper.api.tracker._registry import OutcomeCallback
    from personalscraper.api.transport._policy import CircuitPolicy
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.ownership import OwnershipChecker

logger = get_logger(__name__)


def build_acquire_context(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    cb_policy: CircuitPolicy,
    torrent_client: QBitClient | TransmissionClient | None = None,
    ownership: OwnershipChecker | None = None,
    store: ConcreteAcquireStore | None = None,
    health: Callable[[str], bool] | None = None,
    on_outcome: OutcomeCallback | None = None,
) -> AcquireContext:
    """Build the AcquireContext at the composition-root boundary.

    Delegates tracker registry construction to the unchanged
    :func:`~personalscraper.api.tracker._factory.build_tracker_registry`
    (RP5a). Fills the ``store`` slot with a **lazily-built**
    :class:`~personalscraper.acquire.store.ConcreteAcquireStore`
    (:func:`~personalscraper.acquire.store.build_acquire_store`): the handle is
    inert at build time — it opens no connection, takes no lock and runs no
    migration until the first sub-store access. Open/migration errors
    (``AcquireLockError`` / ``AcquireCorruptError`` / ``AcquireMigrationError``)
    therefore surface at **first access**, not at boot — fail-open-friendly for
    the deletion path. Tracker errors still fail loud at boot. Borrows
    ``torrent_client`` from the caller; does NOT build or validate it (that is
    the torrent-client boundary's responsibility).

    Also builds a stateless :class:`DeleteAuthority` over the same lazy store:
    it is fail-open (returns ALLOW) when the store is ``None``, and costs
    nothing at boot.

    ``TrackerConfigError`` raised by ``build_tracker_registry`` propagates
    unchanged — fail-loud at the same boundary as ``RegistryConfigError``.

    Args:
        config: Typed JSON5 configuration loaded at the boundary.
        settings: Pydantic env-var settings (API keys, paths).
        event_bus: In-process event bus forwarded to the tracker registry.
        cb_policy: Circuit-breaker policy forwarded to the tracker registry;
            reserved for future circuit-wiring — not yet threaded into the
            tracker transports.
        torrent_client: Already-built torrent client, or ``None``.
            Lifecycle is NOT owned by ``AcquireContext`` — it is shared with
            the ``ingest`` boundary.
        ownership: Pre-built :class:`OwnershipChecker` port implementation
            (RP6), or ``None``. Typed on the CORE port — the concrete
            ``IndexerOwnershipChecker`` (which reads ``library.db``) is built at
            the TRUE composition root (``app.composition.build_app_context``) and
            injected here, so ``acquire/`` never imports ``indexer/`` (the
            layering boundary holds). ``None`` falls back to
            :class:`NullOwnershipChecker` (always ``False``), the safe default
            for unit tests and commands with no library wired.
        store: The lazily-built acquire store to use, or ``None`` to build one from ``config.acquire``. The
            composition root builds it first when the tracker health reads and writes the same ``acquire.db``
            the registry is built over; the handle is the same inert one either way.
        health: Answers ``True`` for a tracker the engine switched off for a failure (``TrackerHealth.disabled``);
            forwarded to ``build_tracker_registry``, which skips that tracker. ``None`` skips nothing.
        on_outcome: The registry's per-search outcome callback (``TrackerHealth.on_search_outcome``), forwarded
            to ``build_tracker_registry``. ``None`` records nothing.

    Returns:
        A populated :class:`AcquireContext` with ``tracker_registry`` set, a
        lazily-built ``store`` (opens on first use), a stateless
        ``delete_authority``, ``torrent_client`` forwarded, and the injected
        (or ``NullOwnershipChecker``) ``ownership`` handle.

    Raises:
        TrackerConfigError: Any error-severity issue found in the tracker
            config (surfaced by ``build_tracker_registry``).
    """
    # Forwarded only when given: a caller with no tracker health builds the registry exactly as it always did.
    tracker_health_hooks: dict[str, Any] = {}
    if health is not None:
        tracker_health_hooks["health"] = health
    if on_outcome is not None:
        tracker_health_hooks["on_outcome"] = on_outcome
    tracker_registry = build_tracker_registry(
        config.tracker,
        config.ranking,
        settings=settings,
        event_bus=event_bus,
        cb_policy=cb_policy,
        **tracker_health_hooks,
    )
    # Inert at build (no I/O): opens lazily on first sub-store access. A mock
    # config whose .acquire is never touched leaks nothing, so no path guard is
    # needed at the composition root.
    if store is None:
        store = build_acquire_store(config.acquire)
    # Per-tracker seeding economy map (tracker_name → TrackerEconomyConfig) for
    # the dispatch-time obligation writer (DESIGN §7.2). Only trackers that
    # declare an explicit `economy` block participate; activation-only trackers
    # (economy is None) are intentionally absent, so record_dispatch records an
    # honest tracker-unresolved MISS for their torrents.
    economy = tracker_economies(config.tracker.providers)
    # Stateless — fail-open when store is None, costs nothing at boot. The
    # torrent_client (read-only here) and economy feed record_dispatch's
    # basename+size correlation + tracker resolution.
    delete_authority = build_delete_authority(
        store=store,
        torrent_client=torrent_client,
        economy=economy,
        scope=config.torrent.active_scope(),
        event_bus=event_bus,
    )

    # Ratio standing of a tracker (K3): the ``ratio_state`` row read against the tracker's
    # economy. Built per call so ``store.ratio`` is not opened at boot. The ``grab --dry-run``
    # preview builds the same ``RatioStanding`` over the same ``tracker_economies`` (F4: its Top
    # is the real run's); a call is made only when a ranking criterion names
    # ``tracker_ratio_state``, and a tracker with no ``ratio_state`` row reads None.
    def _tracker_ratio_state(tracker: str) -> str | None:
        return RatioStanding(store.ratio, economy).of(tracker)

    # GrabCore is the single grab handle (orchestrator + service). It is built
    # ONLY here — the only frame holding registry + config.ranking +
    # torrent_client + event_bus + store together. It is None when there is no
    # torrent_client (read-only / dry-run can still search+filter+rank via the
    # registry, but cannot add). No transport snapshot is taken here: the
    # orchestrator reads tracker_registry.transports() FRESH at grab time, so a
    # login-style tracker would not be forced to log in at boot and a transient
    # boot blip can't strand it in a stale snapshot.
    grab: GrabCore | None = None
    if torrent_client is not None:
        from personalscraper.acquire.orchestrator import GrabOrchestrator, season_year_window  # noqa: PLC0415
        from personalscraper.acquire.service import (  # noqa: PLC0415
            AcquisitionService,
            GrabCore,
        )

        # Follow D3 title resolver: the canonical series/movie title was resolved
        # + stored on the followed_series row at `follow add`, so the grab query
        # can be "{title} SxxEyy" (title-based trackers match that, not the bare
        # provider ID). Standalone items (no followed_id) resolve to None → the
        # query falls back to the ID. Store-backed keeps acquire/ self-contained
        # (no metadata-registry import at grab time).
        def _title_resolver(item: WantedItem) -> str | None:
            if item.followed_id is None:
                return None
            row = store.follow.get(item.followed_id)
            return row.title if row is not None else None

        # Follow year resolver (#28): the followed_series row carries the release
        # year chosen at `follow add`, which disambiguates an ambiguous movie
        # title ("Wicker" → every "Wicker*" film). Store-backed like the title
        # resolver; None for standalone items or a missing row.
        def _year_resolver(item: WantedItem) -> int | None:
            if item.followed_id is None:
                return None
            row = store.follow.get(item.followed_id)
            return row.year if row is not None else None

        # Original-title resolver (#435): the followed_series row carries the
        # movie's original-language title (captured at add / detect backfill),
        # so the identity filter accepts releases named in the original
        # language. Store-backed like the title resolver; None for standalone
        # items, a missing row, or an un-healed follow.
        def _original_title_resolver(item: WantedItem) -> str | None:
            if item.followed_id is None:
                return None
            row = store.follow.get(item.followed_id)
            return row.original_title if row is not None else None

        # Season-pack coverage resolver (review F4): the number of aired
        # episodes for a season item's season, from the aired catalog cache.
        # None for standalone items or an empty cache — filter_to_season then
        # rejects episode-marker releases conservatively.
        def _episode_count_resolver(item: WantedItem) -> int | None:
            if item.followed_id is None or item.season is None:
                return None
            aired = store.aired.list_for_followed(item.followed_id)
            return len([r for r in aired if r.season == item.season]) or None

        # Season-year resolver (prod audit 2026-12-12): the years a release of
        # the item's season may carry, from the aired catalog cache, so the
        # identity filters drop a release of another season. None for
        # standalone items or an empty cache — the year is then unchecked.
        def _season_years_resolver(item: WantedItem) -> tuple[int, int] | None:
            if item.followed_id is None or item.season is None:
                return None
            return season_year_window(store.aired.list_for_followed(item.followed_id), item.season)

        orchestrator = GrabOrchestrator(
            tracker_registry=tracker_registry,
            torrent_client=torrent_client,
            event_bus=event_bus,
            ranking=config.ranking,
            title_resolver=_title_resolver,
            year_resolver=_year_resolver,
            original_title_resolver=_original_title_resolver,
            episode_count_resolver=_episode_count_resolver,
            season_years_resolver=_season_years_resolver,
            bandwidth=config.acquire.bandwidth,
            scope=config.torrent.active_scope(),
            sandbox_categories=config.torrent.active_sandbox_categories(),
            tracker_ratio_state_resolver=_tracker_ratio_state,
        )
        service = AcquisitionService(
            store=store,
            orchestrator=orchestrator,
            event_bus=event_bus,
            config=config,
        )
        grab = GrabCore(service=service, orchestrator=orchestrator)

    # CrossSeedService: cross-seed orchestration handle.  Built ONLY when the
    # torrent_client satisfies ALL four required capabilities.  Transmission
    # lacks TorrentInjector → cross_seed stays None (logged at debug).  The
    # service holds no closeable resources of its own — its torrent client,
    # store, and registry are all borrowed from this context.
    cross_seed: CrossSeedService | None = None
    if torrent_client is not None:
        from personalscraper.api.torrent._contracts import (  # noqa: PLC0415
            TorrentController,
            TorrentInjector,
            TorrentLister,
            TorrentTagger,
        )

        if (
            isinstance(torrent_client, TorrentLister)
            and isinstance(torrent_client, TorrentInjector)
            and isinstance(torrent_client, TorrentController)
            and isinstance(torrent_client, TorrentTagger)
        ):
            from personalscraper.acquire.cross_seed import CrossSeedService  # noqa: PLC0415

            cross_seed = CrossSeedService(
                registry=tracker_registry,
                lister=torrent_client,
                injector=torrent_client,
                controller=torrent_client,
                tagger=torrent_client,
                store=store,
                config=config,
                event_bus=event_bus,
            )
        else:
            logger.debug(
                "acquire.cross_seed.unavailable",
                reason="missing_capability",
                client_type=type(torrent_client).__name__,
            )

    # RP6: ownership handle (single field, anti-service-locator). The concrete
    # IndexerOwnershipChecker is built+injected at the composition root; this
    # frame only forwards it (acquire/ stays free of any indexer/ import). When
    # no checker is injected, fall back to the fail-open NullOwnershipChecker so
    # the field is always a valid port impl.
    return AcquireContext(
        tracker_registry=tracker_registry,
        store=store,
        delete_authority=delete_authority,
        torrent_client=torrent_client,
        grab=grab,
        cross_seed=cross_seed,
        ownership=ownership if ownership is not None else NullOwnershipChecker(),
    )


def build_search_service(
    acquire: AcquireContext,
    config: Config,
    event_bus: EventBus,
) -> AcquisitionService:
    """Build orchestrator + service inline for the search pass.

    ``acquire/_factory.py`` builds ``GrabCore`` (orchestrator + service) only when
    a torrent client is present, and the search boundary deliberately has none —
    so ``acquire.grab`` is always ``None`` here.  The orchestrator's
    :meth:`~personalscraper.acquire.orchestrator.GrabOrchestrator.search` is a pure
    search → filter → rank chain that never touches ``self._torrent_client``, so
    this helper constructs the pair directly with ``torrent_client=None``.

    Args:
        acquire: The live ``AcquireContext`` (store + tracker_registry).
        config: Typed JSON5 configuration.
        event_bus: In-process event bus.

    Returns:
        A ready ``AcquisitionService`` wired for the search pass.
    """
    from personalscraper.acquire.orchestrator import GrabOrchestrator  # noqa: PLC0415
    from personalscraper.acquire.service import AcquisitionService  # noqa: PLC0415

    store = acquire.store
    assert store is not None  # caller already checked

    # Follow D3 title resolver: same pattern as the factory — resolves the
    # followed-series title so tracker queries are "{title} SxxEyy", not a bare ID.
    def _title_resolver(item: WantedItem) -> str | None:
        if item.followed_id is None:
            return None
        row = store.follow.get(item.followed_id)
        return row.title if row is not None else None

    # #28 (review HIGH) — the search pass MUST resolve the year too, or its movie
    # availability verdict counts the WRONG « Wicker* » film (query yearless +
    # filter_to_movie year-disabled) while the grab pass, correctly year-wired,
    # disagrees. Both feed the same _search_chain, so the wiring must match.
    def _year_resolver(item: WantedItem) -> int | None:
        if item.followed_id is None:
            return None
        row = store.follow.get(item.followed_id)
        return row.year if row is not None else None

    # Season-pack coverage resolver (review F4) — same wiring as the factory,
    # so the search pass verdict and the grab never diverge on what counts as
    # « the season ».
    def _episode_count_resolver(item: WantedItem) -> int | None:
        if item.followed_id is None or item.season is None:
            return None
        aired = store.aired.list_for_followed(item.followed_id)
        return len([r for r in aired if r.season == item.season]) or None

    # Original-title resolver (#435) — same wiring as the factory, so the
    # search pass verdict and the grab never diverge on which releases count
    # as « the movie » (a cross-language release must not read as available
    # to one pass and all_filtered to the other).
    def _original_title_resolver(item: WantedItem) -> str | None:
        if item.followed_id is None:
            return None
        row = store.follow.get(item.followed_id)
        return row.original_title if row is not None else None

    # Ratio standing of a tracker (K3 P10) — same RatioStanding over the same single-source
    # tracker_economies as the factory and ``grab --dry-run``: the search pass records its top
    # release as the item's ``best``, so it must rank by the standing the grab ranks by.
    standing = RatioStanding(store.ratio, tracker_economies(config.tracker.providers))

    orchestrator = GrabOrchestrator(
        tracker_registry=acquire.tracker_registry,
        torrent_client=None,  # the search pass adds nothing
        event_bus=event_bus,
        ranking=config.ranking,
        title_resolver=_title_resolver,
        year_resolver=_year_resolver,
        original_title_resolver=_original_title_resolver,
        episode_count_resolver=_episode_count_resolver,
        bandwidth=config.acquire.bandwidth,
        tracker_ratio_state_resolver=standing.of,
    )
    return AcquisitionService(
        store=store,
        orchestrator=orchestrator,
        event_bus=event_bus,
        config=config,
    )


__all__ = ["build_acquire_context", "build_search_service"]

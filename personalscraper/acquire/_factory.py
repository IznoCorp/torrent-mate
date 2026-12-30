"""Config-driven factory for AcquireContext — acquire-lobe RP5c.

Mirrors ``api/tracker/_factory.py``: thin assembler at the composition-root
boundary. Delegates tracker construction entirely to the unchanged
``build_tracker_registry`` from RP5a. Adds no new validation — boot
validation remains RP5a's; ``TrackerConfigError`` still surfaces at the same
boundary.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, TypedDict

from personalscraper.acquire.context import AcquireContext
from personalscraper.acquire.cost_limits import cost_limits_of
from personalscraper.acquire.delete_authority import build_delete_authority
from personalscraper.acquire.domain import aired_of_season
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.show_length import SeasonLength
from personalscraper.acquire.standing import RatioStanding, seed_time_resolver, tracker_economies
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.tracker._factory import build_tracker_registry
from personalscraper.core.ownership import NullOwnershipChecker, UnconfiguredOwnershipChecker
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.arriving import ReadsArriving
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.acquire.service import AcquisitionService
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.api.torrent.transmission import TransmissionClient
    from personalscraper.api.tracker._registry import OutcomeCallback
    from personalscraper.api.transport._policy import CircuitPolicy
    from personalscraper.conf.models.api_config import TrackerEconomyConfig
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef
    from personalscraper.core.ownership import OwnershipChecker

logger = get_logger(__name__)


class OrchestratorResolvers(TypedDict):
    """The store-backed resolvers a :class:`GrabOrchestrator` reads, one key per constructor parameter.

    Built by :func:`build_orchestrator_resolvers` alone and spread into BOTH orchestrators, the
    grab's (:func:`build_acquire_context`) and the search pass's (:func:`build_search_service`):
    the search pass records the verdict the grab acts on, so the two must judge a release by the
    same facts. Two builders let them drift: the search pass lost the season-year window (row 769).
    """

    title_resolver: Callable[[WantedItem], str | None]
    year_resolver: Callable[[WantedItem], int | None]
    original_title_resolver: Callable[[WantedItem], str | None]
    original_language_resolver: Callable[[WantedItem], str | None]
    episode_count_resolver: Callable[[WantedItem], int | None]
    season_years_resolver: Callable[[WantedItem], tuple[int, int] | None]
    tracker_ratio_state_resolver: Callable[[str], str | None]
    other_series_resolver: Callable[[WantedItem, str], bool | None]
    seed_time_resolver: Callable[[str], int | None]
    other_film_resolver: Callable[[WantedItem], bool | None]
    known_titles_resolver: Callable[[WantedItem], tuple[str, ...]]
    other_film_named_resolver: Callable[[WantedItem, str], bool | None]
    film_length_resolver: Callable[[WantedItem], int | None]
    show_length_resolver: Callable[[WantedItem], SeasonLength | None]
    namesake_shows_resolver: Callable[[WantedItem], tuple[int | None, ...] | None]


def build_orchestrator_resolvers(
    store: AcquireStore,
    economy: dict[str, TrackerEconomyConfig],
    film_year: Callable[[MediaRef], int | None] | None = None,
    other_series: Callable[[MediaRef, str], bool | None] | None = None,
    other_film: Callable[[MediaRef, Sequence[str | None], int | None], bool | None] | None = None,
    known_titles: Callable[[MediaRef, Literal["movie", "show"], str], tuple[str, ...]] | None = None,
    other_film_named: Callable[[MediaRef, str], bool | None] | None = None,
    film_length: Callable[[MediaRef], int | None] | None = None,
    namesake_shows: Callable[[MediaRef, Sequence[str | None], int], tuple[int | None, ...] | None] | None = None,
    show_length: Callable[[MediaRef, int], SeasonLength | None] | None = None,
) -> OrchestratorResolvers:
    """Build the orchestrator's resolvers over *store*, for the grab and the search pass alike.

    Every resolver reads the store when it is called, never at build time, so building them opens
    no sub-store at boot.

    Args:
        store: The acquire store (follow rows, aired catalog, ratio state).
        economy: Tracker name → its economy block, from :func:`tracker_economies`.
        film_year: Reads a film's year from the provider (:func:`~personalscraper.acquire.film_year.tmdb_film_year`),
            for a movie whose follow holds none; ``None`` reads nothing.
        other_series: Tells whether a title is another series' own than the followed show's
            (:class:`~personalscraper.acquire.other_series.ProviderOtherSeries`); ``None`` answers
            nothing, and no release is refused for it.
        other_film: Tells whether another film bears a followed film's title
            (:class:`~personalscraper.acquire.other_film.ProviderOtherFilm`); ``None`` answers « none known ».
        other_film_named: Tells whether a release's title is another film's own than a followed film's
            (:meth:`~personalscraper.acquire.other_film.ProviderOtherFilm.names_another`); ``None`` answers
            « unknown ».
        known_titles: Reads the other titles a provider knows a followed medium by
            (:class:`~personalscraper.acquire.known_titles.ProviderKnownTitles`); ``None`` knows none.
        film_length: Reads a followed film's minutes (:class:`~personalscraper.acquire.film_length.ProviderFilmLength`);
            ``None`` knows none, and no release is doubted for its size alone.
        namesake_shows: Names the other shows of a followed show's title that hold a season
            (:meth:`~personalscraper.acquire.other_series.ProviderOtherSeries.namesakes`); ``None`` answers « none ».
        show_length: Reads how long the episodes of a followed show's season last
            (:class:`~personalscraper.acquire.show_length.ProviderShowLength`); ``None`` knows none.

    Returns:
        The resolvers, keyed by the :class:`GrabOrchestrator` parameter each one fills.
    """
    from personalscraper.acquire.orchestrator import season_year_window  # noqa: PLC0415

    # Follow D3 title resolver: the canonical series/movie title was resolved
    # + stored on the followed_series row at `follow add`, so the grab query
    # can be "{title} SxxEyy" (title-based trackers match that, not the bare
    # provider ID). Store-backed keeps acquire/ self-contained (no
    # metadata-registry import at grab time).
    def _title_resolver(item: WantedItem) -> str | None:
        row = store.follow.get(item.followed_id)
        return row.title if row is not None else None

    # Follow year resolver (#28): the followed_series row carries the release
    # year chosen at `follow add`, which disambiguates an ambiguous movie
    # title ("Wicker" → every "Wicker*" film). None for a missing row. A movie
    # follow with no year has it read once and stored before its search (row 851);
    # a failed read raises FilmYearUnresolved, and the search does not run.
    def _year_resolver(item: WantedItem) -> int | None:
        row = store.follow.get(item.followed_id)
        if row is None or row.year is not None or item.kind != "movie" or film_year is None:
            return row.year if row is not None else None
        year = film_year(row.media_ref)
        if year is not None and row.id is not None:
            store.follow.merge_metadata(row.id, poster_url=None, overview=None, year=year)
        return year

    # Original-title resolver (#435): the followed_series row carries the
    # movie's original-language title (captured at add / detect backfill),
    # so the identity filter accepts releases named in the original
    # language. None for a missing row or an un-healed follow.
    def _original_title_resolver(item: WantedItem) -> str | None:
        row = store.follow.get(item.followed_id)
        return row.original_title if row is not None else None

    # Original-language resolver (row 857): the followed_series row carries the medium's
    # original language (captured at add / detect backfill), so an untagged release is taken
    # only for a French-original medium. None for a missing row or an un-healed follow:
    # unknown, which is not French.
    def _original_language_resolver(item: WantedItem) -> str | None:
        row = store.follow.get(item.followed_id)
        return row.original_language if row is not None else None

    # Season-pack coverage resolver (review F4): the number of aired
    # episodes for a season item's season, from the aired catalog cache.
    # None for an empty cache — filter_to_season then
    # rejects episode-marker releases conservatively.
    def _episode_count_resolver(item: WantedItem) -> int | None:
        if item.season is None:
            return None
        aired = store.catalogue.followed(item.followed_id).episodes
        # Aired by today (row 706): the cache holds the announced episodes too.
        return len(aired_of_season(aired, item.season)) or None

    # Season-year resolver (prod audit 2026-12-12): the years a release of
    # the item's season may carry, from the aired catalog cache, so the
    # identity filters drop a release of another season and the spin-off
    # guard holds (row 454). None for an empty cache — the year is then unchecked.
    def _season_years_resolver(item: WantedItem) -> tuple[int, int] | None:
        if item.season is None:
            return None
        return season_year_window(store.catalogue.followed(item.followed_id).episodes, item.season)

    # Ratio standing of a tracker (K3): the ``ratio_state`` row read against the tracker's
    # economy. Built per call so ``store.ratio`` is not opened at boot. The ``grab --dry-run``
    # preview builds the same ``RatioStanding`` over the same ``tracker_economies`` (F4: its Top
    # is the real run's); a call is made only when a ranking criterion names
    # ``tracker_ratio_state``, and a tracker with no ``ratio_state`` row reads None.
    def _tracker_ratio_state(tracker: str) -> str | None:
        return RatioStanding(store.ratio, economy).of(tracker)

    # Other-series resolver (row 798): a release that adds words to the followed show's title is
    # refused when the provider's catalogue knows a series of exactly that title under another id.
    # The follow's own ids are the show's, whatever the item (an episode, a season). None for a
    # missing row or no catalogue: unknown, which refuses nothing.
    def _other_series_resolver(item: WantedItem, release_title: str) -> bool | None:
        row = store.follow.get(item.followed_id)
        if row is None or other_series is None:
            return None
        return other_series(row.media_ref, release_title)

    # Other-film resolver: a release that states no year is not taken by the engine for a film whose title another
    # film bears. False for a missing row or no catalogue: no namesake is known. None is an outage.
    def _other_film_resolver(item: WantedItem) -> bool | None:
        row = store.follow.get(item.followed_id)
        if row is None or other_film is None:
            return False
        return other_film(row.media_ref, (row.title, row.original_title), row.year)

    # Known-titles resolver: a release named by a title the follow does not hold (its English one, an alias) is
    # judged by the provider's list. Empty for a missing row or no catalogue: the follow's own titles alone.
    def _known_titles_resolver(item: WantedItem) -> tuple[str, ...]:
        row = store.follow.get(item.followed_id)
        if row is None or known_titles is None:
            return ()
        return known_titles(row.media_ref, "movie" if item.kind == "movie" else "show", row.title)

    # Another-film resolver: whether a release's title is another film's than the followed one's. False for a
    # missing row, no catalogue or a follow with no TMDB id: nothing can be asked. None is an outage.
    def _other_film_named_resolver(item: WantedItem, release_title: str) -> bool | None:
        row = store.follow.get(item.followed_id)
        if row is None or other_film_named is None or row.media_ref.tmdb_id is None:
            return False
        return other_film_named(row.media_ref, release_title)

    # Film-length resolver: 0, which judges nothing, for a missing row or no catalogue. None is an outage.
    def _film_length_resolver(item: WantedItem) -> int | None:
        row = store.follow.get(item.followed_id)
        return 0 if row is None or film_length is None else film_length(row.media_ref)

    # Show-length resolver: one that says nothing, which judges nothing, for a missing row or no catalogue. None is
    # an outage.
    def _show_length_resolver(item: WantedItem) -> SeasonLength | None:
        row = store.follow.get(item.followed_id)
        if row is None or show_length is None or item.season is None:
            return SeasonLength()
        return show_length(row.media_ref, item.season)

    # Namesake resolver: the years of the other shows of the title that hold the item's season. Empty for a missing
    # row or no catalogue: no namesake is known. None is an outage.
    def _namesake_shows_resolver(item: WantedItem) -> tuple[int | None, ...] | None:
        row = store.follow.get(item.followed_id)
        if row is None or namesake_shows is None or item.season is None:
            return ()
        return namesake_shows(row.media_ref, (row.title, row.original_title), item.season)

    return OrchestratorResolvers(
        namesake_shows_resolver=_namesake_shows_resolver,
        film_length_resolver=_film_length_resolver,
        show_length_resolver=_show_length_resolver,
        other_film_named_resolver=_other_film_named_resolver,
        known_titles_resolver=_known_titles_resolver,
        other_film_resolver=_other_film_resolver,
        other_series_resolver=_other_series_resolver,
        title_resolver=_title_resolver,
        year_resolver=_year_resolver,
        original_title_resolver=_original_title_resolver,
        original_language_resolver=_original_language_resolver,
        episode_count_resolver=_episode_count_resolver,
        season_years_resolver=_season_years_resolver,
        tracker_ratio_state_resolver=_tracker_ratio_state,
        seed_time_resolver=seed_time_resolver(economy),
    )


def _default_ownership(*, can_grab: bool) -> OwnershipChecker:
    """The checker of a context nobody gave one (row 728).

    A context that can grab and was given no checker used to answer « not owned » to everything: every
    wanted item the library already holds would have been downloaded again. It now answers « unknown »,
    which the engine reads as « do not grab ». A context that cannot grab keeps the lenient answer.

    Args:
        can_grab: Whether the context holds a grab core.

    Returns:
        :class:`UnconfiguredOwnershipChecker` for a context that can grab, else
        :class:`NullOwnershipChecker`.
    """
    return UnconfiguredOwnershipChecker() if can_grab else NullOwnershipChecker()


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
    film_year: Callable[[MediaRef], int | None] | None = None,
    other_series: Callable[[MediaRef, str], bool | None] | None = None,
    other_film: Callable[[MediaRef, Sequence[str | None], int | None], bool | None] | None = None,
    known_titles: Callable[[MediaRef, Literal["movie", "show"], str], tuple[str, ...]] | None = None,
    other_film_named: Callable[[MediaRef, str], bool | None] | None = None,
    film_length: Callable[[MediaRef], int | None] | None = None,
    namesake_shows: Callable[[MediaRef, Sequence[str | None], int], tuple[int | None, ...] | None] | None = None,
    show_length: Callable[[MediaRef, int], SeasonLength | None] | None = None,
    on_its_way: ReadsArriving | None = None,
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
    therefore surface at **first access**, not at boot, where the deletion
    authority refuses on them. Tracker errors still fail loud at boot. Borrows
    ``torrent_client`` from the caller; does NOT build or validate it (that is
    the torrent-client boundary's responsibility).

    Also builds a stateless :class:`DeleteAuthority` over the same lazy store:
    it refuses every deletion consult when the store is ``None``, and costs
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
        film_year: Reads a film's year from the provider for a movie whose follow holds none, given to the
            grab's resolvers and kept on the context for the search pass's (row 851). ``None`` reads nothing.
        other_series: Tells whether a release's title is another series' own than the followed show's, given
            to the grab's resolvers and kept on the context for the search pass's (row 798). ``None`` refuses
            no release for it.
        other_film: Tells whether another film bears a followed film's title, given to the grab's resolvers and
            kept on the context for the search pass's. ``None`` refuses no release for it.
        other_film_named: Tells whether a release's title is another film's own than a followed film's
            (:meth:`~personalscraper.acquire.other_film.ProviderOtherFilm.names_another`); ``None`` answers
            « unknown ».
        known_titles: Reads the other titles a provider knows a followed medium by (its English one, its aliases), given
            its ids, its kind and its title; ``None`` knows none. The composition root passes
            :class:`~personalscraper.acquire.known_titles.ProviderKnownTitles`.
        film_length: Reads a followed film's minutes, given to the grab's resolvers and kept on the context for the
            search pass's (:class:`~personalscraper.acquire.film_length.ProviderFilmLength`). ``None`` knows none.
        namesake_shows: Names the other shows of a followed show's title that hold a season, given to the grab's
            resolvers and kept on the context for the search pass's
            (:meth:`~personalscraper.acquire.other_series.ProviderOtherSeries.namesakes`). ``None`` knows none.
        show_length: Reads how long the episodes of a followed show's season last, given to the grab's resolvers and
            kept on the context for the search pass's
            (:class:`~personalscraper.acquire.show_length.ProviderShowLength`). ``None`` knows none.
        on_its_way: Reads what comes to the library already (``app/tunnels/on_its_way.py``), given to the grab and
            kept on the context for the search and the detection. ``None`` where no journey is known.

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
    # (economy is None) are absent, so their torrents get the row whose rule is
    # ``unknown`` (resolved through the entry resolver below, row 1015).
    economy = tracker_economies(config.tracker.providers)
    # Costs nothing at boot; refuses every deletion consult when store is None. The
    # torrent_client (read-only here) and economy feed record_dispatch's
    # basename+size correlation + tracker resolution.
    delete_authority = build_delete_authority(
        store=store,
        torrent_client=torrent_client,
        economy=economy,
        scope=config.torrent.active_scope(),
        event_bus=event_bus,
        # The tracker arm of « unknown »: a torrent of a tracker with no economy is never free.
        entry_tracker=EntryTracker(config),
    )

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
        from personalscraper.acquire.orchestrator import GrabOrchestrator  # noqa: PLC0415
        from personalscraper.acquire.service import (  # noqa: PLC0415
            AcquisitionService,
            GrabCore,
        )

        orchestrator = GrabOrchestrator(
            tracker_registry=tracker_registry,
            torrent_client=torrent_client,
            event_bus=event_bus,
            ranking=config.ranking,
            bandwidth=config.acquire.bandwidth,
            scope=config.torrent.active_scope(),
            sandbox_categories=config.torrent.active_sandbox_categories(),
            accepted_audio=frozenset(config.acquire.accepted_audio),
            cost_limits=cost_limits_of(config.acquire),
            **build_orchestrator_resolvers(
                store,
                economy,
                film_year,
                other_series,
                other_film,
                known_titles,
                other_film_named,
                film_length,
                namesake_shows,
                show_length,
            ),
        )
        service = AcquisitionService(
            store=store,
            orchestrator=orchestrator,
            event_bus=event_bus,
            config=config,
            ownership=ownership,
            on_its_way=on_its_way,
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

    # RP6: ownership handle (single field, anti-service-locator). The engine's
    # strict IndexerOwnershipChecker (owned, not owned, or OwnershipUnknown) is
    # built+injected at the composition root; this frame only forwards it
    # (acquire/ stays free of any indexer/ import). When no checker is injected
    # (tests, the screens), the field still holds a valid port impl
    # (:func:`_default_ownership`): « not owned » only where nothing can be
    # grabbed on that answer.
    return AcquireContext(
        tracker_registry=tracker_registry,
        store=store,
        delete_authority=delete_authority,
        torrent_client=torrent_client,
        grab=grab,
        cross_seed=cross_seed,
        ownership=ownership if ownership is not None else _default_ownership(can_grab=grab is not None),
        film_year=film_year,
        other_series=other_series,
        other_film=other_film,
        known_titles=known_titles,
        other_film_named=other_film_named,
        film_length=film_length,
        namesake_shows=namesake_shows,
        show_length=show_length,
        on_its_way=on_its_way,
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

    # The grab's own resolvers (row 769): the search pass records the verdict the grab acts on,
    # so it must judge a release by the same title, years, coverage and ratio standing.
    resolvers = build_orchestrator_resolvers(
        store,
        tracker_economies(config.tracker.providers),
        acquire.film_year,
        acquire.other_series,
        acquire.other_film,
        acquire.known_titles,
        acquire.other_film_named,
        acquire.film_length,
        acquire.namesake_shows,
        acquire.show_length,
    )

    orchestrator = GrabOrchestrator(
        tracker_registry=acquire.tracker_registry,
        torrent_client=None,  # the search pass adds nothing
        event_bus=event_bus,
        ranking=config.ranking,
        bandwidth=config.acquire.bandwidth,
        accepted_audio=frozenset(config.acquire.accepted_audio),
        cost_limits=cost_limits_of(config.acquire),
        **resolvers,
    )
    return AcquisitionService(
        store=store,
        orchestrator=orchestrator,
        event_bus=event_bus,
        config=config,
        ownership=acquire.ownership,
        on_its_way=acquire.on_its_way,
    )


__all__ = ["OrchestratorResolvers", "build_acquire_context", "build_orchestrator_resolvers", "build_search_service"]

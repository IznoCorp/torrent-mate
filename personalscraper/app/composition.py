"""The composition root: builds the process-scoped :class:`AppContext`.

Moved out of ``cli_helpers`` (a CLI-only seam): the web and the trailers engine
borrow it too. Every client of the application layer (CLI, web) enters here.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from dataclasses import dataclass, fields, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from personalscraper.api.plex import PlexClient
from personalscraper.api.plex_account import PlexAccountClient, PlexAccountError
from personalscraper.api.transport import CircuitPolicy, RetryPolicy
from personalscraper.api.youtube import VideosGone
from personalscraper.app.accounts.credentials import CredentialService
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.notices import NoticeService
from personalscraper.app.accounts.own_sessions import OwnSessionService
from personalscraper.app.accounts.plex_sign_in import CLIENT_IDENTIFIER_SETTING, PRODUCTS, PlexSignInService
from personalscraper.app.accounts.roles import RoleService
from personalscraper.app.accounts.roster import RosterService
from personalscraper.app.accounts.sessions import SessionService
from personalscraper.app.accounts.sign_in_notice import SignInNotifier
from personalscraper.app.accounts.token_vault import MalformedTokenKey, TokenVault
from personalscraper.app.build_info import BUILD_INFO
from personalscraper.app.configuration.events import ConfigurationChanged
from personalscraper.app.configuration.restart import BootProcess, record_boot
from personalscraper.app.idempotency.service import IdempotencyService, fingerprint_key_path, load_or_make_key
from personalscraper.app.notifications.devices import PushDevices
from personalscraper.app.notifications.push_memory import push_memory_of
from personalscraper.app.notifications.wiring import build_push_relay, push_channel_of
from personalscraper.app.services import (
    AcquisitionServices,
    AppServices,
    ConfigurationServices,
    NotificationServices,
    SystemServices,
    TrackerServices,
    TunnelServices,
)
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import Lane
from personalscraper.app.supervisor.requesters import AcquireRequesters
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.tunnels.remarks import remarks_of
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.staged_contents import videos_in
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.plex_scope import library_settings
from personalscraper.conf.remote_scope import may_command
from personalscraper.config import env_file_path
from personalscraper.core.app_context import AppContext
from personalscraper.core.event_bus import EventBus
from personalscraper.core.ownership import UnconfiguredOwnershipChecker
from personalscraper.core.run_history_port import RunErrorCode, RunHistoryUnavailable
from personalscraper.core.sqlite import SqliteSchemaNewerError
from personalscraper.logger import get_logger
from personalscraper.verify.config_home import check_config_home
from personalscraper.written_files import WrittenFiles

log = get_logger("app.composition")

#: The retry a provider call made inside a request gets: one attempt, so a dead provider
#: cannot hold the request through a backed-off retry loop (D1).
ONE_ATTEMPT: Final[RetryPolicy] = RetryPolicy(max_attempts=1)

#: The longest a circuit opened by requests stays so, seconds. A pipeline waits out the configured time and loses
#: nothing; a page said « not answering » for as long after the provider was back.
REQUEST_COOLDOWN_S: Final[float] = 60.0

#: The checkout's ``.env.example``, which names the secrets Réglages offers.
_ENV_EXAMPLE: Final = Path(__file__).resolve().parents[2] / ".env.example"

if TYPE_CHECKING:
    from datetime import date

    from personalscraper.acquire._ports import AcquireStore, TrackerHealthSubStore
    from personalscraper.acquire.catalogue import ProviderLookup, TvCatalogueClient
    from personalscraper.acquire.domain import FollowedSeries, FollowKind, SeriesCatalog
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.torrent import TorrentItem
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.app.acquisition.held_films import HeldFilm
    from personalscraper.app.acquisition.triggers import SearchCounts
    from personalscraper.app.history.run_reader import RunRow
    from personalscraper.app.library.completeness import CatalogueView
    from personalscraper.app.library.deleting import LibraryDeletion
    from personalscraper.app.library.episode_correction import EpisodeCorrections
    from personalscraper.app.library.explore import Exploration
    from personalscraper.app.library.folder_identity import FolderIdentities
    from personalscraper.app.library.off_catalogue import OffCatalogue
    from personalscraper.app.library.one_title import OneTitle
    from personalscraper.app.library.reads import LibraryReads
    from personalscraper.app.library.rescrape import LibraryRescrape
    from personalscraper.app.library.same_id import SameIdFolders
    from personalscraper.app.library.sheets import MediaSheets
    from personalscraper.app.owed.reads import OwedReads
    from personalscraper.app.playback.listener import PlaybackListener
    from personalscraper.app.playback.service import PlaybackService
    from personalscraper.app.remote.service import RemoteService
    from personalscraper.app.store.boot_repository import BootRepository, ConfigurationBoot
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.model import CrossSeedJob
    from personalscraper.app.trackers.cross_seed import CrossSeedService
    from personalscraper.app.trackers.health import TrackerHealth
    from personalscraper.app.tunnels.facts import AskedUnit
    from personalscraper.app.tunnels.levers import PipelineLevers
    from personalscraper.app.tunnels.model import FiledRelease, LibraryCorrection, Tunnel, TunnelId
    from personalscraper.app.tunnels.on_its_way import OnItsWay
    from personalscraper.conf.models.api_config import TrackerEconomyConfig
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.providers import ProvidersConfig
    from personalscraper.config import Settings
    from personalscraper.core.decision_port import DecisionPort
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.filing_port import CarriedRecords
    from personalscraper.core.identity import MediaRef
    from personalscraper.core.ownership import OwnershipChecker
    from personalscraper.core.run_history_port import RunHistoryPort
    from personalscraper.indexer.ownership import IndexerOwnershipChecker


def build_app_context(
    config: Config,
    settings: Settings,
    *,
    build_torrent_client: bool = False,
    torrent_client_awaited: bool = False,
    provider_retry: RetryPolicy | None = None,
) -> AppContext:
    """Build the process-scoped :class:`AppContext`, once per process.

    Constructed once at the boundary of a CLI command (``personalscraper run``,
    the launchd ``library-index`` command, the four ``trailers`` subcommands)
    and once for the lifetime of the web process (``web serve``, with
    ``provider_retry=ONE_ATTEMPT``), which hands the context's bus and registry
    over to v1's services. The :class:`EventBus` is built here, the process's
    only one; subscriber wiring (``RichConsoleSubscriber``,
    ``PlexSubscriber``, …) is the caller's responsibility.

    The :class:`ProviderRegistry` is instantiated here from ``settings`` +
    ``config.providers`` so the whole process shares ONE registry (DESIGN
    §6.1 boot sequence). A misconfigured providers section raises
    :class:`RegistryConfigError` at this boundary — fail loud at boot
    rather than discover the problem mid-pipeline.

    The torrent client (DESIGN D3/D9) is built and validated **only** when
    ``build_torrent_client`` is True — i.e. for the commands that actually
    consume ``ctx.torrent_client`` (``run``, ``ingest``, ``torrents_list``).
    ``build_active_torrent_client`` performs a live network connect + login,
    so building it unconditionally would couple every read-only command
    (``library *``, ``trailers``, ``maintenance``) to a reachable torrent
    daemon and could even write a 1-hour auth lockout that blocks the next
    ingest. Read-only commands leave ``build_torrent_client`` at its default
    and get ``torrent_client=None`` with no daemon contact (review #1/#2/#5).

    The :class:`~personalscraper.acquire.context.AcquireContext` (RP5c) is
    built unconditionally for every command that goes through the single
    composition root. It owns the :class:`TrackerRegistry` (migrated from
    RP5a) and the optional ``AcquireStore`` slot (RP3). A misconfigured
    tracker raises
    :class:`~personalscraper.api.tracker._errors.TrackerConfigError` at this
    boundary — fail-loud, parity with ``RegistryConfigError``.

    Args:
        config: The typed JSON5 configuration loaded by ``cli.main``.
        settings: The Pydantic env-var settings (API keys, paths).
        build_torrent_client: When True and a torrent client is configured,
            resolve + validate it at boot (D3 fail-fast). When False
            (default), ``torrent_client`` stays None and no torrent daemon is
            contacted — used by commands that never touch the torrent client.
            ``torrent_client`` is also None when the active client is disabled.
        torrent_client_awaited: Build the torrent client without reaching it: the caller goes on while it does not
            answer (the supervisor, a journey, a check), each call to it says so, and it is taken up once it
            answers. The default fails at boot when the client cannot be reached.
        provider_retry: Optional ``RetryPolicy`` override forwarded to the
            metadata providers (TMDB / TVDB). ``None`` — every CLI/pipeline
            path — keeps each provider's own policy. A caller building this
            context INSIDE a web request passes ``max_attempts=1`` so a dead
            provider cannot hold the request through the full backed-off retry
            loop (D1).

    Returns:
        A frozen :class:`AppContext` ready to drive ``Pipeline.__init__``
        or the orchestrator entrypoints for the launchd / trailers
        commands.
    """
    event_bus = EventBus()
    cb_policy = _circuit_policy(config)
    provider_registry = build_provider_registry(config, settings, event_bus=event_bus, retry=provider_retry)
    from personalscraper.app.tunnels.renames import RecordsOfTheProcess  # noqa: PLC0415 — keeps --help / init-config light, as below
    from personalscraper.core.folder_renames import follow_every_rename  # noqa: PLC0415 — same

    # Every rename of a staged folder in this process, a full run's or a step's run by hand, takes its records along.
    follow_every_rename(RecordsOfTheProcess(config.app_db_path, config.acquire))
    try:
        return _finish_app_context(
            config,
            settings,
            event_bus=event_bus,
            cb_policy=cb_policy,
            provider_registry=provider_registry,
            build_torrent_client=build_torrent_client,
            torrent_client_awaited=torrent_client_awaited,
        )
    except BaseException:
        # The registry holds sessions and connection pools: a step after it that raises (a torrent
        # client that refuses, a tracker misconfigured) must not leave them open. A request-scoped
        # caller builds a context per call and would leak one registry each time.
        provider_registry.close()
        raise


def _finish_app_context(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    cb_policy: CircuitPolicy,
    provider_registry: ProviderRegistry,
    build_torrent_client: bool,
    torrent_client_awaited: bool,
) -> AppContext:
    """Build the rest of the :class:`AppContext` around a registry already built.

    Split from :func:`build_app_context` so the caller can close the registry when a step here
    raises. Its steps are documented there.

    Args:
        config: The typed configuration.
        settings: The env-var settings.
        event_bus: The process's bus.
        cb_policy: The providers' circuit policy.
        provider_registry: The registry built for this context, which this function never closes.
        build_torrent_client: Whether to resolve and validate the torrent client at boot.
        torrent_client_awaited: Whether that client is built without being reached.

    Returns:
        The context.
    """
    # D3/D9: Boot-wire the torrent client when configured; fail-fast if
    # incapable. Gated on ``build_torrent_client`` so only commands that
    # consume the client (run/ingest/torrents_list) pay the connect+login —
    # read-only commands stay decoupled from the daemon (review #1/#2/#5).
    # No client configured (torrent.active="") → None, no error. A DISABLED active client is no
    # client either: the supervisor boot and the pipeline worker both come through here, so the
    # decision is made once; the factory keeps refusing a disabled client for a direct caller.
    torrent_client = None
    if build_torrent_client and config.torrent.active and not config.torrent.active_client_disabled():
        from personalscraper.api.metadata.registry import (  # noqa: PLC0415 — pulls the provider tree, built only when a torrent client is configured
            ConfigIssue,
            RegistryConfigError,
            RegistryProviderName,
        )
        from personalscraper.api.torrent import (  # noqa: PLC0415 — built only when a torrent client is configured, like the registry above
            TorrentAdder,
            build_active_torrent_client,
        )

        raw_client = (
            build_active_torrent_client(config.torrent, connect=False)
            if torrent_client_awaited
            else build_active_torrent_client(config.torrent)
        )
        if not isinstance(raw_client, TorrentAdder):
            raise RegistryConfigError(
                [
                    ConfigIssue(
                        code="protocol_mismatch",
                        section="torrent",
                        provider=RegistryProviderName(config.torrent.active),
                        message=(
                            f"Active torrent client {config.torrent.active!r} "
                            "does not compose TorrentAdder. Verify the client "
                            "implementation or configuration."
                        ),
                    )
                ]
            )
        torrent_client = raw_client

    # RP5c: build the acquisition lobe handle at boot (lazy import mirrors the
    # provider_registry pattern — keeps --help / init-config network-light).
    # Delegates tracker registry construction to build_tracker_registry (RP5a
    # unchanged). TrackerConfigError surfaces here on any misconfig: fail-loud
    # at the same boundary as RegistryConfigError (metadata/torrent). The
    # torrent client is borrowed (shared with ingest); acquire.close() does
    # NOT own its lifecycle.
    from personalscraper.acquire import (  # noqa: PLC0415 — keeps --help / init-config network-light (see above)
        build_acquire_context,
    )

    # RP6: build the ownership checker at the TRUE composition root. This is the
    # only frame that may import indexer/ AND see config.indexer.db_path, so it
    # bridges the acquire⇏indexer boundary: it constructs the concrete
    # IndexerOwnershipChecker and injects it as the core OwnershipChecker port,
    # keeping acquire/ free of any indexer import (the layering guard stays
    # green). The checker is INERT here — it opens NO connection and takes NO
    # lock at boot; its lazy, read-only, lock-free library.db connection opens on
    # the first owns() call, so the shared composition root never serializes
    # unrelated commands. When library.db is unconfigured, absent or never fully scanned, the checker answers
    # « unknown » (never « not owned »), and the engine opens nothing for that pass.
    ownership = build_ownership_checker(config)

    # K5 P11b: the tracker health reads and writes ``acquire.db``, so the store is built first (inert, no I/O) and
    # handed to the acquisition context. The registry is then built with the health: its factory skips a tracker
    # the engine switched off for a failure, and the registry reports each search's outcome to it. The process
    # subscribes the health to its bus where it hears of real calls (:func:`attach_tracker_health`).
    from personalscraper.acquire.film_length import ProviderFilmLength  # noqa: PLC0415 — same as the next
    from personalscraper.acquire.film_year import tmdb_film_year  # noqa: PLC0415 — keeps --help / init-config network-light, like the store below
    from personalscraper.acquire.known_titles import ProviderKnownTitles  # noqa: PLC0415 — same
    from personalscraper.acquire.other_film import ProviderOtherFilm  # noqa: PLC0415 — same
    from personalscraper.acquire.other_series import ProviderOtherSeries  # noqa: PLC0415 — same
    from personalscraper.acquire.show_length import ProviderShowLength  # noqa: PLC0415 — same
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — keeps --help / init-config network-light (see above)
    from personalscraper.app.trackers.wiring import (  # noqa: PLC0415 — same
        build_tracker_health,
        fail_open,
    )

    films = ProviderOtherFilm(provider_registry)
    series = ProviderOtherSeries(provider_registry)
    acquire_store = build_acquire_store(config.acquire)
    tracker_health = build_tracker_health(config, acquire_store, event_bus)
    acquire = build_acquire_context(
        config,
        settings,
        event_bus=event_bus,
        cb_policy=cb_policy,
        torrent_client=torrent_client,
        ownership=ownership,
        store=acquire_store,
        health=fail_open(tracker_health),
        on_outcome=tracker_health.on_search_outcome,
        # A followed film with no year has it read from TMDB before its search (row 851).
        film_year=tmdb_film_year(provider_registry),
        # A release titled as another series the provider knows is not the followed show's (row 798).
        other_series=series,
        # A release that states no year is not taken for a show whose title others bear, its season held by one.
        namesake_shows=series.namesakes,
        # A release that states no year is not taken for a film whose title another film bears.
        other_film=films,
        # A release whose longer title is another film's own is not the followed one's.
        other_film_named=films.names_another,
        # A release named by the medium's English title or an alias is the followed medium's.
        known_titles=ProviderKnownTitles(provider_registry),
        # A release alone for its film, too light for the film's length, is left to a person.
        film_length=ProviderFilmLength(provider_registry),
        # An episode or a season's pack alone, too light for the length of its episodes, is too.
        show_length=ProviderShowLength(provider_registry),
        # What comes already, a torrent added by hand included, is neither asked, searched nor taken again.
        on_its_way=None if config.acquire.db_path is None else _way_of(config, config.acquire.db_path),
    )

    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — tests patch it at its source module

    config_dir = resolve_config_path()
    # A tracker's cross-seed switch saved during a pass holds that pass's injections.
    if acquire.cross_seed is not None:
        from personalscraper.app.configuration.switches import LiveSwitches  # noqa: PLC0415 — with the engine only

        acquire.cross_seed.use_switches(LiveSwitches(config_dir, config).read)

    # DESIGN §3.4: warn if the resolved config dir is inside an ancestor git
    # working tree (the pre-relocation crash-at-boot vector).  ONE call site
    # at the TRUE composition root covers every CLI command AND the web daemon
    # (commands/web.py boot path → build_app_context → here).  Fail-soft:
    # warnings are logged but never block boot.
    for warning in check_config_home(config_dir, report_missing=False):
        log.warning(warning)

    ports = build_engine_ports(config)
    return AppContext(
        config=config,
        settings=settings,
        event_bus=event_bus,
        provider_registry=provider_registry,
        torrent_client=torrent_client,
        acquire=acquire,
        tracker_health=tracker_health,
        run_history=ports.run_history,
        decisions=ports.decisions,
        destruction=ports.destruction,
    )


@dataclass(frozen=True, slots=True)
class EnginePorts:
    """The three ports the engine writes ``app.db`` through (k9 P17a, DESIGN § 2.6).

    Attributes:
        run_history: The run's ``pipeline_run`` row.
        decisions: The scraper's decision queue.
        destruction: The destructive journal.
    """

    run_history: RunHistoryPort
    decisions: DecisionPort
    destruction: DestructionPort


def build_engine_ports(config: Config) -> EnginePorts:
    """Build the engine's three writers over the environment's ``app.db``: the one place that names them.

    The composition roots call it (the process's :func:`build_app_context`, a CLI command's boundary) and hand
    the ports down; the engine's modules receive a port and never build a writer from a path. Nothing is
    opened here: each writer opens ``app.db`` when it writes.

    Args:
        config: The configuration; ``config.app_db_path`` locates the store.

    Returns:
        The three ports.
    """
    from personalscraper.indexer.destructive_journal import AppDestructionJournal  # noqa: PLC0415 — the concretes load where they are composed
    from personalscraper.pipeline_history import PipelineRunWriter  # noqa: PLC0415 — same
    from personalscraper.scraper.decision_writer import DecisionWriter  # noqa: PLC0415 — same

    db_path = config.app_db_path
    return EnginePorts(
        run_history=PipelineRunWriter(db_path),
        decisions=DecisionWriter(db_path),
        destruction=AppDestructionJournal(db_path),
    )


def attach_tracker_health(health: TrackerHealth | None, event_bus: EventBus) -> None:
    """Subscribe a process's tracker health to its bus, so the calls it hears of are recorded (K5 P11b).

    Called by a long-lived process (``web``, the watcher, ``grab``) right after :func:`build_app_context`, with
    the context's ``tracker_health`` and ``event_bus``: the grab's refused download (``TrackerAuthFailed``) and
    the trackers' breakers then reach ``tracker_health``. The subscription lives as long as the bus, that is the
    process, so no token is kept.

    Args:
        health: The context's tracker health; ``None`` (a legacy test fixture) leaves the bus alone.
        event_bus: The process's bus.
    """
    if health is not None:
        health.attach(event_bus)


def _circuit_policy(config: Config) -> CircuitPolicy:
    """The circuit breaker policy of the provider transports, from ``config.thresholds``.

    A value: each caller builds its own, all equal (the acquire context's and the
    registry's); the circuit state itself lives in each transport.

    Args:
        config: The typed configuration.

    Returns:
        The policy.
    """
    return CircuitPolicy(
        failure_threshold=config.thresholds.circuit_breaker_threshold,
        cooldown_seconds=config.thresholds.circuit_breaker_cooldown,
    )


def build_provider_registry(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    retry: RetryPolicy | None = None,
    providers_config: ProvidersConfig | None = None,
) -> ProviderRegistry:
    """Build the process's metadata provider registry, in the configured language.

    Args:
        config: The typed configuration: ``providers``, the circuit thresholds, and
            ``scraper.language``, the language the TMDB and TVDB clients ask in.
        settings: The env-var settings (the provider API keys).
        event_bus: The process's bus, for the clients' transport events.
        retry: Optional ``RetryPolicy`` override for TMDB and TVDB; ``None`` keeps each
            provider's own, :data:`ONE_ATTEMPT` serves a request, and holds an open circuit
            :data:`REQUEST_COOLDOWN_S` at most.
        providers_config: The providers section to build from instead of
            ``config.providers``.

    Returns:
        The registry.

    Raises:
        RegistryConfigError: The providers section is inconsistent or a provider's
            credential is missing.
    """
    # Lazy import: ProviderRegistry pulls the full provider tree, so we defer it to keep
    # CLI import time minimal for commands that never build one (``--help``, ``init-config``).
    from personalscraper.api.metadata.registry import (  # noqa: PLC0415 — pulls the provider tree (see above)
        ProviderRegistry,
    )

    policy = _circuit_policy(config)
    if retry is ONE_ATTEMPT:
        policy = replace(policy, cooldown_seconds=min(policy.cooldown_seconds, REQUEST_COOLDOWN_S))
    return ProviderRegistry(
        settings=settings,
        event_bus=event_bus,
        cb_policy=policy,
        providers_config=config.providers if providers_config is None else providers_config,
        language=config.scraper.language,
        retry=retry,
    )


#: The providers the library reads, by the ``Settings`` field holding each one's key.
_LIBRARY_PROVIDER_KEYS: Final[dict[str, str]] = {"tmdb": "tmdb_api_key", "tvdb": "tvdb_api_key"}


def _build_library_registry(config: Config, settings: Settings, *, event_bus: EventBus) -> ProviderRegistry:
    """Build v1's registry, with :data:`ONE_ATTEMPT`, over the providers the library reads.

    The providers section is pruned to TMDB and TVDB, and to those of the two whose key
    is set, so one missing key (or another provider's) does not take the other client
    down. A key missing beside a set one is logged once (``app.providers.unavailable``);
    with neither key nothing is pruned, and the registry refuses to build as before.

    Args:
        config: The typed configuration.
        settings: The env-var settings (the provider API keys).
        event_bus: The process's bus.

    Returns:
        The registry.

    Raises:
        RegistryConfigError: The pruned providers section is inconsistent, or neither
            key is set.
    """
    keyed = {name for name, field in _LIBRARY_PROVIDER_KEYS.items() if getattr(settings, field)}
    kept = keyed or set(_LIBRARY_PROVIDER_KEYS)
    missing = sorted(set(_LIBRARY_PROVIDER_KEYS) - kept)
    if missing:
        log.error("app.providers.unavailable", issues=["missing_credentials"], providers=missing)
    pruned = _pruned_providers(config.providers, kept)
    registry = build_provider_registry(
        config, settings, event_bus=event_bus, retry=ONE_ATTEMPT, providers_config=pruned
    )
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — tests patch it at its source module

    follow_provider_settings(registry, config.providers, resolve_config_path(), keep=kept)
    return registry


def follow_provider_settings(
    registry: ProviderRegistry,
    loaded: ProvidersConfig,
    config_dir: Path,
    *,
    keep: Collection[str] | None = None,
) -> None:
    """Have a long-running process's registry take the providers' settings saved while it runs.

    Args:
        registry: The registry.
        loaded: The providers section the process booted with.
        config_dir: The directory it booted with.
        keep: The only providers the registry is built over; ``None`` for all of them.
    """
    from personalscraper.app.configuration.switches import LiveProviders  # noqa: PLC0415 — with a registry only

    live = LiveProviders(config_dir, loaded)
    if keep is None:
        registry.follow(live.read)
        return
    seen: list[tuple[ProvidersConfig, ProvidersConfig]] = []

    def pruned_now() -> ProvidersConfig:
        """Prune the files' section, answering the same object while it is unchanged.

        Returns:
            The section over the kept providers.
        """
        whole = live.read()
        if not seen or seen[-1][0] is not whole:
            seen[:] = [(whole, _pruned_providers(whole, keep))]
        return seen[-1][1]

    registry.follow(pruned_now)


def _pruned_providers(providers: ProvidersConfig, kept: Collection[str]) -> ProvidersConfig:
    """Keep only some providers of the providers section.

    Args:
        providers: The section.
        kept: The providers to keep.

    Returns:
        The section over them.
    """
    return type(providers)(
        **{
            section: {name: priority for name, priority in entries.items() if name in kept}
            for section, entries in providers.model_dump().items()
        }
    )


class LazyProviders:
    """The process's registry for v1, built with :data:`ONE_ATTEMPT` on first use.

    The library and v1's two searches read their TMDB and TVDB clients through it, whether the registry is the
    services' own or one the process handed over (then the builder returns it). A build
    that raises — a :class:`RegistryConfigError` (no key at all, say) or anything else —
    is logged once (``app.providers.unavailable``) and every later call gets no client, so
    its sheets answer ``provider.unavailable`` and the process still serves the rest. Once
    closed, it builds nothing and gives no client. Thread-safe: the web serves requests
    from a pool.
    """

    def __init__(self, build: Callable[[], ProviderRegistry]) -> None:
        """Hold the builder; nothing is built yet.

        Args:
            build: Builds the registry, called at most once.
        """
        self._build = build
        self._registry: ProviderRegistry | None = None
        self._unavailable = False
        self._closed = False
        self._lock = threading.Lock()

    def get(self, provider: str) -> TvCatalogueClient | None:
        """Return the client of ``provider``, building the registry on the first call.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.

        Returns:
            The registry's client, or ``None`` when the registry cannot be built, does
            not hold ``provider``, or this lookup is closed.
        """
        from personalscraper.api.metadata.registry import (  # noqa: PLC0415 — the provider tree loads only when a lookup resolves
            UnknownProviderError,
        )

        registry = self.registry()
        if registry is None:
            return None
        try:
            return cast("TvCatalogueClient", registry.get(provider))
        except UnknownProviderError:
            return None

    def close(self) -> None:
        """Close the registry if it was built, once; later calls get no client."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._registry is not None:
                self._registry.close()

    def registry(self) -> ProviderRegistry | None:
        """Return the registry, building it once; ``None`` once it failed to build or is closed.

        Returns:
            The registry, or ``None``.
        """
        from personalscraper.api.metadata.registry import (  # noqa: PLC0415 — the provider tree loads only when a lookup resolves
            RegistryConfigError,
        )

        with self._lock:
            if self._closed:
                return None
            if self._registry is None and not self._unavailable:
                try:
                    self._registry = self._build()
                except RegistryConfigError as exc:
                    self._unavailable = True
                    log.error("app.providers.unavailable", issues=sorted({issue.code for issue in exc.issues}))
                except Exception as exc:  # noqa: BLE001 — any build failure leaves the sheets unavailable, not a 500
                    self._unavailable = True
                    log.error("app.providers.unavailable", error=type(exc).__name__)
            return self._registry


def record_configuration_boot(config: Config, process: BootProcess, *, config_dir: Path, event_bus: EventBus) -> None:
    """Write what a long-running process loaded as it started, in the environment's ``app.db``, and say it started.

    A screen left open says a restart is owed until it hears that it was made.

    Fail-soft: the row only says whether a restart is owed, so failing to write it stops no boot.

    Args:
        config: The loaded configuration, which names the ``app`` store.
        process: The process starting.
        config_dir: The directory it booted with.
        event_bus: Where ``ConfigurationChanged`` is published once the row is written.
    """
    try:
        store = build_app_store(config)
        try:
            record_boot(store.boots, process, config_dir=config_dir, env_path=env_file_path())
        finally:
            store.close()
        event_bus.emit(ConfigurationChanged())
    except Exception:  # visibility only
        log.warning("configuration_boot_not_recorded", process=process.value, exc_info=True)


def ensure_index_schema(config: Config) -> None:
    """Bring the environment's index to this code's schema before a web process reads it.

    A deploy ships code and restarts: it runs no migration. An absent index is left absent
    (the indexer creates it on first use). A migration that fails is logged and the process
    starts, only what needs it failing; an index newer than the code stops the start.

    Args:
        config: The typed configuration (``indexer.db_path``).

    Raises:
        SqliteSchemaNewerError: The index's schema is newer than the code's.
    """
    from personalscraper.indexer.db import (  # noqa: PLC0415 — the indexer loads only where an index is read
        ensure_library_schema,
    )

    db_path = config.indexer.db_path
    if db_path is None or not db_path.exists():
        return
    try:
        ensure_library_schema(db_path)
    except SqliteSchemaNewerError:
        raise
    except Exception:
        log.error("app.index_schema.migrate_failed", db_path=str(db_path), exc_info=True)


def build_app_services(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    providers: ProviderRegistry | None = None,
) -> AppServices:
    """Build the process's :class:`AppServices`.

    Inert: it opens no store, no connection and no publisher — ``app.db`` opens on
    the first session or account call, so building it at web boot costs nothing.
    The process's bus is handed in, and a process that already holds a registry (the
    web processes) hands it over too, so it holds one of each.

    Args:
        config: The typed JSON5 configuration.
        settings: The Pydantic env-var settings.
        event_bus: The process's bus.
        providers: The process's registry, built with :data:`ONE_ATTEMPT` and left to
            its owner to close; ``None`` builds one on the first provider call
            (:class:`LazyProviders`), over TMDB and TVDB as their keys allow, which these
            services own and close.

    Returns:
        The application services, on the process's :class:`EventBus`, with the build
        read at boot and the account services over the environment's ``app.db``.
    """
    from personalscraper.app.acts.service import HandActs  # noqa: PLC0415 — the library and tunnel trees load here
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem

    owned: LazyProviders | None = None
    if providers is None:
        owned = LazyProviders(lambda: _build_library_registry(config, settings, event_bus=event_bus))
        lookup = owned
    else:
        given = providers
        lookup = LazyProviders(lambda: given)
    # ONE client of the Plex server the settings name. The sign-in door always gets it; the library's services
    # (the deletion's refresh and empty-trash) and the tunnels (the match correction) get it only where
    # ``web.plex_sign_in_only`` leaves them the token: a rehearsal sharing the production Plex server must
    # write nothing there.
    server = PlexClient(settings.plex_url, settings.plex_token) if settings.plex_token else None
    plex = server if library_settings(config, settings).plex_token else None
    app_store = build_app_store(config)
    acquire_db = config.acquire.db_path
    assert acquire_db is not None  # resolved by the config loader
    index_db = config.indexer.db_path
    assert index_db is not None  # idem
    runs = RunService(
        store=app_store,
        data_dir=config.paths.data_dir,
        requesters=AcquireRequesters(acquire_db),
        tunnels=config.pipeline.tunnels,
    )
    owed = _build_owed(config, app_store)
    sessions = SessionService(app_store, idle_days=config.web.session_idle_days, bus=event_bus)
    credentials = CredentialService(app_store, sessions)
    on_its_way = _on_its_way(config, app_store, credentials)
    view, library, sheets, rescrape, deletion = _build_library_services(
        config, lookup, plex, runs, event_bus, app_store, owed, on_its_way
    )
    accounts = RosterService(app_store, event_bus)
    roles = RoleService(app_store, event_bus)
    # The channel the setting names: without a service account the in-app notice is written and the push is
    # logged unsent. It is built at the first send, so ``app.db`` is not opened here.
    push_channel = push_channel_of(app_store, settings.fcm_service_account_file, push_memory_of(config))
    sign_in_notifier = SignInNotifier(app_store, push_channel, bus=event_bus)
    sign_in_notifier.subscribe(event_bus)
    # The trackers' and obligations' events of this process's bus (the web's, the supervisor's) are pushed.
    push_relay = build_push_relay(config, app_store, push_channel, bus=event_bus)
    push_relay.subscribe(event_bus)
    acquisition = _build_acquisition_services(config, lookup, app_store, runs, credentials, view, event_bus, on_its_way)
    trackers = _build_tracker_services(config, app_store, runs, event_bus, lookup)
    tunnels = _build_tunnel_services(config, settings, lookup, app_store, credentials, event_bus, plex)
    # A folder deleted closes the identification that waits on it, whichever screen deleted it.
    deletion.on_deleted = tunnels.decisions.library_folders_deleted
    same_id = _build_same_id(config, deletion, tunnels)
    identities = _build_identities(config, tunnels)
    off_catalogue, corrections = _build_off_catalogue(config, settings, view, deletion, app_store, event_bus)
    playback, remote = _build_playback(config, settings, app_store, event_bus)
    return AppServices(
        event_bus=event_bus,
        build_info=BUILD_INFO,
        library=library,
        sheets=sheets,
        exploration=_build_exploration(config, lookup, app_store, credentials, view),
        rescrape=rescrape,
        deletion=deletion,
        same_id=same_id,
        identities=identities,
        off_catalogue=off_catalogue,
        owed=owed,
        corrections=corrections,
        catalogue_view=view,
        app_store=app_store,
        sessions=sessions,
        accounts=accounts,
        roles=roles,
        credentials=credentials,
        plex_sign_in=_build_plex_sign_in(config, settings, app_store, credentials, event_bus, server),
        own_sessions=OwnSessionService(app_store, sessions),
        notices=NoticeService(app_store, bus=event_bus),
        runs=runs,
        idempotency=IdempotencyService(
            app_store, key_path=fingerprint_key_path(store_path(config.paths.data_dir, StoreName.APP))
        ),
        acquisition=acquisition,
        tunnels=tunnels,
        trackers=trackers,
        notifications=NotificationServices(
            devices=PushDevices(app_store, config.push.fcm.web, sessions, bus=event_bus)
        ),
        system=_build_system_services(config, app_store, runs, plex_token_set=bool(settings.plex_token)),
        configuration=_build_configuration_services(config, app_store, event_bus, trackers.cross_seed),
        playback=playback,
        remote=remote,
        acts=HandActs(
            store=app_store,
            runs=runs,
            deletion=deletion,
            same_id=same_id,
            corrections=corrections,
            tunnels=tunnels.tunnels,
            staged=tunnels.staged,
            quarantine=tunnels.quarantine,
            decisions=tunnels.decisions,
            sessions=sessions,
            index=LibraryIndex(index_db),
            data_dir=config.paths.data_dir,
            bus=event_bus,
        ),
        owned_providers=owned,
        sign_in_notifier=sign_in_notifier,
        push_relay=push_relay,
    )


def _build_system_services(
    config: Config, app_store: AppStore, runs: RunService, *, plex_token_set: bool = False
) -> SystemServices:
    """Build the system's and maintenance's services (K8), inert: the stores are opened and the disks read at each call.

    One :class:`~personalscraper.app.system.reads.SystemReads` per process: the memory of its walk for
    temporary entries lives on it. The cadences are read again from the files, so one saved shows
    without a restart.

    Args:
        config: The typed configuration; ``indexer.db_path`` is resolved.
        app_store: The environment's ``app.db``.
        runs: The queue's one enqueue.
        plex_token_set: Whether a ``PLEX_TOKEN`` is set, for the dependencies page's « sign-in only ».

    Returns:
        The bundle.
    """
    from personalscraper.app.configuration.switches import LiveSwitches  # noqa: PLC0415 — idem
    from personalscraper.app.history.detected import with_what_became  # noqa: PLC0415 — the indexer loads on first use
    from personalscraper.app.history.passages import (  # noqa: PLC0415 — idem
        completed_steps,
        filing_of_run,
        passage_journey,
        running_passages,
        waiting_request,
    )
    from personalscraper.app.history.reads import RunHistory  # noqa: PLC0415 — idem
    from personalscraper.app.maintenance.runs import MaintenanceRuns  # noqa: PLC0415 — idem
    from personalscraper.app.schedulers.jobs import rwk_gates  # noqa: PLC0415 — idem
    from personalscraper.app.schedulers.scheduler import LiveSchedules  # noqa: PLC0415 — idem
    from personalscraper.app.system.reads import SystemReads  # noqa: PLC0415 — idem
    from personalscraper.app.system.service import SystemService  # noqa: PLC0415 — idem
    from personalscraper.conf.environment import current_environment  # noqa: PLC0415 — patched at source by tests
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — idem

    index_db = config.indexer.db_path
    acquire_db = config.acquire.db_path
    assert index_db is not None and acquire_db is not None  # resolved by the config loader
    reads = SystemReads(
        config,
        app_store,
        library_db=index_db,
        environment=current_environment(),
        schedules=LiveSchedules(resolve_config_path(), config.schedules).read,
        plex_token_set=plex_token_set,
        gates=rwk_gates(LiveSwitches(resolve_config_path(), config).read),
    )

    next_pass = _retry_passes(config)

    def completed(row: RunRow) -> RunRow:
        """Complete a run with what happened after it was recorded.

        Args:
            row: The run, as recorded.

        Returns:
            A passage's Plex check as it ended; a detection's media as the later passes left them.
        """
        steps = completed_steps(app_store, row, data_dir=config.paths.data_dir, next_pass=next_pass)
        return with_what_became(acquire_db, steps)

    return SystemServices(
        reads=SystemService(reads),
        maintenance=MaintenanceRuns(runs=runs, store=app_store, db_path=config.app_db_path),
        history=RunHistory(
            config.app_db_path,
            index_db,
            running=partial(running_passages, config, app_store),
            waiting=partial(waiting_request, app_store),
            completed=completed,
            journey=partial(passage_journey, app_store),
            filing=partial(filing_of_run, app_store),
            follow_titles=partial(_follow_titles, config),
        ),
    )


def _one_title(index_db: Path) -> OneTitle:
    """Build the reader of the titles the library says, and give it to the torrents' reads (row 811).

    Args:
        index_db: ``library.db``'s path.

    Returns:
        The reader: a medium the library holds is said with the library's title on every screen.
    """
    from personalscraper.app.library.one_title import OneTitle  # noqa: PLC0415 — the library tree loads here
    from personalscraper.app.trackers.media import say_library_titles  # noqa: PLC0415 — idem
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem

    titles = OneTitle(LibraryIndex(index_db))
    say_library_titles(titles)
    return titles


def _follow_titles(config: Config, ids: frozenset[int]) -> dict[int, str]:
    """Read the title of each follow a run names, from ``acquire.db``, opened for this call.

    Args:
        config: The typed configuration; ``acquire.db_path`` is resolved.
        ids: The follows.

    Returns:
        ``{follow id: title}`` for those that exist.
    """
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the acquisition tree loads here
    from personalscraper.app.trackers.media import asked_title  # noqa: PLC0415 — idem

    with closing(build_acquire_store(config.acquire)) as store:
        return {followed: title for followed in ids if (title := asked_title(store, followed)) is not None}


def _build_configuration_services(
    config: Config, app_store: AppStore, event_bus: EventBus, cross_seeds: CrossSeedService
) -> ConfigurationServices:
    """Build Settings' services (K8), inert: the files, ``app.db`` and ``acquire.db`` are opened at each call.

    The directory is the one the process names (``PERSONALSCRAPER_CONFIG``), the env file the
    environment's own: no request names either, so no write crosses environments.

    Args:
        config: The typed configuration; ``acquire.db_path`` is resolved.
        app_store: The environment's ``app.db``, where each process recorded its start.
        event_bus: The process's bus, where a save and a tracker's lift are announced.
        cross_seeds: Stops the running cross-seeds of a switch a save turns off.

    Returns:
        The bundle, with its one :class:`~personalscraper.app.configuration.restart.ConfigurationRestart`.
    """
    from personalscraper.app.configuration.catalogue import SettingsCatalogue  # noqa: PLC0415 — loads on first use
    from personalscraper.app.configuration.files import ConfigurationFiles  # noqa: PLC0415 — idem
    from personalscraper.app.configuration.restart import ConfigurationRestart  # noqa: PLC0415 — idem
    from personalscraper.app.configuration.save import ConfigurationSave  # noqa: PLC0415 — idem
    from personalscraper.app.configuration.secrets import ConfigurationSecrets  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.health import TrackerHealth  # noqa: PLC0415 — idem
    from personalscraper.conf.environment import current_environment  # noqa: PLC0415 — patched at source by tests
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — idem

    config_dir = resolve_config_path()
    env_path = env_file_path()
    # The boots repository opens ``app.db``: reached call by call, so building stays inert.
    restart = ConfigurationRestart(
        config_dir,
        env_path=env_path,
        boots=cast("BootRepository", _LazyBoots(app_store)),
        running=lambda: app_store.runs.running(),
    )
    return ConfigurationServices(
        settings=SettingsCatalogue(config_dir, current_environment()),
        files=ConfigurationFiles(config_dir, changed=restart.stale_files),
        save=ConfigurationSave(
            config_dir,
            env_path=env_path,
            health=TrackerHealth(
                cast("TrackerHealthSubStore", _PerCallTrackerHealth(config)),
                time.time,
                event_bus=event_bus,
                trackers=config.tracker.providers,
            ),
            event_bus=event_bus,
            restart_owed=restart.owed,
            cross_seeds=cross_seeds,
        ),
        secrets=ConfigurationSecrets(
            example_path=_ENV_EXAMPLE, env_path=env_path, event_bus=event_bus, restart_owed=restart.owed
        ),
        restart=restart,
    )


class _LazyBoots:
    """The boots of ``app.db`` as the restart status reads them, opening the store on first use."""

    def __init__(self, app_store: AppStore) -> None:
        """Hold the store without touching it.

        Args:
            app_store: The environment's ``app.db``.
        """
        self._app_store = app_store

    def all(self) -> tuple[ConfigurationBoot, ...]:
        """Read every process's recorded start.

        Returns:
            One per process.
        """
        return self._app_store.boots.all()


class _PerCallTrackerHealth:
    """The ``tracker_health`` sub-store over an acquire store opened and closed for each call."""

    def __init__(self, config: Config) -> None:
        """Hold the configuration; nothing is opened yet.

        Args:
            config: The typed configuration, which names ``acquire.db``.
        """
        self._config = config

    def __getattr__(self, name: str) -> Callable[..., object]:
        """Forward one sub-store method to a store of its own call.

        Args:
            name: The method asked for (``get``, ``record_ok``, ``disable``…).

        Returns:
            A callable that opens ``acquire.db``, calls the method and closes it.
        """
        from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the acquisition tree loads here

        def call(*args: object, **kwargs: object) -> object:
            """Make the call.

            Args:
                *args: The method's positional arguments.
                **kwargs: Its keyword arguments.

            Returns:
                What the method answers.
            """
            with closing(build_acquire_store(self._config.acquire)) as store:
                return getattr(store.tracker_health, name)(*args, **kwargs)

        return call


def _failure_of_run(app_db: Path, uid: RunUid) -> RunErrorCode | None:
    """Why a settled run did not do what it was asked, as its history says.

    Args:
        app_db: The application store.
        uid: The run.

    Returns:
        The code; ``None`` for a run that failed with none, and for a history that cannot be read (logged): the
        page that asked then goes on without it.
    """
    from personalscraper.app.history.reads import error_code_of  # noqa: PLC0415 — the history loads on first use
    from personalscraper.app.history.run_reader import RunHistoryIndex  # noqa: PLC0415 — idem

    try:
        with RunHistoryIndex(app_db).reader() as reader:
            row = reader.run(uid)
    except RunHistoryUnavailable:
        log.warning("app.acquisition.run_failure_unread", uid=uid, exc_info=True)
        return None
    return None if row is None else error_code_of(row.error_code)


def _search_counts_of_run(app_db: Path, uid: RunUid) -> SearchCounts | None:
    """What a settled run's search counted and its grab took, as its history says.

    Args:
        app_db: The application store.
        uid: The run.

    Returns:
        The counts; ``None`` for a run that counted no search.

    Raises:
        AppUnavailable: ``library.unavailable`` when the history cannot be read.
    """
    from personalscraper.app.acquisition.triggers import SearchCounts  # noqa: PLC0415 — loaded with the acquisition
    from personalscraper.app.errors import AppUnavailable, RefusalCode  # noqa: PLC0415 — loaded with the acquisition
    from personalscraper.app.history.run_reader import RunHistoryIndex  # noqa: PLC0415 — the history loads on first use

    try:
        with RunHistoryIndex(app_db).reader() as reader:
            row = reader.run(uid)
    except RunHistoryUnavailable as exc:
        # Never « nothing counted »: the reader would drop for good what it can still be told a second later.
        raise AppUnavailable("the run history does not answer", code=RefusalCode.LIBRARY_UNAVAILABLE) from exc
    steps = () if row is None else tuple(step.counts or {} for step in row.steps)
    searched = next((counts for counts in steps if "waiting" in counts), None)
    if searched is None:
        return None
    grabbed = next((counts["grabbed"] for counts in steps if "grabbed" in counts), 0)
    named = {one.name: searched.get(one.name, 0) for one in fields(SearchCounts) if one.name != "grabbed"}
    return SearchCounts(**named, grabbed=grabbed)


def _build_levers(config: Config, app_store: AppStore, event_bus: EventBus) -> PipelineLevers:
    """Build the pipeline's levers (K4b P21), inert: the run history is opened only to read the last run.

    Args:
        config: The typed configuration.
        app_store: The environment's ``app.db``.
        event_bus: The process's bus.

    Returns:
        The levers.
    """
    from personalscraper.app.history.run_reader import RunHistoryIndex  # noqa: PLC0415 — the levers load on first use
    from personalscraper.app.tunnels.levers import PipelineLevers  # noqa: PLC0415 — idem

    history_db = config.app_db_path
    return PipelineLevers(
        store=app_store,
        data_dir=config.paths.data_dir,
        open_index=RunHistoryIndex(history_db).reader,
        index_path=history_db,
        bus=event_bus,
        watch_enabled=config.watch.enabled,
    )


def _build_tunnel_services(
    config: Config,
    settings: Settings,
    providers: ProviderLookup,
    app_store: AppStore,
    credentials: CredentialService,
    event_bus: EventBus,
    plex: PlexClient | None,
) -> TunnelServices:
    """Build the tunnels' services (K4b), inert: the stores and the client are opened at each call.

    Args:
        config: The typed configuration; ``acquire.db_path`` and ``indexer.db_path`` are resolved.
        settings: The env-var settings an enqueue's search is bound with.
        providers: Where an enqueue and a decision's search find the provider clients.
        app_store: The environment's ``app.db``.
        credentials: Names the account a direct add or a requester-less follow is the ask of (ruling 9).
        event_bus: The process's bus.
        plex: The process's client of the Plex server, which a Plex match correction goes to; ``None``
            without a ``PLEX_TOKEN`` and under ``web.plex_sign_in_only``.

    Returns:
        The bundle.
    """
    from personalscraper.acquire.desired import cadence_from_config  # noqa: PLC0415 — the acquisition tree loads here
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the acquisition tree loads here
    from personalscraper.app.acquisition.follows import account_rights, requester_name  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.long_waits import LongWaits  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.search_schedule import ScheduledPasses  # noqa: PLC0415 — idem
    from personalscraper.app.decisions.search import v1_candidate_search  # noqa: PLC0415 — idem
    from personalscraper.app.decisions.staged_medium import DecisionMedia  # noqa: PLC0415 — idem
    from personalscraper.app.library.deletion import FollowUps  # noqa: PLC0415 — idem
    from personalscraper.app.schedulers.scheduler import LiveSchedules  # noqa: PLC0415 — idem
    from personalscraper.app.supervisor.hold import pipeline_paused  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.corrected import CorrectedMediaRead  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.lost_seeds import AcquireLostSeeds  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.arrivals import StagingTree  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.decisions import DecisionService  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.facts import (  # noqa: PLC0415 — idem
        AcquireFacts,
        AcquireRequests,
        AcquireTrackers,
        ProvenanceGrabDates,
        ReadingStore,
        SharedTorrentClient,
        WatchedDownloads,
        held_searches_under_way,
        queued_follow_passes,
        searches_under_way,
        takes_under_way,
    )
    from personalscraper.app.tunnels.film_ending import FilmJourneys, FollowEnding  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.plex import (  # noqa: PLC0415 — idem
        held_key,
        held_keys,
        held_title,
        identification_under,
        sheet_medium,
    )
    from personalscraper.app.tunnels.quarantine import Quarantine  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.read_model import CardReads, CardRequester, Queue, RequesterVia  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.shared_reading import SharedReading  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.show_ending import EndedShows  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.staging import LibraryJournal, StagedMedia  # noqa: PLC0415 — idem
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — tests patch it at its source module
    from personalscraper.conf.staging import folder_names_of, library_series_of  # noqa: PLC0415 — idem
    from personalscraper.core.media_types import FileType  # noqa: PLC0415 — idem
    from personalscraper.indexer.ownership import IndexerOwnershipChecker  # noqa: PLC0415 — idem
    from personalscraper.ingest.tracker import IngestTracker, tracker_file  # noqa: PLC0415 — idem
    from personalscraper.lock import tunnel_locks_dir_for, tunnel_waits_on_held  # noqa: PLC0415 — idem

    acquire_db = config.acquire.db_path
    index_db = config.indexer.db_path
    assert acquire_db is not None and index_db is not None  # resolved by the config loader
    tunnels = TunnelService(
        store=app_store,
        event_bus=event_bus,
        requesters=AcquireRequesters(acquire_db),
        plex=plex,
        requests=AcquireRequests(lambda: build_acquire_store(config.acquire)),
    )
    # A match the operator confirms ends its journey here: its follow ends with it (2026-09-15, 2026-12-29).
    FollowEnding(
        app_store.tunnels,
        lambda: build_acquire_store(config.acquire),
        FilmJourneys(config.app_db_path).on_their_way,
        EndedShows.for_environment(config, settings),
        config.paths.data_dir,
    ).subscribe(event_bus)
    search = v1_candidate_search(config, settings, providers)
    active = config.torrent.active and not config.torrent.active_client_disabled()
    client = SharedTorrentClient(config.torrent) if active else None
    # ONE TITLE PER MEDIUM (row 811): built once, so the cards of one read share one read of the library.
    titles = _one_title(index_db)
    search_fire = ScheduledPasses(LiveSchedules(resolve_config_path(), config.schedules).read).first_from

    name_of = partial(requester_name, app_store)

    def owner() -> AccountId:
        """The account unattended acts are attributed to: the system actor's (ruling 9).

        Returns:
            Its key.
        """
        return credentials.system_actor().account_id

    locks_dir = tunnel_locks_dir_for(config.paths.data_dir)

    def open_cards() -> CardReads:
        """Build the card reads for one call: the owner named now, the stores opened by each read.

        Returns:
            The reads.
        """
        owner_id = owner()
        # ONE STORE FOR ONE READING of the queue: its facts open it once for a torrent, a download, a tracker.
        one_store = ReadingStore(lambda: build_acquire_store(config.acquire))
        return CardReads(
            app_store.tunnels,
            AcquireFacts(
                open_store=one_store.open,
                name_of=name_of,
                owner=owner,
                cadence=cadence_from_config(config.acquire.cadence),
                search_fire=search_fire,
                open_ownership=lambda: IndexerOwnershipChecker(index_db),
                queued_follows=lambda: queued_follow_passes(app_store.runs),
                searches=lambda: searches_under_way(app_store.runs),
                searched_rows=lambda: held_searches_under_way(app_store.runs),
                takes=lambda: takes_under_way(app_store.runs),
                titles=titles,
                on_its_way=_way_of(config, acquire_db),
                holds=lambda: account_rights(app_store),
            ),
            WatchedDownloads(client, one_store.open) if client is not None else _NoDownloads(),
            StagingTree(config),
            owner=CardRequester(owner_id, name_of(owner_id)[0], RequesterVia.QBITTORRENT),
            staging_root=config.paths.staging_dir,
            trackers=AcquireTrackers(
                open_store=one_store.open,
                names=lambda: [name for name, tracker in config.tracker.providers.items() if tracker.enabled],
            ),
            medium_waits=lambda tunnel_id: tunnel_waits_on_held(tunnel_id, locks_dir),
            paused=lambda: pipeline_paused(config.paths.data_dir),
            filings=lambda: app_store.filings.of_tunnels(),
            show_dirs=folder_names_of(config, FileType.TVSHOW),
            film_dirs=folder_names_of(config, FileType.MOVIE),
            library_series=library_series_of(config),
            # The arrival watch's own record: a complete download it lists is never taken again, and its card
            # says so.
            ingested=lambda info_hash: IngestTracker(tracker_file(config.paths.data_dir)).is_ingested(info_hash),
            parked=StagingTree(config).parked_folders,
            long_waits=LongWaits(one_store.open, owner=lambda: owner_id),
            lost=AcquireLostSeeds(
                one_store.open,
                CorrectedMediaRead(app_store.tunnels, held_key, identification_under(config.paths.staging_dir)),
            ),
            videos=lambda folder: None if (held := videos_in(folder)) is None else [one.name for one in held],
            held_title=held_title,
            held_key=held_key,
            sheet_medium=sheet_medium,
            remarks=lambda tunnel_id: remarks_of(config.paths.data_dir, tunnel_id),
            name_of=name_of,
            reading=one_store.reading,
        )

    shared_queue: SharedReading[Queue] = SharedReading()

    def read_queue(reader: Actor) -> Queue:
        """Read the queue for an account, sharing a reading that begins after this call.

        Args:
            reader: The account; everything its answer depends on is its value.

        Returns:
            The queue.
        """
        return shared_queue.read(reader, lambda: open_cards().queue(reader))

    decisions = DecisionService(
        db_path=config.app_db_path,
        store=app_store,
        tunnels=tunnels,
        search=search,
        staging_root=config.paths.staging_dir,
        bus=event_bus,
    )
    follow_ups = FollowUps()

    def told_plex(folder: Path) -> None:
        """Tell Plex a library folder changed, apart from the answer.

        Args:
            folder: It.
        """
        if plex is not None:
            follow_ups.start(partial(plex.changed, folder))

    return TunnelServices(
        tunnels=tunnels,
        staged=StagedMedia(
            config=config,
            store=app_store,
            tunnels=tunnels,
            journal=LibraryJournal(config.app_db_path),
            search=search,
            client=client,
            tracker_path=tracker_file(config.paths.data_dir),
            grabs=ProvenanceGrabDates(lambda: build_acquire_store(config.acquire)),
            bus=event_bus,
            askers=lambda folder, journeys: open_cards().folder_askers(folder, journeys),
        ),
        quarantine=Quarantine(
            config=config,
            store=app_store,
            journal=LibraryJournal(config.app_db_path),
            # A client configured and switched off still holds its torrents: it lists none, and nothing is deleted.
            torrents=SharedTorrentClient(config.torrent).every if config.torrent.active else None,
            bus=event_bus,
            folder_now=decisions.folder_now,
            told_plex=told_plex,
        ),
        cards=open_cards,
        queue=read_queue,
        levers=_build_levers(config, app_store, event_bus),
        decisions=decisions,
        decision_media=lambda: DecisionMedia(
            app_store.tunnels,
            StagingTree(config),
            staging_root=config.paths.staging_dir,
            held_key=held_key,
            held_keys=held_keys,
        ),
    )


class _NoDownloads:
    """The card's download facts where no torrent client is configured: no torrent is held."""

    def download(self, info_hash: str) -> None:
        """Hold no torrent.

        Args:
            info_hash: The hash asked.

        Returns:
            ``None``.
        """
        return None


class _AppTunnels:
    """The tunnels of ``app.db`` as the downloads read takes them, opening the store on first use."""

    def __init__(self, app_store: AppStore) -> None:
        """Hold the store without touching it.

        Args:
            app_store: The environment's ``app.db``.
        """
        self._app_store = app_store

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel.

        Args:
            info_hash: The torrent's hash.

        Returns:
            The tunnel, or ``None``.
        """
        return self._app_store.tunnels.by_hash(info_hash)

    def by_hashes(self, hashes: Iterable[str]) -> dict[str, Tunnel]:
        """Return the tunnel of each torrent of a list.

        Args:
            hashes: The torrents' hashes.

        Returns:
            Hash → its tunnel; a torrent with none is absent.
        """
        return self._app_store.tunnels.by_hashes(hashes)

    def filed_by(self, tunnel_id: TunnelId) -> list[FiledRelease]:
        """Return the records in place that carry a tunnel.

        Args:
            tunnel_id: The tunnel.

        Returns:
            Its records.
        """
        return self._app_store.tunnels.filed_by(tunnel_id)

    def library_corrections(self) -> list[LibraryCorrection]:
        """Return the corrections of library folders.

        Returns:
            Them, oldest first.
        """
        return self._app_store.tunnels.library_corrections()


def _build_tracker_services(
    config: Config, app_store: AppStore, runs: RunService, event_bus: EventBus, providers: ProviderLookup
) -> TrackerServices:
    """Build the trackers' services (K5, K6), inert: ``acquire.db`` and the client are opened at each call.

    No tracker is called by them: every figure is what ``acquire.db`` holds, a draft's page being its
    publisher's to name. The three reads of the cross-seed share one
    :class:`~personalscraper.app.trackers.pairs.PairsRead`, and read its switches again from the files,
    so one saved shows without a restart.

    Args:
        config: The typed configuration; ``acquire.db_path`` and ``indexer.db_path`` are resolved.
        app_store: The environment's ``app.db``, whose tunnels name an entry's medium.
        runs: The run queue a hand cross-seed search is asked in.
        event_bus: The process's bus, where a removal's events are emitted.
        providers: The process's provider lookup, where a sheet's TMDB poster is read.

    Returns:
        The bundle.
    """
    from personalscraper.acquire.standing import tracker_economies  # noqa: PLC0415 — idem
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the acquisition tree loads here
    from personalscraper.acquire.title_ids import AcquireTitleIds  # noqa: PLC0415 — idem
    from personalscraper.app import torrent_session  # noqa: PLC0415 — loads the torrent clients
    from personalscraper.app.configuration.switches import LiveSwitches  # noqa: PLC0415 — idem
    from personalscraper.app.supervisor.cross_seed_execution import publishers_of  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.corrected import CorrectedMediaRead  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.cross_seed import CrossSeedService  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.downloads import DownloadsRead  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.held_poster import held_posters, media_in  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.ledger import LedgerRead  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedRead  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.obligations import ObligationsRead  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.pairs import PairsRead, draft_pages  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.publication import UploadService  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.ratio_control import RatioControlService  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.ratio_keeper import RatioKeeperService  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.ratio_measures import RatioMeasureService  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.roster import TrackerRoster  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.service import DownloadService, TrackerService  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.sheet_medium import TmdbPosters, library_medium_factory  # noqa: PLC0415 — idem
    from personalscraper.app.trackers.title_ids import TunnelTitleIds  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.plex import held_key, identification_under  # noqa: PLC0415 — idem
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — idem
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem
    from personalscraper.indexer.mediainfo import MediaInfoWrapper  # noqa: PLC0415 — idem

    active = config.torrent.active and not config.torrent.active_client_disabled()

    def session() -> AbstractContextManager[QBitClient | None]:
        """Borrow the process's download client.

        Returns:
            The borrowing, yielding ``None`` when no client is configured.
        """
        return torrent_session.shared_torrent_client(config.torrent) if active else nullcontext(None)

    def open_store() -> ConcreteAcquireStore:
        """Open ``acquire.db`` for one call.

        Returns:
            The store.
        """
        return build_acquire_store(config.acquire)

    def asked_cross_seeds() -> list[CrossSeedJob]:
        """Read what the cross-seed lane still holds.

        Returns:
            The jobs of its running and queued requests.
        """
        runs = app_store.runs
        return [request.cross_seed_job for request in (*runs.running(Lane.CROSS_SEED), *runs.queued(Lane.CROSS_SEED))]

    def title_ids(store: AcquireStore) -> TunnelTitleIds:
        """Name a torrent's title for one gesture.

        Args:
            store: The gesture's open store.

        Returns:
            What names it.
        """
        return TunnelTitleIds(AcquireTitleIds(store), tunnels, lambda info_hash: corrected.read(store, [info_hash]))

    index_db = config.indexer.db_path
    acquire_db = config.acquire.db_path
    assert index_db is not None and acquire_db is not None  # resolved by the config loader
    tunnels = _AppTunnels(app_store)
    corrected = CorrectedMediaRead(tunnels, held_key, identification_under(config.paths.staging_dir))
    pairs = PairsRead(
        tunnels, asked_cross_seeds, draft_url=draft_pages(lambda: publishers_of(event_bus)), corrected=corrected
    )
    switches = LiveSwitches(resolve_config_path(), config).read
    roster = TrackerRoster(config, open_store, session, pairs=pairs, switches=switches, corrected=corrected)
    downloads = DownloadService(
        DownloadsRead(
            config,
            open_store,
            tunnels,
            session,
            pairs=pairs,
            switches=switches,
            held_posters=lambda: held_posters(LibraryIndex(index_db), acquire_db),
            corrected=corrected,
            media_in=lambda folders: media_in(LibraryIndex(index_db), folders),
        ),
        ObligationsRead(
            open_store,
            economies=tracker_economies(config.tracker.providers),
            torrent=config.torrent,
            session=session,
            corrected=corrected,
        ),
        MediaCrossSeedRead(config, open_store, tunnels, session, pairs=pairs, switches=switches, corrected=corrected),
        config=config,
        session=session,
        open_store=open_store,
        event_bus=event_bus,
        journal=build_engine_ports(config).destruction,
    )
    cross_seed = CrossSeedService(
        config=config,
        session=session,
        open_store=open_store,
        event_bus=event_bus,
        title_ids=title_ids,
        pairs=pairs,
        switches=switches,
        runs=runs,
    )
    # One poster reader for the process: its memo serves every sheet built, not one build.
    posters = TmdbPosters(providers)
    uploads = UploadService(
        session=session,
        open_store=open_store,
        event_bus=event_bus,
        title_ids=title_ids,
        pairs=pairs,
        switches=switches,
        runs=runs,
        asked=asked_cross_seeds,
        medium=library_medium_factory(tunnels, lambda: LibraryIndex(index_db), posters, corrected),
        streams=lambda: MediaInfoWrapper(min_size_mb=0),
    )
    return TrackerServices(
        roster=TrackerService(roster, LedgerRead(config, open_store), bus=event_bus),
        downloads=downloads,
        cross_seed=cross_seed,
        uploads=uploads,
        measures=RatioMeasureService(open_store),
        keeper=RatioKeeperService(
            session,
            switches=switches,
            open_store=open_store,
            engine_running=lambda: runs.queue_view().lease_live,
        ),
        ratio=RatioControlService(open_store, runs, switches=switches),
    )


def _build_acquisition_services(
    config: Config,
    providers: LazyProviders,
    app_store: AppStore,
    runs: RunService,
    credentials: CredentialService,
    view: CatalogueView,
    event_bus: EventBus,
    on_its_way: OnItsWay,
) -> AcquisitionServices:
    """Build the acquisition's services (K3), inert, and subscribe the follows to the rights' moves.

    The follows WRITE ``acquire.db`` (the requesters and their projection), so each call opens the
    store as v0's acquisition routes do (``build_acquire_store``: opened, and migrated when behind, on
    first access, closed after the call), and the library's ownership reader beside it. The follows
    and the season ask serialise their writes by the store's own transaction (``BEGIN IMMEDIATE``),
    which holds across processes.

    Args:
        config: The typed configuration; ``acquire.db_path`` and ``indexer.db_path`` are resolved.
        providers: Where the search finds the provider clients.
        app_store: The environment's ``app.db``.
        runs: The supervisor's queue the primes are asked of.
        credentials: Names the account an unattended or requester-less act is the ask of (ruling 9).
        view: The aired catalogue and the ownership the library services share.
        event_bus: The process's bus, whose ``AccountRightsChanged`` re-projects the follows.
        on_its_way: Reads what is on its way to the library.

    Returns:
        The bundle.
    """
    from personalscraper.acquire.airing import poll_catalog  # noqa: PLC0415 — idem
    from personalscraper.acquire.delete_authority import (  # noqa: PLC0415 — idem
        DeleteAuthority,
        build_delete_authority,
    )
    from personalscraper.acquire.desired import cadence_from_config  # noqa: PLC0415 — idem
    from personalscraper.acquire.domain import FollowedSeries  # noqa: PLC0415 — idem
    from personalscraper.acquire.entry_tracker import EntryTracker  # noqa: PLC0415 — idem
    from personalscraper.acquire.standing import tracker_economies  # noqa: PLC0415 — idem
    from personalscraper.acquire.store import (  # noqa: PLC0415 — the acquisition tree loads when these services are built
        build_acquire_store,
    )
    from personalscraper.app.acquisition.completeness import (  # noqa: PLC0415 — idem
        FollowCompleteness,
    )
    from personalscraper.app.acquisition.follow_repository import FollowRepository  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.follows import FollowService, account_rights  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.held_films import IndexedFilms  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.held_titles import held_titles  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.model import FollowId  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.new_seasons import NewSeasons  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.owned_copy import OwnedCopyReader, filing_authority  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.ranking import RankingPreview  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.recommendation_sources import (  # noqa: PLC0415 — idem
        RecommendationSources,
        recommendation_sources_missing,
    )
    from personalscraper.app.acquisition.rejection_repository import AccountRejections  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.releases import ReleaseOffers  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.removed_downloads import RemovedDownloads  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.replacement import already_asks, lines_held  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.search import (  # noqa: PLC0415 — idem
        ProviderSearch,
        scoped_provider_clients,
    )
    from personalscraper.app.acquisition.search_schedule import ScheduledPasses, scheduled_cron  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.seasons import IndexedShows, SeasonAsk  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.suggestions import Suggestions, cursor_key_path  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.triggers import AcquisitionRuns  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.viewed_titles import episodes_seen, seen_titles, viewed_seeds  # noqa: PLC0415 — idem
    from personalscraper.app.configuration.switches import LiveSwitches  # noqa: PLC0415 — idem
    from personalscraper.app.schedulers.scheduler import LiveSchedules  # noqa: PLC0415 — idem
    from personalscraper.app.torrent_session import shared_torrent_client  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.facts import NeverTaken, SharedTorrentClient  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.film_ending import FilmJourneys  # noqa: PLC0415 — idem
    from personalscraper.conf.environment import current_environment  # noqa: PLC0415 — idem
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — tests patch it at its source module
    from personalscraper.conf.models.schedules import JobId  # noqa: PLC0415 — idem
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem
    from personalscraper.indexer.ownership import IndexerOwnershipChecker  # noqa: PLC0415 — idem
    from personalscraper.ingest.tracker import IngestTracker, tracker_file  # noqa: PLC0415 — idem
    from personalscraper.scraper.artwork import poster_to_file  # noqa: PLC0415 — idem

    index_db = config.indexer.db_path
    assert index_db is not None  # resolved by the config loader

    def owner() -> AccountId:
        """The account a requester-less follow is the ask of: the system actor's (ruling 9).

        Returns:
            Its key.
        """
        return credentials.system_actor().account_id

    def open_store() -> ConcreteAcquireStore:
        """Open the acquire store for one call.

        Returns:
            The store, inert until first access.
        """
        return build_acquire_store(config.acquire)

    def open_ownership() -> IndexerOwnershipChecker:
        """Open the library's ownership reader for one call.

        Returns:
            The reader, inert until first lookup.
        """
        return IndexerOwnershipChecker(index_db)

    schedules = LiveSchedules(resolve_config_path(), config.schedules).read

    def asks_follow(reader: Actor, row: FollowedSeries) -> bool:
        """Whether an account is one of a follow's own requesters, whatever else its role reads.

        Args:
            reader: The account.
            row: The follow's row.

        Returns:
            Whether :meth:`Follow.ask_of` finds its ask; ``False`` for a row gone meanwhile.
        """
        with closing(open_store()) as store:
            follow = None if row.id is None else FollowRepository(store).get_by_id(FollowId(row.id))
        return follow is not None and follow.ask_of(reader.account_id, owner=owner()) is not None

    held_films = IndexedFilms(LibraryIndex(index_db), open_store=open_store)
    # ONE TITLE PER MEDIUM (row 811): the library's titles, read by every composing read of the acquisition.
    titles = _one_title(index_db)
    # ONE POSTER PER MEDIUM: before its folder holds one, the follow's is chosen as the scrape will choose it.
    poster_of = partial(poster_to_file, artwork_language=config.scraper.artwork_language)

    def build_authority(store: ConcreteAcquireStore, client: object | None) -> DeleteAuthority:
        """The filing's delete authority over one store and the borrowed client, as the pipeline builds it.

        Args:
            store: The acquire store.
            client: The download client, ``None`` when none answers.

        Returns:
            The authority; it emits on the process's bus (the read emits nothing).
        """
        return build_delete_authority(
            store=store,
            torrent_client=client,  # type: ignore[arg-type]  # the session's client, read only here
            economy=tracker_economies(config.tracker.providers),
            scope=config.torrent.active_scope(),
            event_bus=event_bus,
            entry_tracker=EntryTracker(config),
            awaits_client=not config.torrent.client_off(),
        )

    def asks_replacement(reader: Actor, row: FollowedSeries, film: HeldFilm) -> bool:
        """Whether an account is among those a film's running replacement is asked by.

        Args:
            reader: The account.
            row: The film's follow.
            film: The copy held.

        Returns:
            Whether a second ask of the same would be refused.
        """
        with closing(open_store()) as store:
            follow = None if row.id is None else FollowRepository(store).get_by_id(FollowId(row.id))
        own = None if follow is None else follow.ask_of(reader.account_id, owner=owner())
        return already_asks(own, account_rights(app_store), lines_held(film))

    owned_copies = OwnedCopyReader(
        held=held_films,
        authority=partial(
            filing_authority, open_store, partial(shared_torrent_client, config.torrent), build_authority
        ),
        open_store=open_store,
        asks=asks_replacement,
    )

    def read_show(ref: MediaRef, title: str, today: date) -> SeriesCatalog | None:
        """Read a show at its provider now; ``None`` when it does not answer."""
        registry = providers.registry()
        if registry is None:
            return None
        asked = FollowedSeries(media_ref=ref, title=title, added_at=0, kind="show")
        return next(iter(poll_catalog([asked], registry, today=today)), None)

    acquire_db = config.acquire.db_path
    assert acquire_db is not None  # resolved by the config loader
    # The general quality profile, as the files say it now.
    switches = LiveSwitches(resolve_config_path(), config)
    library_shows = IndexedShows(index=LibraryIndex(index_db), view=view)
    follows = FollowService(
        general=lambda: switches.read().acquire,
        shows=library_shows,
        read_show=read_show,
        poster_of=poster_of,
        open_store=open_store,
        open_ownership=open_ownership,
        app_store=app_store,
        runs=runs,
        owner=owner,
        system=credentials.system_actor,
        bus=event_bus,
        clients=lambda: scoped_provider_clients(providers),
        cadence=cadence_from_config(config.acquire.cadence),
        search_fire=ScheduledPasses(schedules).first_from,
        held_films=held_films,
        titles=titles,
        journeys=FilmJourneys(config.app_db_path),
        on_its_way=on_its_way.read,
        # Leaving a follow ends the grabbed ask whose complete download the arrival watch will never take.
        never_taken=NeverTaken(
            SharedTorrentClient(config.torrent).read_downloads,
            app_store.tunnels.by_hash,
            lambda info_hash: IngestTracker(tracker_file(config.paths.data_dir)).is_ingested(info_hash),
        )
        if config.torrent.active and not config.torrent.active_client_disabled()
        else None,
    )
    follows.subscribe(event_bus)
    removed = (
        RemovedDownloads(
            open_store=open_store,
            listed=SharedTorrentClient(config.torrent).listed,
            journeyed=lambda info_hash: app_store.tunnels.by_hash(info_hash) is not None,
            bus=event_bus,
        )
        if config.torrent.active and not config.torrent.active_client_disabled()
        else None
    )

    return AcquisitionServices(
        follows=follows,
        seasons=SeasonAsk(
            open_store=open_store,
            open_ownership=open_ownership,
            shows=library_shows,
            app_store=app_store,
            runs=runs,
            owner=owner,
            bus=event_bus,
            on_its_way=on_its_way.taken_now,
            removed=removed,
        ),
        completeness=FollowCompleteness(
            open_store=open_store,
            open_ownership=open_ownership,
            owner=owner,
            titles=titles,
            on_its_way=on_its_way.read,
        ),
        releases=ReleaseOffers(open_store=open_store, owner=owner),
        ranking=RankingPreview(
            standing_of=ratio_standing_of(open_store, tracker_economies(config.tracker.providers)),
            known_trackers=list(config.tracker.providers),
        ),
        search=ProviderSearch(
            clients=lambda: scoped_provider_clients(providers),
            indexer_db=index_db,
            follows=_PerCallFollowLookup(open_store),
            owned_copy=owned_copies.owned_copy,
            titles=titles,
            asks=asks_follow,
            poster_of=poster_of,
        ),
        suggestions=Suggestions(
            open_store=open_store,
            open_ownership=open_ownership,
            open_index=LibraryIndex(index_db).reader,
            cursor_key=partial(load_or_make_key, cursor_key_path(store_path(config.paths.data_dir, StoreName.APP))),
            rejections=AccountRejections(app_store),
            owner=owner,
            bus=event_bus,
            sources_missing=partial(recommendation_sources_missing, config),
            titles=titles,
            refresh_cron=lambda: scheduled_cron(JobId.SUGGESTIONS_REFRESH, current_environment(), schedules()),
            held=lambda: held_titles(LibraryIndex(index_db)),
            watchlist=lambda actor: app_store.plex_watchlist.rows(actor.account_id),
            viewed=lambda actor, store: viewed_seeds(app_store, actor.account_id, store.catalogue, now=time.time()),
            seen=lambda actor: seen_titles(app_store, actor.account_id),
            episodes_seen=lambda actor: episodes_seen(app_store, actor.account_id),
            new_seasons=NewSeasons(open_index=LibraryIndex(index_db).reader, open_store=open_store).read,
        ),
        sources=RecommendationSources(config=config, open_store=open_store),
        triggers=AcquisitionRuns(
            open_store=open_store,
            runs=runs,
            owner=owner,
            schedules=schedules,
            failure_of=partial(_failure_of_run, config.app_db_path),
            search_counts_of=partial(_search_counts_of_run, config.app_db_path),
            open_ownership=open_ownership,
            removed=removed,
            on_its_way=on_its_way.taken_now,
        ),
    )


def ratio_standing_of(
    open_store: Callable[[], AcquireStore], economies: Mapping[str, TrackerEconomyConfig]
) -> Callable[[str], str | None]:
    """Build the resolver of a tracker's ratio standing, reading its newest reading on each call.

    The ONE derivation :class:`~personalscraper.acquire.standing.RatioStanding` is, over a store
    opened for the call, so a ratio written after boot is seen by the next one; a tracker that
    declares no economy opens nothing. A tracker with no ratio read (its client publishes
    no account statistics, or its ratio is infinite or absent) reads ``None``.

    Args:
        open_store: Opens the acquire store for one call (closed after it).
        economies: Tracker name → its ``economy`` block, for the trackers that declare one.

    Returns:
        Tracker name → its standing, or ``None``.
    """
    from personalscraper.acquire.standing import RatioStanding  # noqa: PLC0415 — the acquisition tree loads when these services are built

    def standing_of(tracker: str) -> str | None:
        """Say where one tracker's ratio stands now.

        Args:
            tracker: The tracker's name.

        Returns:
            The standing, or ``None`` when it declares no economy or no ratio was recorded.
        """
        if tracker not in economies:
            return None
        with closing(open_store()) as store:
            return RatioStanding(store.tracker_observations, economies).of(tracker)

    return standing_of


class _PerCallFollowLookup:
    """The provider search's follow lookup over an acquire store opened for each call."""

    def __init__(self, open_store: Callable[[], AcquireStore]) -> None:
        """Hold the opener; nothing is opened yet.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
        """
        self._open_store = open_store

    def find_all_by_refs(self, lookups: Sequence[tuple[MediaRef, FollowKind | None]]) -> list[list[FollowedSeries]]:
        """Look up a page of media in one query.

        Args:
            lookups: The ``(ref, kind)`` pairs of the page.

        Returns:
            One list of rows per lookup.
        """
        with closing(self._open_store()) as store:
            return store.follow.find_all_by_refs(lookups)


def _build_playback(
    config: Config, settings: Settings, app_store: AppStore, event_bus: EventBus
) -> tuple[PlaybackService, RemoteService]:
    """Build PlexRemote's reads and its remote.

    Inert: ``app.db``, the library's index and Plex are asked at the first read.

    Args:
        config: The typed configuration (``playback``, ``web.plex_sign_in_only``).
        settings: The env-var settings (``PLEX_URL``, ``PLEX_TOKEN``).
        app_store: The environment's ``app.db``.
        event_bus: Where a command taken is said.

    Returns:
        The reads, which relay no picture without a Plex token; and the remote, on unless ``playback.remote`` is false.
    """
    from personalscraper.api.plex_playback import PlexPlayback  # noqa: PLC0415 — loaded where Plex is read
    from personalscraper.api.plex_remote import PlexRemote  # noqa: PLC0415 — idem
    from personalscraper.app.library.one_title import titles_of  # noqa: PLC0415 — the library tree loads here
    from personalscraper.app.playback.service import PlaybackService, PlaybackView  # noqa: PLC0415 — idem
    from personalscraper.app.playback.shared import Link  # noqa: PLC0415 — idem
    from personalscraper.app.playback.shelf import PlexShelf  # noqa: PLC0415 — idem
    from personalscraper.app.remote.service import RemoteService  # noqa: PLC0415 — idem
    from personalscraper.conf.environment import current_environment  # noqa: PLC0415 — patched at source by tests

    library = library_settings(config, settings)
    plex = PlexPlayback(library.plex_url, library.plex_token) if library.plex_token else None
    may = partial(may_command, config)
    client = None
    if config.playback.remote and library.plex_token:
        client = PlexRemote(
            library.plex_url,
            library.plex_token,
            # Stable across restarts, one per environment: a play queue and a device's commands are tied to it.
            identifier=f"torrentmate-remote-{current_environment()}",
            may_command=may,
        )

    def link_of(account_id: str) -> Link | None:
        """Read an account's link to plex.tv.

        Args:
            account_id: The account.

        Returns:
            Its plex.tv id, whether it owns the server, and its uuid; ``None`` when not linked.
        """
        link = app_store.accounts.plex_link(AccountId(account_id))
        return None if link is None else (link.plex_id, link.server_access == "owner", link.plex_uuid)

    view = PlaybackView(
        app_store, book=titles_of(config).book, link_of=link_of, picture=None if plex is None else plex.picture
    )
    shelf = None if plex is None else PlexShelf(plex)
    remote = RemoteService(app_store, reads=view, plex=plex, remote=client, may_command=may, bus=event_bus, shelf=shelf)
    remote.join()
    return PlaybackService(app_store, view, shelf=shelf), remote


def playback_listener(config: Config, settings: Settings, event_bus: EventBus) -> PlaybackListener | None:
    """Build the supervisor's listener on the Plex server, on a connection of ``app.db`` of its own.

    Args:
        config: The typed configuration (``playback``, ``web.plex_sign_in_only``).
        settings: The env-var settings (``PLEX_URL``, ``PLEX_TOKEN``).
        event_bus: Where the moves are said.

    Returns:
        The listener; ``None`` where nothing is recorded, or no Plex token serves more than the sign-in.
    """
    from personalscraper.api.plex_playback import PlexPlayback  # noqa: PLC0415 — loaded where Plex is read
    from personalscraper.app.playback.history import PlaybackHistory, PlexHome  # noqa: PLC0415 — idem
    from personalscraper.app.playback.listener import PlaybackListener  # noqa: PLC0415 — idem
    from personalscraper.conf.environment import current_environment  # noqa: PLC0415 — patched at source by tests

    library = library_settings(config, settings)
    if not config.playback.record or not library.plex_token:
        return None
    store = build_app_store(config)
    client = PlexPlayback(library.plex_url, library.plex_token)

    def home() -> PlexHome | None:
        """Read the owner's Plex Home from plex.tv.

        Returns:
            It; ``None`` when plex.tv does not say.
        """
        with store.immediate():
            identifier = store.settings.setting(CLIENT_IDENTIFIER_SETTING)
            if identifier is None:
                identifier = uuid.uuid4().hex
                store.settings.set_setting(CLIENT_IDENTIFIER_SETTING, identifier)
        account = PlexAccountClient(product=PRODUCTS[current_environment()], client_identifier=identifier)
        try:
            users = account.home_users(library.plex_token)
        except PlexAccountError:
            return None
        owner = next((number for number, admin in users.items() if admin), None)
        return PlexHome(owner_plex_id=owner, members=frozenset(users))

    history = PlaybackHistory(store, client, home=home)
    return PlaybackListener(store, client, history, event_bus, keep_days=config.playback.keep_days)


def _build_plex_sign_in(
    config: Config,
    settings: Settings,
    app_store: AppStore,
    credentials: CredentialService,
    event_bus: EventBus,
    server: PlexClient | None,
) -> PlexSignInService:
    """Build the Plex door: the vault, the managed server and plex.tv's account client.

    Inert: plex.tv and the server are asked on the first sign-in only. A malformed
    ``PLEX_TOKEN_KEYS`` does not stop the process — the CLI and the password door must still
    run — it is logged by key position and the door keeps no token, as without a key.

    Args:
        config: The typed configuration (``web.plex_forward_url``).
        settings: The env-var settings (``PLEX_TOKEN``, ``PLEX_TOKEN_KEYS``).
        app_store: The environment's ``app.db``.
        credentials: The credential service, which opens the session.
        event_bus: The bus E8 is published on.
        server: The process's client of the Plex server ``PLEX_URL`` names; ``None``
            without a ``PLEX_TOKEN``.

    Returns:
        The door; with no ``PLEX_TOKEN`` it has no server and admits nobody.
    """
    from personalscraper.conf.environment import current_environment  # noqa: PLC0415 — patched at source by tests

    keys_malformed = False
    try:
        vault = TokenVault.from_settings(settings)
    except MalformedTokenKey as exc:
        log.error("plex_token.keys_malformed", error=str(exc))
        vault, keys_malformed = None, True
    return PlexSignInService(
        app_store,
        credentials,
        vault=vault,
        client_factory=lambda product, client_id: PlexAccountClient(product=product, client_identifier=client_id),
        server=server,
        server_token=settings.plex_token,
        environment=current_environment(),
        forward_url=config.web.plex_forward_url,
        bus=event_bus,
        vault_keys_malformed=keys_malformed,
    )


def _never_filed(config: Config) -> Callable[[Mapping[str, int | None]], Collection[str]] | None:
    """Give « what is on its way » the reading of the downloads that will never be filed.

    Args:
        config: The typed configuration.

    Returns:
        The reading, the download client asked at each one; ``None`` where none is configured, or it is off.
    """
    if not config.torrent.active or config.torrent.active_client_disabled():
        return None
    from personalscraper.app.tunnels.facts import (  # noqa: PLC0415 — the acquisition tree loads here
        NeverTaken,
        SharedTorrentClient,
        never_filed,
    )
    from personalscraper.app.tunnels.repository import TunnelRepository  # noqa: PLC0415 — idem
    from personalscraper.core.sqlite import connect_read_only  # noqa: PLC0415 — idem
    from personalscraper.ingest.tracker import IngestTracker, tracker_file  # noqa: PLC0415 — idem

    def journey_of(info_hash: str) -> Tunnel | None:
        """Read a torrent's journey from ``app.db``, opened for this read."""
        with closing(connect_read_only(config.app_db_path)) as conn:
            return TunnelRepository(conn).by_hash(info_hash)

    return never_filed(
        NeverTaken(
            SharedTorrentClient(config.torrent).read_downloads,
            journey_of,
            lambda info_hash: IngestTracker(tracker_file(config.paths.data_dir)).is_ingested(info_hash),
        )
    )


def _way_of(config: Config, acquire_db: Path, asked: Callable[[], Iterable[AskedUnit]] = tuple) -> OnItsWay:
    """Build the reader of what is on its way, the same facts for every screen and for the engine.

    Args:
        config: The configuration.
        acquire_db: ``acquire.db``.
        asked: Reads what the shows are asked for, no release taken yet; nothing for who asks what is taken alone.

    Returns:
        It.
    """
    from personalscraper.app.tunnels.filed_index import index_owed  # noqa: PLC0415 — the engine loads lazily
    from personalscraper.app.tunnels.on_its_way import OnItsWay  # noqa: PLC0415 — idem

    return OnItsWay(
        app_db=config.app_db_path,
        acquire_db=acquire_db,
        asked=asked,
        unindexed=partial(index_owed, config.paths.data_dir),
        never_filed=_never_filed(config),
    )


def _on_its_way(config: Config, app_store: AppStore, credentials: CredentialService) -> OnItsWay:
    """Build the one reader of what is on its way to the library, for the figures and the season's ask.

    Args:
        config: The typed configuration.
        app_store: The environment's ``app.db``.
        credentials: Names the account a requester-less follow is the ask of (ruling 9).

    Returns:
        The reader; nothing is opened until a read.
    """
    from personalscraper.acquire.store import AcquireStore  # noqa: PLC0415 — the acquisition tree loads here
    from personalscraper.app.acquisition.follows import account_rights, requester_name  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.facts import (  # noqa: PLC0415 — idem
        AcquireFacts,
        AcquireTrackers,
        held_searches_under_way,
        searches_under_way,
        takes_under_way,
    )

    acquire_db = config.acquire.db_path
    assert acquire_db is not None  # resolved by the config loader
    # EVERY SCREEN'S FIGURES READ IT: it neither creates, locks nor migrates the store the engine writes.
    open_store = partial(AcquireStore.read_only, acquire_db)
    facts = AcquireFacts(
        open_store=open_store,
        name_of=partial(requester_name, app_store),
        owner=lambda: credentials.system_actor().account_id,
        searches=lambda: searches_under_way(app_store.runs),
        searched_rows=lambda: held_searches_under_way(app_store.runs),
        takes=lambda: takes_under_way(app_store.runs),
        down=AcquireTrackers(
            open_store=open_store,
            names=lambda: [name for name, tracker in config.tracker.providers.items() if tracker.enabled],
        ).unreachable_trackers,
        holds=lambda: account_rights(app_store),
    )
    return _way_of(config, acquire_db, facts.asked)


def _build_library_services(
    config: Config,
    providers: ProviderLookup,
    plex: PlexClient | None,
    runs: RunService,
    event_bus: EventBus,
    app_store: AppStore,
    owed: OwedReads,
    on_its_way: OnItsWay,
) -> tuple[CatalogueView, LibraryReads, MediaSheets, LibraryRescrape, LibraryDeletion]:
    """Build the library's services over one catalogue view, one index, the providers and Plex.

    Inert: the catalogue store (read-only: it never creates, migrates nor writes ``acquire.db``, and an
    absent file reads as an empty catalogue) and the ownership checker open on first use, the deletion
    authority reads ``acquire.db`` on each deletion only, and the provider clients are
    reached through ``providers`` on their first call. A registry that cannot be built (a
    missing API key) gives no client: the sheets answer ``provider.unavailable``. The
    clients make ONE attempt per call, so a dead provider cannot hold a web request
    through a backed-off retry loop (v0's sheet rule, D1). The deletion makes the decision
    the pipeline's deleters' :class:`DeleteAuthority` makes (a folder still owed to a
    tracker is kept), through a :class:`StrictDeletePermit` that opens ``acquire.db``
    read-only and refuses the deletion when it cannot read it (operator ruling R1); it
    tells the Plex server ``plex`` names, and with no client reports Plex as not configured.

    Args:
        config: The typed configuration; ``indexer.db_path`` and ``acquire.db_path`` are
            resolved by the loader.
        providers: Where the TMDB and TVDB clients are found.
        plex: The process's client of the Plex server; ``None`` without a ``PLEX_TOKEN`` and under
            ``web.plex_sign_in_only``.
        runs: The run service the rescrape asks through.
        event_bus: The process's bus, where a deletion is published.
        app_store: The environment's ``app.db``, where a deletion reads who writes the library.
        owed: What the filed media still miss, which a sheet says.
        on_its_way: Reads what is on its way to the library.

    Returns:
        The catalogue view (which owns and closes the catalogue store and the ownership
        checker), then the reads, the sheets, the rescrape and the deletion.
    """
    # Lazy imports: the indexer pulls heavy trees; building AppServices for a command
    # that never reads the library stays import-light.
    from personalscraper.acquire.catalogue import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        CatalogueStore,
    )
    from personalscraper.acquire.delete_authority import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        StrictDeletePermit,
    )
    from personalscraper.acquire.follow_posters import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        read_follow_posters,
        read_original_languages,
    )
    from personalscraper.acquire.library_synopses import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        Synopses,
        read_synopses,
    )
    from personalscraper.app.configuration.switches import LiveEconomies  # noqa: PLC0415 — the library tree loads when these services are built (see above)
    from personalscraper.app.library.arrivals import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        arrivals_of,
    )
    from personalscraper.app.library.completeness import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        CatalogueView,
    )
    from personalscraper.app.library.deleting import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        LibraryDeletion,
    )
    from personalscraper.app.library.deletion import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        FollowUps,
    )
    from personalscraper.app.library.reads import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        LibraryReads,
    )
    from personalscraper.app.library.reread import SheetReread  # noqa: PLC0415 — idem
    from personalscraper.app.library.rescrape import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        LibraryRescrape,
    )
    from personalscraper.app.library.sheets import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        MediaSheets,
    )
    from personalscraper.app.owed.image_marks import ImageMarks  # noqa: PLC0415 — the library tree loads here
    from personalscraper.app.tunnels.film_ending import FilmJourneys  # noqa: PLC0415 — idem
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — tests patch it at its source module
    from personalscraper.indexer.library_view import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        LibraryIndex,
    )
    from personalscraper.indexer.ownership import (  # noqa: PLC0415 — defers the indexer's SQLite machinery (see above) — the library tree loads when these services are built (see above)
        IndexerOwnershipChecker,
    )

    index_db = config.indexer.db_path
    acquire_db = config.acquire.db_path
    assert index_db is not None and acquire_db is not None  # resolved by the config loader
    # The pipeline's decision, read-only and refusing what it cannot read (operator ruling
    # R1): the web process never creates nor migrates acquire.db, and a deletion whose seed
    # obligations are unreadable is refused rather than allowed.
    # The rules as the files say them at each deletion, never the map of this process's start (row 868).
    delete_permit = StrictDeletePermit(
        acquire_db,
        economies=LiveEconomies(resolve_config_path(), config).read,
        awaits_client=not config.torrent.client_off(),
    )
    index = LibraryIndex(index_db, arrivals_of(config.app_db_path))
    view = CatalogueView(catalogue=CatalogueStore.read_only(acquire_db), ownership=IndexerOwnershipChecker(index_db))

    # The posters the follows hold: read at each listing, never kept.
    def language_posters() -> dict[tuple[str, str, str], str]:
        """Read the follows' posters from ``acquire.db``."""
        return read_follow_posters(acquire_db)

    # The synopses held in the metadata language, for the rows a listing shows; no provider is asked.
    def language_synopses(media: Iterable[tuple[str, Mapping[str, int | str]]]) -> Synopses:
        """Read the texts the daily refresh stored in ``acquire.db``."""
        return read_synopses(acquire_db, config.scraper.language, media)

    sheets = MediaSheets(
        answered_by=partial(FilmJourneys(config.app_db_path).answered_ids, acquire_db),
        index=index,
        view=view,
        providers=providers,
        language_posters=language_posters,
        language_synopses=language_synopses,
        owed=owed.of,
        judging=lambda: ImageMarks(config.app_db_path),
        reread=SheetReread(db_path=acquire_db, providers=providers).ask,
        trailer_gone=VideosGone(),
    )
    return (
        view,
        LibraryReads(
            index=index,
            view=view,
            sheets=sheets,
            language_posters=language_posters,
            language_synopses=language_synopses,
            original_languages=lambda: read_original_languages(acquire_db),
            disks={disk.id: disk.path for disk in config.disks},
            on_its_way=on_its_way.read,
        ),
        sheets,
        LibraryRescrape(index=index, runs=runs, config=config),
        LibraryDeletion(
            index=index,
            index_db=index_db,
            journal=build_engine_ports(config).destruction,
            data_dir=config.paths.data_dir,
            bus=event_bus,
            plex=plex,
            delete_permit=delete_permit,
            config=config,
            store=app_store,
            follow_ups=FollowUps(),
        ),
    )


def _build_exploration(
    config: Config,
    providers: ProviderLookup,
    app_store: AppStore,
    credentials: CredentialService,
    view: CatalogueView,
) -> Exploration:
    """Build the exploration pages' reads; nothing is opened and no provider asked yet.

    Args:
        config: The typed configuration.
        providers: Where the TMDB client is found.
        app_store: The environment's ``app.db``, where the refusals are.
        credentials: Names the account a requester-less follow is the ask of (ruling 9).
        view: The aired catalogue and the ownership the library services share.

    Returns:
        The service.
    """
    from datetime import date  # noqa: PLC0415 — imported for the checker only at the top

    from personalscraper.acquire.cost_limits import BYTES_PER_GIGABYTE  # noqa: PLC0415 — as the services above
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.rejection_repository import AccountRejections  # noqa: PLC0415 — idem
    from personalscraper.app.library.explore import Exploration, ExploreCatalogue  # noqa: PLC0415 — idem
    from personalscraper.app.library.explore_marks import Marker  # noqa: PLC0415 — idem
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem
    from personalscraper.indexer.ownership import IndexerOwnershipChecker  # noqa: PLC0415 — idem

    index_db = config.indexer.db_path
    assert index_db is not None  # resolved by the config loader

    def open_store() -> ConcreteAcquireStore:
        """Open the acquire store for one call."""
        return build_acquire_store(config.acquire)

    return Exploration(
        catalogue=lambda: cast("ExploreCatalogue | None", providers.get("tmdb")),
        open_store=open_store,
        marker=Marker(
            open_store=open_store,
            open_ownership=lambda: IndexerOwnershipChecker(index_db),
            index=LibraryIndex(index_db),
            view=view,
            rejections=AccountRejections(app_store),
            owner=lambda: credentials.system_actor().account_id,
            today=date.today,
            max_film_bytes=config.acquire.max_film_size_gb * BYTES_PER_GIGABYTE,
        ),
    )


def _build_same_id(config: Config, deletion: LibraryDeletion, tunnels: TunnelServices) -> SameIdFolders:
    """Build what settles a provider id several library folders hold, over the deletion and the decisions.

    Args:
        config: The configuration, naming ``library.db`` and the ranking its facts are read with.
        deletion: The library's deletion, whose authority judges each folder.
        tunnels: The tunnels' services, whose decisions a folder's new identity awaits.

    Returns:
        The service; nothing is opened yet.
    """
    from personalscraper.app.library.same_id import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        SameIdFolders,
    )
    from personalscraper.indexer.library_view import (  # noqa: PLC0415 — the library tree loads when these services are built (see above)
        LibraryIndex,
    )

    index_db = config.indexer.db_path
    assert index_db is not None  # resolved by the config loader
    return SameIdFolders(
        index=LibraryIndex(index_db),
        deletion=deletion,
        ranking=config.ranking,
        identify=tunnels.decisions.identify_anew,
    )


def _build_identities(config: Config, tunnels: TunnelServices) -> FolderIdentities:
    """Build what a library folder is said to be, over the index and the decisions.

    Args:
        config: The configuration, naming ``library.db``, the disks and the categories.
        tunnels: The tunnels' services, whose decisions a correction settles.

    Returns:
        The service; nothing is opened yet.
    """
    from personalscraper.app.library.folder_identity import FolderIdentities  # noqa: PLC0415 — the library tree
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem

    index_db = config.indexer.db_path
    assert index_db is not None  # resolved by the config loader
    return FolderIdentities(
        config=config,
        index=LibraryIndex(index_db),
        decisions=tunnels.decisions,
    )


def _build_owed(config: Config, app_store: AppStore) -> OwedReads:
    """Build the reads of what the filed media still miss.

    Args:
        config: The configuration, naming the index and the kinds wanted.
        app_store: The environment's ``app.db``.

    Returns:
        Them; nothing is opened yet.
    """
    from personalscraper.app.owed.kinds import KINDS  # noqa: PLC0415 — the library tree loads here
    from personalscraper.app.owed.reads import OwedReads  # noqa: PLC0415 — idem
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem

    index_db = config.indexer.db_path
    assert index_db is not None  # resolved by the config loader
    return OwedReads(
        store=app_store,
        index=LibraryIndex(index_db),
        config=config,
        kinds=KINDS,
        next_pass=_retry_passes(config),
    )


def _retry_passes(config: Config) -> Callable[[float], int | None]:
    """What says when the retry of what is owed really runs.

    Args:
        config: The configuration, whose schedules are read as they stand at each question.

    Returns:
        The first pass at or after an instant.
    """
    from personalscraper.app.acquisition.search_schedule import ScheduledPasses  # noqa: PLC0415 — as its siblings
    from personalscraper.app.schedulers.scheduler import LiveSchedules  # noqa: PLC0415 — idem
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — patched at source by tests
    from personalscraper.conf.models.schedules import JobId  # noqa: PLC0415 — idem

    return ScheduledPasses(LiveSchedules(resolve_config_path(), config.schedules).read, JobId.OWED_RETRY).first_from


def _build_off_catalogue(
    config: Config,
    settings: Settings,
    view: CatalogueView,
    deletion: LibraryDeletion,
    app_store: AppStore,
    event_bus: EventBus,
) -> tuple[OffCatalogue, EpisodeCorrections]:
    """Build the queue of the episodes the catalogue does not know, and what renames one as the episode it is.

    Args:
        config: The configuration, naming the stores and the torrent client.
        settings: The env-var settings, the providers' keys among them.
        view: The catalogues.
        deletion: The library's deletion, whose locks, writer check, sandbox guard and Plex client serve a rename.
        app_store: The environment's ``app.db``.
        event_bus: The process's bus.

    Returns:
        The queue and the corrections; nothing is opened yet.
    """
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the library tree loads here
    from personalscraper.api.torrent import TorrentUnreachableError, list_whole  # noqa: PLC0415 — idem
    from personalscraper.app.library.episode_correction import EpisodeCorrections  # noqa: PLC0415 — idem
    from personalscraper.app.library.new_show import NewShows  # noqa: PLC0415 — idem
    from personalscraper.app.library.off_catalogue import OffCatalogue  # noqa: PLC0415 — idem
    from personalscraper.app.torrent_session import shared_torrent_client  # noqa: PLC0415 — idem
    from personalscraper.indexer.destructive_journal import AppDestructionJournal  # noqa: PLC0415 — idem
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem

    index_db = config.indexer.db_path
    assert index_db is not None  # resolved by the config loader

    @contextmanager
    def records() -> Iterator[CarriedRecords]:
        """Open the seeding records for one act.

        Yields:
            Them.
        """
        store = build_acquire_store(config.acquire)
        try:
            yield store.seed
        finally:
            store.close()

    def torrents() -> Sequence[TorrentItem] | None:
        """List every torrent of the client; nothing is asked of it but that.

        Returns:
            Them; ``None`` when no client is configured.

        Raises:
            TorrentUnreachableError: The client gives no session.
        """
        if not config.torrent.active or config.torrent.active_client_disabled():
            return None
        with shared_torrent_client(config.torrent) as client:
            if client is None:
                raise TorrentUnreachableError(provider="torrent", http_status=0, message="the client gives no session")
            return list_whole(client)

    @contextmanager
    def providers() -> Iterator[ProviderRegistry]:
        """Open the metadata providers for one reading.

        Yields:
            Them.
        """
        registry = _build_library_registry(config, settings, event_bus=event_bus)
        try:
            yield registry
        finally:
            registry.close()

    written = WrittenFiles(config.app_db_path)
    index = LibraryIndex(index_db)
    queue = OffCatalogue(index=index, view=view, store=app_store, bus=event_bus)
    return queue, EpisodeCorrections(
        queue=queue,
        index=index,
        index_db=index_db,
        store=app_store,
        deletion=deletion,
        journal=AppDestructionJournal(config.app_db_path),
        records=records,
        torrents=torrents,
        bus=event_bus,
        written=written,
        min_free_gb=float(config.thresholds.min_free_space_disk_gb),
        shows=NewShows(config, settings, registry=providers, event_bus=event_bus, written=written),
    )


def build_ownership_checker(config: Config) -> OwnershipChecker:
    """Build the RP6 ownership checker from the configured ``library.db`` path.

    Returns a STRICT :class:`~personalscraper.indexer.ownership.IndexerOwnershipChecker`
    whenever ``config.indexer.db_path`` is configured, whether the file exists or not: it answers
    « owned / not owned » only from an index holding a completed full scan, and is otherwise
    ``OwnershipUnknown`` (``index_missing``, ``never_scanned``, ``scan_running``, ``unreadable``).
    A library with no index yet therefore serves no follow until its first full scan completes.
    Only an unconfigured path (``None``, which the loader never leaves) gets the
    :class:`~personalscraper.core.ownership.UnconfiguredOwnershipChecker` (always unknown, ``no_index_configured``;
    the loader fills the path of every real :class:`Config`, so only a hand-built one reaches it).

    This helper lives at the TRUE composition root (``app.composition``), the only
    layer permitted to import ``indexer/`` while also seeing the config; it
    bridges the acquire⇏indexer boundary by handing back the neutral
    ``OwnershipChecker`` core port. The returned ``IndexerOwnershipChecker`` is
    INERT: it opens NO connection and takes NO lock here. Its lazy, read-only,
    lock-free connection opens on the first ``owns()`` call, so building the
    shared :class:`AppContext` never takes a lifetime lock on ``library.db`` and
    never serializes unrelated commands (the acquire.db lifetime-lock regression
    lesson).

    Args:
        config: The typed JSON5 configuration; ``config.indexer.db_path`` holds
            the resolved ``library.db`` path (or ``None`` if unconfigured).

    Returns:
        An ``OwnershipChecker`` port implementation — the strict indexer-backed one, or
        ``UnconfiguredOwnershipChecker`` when no path is configured.
    """
    db_path = config.indexer.db_path
    if db_path is None:
        return UnconfiguredOwnershipChecker()
    # Lazy import: indexer/ pulls the SQLite machinery; defer it so commands that
    # never build an AppContext stay import-light. app/composition is NOT subject to
    # the acquire/ layering guard, so this indexer import is legal here.
    from personalscraper.app.tunnels.filed_index import index_owed  # noqa: PLC0415 — the engine loads lazily
    from personalscraper.indexer.ownership import (  # noqa: PLC0415 — defers the indexer's SQLite machinery (see above)
        IndexerOwnershipChecker,
    )

    # Strict: the acquisition engine must tell an unreadable index from a library that holds nothing. And the folders
    # the index was not told of yet: « not owned » is no answer of them.
    return IndexerOwnershipChecker(db_path, strict=True, owed_folders=partial(index_owed, config.paths.data_dir))

"""Supervisor command — ``personalscraper supervise``.

Builds the :class:`~personalscraper.app.supervisor.supervisor.Supervisor` over the environment's
services and runs its loop until SIGTERM/SIGINT; a clean stop releases the lease. The workers it
starts are detached and outlive it.

This module is the composition root of the watcher half: :class:`WatchHelpers` implements the
supervisor's :class:`~personalscraper.app.supervisor.supervisor.WatcherHalf` port over the poll and
state helpers of :mod:`~personalscraper.app.supervisor.watching`, which ``personalscraper watch``
(the rollback path) reads too; its cross-seed asks the supervisor's queue instead of running that
command's children.
"""

from __future__ import annotations

import dataclasses
import os
import signal
import time
from contextlib import closing, suppress
from functools import partial
from typing import TYPE_CHECKING, Final

import typer

from personalscraper import cli_helpers
from personalscraper.api.plex import PlexClient
from personalscraper.app.accounts.system_notice import push_boot_refused, tell_admins_boot_refused
from personalscraper.app.composition import (
    attach_tracker_health,
    build_app_context,
    build_app_services,
    follow_provider_settings,
    playback_listener,
    record_configuration_boot,
)
from personalscraper.app.configuration.restart import BootProcess
from personalscraper.app.errors import AppForbidden
from personalscraper.app.library.cut_short import settle_what_is_due
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches
from personalscraper.app.notifications.push_memory import UNTIL_REARMED_S, component_entry, push_memory_of
from personalscraper.app.notifications.to_handle import ToHandleWatch
from personalscraper.app.notifications.wiring import (
    build_morning_push,
    notices_bus,
    push_channel_of,
)
from personalscraper.app.schedulers.jobs import cadence
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor import hold, watching
from personalscraper.app.supervisor.launcher import ProcessWorkerLauncher
from personalscraper.app.supervisor.model import AcquisitionJob, CrossSeedJob, JobKind, Lane, RunTrigger
from personalscraper.app.supervisor.supervisor import Supervisor, SupervisorWedged
from personalscraper.app.system.components import (
    SUPERVISOR,
    ComponentWatch,
    SupervisorLooks,
    dependency_probes,
    service_apps,
)
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.app.tunnels.closures import VanishedTunnels, library_owns
from personalscraper.app.tunnels.corrected_index import OwedIndex
from personalscraper.app.tunnels.film_ending import FilmJourneys
from personalscraper.app.tunnels.first_folder import sheet_settled
from personalscraper.app.tunnels.lifts import LiftWatch
from personalscraper.app.tunnels.probes import EngineLiftProbes
from personalscraper.cli_app import command_with_telemetry
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.conf.environment import current_environment
from personalscraper.conf.isolation import EnvironmentIsolationError, assert_isolated, assert_prod_scoped
from personalscraper.conf.loader import resolve_config_path
from personalscraper.conf.models.schedules import JobId
from personalscraper.conf.plex_scope import library_settings
from personalscraper.core.sqlite import SqliteCorruptError, SqliteInvalidPathError, SqliteMigrationError
from personalscraper.i18n import t
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.lock import tunnel_locks_dir_for
from personalscraper.logger import get_logger
from personalscraper.push.dispatch import build_push_channel
from personalscraper.scraper.decision_writer import DecisionWriter
from personalscraper.subscribers.dispatch_reconcile import build_post_dispatch_reconcile_subscriber
from personalscraper.subscribers.redis_stream import build_redis_publisher
from personalscraper.trailers.lacking import log_vertical_trailers, log_what_trailers_lack

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire._reswitch import _StallClient
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.acquire.watcher import WatcherInput, WatcherOutput, WatcherState
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.app.notifications.quiet_nights import MorningPush
    from personalscraper.app.services import AppServices
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger(__name__)

#: Exit code of a supervisor whose library or acquire store was refused for a reason a restart cannot heal
#: (``EX_CONFIG``). The supervisor's PM2 entries list it in ``stop_exit_codes``, so PM2 leaves the app stopped.
LIBRARY_REFUSED_EXIT: Final = 78

#: How many times a completion's cross-seed is asked before it is left alone, as ``watch`` gives up on a
#: failing child: the decision engine reads the cross-seeds before the run's trigger.
MAX_CROSS_SEED_ASKS: Final = 3

# Set by the SIGTERM/SIGINT handler; the loop checks it before each tick.
_stop_requested = False


def _on_signal(signum: int, _frame: object) -> None:
    """Ask the loop to stop after the current tick; the workers are never signalled.

    Args:
        signum: The signal received.
        _frame: The interrupted frame (unused).
    """
    global _stop_requested
    _stop_requested = True
    log.info("supervisor.signal_received", signum=signum)


def completion_ask(services: AppServices) -> Callable[[str], None]:
    """Build the watcher half's ask of a completion's cross-seed, as the system actor.

    Args:
        services: The process's services.

    Returns:
        Asks one completed hash of the cross-seed lane; raises when the ask is not taken.
    """

    def ask(info_hash: str) -> None:
        services.runs.ask_cross_seed(
            services.credentials.system_actor(),
            CrossSeedJob(info_hash, tracker=None, by_hand=False),
            trigger=RunTrigger.COMPLETION,
        )

    return ask


def cross_seed_switch(config: Config) -> Callable[[], bool]:
    """Build the read of ``cross_seed.enabled`` as the files say it now (a switch saved shows without a restart).

    Args:
        config: The configuration the process started with.

    Returns:
        Whether the cross-seed engine is on.
    """
    from personalscraper.app.configuration.switches import LiveSwitches  # noqa: PLC0415 — with the watcher only
    from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — tests patch it at its source

    switches = LiveSwitches(resolve_config_path(), config).read
    return lambda: switches().cross_seed.enabled


def quota_spent(acquire: AcquireContext, max_per_day: int) -> Callable[[], bool]:
    """Build the supervisor's « are today's cross-seed searches spent » read over ``acquire.db``.

    Args:
        acquire: The acquisition handle of the application context.
        max_per_day: ``cross_seed.max_searches_per_day`` as the process booted with it.

    Returns:
        ``True`` when no search is left today. A store absent or unreadable answers ``False``: the
        worker's own claim is what bounds the searches.
    """

    def spent() -> bool:
        try:
            store = acquire.store
            return store is not None and store.cross_seed.daily_searches_remaining(max_per_day) == 0
        except Exception:  # an unreadable quota never stops the admission of the other lanes
            log.warning("supervisor.cross_seed_quota_unreadable", exc_info=True)
            return False

    return spent


class WatchHelpers:
    """The supervisor's watcher half, over the watching helpers (the K6 cross-seed seam).

    It carries, between cycles, what the watch loop carried in its locals: the deferral probe
    directories (resolved once), the last deferred snapshot and the per-hash failed asks.
    """

    def __init__(
        self,
        config: Config,
        torrent_client: TorrentLister,
        store: AcquireStore | None,
        *,
        event_bus: EventBus,
        ask: Callable[[str], None] | None = None,
        cross_seed_on: Callable[[], bool] | None = None,
    ) -> None:
        """Resolve what the watch loop resolved once at boot.

        Args:
            config: Loaded configuration.
            torrent_client: The active torrent client.
            store: The acquisition store, or ``None`` when acquisition is absent.
            event_bus: The process's bus, which the push relay listens on: each followed download waiting
                for staging space is put on it once as a disk-full warning.
            ask: Asks the cross-seed of one completed hash (:func:`completion_ask`); ``None`` asks
                nothing.
            cross_seed_on: Reads ``cross_seed.enabled`` as the files say it now; ``None`` reads it on.
        """
        self._ask = ask
        self._cross_seed_on = cross_seed_on
        self._event_bus = event_bus
        # Followed torrents already announced as waiting for staging space (once per torrent, in
        # memory: a restart announces a still-waiting one once more).
        self._space_alerted: set[str] = set()
        # Followed torrents told while the staging space could not be read: one push per failure,
        # cleared by the first reading that succeeds (the torrent is read again at every poll).
        self._space_unread_told: set[str] = set()
        self._config = config
        self._client = torrent_client
        self._store = store
        self._deferral_dirs, self._deferral_ingest_dir = watching._resolve_deferral_dirs(config)
        self._last_deferred: dict[str, str] = {}
        self._ask_failures: dict[str, int] = {}

    def restore(self, state: WatcherState) -> None:
        """Restore the last successful run from the acquire store (fail-soft).

        Args:
            state: The fresh state, mutated in place.
        """
        watching._restore_last_successful_run(self._store, state)

    def poll(self) -> WatcherInput | None:
        """Run the watch poll, carrying its deferral snapshot to the next cycle.

        Returns:
            The cycle's input, or ``None`` when the cycle is skipped.
        """
        inp, self._last_deferred = watching._poll(
            self._client,
            self._config,
            self._config.paths.data_dir,
            self._deferral_dirs,
            self._deferral_ingest_dir,
            self._last_deferred,
        )
        if inp is not None:
            # A followed download parked on staging space is told to the operator once (fail-soft;
            # never deletes or moves anything).
            watching._alert_followed_space_deferrals(
                self._last_deferred,
                store=self._store,
                event_bus=self._event_bus,
                torrent_client=self._client,
                ingest_dir=self._deferral_ingest_dir,
                config=self._config,
                alerted=self._space_alerted,
                told_unreadable=self._space_unread_told,
            )
        return inp

    def cross_seed(self, out: WatcherOutput, state: WatcherState) -> WatcherState:
        """Ask the cross-seed of each completion of a decision, and return at once.

        Args:
            out: The ``FIRE_CROSS_SEED`` decision.
            state: The current state.

        Returns:
            The state, each hash whose ask raised no longer dispatched, so the next cycle asks it again,
            until :data:`MAX_CROSS_SEED_ASKS` failures of it.
        """
        if self._ask is None:
            return state
        if self._cross_seed_on is not None and not self._cross_seed_on():
            # Row 816: with the engine off each completion queued a request and a worker whose check
            # answered « skipped: disabled ». The hashes stay dispatched (the decision would otherwise
            # come back every cycle, before the run's trigger is read); the cross-seed sweep takes what
            # completed meanwhile once the engine is switched on.
            log.debug("supervisor.cross_seed_off", completions=len(out.cross_seed_hashes))
            return state
        refused: set[str] = set()
        for info_hash in out.cross_seed_hashes:
            try:
                self._ask(info_hash)
            except Exception:  # a refusal or a locked store: the next cycle asks again
                failures = self._ask_failures.get(info_hash, 0) + 1
                self._ask_failures[info_hash] = failures
                log.warning("supervisor.cross_seed_not_asked", info_hash=info_hash, attempts=failures, exc_info=True)
                if failures < MAX_CROSS_SEED_ASKS:
                    refused.add(info_hash)
        return dataclasses.replace(state, cross_seed_dispatched=state.cross_seed_dispatched - refused)

    def record_success(self, now: float) -> None:
        """Store a successful run's epoch; nothing without an acquire store.

        Args:
            now: The epoch.
        """
        if self._store is not None:
            self._store.watch.set_last_successful_run_at(now)


def to_handle_watch(services: AppServices, config: Config) -> ToHandleWatch | None:
    """Build the watch that pushes what enters « À traiter », over the card reads the page itself is served from.

    Args:
        services: The process's services: the cards, the accounts and their switches, the push relay.
        config: The typed configuration, naming the environment's push memory.

    Returns:
        The watch; ``None`` for services that carry no relay.
    """
    if services.push_relay is None:
        return None
    return ToHandleWatch(
        lambda: services.tunnels.cards().waiting_for_a_hand(services.credentials.system_actor()),
        services.push_relay,
        accounts=AppStoreAccounts(services.app_store),
        switches=AppStoreSwitches(services.app_store),
        memory=push_memory_of(config),
    )


def morning_push(services: AppServices, config: Config, settings: Settings, event_bus: EventBus) -> MorningPush:
    """Build what tells at 8:30 what waited through the night, reading « À traiter » as the page does.

    Args:
        services: The process's services: the cards, the accounts and their switches.
        config: The typed configuration.
        settings: The env-var settings, which name the push's service account.
        event_bus: Where the notices are said.

    Returns:
        It.
    """
    store = services.app_store
    return build_morning_push(
        config,
        store,
        push_channel_of(store, settings.fcm_service_account_file, push_memory_of(config)),
        waiting=lambda: services.tunnels.cards().waiting_for_a_hand(services.credentials.system_actor()),
        bus=event_bus,
    )


def vanished_tunnels(services: AppServices, config: Config, event_bus: EventBus) -> VanishedTunnels:
    """The supervisor's closure of the tunnels whose torrent left the client, over its own store.

    A tunnel is not closed while a writer of the staging and the library is alive, so the port reads
    the writer (:func:`~personalscraper.app.supervisor.hold.reader`) of the supervisor's store.

    Args:
        services: The supervisor's services (its ``app.db``).
        config: Loaded configuration.
        event_bus: Where the closures are announced.

    Returns:
        The port.
    """
    read_writer = hold.reader(services.app_store)
    return VanishedTunnels(
        tunnels=services.app_store.tunnels,
        data_dir=config.paths.data_dir,
        event_bus=event_bus,
        writer_running=lambda: hold.excludes(read_writer()),
    )


def library_plex_factory(config: Config, settings: Settings) -> Callable[[], PlexClient] | None:
    """The builder of the Plex client the supervisor's lift probes and dependency probe ask.

    Args:
        config: The typed configuration (``web.plex_sign_in_only``).
        settings: The process's settings, with the real ``PLEX_TOKEN``.

    Returns:
        A builder of a fresh client of the server ``PLEX_URL`` names; ``None`` without a ``PLEX_TOKEN``, and
        under ``web.plex_sign_in_only``, where only the sign-in door may use the token and no probe asks Plex.
    """
    library = library_settings(config, settings)
    return partial(PlexClient, library.plex_url, library.plex_token) if library.plex_token else None


def _switch_asker(
    services: AppServices, config: Config, store: AcquireStore, torrent_client: _StallClient
) -> Callable[[float], None]:
    """Build what asks a grab pass between two scheduled ones when a dead download is due a switch.

    The scheduled grab passes are twelve hours apart: a download that received nothing would wait that long
    past its deadline. Nothing is asked where the scheduled grab pass is off.

    Args:
        services: The application services (the run queue and the system actor).
        config: The loaded configuration (the schedules and the client's scope).
        store: The acquire store.
        torrent_client: The torrent client.

    Returns:
        The tick, given the cycle's epoch; it never raises.
    """
    from personalscraper.acquire._reswitch import reswitch_due  # noqa: PLC0415 — with the engine only

    def ask(now: float) -> None:
        """Ask one grab pass when one is due."""
        schedules = config.schedules
        if not (schedules.enabled and cadence(JobId.GRAB, current_environment(), schedules).enabled):
            return
        try:
            if reswitch_due(store, torrent_client, now, scope=config.torrent.active_scope()):
                services.runs.ask_acquisition(
                    services.credentials.system_actor(),
                    AcquisitionJob(JobKind.GRAB),
                    trigger=RunTrigger.SCHEDULE,
                )
        except Exception as exc:  # noqa: BLE001 — the watch goes on; the scheduled pass still judges
            log.warning("supervisor.switch_not_asked", error=type(exc).__name__)

    return ask


def _tracker_answering(acquire: AcquireContext, event_bus: EventBus) -> Callable[[str], bool]:
    """Build the lift probes' « does this tracker answer » read over the engine's health record.

    Lazy: ``acquire.db`` is opened at the first read, not at boot (the acquire store is inert until used).

    Args:
        acquire: The acquisition handle of the application context.
        event_bus: The bus a :class:`TrackerHealth` is built over (a read emits nothing).

    Returns:
        ``TrackerHealth.answering`` by tracker name; ``False`` while the acquire store is not configured.
    """

    def answering(tracker: str) -> bool:
        store = acquire.store
        if store is None:
            return False
        return TrackerHealth(store.tracker_health, time.time, event_bus=event_bus).answering(tracker)

    return answering


def _tell_admins_boot_refused(config: Config, settings: Settings) -> None:
    """Tell that the supervisor will not start before it exits: the Admins in the app, ``system.view`` by push.

    The notice is written in ``app.db``, never in the library the boot was refused for; the push
    goes out through FCM when the settings name a service account. Fail-soft end to end, building
    the store and the channel and closing the store included: the exit code and the log event do
    not depend on any of it.

    Args:
        config: Loaded configuration; ``paths.data_dir`` names the environment's ``app.db``.
        settings: The credentials; ``fcm_service_account_file`` names the push's service account.
    """
    try:
        store = build_app_store(config)
        try:
            with notices_bus(config, "supervisor") as bus:
                tell_admins_boot_refused(store, now=time.time(), bus=bus)
            # Apart from the notices: building or using the push channel may fail or hang, and
            # must never cost an Admin the in-app notice already written.
            try:
                push = build_push_channel(store.push, settings.fcm_service_account_file)
                if push_boot_refused(store, push):
                    # The web's lease watch sees this outage next: one outage, one push.
                    push_memory_of(config).remember(component_entry(SUPERVISOR), True, UNTIL_REARMED_S)
            except Exception:  # the notices are written, the refusal logged and its exit decided
                log.warning("system_notice.boot_refused_push_failed", exc_info=True)
        finally:
            store.close()
    except Exception:  # the refusal is already logged and its exit code decided
        log.warning("system_notice.boot_refused_not_written", exc_info=True)


def _migrate_library(config: Config, settings: Settings) -> None:
    """Bring ``library.db`` to the schema this code needs, before anything of the supervisor starts.

    The supervisor is the process that owns the library's writes in a dev or preprod environment
    (its workers write the decisions and the run history there), and a deploy restarts it with the
    new code: this is the place a shipped migration is applied. Nothing else does it there: the
    standalone v1 host never opens the library, and the web boot that migrates prod is v0's. A
    store already at head costs a read-only probe and no lock.

    Refuses the boot when the store cannot be brought to head, so no tunnel runs on a stale schema
    (« no such column »). How it exits depends on whether a restart can heal it:

    * the indexer's lock held past the wait (an index run holds it for minutes) exits 1, and PM2
      starts the supervisor again until the lock is free;
    * a failed script, a store newer than this code, a corrupt store or a bad path exits
      :data:`LIBRARY_REFUSED_EXIT`, which the supervisor's PM2 entries list in ``stop_exit_codes``:
      a restart would snapshot the store and restore it over the live file again at every try, with
      the same result. PM2 leaves the app stopped: the log event is written, every Admin
      account is left an in-app notice and every holder of ``system.view`` is pushed
      (:func:`_tell_admins_boot_refused`) before the exit.

    Args:
        config: Loaded configuration; ``config.indexer.db_path`` is the environment's library.
        settings: The credentials; the push's service account is read from them.

    Raises:
        typer.Exit: Code 1 when the store may become migratable by itself, :data:`LIBRARY_REFUSED_EXIT`
            when it will not.
    """
    db_path = config.indexer.db_path
    assert db_path is not None, "indexer.db_path must be resolved by the loaded Config"
    try:
        ensure_library_schema(db_path)
    except Exception as exc:  # whatever refused it: the boot stops with the reason, never half-migrated
        permanent = isinstance(exc, SqliteMigrationError | SqliteCorruptError | SqliteInvalidPathError)
        log.error(
            "supervisor.library_migration_failed",
            db_path=str(db_path),
            error=str(exc),
            restartable=not permanent,
            exc_info=True,
        )
        if permanent:
            _tell_admins_boot_refused(config, settings)
            typer.echo(t("cli_core.supervise.library_refused", error=str(exc)), err=True)
        else:
            typer.echo(t("cli_core.supervise.library_unavailable", error=str(exc)), err=True)
        raise typer.Exit(LIBRARY_REFUSED_EXIT if permanent else 1) from exc


def _refuse_quarantined_acquire(config: Config, settings: Settings) -> None:
    """Refuse the boot while a quarantined copy of ``acquire.db`` lies beside it (row 696).

    The acquire store's open refuses then (no empty store replaces the quarantined one), so every
    deleter refuses; the supervisor would start runs that cannot read what the seeding owes. A
    restart cannot heal it: the quarantine stays until a hand moves the file aside or restores a
    backup. Read from the directory alone: nothing is opened, created or renamed beside the store.

    Args:
        config: Loaded configuration; ``config.acquire.db_path`` is the environment's acquire store.
        settings: The credentials; the push's service account is read from them.

    Raises:
        typer.Exit: :data:`LIBRARY_REFUSED_EXIT` when a quarantine file is found, or when the store's
            folder cannot be listed (whether one lies there is unknown).
    """
    from personalscraper.acquire.store import quarantine_files  # noqa: PLC0415 — keeps --help light, as the composition does

    db_path = config.acquire.db_path
    assert db_path is not None, "acquire.db_path must be resolved by the loaded Config"
    try:
        quarantined = quarantine_files(db_path)
    except OSError as exc:
        # A folder that cannot be listed cannot tell whether a quarantine lies in it (row 696, a1 #1).
        log.error("supervisor.acquire_folder_unlistable", db_path=str(db_path), error=str(exc))
        _tell_admins_boot_refused(config, settings)
        typer.echo(t("cli_core.supervise.acquire_folder_unlistable", folder=str(db_path.parent)), err=True)
        raise typer.Exit(LIBRARY_REFUSED_EXIT) from exc
    if not quarantined:
        return
    files = ", ".join(path.name for path in quarantined)
    log.error("supervisor.acquire_quarantined", db_path=str(db_path), files=files)
    _tell_admins_boot_refused(config, settings)
    typer.echo(t("cli_core.supervise.acquire_quarantined", files=files), err=True)
    raise typer.Exit(LIBRARY_REFUSED_EXIT)


@command_with_telemetry("supervise", help=t("cli_core.supervise.help"))
@handle_cli_errors
def supervise(ctx: typer.Context) -> None:
    """Start the supervisor and run it until SIGTERM/SIGINT."""
    config: Config = ctx.obj.config
    assert config is not None
    # The config was guarded when it loaded; guard again before the store is opened, so no
    # other path into this command can put the lease in another environment's data directory.
    assert_isolated(config)
    try:
        assert_prod_scoped(config)
    except EnvironmentIsolationError as exc:
        typer.echo(t("cli_core.supervise.unscoped_client", error=str(exc)), err=True)
        log.error("supervisor_refused", reason="unscoped_torrent_client", client=config.torrent.active)
        # A restart cannot heal a configuration: PM2 leaves the app stopped (``stop_exit_codes``).
        raise typer.Exit(LIBRARY_REFUSED_EXIT) from exc
    settings = cli_helpers.get_settings()
    _migrate_library(config, settings)
    _refuse_quarantined_acquire(config, settings)
    log_what_trailers_lack(config, settings)
    log_vertical_trailers(config.indexer.db_path)

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    # The torrent client serves only the watcher, and with the tunnels on the arrivals (the watch's
    # ticks and the sweep a run asked is) and the lift probes: tunnels off, a disabled watcher never
    # contacts it. It may come up after this process (a reboot): it is taken up once it answers, and what needs none
    # goes on meanwhile.
    tunnels_on = config.pipeline.tunnels.enabled
    app_context = build_app_context(
        config,
        settings,
        build_torrent_client=config.watch.enabled or tunnels_on,
        torrent_client_awaited=True,
    )
    # A metadata source's order, or whether it runs, saved: taken at its next use, no restart.
    follow_provider_settings(
        app_context.provider_registry, config.providers, resolve_config_path(ctx.obj.config_override)
    )
    # The trackers' breakers on this bus come from real calls: the tracker health hears them (K5).
    attach_tracker_health(app_context.tracker_health, app_context.event_bus)
    services = build_app_services(config, settings, event_bus=app_context.event_bus)
    # The supervisor's events reach the stream like the watcher's did (fail-soft: Redis down never
    # blocks the boot). The workers' runs wire their own publisher.
    redis_publisher = None
    try:
        redis_publisher = build_redis_publisher(app_context.event_bus, config.web, origin="supervisor")
    except Exception:  # visibility only
        log.warning("redis_publisher_init_failed", exc_info=True)

    acquire = app_context.acquire
    watcher = None
    if config.watch.enabled:
        if app_context.torrent_client is None:
            if config.torrent.active_client_disabled():
                log.info(
                    "supervisor_watcher_off", reason="active_torrent_client_disabled", client=config.torrent.active
                )
            typer.echo(t("cli_core.supervise.no_client"), err=True)
        else:
            watcher = WatchHelpers(
                config,
                app_context.torrent_client,
                acquire.store if acquire is not None else None,
                ask=completion_ask(services),
                event_bus=app_context.event_bus,
                cross_seed_on=cross_seed_switch(config),
            )

    def settle_cut_acts() -> None:
        """Settle what an act whose process died half way left."""
        settle_what_is_due(services)

    plex = library_plex_factory(config, settings)
    # The arrival watch (tunnels on) reads the same client the watcher half polls.
    if tunnels_on:
        # The lift watch resumes, as the system, the tunnels whose external cause lifted (K4b P9), asks
        # again those waiting inside their Plex check, and ends those blocked by hand before their
        # staging whose torrent left the client (P25 D-2: a direct add has no wanted row for the sweep), and
        # closes those blocked by hand on a folder that left a mounted volume, whose pending decision it supersedes.
        vanished = vanished_tunnels(services, config, app_context.event_bus)
        lifts = LiftWatch(
            services.app_store.tunnels,
            resume=lambda tunnel: services.tunnels.tunnels.lift(services.credentials.system_actor(), tunnel),
            recheck=lambda tunnel: services.tunnels.tunnels.recheck(services.credentials.system_actor(), tunnel),
            vanish=lambda tunnel: vanished.torrent_removed(str(tunnel.info_hash), owned=library_owns(acquire, tunnel)),
            gone=vanished.folder_gone,
            sweep=DecisionWriter(config.app_db_path).mark_superseded_orphans,
            sheet_settled=lambda tunnel: sheet_settled(
                tunnel, services.app_store.tunnels, tunnel_locks_dir_for(config.paths.data_dir)
            ),
        )
        probes = EngineLiftProbes(
            config,
            torrent_client=app_context.torrent_client,
            registry=app_context.provider_registry,
            plex=plex,
            tracker_answering=_tracker_answering(acquire, app_context.event_bus) if acquire is not None else None,
        )
        supervisor = Supervisor.from_services(
            services,
            config,
            ProcessWorkerLauncher(),
            watcher=watcher,
            torrent_client=app_context.torrent_client,
            lifts=lifts,
            lift_probes=probes,
        )

        def end_what_was_left() -> None:
            """End what no one answers any more; mend what a deletion or an earlier version left on the journeys."""
            settle_cut_acts()  # first: it never raises, so nothing below can keep it from its look
            services.acquisition.follows.end_left_asks()
            services.acquisition.follows.ask_higher_after()
            with suppress(AppForbidden):  # an instance that writes nothing leaves them as they are
                services.tunnels.decisions.release_deleted_folders()
                services.tunnels.decisions.end_left_corrections(services.credentials.system_actor())
                services.tunnels.tunnels.take_up_stranded_corrections(services.credentials.system_actor())
                services.tunnels.tunnels.ask_left_behind(services.credentials.system_actor())

        supervisor.attach_left_asks(end_what_was_left)
        journeys = FilmJourneys(config.app_db_path)
        reconcile = build_post_dispatch_reconcile_subscriber(
            app_context.event_bus,
            acquire,
            on_their_way=journeys.on_their_way,
            carried_torrents=journeys.torrents_on_their_way,
        )
        if reconcile is not None:
            reconcile.close()  # a filing still owed asks it; no scan of this process does
        running = services.app_store.runs.running
        owed_index = OwedIndex(
            config,
            app_context.event_bus,
            registry=app_context.provider_registry,
            reconcile=reconcile.settle if reconcile is not None else None,
            filing=lambda: bool(running(Lane.TUNNEL) or running(Lane.PIPELINE)),
        )
        supervisor.attach_owed_index(owed_index.tell)
        to_handle = to_handle_watch(services, config)
        if to_handle is not None:
            supervisor.attach_to_handle_watch(to_handle.tick)
    else:
        supervisor = Supervisor.from_services(
            services, config, ProcessWorkerLauncher(), watcher=watcher, torrent_client=app_context.torrent_client
        )
        supervisor.attach_left_asks(settle_cut_acts)
    if services.push_relay is not None:
        supervisor.attach_arrivals(services.push_relay.tell_arrivals)
        supervisor.attach_morning(morning_push(services, config, settings, app_context.event_bus).tick)
    if acquire is not None and acquire.store is not None and app_context.torrent_client is not None:
        # The client's connection, read every watch cycle: the reswitch replaces a stalled download only
        # when it was seen up for one whole deadline (row 732).
        from personalscraper.acquire._reswitch import record_client_connection  # noqa: PLC0415 — with the engine only

        read_connection = partial(
            record_client_connection,
            acquire.store,
            app_context.torrent_client,
            cadence_s=config.watch.poll_interval_s,
        )
        switch_asker = _switch_asker(services, config, acquire.store, app_context.torrent_client)

        def watch_connection(now: float) -> None:
            """Record the client's connection, then ask the pass a dead download is due."""
            read_connection(now)
            switch_asker(now)

        supervisor.attach_connection_watch(watch_connection)
    if app_context.torrent_client is not None:
        # What the queue says of the downloads under way: their progress, a pause, a standstill, a removal.
        from personalscraper.acquire.download_readings import DownloadReader  # noqa: PLC0415 — with the engine only
        from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — idem
        from personalscraper.app.tunnels.facts import SharedTorrentClient  # noqa: PLC0415 — idem

        client = SharedTorrentClient(config.torrent)
        supervisor.attach_download_reader(
            DownloadReader(
                lambda: closing(build_acquire_store(config.acquire)),
                client.listed,
                lambda: {one.hash.lower() for one in client.every()},
                app_context.event_bus,
            ).tick
        )
    if acquire is not None:
        # While today's searches are spent the cross-seed lane starts nothing (K6 DESIGN § 2.5).
        supervisor.attach_cross_seed_quota(quota_spent(acquire, config.cross_seed.max_searches_per_day))
    # The services and dependencies of this site, looked at under the lease (K8 DESIGN § 2.5).
    supervisor.attach_components(
        SupervisorLooks(
            ComponentWatch(services.app_store, app_context.event_bus),
            services=service_apps(current_environment()),
            dependencies=dependency_probes(config, registry=app_context.provider_registry, plex=plex),
        )
    )
    record_configuration_boot(
        config,
        BootProcess.SUPERVISOR,
        config_dir=resolve_config_path(ctx.obj.config_override),
        event_bus=app_context.event_bus,
    )
    # What plays is heard on threads of its own: the loop waits for nothing of Plex.
    listener = playback_listener(config, settings, app_context.event_bus)
    if listener is not None:
        listener.start()
    typer.echo(t("cli_core.supervise.started", pid=os.getpid()))
    try:
        supervisor.run(lambda: _stop_requested)
    except SupervisorWedged:
        # Logged by the loop (``supervisor.ticks_failing``); a non-zero exit makes PM2 restart it.
        raise typer.Exit(1) from None
    finally:
        if listener is not None:
            listener.stop()
        if redis_publisher is not None:
            redis_publisher.close()
        services.close()
        app_context.provider_registry.close()
        if acquire is not None:
            acquire.close()
        log.info("supervisor.shutdown_complete")
    typer.echo(t("cli_core.supervise.stopped"))

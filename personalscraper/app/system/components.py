"""The component watch: the services and the dependencies of this site, and when each changed (K8 DESIGN § 2.5).

One look for everyone, never one per reader. Two processes watch each other (O-2):

- **the supervisor** (:class:`SupervisorLooks`): every minute the other PM2 services of its site, every
  five minutes the dependencies, in one thread with a time limit, so a dead Plex never delays an
  admission;
- **the web** (:class:`LeaseWatch`): every 15 s the supervisor's lease in ``app.db``, and itself — it
  answers, being the one looking — so its state outlives the supervisor's looks (P25 D-4).

:class:`ComponentWatch` holds the one rule: offline after two failed looks in a row, since the first;
reachable after one success; a look that cannot tell (a PM2 that does not answer, a dependency this
environment does not configure) leaves it unknown, never offline. It writes ``component_state``, then
emits ``ServiceStateChanged`` — one per transition. The push relay sends the offline ones.

The dependencies are asked by the calls the tunnels' lift probes make
(:class:`~personalscraper.app.tunnels.probes.EngineLiftProbes`), Redis by a ``PING``. The look at Plex reads its
sections, so it also says which category's folder none of them covers (:func:`folders_without_section`): what is
filed there can never show in Plex, and that is said at the supervisor's start, not medium by medium.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from personalscraper.app.store.component_repository import Component, ComponentKind, ComponentState
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.app.torrent_session import shared_torrent_client
from personalscraper.app.tunnels.model import BlockReason
from personalscraper.app.tunnels.probes import EngineLiftProbes, ProviderLook
from personalscraper.conf.environment import Environment
from personalscraper.conf.ids import NON_VIDEO_CATEGORY_IDS
from personalscraper.conf.resolver import folder_for
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.plex import PlexClient
    from personalscraper.app.store.store import AppStore
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

__all__ = [
    "DEPENDENCY_IDS",
    "SUPERVISOR",
    "WEB",
    "ComponentWatch",
    "LeaseWatch",
    "PlexLook",
    "Pm2App",
    "SupervisorLooks",
    "dependency_probes",
    "folders_without_section",
    "read_pm2",
    "service_apps",
]

log = get_logger("app.system.components")

#: The services' ids, as the contract's ``ServiceFact`` names them.
WEB: Final = "web"
SUPERVISOR: Final = "supervisor"
AUTODEPLOY: Final = "autodeploy"

#: The dependencies' ids, as the contract's ``DependencyFact`` names them, in its order.
DEPENDENCY_IDS: Final = ("redis", "qbittorrent", "plex", "tmdb", "tvdb")

#: Seconds between two looks at the PM2 services, at the dependencies, and at the supervisor's lease.
SERVICE_LOOK_INTERVAL_S: Final = 60.0
DEPENDENCY_LOOK_INTERVAL_S: Final = 300.0
LEASE_LOOK_INTERVAL_S: Final = 15.0

#: The time limit of ``pm2 jlist``, and of one dependency's probe.
PM2_TIMEOUT_S: Final = 10.0
PROBE_TIMEOUT_S: Final = 30.0

#: The time limit of Redis's connection and of its ``PING``.
_REDIS_TIMEOUT_S: Final = 5.0

#: How long a stop waits for the look in flight.
_CLOSE_TIMEOUT_S: Final = 5.0

#: The failed looks in a row that make a component offline.
_FAILED_LOOKS_FOR_OFFLINE: Final = 2

#: Past this many intervals since the last look, the watcher was stopped: its next look starts a new row.
_IN_A_ROW_INTERVALS: Final = 3

#: The PM2 app of each service of each site (O-7 A): its website, its engine, and the automatic
#: deployment production and preprod share. Dev is deployed by no poller.
_SERVICE_APPS: Final[dict[Environment, dict[str, str]]] = {
    Environment.PROD: {
        WEB: "torrentmate-app",
        SUPERVISOR: "torrentmate-supervisor",
        AUTODEPLOY: "torrentmate-autodeploy",
    },
    Environment.STAGING: {
        WEB: "torrentmate-web-staging",
        SUPERVISOR: "personalscraper-preprod-watch",
        AUTODEPLOY: "torrentmate-autodeploy",
    },
    Environment.DEV: {WEB: "torrentmate-v1-dev", SUPERVISOR: "torrentmate-supervisor-dev"},
}


@dataclass(frozen=True)
class PlexLook:
    """What one look at a Plex that answers read.

    Attributes:
        no_section: Each ``(category, folder)`` the engine files into that no section covers.
    """

    no_section: tuple[tuple[str, str], ...] = ()


#: A dependency's probe: whether it answers, ``None`` when there is nothing to ask; a metadata provider's
#: says what its one search came to, a refused key apart from a silence; an answering Plex, what it covers.
Probe = Callable[[], "bool | ProviderLook | PlexLook | None"]


def service_apps(environment: Environment) -> Mapping[str, str]:
    """Give the services of a site, each by the PM2 app that runs it.

    Args:
        environment: The site.

    Returns:
        Service id → PM2 app name.
    """
    return _SERVICE_APPS[environment]


@dataclass(frozen=True)
class Pm2App:
    """One PM2 app as one listing saw it.

    Attributes:
        running: Online, with a live pid.
        started_at: The epoch its running process started at, when PM2 says it.
        takes_children: Whether stopping it stops the processes it started (``treekill``, on unless set off).
    """

    running: bool
    started_at: float | None = None
    takes_children: bool = True


def _pm2_app(app: Mapping[str, Any]) -> Pm2App:
    """Read one app of a ``pm2 jlist`` listing.

    Args:
        app: The app's entry.

    Returns:
        Whether it runs, since when, and whether a stop takes its children.
    """
    env = app["pm2_env"]
    running = env["status"] == "online" and bool(app.get("pid"))
    # PM2 dates the running process's start in milliseconds; a stopped app's date is its last stop.
    uptime_ms = env.get("pm_uptime")
    started_at = uptime_ms / 1000 if running and isinstance(uptime_ms, int | float) else None
    return Pm2App(running, started_at, takes_children=env.get("treekill") is not False)


def read_pm2() -> Mapping[str, Pm2App] | None:
    """Read once which PM2 apps run, and since when.

    Returns:
        App name → whether it runs and since when; ``None`` when PM2 does not answer within
        :data:`PM2_TIMEOUT_S`.
    """
    try:
        raw = subprocess.run(["pm2", "jlist"], capture_output=True, text=True, timeout=PM2_TIMEOUT_S, check=False)
        listed = json.loads(raw.stdout)
        return {str(app["name"]): _pm2_app(app) for app in listed}
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        # The class alone: a PM2 listing carries every app's environment.
        log.warning("component_watch.pm2_unread", error=type(exc).__name__)
        return None


def folders_without_section(config: Config, plex: PlexClient) -> tuple[tuple[str, str], ...]:
    """Find the folders the engine files films and shows into that no section of Plex covers.

    Args:
        config: The configuration: the disks, and the categories each takes.
        plex: A client whose sections were just read; one that answered none finds every folder uncovered.

    Returns:
        ``(category, folder)`` for each, in the configuration's order.
    """
    folders = [
        (category, folder_for(config, disk, category))
        for disk in config.disks
        for category in disk.categories
        if category not in NON_VIDEO_CATEGORY_IDS
    ]
    return tuple((category, str(folder)) for category, folder in folders if plex.section_for(folder) is None)


class ComponentWatch:
    """Judges each look, writes what changed in ``app.db``, and announces each change."""

    def __init__(self, store: AppStore, event_bus: EventBus, *, clock: Callable[[], float] = time.time) -> None:
        """Hold the store without opening it.

        Args:
            store: The environment's ``app.db``.
            event_bus: Where each change is announced, once written.
            clock: The epoch clock.
        """
        self._store = store
        self._bus = event_bus
        self._clock = clock

    def saw(
        self,
        kind: ComponentKind,
        component_id: str,
        answering: bool | None,
        *,
        every_s: float,
        came_up_at: float | None = None,
        key_refused: bool = False,
        no_section: tuple[tuple[str, str], ...] | None = None,
    ) -> None:
        """Record one look at a component, and announce it when its state changed.

        An offline dependency whose cause changes (a refused key, then a silence, or the reverse) changed
        what is said of it, and so did a Plex whose uncovered folders change: that is announced too.

        Args:
            kind: A service or a dependency.
            component_id: Its id.
            answering: Whether it answered; ``None`` when the look could not tell.
            every_s: The seconds between two looks of the watcher that made this one.
            came_up_at: When the answering component last started, when the look can tell: a restart
                quicker than the looks' cadence leaves no gap in them to see it by.
            key_refused: Whether a look that did not answer was a refusal of the key it gave.
            no_section: The folders no Plex section covers; ``None`` when the look could not tell, which keeps
                what the last one read.
        """
        with self._store.immediate():
            before = self._store.components.get(kind, component_id)
            judged = self._judged(before, kind, component_id, answering, every_s, came_up_at)
            uncovered = () if before is None else before.no_section
            after = replace(
                judged,
                key_refused=answering is False and key_refused,
                no_section=uncovered if no_section is None else no_section,
            )
            self._store.components.save(after)
        offline = after.state is ComponentState.OFFLINE
        said_before = (None, False) if before is None else (before.state, offline and before.key_refused)
        if (after.state, offline and after.key_refused) == said_before and after.no_section == uncovered:
            return
        state = ServiceState.UNKNOWN if after.state is None else ServiceState(after.state.value)
        log.info(
            "component_watch.changed", component=component_id, kind=kind, state=state, key_refused=after.key_refused
        )
        self._bus.emit(
            ServiceStateChanged(
                component=component_id,
                kind=kind,
                state=state,
                since=after.since,
                key_refused=offline and after.key_refused,
            )
        )

    def _judged(
        self,
        before: Component | None,
        kind: ComponentKind,
        component_id: str,
        answering: bool | None,
        every_s: float,
        came_up_at: float | None,
    ) -> Component:
        """Apply one look to what was known of a component.

        Args:
            before: Its row; ``None`` before its first look.
            kind: Its kind.
            component_id: Its id.
            answering: Whether it answered; ``None`` when the look could not tell.
            every_s: The seconds between two looks of the watcher.
            came_up_at: When the answering component last started, when the look can tell.

        Returns:
            The row to store.
        """
        now = self._clock()
        if answering is None:
            return Component(kind, component_id, None, None, now)
        state = None if before is None else before.state
        since = None if before is None else before.since
        in_a_row = before is not None and now - before.checked_at <= _IN_A_ROW_INTERVALS * every_s
        if answering:
            # A look long after the last one means the watch was stopped (a reboot, a restart): what
            # answers now came up since, whatever the last look before the stop saw.
            if state is not ComponentState.REACHABLE or not in_a_row:
                since = now
            elif came_up_at is not None and (since is None or came_up_at > since):
                # It started again between two looks, too soon for the gap above to show it.
                since = came_up_at
            return Component(kind, component_id, ComponentState.REACHABLE, since, now)
        failures = before.failures + 1 if before is not None and in_a_row else 1
        if state is not ComponentState.OFFLINE and before is not None and failures >= _FAILED_LOOKS_FOR_OFFLINE:
            # Offline since the first of the failed looks: the row's own ``checked_at``.
            state, since = ComponentState.OFFLINE, before.checked_at
        return Component(kind, component_id, state, since, now, failures)


def _plex_probe(config: Config, plex: Callable[[], PlexClient] | None) -> Probe:
    """Build the probe of Plex.

    Args:
        config: The configuration, naming the folders the engine files into.
        plex: Builds a fresh Plex client; ``None`` without a ``PLEX_TOKEN``.

    Returns:
        The probe.
    """
    #: What the last look said no section covers: it is logged when it changes, the supervisor's first look included.
    said: list[tuple[tuple[str, str], ...]] = [()]

    def plex_answers() -> PlexLook | bool | None:
        """List the Plex server's sections, and compare them with the folders the engine files into.

        Returns:
            What they do not cover; ``False`` for a Plex that does not answer, ``None`` without a token.
        """
        if plex is None:
            return None
        client = plex()
        probes = EngineLiftProbes(config, torrent_client=None, registry=None, plex=lambda: client)
        if not probes.answering(BlockReason.PLEX_UNREACHABLE, None):
            return False
        uncovered = folders_without_section(config, client)
        if uncovered != said[0]:
            said[0] = uncovered
            if uncovered:
                log.warning("component_watch.plex_no_section", folders=[folder for _category, folder in uncovered])
            else:
                log.info("component_watch.plex_sections_cover_all")
        return PlexLook(uncovered)

    return plex_answers


def dependency_probes(
    config: Config, *, registry: ProviderRegistry | None, plex: Callable[[], PlexClient] | None
) -> Mapping[str, Probe]:
    """Build the probe of each dependency, over the calls the lift probes make.

    The torrent client is borrowed from the process's shared session, never the one the supervisor's loop
    uses from its own thread.

    Args:
        config: Loaded configuration (the web stream's Redis, the active torrent client).
        registry: The supervisor's provider registry; ``None`` when none was built.
        plex: Builds a fresh Plex client; ``None`` without a ``PLEX_TOKEN``.

    Returns:
        Dependency id → probe, in the contract's order.
    """

    def redis_answers() -> bool | None:
        """Ping the event stream's Redis.

        Returns:
            Whether it answers; ``None`` with the web off.
        """
        if not config.web.enabled:
            return None
        import redis  # noqa: PLC0415 — loaded only where the web is on

        client = redis.Redis.from_url(
            config.web.redis_url, socket_connect_timeout=_REDIS_TIMEOUT_S, socket_timeout=_REDIS_TIMEOUT_S
        )
        try:
            return bool(client.ping())
        finally:
            client.close()

    def torrent_client_answers() -> bool | None:
        """List the active torrent client's hashes.

        Returns:
            Whether it answers; ``None`` when no client is active.
        """
        if config.torrent.client_off():
            return None
        with shared_torrent_client(config.torrent) as client:
            probes = EngineLiftProbes(config, torrent_client=client, registry=None)
            return probes.answering(BlockReason.CLIENT_UNREACHABLE, None)

    def provider_answers(name: str) -> ProviderLook | None:
        """Search one metadata provider once.

        Args:
            name: The provider, as the registry names it.

        Returns:
            What its search came to; ``None`` when the registry does not hold it.
        """
        from personalscraper.api.metadata.registry import UnknownProviderError  # noqa: PLC0415

        if registry is None:
            return None
        try:
            registry.get(name)
        except UnknownProviderError:
            return None
        probes = EngineLiftProbes(config, torrent_client=None, registry=registry)
        return probes.provider_look(name)

    return {
        "redis": redis_answers,
        "qbittorrent": torrent_client_answers,
        "plex": _plex_probe(config, plex),
        "tmdb": partial(provider_answers, "tmdb"),
        "tvdb": partial(provider_answers, "tvdb"),
    }


class SupervisorLooks:
    """The supervisor's looks at the PM2 services and the dependencies, handed to one thread."""

    def __init__(
        self,
        watch: ComponentWatch,
        *,
        services: Mapping[str, str],
        dependencies: Mapping[str, Probe],
        pm2: Callable[[], Mapping[str, Pm2App] | None] = read_pm2,
        timeout_s: float = PROBE_TIMEOUT_S,
    ) -> None:
        """Hold what is looked at; nothing is asked until the first tick.

        Args:
            watch: Where each look is recorded.
            services: The site's services (:func:`service_apps`); the supervisor's own is left to the web.
            dependencies: Each dependency's probe.
            pm2: Reads which PM2 apps run, and since when.
            timeout_s: The time limit of one dependency's probe.
        """
        self._watch = watch
        self._services = {component: app for component, app in services.items() if component != SUPERVISOR}
        self._dependencies = dependencies
        self._pm2 = pm2
        self._timeout_s = timeout_s
        self._next_services = 0.0
        self._next_dependencies = 0.0
        self._thread: threading.Thread | None = None
        #: The probes past their time limit, still waiting: none is asked again beside itself.
        self._hanging: dict[str, threading.Thread] = {}

    def tick(self, now: float) -> None:
        """Start the looks that are due, in a thread of their own; never waits for them.

        Args:
            now: The tick's epoch.
        """
        if self._thread is not None and self._thread.is_alive():
            return
        services = now >= self._next_services
        dependencies = now >= self._next_dependencies
        if not services and not dependencies:
            return
        if services:
            self._next_services = now + SERVICE_LOOK_INTERVAL_S
        if dependencies:
            self._next_dependencies = now + DEPENDENCY_LOOK_INTERVAL_S
        self._thread = threading.Thread(
            target=self._look, args=(services, dependencies), name="component-looks", daemon=True
        )
        self._thread.start()

    def join(self, timeout_s: float | None = None) -> None:
        """Wait for the looks in flight.

        Args:
            timeout_s: How long at most; ``None`` waits for them to end.
        """
        if self._thread is not None:
            self._thread.join(timeout_s)

    def close(self) -> None:
        """Wait a moment for the looks in flight, so a stop does not close the store under them."""
        self.join(_CLOSE_TIMEOUT_S)

    def _look(self, services: bool, dependencies: bool) -> None:
        """Make the due looks, each recorded on its own: one fault costs the others nothing.

        Args:
            services: Whether the PM2 services are due.
            dependencies: Whether the dependencies are due.
        """
        if services:
            apps = self._pm2()
            for component, app in self._services.items():
                seen = None if apps is None else apps.get(app, Pm2App(running=False))
                answering = None if seen is None else seen.running
                # A PM2 restart quicker than three looks leaves no gap to see it by: its start date says it.
                came_up_at = None if seen is None else seen.started_at
                self._record(ComponentKind.SERVICE, component, answering, SERVICE_LOOK_INTERVAL_S, came_up_at)
        if dependencies:
            for component, probe in self._dependencies.items():
                looked = self._bounded(component, probe)
                match looked:
                    case ProviderLook():
                        answering = looked is ProviderLook.ANSWERS
                    case PlexLook():
                        answering = True
                    case _:
                        answering = looked
                self._record(
                    ComponentKind.DEPENDENCY,
                    component,
                    answering,
                    DEPENDENCY_LOOK_INTERVAL_S,
                    key_refused=looked is ProviderLook.KEY_REFUSED,
                    no_section=looked.no_section if isinstance(looked, PlexLook) else None,
                )

    def _record(
        self,
        kind: ComponentKind,
        component: str,
        answering: bool | None,
        every_s: float,
        came_up_at: float | None = None,
        *,
        key_refused: bool = False,
        no_section: tuple[tuple[str, str], ...] | None = None,
    ) -> None:
        """Hand one look to the watch.

        Args:
            kind: The component's kind.
            component: Its id.
            answering: What the look saw.
            every_s: The seconds between two such looks.
            came_up_at: When the component last started, when the look can tell.
            key_refused: Whether a look that did not answer was a refusal of the key it gave.
            no_section: The folders no Plex section covers, when the look read them.
        """
        try:
            self._watch.saw(
                kind,
                component,
                answering,
                every_s=every_s,
                came_up_at=came_up_at,
                key_refused=key_refused,
                no_section=no_section,
            )
        except Exception as exc:  # a locked store costs this look alone; the next one writes
            log.warning("component_watch.unrecorded", component=component, error=type(exc).__name__, exc_info=True)

    def _bounded(self, component: str, probe: Probe) -> bool | ProviderLook | PlexLook | None:
        """Ask one probe within its time limit.

        Args:
            component: The dependency.
            probe: Its probe.

        Returns:
            What it answered; ``False`` when it raised or did not answer in time.
        """
        hanging = self._hanging.get(component)
        if hanging is not None and hanging.is_alive():
            return False
        answers: list[bool | ProviderLook | PlexLook | None] = []

        def ask() -> None:
            """Run the probe; its fault is a failed look."""
            try:
                answers.append(probe())
            except Exception as exc:  # noqa: BLE001 — any fault is a failed look; its text may hold an address or a key
                log.warning("component_watch.probe_failed", component=component, error=type(exc).__name__)
                answers.append(False)

        thread = threading.Thread(target=ask, name=f"component-probe-{component}", daemon=True)
        thread.start()
        thread.join(self._timeout_s)
        if thread.is_alive():
            log.warning("component_watch.probe_timed_out", component=component)
            self._hanging[component] = thread
            return False
        return answers[0]


class LeaseWatch:
    """The web's watch of the supervisor and of itself: every 15 s; no live lease, no supervisor."""

    def __init__(
        self,
        store: AppStore,
        watch: ComponentWatch,
        *,
        clock: Callable[[], float] = time.time,
        interval_s: float = LEASE_LOOK_INTERVAL_S,
    ) -> None:
        """Hold the store without opening it; nothing is read until the first look.

        Args:
            store: The environment's ``app.db``, whose lease is read.
            watch: Where each look is recorded.
            clock: The epoch clock.
            interval_s: Seconds between two looks.
        """
        self._store = store
        self._watch = watch
        self._clock = clock
        self._interval_s = interval_s
        #: This process's start: the web came up when its watch was built, whatever the last look saw.
        self._born = clock()
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._keep_looking, name="supervisor-lease-watch", daemon=True)

    @property
    def running(self) -> bool:
        """Whether the watch's thread runs."""
        return self._thread.is_alive()

    def look(self) -> None:
        """Read the lease once: live, the supervisor answers; expired or released, it does not.

        The web answers too: it is the one looking. Its row is no longer the supervisor's looks
        alone, which stop with it.
        """
        lease = self._store.lease.read()
        live = lease is not None and lease.supervised(self._clock())
        # A lease is taken once per supervisor process: its date is when the supervisor last came up.
        supervisor_up = lease.taken_at if live and lease is not None else None
        self._watch.saw(
            ComponentKind.SERVICE, SUPERVISOR, live, every_s=LEASE_LOOK_INTERVAL_S, came_up_at=supervisor_up
        )
        self._watch.saw(ComponentKind.SERVICE, WEB, True, every_s=LEASE_LOOK_INTERVAL_S, came_up_at=self._born)

    def start(self) -> None:
        """Look every interval from a thread; the first look comes after one interval."""
        self._thread.start()

    def stop(self) -> None:
        """End the thread, waiting for the look in flight."""
        self._stopped.set()
        if self._thread.is_alive():
            self._thread.join(_CLOSE_TIMEOUT_S)

    def _keep_looking(self) -> None:
        """Look until stopped; a failed look is logged and the next one tried."""
        while not self._stopped.wait(self._interval_s):
            try:
                self.look()
            except Exception as exc:  # the watch outlives a locked store
                log.warning("component_watch.lease_unread", error=type(exc).__name__, exc_info=True)

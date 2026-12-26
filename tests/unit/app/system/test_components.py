"""The component watch (K8 DESIGN § 2.5): two failed looks, one success, one event per transition."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.notifications.push_memory import PushMemory
from personalscraper.app.store.component_repository import ComponentKind, ComponentState
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import COMMAND_HOLDER
from personalscraper.app.system import components
from personalscraper.app.system.components import (
    ComponentWatch,
    LeaseWatch,
    Pm2App,
    SupervisorLooks,
    dependency_probes,
    read_pm2,
    service_apps,
)
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.app.tunnels.probes import ProviderLook
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport


class _Clock:
    """A clock the test moves."""

    def __init__(self) -> None:
        """Start at 1000."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Read it.

        Returns:
            The epoch.
        """
        return self.now


class _Push:
    """Records each fan-out."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device took it.
        """
        self.sent.append((account_id, message))
        return DispatchReport(delivered=1)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def clock() -> _Clock:
    """The fake clock.

    Returns:
        The clock.
    """
    return _Clock()


@pytest.fixture
def bus() -> EventBus:
    """A bus.

    Returns:
        The bus.
    """
    return EventBus()


@pytest.fixture
def seen(bus: EventBus) -> list[ServiceStateChanged]:
    """Every ``ServiceStateChanged`` the bus carries.

    Args:
        bus: The bus.

    Returns:
        The events, filled as they are emitted.
    """
    events: list[ServiceStateChanged] = []
    bus.subscribe(ServiceStateChanged, events.append)
    return events


@pytest.fixture
def watch(store: AppStore, bus: EventBus, clock: _Clock) -> ComponentWatch:
    """The watch over the store, the bus and the clock.

    Args:
        store: The store.
        bus: The bus.
        clock: The clock.

    Returns:
        The watch.
    """
    return ComponentWatch(store, bus, clock=clock)


def _look(watch: ComponentWatch, clock: _Clock, answering: bool | None) -> None:
    """One look at Plex, ten seconds after the last.

    Args:
        watch: The watch.
        clock: The clock, moved first.
        answering: What the look saw.
    """
    clock.now += 10
    watch.saw(ComponentKind.DEPENDENCY, "plex", answering, every_s=10)


def test_one_failed_look_changes_nothing_two_do_since_the_first(
    watch: ComponentWatch, store: AppStore, clock: _Clock, seen: list[ServiceStateChanged]
) -> None:
    """A reachable component stays so after one failure; the second makes it offline since the first."""
    _look(watch, clock, True)
    reachable_since = clock.now
    _look(watch, clock, False)

    row = store.components.get(ComponentKind.DEPENDENCY, "plex")
    assert row is not None
    assert (row.state, row.since, row.failures) == (ComponentState.REACHABLE, reachable_since, 1)
    assert len(seen) == 1

    first_failure = clock.now
    _look(watch, clock, False)

    row = store.components.get(ComponentKind.DEPENDENCY, "plex")
    assert row is not None
    assert (row.state, row.since, row.checked_at) == (ComponentState.OFFLINE, first_failure, clock.now)
    assert [(e.component, e.kind, e.state, e.since) for e in seen[1:]] == [
        ("plex", ComponentKind.DEPENDENCY, ServiceState.OFFLINE, first_failure)
    ]


def test_a_first_failed_look_claims_nothing(
    watch: ComponentWatch, store: AppStore, clock: _Clock, seen: list[ServiceStateChanged]
) -> None:
    """A component never judged is not « reachable » because its first look failed."""
    _look(watch, clock, False)

    row = store.components.get(ComponentKind.DEPENDENCY, "plex")
    assert row is not None
    assert (row.state, row.since, row.failures) == (None, None, 1)
    assert seen == []


def test_one_event_per_transition_over_ten_looks(
    watch: ComponentWatch, clock: _Clock, seen: list[ServiceStateChanged]
) -> None:
    """Ten looks, three transitions: reachable, offline, reachable."""
    for answering in (True, True, False, True, False, False, False, False, True, True):
        _look(watch, clock, answering)

    assert [event.state for event in seen] == [ServiceState.REACHABLE, ServiceState.OFFLINE, ServiceState.REACHABLE]


def _pm2_output(**apps: tuple[str, int | None, int]) -> str:
    """What ``pm2 jlist`` prints.

    Args:
        **apps: Each app's status, pid and ``pm_uptime`` in milliseconds, its name's dashes written
            as underscores.

    Returns:
        The JSON.
    """
    return json.dumps(
        [
            {"name": name.replace("_", "-"), "pid": pid, "pm2_env": {"status": status, "pm_uptime": uptime_ms}}
            for name, (status, pid, uptime_ms) in apps.items()
        ]
    )


def test_read_pm2_says_which_apps_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Online with a live pid is running; one call, with a time limit."""
    calls: list[tuple[list[str], float]] = []

    def run(argv: list[str], **kwargs: Any) -> SimpleNamespace:
        calls.append((argv, kwargs["timeout"]))
        out = _pm2_output(
            a_web=("online", 12, 1_500_000), a_loop=("online", 0, 1_600_000), a_stopped=("stopped", 0, 1_700_000)
        )
        return SimpleNamespace(returncode=0, stdout=out)

    monkeypatch.setattr(components.subprocess, "run", run)

    # Only a running process is dated: a stopped app's ``pm_uptime`` is its last stop.
    assert read_pm2() == {"a-web": Pm2App(True, 1500.0), "a-loop": Pm2App(False), "a-stopped": Pm2App(False)}
    assert calls == [(["pm2", "jlist"], components.PM2_TIMEOUT_S)]


@pytest.mark.parametrize("failure", [OSError("no pm2"), subprocess.TimeoutExpired(["pm2"], 10), None])
def test_read_pm2_that_does_not_answer_is_none(monkeypatch: pytest.MonkeyPatch, failure: Exception | None) -> None:
    """No PM2, a time-out or no JSON: nothing is known."""

    def run(argv: list[str], **kwargs: Any) -> SimpleNamespace:
        if failure is not None:
            raise failure
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(components.subprocess, "run", run)

    assert read_pm2() is None


def _looks(
    watch: ComponentWatch,
    *,
    pm2: Callable[[], dict[str, Pm2App] | None] = lambda: {},
    dependencies: dict[str, Callable[[], bool | None]] | None = None,
    timeout_s: float = 5.0,
) -> SupervisorLooks:
    """The supervisor's looks of a preprod, over fakes.

    Args:
        watch: The watch.
        pm2: The fake PM2.
        dependencies: The fake probes.
        timeout_s: The time limit of one probe.

    Returns:
        The looks.
    """
    return SupervisorLooks(
        watch,
        services=service_apps(Environment.STAGING),
        dependencies=dependencies or {},
        pm2=pm2,
        timeout_s=timeout_s,
    )


def test_each_environment_watches_its_own_services() -> None:
    """O-7 A: each site its website, its engine, and the automatic deployment they share."""
    assert service_apps(Environment.PROD) == {
        "web": "torrentmate-app",
        "supervisor": "torrentmate-supervisor",
        "autodeploy": "torrentmate-autodeploy",
    }
    assert service_apps(Environment.STAGING) == {
        "web": "torrentmate-web-staging",
        "supervisor": "personalscraper-preprod-watch",
        "autodeploy": "torrentmate-autodeploy",
    }
    assert service_apps(Environment.DEV) == {"web": "torrentmate-v1-dev", "supervisor": "torrentmate-supervisor-dev"}


def test_the_supervisor_watches_the_pm2_services_but_itself(watch: ComponentWatch, store: AppStore) -> None:
    """The web and the deployment from PM2; an app PM2 does not list is down; its own row is the web's."""
    looks = _looks(watch, pm2=lambda: {"torrentmate-web-staging": Pm2App(True)})

    looks.tick(1000.0)
    looks.join()

    rows = {row.id: (row.state, row.failures) for row in store.components.all()}
    assert rows == {"web": (ComponentState.REACHABLE, 0), "autodeploy": (None, 1)}


def test_a_pm2_that_does_not_answer_gives_unknown(
    watch: ComponentWatch, store: AppStore, seen: list[ServiceStateChanged]
) -> None:
    """A reachable service whose look cannot be made is unknown, never offline."""
    answers: list[dict[str, Pm2App] | None] = [{"torrentmate-web-staging": Pm2App(True)}, None, None]
    looks = _looks(watch, pm2=lambda: answers.pop(0))

    for tick in range(3):
        looks.tick(1000.0 + 60 * tick)
        looks.join()

    row = store.components.get(ComponentKind.SERVICE, "web")
    assert row is not None
    assert (row.state, row.since, row.failures) == (None, None, 0)
    assert [(e.state, e.since is None) for e in seen if e.component == "web"] == [
        (ServiceState.REACHABLE, False),
        (ServiceState.UNKNOWN, True),
    ]


def test_a_pm2_restart_quicker_than_three_looks_resets_since_of_the_deployment(
    watch: ComponentWatch, store: AppStore, clock: _Clock
) -> None:
    """« Since » follows PM2's start date: autodeploy restarted 20 s after a look is reachable since then."""
    started = [clock.now - 3600]
    looks = _looks(watch, pm2=lambda: {"torrentmate-autodeploy": Pm2App(True, started[0])})
    looks.tick(1000.0)
    looks.join()

    clock.now += 20
    started[0] = clock.now
    clock.now += 40
    looks.tick(1060.0)
    looks.join()

    row = store.components.get(ComponentKind.SERVICE, "autodeploy")
    assert row is not None
    assert (row.state, row.since) == (ComponentState.REACHABLE, started[0])


def test_services_are_looked_at_every_minute_dependencies_every_five(watch: ComponentWatch) -> None:
    """Between two due times nothing is asked: one look for everyone."""
    asked: list[str] = []

    def pm2() -> dict[str, Pm2App]:
        asked.append("pm2")
        return {}

    def plex() -> bool:
        asked.append("plex")
        return True

    looks = _looks(watch, pm2=pm2, dependencies={"plex": plex})
    for now in range(1000, 1361, 2):
        looks.tick(float(now))
        looks.join()

    assert (asked.count("pm2"), asked.count("plex")) == (7, 2)


def test_a_hanging_plex_does_not_delay_the_tick(watch: ComponentWatch, store: AppStore) -> None:
    """The tick returns at once; the probe past its time limit is a failed look, and is not asked twice."""
    release = threading.Event()
    asked: list[int] = []

    def plex() -> bool:
        asked.append(1)
        release.wait(30)
        return True

    looks = _looks(watch, dependencies={"plex": plex, "redis": lambda: True}, timeout_s=0.05)
    try:
        started = time.monotonic()
        looks.tick(1000.0)
        assert time.monotonic() - started < 1.0
        looks.join()
        looks.tick(1300.0)
        looks.join()

        row = store.components.get(ComponentKind.DEPENDENCY, "plex")
        redis = store.components.get(ComponentKind.DEPENDENCY, "redis")
        assert row is not None and redis is not None
        assert (row.state, len(asked), redis.state) == (ComponentState.OFFLINE, 1, ComponentState.REACHABLE)
    finally:
        release.set()
        looks.close()


def test_a_probe_that_raises_is_a_failed_look(watch: ComponentWatch, store: AppStore) -> None:
    """A probe's own fault costs its component a look, never the others theirs."""

    def broken() -> bool:
        raise RuntimeError("boom")

    looks = _looks(watch, dependencies={"qbittorrent": broken, "redis": lambda: True})
    looks.tick(1000.0)
    looks.join()

    rows = {row.id: row.failures for row in store.components.all() if row.kind is ComponentKind.DEPENDENCY}
    assert rows == {"qbittorrent": 1, "redis": 0}


def test_a_probe_with_nothing_to_ask_is_unknown(watch: ComponentWatch, store: AppStore) -> None:
    """A dependency this environment does not configure is not « offline »."""
    looks = _looks(watch, dependencies={"plex": lambda: None})
    looks.tick(1000.0)
    looks.join()

    row = store.components.get(ComponentKind.DEPENDENCY, "plex")
    assert row is not None
    assert (row.state, row.failures) == (None, 0)


class _Registry:
    """A provider registry holding TMDB alone."""

    def __init__(self) -> None:
        """Start with nothing searched."""
        self.searched: list[str] = []

    def get(self, name: str) -> Any:
        """Return TMDB, or refuse.

        Args:
            name: The provider.

        Returns:
            The provider.

        Raises:
            UnknownProviderError: For any other name.
        """
        from personalscraper.api.metadata.registry import UnknownProviderError

        if name != "tmdb":
            raise UnknownProviderError(name)
        return SimpleNamespace(search=self.searched.append)


def test_the_dependency_probes_ask_what_the_lift_probes_ask(monkeypatch: pytest.MonkeyPatch) -> None:
    """Redis is pinged, the client lists its hashes, Plex its sections, a provider is searched once."""
    asked: list[str] = []

    class _Redis:
        def ping(self) -> bool:
            asked.append("ping")
            return True

        def close(self) -> None:
            asked.append("closed")

    class _Client:
        def get_all_hashes(self) -> set[str]:
            asked.append("hashes")
            return set()

    @contextmanager
    def session(config: object) -> Iterator[_Client]:
        yield _Client()

    monkeypatch.setattr("redis.Redis.from_url", lambda url, **kwargs: _Redis())
    monkeypatch.setattr(components, "shared_torrent_client", session)
    config: Any = SimpleNamespace(
        web=SimpleNamespace(enabled=True, redis_url="redis://localhost/0"),
        torrent=SimpleNamespace(active="qbittorrent", client_off=lambda: False),
    )
    registry: Any = _Registry()

    def plex() -> Any:
        return SimpleNamespace(sections=lambda: [])

    probes = dependency_probes(config, registry=registry, plex=plex)

    assert {name: probe() for name, probe in probes.items()} == {
        "redis": True,
        "qbittorrent": True,
        "plex": False,
        "tmdb": ProviderLook.ANSWERS,
        "tvdb": None,
    }
    assert asked == ["ping", "closed", "hashes"]


def test_a_torrent_client_switched_off_is_asked_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The probe reads the ONE off rule on the real config: a disabled or absent client opens no session."""

    def refused(config: object) -> Any:
        raise AssertionError("a client that is off must not be asked")

    monkeypatch.setattr(components, "shared_torrent_client", refused)
    for torrent in (
        TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(enabled=False)}),
        TorrentConfig(active="", clients={}),
    ):
        config: Any = SimpleNamespace(web=SimpleNamespace(enabled=False, redis_url=""), torrent=torrent)

        assert dependency_probes(config, registry=None, plex=None)["qbittorrent"]() is None


def test_a_dependency_not_configured_is_not_probed() -> None:
    """No web stream, no torrent client, no Plex token, no registry: nothing is known."""
    config: Any = SimpleNamespace(
        web=SimpleNamespace(enabled=False, redis_url="redis://localhost/0"),
        torrent=SimpleNamespace(active="", client_off=lambda: True),
    )

    probes = dependency_probes(config, registry=None, plex=None)

    assert {name: probe() for name, probe in probes.items()} == dict.fromkeys(
        ("redis", "qbittorrent", "plex", "tmdb", "tvdb")
    )


@pytest.fixture
def admin(store: AppStore) -> str:
    """An Admin account, which holds ``system.view``.

    Args:
        store: The store.

    Returns:
        Its key.
    """
    store.accounts.insert_account(
        Account(
            id="account-admin",  # type: ignore[arg-type]
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.EN,
        )
    )
    return "account-admin"


def test_the_lease_expired_the_web_emits_once_and_pushes_once_its_return_does_not(
    store: AppStore,
    bus: EventBus,
    clock: _Clock,
    watch: ComponentWatch,
    seen: list[ServiceStateChanged],
    admin: str,
    tmp_path: Path,
) -> None:
    """The web watches the supervisor's lease (O-2)."""
    push = _Push()
    relay = PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        memory=PushMemory(tmp_path / "pushed.json"),
        defer=lambda send: send(),
    )
    relay.subscribe(bus)
    lease = LeaseWatch(store, watch, clock=clock)
    store.lease.claim(1, "host", clock.now, 60.0, lambda pid: True)
    lease.look()

    clock.now += 61
    for _ in range(4):
        clock.now += 15
        lease.look()

    # The web's look at itself is its own transition, never pushed.
    assert [(e.component, e.kind, e.state) for e in seen] == [
        ("supervisor", ComponentKind.SERVICE, ServiceState.REACHABLE),
        ("web", ComponentKind.SERVICE, ServiceState.REACHABLE),
        ("supervisor", ComponentKind.SERVICE, ServiceState.OFFLINE),
    ]
    assert [(account, m.code, dict(m.params), m.link) for account, m in push.sent] == [
        (admin, "system.supervisor_down", {}, "/system")
    ]

    store.lease.claim(2, "host", clock.now, 60.0, lambda pid: False)
    lease.look()

    assert [e.state for e in seen][3:] == [ServiceState.REACHABLE]
    assert len(push.sent) == 1


def test_a_hand_commands_lease_is_not_the_supervisor_up(
    store: AppStore, clock: _Clock, watch: ComponentWatch, seen: list[ServiceStateChanged]
) -> None:
    """A command holds the lease for its life: the supervisor's row reads offline, not reachable."""
    lease = LeaseWatch(store, watch, clock=clock)
    store.lease.claim(
        1, "host", clock.now, 3600.0, lambda pid: True, holder_kind=COMMAND_HOLDER, holder_command="library-gc"
    )

    for _ in range(5):
        lease.look()
        clock.now += 15

    assert [(e.component, e.state) for e in seen if e.component == "supervisor"] == [
        ("supervisor", ServiceState.OFFLINE)
    ]


def test_a_lease_released_by_a_clean_stop_is_down(
    store: AppStore, clock: _Clock, watch: ComponentWatch, seen: list[ServiceStateChanged]
) -> None:
    """A supervisor stopped by hand releases its lease: no lease is no supervisor."""
    lease = LeaseWatch(store, watch, clock=clock)

    lease.look()
    clock.now += 15
    lease.look()

    assert [e.state for e in seen if e.component == "supervisor"] == [ServiceState.OFFLINE]


def test_the_web_watches_itself_so_its_state_outlives_the_supervisors(
    store: AppStore, clock: _Clock, watch: ComponentWatch
) -> None:
    """Each look of the web's watch records the web answering: it is the one looking (P25 D-4)."""
    lease = LeaseWatch(store, watch, clock=clock)
    first = clock.now

    lease.look()
    clock.now += 15
    lease.look()

    row = store.components.get(ComponentKind.SERVICE, "web")
    assert row is not None
    assert (row.state, row.since, row.checked_at) == (ComponentState.REACHABLE, first, clock.now)


def test_the_lease_watch_looks_on_its_own_until_stopped(store: AppStore, watch: ComponentWatch) -> None:
    """Started, it looks every interval; stopped, its thread ends; nothing is read before the first one."""
    looked = threading.Event()
    lease = LeaseWatch(store, watch, interval_s=0.01)
    lease.look = looked.set  # type: ignore[method-assign]

    lease.start()
    try:
        assert looked.wait(5)
    finally:
        lease.stop()
    assert not lease.running


def test_a_failed_look_from_before_a_stop_does_not_count(
    watch: ComponentWatch, store: AppStore, clock: _Clock, seen: list[ServiceStateChanged]
) -> None:
    """Two failed looks a week apart are not « in a row »: nothing is judged until the next one."""
    watch.saw(ComponentKind.DEPENDENCY, "plex", False, every_s=300)
    clock.now += 7 * 86400
    watch.saw(ComponentKind.DEPENDENCY, "plex", False, every_s=300)
    second = clock.now

    row = store.components.get(ComponentKind.DEPENDENCY, "plex")
    assert row is not None
    assert (row.state, row.since, row.failures, seen) == (None, None, 1, [])

    clock.now += 300
    watch.saw(ComponentKind.DEPENDENCY, "plex", False, every_s=300)

    assert [(event.state, event.since) for event in seen] == [(ServiceState.OFFLINE, second)]


def test_a_service_seen_again_after_the_watch_was_stopped_is_reachable_since_now(
    watch: ComponentWatch, store: AppStore, clock: _Clock, seen: list[ServiceStateChanged]
) -> None:
    """« Since » is when the service last came up: a look long after the last one starts a new row.

    The machine rebooted and the watch was down for hours: the service answering again is a service
    that came up, not the one the last look before the stop saw.
    """
    watch.saw(ComponentKind.SERVICE, "web", True, every_s=60)
    first = clock.now
    clock.now += 60
    watch.saw(ComponentKind.SERVICE, "web", True, every_s=60)

    row = store.components.get(ComponentKind.SERVICE, "web")
    assert row is not None
    assert row.since == first

    clock.now += 10 * 3600
    watch.saw(ComponentKind.SERVICE, "web", True, every_s=60)

    row = store.components.get(ComponentKind.SERVICE, "web")
    assert row is not None
    assert (row.state, row.since, row.checked_at) == (ComponentState.REACHABLE, clock.now, clock.now)
    assert len(seen) == 1


def test_a_restart_quicker_than_three_looks_resets_since_of_the_web_and_of_the_supervisor(
    store: AppStore, clock: _Clock, watch: ComponentWatch
) -> None:
    """« Since » follows the process, not the gap between looks: a restart within 45 s still resets it.

    The web (a new watch born after the row) and the supervisor (a lease taken after the row) both
    came up again 20 s after the last look, well inside three intervals.
    """
    store.lease.claim(1, "host", clock.now, 3600.0, lambda pid: True)
    old = LeaseWatch(store, watch, clock=clock)
    first = clock.now
    old.look()

    clock.now += 20
    restarted_at = clock.now
    store.lease.release(1, "host")
    store.lease.claim(2, "host", restarted_at, 3600.0, lambda pid: True)
    LeaseWatch(store, watch, clock=clock).look()

    for component in ("web", "supervisor"):
        row = store.components.get(ComponentKind.SERVICE, component)
        assert row is not None
        assert (row.state, row.since) == (ComponentState.REACHABLE, restarted_at), (component, first)


def test_the_supervisors_looks_judge_offline_at_their_own_cadence(
    watch: ComponentWatch, store: AppStore, clock: _Clock
) -> None:
    """Looked at every minute and every five, a service and a dependency that stay down are offline."""
    looks = SupervisorLooks(
        watch, services=service_apps(Environment.PROD), dependencies={"plex": lambda: False}, pm2=lambda: {}
    )

    for _ in range(6):
        looks.tick(clock.now)
        looks.join()
        clock.now += 60

    states = {(row.kind, row.id): row.state for row in store.components.all()}
    assert states[(ComponentKind.SERVICE, "web")] is ComponentState.OFFLINE
    assert states[(ComponentKind.DEPENDENCY, "plex")] is ComponentState.OFFLINE

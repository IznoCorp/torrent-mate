"""The supervisor's component tick (K8 DESIGN § 2.5): handed the looks, only under its lease."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID, Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.model import Account
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.notifications.push_memory import UNTIL_REARMED_S, component_entry, push_memory_of
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.system.components import ComponentWatch, LeaseWatch
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)


class _Looks:
    """Looks that record their ticks and their close."""

    def __init__(self) -> None:
        """Record nothing yet."""
        self.ticks: list[float] = []
        self.closed = False

    def tick(self, now: float) -> None:
        """Record the tick.

        Args:
            now: Its time.
        """
        self.ticks.append(now)

    def close(self) -> None:
        """Record the close."""
        self.closed = True


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db``.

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


def _supervisor(store: AppStore, config: Config, looks: _Looks) -> Supervisor:
    """A supervisor with the watcher off and the given looks.

    Args:
        store: The store.
        config: The synthetic configuration.
        looks: The looks.

    Returns:
        The supervisor.
    """
    config = config.model_copy(update={"watch": config.watch.model_copy(update={"enabled": False})})
    supervisor = Supervisor(
        store=store,
        runs=RunService(store=store, data_dir=config.paths.data_dir, clock=lambda: 1000.0),
        system_actor=lambda: _ADMIN,
        event_bus=EventBus(),
        config=config,
        launcher=FakeWorkerLauncher(),
        clock=lambda: 1000.0,
        pid=100,
        host="host-a",
        pid_alive=lambda _pid: True,
    )
    supervisor.attach_components(looks)
    return supervisor


def test_no_look_without_the_lease(store: AppStore, test_config: Config) -> None:
    """A second supervisor watches nothing: one look for everyone."""
    looks = _Looks()

    _supervisor(store, test_config, looks).tick_components()

    assert looks.ticks == []


def test_the_loop_ticks_the_looks_and_closes_them(store: AppStore, test_config: Config) -> None:
    """Each turn of the loop hands the looks its time; a stop waits for them."""
    looks = _Looks()
    turns = iter((False, False, True))

    _supervisor(store, test_config, looks).run(lambda: next(turns), sleep=lambda _s: None)

    assert (looks.ticks, looks.closed) == ([1000.0, 1000.0], True)


def test_the_loop_ticks_the_to_handle_watch_under_the_lease_alone(store: AppStore, test_config: Config) -> None:
    """« À traiter »'s watch is handed the time once per watch cadence, by the supervisor that holds the lease."""
    ticks: list[float] = []
    turns = iter((False, False, True))
    supervisor = _supervisor(store, test_config, _Looks())
    supervisor.attach_to_handle_watch(ticks.append)

    supervisor.tick_to_handle()
    assert ticks == []
    supervisor.run(lambda: next(turns), sleep=lambda _s: None)

    assert ticks == [1000.0]


def test_the_loop_ticks_the_arrivals_under_the_lease_alone(store: AppStore, test_config: Config) -> None:
    """What waits for Plex is told by the one supervisor that holds the lease."""
    ticks: list[float] = []
    turns = iter((False, False, True))
    supervisor = _supervisor(store, test_config, _Looks())
    supervisor.attach_arrivals(ticks.append)

    supervisor.tick_arrivals()
    assert ticks == []
    supervisor.run(lambda: next(turns), sleep=lambda _s: None)

    assert ticks == [1000.0]


def test_the_loop_reads_the_downloads_every_ten_seconds_and_keeps_the_watch_cadence(
    store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The figure follows the client closer than the watcher's own poll, whose cadence does not move."""
    now = [1000.0]
    downloads: list[float] = []
    watches: list[float] = []
    supervisor = _supervisor(store, test_config, _Looks())
    monkeypatch.setattr(supervisor, "_clock", lambda: now[0])
    supervisor.attach_download_reader(downloads.append)
    supervisor.attach_to_handle_watch(watches.append)

    def sleep(seconds: float) -> None:
        now[0] += seconds

    supervisor.run(lambda: now[0] > 1061.0, sleep=sleep)

    assert downloads == [1000.0 + 10 * turn for turn in range(7)]
    assert watches == [1000.0, 1000.0 + test_config.watch.poll_interval_s]


def test_the_loop_ends_the_asks_of_removed_follows_under_the_lease_alone(store: AppStore, test_config: Config) -> None:
    """What removed follows still ask is looked at once per watch cadence, before « À traiter » is read."""
    ticks: list[str] = []
    turns = iter((False, False, True))
    supervisor = _supervisor(store, test_config, _Looks())
    supervisor.attach_left_asks(lambda: ticks.append("left"))
    supervisor.attach_to_handle_watch(lambda _now: ticks.append("to handle"))

    supervisor.tick_left_asks()
    assert ticks == []
    supervisor.run(lambda: next(turns), sleep=lambda _s: None)

    assert ticks == ["left", "to handle"]


class _Push:
    """Records each push's code."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[str] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device took it.
        """
        self.sent.append(message.code)
        return DispatchReport(delivered=1)


def test_an_engine_back_is_pushed_at_its_next_outage_though_the_web_never_saw_it_down(
    store: AppStore, test_config: Config
) -> None:
    """A refused boot's push is re-armed by the boot that takes the lease, not only by the web's watch."""
    store.accounts.insert_account(
        Account(
            id=AccountId("account-admin"),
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
    push, bus, memory = _Push(), EventBus(), push_memory_of(test_config)
    relay = PushRelay(AppStoreAccounts(store), AppStoreSwitches(store), push, memory=memory, defer=lambda send: send())
    relay.subscribe(bus)
    lease = LeaseWatch(store, ComponentWatch(store, bus, clock=lambda: 1000.0), clock=lambda: 1000.0)
    store.lease.claim(1, "host-a", 1000.0, 60.0, lambda _pid: True)
    lease.look()
    # The refused boot told everyone; the web had judged one failed look at most when the engine came back.
    memory.remember(component_entry("supervisor"), True, UNTIL_REARMED_S)
    store.lease.release(1, "host-a")
    lease.look()

    supervisor = _supervisor(store, test_config, _Looks())
    supervisor.tick_admission()
    lease.look()
    supervisor.stop()
    lease.look()
    lease.look()

    assert push.sent == ["system.supervisor_down"]


def test_the_loop_tells_the_index_what_it_is_owed_under_the_lease_alone(store: AppStore, test_config: Config) -> None:
    """The corrections a scan kept from the index are told once per watch cadence."""
    ticks: list[str] = []
    turns = iter((False, False, True))
    supervisor = _supervisor(store, test_config, _Looks())
    supervisor.attach_owed_index(lambda: ticks.append("told"))

    supervisor.tick_owed_index()
    assert ticks == []
    supervisor.run(lambda: next(turns), sleep=lambda _s: None)

    assert ticks == ["told"]


def test_the_morning_is_told_under_the_lease_alone(store: AppStore, test_config: Config) -> None:
    """One teller of the night: the supervisor that holds the lease, on its watch cadence."""
    ticks: list[float] = []
    turns = iter((False, False, True))
    supervisor = _supervisor(store, test_config, _Looks())
    supervisor.attach_morning(ticks.append)

    supervisor.tick_morning()
    assert ticks == []
    supervisor.run(lambda: next(turns), sleep=lambda _s: None)

    assert len(ticks) == 1

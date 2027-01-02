"""One pass rings once: obligations that end together are counted, a disk already told is not told again.

Each test builds the relay as a process of the environment does, emits what the engine emits, and closes the relay as
the process does at its end. Every name is invented.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest

from personalscraper.acquire.events import SeedObligationBreached, SeedObligationReleased, SeedObligationSatisfied
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.jobs import health_check
from personalscraper.app.notifications.push_events import PushRelay
from personalscraper.app.notifications.push_memory import component_entry, push_memory_of
from personalscraper.app.notifications.wiring import build_push_relay, rearm_health_finding
from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.app.system.components import service_apps
from personalscraper.conf.environment import current_environment
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.circuit import CircuitBreakerClosed, CircuitBreakerOpened
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport

_HASHES = tuple(letter * 40 for letter in "abc")
_LIST = "/trackers?list=torrents"


class _Push:
    """Records each push; a device takes it."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[PushMessage] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the push.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device took it.
        """
        self.sent.append(message)
        return DispatchReport(delivered=1)


@pytest.fixture
def store(test_config: Config) -> Iterator[AppStore]:
    """The environment's ``app.db``, with one Admin.

    Args:
        test_config: The synthetic configuration.

    Yields:
        The store.
    """
    app_store = build_app_store(test_config)
    app_store.accounts.insert_account(
        Account(
            id="account-admin",
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.FR,
        )
    )
    yield app_store
    app_store.close()


@pytest.fixture
def push() -> _Push:
    """The push channel's fake.

    Returns:
        It.
    """
    return _Push()


@pytest.fixture
def process(test_config: Config, store: AppStore, push: _Push) -> Callable[..., None]:
    """Run one process of the environment.

    Args:
        test_config: The synthetic configuration.
        store: Its ``app.db``.
        push: The fake channel.

    Returns:
        What emits events, then acts on the relay, in a process of its own, closed at its end.
    """

    def run(*events: Event, act: Callable[[PushRelay], None] | None = None) -> None:
        """Run it.

        Args:
            *events: What its bus carries.
            act: What it does with its relay.
        """
        bus = EventBus()
        relay = build_push_relay(test_config, store, push)
        relay.subscribe(bus)
        for event in events:
            bus.emit(event)
        if act is not None:
            act(relay)
        relay.close()

    return run


def _met(info_hash: str, by: str = "seedTime") -> SeedObligationSatisfied:
    """An obligation met.

    Args:
        info_hash: Its torrent.
        by: The arm.

    Returns:
        The event.
    """
    return SeedObligationSatisfied(info_hash=info_hash, source_tracker="c411", satisfied_by=by)


def _released(info_hash: str, by: str = "goneFromClient") -> SeedObligationReleased:
    """An obligation released.

    Args:
        info_hash: Its torrent.
        by: Why.

    Returns:
        The event.
    """
    return SeedObligationReleased(info_hash=info_hash, source_tracker="c411", released_by=by)


def test_obligations_met_in_one_sweep_make_one_push_that_counts_them(process: Callable[..., None], push: _Push) -> None:
    """Three met, by either arm: one push, on the list of torrents."""
    process(_met(_HASHES[0]), _met(_HASHES[1], "ratio"), _met(_HASHES[2]))

    assert [(m.code, dict(m.params), m.link) for m in push.sent] == [("obligation.met.several", {"count": 3}, _LIST)]


def test_obligations_released_in_one_sweep_make_one_push_that_counts_them(
    process: Callable[..., None], push: _Push
) -> None:
    """Two released beside two met: one push each, for each has its own switch."""
    process(_released(_HASHES[0]), _met(_HASHES[2]), _released(_HASHES[1]), _met(_HASHES[1]))

    assert sorted((m.code, m.params["count"], m.link) for m in push.sent) == [
        ("obligation.met.several", 2, _LIST),
        ("obligation.released.several", 2, _LIST),
    ]


def test_one_obligation_alone_keeps_its_name_and_its_panel(process: Callable[..., None], push: _Push) -> None:
    """The one met, and the one released, are each named."""
    process(_met(_HASHES[0]), _released(_HASHES[1]))

    assert sorted((m.code, m.link) for m in push.sent) == [
        ("obligation.met.seed_time", f"/trackers?panel=torrent:{_HASHES[0]}:c411"),
        ("obligation.released.gone_from_client", f"/trackers?panel=torrent:{_HASHES[1]}:c411"),
    ]


def test_breached_obligations_are_each_named(process: Callable[..., None], push: _Push) -> None:
    """A breach is never counted among others."""
    process(
        *(
            SeedObligationBreached(info_hash=one, source_tracker="c411", dispatched_path=None, cause="goneFromClient")
            for one in _HASHES
        )
    )

    assert [m.code for m in push.sent] == ["obligation.breached.gone_from_client"] * 3
    assert len({m.link for m in push.sent}) == 3


def _tripped(disk: str) -> CircuitBreakerOpened:
    """A disk's breaker opening; the index knows a disk its scan built by its configured id.

    Args:
        disk: The disk's id.

    Returns:
        The event.
    """
    return CircuitBreakerOpened(
        breaker=f"disk:{disk}", failure_count=5, last_error_class="OSError", last_error_message="gone"
    )


def _unmounted(*disks: str) -> Callable[[PushRelay], None]:
    """The health check finding disks not mounted.

    Args:
        *disks: Their ids.

    Returns:
        What tells it to a relay.
    """
    code = "system.service_down.disk_unmounted" if len(disks) == 1 else "system.service_down.disks_unmounted"
    return lambda relay: relay.push_health_finding(code, {"disk": ", ".join(disks)})


@pytest.mark.parametrize("breaker_first", [True, False])
def test_a_disk_gone_is_told_once_by_its_breaker_or_by_the_health_check(
    process: Callable[..., None], push: _Push, test_config: Config, breaker_first: bool
) -> None:
    """Whichever speaks first, the other stays silent for the one outage."""
    disk = test_config.disks[0].id
    if breaker_first:
        process(_tripped(disk))
        process(act=_unmounted(disk))
    else:
        process(act=_unmounted(disk))
        process(_tripped(disk))

    assert len(push.sent) == 1


def test_another_disk_gone_is_told_beside_the_one_already_said(
    process: Callable[..., None], push: _Push, test_config: Config
) -> None:
    """The health check finds a second one: it is news."""
    first, second = (disk.id for disk in test_config.disks[:2])
    process(_tripped(first))
    process(act=_unmounted(first, second))

    assert len(push.sent) == 2


def test_a_disk_back_then_gone_again_is_told_again(
    process: Callable[..., None], push: _Push, test_config: Config
) -> None:
    """Its breaker closed: the next outage is another one."""
    disk = test_config.disks[0].id
    process(_tripped(disk))
    process(CircuitBreakerClosed(breaker=f"disk:{disk}"))
    process(act=_unmounted(disk))

    assert len(push.sent) == 2


def test_a_disk_the_health_check_finds_again_is_told_at_its_next_outage(
    process: Callable[..., None], push: _Push, test_config: Config
) -> None:
    """A breaker closes only when it is called: a healthy pass is enough to end the outage it opened on."""
    disk = test_config.disks[0].id
    process(_tripped(disk))
    rearm_health_finding(test_config)
    process(act=_unmounted(disk))

    assert len(push.sent) == 2


@pytest.mark.parametrize("breaker_first", [True, False])
def test_a_disk_back_between_two_health_checks_is_told_at_its_next_outage(
    process: Callable[..., None], push: _Push, test_config: Config, breaker_first: bool
) -> None:
    """The health check found the first outage; its breaker closes, then opens again before the next pass."""
    disk = test_config.disks[0].id
    if breaker_first:
        process(_tripped(disk))
    process(act=_unmounted(disk))
    process(CircuitBreakerClosed(breaker=f"disk:{disk}"))
    process(_tripped(disk))
    process(act=_unmounted(disk))

    assert len(push.sent) == 2


def test_a_health_check_that_finds_only_a_daemon_already_told_ends_the_disks_outage(
    process: Callable[..., None], push: _Push, test_config: Config
) -> None:
    """The disk is back while the web is still down: its next outage is another one."""
    disk = test_config.disks[0].id
    process(act=_unmounted(disk))
    push_memory_of(test_config).remember(component_entry("web"), True, 3600)
    web = service_apps(current_environment())["web"]
    health_check._push(test_config, Settings(), [health_check._Anomaly("down", "system.service_down", service=web)])
    process(act=_unmounted(disk))

    assert len(push.sent) == 2

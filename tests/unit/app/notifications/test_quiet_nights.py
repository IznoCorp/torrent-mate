"""Quiet nights: from 22:00 to 8:30 (Paris) no push rings save three emergencies; at 8:30 what waited comes grouped.

The clock is the test's, never the machine's. Every title, account and tracker below is invented.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from personalscraper.acquire.detect import DetectAction, DetectOutcome
from personalscraper.acquire.events import SeedObligationSatisfied, TrackerDisabled
from personalscraper.api.notify.fcm import PushMessage, PushOutcome, PushResult, tag_of
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.push_events import (
    AppStoreAccounts,
    AppStoreNotices,
    AppStoreSwitches,
    PushRelay,
    job_failed_entry,
)
from personalscraper.app.notifications.push_memory import (
    HEALTH_FINDING,
    UNTIL_REARMED_S,
    PushMemory,
    component_entry,
)
from personalscraper.app.notifications.quiet_nights import (
    MorningPush,
    QuietChannel,
    StandingProofs,
    is_quiet,
    is_urgent,
)
from personalscraper.app.notifications.to_handle import WaitingItem
from personalscraper.app.store.component_repository import ComponentKind
from personalscraper.app.store.store import AppStore
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.core.circuit import CircuitBreakerClosed, CircuitBreakerOpened
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import Language
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.push.dispatch import DispatchReport, PushDispatcher

_HOUSEHOLD = ZoneInfo("Europe/Paris")
_KEEPER = "account-keeper"
_OTHER = "account-other"


@pytest.fixture(autouse=True)
def _machine_in_the_test_zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The night is the machine's: these instants are written in Paris time."""
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_the_night_is_the_one_of_the_machine_s_time_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    """An installation in another time zone sleeps at its own hours, not at Paris's."""
    monkeypatch.setenv("TZ", "America/Montreal")
    time.tzset()

    assert is_quiet(datetime(2027, 1, 4, 23, tzinfo=ZoneInfo("America/Montreal")).timestamp())
    assert not is_quiet(datetime(2027, 1, 4, 18, tzinfo=ZoneInfo("America/Montreal")).timestamp())


def _at(day: int, hour: int, minute: int = 0, *, month: int = 1) -> float:
    """An instant of 2027, Paris time."""
    return datetime(2027, month, day, hour, minute, tzinfo=_HOUSEHOLD).timestamp()


class _Clock:
    """The test's clock."""

    def __init__(self, now: float) -> None:
        """Start at *now*."""
        self.now = now

    def __call__(self) -> float:
        """Read it."""
        return self.now


class _Sender:
    """Records each send to a device; answers :attr:`outcome`."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []
        self.outcome = PushOutcome.DELIVERED

    def send(self, token: str, message: PushMessage, *, validate_only: bool = False) -> PushResult:
        """Record the send."""
        self.sent.append((token, message))
        return PushResult(self.outcome)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """Two accounts that see everything; the first with two devices, the second with one."""
    app_store = AppStore(tmp_path / "app.db")
    rights = frozenset(
        {
            Right.TRACKERS_VIEW,
            Right.SYSTEM_VIEW,
            Right.ACQUISITION_FOLLOW,
            Right.ACQUISITION_SEE_OTHERS,
            Right.ACQUISITION_TODO_VIEW,
            Right.LIBRARY_READ,
        }
    )
    app_store.roles.insert_role(Role(id=RoleId("role-all"), name="all", kind=RoleKind.ORDINARY, rights=rights), now=1.0)
    for account_id, language in ((_KEEPER, Language.FR), (_OTHER, Language.EN)):
        app_store.accounts.insert_account(
            Account(
                id=account_id,
                name=account_id,
                email=f"{account_id}@example.org",
                avatar="",
                role_id="role-all",
                password_hash=None,
                created_at=1.0,
                updated_at=1.0,
                language=language,
            )
        )
    for account_id, token in ((_KEEPER, "phone"), (_KEEPER, "laptop"), (_OTHER, "tablet")):
        app_store.push.upsert(account_id=account_id, token=token, platform="android", user_agent=None, now=1.0)
    yield app_store
    app_store.close()


class _Night:
    """One environment: its push memory's file, its clock, and what reached the devices.

    Every object it gives is new, as a process started again builds its own.
    """

    def __init__(self, store: AppStore, tmp_path: Path, now: float) -> None:
        """Start at *now*."""
        self.store, self.path = store, tmp_path / "app.pushed.json"
        self.clock, self.sender = _Clock(now), _Sender()
        self.waiting: set[str] = set()
        self.tracker_rows: dict[str, object] = {}

    @property
    def memory(self) -> PushMemory:
        """The environment's memory."""
        return PushMemory(self.path)

    @property
    def channel(self) -> QuietChannel:
        """A process's channel."""
        return QuietChannel(
            PushDispatcher(self.sender, self.store.push, clock=self.clock),
            lambda account_id: len(self.store.push.live_for(account_id)),
            self.memory,
            clock=self.clock,
        )

    def tell(self) -> None:
        """The supervisor's look, by a supervisor just started."""
        memory = self.memory
        MorningPush(
            self.channel,
            accounts=AppStoreAccounts(self.store),
            switches=AppStoreSwitches(self.store),
            memory=memory,
            notices=AppStoreNotices(self.store, clock=self.clock),
            still_true=StandingProofs(
                memory,
                waiting=lambda: [WaitingItem(key, key, None, None, frozenset(), frozenset()) for key in self.waiting],
                tracker_of=self.tracker_rows.get,
                journey_word=lambda _journey: True,
            ),
        ).tick(self.clock.now)

    def push(self, account_id: str, code: str, *, key: str = "", proof: str | None = None, **params: str) -> None:
        """A process pushes one thing."""
        self.channel.notify_account(
            account_id,
            PushMessage(
                code=code,
                params=params,
                link="/media",
                tag=tag_of(code, key),
                language="en" if account_id == _OTHER else "fr",
                proof=proof,
            ),
        )

    @property
    def rung(self) -> list[tuple[str, str]]:
        """What each device showed: ``(token, code)``."""
        return [(token, message.code) for token, message in self.sender.sent]


@pytest.fixture
def night(store: AppStore, tmp_path: Path) -> _Night:
    """An environment at 23:00 in winter."""
    return _Night(store, tmp_path, _at(4, 23))


@pytest.mark.parametrize(
    ("instant", "quiet"),
    [
        (_at(4, 21, 59), False),
        (_at(4, 22, 0), True),
        (_at(5, 8, 29), True),
        (_at(5, 8, 30), False),
        (_at(4, 21, 59, month=7), False),
        (_at(4, 22, 0, month=7), True),
        (_at(5, 8, 29, month=7), True),
        (_at(5, 8, 30, month=7), False),
        # The nights the clocks move: summer time begins on 28 March, ends on 31 October.
        (_at(28, 8, 29, month=3), True),
        (_at(28, 8, 30, month=3), False),
        (_at(31, 8, 29, month=10), True),
        (_at(31, 8, 30, month=10), False),
    ],
)
def test_the_night_keeps_the_household_s_hours_winter_and_summer(instant: float, quiet: bool) -> None:
    """From 22:00 to 8:30, Paris."""
    assert is_quiet(instant) is quiet


@pytest.mark.parametrize(
    ("code", "params", "urgent"),
    [
        ("system.supervisor_down", {}, True),
        ("obligation.breached.removed_here", {}, True),
        ("obligation.breached.files_gone", {}, True),
        ("account.sign_in.device", {}, True),
        ("account.sign_in.unknown_device", {}, True),
        ("system.service_down", {"service": "plex, supervisor"}, True),
        ("system.service_down", {"service": "plex"}, False),
        ("system.disk_full", {"disk": "Disk 2"}, False),
        ("obligation.met.ratio", {}, False),
        ("acquisition.arrived.episode", {}, False),
        ("acquisition.to_handle", {}, False),
    ],
)
def test_the_three_emergencies(code: str, params: dict[str, str], urgent: bool) -> None:
    """The engine stopped, a sharing obligation broken, a sign-in to one's own account."""
    assert is_urgent(PushMessage(code=code, params=params)) is urgent


def test_at_night_only_an_emergency_reaches_the_devices(night: _Night) -> None:
    """Every device of every account is left alone, save for the three."""
    for account in (_KEEPER, _OTHER):
        night.push(account, "acquisition.arrived", key="a", title="Lantern Street")

    assert night.rung == []

    night.push(_KEEPER, "system.supervisor_down")
    night.push(_KEEPER, "obligation.breached.files_gone", key="b", title="Lantern Street", tracker="t1")
    night.push(_OTHER, "account.sign_in.unknown_device")

    assert night.rung == [
        ("phone", "system.supervisor_down"),
        ("laptop", "system.supervisor_down"),
        ("phone", "obligation.breached.files_gone"),
        ("laptop", "obligation.breached.files_gone"),
        ("tablet", "account.sign_in.unknown_device"),
    ]


def test_by_day_everything_leaves_at_once(night: _Night) -> None:
    """At 8:30 nothing is held any more: a process that ends after it what it began before is not held."""
    night.clock.now = _at(5, 8, 30)
    night.push(_OTHER, "acquisition.arrived", key="a", title="Lantern Street")

    assert night.rung == [("tablet", "acquisition.arrived")]


def test_one_thing_alone_keeps_its_own_words_and_page(night: _Night) -> None:
    """It arrives at 8:30, not before, once."""
    night.push(_OTHER, "acquisition.arrived", key="a", title="Lantern Street")
    night.clock.now = _at(5, 8, 29)
    night.tell()
    assert night.rung == []

    night.clock.now = _at(5, 8, 30)
    night.tell()
    night.tell()

    ((token, message),) = night.sender.sent
    assert (token, message.code, message.link, message.tag) == (
        "tablet",
        "acquisition.arrived",
        "/media",
        "acquisition.arrived:a",
    )
    assert dict(message.params) == {"title": "Lantern Street"}


def test_several_things_arrive_as_one_push_an_account_and_are_listed(night: _Night) -> None:
    """One push for each account on each of its devices, which counts, names the first and opens « Avis »."""
    night.push(_KEEPER, "acquisition.arrived", key="a", title="Lantern Street")
    night.push(_KEEPER, "tracker.ratio_low", key="t1", tracker="t1")
    night.push(_KEEPER, "obligation.met.ratio", key="b", title="The Quiet Harbour", tracker="t1")
    night.push(_OTHER, "acquisition.arrived", key="a", title="Lantern Street")
    night.push(_OTHER, "crossseed.failed.parse_failed", key="c", title="Paper Moon Valley", tracker="t1")

    night.clock.now = _at(5, 8, 30)
    night.tell()

    said = [(token, m.code, m.link, dict(m.params), m.language) for token, m in night.sender.sent]
    keeper = ("night.grouped", "/account", {"count": 3, "names": "Lantern Street, t1, The Quiet Harbour"}, "fr")
    other = ("night.grouped", "/account", {"count": 2, "names": "Lantern Street, Paper Moon Valley"}, "en")
    assert sorted(said) == sorted([("phone", *keeper), ("laptop", *keeper), ("tablet", *other)])
    listed = {row.code for row in night.store.notices.notices_of(_KEEPER, limit=10)}
    assert listed == {"acquisition.arrived", "tracker.ratio_low", "obligation.met.ratio"}


@pytest.mark.parametrize(
    ("titles", "code", "params"),
    [
        (4, "night.grouped", {"count": 4, "names": "Title 0, Title 1, Title 2, Title 3"}),
        (5, "night.grouped_more", {"count": 5, "names": "Title 0, Title 1, Title 2", "others": 2}),
    ],
)
def test_the_first_ones_are_named_and_never_one_other(night: _Night, titles: int, code: str, params: dict) -> None:
    """Three named, the others counted; four are all named."""
    for one in range(titles):
        night.clock.now = _at(4, 23, one)
        night.push(_OTHER, "acquisition.arrived", key=str(one), title=f"Title {one}")

    night.clock.now = _at(5, 9)
    night.tell()

    ((_token, message),) = night.sender.sent
    assert (message.code, dict(message.params)) == (code, params)


def test_things_that_wait_for_a_person_open_their_list(night: _Night) -> None:
    """All of « À traiter »: the group opens it."""
    night.waiting = {"j1", "j2"}
    night.push(_OTHER, "acquisition.to_handle", key="j1", proof="to_handle:j1", title="Lantern Street")
    night.push(_OTHER, "acquisition.to_handle", key="j2", proof="to_handle:j2", title="The Quiet Harbour")

    night.clock.now = _at(5, 8, 30)
    night.tell()

    ((_token, message),) = night.sender.sent
    assert message.link == "/acquisition?tab=todo"


def test_a_switch_turned_off_meanwhile_and_an_account_s_own_switch(night: _Night) -> None:
    """Each account's switch is its own, and read again at 8:30."""
    night.push(_KEEPER, "acquisition.arrived", key="a", title="Lantern Street")
    night.push(_OTHER, "acquisition.arrived", key="a", title="Lantern Street")
    night.store.preferences.set_enabled(_KEEPER, "acquisition.arrived", enabled=False, now=2.0)

    night.clock.now = _at(5, 8, 30)
    night.tell()

    assert night.rung == [("tablet", "acquisition.arrived")]


def test_what_is_no_longer_true_by_morning_is_not_told(night: _Night, tmp_path: Path) -> None:
    """A service back, a job that passed, a question settled, a file gone, a tracker back: nothing of them."""
    folder = tmp_path / "Movies" / "Lantern Street (2021)"
    folder.mkdir(parents=True)
    night.memory.remember(component_entry("plex"), True, UNTIL_REARMED_S)
    night.memory.remember(job_failed_entry("search"), True, UNTIL_REARMED_S)
    night.memory.remember(HEALTH_FINDING, ["system.service_down.log_errors"], UNTIL_REARMED_S)
    night.waiting = {"j1"}
    night.tracker_rows["t1"] = type("Row", (), {"ratio_alerted_at": 1, "disabled_reason": "unreachable"})()
    night.push(_OTHER, "system.service_down", key="plex", proof="component:plex", service="plex")
    night.push(_OTHER, "system.run_failed.job", key="search", proof="job:search", job="search")
    night.push(_OTHER, "system.service_down.log_errors", proof="health:system.service_down.log_errors")
    night.push(_OTHER, "acquisition.to_handle", key="j1", proof="to_handle:j1", title="The Quiet Harbour")
    night.push(_OTHER, "acquisition.arrived", key="a", proof=f"arrival:|{folder}", title="Lantern Street")
    night.push(_OTHER, "tracker.ratio_low", key="t1", proof="ratio:t1", tracker="t1")
    night.push(_OTHER, "tracker.disabled", key="t1", proof="tracker:t1", tracker="t1")

    night.memory.forget(component_entry("plex"))
    night.memory.forget(job_failed_entry("search"))
    night.memory.forget(HEALTH_FINDING)
    night.waiting = set()
    night.tracker_rows["t1"] = type("Row", (), {"ratio_alerted_at": None, "disabled_reason": None})()
    folder.rmdir()
    night.clock.now = _at(5, 8, 30)
    night.tell()
    night.tell()

    assert night.rung == []


def test_what_still_stands_is_told_and_one_left_alone_keeps_its_own_words(night: _Night) -> None:
    """Of two questions, one was answered: the other arrives as itself."""
    night.waiting = {"j1", "j2"}
    night.push(_OTHER, "acquisition.to_handle", key="j1", proof="to_handle:j1", title="Lantern Street")
    night.push(_OTHER, "acquisition.to_handle", key="j2", proof="to_handle:j2", title="The Quiet Harbour")

    night.waiting = {"j2"}
    night.clock.now = _at(5, 8, 30)
    night.tell()

    ((_token, message),) = night.sender.sent
    assert (message.code, dict(message.params)) == ("acquisition.to_handle", {"title": "The Quiet Harbour"})


def test_a_later_word_about_a_download_takes_the_former_s_place(night: _Night) -> None:
    """Stopped at 23:00, replaced at 3:00: the morning says it was replaced."""
    night.push(_OTHER, "acquisition.arrived.stopped", key="h", proof="switch:h", title="Lantern Street", stopped="x")
    night.clock.now = _at(5, 3)
    night.push(_OTHER, "acquisition.arrived.replaced", key="h", proof="switch:h", title="Lantern Street", release="y")

    night.clock.now = _at(5, 8, 30)
    night.tell()

    assert night.rung == [("tablet", "acquisition.arrived.replaced")]


@pytest.mark.parametrize("back", [_at(5, 14), _at(7, 12)])
def test_a_machine_off_at_0830_tells_at_its_return_by_day(night: _Night, back: float) -> None:
    """Hours or days later."""
    night.push(_OTHER, "acquisition.arrived", key="a", title="Lantern Street")

    night.clock.now = back
    night.tell()

    assert night.rung == [("tablet", "acquisition.arrived")]


def test_a_machine_back_at_night_waits_for_the_next_morning(night: _Night) -> None:
    """Restarted during the night, nothing is lost nor told."""
    night.push(_OTHER, "acquisition.arrived", key="a", title="Lantern Street")

    night.clock.now = _at(5, 23)
    night.tell()
    assert night.rung == []

    night.clock.now = _at(6, 8, 31)
    night.tell()

    assert night.rung == [("tablet", "acquisition.arrived")]


def test_a_morning_push_no_device_took_is_asked_again(night: _Night) -> None:
    """FCM down at 8:30: it is kept, and told once FCM answers."""
    night.push(_OTHER, "acquisition.arrived", key="a", title="Lantern Street")
    night.clock.now = _at(5, 8, 30)
    night.sender.outcome = PushOutcome.UNREACHABLE
    night.tell()

    night.sender.sent.clear()
    night.sender.outcome = PushOutcome.DELIVERED
    night.tell()
    night.tell()

    assert night.rung == [("tablet", "acquisition.arrived")]


def test_a_supervisor_stopped_as_the_push_left_replaces_it_in_silence(night: _Night) -> None:
    """Told again only silently, in the place of the former."""

    class _Dies(_Sender):
        def send(self, token: str, message: PushMessage, *, validate_only: bool = False) -> PushResult:
            super().send(token, message)
            raise KeyboardInterrupt

    night.push(_OTHER, "acquisition.arrived", key="a", title="Lantern Street")
    night.clock.now = _at(5, 8, 30)
    alive, night.sender = night.sender, _Dies()
    with pytest.raises(KeyboardInterrupt):
        night.tell()

    night.sender = alive
    night.tell()

    ((_token, message),) = night.sender.sent
    assert message.resent is True


def test_an_account_with_no_device_is_told_nothing_taken(night: _Night) -> None:
    """Nothing is held for nobody: the caller hears that no device took it."""
    night.store.push.unregister(account_id=_OTHER, token="tablet", now=2.0)

    report = night.channel.notify_account(_OTHER, PushMessage(code="acquisition.arrived", tag="a"))

    assert report == DispatchReport()
    assert night.memory.recall_under("held:") == {}


def _tripped(breaker: str) -> CircuitBreakerOpened:
    """A breaker's trip."""
    return CircuitBreakerOpened(
        breaker=breaker, failure_count=5, last_error_class="Timeout", last_error_message="no answer"
    )


def _relay(night: _Night) -> PushRelay:
    """A process's relay over the quiet channel, its sends made at once."""
    return PushRelay(
        AppStoreAccounts(night.store),
        AppStoreSwitches(night.store),
        night.channel,
        memory=night.memory,
        notices=AppStoreNotices(night.store, clock=night.clock),
        title_of=lambda info_hash, _path: f"Title {info_hash[:1]}",
        defer=lambda send: send(),
        clock=night.clock,
    )


def test_the_relay_s_gathered_and_listed_pushes_wait_thing_by_thing(night: _Night) -> None:
    """Obligations met, « À traiter » and a switched-off tracker: each is a thing of the morning."""
    night.tracker_rows["t1"] = type("Row", (), {"ratio_alerted_at": None, "disabled_reason": "unreachable"})()
    night.waiting = {"j1", "j2"}
    relay = _relay(night)
    for info_hash in ("a" * 40, "b" * 40):
        relay.on_obligation_satisfied(
            SeedObligationSatisfied(info_hash=info_hash, source_tracker="t1", satisfied_by="ratio")
        )
    relay.push_to_handle(
        _OTHER,
        [WaitingItem(key, f"Show {key}", key, None, frozenset(), frozenset()) for key in ("j1", "j2")],
        lambda taken: None,
    )
    relay.on_tracker_disabled(TrackerDisabled(tracker="t1", reason="unreachable", since=1))
    relay.close()
    assert night.rung == []

    night.clock.now = _at(5, 8, 30)
    night.tell()

    counts = {token: message.params["count"] for token, message in night.sender.sent}
    assert counts == {"phone": 3, "laptop": 3, "tablet": 5}


def test_obligations_gathered_in_one_pass_and_follows_ended_together_wait_one_by_one(night: _Night) -> None:
    """A push that counts several is held as its things: each keeps its own words, and the morning counts them."""
    relay = PushRelay(
        AppStoreAccounts(night.store),
        AppStoreSwitches(night.store),
        night.channel,
        memory=night.memory,
        title_of=lambda info_hash, _path: f"Title {info_hash[:1]}",
        clock=night.clock,
    )
    for info_hash in ("a" * 40, "b" * 40):
        relay.on_obligation_satisfied(
            SeedObligationSatisfied(info_hash=info_hash, source_tracker="t1", satisfied_by="ratio")
        )
    relay.push_follows_ended(
        "run-one",
        [
            DetectAction("show", title, None, None, None, None, DetectOutcome.SHOW_ENDED)
            for title in ("Lantern Street", "Paper Moon Valley")
        ],
    )
    relay.close()

    held = [thing["code"] for thing in night.memory.recall_under(f"held:{_OTHER}:").values()]
    assert sorted(held) == ["acquisition.arrived.follows_ended"] * 2 + ["obligation.met.ratio"] * 2


def test_a_system_alert_s_notice_is_not_delayed(night: _Night) -> None:
    """The application says it at once; the phone in the morning."""
    relay = _relay(night)
    relay.on_service_state_changed(
        ServiceStateChanged(component="plex", kind=ComponentKind.SERVICE, state=ServiceState.OFFLINE, since=1)
    )
    relay.close()

    assert [row.code for row in night.store.notices.notices_of(_OTHER, limit=5)] == ["system.service_down"]
    assert night.rung == []


def test_a_service_back_before_morning_is_not_told(night: _Night) -> None:
    """A component that answers again, and a breaker that closes."""
    relay = _relay(night)
    relay.on_service_state_changed(
        ServiceStateChanged(component="plex", kind=ComponentKind.SERVICE, state=ServiceState.OFFLINE, since=1)
    )
    relay.on_breaker_opened(_tripped("tmdb"))
    night.clock.now = _at(5, 2)
    relay.on_service_state_changed(
        ServiceStateChanged(component="plex", kind=ComponentKind.SERVICE, state=ServiceState.REACHABLE, since=2)
    )
    relay.on_breaker_closed(CircuitBreakerClosed(breaker="tmdb"))
    relay.close()

    night.clock.now = _at(5, 8, 30)
    night.tell()

    assert night.rung == []


def test_a_breaker_still_open_by_morning_is_told(night: _Night) -> None:
    """Its entry of the six hours ran out meanwhile: the outage did not."""
    relay = _relay(night)
    relay.on_breaker_opened(_tripped("tmdb"))
    relay.close()

    night.clock.now = _at(5, 8, 30)
    night.tell()

    assert sorted(night.rung) == [
        ("laptop", "system.service_down"),
        ("phone", "system.service_down"),
        ("tablet", "system.service_down"),
    ]


def test_a_service_of_the_health_check_back_before_morning_leaves_the_others(night: _Night) -> None:
    """Two daemons down at night, one back: the morning names the other, in its own words."""
    relay = _relay(night)
    relay.push_health_finding("system.service_down", {"service": "plex, caddy"})
    night.clock.now = _at(5, 7)
    relay.push_health_finding("system.service_down", {"service": "caddy"})
    relay.close()

    night.clock.now = _at(5, 8, 30)
    night.tell()

    assert [(message.code, dict(message.params)) for token, message in night.sender.sent if token == "tablet"] == [
        ("system.service_down", {"service": "caddy"})
    ]


def test_the_event_bus_of_a_process_holds_too(night: _Night) -> None:
    """The relay subscribed on a bus, as every process attaches it."""
    bus = EventBus()
    relay = _relay(night)
    relay.subscribe(bus)
    bus.emit(TrackerDisabled(tracker="t1", reason="unreachable", since=1))
    relay.close()

    assert night.rung == []


def test_a_disk_gone_alone_and_then_with_another_is_counted_once(night: _Night) -> None:
    """Disk A unmounted at 23:00, then A and B at 2:00: two things in the morning, not three."""
    relay = _relay(night)
    relay.push_health_finding("system.service_down.disk_unmounted", {"disk": "disk_a"})
    night.clock.now = _at(5, 2)
    relay.push_health_finding("system.service_down.disks_unmounted", {"disk": "disk_a, disk_b"})
    relay.close()

    night.clock.now = _at(5, 8, 30)
    night.tell()

    assert [message.params["count"] for token, message in night.sender.sent if token == "tablet"] == [2]


@pytest.mark.parametrize(("needed", "told"), [(1, False), (10**18, True)])
def test_a_followed_download_whose_room_came_back_is_not_told(
    night: _Night, tmp_path: Path, needed: int, told: bool
) -> None:
    """The room is read at 8:30 under the floor that download needs, which the disk's own floor says nothing of."""
    relay = _relay(night)
    relay.on_disk_full(
        DiskFullWarning(disk_path=tmp_path, free_bytes=0, threshold_bytes=needed, items=("Lantern Street",))
    )
    relay.close()
    assert night.rung == []

    night.clock.now = _at(5, 8, 30)
    night.tell()

    assert bool(night.rung) is told

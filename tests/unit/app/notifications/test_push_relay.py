"""``PushRelay``: the five ``trackers.view`` events pushed to the accounts that may and want to receive them."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire.detect import DetectAction, DetectOutcome
from personalscraper.acquire.events import (
    CrossSeedDraftChanged,
    CrossSeedRejected,
    RatioAlertRaised,
    SeedObligationBreached,
    SeedObligationReleased,
    SeedObligationSatisfied,
    TrackerDisabled,
)
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID, RoleKind
from personalscraper.app.accounts.events import OwnAccountMoved
from personalscraper.app.accounts.ids import RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications import push_events
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.notifications.push_memory import PushMemory
from personalscraper.app.store.component_repository import ComponentKind
from personalscraper.app.store.store import AppStore
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.core.circuit import CircuitBreakerClosed, CircuitBreakerOpened
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.i18n import Language
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.pipeline_events import StepErrored
from personalscraper.push.dispatch import DispatchReport
from tests.conftest import LoggedEvents

_VIEWER = "account-viewer"
_ADMIN = "account-admin"
_BLIND = "account-blind"
_HASH = "A" * 40


class _Push:
    """Records each fan-out; raises for the accounts in :attr:`broken`.

    Attributes:
        sent: ``(account_id, message)`` per call.
        broken: Accounts whose send raises.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []
        self.broken: set[str] = set()

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device took it.

        Raises:
            RuntimeError: For an account in :attr:`broken`.
        """
        if account_id in self.broken:
            raise RuntimeError("the channel broke")
        self.sent.append((account_id, message))
        return DispatchReport(delivered=1)


def _account(account_id: str, role_id: str, language: Language) -> Account:
    """An account on one role, speaking one language.

    Args:
        account_id: Its key.
        role_id: Its role.
        language: Its language.

    Returns:
        The account.
    """
    return Account(
        id=account_id,
        name=account_id,
        email=f"{account_id}@example.org",
        avatar="",
        role_id=role_id,
        password_hash=None,
        created_at=1.0,
        updated_at=1.0,
        language=language,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db`` with a French viewer of the trackers and an account without ``trackers.view``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    app_store.roles.insert_role(
        Role(id=RoleId("role-seeder"), name="seeder", kind=RoleKind.ORDINARY, rights=frozenset({Right.TRACKERS_VIEW})),
        now=1.0,
    )
    app_store.accounts.insert_account(_account(_VIEWER, "role-seeder", Language.FR))
    app_store.accounts.insert_account(_account(_BLIND, "household", Language.EN))
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def push() -> _Push:
    """The push channel's fake.

    Returns:
        The fake.
    """
    return _Push()


@pytest.fixture
def bus(store: AppStore, push: _Push) -> EventBus:
    """A bus with the relay listening, its sends run at once and its titles faked.

    Args:
        store: The store.
        push: The fake channel.

    Returns:
        The bus.
    """
    event_bus = EventBus()
    relay = PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        title_of=lambda info_hash, dispatched_path: f"title of {info_hash[:4]}",
        defer=lambda send: send(),
    )
    relay.subscribe(event_bus)
    return event_bus


_OBLIGATION_LINK = f"/trackers?panel=torrent:{_HASH.lower()}:c411"
_TITLED = {"title": f"title of {_HASH[:4].lower()}", "tracker": "c411"}


@pytest.mark.parametrize(
    ("event", "code", "params", "link"),
    [
        (
            SeedObligationSatisfied(info_hash=_HASH, source_tracker="c411", satisfied_by="seedTime"),
            "obligation.met.seed_time",
            _TITLED,
            _OBLIGATION_LINK,
        ),
        (
            SeedObligationSatisfied(info_hash=_HASH, source_tracker="c411", satisfied_by="ratio"),
            "obligation.met.ratio",
            _TITLED,
            _OBLIGATION_LINK,
        ),
        (
            SeedObligationReleased(info_hash=_HASH, source_tracker="c411", released_by="removedHere"),
            "obligation.released.removed_here",
            _TITLED,
            _OBLIGATION_LINK,
        ),
        (
            SeedObligationReleased(info_hash=_HASH, source_tracker="c411", released_by="goneFromClient"),
            "obligation.released.gone_from_client",
            _TITLED,
            _OBLIGATION_LINK,
        ),
        (
            SeedObligationBreached(info_hash=_HASH, source_tracker="c411", dispatched_path=None, cause="removedHere"),
            "obligation.breached.removed_here",
            _TITLED,
            _OBLIGATION_LINK,
        ),
        (
            SeedObligationBreached(
                info_hash=_HASH, source_tracker="c411", dispatched_path=None, cause="goneFromClient"
            ),
            "obligation.breached.gone_from_client",
            _TITLED,
            _OBLIGATION_LINK,
        ),
        (
            SeedObligationBreached(info_hash=_HASH, source_tracker="c411", dispatched_path=None, cause="filesGone"),
            "obligation.breached.files_gone",
            _TITLED,
            _OBLIGATION_LINK,
        ),
        (
            RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2),
            "tracker.ratio_low",
            {"tracker": "v3x", "ratio": 1.1, "threshold": 1.2},
            "/trackers?list=trackers",
        ),
        (
            TrackerDisabled(tracker="v3x", reason="unreachable", since=5),
            "tracker.disabled",
            {"tracker": "v3x"},
            "/trackers?list=trackers",
        ),
    ],
)
def test_each_event_is_pushed_with_its_code_params_and_link(
    bus: EventBus, push: _Push, event: Event, code: str, params: dict[str, object], link: str
) -> None:
    """DESIGN § 2.7's five events, each with the code the worker words and the page its tap lands on."""
    bus.emit(event)

    assert [(account, m.code, dict(m.params), m.link) for account, m in push.sent] == [(_VIEWER, code, params, link)]


def test_a_push_is_tagged_by_its_code_and_its_object(bus: EventBus, push: _Push) -> None:
    """A repeat about one object replaces the push on screen: the tag names the code and the object (D3)."""
    bus.emit(SeedObligationSatisfied(info_hash=_HASH, source_tracker="c411", satisfied_by="ratio"))
    bus.emit(RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2))
    bus.emit(TrackerDisabled(tracker="v3x", reason="unreachable", since=5))

    assert [(m.code, m.tag) for _, m in push.sent] == [
        ("obligation.met.ratio", f"obligation.met.ratio:{_HASH.lower()}:c411"),
        ("tracker.ratio_low", "tracker.ratio_low:v3x"),
        ("tracker.disabled", "tracker.disabled:v3x"),
    ]


def test_two_objects_of_one_code_give_two_tags_and_one_object_twice_gives_the_same(bus: EventBus, push: _Push) -> None:
    """Two trackers under threshold stay both on screen; the same tracker twice replaces its own push."""
    for tracker in ("v3x", "c411", "v3x"):
        bus.emit(RatioAlertRaised(tracker=tracker, ratio=1.1, threshold=1.2))

    tags = [m.tag for _, m in push.sent]
    assert tags[0] != tags[1]
    assert tags[0] == tags[2]


def test_two_obligations_met_on_one_tracker_keep_their_own_tags(bus: EventBus, push: _Push) -> None:
    """The torrent is part of the object: a batch of obligations met in one pass shows each of them."""
    for info_hash in ("A" * 40, "B" * 40):
        bus.emit(SeedObligationSatisfied(info_hash=info_hash, source_tracker="c411", satisfied_by="ratio"))

    assert len({m.tag for _, m in push.sent}) == 2


def test_an_account_without_the_right_receives_nothing(bus: EventBus, push: _Push) -> None:
    """Two accounts, one without ``trackers.view``: one push."""
    bus.emit(RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2))

    assert [account for account, _ in push.sent] == [_VIEWER]


def test_the_admin_receives_every_type(bus: EventBus, push: _Push, store: AppStore) -> None:
    """The Admin role bypasses the list of rights."""
    store.accounts.insert_account(_account(_ADMIN, SYSTEM_ROLE_ID, Language.EN))

    bus.emit(TrackerDisabled(tracker="v3x", reason="unreachable", since=5))

    assert sorted(account for account, _ in push.sent) == [_ADMIN, _VIEWER]


def test_an_account_whose_access_was_cut_receives_nothing(bus: EventBus, push: _Push, store: AppStore) -> None:
    """A cut account may not sign in: its devices are told nothing more."""
    store.accounts.set_sign_in_allowed(_VIEWER, allowed=False, now=2.0)

    bus.emit(RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2))

    assert push.sent == []


def test_a_switch_off_silences_that_type_alone(bus: EventBus, push: _Push, store: AppStore) -> None:
    """The account's switch of the type is honoured."""
    store.preferences.set_enabled(_VIEWER, "tracker.ratio_low", enabled=False, now=2.0)

    bus.emit(RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2))
    assert push.sent == []
    bus.emit(TrackerDisabled(tracker="v3x", reason="unreachable", since=5))

    assert [m.code for _, m in push.sent] == ["tracker.disabled"]


def test_the_message_is_in_the_accounts_language(bus: EventBus, push: _Push, store: AppStore) -> None:
    """Each account is told in the language it speaks."""
    store.accounts.insert_account(_account(_ADMIN, SYSTEM_ROLE_ID, Language.EN))

    bus.emit(RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2))

    assert sorted((account, m.language) for account, m in push.sent) == [(_ADMIN, "en"), (_VIEWER, "fr")]


def test_a_channel_fault_leaves_the_emitter_running_and_costs_no_other_account(
    bus: EventBus, push: _Push, store: AppStore, logged_events: LoggedEvents
) -> None:
    """One account's send raises: logged, the others are still pushed, nothing reaches the emitter."""
    store.accounts.insert_account(_account(_ADMIN, SYSTEM_ROLE_ID, Language.EN))
    push.broken = {_VIEWER}

    with logged_events() as logs:
        bus.emit(RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2))

    assert [account for account, _ in push.sent] == [_ADMIN]
    assert "push_relay.send_failed" in [entry["event"] for entry in logs]


def test_a_fault_before_the_send_never_reaches_the_emitter(push: _Push, logged_events: LoggedEvents) -> None:
    """An ``app.db`` that cannot be read is logged by the relay itself."""

    class _BrokenAccounts:
        def holding(self, right: Right) -> list[Account]:
            """Fail."""
            raise RuntimeError("app.db unreadable")

    relay = PushRelay(_BrokenAccounts(), None, push, defer=lambda send: send())  # type: ignore[arg-type]

    with logged_events() as logs:
        relay.on_ratio_alert_raised(RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2))

    assert push.sent == []
    assert "push_relay.failed" in [entry["event"] for entry in logs]


@pytest.mark.parametrize(
    "event",
    [
        SeedObligationSatisfied(info_hash=_HASH, source_tracker="c411"),
        SeedObligationReleased(info_hash=_HASH, source_tracker="c411"),
    ],
)
def test_an_event_that_does_not_say_why_is_not_pushed(bus: EventBus, push: _Push, event: Event) -> None:
    """The code carries the why; none is invented for an emitter that gave none."""
    bus.emit(replace(event))

    assert push.sent == []


class _SlowPush(_Push):
    """A channel whose send waits for :attr:`answer`, as one waiting on FCM does.

    Attributes:
        answer: Set to let the pending send go on.
    """

    def __init__(self) -> None:
        """Start with the answer withheld."""
        super().__init__()
        self.answer = threading.Event()

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Wait for the answer, then record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            An empty report.
        """
        # Bounded, so a send made on the emitter's thread fails the test instead of hanging it.
        self.answer.wait(timeout=2.0)
        return super().notify_account(account_id, message)


def test_a_send_is_deferred_off_the_emitter_and_drained_by_close(store: AppStore) -> None:
    """The emitter does not wait for the channel; ``close`` does, and then stops listening."""
    push = _SlowPush()
    event_bus = EventBus()
    relay = PushRelay(AppStoreAccounts(store), AppStoreSwitches(store), push)
    relay.subscribe(event_bus)

    event_bus.emit(RatioAlertRaised(tracker="v3x", ratio=1.1, threshold=1.2))
    sent_when_emit_returned = list(push.sent)
    answer = threading.Timer(0.2, push.answer.set)
    answer.start()
    relay.close()
    sent_when_close_returned = [m.params["ratio"] for _, m in push.sent]
    answer.join()
    event_bus.emit(RatioAlertRaised(tracker="v3x", ratio=1.0, threshold=1.2))

    assert sent_when_emit_returned == []
    assert sent_when_close_returned == [1.1]
    assert len(push.sent) == 1


def test_two_first_sends_at_once_share_one_worker(store: AppStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two threads sending first at once get one worker, so ``close`` waits for both sends."""
    built: list[ThreadPoolExecutor] = []
    second_is_building = threading.Event()

    def build(*args: Any, **kwargs: Any) -> ThreadPoolExecutor:
        # The first builder is held until a second one builds too, when the relay lets it.
        built.append(ThreadPoolExecutor(*args, **kwargs))
        if len(built) == 2:
            second_is_building.set()
        second_is_building.wait(timeout=0.5)
        return built[-1]

    monkeypatch.setattr(push_events, "ThreadPoolExecutor", build)
    relay = PushRelay(AppStoreAccounts(store), AppStoreSwitches(store), _Push())
    sends = [threading.Thread(target=relay._submit, args=(lambda: None,)) for _ in range(2)]
    for send in sends:
        send.start()
    for send in sends:
        send.join()
    relay.close()

    assert len(built) == 1


@pytest.mark.parametrize(("language", "label"), [(Language.FR, "Un torrent"), (Language.EN, "A torrent")])
def test_a_torrent_nothing_names_is_labelled_in_the_accounts_language(
    store: AppStore, push: _Push, language: Language, label: str
) -> None:
    """No title known: a neutral label in the recipient's language, never a hash."""
    store.accounts.set_language(_VIEWER, language, now=2.0)
    event_bus = EventBus()
    relay = PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        title_of=lambda info_hash, dispatched_path: None,
        defer=lambda send: send(),
    )
    relay.subscribe(event_bus)

    # Still owed: the breach announced with it is its one message.
    event_bus.emit(
        SeedObligationReleased(info_hash=_HASH, source_tracker="c411", released_by="removedHere", breached=True)
    )
    # A cross-seed's: nothing was owed, nobody is told.
    event_bus.emit(
        SeedObligationReleased(info_hash=_HASH, source_tracker="c411", released_by="removedHere", cross_seed=True)
    )
    assert push.sent == []
    event_bus.emit(SeedObligationReleased(info_hash=_HASH, source_tracker="c411", released_by="goneFromClient"))

    assert [dict(m.params) for _, m in push.sent] == [{"title": label, "tracker": "c411"}]


_OPERATOR = "account-operator"


@pytest.fixture
def operator(store: AppStore) -> str:
    """An English account holding ``system.view`` alone, beside the trackers' viewer.

    Args:
        store: The store.

    Returns:
        Its key.
    """
    rights = frozenset({Right.SYSTEM_VIEW})
    store.roles.insert_role(
        Role(id=RoleId("role-operator"), name="operator", kind=RoleKind.ORDINARY, rights=rights), now=1.0
    )
    store.accounts.insert_account(_account(_OPERATOR, "role-operator", Language.EN))
    return _OPERATOR


def _breaker_opened(breaker: str = "tmdb") -> CircuitBreakerOpened:
    """A breaker tripping.

    Args:
        breaker: Its name.

    Returns:
        The event.
    """
    return CircuitBreakerOpened(
        breaker=breaker, failure_count=5, last_error_class="Timeout", last_error_message="no answer"
    )


_SYSTEM_EVENTS = [
    (
        StepErrored(step="scrape", error_class="OSError", error_message="boom", code="step_error"),
        "system.run_failed",
        {"step": "scrape"},
    ),
    (
        DiskFullWarning(disk_path=Path("/Volumes/Disk 2"), free_bytes=0, threshold_bytes=0),
        "system.disk_full",
        {"disk": "Disk 2"},
    ),
    (_breaker_opened(), "system.service_down", {"service": "tmdb"}),
]


@pytest.mark.parametrize(("event", "code", "params"), _SYSTEM_EVENTS)
def test_each_system_event_is_pushed_to_system_view_holders_alone(
    bus: EventBus, push: _Push, operator: str, event: Event, code: str, params: dict[str, object]
) -> None:
    """The three system events: their code and parameter, the tap on the system page, never to a trackers' viewer."""
    bus.emit(event)

    assert [(account, m.code, dict(m.params), m.link, m.language) for account, m in push.sent] == [
        (operator, code, params, "/system", "en")
    ]


@pytest.mark.parametrize(("event", "code", "params"), _SYSTEM_EVENTS)
def test_a_system_type_switched_off_is_not_sent(
    bus: EventBus, push: _Push, store: AppStore, operator: str, event: Event, code: str, params: dict[str, object]
) -> None:
    """The account's switch of each system type is honoured."""
    store.preferences.set_enabled(operator, code, enabled=False, now=2.0)

    bus.emit(event)

    assert push.sent == []


@pytest.mark.parametrize(
    ("free_bytes", "code"),
    [(None, "system.disk_full.unreadable"), (0, "system.disk_full.followed")],
)
def test_a_followed_downloads_warning_is_pushed_as_its_variant(
    bus: EventBus, push: _Push, store: AppStore, operator: str, free_bytes: int | None, code: str
) -> None:
    """A warning naming a followed download: ``.unreadable`` when nothing was read, ``.followed`` under the floor.

    Each followed download keeps its own push, and ``system.disk_full``'s switch rules both.
    """
    warning = DiskFullWarning(
        disk_path=Path("/Volumes/Disk 2"), free_bytes=free_bytes, threshold_bytes=0, items=("Followed Show S03E04",)
    )
    bus.emit(warning)
    store.preferences.set_enabled(operator, "system.disk_full", enabled=False, now=2.0)
    bus.emit(warning)

    assert [(account, m.code, dict(m.params), m.link) for account, m in push.sent] == [
        (operator, code, {"disk": "Disk 2", "item": "a followed download"}, "/system")
    ]
    assert push.sent[0][1].tag.endswith("Disk 2:")


def _reader_of_every_request(store: AppStore) -> str:
    """An English account that reads the system and every person's acquisitions.

    Args:
        store: The store.

    Returns:
        Its key.
    """
    rights = frozenset({Right.SYSTEM_VIEW, Right.ACQUISITION_SEE_OTHERS})
    store.roles.insert_role(
        Role(id=RoleId("role-steward"), name="steward", kind=RoleKind.ORDINARY, rights=rights), now=1.0
    )
    store.accounts.insert_account(_account("account-steward", "role-steward", Language.EN))
    return "account-steward"


def _waiting(*items: str, free_bytes: int | None = 0) -> DiskFullWarning:
    """A disk on which followed downloads wait for room.

    Args:
        *items: Their names.
        free_bytes: What is free; ``None`` when it could not be read.

    Returns:
        The event.
    """
    return DiskFullWarning(disk_path=Path("/Volumes/Disk 2"), free_bytes=free_bytes, threshold_bytes=1, items=items)


@pytest.mark.parametrize("free_bytes", [None, 0])
def test_a_followed_download_is_named_to_who_reads_every_request_alone(
    bus: EventBus, push: _Push, store: AppStore, operator: str, free_bytes: int | None
) -> None:
    """``system.view`` shows the disks, not what each person asked for: that reader is told of a download unnamed."""
    steward = _reader_of_every_request(store)

    bus.emit(_waiting("Followed Show S03E04", free_bytes=free_bytes))

    assert {account: m.params["item"] for account, m in push.sent if account in (operator, steward)} == {
        operator: "a followed download",
        steward: "Followed Show S03E04",
    }


def test_a_season_waiting_for_room_is_one_push_that_names_the_first(
    bus: EventBus, push: _Push, store: AppStore, operator: str
) -> None:
    """Ten episodes wait on one disk: one ring, the first ones by their names and how many others."""
    steward = _reader_of_every_request(store)

    bus.emit(_waiting(*(f"Show S01E{number:02d}" for number in range(1, 11))))

    [said] = [m.params["item"] for account, m in push.sent if account == steward]
    assert said == "Show S01E01, Show S01E02, Show S01E03 (+7)"


def test_a_download_already_told_to_wait_is_not_told_again_by_the_next_process(
    store: AppStore, push: _Push, operator: str, tmp_path: Path
) -> None:
    """The watcher's own memo dies with the engine: each restart said the same waiting download again."""
    memory = PushMemory(tmp_path / "pushed.json")
    steward = _reader_of_every_request(store)

    _remembering_bus(store, push, memory).emit(_waiting("Show S01E01"))
    _remembering_bus(store, push, memory).emit(_waiting("Show S01E01"))
    _remembering_bus(store, push, memory).emit(_waiting("Show S01E01", "Show S01E02"))

    assert [m.params["item"] for account, m in push.sent if account == steward] == ["Show S01E01", "Show S01E02"]


@pytest.mark.parametrize(
    ("free_bytes", "items", "signalled"),
    [(None, ("Followed Show S03E04",), False), (0, ("Followed Show S03E04",), False), (0, (), True)],
    ids=["a download, space unread", "a download too large for what is free", "the disk under its floor"],
)
def test_only_a_disk_under_its_floor_is_remembered_as_signalled(
    store: AppStore,
    push: _Push,
    operator: str,
    tmp_path: Path,
    free_bytes: int | None,
    items: tuple[str, ...],
    signalled: bool,
) -> None:
    """A download that waits says nothing of the disk's own floor: the health check still signals it once crossed."""
    memory = PushMemory(tmp_path / "pushed.json")
    disk = Path("/Volumes/Disk 2")

    _remembering_bus(store, push, memory).emit(
        DiskFullWarning(disk_path=disk, free_bytes=free_bytes, threshold_bytes=0, items=items)
    )

    assert memory.disk_signalled(disk) is signalled


def test_one_wait_rings_once_for_who_may_not_read_it_whatever_the_health_check_rearms(
    store: AppStore, push: _Push, operator: str, tmp_path: Path
) -> None:
    """The disk is over its floor, so each hourly check re-arms it: the same wait is not told again, another one is."""
    memory = PushMemory(tmp_path / "pushed.json")

    def waits(*items: str) -> None:
        """Tell of waiting downloads from a process of its own, after the hourly check.

        Args:
            *items: Their names.
        """
        memory.rearm_disk(_waiting().disk_path)
        _remembering_bus(store, push, memory).emit(_waiting(*items))

    waits("Show S01E01")
    waits("Show S01E01")
    assert len([account for account, _ in push.sent if account == operator]) == 1

    waits("Show S01E01", "Another Show S02E02")
    assert len([account for account, _ in push.sent if account == operator]) == 2


@pytest.mark.parametrize(
    ("breaker", "service"),
    [("c411-download", "c411"), ("tvdb-bootstrap", "tvdb"), ("trailers_youtube", "youtube"), ("omdb", "omdb")],
)
def test_a_breaker_of_its_own_is_said_as_its_service(
    bus: EventBus, push: _Push, operator: str, breaker: str, service: str
) -> None:
    """The device names a service by its id; « c411-download ne répond plus » is no name the screens know."""
    bus.emit(_breaker_opened(breaker))

    assert [message.params for _, message in push.sent] == [{"service": service}]


def test_a_breaker_that_stays_open_is_pushed_once_until_it_closes(bus: EventBus, push: _Push, operator: str) -> None:
    """A failed half-open probe re-opens the breaker every cooldown: one outage is one push, per service."""
    bus.emit(_breaker_opened())
    bus.emit(_breaker_opened())
    bus.emit(_breaker_opened("tvdb"))
    assert [m.params["service"] for _, m in push.sent] == ["tmdb", "tvdb"]

    bus.emit(CircuitBreakerClosed(breaker="tmdb"))
    bus.emit(_breaker_opened())

    assert [m.params["service"] for _, m in push.sent] == ["tmdb", "tvdb", "tmdb"]


@pytest.mark.parametrize(
    ("first", "second"), [("tvdb-bootstrap", "tvdb"), ("c411-download", "c411"), ("c411", "c411-precheck")]
)
@pytest.mark.parametrize("remembered", [True, False])
def test_two_breakers_of_one_service_are_one_outage(
    store: AppStore, push: _Push, operator: str, tmp_path: Path, first: str, second: str, remembered: bool
) -> None:
    """« TVDB ne répond plus » rang twice, the sign-in's breaker and the reads' each saying the same words.

    One of them closing forgets nothing while the other is still open; both closed, the next outage is pushed.
    """
    event_bus = _remembering_bus(store, push, PushMemory(tmp_path / "pushed.json") if remembered else None)

    event_bus.emit(_breaker_opened(first))
    event_bus.emit(_breaker_opened(second))
    event_bus.emit(CircuitBreakerClosed(breaker=first))
    event_bus.emit(_breaker_opened(first))
    assert len(push.sent) == 1

    event_bus.emit(CircuitBreakerClosed(breaker=first))
    event_bus.emit(CircuitBreakerClosed(breaker=second))
    event_bus.emit(_breaker_opened(second))
    assert len(push.sent) == 2


@pytest.mark.parametrize("breaker_first", [True, False])
def test_a_component_and_its_sign_ins_breaker_are_one_outage(
    store: AppStore, push: _Push, operator: str, tmp_path: Path, breaker_first: bool
) -> None:
    """The watch says ``tvdb``, the breaker ``tvdb-bootstrap``: the same service, said once."""
    event_bus = _remembering_bus(store, push, PushMemory(tmp_path / "pushed.json"))
    outage: list[Event] = [_breaker_opened("tvdb-bootstrap"), _changed("tvdb", ServiceState.OFFLINE)]

    for event in outage if breaker_first else reversed(outage):
        event_bus.emit(event)

    assert [dict(m.params) for _, m in push.sent] == [{"service": "tvdb"}]


def test_a_sibling_breaker_held_back_does_not_push_the_six_hours_further(
    store: AppStore, push: _Push, operator: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repeat is counted from the push itself: a second breaker tripping later holds it back no longer."""
    now = [1_800_000_000.0]

    class _Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            return datetime.fromtimestamp(now[0], tz)

    monkeypatch.setattr("personalscraper.core.json_ttl_cache.datetime", _Clock)
    memory = PushMemory(tmp_path / "pushed.json")

    def tripped(breaker: str) -> None:
        """Trip a breaker in a process of its own.

        Args:
            breaker: Its name.
        """
        process = EventBus()
        PushRelay(
            AppStoreAccounts(store),
            AppStoreSwitches(store),
            push,
            memory=memory,
            defer=lambda send: send(),
            clock=lambda: now[0],
        ).subscribe(process)
        process.emit(_breaker_opened(breaker))

    tripped("c411")
    now[0] += 5 * 3600
    tripped("c411-download")
    assert len(push.sent) == 1

    now[0] += 3600 + 1
    tripped("c411-download")

    assert len(push.sent) == 2


@pytest.mark.parametrize(
    ("first", "meanwhile", "second"),
    [("c411-download", None, "c411"), ("tvdb-bootstrap", "tvdb", "tvdb")],
    ids=["days later", "the service having answered"],
)
def test_a_breaker_nobody_closed_does_not_silence_its_service_for_ever(
    store: AppStore, push: _Push, operator: str, tmp_path: Path, first: str, meanwhile: str | None, second: str
) -> None:
    """A breaker closes only when it is called again: in one process, the next outage was never told."""
    now = [1_800_000_000.0]
    process = EventBus()
    PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        memory=None if meanwhile is None else PushMemory(tmp_path / "pushed.json"),
        defer=lambda send: send(),
        clock=lambda: now[0],
    ).subscribe(process)
    process.emit(_breaker_opened(first))

    if meanwhile is None:
        now[0] += 3 * 24 * 3600
    else:
        process.emit(_changed(meanwhile, ServiceState.REACHABLE))
    process.emit(_breaker_opened(second))

    assert len(push.sent) == 2


def test_the_health_checks_finding_is_a_service_down_push(store: AppStore, push: _Push, operator: str) -> None:
    """``push_health_finding``: the variant's code and parameters, under ``system.service_down``'s switch."""
    relay = PushRelay(AppStoreAccounts(store), AppStoreSwitches(store), push, defer=lambda send: send())

    relay.push_health_finding("system.service_down.log_errors", {"count": 3})
    store.preferences.set_enabled(operator, "system.service_down", enabled=False, now=2.0)
    relay.push_health_finding("system.service_down.log_unreadable", {})

    assert [(account, m.code, dict(m.params), m.link) for account, m in push.sent] == [
        (operator, "system.service_down.log_errors", {"count": 3}, "/system")
    ]


def test_a_bus_carries_one_relay_the_last_subscribed(store: AppStore, push: _Push, operator: str) -> None:
    """A second relay on a bus takes the first one's place; closing the first afterwards silences nothing."""
    event_bus = EventBus()
    first, second = (
        PushRelay(AppStoreAccounts(store), AppStoreSwitches(store), push, defer=lambda send: send()) for _ in range(2)
    )
    first.subscribe(event_bus)
    second.subscribe(event_bus)

    event_bus.emit(_breaker_opened())
    first.close()
    event_bus.emit(_breaker_opened("tvdb"))
    second.close()
    event_bus.emit(_breaker_opened("trakt"))

    assert [m.params["service"] for _, m in push.sent] == ["tmdb", "tvdb"]


def _changed(component: str, state: ServiceState) -> ServiceStateChanged:
    """A component changing state.

    Args:
        component: Its id.
        state: What it is now.

    Returns:
        The event.
    """
    kind = ComponentKind.SERVICE if component in ("web", "supervisor") else ComponentKind.DEPENDENCY
    return ServiceStateChanged(component=component, kind=kind, state=state, since=1.0)


def _remembering_bus(store: AppStore, push: _Push, memory: PushMemory | None) -> EventBus:
    """A bus with a relay of its own over a shared memory, as another process of the environment has.

    Args:
        store: The store.
        push: The fake channel.
        memory: The environment's memory.

    Returns:
        The bus.
    """
    event_bus = EventBus()
    PushRelay(
        AppStoreAccounts(store), AppStoreSwitches(store), push, memory=memory, defer=lambda send: send()
    ).subscribe(event_bus)
    return event_bus


def test_a_component_down_is_pushed_once_until_it_answers_again(
    store: AppStore, push: _Push, operator: str, tmp_path: Path
) -> None:
    """One outage, one push across processes; unknown says nothing and forgets nothing."""
    memory = PushMemory(tmp_path / "pushed.json")
    first, second = (_remembering_bus(store, push, memory) for _ in range(2))

    first.emit(_changed("web", ServiceState.OFFLINE))
    second.emit(_changed("web", ServiceState.UNKNOWN))
    second.emit(_changed("web", ServiceState.OFFLINE))
    assert [(account, m.code, dict(m.params), m.link) for account, m in push.sent] == [
        (operator, "system.service_down", {"service": "web"}, "/system")
    ]

    second.emit(_changed("web", ServiceState.REACHABLE))
    assert len(push.sent) == 1
    first.emit(_changed("web", ServiceState.OFFLINE))

    assert len(push.sent) == 2


def test_the_supervisor_down_has_its_own_type(bus: EventBus, push: _Push, operator: str) -> None:
    """``system.supervisor_down``, no parameter; the account's switch of ``service_down`` does not silence it."""
    bus.emit(_changed("supervisor", ServiceState.OFFLINE))

    assert [(account, m.code, dict(m.params)) for account, m in push.sent] == [(operator, "system.supervisor_down", {})]


@pytest.mark.parametrize("breaker_first", [True, False])
def test_a_dependency_and_its_breaker_are_one_outage(
    store: AppStore, push: _Push, operator: str, tmp_path: Path, breaker_first: bool
) -> None:
    """Whichever of the watch and the breaker speaks first, one push; back, the next outage is pushed."""
    event_bus = _remembering_bus(store, push, PushMemory(tmp_path / "pushed.json"))
    outage: list[Event] = [_breaker_opened(), _changed("tmdb", ServiceState.OFFLINE)]

    for event in outage if breaker_first else reversed(outage):
        event_bus.emit(event)
    assert len(push.sent) == 1

    event_bus.emit(_changed("tmdb", ServiceState.REACHABLE))
    event_bus.emit(_changed("tmdb", ServiceState.OFFLINE))

    assert len(push.sent) == 2


@pytest.mark.parametrize(
    "event",
    [
        CrossSeedRejected(info_hash="e" * 40, tracker="c411", reason="fetch_failed", source_hash=_HASH),
        CrossSeedRejected(
            info_hash="e" * 40, tracker="c411", reason="inject_failed", source_hash=_HASH, publication=1.0
        ),
        CrossSeedDraftChanged(info_hash=_HASH, tracker="c411", status="draft_missing"),
    ],
    ids=["a-search-candidate", "a-publication-stopped-for-another-reason", "a-draft-gone-missing"],
)
def test_only_an_uploads_two_failures_are_pushed(bus: EventBus, push: _Push, event: Event) -> None:
    """A search's rejection says one candidate, never a pair's failure."""
    bus.emit(event)

    assert push.sent == []


def test_a_publications_failure_no_device_took_is_pushed_at_its_next_announcement(store: AppStore) -> None:
    """Nobody was told: the publication is not remembered as pushed."""

    class _Deaf(_Push):
        """Records each fan-out; no device takes it."""

        def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
            """Record the fan-out, delivered to nobody."""
            super().notify_account(account_id, message)
            return DispatchReport(delivered=0)

    deaf, event_bus = _Deaf(), EventBus()
    relay = PushRelay(AppStoreAccounts(store), AppStoreSwitches(store), deaf, defer=lambda send: send())
    relay.subscribe(event_bus)
    event = CrossSeedRejected(
        info_hash="e" * 40, tracker="c411", reason="publish_failed", source_hash=_HASH, publication=1.0
    )

    event_bus.emit(event)
    event_bus.emit(replace(event))

    assert len(deaf.sent) == 2


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (_breaker_opened("tmdb"), _breaker_opened("tvdb")),
        (
            DiskFullWarning(disk_path=Path("/Volumes/Disk 2"), free_bytes=0, threshold_bytes=0),
            DiskFullWarning(disk_path=Path("/Volumes/Disk 3"), free_bytes=0, threshold_bytes=0),
        ),
        (
            StepErrored(step="scrape", error_class="OSError", error_message="boom", code="step_error"),
            StepErrored(step="dispatch", error_class="OSError", error_message="boom", code="step_error"),
        ),
    ],
)
def test_two_system_objects_of_one_code_give_two_tags(
    bus: EventBus, push: _Push, operator: str, first: Event, second: Event
) -> None:
    """Two services down, two full disks, two failed steps: each stays on screen."""
    bus.emit(first)
    bus.emit(second)

    assert len({m.tag for _, m in push.sent}) == 2


def test_the_supervisor_down_is_tagged_by_its_code_alone(bus: EventBus, push: _Push, operator: str) -> None:
    """One supervisor, one object: the tag is the code."""
    bus.emit(_changed("supervisor", ServiceState.OFFLINE))

    assert [m.tag for _, m in push.sent] == ["system.supervisor_down"]


class _Notices:
    """Records each push kept as a notice.

    Attributes:
        kept: ``(account_id, code, params)`` per call.
    """

    def __init__(self) -> None:
        """Start with nothing kept."""
        self.kept: list[tuple[str, str, dict[str, str]]] = []

    def keep(self, account_id: str, code: str, params: dict[str, str]) -> None:
        """Record the notice.

        Args:
            account_id: The account.
            code: The push's code.
            params: Its parameters.
        """
        self.kept.append((account_id, code, dict(params)))


def _keeping_relay(store: AppStore, push: _Push, notices: object, memory: PushMemory | None = None) -> PushRelay:
    """A relay that keeps its system pushes, its sends run at once.

    Args:
        store: The store.
        push: The fake channel.
        notices: Where the pushes are kept.
        memory: What was already pushed.

    Returns:
        The relay.
    """
    return PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        defer=lambda send: send(),
        notices=notices,  # type: ignore[arg-type]
        memory=memory,
    )


def test_a_system_push_is_kept_as_a_notice_of_each_recipient(store: AppStore, push: _Push, operator: str) -> None:
    """Journeys of 2026-12-25: a full-disk warning left no trace once the disk was back over its floor."""
    notices = _Notices()
    bus = EventBus()
    _keeping_relay(store, push, notices).subscribe(bus)

    bus.emit(DiskFullWarning(disk_path=Path("/Volumes/Disk 2"), free_bytes=0, threshold_bytes=0))

    assert notices.kept == [(operator, "system.disk_full", {"disk": "Disk 2"})]


def test_a_health_finding_is_kept_with_its_figures_as_text(store: AppStore, push: _Push, operator: str) -> None:
    """A notice's parameters are text, as the contract's ``Notice.params`` serves them."""
    notices = _Notices()

    _keeping_relay(store, push, notices).push_health_finding("system.service_down.log_errors", {"count": 4})

    assert notices.kept == [(operator, "system.service_down.log_errors", {"count": "4"})]


def test_a_push_that_is_not_the_machine_s_is_not_kept(store: AppStore, push: _Push) -> None:
    """An obligation, an arrival and a tracker have a screen of their own."""
    notices = _Notices()
    bus = EventBus()
    _keeping_relay(store, push, notices).subscribe(bus)

    bus.emit(SeedObligationSatisfied(info_hash=_HASH, source_tracker="c411", satisfied_by="ratio"))

    assert len(push.sent) == 1
    assert notices.kept == []


def test_a_notice_that_cannot_be_written_does_not_cost_the_push(store: AppStore, push: _Push, operator: str) -> None:
    """The notice is a trace; the push is the alert."""

    class _Broken:
        """A keeper whose store refuses the write."""

        def keep(self, account_id: str, code: str, params: dict[str, str]) -> None:
            """Refuse.

            Args:
                account_id: The account.
                code: The push's code.
                params: Its parameters.

            Raises:
                RuntimeError: Always.
            """
            raise RuntimeError("app.db is locked")

    _keeping_relay(store, push, _Broken()).push_health_finding("system.service_down", {"service": "plex"})

    assert [(account, m.code) for account, m in push.sent] == [(operator, "system.service_down")]


def test_the_store_keeps_one_unread_notice_for_a_warning_repeated(store: AppStore, operator: str) -> None:
    """A disk still full at each health check is one thing to read, until it is read."""
    keeper = push_events.AppStoreNotices(store, clock=lambda: 50.0)

    keeper.keep(operator, "system.disk_full", {"disk": "Disk 2"})
    keeper.keep(operator, "system.disk_full", {"disk": "Disk 2"})
    keeper.keep(operator, "system.disk_full", {"disk": "Disk 3"})

    held = store.notices.notices_of(operator, limit=10)
    assert sorted((row.code, row.params["disk"]) for row in held) == [
        ("system.disk_full", "Disk 2"),
        ("system.disk_full", "Disk 3"),
    ]


def test_a_notice_kept_is_told_to_its_account_and_a_repeated_one_is_not(store: AppStore, operator: str) -> None:
    """An open Profil shows the notice as it is written; a warning repeated writes none."""
    bus = EventBus()
    told: list[OwnAccountMoved] = []
    bus.subscribe(OwnAccountMoved, told.append)
    keeper = push_events.AppStoreNotices(store, clock=lambda: 50.0, bus=bus)

    keeper.keep(operator, "system.disk_full", {"disk": "Disk 2"})
    keeper.keep(operator, "system.disk_full", {"disk": "Disk 2"})

    assert [event.account_ids for event in told] == [(operator,)]


def test_a_warning_read_is_not_written_again_at_each_pass_while_its_cause_lasts(store: AppStore, operator: str) -> None:
    """Where no device takes the push, nothing remembers it: a warning read came back at every cadence.

    Each insert trims the account to its newest hundred notices, so a job failing every few minutes pushed
    the sign-in notices out. A warning read is written again once its repeat delay has passed, not before.
    """
    now = [50.0]
    keeper = push_events.AppStoreNotices(store, clock=lambda: now[0])
    keeper.keep(operator, "system.run_failed.job", {"job": "search"})
    first = store.notices.notices_of(operator, limit=10)
    store.notices.mark_read_up_to(operator, first[0].id, now=60.0)

    for later in (70.0, 3600.0, push_events.NOTICE_REPEAT_AFTER_S - 1.0):
        now[0] = later
        keeper.keep(operator, "system.run_failed.job", {"job": "search"})
    assert [row.id for row in store.notices.notices_of(operator, limit=10)] == [first[0].id]

    now[0] = 50.0 + push_events.NOTICE_REPEAT_AFTER_S
    keeper.keep(operator, "system.run_failed.job", {"job": "search"})
    keeper.keep(operator, "system.run_failed.job", {"job": "watch"})
    assert len(store.notices.notices_of(operator, limit=10)) == 3


def test_a_failed_scheduled_job_is_pushed_once_until_it_succeeds_again(
    store: AppStore, push: _Push, operator: str, tmp_path: Path
) -> None:
    """Preprod reading of 2026-12-25: a scheduled job that died pushed nothing.

    A job failing at each cadence is one push, and the next after a success is another.
    """
    memory = PushMemory(tmp_path / "pushed.json")
    relay = _keeping_relay(store, push, _Notices(), memory)

    relay.push_job_failed("search")
    relay.push_job_failed("search")

    assert [(account, m.code, dict(m.params), m.link) for account, m in push.sent] == [
        (operator, "system.run_failed.job", {"job": "search"}, "/system")
    ]
    memory.forget(push_events.job_failed_entry("search"))
    relay.push_job_failed("search")
    assert len(push.sent) == 2


def test_a_job_failing_for_an_outage_already_told_rings_no_more(
    store: AppStore, push: _Push, operator: str, tmp_path: Path
) -> None:
    """QBittorrent down rang once for itself, then once for each job it failed: the outage is one fact."""
    memory = PushMemory(tmp_path / "pushed.json")
    relay = _keeping_relay(store, push, _Notices(), memory)
    relay.on_service_state_changed(_changed("qbittorrent", ServiceState.OFFLINE))

    relay.push_job_failed("search", "qbittorrent")
    relay.push_job_failed("watch", "qbittorrent")
    assert [m.code for _, m in push.sent] == ["system.service_down"]

    relay.push_job_failed("search")
    assert [m.code for _, m in push.sent] == ["system.service_down", "system.run_failed.job"]


def test_a_job_failing_for_an_outage_is_told_to_who_switched_the_outage_off(
    store: AppStore, push: _Push, operator: str, tmp_path: Path
) -> None:
    """An account that hears no outage was told nothing of it: its job's failure is still said."""
    steward = _reader_of_every_request(store)
    store.preferences.set_enabled(steward, "system.service_down", enabled=False, now=2.0)
    relay = _keeping_relay(store, push, _Notices(), PushMemory(tmp_path / "pushed.json"))
    relay.on_service_state_changed(_changed("qbittorrent", ServiceState.OFFLINE))

    relay.push_job_failed("search", "qbittorrent")

    assert [(account, m.code) for account, m in push.sent] == [
        (operator, "system.service_down"),
        (steward, "system.run_failed.client_down"),
    ]


def test_a_job_that_fails_past_the_outage_is_told_to_who_heard_of_the_outage_alone(
    store: AppStore, push: _Push, operator: str, tmp_path: Path
) -> None:
    """Told of qBittorrent and not of the job, an account learns that the job still fails once qBittorrent answers."""
    steward = _reader_of_every_request(store)
    store.preferences.set_enabled(steward, "system.service_down", enabled=False, now=2.0)
    relay = _keeping_relay(store, push, _Notices(), PushMemory(tmp_path / "pushed.json"))
    relay.on_service_state_changed(_changed("qbittorrent", ServiceState.OFFLINE))
    relay.push_job_failed("search", "qbittorrent")
    relay.push_job_failed("search", "qbittorrent")

    relay.on_service_state_changed(_changed("qbittorrent", ServiceState.REACHABLE))
    relay.push_job_failed("search")
    relay.push_job_failed("search")

    assert [(account, m.code) for account, m in push.sent] == [
        (operator, "system.service_down"),
        (steward, "system.run_failed.client_down"),
        (operator, "system.run_failed.job"),
    ]


@pytest.mark.parametrize("code", ["system.service_down.media_owed", "system.service_down.plex_gone"])
def test_what_maintenance_lists_opens_maintenance(store: AppStore, push: _Push, operator: str, code: str) -> None:
    """« Voir Maintenance » opened Système, where nothing of it is."""
    _keeping_relay(store, push, _Notices()).push_health_finding(code, {})

    assert [(m.code, m.link) for _, m in push.sent] == [(code, "/maintenance")]


@pytest.mark.parametrize(
    ("rights", "link"),
    [
        ({Right.ACQUISITION_FOLLOW, Right.LIBRARY_READ}, "/media/tvdb/77?kind=show"),
        ({Right.ACQUISITION_FOLLOW}, "/"),
    ],
)
def test_a_tap_opens_a_page_its_reader_may_read(store: AppStore, push: _Push, rights: set[Right], link: str) -> None:
    """An account that follows and does not read the library was sent to a sheet the application refuses it."""
    store.roles.insert_role(
        Role(id=RoleId("role-follower"), name="follower", kind=RoleKind.ORDINARY, rights=frozenset(rights)), now=1.0
    )
    store.accounts.insert_account(_account("account-follower", "role-follower", Language.EN))
    relay = PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        defer=lambda send: send(),
        asked_by=lambda ref, kind: {"account-follower"},
    )

    ended = DetectAction(
        "show", "A Show", None, None, None, None, DetectOutcome.SHOW_ENDED, media_ref=MediaRef(tvdb_id=77)
    )
    relay.push_follows_ended("run-1", [ended])

    assert [m.link for account, m in push.sent if account == "account-follower"] == [link]

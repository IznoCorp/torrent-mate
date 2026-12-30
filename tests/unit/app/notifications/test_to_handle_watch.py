"""``ToHandleWatch``: what enters « À traiter » is pushed once, grouped, to the accounts the list shows it to."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.notifications.push_memory import PushMemory
from personalscraper.app.notifications.to_handle import (
    GROUP_AT_MOST_S,
    RETRY_S,
    SETTLE_S,
    STALE_S,
    ToHandleWatch,
    WaitingItem,
)
from personalscraper.app.store.store import AppStore
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport

_ASKER = "account-asker"
_OTHER = "account-other"
_KEEPER = "account-keeper"
_NO_LIST = "account-no-list"
_READER = "account-reader"
_DECIDER = "account-decider"
_ADMIN = "account-admin"
_T0 = 10_000


class _Push:
    """Records each push.

    Attributes:
        sent: ``(account, message)`` of each.
        delivered: How many devices take the next one.
    """

    def __init__(self) -> None:
        """Start with one device and nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []
        self.delivered = 1

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the push.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            How many devices took it.
        """
        self.sent.append((account_id, message))
        return DispatchReport(delivered=self.delivered)


def _item(key: str, since: int | None = _T0, *askers: str) -> WaitingItem:
    """An item that waits for a person, the asker's unless said otherwise.

    Args:
        key: Its key and its journey.
        since: When it stopped.
        *askers: Whose it is.

    Returns:
        The item.
    """
    return WaitingItem(
        key, f"Title {key}", key, since, frozenset(askers or (_ASKER,)), frozenset({"requeueJourney", "abandonJourney"})
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db`` with two members of the list, one that sees everybody's, and one with no list.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    roles = {
        "member": frozenset({Right.ACQUISITION_TODO_VIEW, Right.ACQUISITION_PILOT_OWN}),
        "keeper": frozenset({Right.ACQUISITION_TODO_VIEW, Right.ACQUISITION_SEE_OTHERS, Right.ACQUISITION_PILOT_ANY}),
        "reader": frozenset({Right.ACQUISITION_TODO_VIEW, Right.ACQUISITION_SEE_OTHERS, Right.ACQUISITION_PILOT_OWN}),
        "decider": frozenset({Right.ACQUISITION_TODO_VIEW, Right.ACQUISITION_SEE_OTHERS, Right.PIPELINE_CONTROL}),
        "no-list": frozenset({Right.ACQUISITION_SEE_OTHERS}),
    }
    for name, rights in roles.items():
        app_store.roles.insert_role(Role(id=RoleId(name), name=name, kind=RoleKind.ORDINARY, rights=rights), now=1.0)
    app_store.roles.insert_role(
        Role(id=RoleId("admin"), name="admin", kind=RoleKind.ADMIN, rights=frozenset()), now=1.0
    )
    for account_id, role in (
        (_ASKER, "member"),
        (_OTHER, "member"),
        (_KEEPER, "keeper"),
        (_NO_LIST, "no-list"),
        (_READER, "reader"),
        (_DECIDER, "decider"),
        (_ADMIN, "admin"),
    ):
        app_store.accounts.insert_account(
            Account(
                id=account_id,
                name=account_id,
                email=f"{account_id}@example.org",
                avatar="",
                role_id=role,
                password_hash=None,
                created_at=1.0,
                updated_at=1.0,
                language=Language.FR,
            )
        )
    try:
        yield app_store
    finally:
        app_store.close()


class _World:
    """The watch over a list the test sets, its environment already read once.

    Attributes:
        items: What waits.
        push: The channel.
        watch: The watch.
    """

    def __init__(self, store: AppStore, memory_file: Path, *, first_read: bool = True) -> None:
        """Build the watch.

        Args:
            store: The accounts and their switches.
            memory_file: The environment's memory.
            first_read: Whether the environment was read before.
        """
        self.items: Sequence[WaitingItem] = ()
        self.push = _Push()
        self._store = store
        self._memory_file = memory_file
        self.watch = self.another_process()
        if first_read:
            self.watch.tick(_T0 - 1)

    def another_process(self) -> ToHandleWatch:
        """Build a watch as a restarted supervisor does: the memory's file alone is carried over.

        Returns:
            The watch.
        """
        accounts, switches = AppStoreAccounts(self._store), AppStoreSwitches(self._store)
        relay = PushRelay(accounts, switches, self.push, defer=lambda send: send())
        return ToHandleWatch(
            lambda: self.items, relay, accounts=accounts, switches=switches, memory=PushMemory(self._memory_file)
        )

    def said_to(self, account_id: str) -> list[tuple[str, dict[str, object], str]]:
        """What an account was pushed.

        Args:
            account_id: The account.

        Returns:
            Each push's code, parameters and link.
        """
        return [(m.code, dict(m.params), m.link) for account, m in self.push.sent if account == account_id]


@pytest.fixture
def world(store: AppStore, tmp_path: Path) -> _World:
    """An environment already read once, with nothing waiting.

    Args:
        store: The accounts.
        tmp_path: The test's directory.

    Returns:
        The world.
    """
    return _World(store, tmp_path / "app.pushed.json")


def test_one_item_is_pushed_once_settled_and_never_again(world: _World) -> None:
    """Nothing within the settling delay; then its name, its journey; then silence, a restart included."""
    world.items = [_item("j1")]

    world.watch.tick(_T0 + SETTLE_S - 1)
    assert world.push.sent == []
    world.watch.tick(_T0 + SETTLE_S)
    world.watch.tick(_T0 + SETTLE_S + 60)
    world.another_process().tick(_T0 + SETTLE_S + 120)

    expected = [("acquisition.to_handle", {"title": "Title j1"}, "/acquisition?tab=todo&panel=journey:j1")]
    assert world.said_to(_ASKER) == expected
    assert world.said_to(_KEEPER) == expected


def test_a_request_whose_releases_were_all_refused_names_the_demand(world: _World) -> None:
    """The push says which demand, and opens the list: the card there carries the way to the profile."""
    world.items = [replace(_item("refused:1"), journey_id=None, refused="language")]

    world.watch.tick(_T0 + SETTLE_S)

    expected = [("acquisition.to_handle.refused_language", {"title": "Title refused:1"}, "/acquisition?tab=todo")]
    assert world.said_to(_ASKER) == expected


def test_every_demand_a_push_can_name_is_a_code_of_the_contract() -> None:
    """A device words the codes the contract lists, and no other."""
    every: set[str | None] = {"pick"}
    for causes in ([one] for one in RefusalCause):
        every.add(SearchRefusals(raw=1, causes=dict.fromkeys(causes, 1), accepted_audio=()).demand)
    two = {RefusalCause.LANGUAGE: 1, RefusalCause.CODEC: 1}
    every.add(SearchRefusals(raw=2, causes=two, accepted_audio=()).demand)
    contract = json.loads((Path(__file__).parents[4] / "contract" / "openapi.json").read_text(encoding="utf-8"))
    codes = contract["components"]["schemas"]["PushCode"]["enum"]
    prefix = "acquisition.to_handle.refused_"

    assert {f"{prefix}{one}" for one in every if one is not None} == {one for one in codes if one.startswith(prefix)}


def test_an_item_blocked_again_is_not_announced_twice(world: _World) -> None:
    """Answered, then stopped again later: the same item, already said."""
    world.items = [_item("j1")]
    world.watch.tick(_T0 + SETTLE_S)
    world.items = []
    world.watch.tick(_T0 + SETTLE_S + 60)
    world.items = [_item("j1", _T0 + 5000)]
    world.watch.tick(_T0 + 5000 + SETTLE_S)

    assert len(world.said_to(_ASKER)) == 1


def test_what_leaves_the_list_within_minutes_says_nothing(world: _World) -> None:
    """Answered or resolved before it settled: no push."""
    world.items = [_item("j1")]
    world.watch.tick(_T0 + 60)
    world.items = []
    world.watch.tick(_T0 + SETTLE_S + 60)

    assert world.push.sent == []


def test_several_arriving_together_make_one_push(world: _World) -> None:
    """The push waits for the last to settle, counts them, and opens the list."""
    world.items = [_item("j1"), _item("j2", _T0 + 120), _item("j3", _T0 + 240)]
    world.watch.tick(_T0 + SETTLE_S)
    assert world.push.sent == []

    world.watch.tick(_T0 + 240 + SETTLE_S)

    assert world.said_to(_ASKER) == [("acquisition.to_handle.several", {"count": 3}, "/acquisition?tab=todo")]


def test_a_steady_stream_does_not_hold_the_first_back_for_good(world: _World) -> None:
    """Items that keep arriving: past the bound, what settled is said, the newest alone later."""
    now = _T0 + GROUP_AT_MOST_S
    world.items = [_item("j1"), _item("j2", now - 60)]

    world.watch.tick(now)

    assert [params for _, params, _ in world.said_to(_ASKER)] == [{"title": "Title j1"}]


def test_each_account_is_told_of_what_its_list_shows(world: _World) -> None:
    """The asker its own, the keeper every one, another member and an account with no list nothing."""
    world.items = [_item("j1"), _item("j2", _T0, _OTHER)]

    world.watch.tick(_T0 + SETTLE_S)

    assert [params for _, params, _ in world.said_to(_ASKER)] == [{"title": "Title j1"}]
    assert [params for _, params, _ in world.said_to(_OTHER)] == [{"title": "Title j2"}]
    assert [params for _, params, _ in world.said_to(_KEEPER)] == [{"count": 2}]
    assert world.said_to(_NO_LIST) == []


def test_an_account_is_told_only_of_what_it_may_settle(world: _World) -> None:
    """Another's failed step: told to who pilots any, who decides, the Admin, never to who only reads it.

    Its own item reaches the reader, alone in the count: the badge counts the same.
    """
    world.items = [_item("j1"), _item("j2", _T0, _READER)]

    world.watch.tick(_T0 + SETTLE_S)

    assert [params for _, params, _ in world.said_to(_READER)] == [{"title": "Title j2"}]
    for account_id in (_KEEPER, _DECIDER, _ADMIN):
        assert [params for _, params, _ in world.said_to(account_id)] == [{"count": 2}]


def test_a_refused_request_is_told_to_who_may_lift_what_refused_it(world: _World) -> None:
    """A cost limit is the configuration's: a member that only asked for the title has nothing to do of it."""
    refused = replace(_item("refused:1"), refused="over_size", settled_by=frozenset({"updateConfigurationFile"}))
    world.items = [refused]

    world.watch.tick(_T0 + SETTLE_S)

    assert world.said_to(_ASKER) == world.said_to(_READER) == []
    assert len(world.said_to(_ADMIN)) == 1


def test_a_switch_off_tells_nothing_then_nor_once_on_again(world: _World, store: AppStore) -> None:
    """What entered while the switch was off is not said when it comes back on."""
    store.preferences.set_enabled(_ASKER, "acquisition.to_handle", enabled=False, now=1.0)
    world.items = [_item("j1")]
    world.watch.tick(_T0 + SETTLE_S)
    store.preferences.set_enabled(_ASKER, "acquisition.to_handle", enabled=True, now=2.0)

    world.watch.tick(_T0 + SETTLE_S + RETRY_S)

    assert world.said_to(_ASKER) == []
    assert len(world.said_to(_KEEPER)) == 1


def test_a_push_no_device_took_is_asked_again_later_and_not_past_a_day(world: _World) -> None:
    """Untaken: again after the retry delay, not at the next tick; a day old, no more."""
    world.push.delivered = 0
    world.items = [_item("j1")]
    first = _T0 + SETTLE_S
    world.watch.tick(first)
    world.watch.tick(first + 60)
    assert len(world.said_to(_ASKER)) == 1

    world.watch.tick(first + RETRY_S)
    assert len(world.said_to(_ASKER)) == 2
    world.watch.tick(_T0 + STALE_S)
    assert len(world.said_to(_ASKER)) == 2


def test_the_first_reading_of_an_environment_says_nothing_of_the_backlog(store: AppStore, tmp_path: Path) -> None:
    """What waited before is no news; what stops after is."""
    world = _World(store, tmp_path / "fresh.pushed.json", first_read=False)
    world.items = [_item("old"), _item("parked", None)]
    world.watch.tick(_T0 + SETTLE_S)
    world.watch.tick(_T0 + SETTLE_S + STALE_S // 2)
    assert world.push.sent == []

    since = _T0 + SETTLE_S + STALE_S // 2
    world.items = [*world.items, _item("new", since)]
    world.watch.tick(since + SETTLE_S)

    assert [params for _, params, _ in world.said_to(_ASKER)] == [{"title": "Title new"}]


def test_an_item_with_no_date_settles_from_its_first_reading(world: _World) -> None:
    """A parked folder says no date and no journey: its age is the watch's, its tap opens the list."""
    world.items = [replace(_item("folder", None), journey_id=None)]
    world.watch.tick(_T0)
    assert world.push.sent == []

    world.watch.tick(_T0 + SETTLE_S)

    assert world.said_to(_ASKER) == [("acquisition.to_handle", {"title": "Title folder"}, "/acquisition?tab=todo")]


def test_a_list_that_cannot_be_read_stops_nothing(store: AppStore, tmp_path: Path) -> None:
    """The tick never raises into the supervisor's loop."""

    def broken() -> Sequence[WaitingItem]:
        """Fail as an unreadable store does."""
        raise RuntimeError("unreadable")

    read: Callable[[], Sequence[WaitingItem]] = broken
    accounts, switches = AppStoreAccounts(store), AppStoreSwitches(store)
    relay = PushRelay(accounts, switches, _Push(), defer=lambda send: send())
    watch = ToHandleWatch(
        read, relay, accounts=accounts, switches=switches, memory=PushMemory(tmp_path / "app.pushed.json")
    )

    watch.tick(_T0)

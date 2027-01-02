"""``PushRelay``: a medium the dispatch files in the library pushes ``acquisition.arrived`` (row 820).

The titles, paths and provider ids below are invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.arrivals import PlexWord
from personalscraper.app.notifications.askers import BetterCopy
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.notifications.push_memory import PushMemory
from personalscraper.app.store.store import AppStore
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from tests.conftest import LoggedEvents
from tests.fixtures.event_samples import EVENT_SAMPLE_FACTORIES

_FOLLOWER = "account-follower"
_STRANGER = "account-stranger"
_NEIGHBOUR = "account-neighbour"
_ADMIN = "account-admin"
_ARRIVED = "acquisition.arrived"
_RUN = "run-one"

_FILM = "The Varenne Mists (2019)"
_SHOW = "The Forgotten Lighthouse (2021)"
#: What a push says of them: the year is the folder's, not the title's.
_FILM_SAID = "The Varenne Mists"
_SHOW_SAID = "The Forgotten Lighthouse"
_DISK = Path("/Volumes/DiskA")


class _Push:
    """Records each fan-out; every send is taken by one device."""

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


def _account(account_id: str, role_id: str) -> Account:
    """A French account on one role.

    Args:
        account_id: Its key.
        role_id: Its role.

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
        language=Language.FR,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db`` with an account that follows acquisitions and one that only sees the trackers.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    app_store.roles.insert_role(
        Role(
            id=RoleId("role-follower"),
            name="follower",
            kind=RoleKind.ORDINARY,
            rights=frozenset({Right.LIBRARY_READ, Right.ACQUISITION_FOLLOW}),
        ),
        now=1.0,
    )
    app_store.roles.insert_role(
        Role(
            id=RoleId("role-stranger"), name="stranger", kind=RoleKind.ORDINARY, rights=frozenset({Right.TRACKERS_VIEW})
        ),
        now=1.0,
    )
    app_store.accounts.insert_account(_account(_FOLLOWER, "role-follower"))
    app_store.accounts.insert_account(_account(_STRANGER, "role-stranger"))
    app_store.accounts.insert_account(_account(_NEIGHBOUR, "role-follower"))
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


def _asked_by_the_follower(ref: MediaRef | None, kind: str | None) -> list[str]:
    """Every medium of this file was asked for by :data:`_FOLLOWER`; one with no id by nobody.

    Args:
        ref: The medium.
        kind: Its kind.

    Returns:
        The accounts that asked.
    """
    return [] if ref is None else [_FOLLOWER]


def _relay(store: AppStore, push: _Push, memory: PushMemory | None = None) -> PushRelay:
    """A relay over the store, its sends run at once.

    Args:
        store: The store.
        push: The fake channel.
        memory: The shared push memory, if any.

    Returns:
        The relay, not yet subscribed.
    """
    return PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        defer=lambda send: send(),
        memory=memory,
        plex_word=lambda _journey, _episodes: PlexWord.SHOWN,
        asked_by=_asked_by_the_follower,
    )


@pytest.fixture
def bus(store: AppStore, push: _Push) -> EventBus:
    """A bus with the relay listening.

    Args:
        store: The store.
        push: The fake channel.

    Returns:
        The bus.
    """
    event_bus = EventBus()
    _relay(store, push).subscribe(event_bus)
    return event_bus


def _film(**changes: object) -> ItemDispatched:
    """A film the dispatch filed new in the library, in run :data:`_RUN`.

    Args:
        **changes: Fields to change.

    Returns:
        The event.
    """
    event = ItemDispatched(
        source="dispatch.movie",
        item=_FILM,
        target_disk=_DISK,
        category_id="movies",
        action="moved",
        target_path=_DISK / "Films" / _FILM,
        media_ref=MediaRef(tmdb_id=900001),
        correlation_id=_RUN,
    )
    return replace(event, **changes)  # type: ignore[arg-type]


def _show(**changes: object) -> ItemDispatched:
    """A show the dispatch merged into its folder with new episodes, in run :data:`_RUN`.

    Args:
        **changes: Fields to change.

    Returns:
        The event.
    """
    event = ItemDispatched(
        source="dispatch.tv",
        item=_SHOW,
        target_disk=_DISK,
        category_id="tv_shows",
        action="merged",
        target_path=_DISK / "Series" / _SHOW,
        media_ref=MediaRef(tvdb_id=800001),
        correlation_id=_RUN,
    )
    return replace(event, **changes)  # type: ignore[arg-type]


def _arrivals(push: _Push) -> list[tuple[str, PushMessage]]:
    """The ``acquisition.arrived`` pushes sent.

    Args:
        push: The fake channel.

    Returns:
        Each ``(account, message)``.
    """
    return [(account, message) for account, message in push.sent if message.code.startswith(_ARRIVED)]


# --- a. a filed film pushes once, named ---------------------------------------------------------


def test_a_film_filed_by_the_dispatch_pushes_its_arrival_to_the_follower(bus: EventBus, push: _Push) -> None:
    """A film filed new: one ``acquisition.arrived`` push, its title the filed folder's, the tap on its sheet."""
    bus.emit(_film())

    assert len(_arrivals(push)) == 1
    account, message = _arrivals(push)[0]
    assert account == _FOLLOWER
    assert message.params == {"title": _FILM_SAID}
    assert message.link == "/media/tmdb/900001?kind=movie"
    assert message.tag == f"{_ARRIVED}:movie:tmdb:900001"
    assert message.language == "fr"


def _reads_everyone(store: AppStore) -> None:
    """Add :data:`_ADMIN`, an account that reads every acquisition.

    Args:
        store: The store.
    """
    rights = frozenset({Right.LIBRARY_READ, Right.ACQUISITION_FOLLOW, Right.ACQUISITION_SEE_OTHERS})
    store.roles.insert_role(
        Role(id=RoleId("role-reads-all"), name="reads all", kind=RoleKind.ORDINARY, rights=rights), now=1.0
    )
    store.accounts.insert_account(_account(_ADMIN, "role-reads-all"))


def test_an_arrival_is_told_to_who_asked_for_it_and_to_who_reads_everyone(
    bus: EventBus, push: _Push, store: AppStore
) -> None:
    """A neighbour that follows other titles is not told what the follower asked for; the Admin is."""
    _reads_everyone(store)

    bus.emit(_film())

    assert sorted(account for account, _ in _arrivals(push)) == [_ADMIN, _FOLLOWER]


def test_a_medium_nobody_asked_for_is_told_to_who_reads_everyone_alone(
    bus: EventBus, push: _Push, store: AppStore
) -> None:
    """With no NFO id nobody's ask is found; the tap opens the library, the title is still the folder's."""
    _reads_everyone(store)
    bus.emit(_film(media_ref=None))

    [(account, message)] = _arrivals(push)
    assert account == _ADMIN
    assert message.params == {"title": _FILM_SAID}
    assert message.link == "/media"


# --- b. a show pushes once per run --------------------------------------------------------------


def test_a_show_filed_twice_in_one_run_pushes_once(bus: EventBus, push: _Push) -> None:
    """Two filings of the same show in one run (two staged packs): ONE push naming the show."""
    bus.emit(_show(action="moved"))
    bus.emit(_show())

    [(_, message)] = _arrivals(push)
    assert message.params == {"title": _SHOW_SAID}
    assert message.link == "/media/tvdb/800001?kind=show"


def test_the_same_show_in_another_run_pushes_again(bus: EventBus, push: _Push) -> None:
    """A later run that brings new episodes of the show is a new arrival."""
    bus.emit(_show())
    bus.emit(_show(correlation_id="run-two"))

    assert len(_arrivals(push)) == 2


def test_two_shows_in_one_run_push_once_each(bus: EventBus, push: _Push) -> None:
    """The run bounds one show's pushes, never another's."""
    bus.emit(_show())
    bus.emit(_show(item="The Night Watchers (2017)", target_path=None, media_ref=MediaRef(tvdb_id=800002)))

    assert [message.params["title"] for _, message in _arrivals(push)] == [_SHOW_SAID, "The Night Watchers"]


@pytest.mark.parametrize(
    ("episodes", "code", "said"),
    [
        (((2, 3),), "acquisition.arrived.episode", {"episode": "S02E03"}),
        (((2, 3), (2, 4), (2, 5), (2, 6)), "acquisition.arrived.episodes", {"first": "S02E03", "last": "E06"}),
        # A hole, or two seasons, is no range: « S01E10 à E02 » would say what did not come.
        (((2, 3), (2, 5)), "acquisition.arrived.episode_count", {"count": 2}),
        (((1, 10), (2, 1), (2, 2)), "acquisition.arrived.episode_count", {"count": 3}),
    ],
)
def test_a_show_s_arrival_names_the_episodes_the_filing_brought(
    bus: EventBus, push: _Push, episodes: tuple[tuple[int, int], ...], code: str, said: dict[str, object]
) -> None:
    """« Bad Monkey (2024) est disponible » rang each week, saying neither which episode nor how many."""
    bus.emit(_show(episodes=episodes))

    [(_, message)] = _arrivals(push)
    assert (message.code, message.params) == (code, {"title": _SHOW_SAID, **said})


def test_two_episodes_filed_apart_the_same_night_are_two_pushes_on_the_screen(bus: EventBus, push: _Push) -> None:
    """Each says its own, and the second does not take the place of the first; the same one twice is said once."""
    bus.emit(_show(episodes=((2, 3),)))
    bus.emit(_show(episodes=((2, 4),)))
    bus.emit(_show(episodes=((2, 4),)))

    messages = [message for _, message in _arrivals(push)]
    assert [message.params["episode"] for message in messages] == ["S02E03", "S02E04"]
    assert len({message.tag for message in messages}) == 2


def test_an_arrival_says_the_title_the_library_shows(store: AppStore, push: _Push) -> None:
    """The library's title, asked by the medium's ids and kind; the folder's is what it falls back on."""
    asked: list[tuple[object, ...]] = []

    def shown(ref: MediaRef | None, kind: str | None, fallback: str) -> str:
        asked.append((ref, kind, fallback))
        return "Le Phare oublié"

    event_bus = EventBus()
    PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        defer=lambda send: send(),
        plex_word=lambda _journey, _episodes: PlexWord.SHOWN,
        asked_by=_asked_by_the_follower,
        shown_title=shown,
    ).subscribe(event_bus)
    event_bus.emit(_show(episodes=((2, 3),)))

    [(_, message)] = _arrivals(push)
    assert message.params["title"] == "Le Phare oublié"
    assert asked == [(MediaRef(tvdb_id=800001), "show", _SHOW_SAID)]


def test_a_title_no_folder_can_spell_is_read_on_its_sheet(bus: EventBus, push: _Push, tmp_path: Path) -> None:
    """A medium the index does not hold yet: its own NFO says the colon the folder's name lost."""
    folder = tmp_path / "The Forgotten Lighthouse Origins (2021)"
    folder.mkdir()
    (folder / "tvshow.nfo").write_text(
        "<tvshow><title>The Forgotten Lighthouse: Origins</title>"
        '<uniqueid type="tvdb" default="true">800001</uniqueid></tvshow>'
    )
    bus.emit(_show(target_path=folder, episodes=((1, 1),)))

    [(_, message)] = _arrivals(push)
    assert message.params["title"] == "The Forgotten Lighthouse: Origins"


# --- c. nothing new, nothing pushed -------------------------------------------------------------


def test_a_film_replacing_its_own_filed_copy_pushes_nothing(bus: EventBus, push: _Push) -> None:
    """An upgrade: the film was already available, its arrival says nothing new."""
    bus.emit(_film(action="replaced", adds_media=False))

    assert _arrivals(push) == []


@pytest.mark.parametrize(
    ("quality", "code", "params"),
    [
        ("2160p", "acquisition.arrived.better_quality", {"title": _FILM_SAID, "quality": "2160p"}),
        (None, "acquisition.arrived.better", {"title": _FILM_SAID}),
    ],
)
def test_the_better_copy_asked_for_is_told_once_to_who_asked(
    store: AppStore, push: _Push, quality: str | None, code: str, params: dict[str, str]
) -> None:
    """The operator, 2026-12-31: the asker alone, not who follows the film nor who reads every acquisition."""
    store.roles.insert_role(
        Role(
            id=RoleId("role-reader"),
            name="reader",
            kind=RoleKind.ORDINARY,
            rights=frozenset({Right.LIBRARY_READ, Right.ACQUISITION_FOLLOW, Right.ACQUISITION_SEE_OTHERS}),
        ),
        now=1.0,
    )
    store.accounts.insert_account(_account(_ADMIN, "role-reader"))
    relay = PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        defer=lambda send: send(),
        plex_word=lambda _journey, _episodes: PlexWord.SHOWN,
        asked_by=_asked_by_the_follower,
        better_copy_of=lambda ref, folder: BetterCopy(frozenset({_NEIGHBOUR}), quality),
    )
    bus = EventBus()
    relay.subscribe(bus)

    bus.emit(_film(action="replaced", adds_media=False))
    bus.emit(_film(action="replaced", adds_media=False))

    [(account, message)] = push.sent
    assert (account, message.code, message.params) == (_NEIGHBOUR, code, params)


def test_a_merge_that_brings_no_new_episode_pushes_nothing(
    bus: EventBus, push: _Push, logged_events: LoggedEvents
) -> None:
    """A show re-filed with only episodes already in place: no arrival, and the relay says why."""
    with logged_events() as logs:
        bus.emit(_show(adds_media=False))

    assert _arrivals(push) == []
    held = [entry for entry in logs if entry["event"] == "push_relay.arrival_held"]
    assert [entry["reason"] for entry in held] == ["nothing_new"]


def test_no_other_event_of_the_catalogue_pushes_an_arrival(store: AppStore, push: _Push) -> None:
    """A scan, a re-scrape, a restore, a backfill, a detected or acquired film: only the filing is an arrival."""
    store.roles.insert_role(
        Role(id=RoleId("role-all"), name="all", kind=RoleKind.ORDINARY, rights=frozenset(Right)), now=1.0
    )
    store.accounts.insert_account(_account("account-all", "role-all"))
    event_bus = EventBus()
    _relay(store, push).subscribe(event_bus)

    for event_type, factory in EVENT_SAMPLE_FACTORIES.items():
        if event_type is not ItemDispatched:
            event_bus.emit(factory())

    assert _arrivals(push) == []


# --- d. the switch and the right ----------------------------------------------------------------


def test_the_switch_off_silences_the_arrival(
    bus: EventBus, push: _Push, store: AppStore, logged_events: LoggedEvents
) -> None:
    """The follower switched ``acquisition.arrived`` off: nobody is pushed, and the relay says so."""
    store.preferences.set_enabled(_FOLLOWER, _ARRIVED, enabled=False, now=1.0)

    with logged_events() as logs:
        bus.emit(_film())

    assert push.sent == []
    assert [entry["code"] for entry in logs if entry["event"] == "push_relay.no_recipient"] == [_ARRIVED]


def test_an_account_without_the_right_hears_no_arrival(bus: EventBus, push: _Push) -> None:
    """The account that only sees the trackers is never pushed an arrival."""
    bus.emit(_film())

    assert _STRANGER not in [account for account, _ in push.sent]


# --- e. the shared memory -----------------------------------------------------------------------


def test_two_processes_hearing_the_same_filing_push_once(
    store: AppStore, push: _Push, tmp_path: Path, logged_events: LoggedEvents
) -> None:
    """Two relays on two buses sharing the environment's memory: the second holds the arrival back."""
    memory_path = tmp_path / "app.pushed.json"
    first, second = EventBus(), EventBus()
    _relay(store, push, PushMemory(memory_path)).subscribe(first)
    _relay(store, push, PushMemory(memory_path)).subscribe(second)

    event = _show()
    first.emit(event)
    with logged_events() as logs:
        second.emit(event)

    assert len(_arrivals(push)) == 1
    held = [entry for entry in logs if entry["event"] == "push_relay.arrival_held"]
    assert [entry["reason"] for entry in held] == ["already_pushed"]


def test_an_arrival_no_device_took_is_asked_again(store: AppStore, tmp_path: Path) -> None:
    """Nobody's device took the push: the memory keeps nothing, the next filing of the run asks again."""

    class _NoDevice(_Push):
        def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
            """Record and deliver to no device.

            Args:
                account_id: The account.
                message: The message.

            Returns:
                Nothing delivered.
            """
            self.sent.append((account_id, message))
            return DispatchReport()

    channel = _NoDevice()
    event_bus = EventBus()
    _relay(store, channel, PushMemory(tmp_path / "app.pushed.json")).subscribe(event_bus)

    event_bus.emit(_show())
    event_bus.emit(_show())

    assert len(_arrivals(channel)) == 2


def test_an_arrival_whose_process_died_as_it_was_sent_does_not_ring_twice(
    store: AppStore, push: _Push, tmp_path: Path
) -> None:
    """The next process says it again, for the push may not have left: marked so, the device rings once."""

    class _Killed(BaseException):
        """The process ends, once the push has left."""

    class _Dying(_Push):
        def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
            """Record the push, then end the process.

            Args:
                account_id: The account.
                message: The message.

            Raises:
                _Killed: Always.
            """
            push.sent.append((account_id, message))
            raise _Killed

    memory_path = tmp_path / "app.pushed.json"
    dying = _relay(store, _Dying(), PushMemory(memory_path))
    with pytest.raises(_Killed):
        dying.on_item_dispatched(_show())
    for _ in range(2):
        _relay(store, push, PushMemory(memory_path)).on_item_dispatched(_show())

    said = [message for _, message in _arrivals(push)]
    assert [message.webpush_data().get("resent") for message in said] == [None, "true"]
    assert len({message.tag for message in said}) == 1

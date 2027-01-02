"""A filing's arrival, end to end: the dispatch's ``ItemDispatched`` heard by the push relay (row 820).

The dispatch says whether a filing put in the library media that was not there before
(``ItemDispatched.adds_media``): a new film or show, or a merge bringing an episode the show did not hold. The relay
pushes ``acquisition.arrived`` for those alone. The titles below are invented.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.arrivals import PlexWord
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.store.store import AppStore
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.dispatch._item import _dispatch_item
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from tests.dispatch.test_dispatch_item import (  # noqa: F401 — fixtures
    _GB,
    _FakeTransfer,
    _make_media_dir,
    _patch_disk_usage,
    _rsync_available,
    _seed_existing_movie,
    _seed_index,
    _spec,
    char_config,
    char_db_path,
    char_disks,
)

_FILM = "The Varenne Mists (2019)"
_SHOW = "The Forgotten Lighthouse (2021)"
_FOLLOWER = "account-follower"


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


@pytest.fixture()
def app_store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db`` holding one account that follows acquisitions.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    store = AppStore(tmp_path / "relay-app.db")
    store.roles.insert_role(
        Role(
            id=RoleId("role-follower"),
            name="follower",
            kind=RoleKind.ORDINARY,
            rights=frozenset({Right.ACQUISITION_FOLLOW}),
        ),
        now=1.0,
    )
    store.accounts.insert_account(
        Account(
            id=_FOLLOWER,
            name=_FOLLOWER,
            email=f"{_FOLLOWER}@example.org",
            avatar="",
            role_id="role-follower",
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.FR,
        )
    )
    try:
        yield store
    finally:
        store.close()


class _Filing:
    """A dispatcher over the fake disks whose bus records every event and carries the push relay."""

    def __init__(self, config: Config, db_path: Path, store: AppStore) -> None:
        """Build the bus, the relay on it, and the dispatcher.

        Args:
            config: The dispatch-wired configuration.
            db_path: The index.
            store: The relay's ``app.db``.
        """
        self.push = _Push()
        self.events: list[Event] = []
        bus = EventBus()
        bus.subscribe(Event, self.events.append)
        PushRelay(
            AppStoreAccounts(store),
            AppStoreSwitches(store),
            self.push,
            defer=lambda send: send(),
            plex_word=lambda _journey, _episodes: PlexWord.SHOWN,
            asked_by=lambda ref, kind: (_FOLLOWER,),
        ).subscribe(bus)
        self.index = MediaIndex(db_path, event_bus=EventBus())
        self.dispatcher = Dispatcher(config, Settings(), self.index, event_bus=bus)

    def dispatched(self) -> list[ItemDispatched]:
        """The filings the bus carried.

        Returns:
            Each ``ItemDispatched``.
        """
        return [event for event in self.events if isinstance(event, ItemDispatched)]

    def arrivals(self) -> list[PushMessage]:
        """The ``acquisition.arrived`` pushes sent.

        Returns:
            Each message.
        """
        return [message for _, message in self.push.sent if message.code.startswith("acquisition.arrived")]


def _existing_show(config: Config, db_path: Path, disk: Path, files: dict[str, bytes]) -> Path:
    """Create and index the show already in the library.

    Args:
        config: The dispatch-wired configuration.
        db_path: The index.
        disk: The disk it lives on (``disk1``).
        files: Its files.

    Returns:
        Its folder.
    """
    existing = _make_media_dir(disk / config.category(CID.TV_SHOWS).folder_name, _SHOW, files)
    _seed_index(
        db_path, IndexEntry(name=_SHOW, disk="disk1", category=CID.TV_SHOWS, path=str(existing), media_type="tvshow")
    )
    return existing


def _without_run_fields(event: ItemDispatched) -> dict[str, Any]:
    """An event's fields but those every event draws anew and the field row 820 added.

    Args:
        event: The event.

    Returns:
        Its fields, without ``timestamp``, ``event_id``, ``correlation_id`` and ``adds_media``.
    """
    fields = asdict(event)
    for name in ("timestamp", "event_id", "correlation_id", "adds_media"):
        fields.pop(name, None)
    return fields


def test_a_new_film_filed_pushes_its_arrival(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_store: AppStore,
    _rsync_available: None,
) -> None:
    """A film filed new: the event says it adds media, its other fields as before, one push names the film."""
    _patch_disk_usage(monkeypatch, {str(disk): (500 - i) * _GB for i, disk in enumerate(char_disks)})
    source = _make_media_dir(tmp_path / "staging_src", _FILM, {"film.mkv": b"\x00" * 4096})
    filing = _Filing(char_config, char_db_path, app_store)
    monkeypatch.setattr(filing.dispatcher, "_move_new", lambda src, dst, capability=None, leave=frozenset(): True)
    try:
        result = _dispatch_item(
            filing.dispatcher,
            source,
            CID.MOVIES,
            _spec(transfer_fn=_FakeTransfer(success=True, destroyed=False), bus_source="dispatch.movie"),
        )
    finally:
        filing.index.close()

    assert result.action == "moved"
    [event] = filing.dispatched()
    assert event.adds_media is True
    # Every field the event carried before row 820, byte for byte.
    assert _without_run_fields(event) == {
        "source": "dispatch.movie",
        "schema_version": 1,
        "item": _FILM,
        "target_disk": char_disks[0],
        "category_id": CID.MOVIES,
        "action": "moved",
        "target_path": char_disks[0] / char_config.category(CID.MOVIES).folder_name / _FILM,
        "media_ref": None,
        # A film has none.
        "episodes": (),
    }
    [message] = filing.arrivals()
    assert message.params == {"title": _FILM.removesuffix(" (2019)")}


def test_a_film_replacing_its_filed_copy_pushes_nothing(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    app_store: AppStore,
    _rsync_available: None,
) -> None:
    """An upgrade replaces the film in place: the event says it adds nothing, no arrival is pushed."""
    _seed_existing_movie(char_config, char_db_path, char_disks, _FILM)
    source = _make_media_dir(tmp_path / "staging_src", _FILM, {"film.mkv": b"y" * 4096})
    filing = _Filing(char_config, char_db_path, app_store)
    try:
        result = _dispatch_item(
            filing.dispatcher,
            source,
            CID.MOVIES,
            _spec(transfer_fn=_FakeTransfer(success=True, destroyed=True), bus_source="dispatch.movie"),
        )
    finally:
        filing.index.close()

    assert result.action == "replaced"
    [event] = filing.dispatched()
    assert event.adds_media is False
    assert filing.arrivals() == []


def test_a_season_of_ten_episodes_merged_pushes_once(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    app_store: AppStore,
    _rsync_available: None,
) -> None:
    """A season pack of ten episodes merged into the show: ONE push, naming the show."""
    _existing_show(char_config, char_db_path, char_disks[0], {"Saison 01/Lighthouse S01E01.mkv": b"x" * 16})
    pack = {f"Saison 02/Lighthouse S02E{n:02d}.mkv": b"y" * 64 for n in range(1, 11)}
    source = _make_media_dir(tmp_path / "staging_src", _SHOW, pack)
    transfer = _FakeTransfer(success=True, destroyed=False)
    filing = _Filing(char_config, char_db_path, app_store)
    try:
        result = _dispatch_item(
            filing.dispatcher,
            source,
            CID.TV_SHOWS,
            _spec(existing_action="merged", media_type="tvshow", transfer_fn=transfer, bus_source="dispatch.tv"),
        )
    finally:
        filing.index.close()

    assert result.action == "merged"
    assert len(transfer.calls) == 1
    [event] = filing.dispatched()
    assert event.adds_media is True
    [message] = filing.arrivals()
    # Those the filing itself put there, read before the copy: never the episode that was in place.
    assert event.episodes == tuple((2, number) for number in range(1, 11))
    assert message.code == "acquisition.arrived.episodes"
    assert message.params == {"title": _SHOW.removesuffix(" (2021)"), "first": "S02E01", "last": "E10"}


def test_a_filing_says_the_one_episode_the_library_did_not_hold(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    app_store: AppStore,
    _rsync_available: None,
) -> None:
    """A folder staged with an episode in place and a new one: the push names the new one alone."""
    _existing_show(char_config, char_db_path, char_disks[0], {"Saison 01/Lighthouse S01E01.mkv": b"x" * 16})
    staged = {f"Saison 01/Lighthouse S01E0{n}.mkv": b"y" * 64 for n in (1, 2)}
    source = _make_media_dir(tmp_path / "staging_src", _SHOW, staged)
    filing = _Filing(char_config, char_db_path, app_store)
    transfer = _FakeTransfer(success=True, destroyed=False)
    try:
        _dispatch_item(
            filing.dispatcher,
            source,
            CID.TV_SHOWS,
            _spec(existing_action="merged", media_type="tvshow", transfer_fn=transfer, bus_source="dispatch.tv"),
        )
    finally:
        filing.index.close()

    assert [event.episodes for event in filing.dispatched()] == [((1, 2),)]
    [message] = filing.arrivals()
    assert (message.code, message.params["episode"]) == ("acquisition.arrived.episode", "S01E02")


def test_a_show_new_to_the_library_says_its_every_episode(
    char_config: Config, char_db_path: Path, tmp_path: Path, app_store: AppStore, _rsync_available: None
) -> None:
    """Nothing in place: what was staged is what arrives."""
    staged = {f"Saison 01/Lighthouse S01E0{n}.mkv": b"y" * 64 for n in (1, 2, 4)}
    source = _make_media_dir(tmp_path / "staging_src", _SHOW, staged)
    filing = _Filing(char_config, char_db_path, app_store)
    transfer = _FakeTransfer(success=True, destroyed=False)
    try:
        _dispatch_item(
            filing.dispatcher,
            source,
            CID.TV_SHOWS,
            _spec(existing_action="merged", media_type="tvshow", transfer_fn=transfer, bus_source="dispatch.tv"),
        )
    finally:
        filing.index.close()

    [message] = filing.arrivals()
    assert (message.code, message.params["count"]) == ("acquisition.arrived.episode_count", 3)


def test_a_merge_of_episodes_already_in_place_pushes_nothing(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    app_store: AppStore,
    _rsync_available: None,
) -> None:
    """A show re-filed with the episode it already holds (a re-dispatch, an upgrade): no arrival."""
    _existing_show(char_config, char_db_path, char_disks[0], {"Saison 01/Lighthouse S01E01.mkv": b"x" * 16})
    source = _make_media_dir(tmp_path / "staging_src", _SHOW, {"Saison 01/Lighthouse S01E01 1080p.mkv": b"y" * 64})
    filing = _Filing(char_config, char_db_path, app_store)
    try:
        result = _dispatch_item(
            filing.dispatcher,
            source,
            CID.TV_SHOWS,
            _spec(
                existing_action="merged",
                media_type="tvshow",
                transfer_fn=_FakeTransfer(success=True, destroyed=True),
                bus_source="dispatch.tv",
            ),
        )
    finally:
        filing.index.close()

    assert result.action == "merged"
    [event] = filing.dispatched()
    assert event.adds_media is False
    assert filing.arrivals() == []

"""What the listener writes of what plays, against a Plex server of the test's own."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

import pytest

from personalscraper.api.plex_playback import PlexPlayback
from personalscraper.app.playback.events import PlaybackChanged, RemoteMoved, ViewingRecorded
from personalscraper.app.playback.history import PlaybackHistory, PlexHome
from personalscraper.app.playback.listener import PlaybackListener
from personalscraper.app.playback.model import ViewingQuery
from personalscraper.app.store.store import AppStore
from personalscraper.core.event_bus import Event, EventBus
from tests._doubles.plex_server import FakePlex


def _playing(rating_key: str = "901", at: int = 0, state: str = "playing") -> dict[str, Any]:
    """One session of the server."""
    return {
        "sessionKey": "4",
        "ratingKey": rating_key,
        "type": "episode",
        "title": "The second",
        "grandparentTitle": "A show",
        "grandparentRatingKey": "900",
        "parentIndex": 1,
        "index": 2,
        "viewOffset": at,
        "duration": 1_000_000,
        "User": {"id": "7", "title": "someone"},
        "Player": {
            "machineIdentifier": "tv-1",
            "title": "Living room",
            "platform": "tvOS",
            "state": state,
            "local": True,
        },
        "Session": {"id": "abc"},
    }


@pytest.fixture
def server(plex: FakePlex) -> FakePlex:
    """A server playing nothing yet."""
    plex.json("/status/sessions", {})
    plex.json("/:/prefs", {"Setting": [{"id": "LibraryVideoPlayedThreshold", "value": 85}]})
    plex.json("/accounts", {"Account": [{"id": 7, "name": "someone"}]})
    plex.json("/devices", {"Device": []})
    plex.json("/status/sessions/history/all", {"totalSize": 0})
    for key in ("901", "902"):
        plex.json(
            f"/library/metadata/{key}", {"Metadata": [{"ratingKey": key, "Media": [{"videoResolution": "1080"}]}]}
        )
    plex.json(
        "/library/metadata/900", {"Metadata": [{"ratingKey": "900", "Guid": [{"id": "tvdb://77"}, {"id": "tmdb://5"}]}]}
    )
    return plex


def _listener(store: AppStore, server: FakePlex, told: list[Event], **kwargs: Any) -> PlaybackListener:
    """The listener under test."""
    bus = EventBus()
    bus.subscribe(PlaybackChanged, told.append)
    bus.subscribe(RemoteMoved, told.append)
    bus.subscribe(ViewingRecorded, told.append)
    client = PlexPlayback(server.url, "t")
    history = PlaybackHistory(store, client, home=lambda: PlexHome(1000, frozenset()))
    return PlaybackListener(store, client, history, bus, **kwargs)


def _viewings(store: AppStore) -> list[Any]:
    """Every viewing."""
    people = frozenset(one.id for one in store.playback.people())
    return store.playback.page(ViewingQuery(people=people))[1]


def test_a_playback_is_recorded_from_its_start_to_its_end(store: AppStore, server: FakePlex) -> None:
    """Opened with its medium and device, shown while it plays, closed when it goes."""
    told: list[Event] = []
    listener = _listener(store, server, told)
    listener.start_state()

    server.json("/status/sessions", {"Metadata": [_playing()]})
    assert listener.read(1000.0) is True
    [row] = store.playback.now()
    assert (row.viewing.provider, row.viewing.provider_id, row.viewing.resolution_from) == ("tvdb", "77", "1080")
    # Every id of the item is kept, so that a medium asked by any of them finds the viewing.
    assert store.playback.item_ids(row.viewing.show_key or row.viewing.rating_key) == {"tvdb": "77", "tmdb": "5"}
    assert (row.session_id, row.state, row.viewing.ended_at, row.viewing.at_home) == ("abc", "playing", None, True)
    server.json("/status/sessions", {"Metadata": [_playing(at=20_000)]})
    listener.read(1020.0)
    assert store.playback.now()[0].position_ms == 20_000
    assert store.playback.now()[0].play_id == row.play_id

    server.json("/status/sessions", {})
    assert listener.read(1030.0) is False

    assert store.playback.now() == []
    [done] = _viewings(store)
    assert (done.ended_at, done.watched_s, done.last_position_s, done.finished) == (1020.0, 20, 20, False)
    # Each move is said twice: to who sees what plays, and to who commands, who is not told of playbacks.
    assert [type(one) for one in told] == [PlaybackChanged, RemoteMoved, PlaybackChanged, RemoteMoved, ViewingRecorded]
    assert float(store.settings.setting("playback.heard_at") or 0) == 1030.0
    # Each item's ids are asked once.
    assert len(server.asked("/library/metadata/901")) == 1


def test_the_same_item_taken_up_again_within_a_day_continues_its_viewing(store: AppStore, server: FakePlex) -> None:
    """One evening's watching in two sittings is one viewing."""
    listener = _listener(store, server, [])
    listener.start_state()
    server.json("/status/sessions", {"Metadata": [_playing()]})
    listener.read(1000.0)
    listener.read(1020.0)
    server.json("/status/sessions", {})
    listener.read(1030.0)

    server.json("/status/sessions", {"Metadata": [_playing(at=20_000)]})
    listener.read(5000.0)
    listener.read(5010.0)
    server.json("/status/sessions", {})
    listener.read(5020.0)

    [one] = _viewings(store)
    assert (one.started_at, one.ended_at, one.watched_s) == (1000.0, 5010.0, 30)


def test_what_a_stopped_listener_left_open_is_closed_at_its_last_save(store: AppStore, server: FakePlex) -> None:
    """A crash loses one minute at most."""
    server.json("/status/sessions", {"Metadata": [_playing()]})
    first = _listener(store, server, [])
    first.start_state()
    first.read(1000.0)
    first.read(1090.0)

    _listener(store, server, []).start_state()

    assert store.playback.now() == []
    assert [one.ended_at for one in _viewings(store)] == [1090.0]


def test_a_server_that_does_not_answer_is_said_away_and_closes_nothing(store: AppStore, server: FakePlex) -> None:
    """What plays is unknown, not over."""
    listener = _listener(store, server, [])
    listener.start_state()
    server.json("/status/sessions", {"Metadata": [_playing()]})
    listener.read(1000.0)
    server.forget("/status/sessions")

    listener.read(1030.0)

    assert store.settings.setting("playback.plex") == "away"
    assert len(store.playback.now()) == 1


def test_the_thread_reads_at_start_and_at_each_notification_and_stops(store: AppStore, server: FakePlex) -> None:
    """Nothing but reads reaches the server."""
    server.json("/status/sessions", {"Metadata": [_playing()]})
    server.raw("/:/eventsource/notifications", b"event: playing\ndata: {}\n\n", content_type="text/event-stream")
    listener = _listener(store, server, [])

    listener.start()
    try:
        deadline = time.monotonic() + 10
        while len(server.asked("/status/sessions")) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        listener.stop()

    assert len(server.asked("/status/sessions")) >= 2
    assert server.asked("/status/sessions/history/all")
    assert {one.method for one in server.requests} == {"GET"}
    assert len(store.playback.now()) == 1


def _failing_once(monkeypatch: pytest.MonkeyPatch, owner: object, name: str) -> None:
    """Make one method raise at its next call, and work again after."""
    real = getattr(owner, name)
    left = [1]

    def once(*args: Any, **kwargs: Any) -> Any:
        if left:
            left.pop()
            raise sqlite3.OperationalError("disk I/O error")
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, once)


def test_a_write_that_fails_leaves_the_next_reading_as_if_it_had_not_been(
    store: AppStore, server: FakePlex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What was rolled back is forgotten too, else every later reading points at a row that is not there."""
    listener = _listener(store, server, [])
    listener.start_state()
    server.json("/status/sessions", {"Metadata": [_playing()]})
    _failing_once(monkeypatch, store.playback, "put_now")

    with pytest.raises(sqlite3.OperationalError):
        listener.read(1000.0)
    listener.read(1010.0)
    listener.read(1020.0)

    [row] = store.playback.now()
    assert [one.id for one in _viewings(store)] == [row.viewing.id]


def test_a_playback_that_ended_during_a_failed_write_ends_at_the_next(
    store: AppStore, server: FakePlex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The end is not lost with the transaction: nothing stays « en cours » until a restart."""
    told: list[Event] = []
    listener = _listener(store, server, told)
    listener.start_state()
    server.json("/status/sessions", {"Metadata": [_playing()]})
    listener.read(1000.0)
    listener.read(1010.0)
    server.json("/status/sessions", {})
    _failing_once(monkeypatch, store, "immediate")

    with pytest.raises(sqlite3.OperationalError):
        listener.read(1020.0)
    assert listener.read(1030.0) is False

    assert store.playback.now() == []
    [done] = _viewings(store)
    assert done.ended_at == 1010.0
    assert type(told[-1]) is ViewingRecorded

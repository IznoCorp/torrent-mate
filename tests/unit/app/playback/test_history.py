"""Plex's history into ``app.db``: never twice the same viewing, and who and what each row is about."""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.api.plex_playback import PlexPlayback
from personalscraper.app.playback.history import OWNER_SHOWS_SETTING, PlaybackHistory, PlexHome
from personalscraper.app.playback.model import Circle, ViewingQuery
from personalscraper.app.store.store import AppStore
from tests._doubles.plex_server import FakePlex

_NOW = 2_000_000.0


def _row(key: int, at: int, **changed: Any) -> dict[str, Any]:
    """One row of Plex's history."""
    return {
        "historyKey": f"/status/sessions/history/{key}",
        "ratingKey": "901",
        "type": "episode",
        "title": "The second",
        "grandparentTitle": "A show",
        "grandparentKey": "/library/metadata/900",
        "parentIndex": 1,
        "index": 2,
        "viewedAt": at,
        "accountID": 7,
        "deviceID": 3,
    } | changed


@pytest.fixture
def server(plex: FakePlex) -> FakePlex:
    """A server with two accounts besides its owner, one device and one show."""
    plex.json(
        "/accounts", {"Account": [{"id": 1, "name": "owner"}, {"id": 7, "name": "at home"}, {"id": 8, "name": "f"}]}
    )
    plex.json(
        "/devices", {"Device": [{"id": 3, "name": "Living room", "platform": "tvOS", "clientIdentifier": "tv-1"}]}
    )
    plex.json(
        "/library/metadata/900", {"Metadata": [{"ratingKey": "900", "Guid": [{"id": "tmdb://5"}, {"id": "tvdb://77"}]}]}
    )
    plex.json(
        "/library/metadata/50", {"Metadata": [{"ratingKey": "50", "Guid": [{"id": "tvdb://2"}, {"id": "tmdb://42"}]}]}
    )
    return plex


def _history(store: AppStore, server: FakePlex, **kwargs: Any) -> PlaybackHistory:
    """The history under test, whose Home holds account 7."""
    home = PlexHome(owner_plex_id=1000, members=frozenset({1000, 7}))
    return PlaybackHistory(store, PlexPlayback(server.url, "t"), home=lambda: home, **kwargs)


def _all(store: AppStore) -> list[Any]:
    """Every viewing."""
    people = frozenset(one.id for one in store.playback.people())
    return store.playback.page(ViewingQuery(people=people, limit=100))[1]


def test_the_rows_are_imported_once_with_their_person_device_and_medium(store: AppStore, server: FakePlex) -> None:
    """Twice the same import gives the same rows."""
    film = _row(2, 1_000_100, ratingKey="50", type="movie", title="A film", grandparentTitle=None, grandparentKey=None)
    server.json("/status/sessions/history/all", {"totalSize": 2, "Metadata": [_row(1, 1_000_000), film]})
    history = _history(store, server)

    history.refresh_people(_NOW)
    assert history.catch_up(_NOW) == 2
    assert history.catch_up(_NOW) == 0

    rows = _all(store)
    assert [(one.title, one.provider, one.provider_id, one.source, one.finished) for one in rows] == [
        ("A film", "tmdb", "42", "plex", True),
        ("The second", "tvdb", "77", "plex", True),
    ]
    assert [(one.ended_at, one.started_at) for one in rows] == [(1_000_100.0, None), (1_000_000.0, None)]
    [device] = store.playback.devices()
    assert (device.name, device.machine_id, rows[0].device_id) == ("Living room", "tv-1", device.id)
    asked = server.asked("/status/sessions/history/all")[-1].query
    assert asked["viewedAt>"] == str(1_000_100 - 60)


def test_who_is_who_is_told_by_the_server_and_by_the_home(store: AppStore, server: FakePlex) -> None:
    """The owner, the members of the home, and the others."""
    _history(store, server).refresh_people(_NOW)

    assert [(one.name, one.circle, one.plex_id) for one in store.playback.people()] == [
        ("at home", Circle.HOME, 7),
        ("f", Circle.FRIEND, 8),
        ("owner", Circle.OWNER, 1000),
    ]


def test_a_home_that_cannot_be_read_moves_nobody(store: AppStore, server: FakePlex) -> None:
    """Somebody new is a friend until the Home is read: the circle that shows the least."""
    _history(store, server).refresh_people(_NOW)
    PlaybackHistory(store, PlexPlayback(server.url, "t"), home=lambda: None).refresh_people(_NOW + 1)

    assert [one.circle for one in store.playback.people()] == [Circle.HOME, Circle.FRIEND, Circle.OWNER]


def test_marks_by_hand_are_told_from_watching(store: AppStore, server: FakePlex) -> None:
    """A row less than twenty seconds after the same person's previous one was not watched."""
    rows = [_row(1, 1_000_000), _row(2, 1_000_005, ratingKey="902"), _row(3, 1_005_000, ratingKey="903")]
    server.json("/status/sessions/history/all", {"totalSize": 3, "Metadata": rows})

    _history(store, server).catch_up(_NOW)

    assert [one.marked for one in _all(store)] == [False, True, False]


def test_a_heard_viewing_and_its_row_are_one(store: AppStore, server: FakePlex) -> None:
    """The row gives the heard viewing Plex's key; whichever was read first."""
    person = store.playback.person_of(7, name="at home", now=_NOW)
    heard = store.playback.add_viewing(
        {
            "person_id": person,
            "source": "heard",
            "kind": "episode",
            "rating_key": "901",
            "started_at": 999_000.0,
            "ended_at": 1_000_200.0,
            "finished": True,
        }
    )
    server.json("/status/sessions/history/all", {"totalSize": 1, "Metadata": [_row(1, 1_000_500)]})

    assert _history(store, server).catch_up(_NOW) == 0

    [one] = _all(store)
    assert (one.id, one.source) == (heard, "heard")
    assert store.playback.has_history_key("/status/sessions/history/1")


def test_a_row_read_before_the_viewing_was_heard_is_taken_into_it(store: AppStore, server: FakePlex) -> None:
    """A listener started after 85 % sees the row first."""
    server.json("/status/sessions/history/all", {"totalSize": 1, "Metadata": [_row(1, 1_000_000)]})
    history = _history(store, server)
    history.catch_up(_NOW)
    person = store.playback.people()[0].id
    heard = store.playback.add_viewing(
        {
            "person_id": person,
            "source": "heard",
            "kind": "episode",
            "rating_key": "901",
            "started_at": 1_000_100.0,
            "ended_at": 1_000_200.0,
            "finished": True,
        }
    )

    store.playback.absorb_plex_row(heard, 600.0)

    assert [one.id for one in _all(store)] == [heard]
    assert history.catch_up(_NOW) == 0


def test_the_kept_days_forget_the_older_viewings_and_do_not_read_them_again(store: AppStore, server: FakePlex) -> None:
    """``keep_days`` bounds both what is kept and what is asked."""
    server.json("/status/sessions/history/all", {"totalSize": 1, "Metadata": [_row(1, 1_000_000)]})
    history = _history(store, server)
    history.catch_up(_NOW)

    history.catch_up(_NOW, keep_days=1)

    assert _all(store) == []
    assert server.asked("/status/sessions/history/all")[-1].query["viewedAt>"] == str(int(_NOW - 86400))


def test_a_history_that_does_not_answer_moves_nothing(store: AppStore, server: FakePlex) -> None:
    """Asked again at the next hour, from the same instant."""
    assert _history(store, server).catch_up(_NOW) == 0
    assert _all(store) == []


def test_a_film_or_show_plex_did_not_name_is_asked_again(store: AppStore, server: FakePlex) -> None:
    """One read that failed left the viewing without its show for ever: « seen by » never named it."""
    named = server._answers.pop(("GET", "/library/metadata/900"))
    server.json("/status/sessions/history/all", {"totalSize": 1, "Metadata": [_row(1, 1_000_000)]})
    assert _history(store, server).catch_up(_NOW) == 1
    assert [one.provider for one in _all(store)] == [None]

    server._answers[("GET", "/library/metadata/900")] = named
    assert _history(store, server).catch_up(_NOW) == 0

    assert [(one.provider, one.provider_id) for one in _all(store)] == [("tvdb", "77")]
    asked = len(server.asked("/library/metadata/900"))
    _history(store, server).catch_up(_NOW)
    assert len(server.asked("/library/metadata/900")) == asked


def test_the_owners_shows_are_counted_as_plex_counts_them(store: AppStore, server: FakePlex) -> None:
    """An episode marked as watched may have no row in the history; no answer keeps the last count."""
    server.json("/status/sessions/history/all", {"totalSize": 0, "Metadata": []})
    show = {"ratingKey": "900", "Guid": [{"id": "tvdb://77"}], "viewedLeafCount": 9}
    unseen = {"ratingKey": "901", "Guid": [{"id": "tvdb://78"}], "viewedLeafCount": 0}
    server.json("/library/all", {"Metadata": [show, unseen]})

    _history(store, server).catch_up(_NOW)
    server.json("/library/all", {}, status=500)
    _history(store, server).catch_up(_NOW)

    assert store.settings.setting(OWNER_SHOWS_SETTING) == '[[["tvdb://77"], 9]]'

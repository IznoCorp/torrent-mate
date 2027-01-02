"""The reads of what plays and what was watched, against a Plex server of the tests' own."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from personalscraper.api.plex_account import PlexAccountClient
from personalscraper.api.plex_playback import PlexPlayback
from tests._doubles.plex_server import FakePlex, captured_session, fake_plex

_TOKEN = "PLEX-T0KEN-DO-NOT-LOG"


@pytest.fixture
def server() -> Iterator[FakePlex]:
    """A Plex server of the test's own."""
    with fake_plex() as fake:
        yield fake


def _client(server: FakePlex) -> PlexPlayback:
    """The client under test."""
    return PlexPlayback(server.url, _TOKEN)


def test_a_server_that_does_not_answer_is_never_read_as_nothing(server: FakePlex) -> None:
    """Every read answers ``None`` when it was not read, an empty list when there is nothing."""
    client = _client(server)

    assert (client.players(), client.sessions(), client.accounts(), client.devices(), client.history()) == (
        None,
        None,
        None,
        None,
        None,
    )
    server.json("/clients", {"size": 0})
    server.json("/status/sessions", {"size": 0})
    assert (client.players(), client.sessions()) == ([], [])


def test_the_players_that_accept_commands_are_listed_with_what_they_accept(server: FakePlex) -> None:
    """``/clients`` names them; the token travels in a header alone."""
    server.json(
        "/clients",
        {
            "Server": [
                {
                    "name": "Living room",
                    "machineIdentifier": "tv-1",
                    "product": "Plex for Apple TV",
                    "platform": "tvOS",
                    "version": "9.0",
                    "deviceClass": "stb",
                    "protocolCapabilities": "timeline,playback,playqueues",
                },
                {"name": "no identifier"},
            ]
        },
    )

    players = _client(server).players()

    assert players is not None
    [one] = players
    assert (one.client_id, one.name, one.product, one.platform, one.version) == (
        "tv-1",
        "Living room",
        "Plex for Apple TV",
        "tvOS",
        "9.0",
    )
    assert one.capabilities == {"timeline", "playback", "playqueues"}
    [asked] = server.asked("/clients")
    assert asked.headers["x-plex-token"] == _TOKEN
    assert _TOKEN not in str(asked.query)


def test_what_plays_is_read_with_who_where_and_how_it_is_delivered(server: FakePlex) -> None:
    """One converted playback of an episode, as ``/status/sessions`` gives it."""
    server.json(
        "/status/sessions",
        {
            "Metadata": [
                {
                    "sessionKey": "4",
                    "ratingKey": "901",
                    "type": "episode",
                    "title": "The second",
                    "grandparentTitle": "A show",
                    "grandparentRatingKey": "900",
                    "parentIndex": 1,
                    "index": 2,
                    "viewOffset": 61000,
                    "duration": 1800000,
                    "User": {"id": "7", "title": "someone"},
                    "Player": {
                        "machineIdentifier": "tv-1",
                        "title": "Living room",
                        "product": "Plex for Apple TV",
                        "platform": "tvOS",
                        "state": "paused",
                        "local": True,
                    },
                    "Session": {"id": "abc", "bandwidth": 9000, "location": "lan"},
                    "Media": [{"bitrate": 4000, "videoResolution": "720"}],
                    "TranscodeSession": {"videoDecision": "transcode", "audioDecision": "copy", "height": 720},
                }
            ]
        },
    )

    playing = _client(server).sessions()

    assert playing is not None
    [one] = playing
    assert (one.session_key, one.session_id, one.rating_key, one.kind) == ("4", "abc", "901", "episode")
    assert (one.title, one.show_title, one.show_key, one.season, one.episode) == ("The second", "A show", "900", 1, 2)
    assert (one.position_ms, one.duration_ms, one.state) == (61000, 1800000, "paused")
    assert (one.account_id, one.account_name) == (7, "someone")
    assert (one.player_id, one.player_name, one.platform, one.local) == ("tv-1", "Living room", "tvOS", True)
    assert (one.delivery, one.reason, one.resolution_to, one.kbps) == ("converted", "video_format", "720", 4000)


def test_the_captured_running_session_is_read(server: FakePlex) -> None:
    """A direct play on an Apple TV, as one was captured."""
    server.json("/status/sessions", {"size": 1, "Metadata": [captured_session()]})

    playing = _client(server).sessions()

    assert playing is not None
    [one] = playing
    assert (one.session_key, one.session_id, one.player_id, one.version) == ("4", "session-1", "atv-1", "2026.24.1")
    assert (one.delivery, one.reason, one.local, one.kbps, one.state) == ("direct", None, True, 2332, "playing")


def test_a_field_plex_leaves_out_is_left_unknown(server: FakePlex) -> None:
    """Nothing but the keys a playback is told by is required."""
    server.json("/status/sessions", {"Metadata": [{"sessionKey": "1", "ratingKey": "5"}, {"title": "no key"}]})

    playing = _client(server).sessions()

    assert playing is not None
    [one] = playing
    assert (one.account_id, one.player_id, one.state) == (None, "", "playing")
    assert (one.position_ms, one.duration_ms) == (0, None)
    assert (one.session_id, one.local, one.delivery, one.kbps, one.kind) == ("", None, "direct", None, "")


@pytest.mark.parametrize(
    ("transcode", "delivery", "reason"),
    [
        (None, "direct", None),
        ({"videoDecision": "copy", "audioDecision": "copy"}, "copy", None),
        ({"videoDecision": "copy", "audioDecision": "transcode"}, "converted", "audio_format"),
        ({"videoDecision": "transcode", "subtitleDecision": "burn"}, "converted", "subtitles_burned"),
    ],
)
def test_how_a_playback_is_delivered_is_told_by_the_server_s_decision(
    server: FakePlex, transcode: dict[str, str] | None, delivery: str, reason: str | None
) -> None:
    """Direct, copied or converted, and why."""
    entry: dict[str, object] = {"sessionKey": "1", "ratingKey": "5"}
    if transcode is not None:
        entry["TranscodeSession"] = transcode
    server.json("/status/sessions", {"Metadata": [entry]})

    playing = _client(server).sessions()

    assert playing is not None
    assert (playing[0].delivery, playing[0].reason) == (delivery, reason)


def test_the_history_is_read_a_page_at_a_time_from_an_instant(server: FakePlex) -> None:
    """Oldest first, from ``since``, with how many there are in all; a medium Plex lost keeps what is left of it."""
    server.json(
        "/status/sessions/history/all",
        {
            "totalSize": 12,
            "Metadata": [
                {
                    "historyKey": "/status/sessions/history/54",
                    "title": "Gone",
                    "type": "movie",
                    "viewedAt": 1690000000,
                    "accountID": 1,
                },
                {
                    "historyKey": "/status/sessions/history/55",
                    "ratingKey": "901",
                    "type": "episode",
                    "title": "The second",
                    "grandparentTitle": "A show",
                    "grandparentKey": "/library/metadata/900",
                    "parentIndex": 1,
                    "index": 2,
                    "viewedAt": 1700000000,
                    "accountID": 7,
                    "deviceID": 3,
                },
                {"title": "no instant"},
            ],
        },
    )

    page = _client(server).history(since=1600000000, start=10, size=5)

    assert page is not None
    assert (page.total, page.read) == (12, 3)
    assert [(one.history_key, one.rating_key, one.viewed_at, one.account_id) for one in page.rows] == [
        ("/status/sessions/history/54", "", 1690000000, 1),
        ("/status/sessions/history/55", "901", 1700000000, 7),
    ]
    assert (page.rows[1].show_key, page.rows[1].device_id, page.rows[1].season) == ("900", 3, 1)
    [asked] = server.asked("/status/sessions/history/all")
    assert asked.query == {
        "sort": "viewedAt:asc",
        "viewedAt>": "1600000000",
        "X-Plex-Container-Start": "10",
        "X-Plex-Container-Size": "5",
    }


def test_the_accounts_and_the_devices_are_named(server: FakePlex) -> None:
    """What turns the history's numbers into names."""
    server.json("/accounts", {"Account": [{"id": 1, "name": "owner"}, {"id": 0, "name": ""}]})
    server.json(
        "/devices", {"Device": [{"id": 3, "name": "Living room", "platform": "tvOS", "clientIdentifier": "tv-1"}]}
    )
    client = _client(server)

    assert client.accounts() == {1: "owner"}
    devices = client.devices()
    assert devices is not None
    assert (devices[3].name, devices[3].platform, devices[3].client_id) == ("Living room", "tvOS", "tv-1")


def test_an_item_is_read_with_its_ids_and_its_tracks(server: FakePlex) -> None:
    """The provider ids, the source's resolution, audio and subtitles with the one selected."""
    server.json(
        "/library/metadata/901",
        {
            "Metadata": [
                {
                    "ratingKey": "901",
                    "type": "episode",
                    "title": "One",
                    "grandparentRatingKey": "900",
                    "grandparentTitle": "A show",
                    "parentIndex": 2,
                    "index": 3,
                    "year": 2001,
                    "duration": 5000,
                    "viewOffset": 1200,
                    "Guid": [{"id": "tvdb://77"}, {"id": "imdb://tt1"}],
                    "Media": [
                        {
                            "videoResolution": "1080",
                            "Part": [
                                {
                                    "id": 44,
                                    "Stream": [
                                        {"id": 1, "streamType": 1},
                                        {"id": 5, "streamType": 2, "displayTitle": "French", "selected": True},
                                        {"id": 6, "streamType": 3, "displayTitle": "English"},
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ]
        },
    )

    item = _client(server).medium("901")

    assert item is not None
    assert (item.kind, item.duration_ms, item.view_offset_ms, item.resolution) == ("episode", 5000, 1200, "1080")
    assert (item.show_key, item.season, item.episode, item.year) == ("900", 2, 3, 2001)
    assert item.guids == ("tvdb://77", "imdb://tt1")
    assert [(one.stream_id, one.kind, one.label, one.selected) for one in item.tracks] == [
        (5, "audio", "French", True),
        (6, "subtitle", "English", False),
    ]
    assert server.asked("/library/metadata/901")[0].query == {
        "includeGuids": "1",
        "includeChapters": "1",
        "includeMarkers": "1",
    }


def test_the_episodes_of_a_show_are_read_in_one_request(server: FakePlex) -> None:
    """In the order Plex keeps them, with what was watched."""
    episode = {"ratingKey": "901", "type": "episode", "title": "One", "parentIndex": 1, "index": 1, "viewCount": 2}
    server.json("/library/metadata/900/allLeaves", {"Metadata": [episode]})

    episodes = _client(server).episodes("900")

    assert episodes is not None
    assert [(one.rating_key, one.season, one.episode, one.view_count) for one in episodes] == [("901", 1, 1, 2)]


def test_the_threshold_of_a_watched_video_is_the_server_s(server: FakePlex) -> None:
    """``LibraryVideoPlayedThreshold``, in percent."""
    settings = [{"id": "Other", "value": 1}, {"id": "LibraryVideoPlayedThreshold", "value": 85}]
    server.json("/:/prefs", {"Setting": settings})

    assert _client(server).played_threshold() == 85


def test_the_stream_of_notifications_says_each_time_something_plays(server: FakePlex) -> None:
    """One connection; each event of a playback is told, the heartbeats are not."""
    server.raw(
        "/:/eventsource/notifications",
        b"event: ping\ndata: {}\n\nevent: playing\ndata: {}\n\nevent: playing\ndata: {}\n\n",
        content_type="text/event-stream",
    )

    assert list(_client(server).notifications()) == ["playing", "playing"]
    assert server.requests[0].query == {"filters": "playing"}


def test_a_stream_that_does_not_open_says_nothing(server: FakePlex) -> None:
    """The caller connects again later."""
    assert list(_client(server).notifications()) == []


def test_nothing_of_a_read_is_anything_but_a_get(server: FakePlex) -> None:
    """The reads act on nothing."""
    client = _client(server)
    client.players()
    client.sessions()
    client.history()
    client.accounts()
    client.devices()
    client.medium("1")
    client.episodes("1")
    client.played_threshold()
    client.library_ids("1")
    list(client.notifications())

    assert {one.method for one in server.requests} == {"GET"}


def test_a_section_s_ids_are_read_in_one_listing(server: FakePlex) -> None:
    """What gives a row of the history its medium."""
    server.json("/library/sections/2/all", {"Metadata": [{"ratingKey": "900", "Guid": [{"id": "tvdb://77"}]}]})

    assert _client(server).library_ids("2") == {"900": ("tvdb://77",)}
    assert server.requests[0].query == {"includeGuids": "1"}


def test_the_home_s_members_are_read_and_nothing_else_of_them(server: FakePlex) -> None:
    """plex.tv's list holds e-mails and PINs: the ids and who administers are all that is kept."""
    users = [{"id": 1000, "admin": True, "email": "a@example.org", "pin": "x"}, {"id": 7}, {"title": "no id"}]
    session = MagicMock()
    session.request.return_value = MagicMock(status_code=200, **{"json.return_value": {"users": users}})
    client = PlexAccountClient(product="t", client_identifier="c", session=session)

    assert client.home_users(_TOKEN) == {1000: True, 7: False}
    assert session.request.call_args.args == ("GET", "https://plex.tv/api/v2/home/users")


def test_an_item_s_picture_is_relayed_when_it_is_an_image(server: FakePlex) -> None:
    """Anything else is no picture."""
    server.raw("/library/metadata/50/thumb", b"jpg", content_type="image/jpeg")
    server.raw("/library/metadata/51/thumb", b"<html>", content_type="text/html")
    client = _client(server)

    assert client.picture("50") == (b"jpg", "image/jpeg")
    assert (client.picture("51"), client.picture("52"), client.picture("../50")) == (None, None, None)

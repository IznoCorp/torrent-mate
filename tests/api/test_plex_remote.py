"""Every request that acts on a player, against a fake server: what is sent, to which device, and never to another."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from personalscraper.api.plex_remote import NotListed, PlexRemote, Sent
from tests._doubles.plex_server import FakePlex, fake_plex

_TV = "tv-listed"
_PLAYER = "/player/playback"


@pytest.fixture
def server() -> Iterator[FakePlex]:
    """A fake Plex."""
    with fake_plex() as fake:
        yield fake


def _remote(server: FakePlex, *, listed: tuple[str, ...] = (_TV,)) -> PlexRemote:
    """The client, allowed the listed devices alone."""
    return PlexRemote(
        server.url, "owner-token", identifier="tm-1", may_command=lambda device: device in listed, timeout=(1.0, 0.3)
    )


def _every_act(remote: PlexRemote, device: str) -> list[object]:
    """Every method that reaches Plex, as calls."""
    return [
        lambda: remote.command(device, "pause"),
        lambda: remote.timeline(device),
        lambda: remote.create_queue(device, ["1"]),
        lambda: remote.queue(device, 5),
        lambda: remote.queue_add(device, 5, ["1"]),
        lambda: remote.queue_remove(device, 5, 9),
        lambda: remote.queue_move(device, 5, 9, 8),
        lambda: remote.queue_shuffle(device, 5, True),
        lambda: remote.play_media(device, device_address="192.0.2.9", rating_key="1", queue_id=5),
        lambda: remote.end_playback(device, "sess", "stop"),
    ]


def test_a_device_that_is_not_listed_is_refused_before_any_request(server: FakePlex) -> None:
    """The guard is asked by every method, before a socket is opened."""
    for act in _every_act(_remote(server), "tv-other"):
        with pytest.raises(NotListed):
            act()  # type: ignore[operator]

    assert server.requests == []


def test_a_command_goes_through_the_server_to_the_one_device(server: FakePlex) -> None:
    """The target in a header, TorrentMate's own name, a growing command number, the token never in the address."""
    server.raw(f"{_PLAYER}/seekTo")
    remote = _remote(server)

    assert [remote.command(_TV, "seekTo", {"offset": "5000"}) for _ in range(2)] == [Sent.ACCEPTED] * 2

    first, second = server.asked(f"{_PLAYER}/seekTo")
    assert (first.method, first.query["offset"], first.query["type"]) == ("GET", "5000", "video")
    assert first.headers["x-plex-target-client-identifier"] == _TV
    assert first.headers["x-plex-client-identifier"] == "tm-1"
    assert "owner-token" not in str(first.query)
    assert int(second.query["commandID"]) > int(first.query["commandID"])


@pytest.mark.parametrize(
    ("status", "delay", "sent"),
    [(400, 0.0, Sent.REFUSED), (500, 0.0, Sent.REFUSED), (404, 0.0, Sent.GONE), (200, 1.0, Sent.NO_ANSWER)],
)
def test_a_device_that_refuses_or_does_not_answer_is_said_so(
    server: FakePlex, status: int, delay: float, sent: Sent
) -> None:
    """Each within the time limit."""
    server.raw(f"{_PLAYER}/pause", status=status, delay=delay)

    assert _remote(server).command(_TV, "pause") is sent


def test_the_timeline_says_what_the_device_does_and_what_it_takes(server: FakePlex) -> None:
    """The video line alone; a stopped or a silent device answers nothing."""
    server.raw(
        "/player/timeline/poll",
        b'<MediaContainer><Timeline type="music" state="stopped"/><Timeline type="video" state="paused" time="61000" '
        b'duration="90000" ratingKey="50" controllable="playPause,stop,seekTo,volume" volume="40" '
        b'audioStreamID="7" subtitleStreamID="0" playQueueID="5" playQueueItemID="9" playQueueVersion="3"/>'
        b"</MediaContainer>",
    )
    remote = _remote(server)

    sent, line = remote.timeline(_TV)

    assert sent is Sent.ACCEPTED and line is not None
    assert (line.state, line.position_ms, line.duration_ms, line.rating_key) == ("paused", 61000, 90000, "50")
    assert line.controllable == frozenset({"playPause", "stop", "seekTo", "volume"})
    assert (line.volume, line.audio_id, line.subtitle_id) == (40, 7, 0)
    assert (line.queue_id, line.queue_item_id, line.queue_version) == (5, 9, 3)
    assert server.asked("/player/timeline/poll")[0].query["wait"] == "0"
    server.raw("/player/timeline/poll", b"<MediaContainer/>")
    assert remote.timeline(_TV) == (Sent.ACCEPTED, None)
    for body in (b"not xml", b'<!DOCTYPE x [<!ENTITY a "b">]><MediaContainer/>'):
        server.raw("/player/timeline/poll", body)
        assert remote.timeline(_TV) == (Sent.NO_ANSWER, None)
    server.forget("/player/timeline/poll")
    assert remote.timeline(_TV) == (Sent.GONE, None)


def _queue() -> dict[str, object]:
    """A queue of two episodes, as the server answers it."""
    return {
        "playQueueID": 5,
        "playQueueVersion": 2,
        "playQueueShuffled": False,
        "playQueueSelectedItemID": 91,
        "Metadata": [
            {
                "playQueueItemID": 91,
                "ratingKey": "1",
                "type": "episode",
                "title": "One",
                "grandparentTitle": "Show",
                "parentIndex": 1,
                "index": 1,
                "duration": 1000,
                "viewCount": 1,
            },
            {"playQueueItemID": 92, "ratingKey": "2", "type": "episode", "title": "Two"},
        ],
    }


def test_a_queue_is_made_in_the_order_given_and_changed(server: FakePlex) -> None:
    """Several items as one directory; one item as the library's own address."""
    server.json("/identity", {"machineIdentifier": "server-1"})
    server.json("/playQueues", _queue(), method="POST")
    server.json("/playQueues/5", _queue())
    server.json("/playQueues/5", _queue(), method="PUT")
    server.json("/playQueues/5/items/91", _queue(), method="DELETE")
    server.json("/playQueues/5/items/92/move", _queue(), method="PUT")
    server.json("/playQueues/5/unshuffle", _queue(), method="PUT")
    remote = _remote(server)

    made = remote.create_queue(_TV, ["1", "2"])
    remote.create_queue(_TV, ["1"])

    assert made is not None
    assert (made.queue_id, made.version, made.shuffled, made.selected_item_id) == (5, 2, False, 91)
    assert [(item.item_id, item.rating_key, item.episode, item.played) for item in made.items] == [
        (91, "1", 1, True),
        (92, "2", None, False),
    ]
    several, one = server.asked("/playQueues")
    assert several.query["uri"] == "library:///directory/%2Flibrary%2Fmetadata%2F1%2C2"
    assert (several.query["shuffle"], several.query["continuous"]) == ("0", "0")
    assert one.query["uri"] == "server://server-1/com.plexapp.plugins.library/library/metadata/1"
    for change in (
        remote.queue(_TV, 5),
        remote.queue_add(_TV, 5, ["3"]),
        remote.queue_remove(_TV, 5, 91),
        remote.queue_move(_TV, 5, 92, 91),
        remote.queue_shuffle(_TV, 5, False),
    ):
        assert change is not None and change.queue_id == 5
    assert server.asked("/playQueues/5/items/92/move")[0].query["after"] == "91"


def test_playing_gives_the_device_a_temporary_token_and_never_the_owner_s(
    server: FakePlex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The queue, the offset and the server's address."""
    server.json("/identity", {"machineIdentifier": "server-1"})
    server.json("/security/token", {"token": "transient-1"})
    server.raw(f"{_PLAYER}/playMedia")
    # A server known by a loopback address is told to the device by this machine's address on the way to it.
    monkeypatch.setattr("personalscraper.api.plex_remote._own_address", lambda device: f"route-to-{device}")

    sent = _remote(server).play_media(_TV, device_address="tv.lan", rating_key="1", queue_id=5, offset_ms=4000)

    assert sent is Sent.ACCEPTED
    assert server.asked("/security/token")[0].query == {"type": "delegation", "scope": "all"}
    [play] = server.asked(f"{_PLAYER}/playMedia")
    assert play.query["token"] == "transient-1"
    assert play.query["key"] == "/library/metadata/1"
    assert play.query["containerKey"] == "/playQueues/5?window=100&own=1"
    told = (play.query["offset"], play.query["machineIdentifier"], play.query["protocol"])
    assert told == ("4000", "server-1", "http")
    assert play.query["providerIdentifier"] == "com.plexapp.plugins.library"
    assert (play.query["address"], play.query["port"]) == ("route-to-tv.lan", server.url.rsplit(":", 1)[1])
    assert "owner-token" not in str(play.query)


def test_without_a_temporary_token_nothing_is_started(server: FakePlex) -> None:
    """The owner's token is not a fallback."""
    server.json("/identity", {"machineIdentifier": "server-1"})

    sent = _remote(server).play_media(_TV, device_address="127.0.0.1", rating_key="1", queue_id=5)

    assert sent is Sent.REFUSED
    assert server.asked(f"{_PLAYER}/playMedia") == []


def test_ending_a_playback_names_its_session(server: FakePlex) -> None:
    """Posted, as Plex documents it; the reason goes to the screen."""
    server.raw("/status/sessions/terminate", method="POST")

    assert _remote(server).end_playback(_TV, "sess-1", "Dinner") is Sent.ACCEPTED
    [asked] = server.asked("/status/sessions/terminate")
    assert (asked.method, asked.query) == ("POST", {"sessionId": "sess-1", "reason": "Dinner"})


def test_a_server_that_takes_no_post_is_asked_the_old_way(server: FakePlex) -> None:
    """``python-plexapi`` sends a GET: what it sends still works where a POST does not."""
    server.raw("/status/sessions/terminate")

    assert _remote(server).end_playback(_TV, "sess-1", "Dinner") is Sent.ACCEPTED
    assert [one.method for one in server.asked("/status/sessions/terminate")] == ["POST", "GET"]

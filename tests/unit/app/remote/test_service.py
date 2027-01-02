"""The remote on a fake server: what is sent, to which device, who may, and what two people at once get."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from personalscraper.api import plex_remote
from personalscraper.api.plex_playback import PlexPlayback
from personalscraper.api.plex_remote import PlexRemote
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.library.one_title import NO_LIBRARY_TITLES
from personalscraper.app.playback.model import Circle
from personalscraper.app.playback.service import PlaybackView
from personalscraper.app.remote.service import RemoteService
from personalscraper.app.store.store import AppStore
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.models.remote import RemoteAnswer, RemoteDeviceModel, RemoteDevicesAnswer
from tests._doubles.plex_server import FakePlex, fake_plex

_ALL = (Right.PLAYBACK_VIEW, Right.PLAYBACK_COMMAND, Right.PLAYBACK_STOP)
#: The household's: the remote, never who watches.
_REMOTE_ONLY = (Right.PLAYBACK_COMMAND,)
_NOW = 2_000_000.0
_POLL = "/player/timeline/poll"
_PLAYER = "/player/playback"
_CONTROLS = "playPause,stop,seekTo,skipNext,skipPrevious,volume,audioStream,subtitleStream"


def _actor(*rights: Right) -> Actor:
    """The account « acc-1 » holding some rights."""
    return Actor(
        account_id=AccountId("acc-1"),
        name="Sam",
        role_id=RoleId("household"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(rights),
        ceiling=InstanceCeiling(read_only=False, forbidden=frozenset()),
    )


def _timeline(rating_key: str = "901", state: str = "playing", item: int = 91) -> bytes:
    """What the television says."""
    return (
        f'<MediaContainer><Timeline type="video" state="{state}" time="61000" duration="1800000" '
        f'ratingKey="{rating_key}" controllable="{_CONTROLS}" volume="40" audioStreamID="8" subtitleStreamID="0" '
        f'playQueueID="5" playQueueItemID="{item}" playQueueVersion="2"/></MediaContainer>'
    ).encode()


def _item(rating_key: str, season: int, episode: int, **more: Any) -> dict[str, Any]:
    """One episode as a listing gives it."""
    return {"ratingKey": rating_key, "type": "episode", "parentIndex": season, "index": episode, "title": "t", **more}


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakePlex]:
    """A fake Plex with one television playing and one queue of two episodes."""
    # The route to a television is the machine's network: no test opens it.
    monkeypatch.setattr(plex_remote, "_own_address", lambda device: None)
    with fake_plex() as fake:
        fake.json(
            "/clients",
            {
                "Server": [
                    {
                        "machineIdentifier": "atv-1",
                        "name": "Living room",
                        "product": "Plex for Apple TV",
                        "platform": "tvOS",
                        "version": "9",
                        "address": "192.0.2.5",
                        "protocolCapabilities": "timeline,playback,playqueues",
                    }
                ]
            },
        )
        fake.raw(_POLL, _timeline())
        for command in ("play", "pause", "stop", "skipNext", "seekTo", "setStreams", "refreshPlayQueue", "playMedia"):
            fake.raw(f"{_PLAYER}/{command}")
        fake.raw("/status/sessions/terminate", method="POST")
        queue = {
            "playQueueID": 5,
            "playQueueVersion": 2,
            "Metadata": [
                {"playQueueItemID": 91, "ratingKey": "901", "type": "episode", "title": "The second"},
                {"playQueueItemID": 92, "ratingKey": "902", "type": "episode", "title": "The third"},
            ],
        }
        fake.json("/playQueues/5", queue)
        fake.json("/playQueues/5/items/92", queue, method="DELETE")
        fake.json("/playQueues", queue, method="POST")
        fake.json("/identity", {"machineIdentifier": "server-1"})
        fake.json("/security/token", {"token": "transient-1"})
        fake.json(
            "/library/metadata/901",
            {
                "Metadata": [
                    _item(
                        "901",
                        1,
                        2,
                        Media=[
                            {
                                "Part": [
                                    {
                                        "Stream": [
                                            {"id": 8, "streamType": 2, "displayTitle": "VF", "selected": True},
                                            {"id": 9, "streamType": 2, "displayTitle": "VO"},
                                            {"id": 10, "streamType": 3, "displayTitle": "FR"},
                                        ]
                                    }
                                ]
                            }
                        ],
                    )
                ]
            },
        )
        fake.json("/library/sections", {"Directory": [{"key": "2", "title": "TV", "Location": []}]})
        fake.json(
            "/library/sections/2/all",
            {"Metadata": [{"ratingKey": "900", "type": "show", "Guid": [{"id": "tvdb://77"}]}]},
        )
        fake.json(
            "/library/metadata/900",
            {"Metadata": [{"ratingKey": "900", "type": "show", "title": "A show", "Guid": [{"id": "tvdb://77"}]}]},
        )
        fake.json(
            "/library/metadata/900/allLeaves",
            {"Metadata": [_item("911", 0, 1), _item("901", 1, 1), _item("902", 1, 2), _item("903", 2, 1)]},
        )
        yield fake


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` with the account « acc-1 » and one playback of another person on the television."""
    opened = AppStore(tmp_path / "app.db")
    opened.accounts.insert_account(
        Account(
            id=AccountId("acc-1"),
            name="Sam",
            email="sam@example.invalid",
            avatar="",
            role_id=RoleId("household"),
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
        )
    )
    person = opened.playback.put_person(7, plex_id=700, name="Alex", circle=Circle.HOME, now=_NOW)
    device = opened.playback.put_device("atv-1", seen_at=_NOW, name="Living room", platform="tvOS")
    viewing = opened.playback.add_viewing(
        {
            "person_id": person,
            "device_id": device,
            "source": "heard",
            "kind": "episode",
            "rating_key": "901",
            "started_at": _NOW - 60,
            "at_home": True,
            "finished": False,
        }
    )
    opened.playback.put_now(
        session_key="4",
        viewing_id=viewing,
        session_id="session-1",
        state="playing",
        position_ms=1,
        position_at=_NOW,
        kbps=None,
        reason=None,
        play_id="play-1",
    )
    opened.settings.set_setting("playback.heard_at", str(_NOW))
    yield opened
    opened.close()


def _remote(
    server: FakePlex, store: AppStore, *, listed: tuple[str, ...] = ("atv-1",), on: bool = True
) -> RemoteService:
    """The service, its device list that given."""

    def may(machine: str) -> bool:
        return machine in listed

    reads = PlaybackView(store, book=lambda: NO_LIBRARY_TITLES, link_of=lambda account: (700, False, "u"))
    client = PlexRemote(server.url, "owner-token", identifier="tm-1", may_command=may, timeout=(1.0, 0.5))
    service = RemoteService(
        store,
        reads=reads,
        plex=PlexPlayback(server.url, "owner-token"),
        remote=client if on else None,
        may_command=may,
        bus=EventBus(),
        clock=lambda: _NOW,
    )
    service.join()
    return service


def _device(store: AppStore) -> int:
    """TorrentMate's number of the television."""
    return next(one.id for one in store.playback.devices() if one.machine_id == "atv-1")


def _refused(act: Any) -> RefusalCode | None:
    """The code of the refusal the act raises."""
    with pytest.raises(AppRefusal) as raised:
        act()
    return raised.value.code


def _sent(server: FakePlex) -> list[str]:
    """The commands and queue writes the server received."""
    return [
        one.path
        for one in server.requests
        if one.path.startswith(_PLAYER) or one.method != "GET" or one.path == "/status/sessions/terminate"
    ]


def test_the_remote_shows_what_the_television_takes_and_nothing_of_plex_s(server: FakePlex, store: AppStore) -> None:
    """Controls, tracks and queue, each named by TorrentMate."""
    service, actor = _remote(server, store), _actor(*_ALL)

    remote = service.read_remote(actor, _device(store))

    assert remote.state == "ready"
    assert remote.controls == (
        "play",
        "pause",
        "stop",
        "seek",
        "next",
        "jump",
        "audio",
        "subtitles",
        "volume",
    )
    assert [(track.id, track.label, track.selected) for track in remote.audio] == [(1, "VF", True), (2, "VO", False)]
    assert [(track.id, track.label, track.selected) for track in remote.subtitles] == [(1, "FR", False)]
    assert (remote.volume, remote.now.state, remote.now.position_ms) == (40, "playing", 61000)
    assert remote.queue is not None and remote.queue.version == 2
    assert [entry.item for entry in remote.queue.items][0] == remote.now.item
    assert "901" not in [entry.item for entry in remote.queue.items]
    assert remote.played is not None and remote.played.kind == "episode"


def test_a_command_is_sent_once_the_screen_and_the_television_agree(server: FakePlex, store: AppStore) -> None:
    """And says who gave it."""
    service, actor = _remote(server, store), _actor(*_ALL)
    now = service.read_remote(actor, _device(store)).now

    service.command(actor, _device(store), "seek", value=5000, expects=(now.item, "playing"))
    service.command(actor, _device(store), "audio", value=2, expects=(now.item, "playing"))

    assert server.asked(f"{_PLAYER}/seekTo")[0].query["offset"] == "5000"
    assert server.asked(f"{_PLAYER}/setStreams")[0].query["audioStreamID"] == "9"
    act = service.read_remote(actor, _device(store)).last_act
    assert act is not None and (act.verb, act.mine) == ("audio", True)


@pytest.mark.parametrize(
    ("verb", "value", "sent"), [("seek", 5000, "seekTo"), ("audio", 2, "setStreams"), ("next", None, "skipNext")]
)
def test_a_command_that_expects_no_state_is_sent(
    server: FakePlex, store: AppStore, verb: str, value: int | None, sent: str
) -> None:
    """Play and pause alone say the state they saw: another remote's pause refuses no other command."""
    service, actor = _remote(server, store), _actor(*_ALL)
    item = service.read_remote(actor, _device(store)).now.item

    service.command(actor, _device(store), verb, value=value, expects=(item, None))

    assert len(server.asked(f"{_PLAYER}/{sent}")) == 1


def test_two_next_at_once_send_one(server: FakePlex, store: AppStore) -> None:
    """The television has not moved yet when the second is looked at."""
    service, actor = _remote(server, store), _actor(*_ALL)
    item = service.read_remote(actor, _device(store)).now.item
    codes: list[RefusalCode | None] = []

    def next_once() -> None:
        try:
            service.command(actor, _device(store), "next", expects=(item, "playing"))
            codes.append(None)
        except AppRefusal as refusal:
            codes.append(refusal.code)

    threads = [threading.Thread(target=next_once) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(codes, key=str) == [None, RefusalCode.REMOTE_MOVED]
    assert len(server.asked(f"{_PLAYER}/skipNext")) == 1


def test_what_changed_under_the_person_sends_nothing(server: FakePlex, store: AppStore) -> None:
    """Another item, another state."""
    service, actor = _remote(server, store), _actor(*_ALL)
    item = service.read_remote(actor, _device(store)).now.item

    for expects in (("something-else", "playing"), (item, "paused"), (None, None)):
        assert (
            _refused(lambda seen=expects: service.command(actor, _device(store), "pause", expects=seen))
            is RefusalCode.REMOTE_MOVED
        )
    assert _sent(server) == []


@pytest.mark.parametrize(
    ("answer", "code"),
    [({"status": 400}, RefusalCode.REMOTE_NOT_ACCEPTED), ({"delay": 1.5}, RefusalCode.REMOTE_NO_ANSWER)],
)
def test_a_television_that_refuses_or_says_nothing_is_said_so(
    server: FakePlex, store: AppStore, answer: dict[str, Any], code: RefusalCode
) -> None:
    """With the act not recorded."""
    server.raw(f"{_PLAYER}/pause", **answer)
    service, actor = _remote(server, store), _actor(*_ALL)
    item = service.read_remote(actor, _device(store)).now.item

    assert _refused(lambda: service.command(actor, _device(store), "pause", expects=(item, "playing"))) is code
    assert service.read_remote(actor, _device(store)).last_act is None


def test_a_television_plex_does_not_list_is_seen_playing_and_not_commanded(server: FakePlex, store: AppStore) -> None:
    """The normal case of today's Apple TV."""
    server.json("/clients", {"size": 0})
    store.playback.mark_listed(_device(store), ["playback"], _NOW - 100)
    service, actor = _remote(server, store), _actor(*_ALL)

    [device] = service.read_devices(actor)
    remote = service.read_remote(actor, _device(store))

    assert (device.state, device.playing is not None) == ("seen", True)
    assert (remote.state, remote.controls, remote.now) == ("silent", (), None)
    assert remote.played is not None
    assert (
        _refused(lambda: service.command(actor, _device(store), "pause", expects=(None, None)))
        is RefusalCode.REMOTE_DEVICE_GONE
    )
    assert server.asked(_POLL) == [] and _sent(server) == []


def test_a_device_this_environment_does_not_list_is_left_out_and_never_asked(server: FakePlex, store: AppStore) -> None:
    """The sandbox guard, whatever the rights."""
    service, actor = _remote(server, store, listed=()), _actor(*_ALL)
    device = _device(store)
    acts = [
        lambda: service.command(actor, device, "pause", expects=(None, None)),
        lambda: service.play(actor, device, MediaRef(tvdb_id=77), kind="show", scope="show"),
        lambda: service.change_queue(actor, device, act="shuffle", expects_version=2),
        lambda: service.stop(actor, "play-1", "bye"),
    ]

    assert service.read_devices(actor) == []
    assert service.read_remote(actor, device).controls == ()
    assert [_refused(act) for act in acts] == [RefusalCode.REMOTE_NOT_LISTED] * 4
    assert server.asked(_POLL) == [] and _sent(server) == []


def test_with_the_remote_off_nothing_acts(server: FakePlex, store: AppStore) -> None:
    """Until the trial."""
    service, actor = _remote(server, store, on=False), _actor(*_ALL)

    assert service.read_devices(actor) == []
    assert (
        _refused(lambda: service.command(actor, _device(store), "pause", expects=(None, None)))
        is RefusalCode.REMOTE_OFF
    )
    assert _refused(lambda: service.stop(actor, "play-1", "bye")) is RefusalCode.REMOTE_OFF
    assert server.requests == []


def test_the_remote_alone_commands_and_says_nobody_s_name(server: FakePlex, store: AppStore) -> None:
    """The household's right: what is on the television, never who watches it (the operator, 2027-01-01)."""
    service, actor = _remote(server, store), _actor(*_REMOTE_ONLY)
    device = _device(store)
    service.command(_actor(*_ALL), device, "pause", expects=(service.read_remote(actor, device).now.item, "playing"))

    [listed] = service.read_devices(actor)
    remote = service.read_remote(actor, device)
    said = RemoteDevicesAnswer(devices=[RemoteDeviceModel.of(listed)], ever_ready=service.ever_ready()).model_dump_json(
        by_alias=True
    )
    said += RemoteAnswer.of(remote).model_dump_json(by_alias=True)

    assert listed.playing is not None and remote.played is not None and remote.now is not None
    for name in ("Alex", "Sam", "person", "profile"):
        assert name not in said
    assert remote.last_act is not None and remote.last_act.mine and not hasattr(remote.last_act, "by")
    service.command(actor, device, "play", expects=(remote.now.item, remote.now.state))
    # Ending somebody's playback means nothing to one who may not see who plays.
    stopper = _actor(Right.PLAYBACK_COMMAND, Right.PLAYBACK_STOP)
    assert _refused(lambda: service.stop(stopper, "play-1", "bye")) is RefusalCode.PLAYBACK_ENDED


def test_the_remote_alone_sees_no_device_it_cannot_command(server: FakePlex, store: AppStore) -> None:
    """A device Plex no longer lists is somebody's screen, not a television to command."""
    server.json("/clients", {"size": 0})
    service, actor = _remote(server, store), _actor(*_REMOTE_ONLY)

    assert service.read_devices(actor) == []
    assert _refused(lambda: service.read_remote(actor, _device(store))) is RefusalCode.REMOTE_NOT_LISTED


def test_the_module_s_right_alone_commands_nothing(server: FakePlex, store: AppStore) -> None:
    """Seeing is not commanding."""
    service, watcher = _remote(server, store), _actor(Right.PLAYBACK_VIEW)

    assert (
        _refused(lambda: service.command(watcher, _device(store), "pause", expects=(None, None)))
        is RefusalCode.RIGHT_MISSING
    )
    assert _sent(server) == []


def test_stopping_ends_the_session_with_a_word(server: FakePlex, store: AppStore) -> None:
    """Through the server."""
    service = _remote(server, store)

    service.stop(_actor(*_ALL), "play-1", "Dinner")

    assert server.asked("/status/sessions/terminate")[0].query == {"sessionId": "session-1", "reason": "Dinner"}
    assert _refused(lambda: service.stop(_actor(*_ALL), "play-9", "x")) is RefusalCode.PLAYBACK_ENDED


def test_a_playback_on_a_phone_is_ended_though_a_phone_is_never_commanded(server: FakePlex, store: AppStore) -> None:
    """Its server ends it, and nothing is asked of the phone."""
    with store.immediate():
        store.playback._conn.execute("UPDATE plex_device SET platform = 'iOS', product = 'Plex for iOS'")
    service = _remote(server, store)

    service.stop(_actor(*_ALL), "play-1", "Dinner")

    assert len(server.asked("/status/sessions/terminate")) == 1


def test_a_show_is_played_in_the_order_asked_specials_left_out(server: FakePlex, store: AppStore) -> None:
    """TorrentMate chooses the list; what already plays must be named."""
    service, actor = _remote(server, store), _actor(*_ALL)
    device, item = _device(store), service.read_remote(actor, _device(store)).now.item

    assert (
        _refused(lambda: service.play(actor, device, MediaRef(tvdb_id=77), kind="show", scope="show"))
        is RefusalCode.REMOTE_MOVED
    )
    service.play(actor, device, MediaRef(tvdb_id=77), kind="show", scope="show", replaces=item)
    service.play(actor, device, MediaRef(tvdb_id=77), kind="show", scope="season", season=2, replaces=item)

    whole, season = [one for one in server.asked("/playQueues") if one.method == "POST"]
    assert whole.query["uri"] == "library:///directory/%2Flibrary%2Fmetadata%2F901%2C902%2C903"
    assert season.query["uri"].endswith("/library/metadata/903")
    assert server.asked(f"{_PLAYER}/playMedia")[0].query["token"] == "transient-1"


def test_next_to_watch_is_the_first_unfinished_episode_of_the_profile_on_the_television(
    server: FakePlex, store: AppStore
) -> None:
    """Unknown profile: the person chooses."""
    service, actor = _remote(server, store), _actor(*_ALL)
    device, item = _device(store), service.read_remote(actor, _device(store)).now.item
    [alex] = store.playback.people()
    store.playback.add_viewing(
        {
            "person_id": alex.id,
            "source": "plex",
            "kind": "episode",
            "provider": "tvdb",
            "provider_id": "77",
            "season": 1,
            "episode": 1,
            "ended_at": _NOW - 500,
            "finished": True,
        }
    )

    service.play(actor, device, MediaRef(tvdb_id=77), kind="show", scope="next", replaces=item)

    [made] = [one for one in server.asked("/playQueues") if one.method == "POST"]
    assert made.query["uri"].endswith("%2Flibrary%2Fmetadata%2F902%2C903")
    other = store.playback.put_device("atv-2", seen_at=_NOW)
    nobody = _remote(server, store, listed=("atv-1", "atv-2"))
    server.json("/clients", {"Server": [{"machineIdentifier": "atv-2", "address": "192.0.2.6"}]})
    server.raw(_POLL, b"<MediaContainer/>")
    assert (
        _refused(lambda: nobody.play(actor, other, MediaRef(tvdb_id=77), kind="show", scope="next"))
        is RefusalCode.REMOTE_EPISODE_NEEDED
    )


def test_a_queue_is_changed_only_from_its_current_version(server: FakePlex, store: AppStore) -> None:
    """Then the television is told to read it again."""
    service, actor = _remote(server, store), _actor(*_ALL)
    queue = service.read_remote(actor, _device(store)).queue
    assert queue is not None

    assert (
        _refused(lambda: service.change_queue(actor, _device(store), act="shuffle", expects_version=1))
        is RefusalCode.REMOTE_MOVED
    )
    service.change_queue(actor, _device(store), act="remove", item=queue.items[1].item, expects_version=2)

    assert [one.method for one in server.asked("/playQueues/5/items/92")] == ["DELETE"]
    assert server.asked(f"{_PLAYER}/refreshPlayQueue")[0].query["playQueueID"] == "5"


def test_the_listing_of_devices_is_asked_once_in_ten_seconds(server: FakePlex, store: AppStore) -> None:
    """Three screens open ask Plex once."""
    service, actor = _remote(server, store), _actor(*_ALL)

    for _ in range(3):
        service.read_devices(actor)

    assert len(server.asked("/clients")) == 1


def test_a_device_s_state_is_asked_once_a_second_at_most_and_again_after_a_command(
    server: FakePlex, store: AppStore
) -> None:
    """Several open remotes ask the television once; what was just commanded is read afresh."""
    service, actor = _remote(server, store), _actor(*_ALL)
    device = _device(store)

    item = service.read_remote(actor, device).now.item
    service.read_remote(actor, device)
    assert len(server.asked(_POLL)) == 1
    service.command(actor, device, "pause", expects=(item, "playing"))
    service.read_remote(actor, device)

    assert len(server.asked(_POLL)) == 3


def test_a_player_is_read_with_its_address_and_told_a_server_it_can_reach(
    server: FakePlex, store: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the server on localhost, a television told « 127.0.0.1 » would ask itself."""
    server.json(
        "/clients",
        {"Server": [{"machineIdentifier": "atv-1", "name": "Apple TV", "address": "192.0.2.6"}]},
    )
    [player] = PlexPlayback(server.url, "t").players() or []
    assert player.address == "192.0.2.6"

    asked: list[str] = []

    def reached(device: str) -> str:
        asked.append(device)
        return "192.0.2.9"

    monkeypatch.setattr(plex_remote, "_own_address", reached)
    client = PlexRemote(server.url, "t", identifier="tm-1", may_command=lambda device: True, timeout=(1.0, 0.5))
    client.play_media("atv-1", device_address=player.address, rating_key="901", queue_id=1)

    assert asked == ["192.0.2.6"]
    assert server.asked(f"{_PLAYER}/playMedia")[0].query["address"] == "192.0.2.9"

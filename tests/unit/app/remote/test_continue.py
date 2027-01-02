"""« Continue on… » on a fake server: the new player starts first, the old one stops only once the new one plays."""

from __future__ import annotations

from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest

from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import RefusalCode
from personalscraper.app.remote.service import RemoteService
from personalscraper.app.store.store import AppStore
from tests._doubles.plex_server import FakePlex, Request, captured_session
from tests.unit.app.remote.test_service import _actor, _device, _refused, _remote
from tests.unit.app.remote.test_service import server as server  # noqa: PLC0414 — the fixture
from tests.unit.app.remote.test_service import store as store  # noqa: PLC0414 — the fixture

_RIGHTS = (Right.PLAYBACK_VIEW, Right.PLAYBACK_COMMAND, Right.PLAYBACK_STOP)
_CONTROLS = "playPause,stop,seekTo,audioStream,subtitleStream"
_TERMINATE = "/status/sessions/terminate"


class Home:
    """Two televisions, the first playing; what each is told is what it then says."""

    def __init__(self, fake: FakePlex) -> None:
        """Answer on the fake."""
        self.screens: dict[str, dict[str, Any]] = {
            "atv-1": {"key": "901", "state": "playing", "time": 61000, "audio": 9, "sub": 10, "queue": 5, "item": 91},
            "atv-2": {"key": "", "state": "", "time": 0, "audio": 8, "sub": 0, "queue": 0, "item": 0},
        }
        self.queues: list[list[str]] = []
        self.deaf = False
        self.refuses = False
        self.terminate = 200
        self.log: list[tuple[str, str]] = []
        fake.serve(self._answer)

    def _timeline(self, screen: dict[str, Any]) -> tuple[int, bytes]:
        if not screen["state"]:
            return 200, b"<MediaContainer/>"
        return 200, (
            f'<MediaContainer><Timeline type="video" state="{screen["state"]}" time="{screen["time"]}" '
            f'duration="1800000" ratingKey="{screen["key"]}" controllable="{_CONTROLS}" '
            f'audioStreamID="{screen["audio"]}" subtitleStreamID="{screen["sub"]}" playQueueID="{screen["queue"]}" '
            f'playQueueItemID="{screen["item"]}" playQueueVersion="1"/></MediaContainer>'
        ).encode()

    def _command(self, target: str, name: str, query: dict[str, str]) -> tuple[int, bytes]:
        screen = self.screens[target]
        self.log.append((target, name))
        if name == "playMedia":
            if self.refuses:
                return 400, b""
            if not self.deaf:
                keys = self.queues[-1]
                screen.update(key=keys[0], state="playing", time=int(query["offset"]), queue=100 + len(self.queues))
        elif name == "setStreams":
            screen["audio"] = int(query.get("audioStreamID", screen["audio"]))
            screen["sub"] = int(query.get("subtitleStreamID", screen["sub"]))
        return 200, b""

    def _answer(self, asked: Request) -> dict[str, Any] | tuple[int, bytes] | None:
        target = asked.headers.get("x-plex-target-client-identifier", "")
        if asked.path == "/clients":
            return {
                "Server": [
                    {
                        "machineIdentifier": machine,
                        "name": machine,
                        "product": "Plex for Apple TV",
                        "platform": "tvOS",
                        "version": "9",
                        "protocolCapabilities": "timeline,playback,playqueues",
                    }
                    for machine in self.screens
                ]
            }
        if asked.path == "/player/timeline/poll":
            return self._timeline(self.screens[target])
        if asked.path.startswith("/player/playback/"):
            return self._command(target, asked.path.rsplit("/", 1)[1], asked.query)
        if asked.path == "/playQueues" and asked.method == "POST":
            self.queues.append(unquote(asked.query["uri"]).rsplit("/", 1)[1].split(","))
            return {"playQueueID": 100 + len(self.queues), "playQueueVersion": 1, "Metadata": []}
        if asked.path == "/status/sessions":
            return {"Metadata": [captured_session(rating_key=int(self.screens["atv-1"]["key"]))]}
        if asked.path == _TERMINATE:
            self.log.append(("server", "terminate"))
            return self.terminate, b""
        return None


@pytest.fixture
def home(server: FakePlex) -> Iterator[Home]:
    """The two televisions on the fake."""
    yield Home(server)


def _service(server: FakePlex, store: AppStore) -> tuple[RemoteService, int, int]:
    """The service with both televisions commandable, and their numbers: the one playing, the other."""
    service = _remote(server, store, listed=("atv-1", "atv-2"))
    service._sleep = lambda seconds: None
    service.read_devices(_actor(*_RIGHTS))
    numbers = {one.machine_id: one.id for one in store.playback.devices()}
    return service, numbers["atv-1"], numbers["atv-2"]


def _continue(service: RemoteService, source: int, target: int, **more: Any) -> str:
    return service.continue_on(_actor(*_RIGHTS), target, source, message="Moved", **more)


def test_the_new_one_starts_first_at_the_same_place_then_the_old_one_is_stopped(
    server: FakePlex, store: AppStore, home: Home
) -> None:
    """Same medium, same minute, same tracks, the queue behind it; the old one is ended last."""
    service, source, target = _service(server, store)

    assert _continue(service, source, target) == "moved"

    assert home.queues == [["901", "902"]]
    assert home.screens["atv-2"]["time"] == 61000
    assert (home.screens["atv-2"]["audio"], home.screens["atv-2"]["sub"]) == (9, 10)
    assert home.log[0] == ("atv-2", "playMedia") and home.log[-1] == ("server", "terminate")
    [ended] = server.asked(_TERMINATE)
    assert (ended.method, ended.query) == ("POST", {"sessionId": "session-1", "reason": "Moved"})


def test_a_new_one_that_never_plays_leaves_the_old_one_alone(server: FakePlex, store: AppStore, home: Home) -> None:
    """Taken, never seen playing: said, and nothing is stopped."""
    home.deaf = True
    service, source, target = _service(server, store)

    assert _refused(lambda: _continue(service, source, target)) is RefusalCode.REMOTE_NOT_STARTED
    assert server.asked(_TERMINATE) == []


def test_a_new_one_that_refuses_leaves_the_old_one_alone(server: FakePlex, store: AppStore, home: Home) -> None:
    """Refused: said, and nothing is stopped."""
    home.refuses = True
    service, source, target = _service(server, store)

    assert _refused(lambda: _continue(service, source, target)) is RefusalCode.REMOTE_NOT_ACCEPTED
    assert server.asked(_TERMINATE) == []


def test_an_old_one_the_server_will_not_stop_is_said_to_play_too(server: FakePlex, store: AppStore, home: Home) -> None:
    """Refused by the server: both play."""
    home.terminate = 401
    service, source, target = _service(server, store)

    assert _continue(service, source, target) == "both"
    assert home.screens["atv-2"]["state"] == "playing"


def test_a_phone_s_playback_goes_to_a_television_from_what_the_server_says(
    server: FakePlex, store: AppStore, home: Home
) -> None:
    """A phone is never commanded: its place and its tracks are the server's, and nothing is sent to it."""
    service, source, target = _service(server, store)
    with store.immediate():
        phone = "UPDATE plex_device SET platform='iOS', product='Plex for iOS' WHERE id=?"
        store.playback._conn.execute(phone, (source,))

    assert _continue(service, source, target, play_id="play-1") == "moved"

    assert home.queues == [["901"]]
    assert home.screens["atv-2"]["time"] == 61000 and home.screens["atv-2"]["audio"] == 8
    assert all(machine != "atv-1" for machine, _ in home.log)


def test_both_rights_are_needed_and_a_reader_without_view_moves_only_what_the_remote_shows(
    server: FakePlex, store: AppStore, home: Home
) -> None:
    """Command and stop; without ``playback.view`` the television's own playback alone."""
    service, source, target = _service(server, store)
    for rights in ((Right.PLAYBACK_COMMAND,), (Right.PLAYBACK_STOP,)):
        actor = _actor(*rights)
        refused = _refused(partial(service.continue_on, actor, target, source, message="m"))
        assert refused is RefusalCode.RIGHT_MISSING
    assert home.log == []

    blind = _actor(Right.PLAYBACK_COMMAND, Right.PLAYBACK_STOP)
    assert service.continue_on(blind, target, source, message="m") == "moved"


def test_what_changed_under_the_person_starts_nothing(server: FakePlex, store: AppStore, home: Home) -> None:
    """Another item on the old one, or a new one that plays something not named."""
    service, source, target = _service(server, store)
    assert _refused(lambda: _continue(service, source, target, expects="other")) is RefusalCode.REMOTE_MOVED
    home.screens["atv-2"].update(key="903", state="playing")
    assert _refused(lambda: _continue(service, source, target)) is RefusalCode.REMOTE_MOVED
    assert home.log == []


def test_nothing_playing_or_the_same_player_is_refused(server: FakePlex, store: AppStore, home: Home) -> None:
    """There is nothing to continue; and one player is not both ends."""
    service, source, target = _service(server, store)
    assert _refused(lambda: _continue(service, source, source)) is RefusalCode.REQUEST_INVALID
    assert _refused(lambda: _continue(service, target, source)) is RefusalCode.PLAYBACK_ENDED
    assert home.log == []


def test_a_target_never_listed_here_is_not_asked(server: FakePlex, store: AppStore, home: Home, tmp_path: Path) -> None:
    """The sandbox guard."""
    service, source, target = _service(server, store)
    service._may = lambda machine: machine == "atv-1"
    assert _refused(lambda: _continue(service, source, target)) is RefusalCode.REMOTE_NOT_LISTED
    assert home.log == []
    assert _device(store) == source

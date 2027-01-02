"""What the remote's drawing needs of the server, on a fake Plex: no command reaches a real device."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote

import pytest
from structlog.testing import capture_logs

from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import RefusalCode
from personalscraper.app.remote.service import RemoteService
from personalscraper.app.store.store import AppStore
from personalscraper.core.identity import MediaRef
from tests._doubles.plex_server import FakePlex, Request
from tests.unit.app.remote.test_service import (
    _ALL,
    _CONTROLS,
    _NOW,
    _PLAYER,
    _actor,
    _device,
    _item,
    _refused,
    _remote,
    _sent,
    _timeline,
    server,
    store,
)

__all__ = ["server", "store"]

_HOUSEHOLD = (Right.PLAYBACK_COMMAND,)
_SHOW = MediaRef(tvdb_id=77)
_KEYS = {"911": (0, 1), "901": (1, 1), "902": (1, 2), "903": (2, 1)}


class _Queue:
    """A play queue that changes as it is written to."""

    def __init__(self, fake: FakePlex, *keys: str, selected: int = 0) -> None:
        self.items = [(91 + number, key) for number, key in enumerate(keys)]
        self.next_id = 91 + len(keys)
        self.version = 2
        self.selected = 91 + selected
        fake.serve(self._answer)

    @property
    def keys(self) -> list[str]:
        return [key for _, key in self.items]

    def _answer(self, asked: Request) -> dict[str, Any] | None:
        path = asked.path
        if not path.startswith("/playQueues/5"):
            return None
        parts = path.split("/")
        if asked.method == "PUT" and len(parts) == 3:
            added = unquote(asked.query["uri"]).rsplit("/", 1)[1].split(",")
            for key in added:
                self.items.append((self.next_id, key))
                self.next_id += 1
        elif asked.method == "DELETE":
            self.items = [one for one in self.items if one[0] != int(parts[4])]
        elif asked.method == "PUT" and parts[-1] == "move":
            moved = next(one for one in self.items if one[0] == int(parts[4]))
            self.items.remove(moved)
            after = asked.query.get("after")
            at = 0 if after is None else next(n for n, one in enumerate(self.items) if one[0] == int(after)) + 1
            self.items.insert(at, moved)
        if asked.method != "GET":
            self.version += 1
        return {
            "playQueueID": 5,
            "playQueueVersion": self.version,
            "playQueueTotalCount": len(self.items),
            # Plex answers a window of a long queue.
            "Metadata": [
                {"playQueueItemID": number, **_item(key, *_KEYS.get(key, (1, number)), grandparentRatingKey="900")}
                for number, key in self.items[:100]
            ],
        }


def _playing(fake: FakePlex, rating_key: str = "901", item: int = 91, controls: str = _CONTROLS) -> None:
    """Say what the television plays."""
    fake.raw("/player/timeline/poll", _timeline(rating_key, item=item).replace(_CONTROLS.encode(), controls.encode()))
    season, episode = _KEYS[rating_key]
    fake.json(
        f"/library/metadata/{rating_key}",
        {"Metadata": [_item(rating_key, season, episode, grandparentRatingKey="900")]},
    )


def _made(fake: FakePlex) -> list[str]:
    """The keys of each queue made, in order."""
    return [unquote(one.query["uri"]).rsplit("/", 1)[1] for one in fake.asked("/playQueues") if one.method == "POST"]


def _alex_left(store: AppStore, *, episode: int, position_s: int | None = None, finished: bool = True) -> None:
    """What the profile of the television did with an episode of season 1."""
    [alex] = store.playback.people()
    store.playback.add_viewing(
        {
            "person_id": alex.id,
            "device_id": _device(store),
            "source": "heard",
            "kind": "episode",
            "provider": "tvdb",
            "provider_id": "77",
            "season": 1,
            "episode": episode,
            "ended_at": _NOW - 10 + episode,
            "last_position_s": position_s,
            "finished": finished,
        }
    )


def _item_now(service: RemoteService, store: AppStore) -> str:
    """``now.item`` as a screen reads it."""
    now = service.read_remote(_actor(*_HOUSEHOLD), _device(store)).now
    assert now is not None
    return now.item


# -- Gap 1 and 2: where it starts -------------------------------------------------


def test_a_start_goes_to_the_position_asked(server: FakePlex, store: AppStore) -> None:
    """« Depuis le début » and the undoing of a next."""
    service = _remote(server, store)
    service.play(
        _actor(*_HOUSEHOLD),
        _device(store),
        _SHOW,
        kind="show",
        scope="episode",
        season=1,
        episode=2,
        position_ms=5000,
        replaces=_item_now(service, store),
    )

    assert server.asked(f"{_PLAYER}/playMedia")[0].query["offset"] == "5000"
    assert _made(server) == ["902,903"]


def test_without_a_position_the_profile_on_the_television_decides(server: FakePlex, store: AppStore) -> None:
    """Where it left the episode, and the episodes after it follow."""
    service = _remote(server, store)
    _alex_left(store, episode=1)
    _alex_left(store, episode=2, position_s=120, finished=False)

    service.play(
        _actor(*_HOUSEHOLD), _device(store), _SHOW, kind="show", scope="next", replaces=_item_now(service, store)
    )

    assert server.asked(f"{_PLAYER}/playMedia")[0].query["offset"] == "120000"
    assert _made(server) == ["902,903"]


def test_resume_says_the_episode_and_the_time_and_nobody(server: FakePlex, store: AppStore) -> None:
    """The button's words, for one who may not see who watches."""
    service = _remote(server, store)
    _alex_left(store, episode=1)
    _alex_left(store, episode=2, position_s=120, finished=False)

    found = service.read_resume(_actor(*_HOUSEHOLD), _device(store), _SHOW, kind="show")

    assert (found.season, found.episode, found.position_ms) == (1, 2, 120000)


def test_resume_is_empty_when_nobody_was_heard_there(server: FakePlex, store: AppStore) -> None:
    """« Continuer » alone."""
    service = _remote(server, store, listed=("atv-1", "atv-2"))
    other = store.playback.put_device("atv-2", seen_at=_NOW)

    found = service.read_resume(_actor(*_HOUSEHOLD), other, _SHOW, kind="show")

    assert (found.season, found.episode, found.position_ms) == (None, None, None)


def test_somebody_else_s_profile_is_not_told_to_one_who_may_not_see_who_watches(
    server: FakePlex, store: AppStore
) -> None:
    """« Continue » on a television another watched: nothing of their history."""
    service = _remote(server, store)
    service._reads._link_of = lambda account: None  # noqa: SLF001 — the reader is nobody Plex knows
    _alex_left(store, episode=2, position_s=120, finished=False)

    found = service.read_resume(_actor(*_HOUSEHOLD), _device(store), _SHOW, kind="show")

    assert (found.season, found.episode, found.position_ms) == (None, None, None)
    assert service.read_resume(_actor(*_ALL), _device(store), _SHOW, kind="show").season == 1


# -- Gap 3: names -------------------------------------------------------------------


def test_the_last_act_says_whether_it_was_mine(server: FakePlex, store: AppStore) -> None:
    """And never who."""
    service = _remote(server, store)
    service.command(_actor(*_HOUSEHOLD), _device(store), "pause", expects=(_item_now(service, store), "playing"))

    act = service.read_remote(_actor(*_HOUSEHOLD), _device(store)).last_act

    assert act is not None and (act.verb, act.mine) == ("pause", True)
    assert not hasattr(act, "by")


def test_the_household_sees_what_plays_and_nobody(server: FakePlex, store: AppStore) -> None:
    """Who watches is behind ``playback.view``; the remote needs only what."""
    service = _remote(server, store)

    remote = service.read_remote(_actor(*_HOUSEHOLD), _device(store))
    [listed] = service.read_devices(_actor(*_HOUSEHOLD))

    assert remote.played is not None
    assert (remote.played.season, remote.played.episode) == (1, 2)
    assert listed.playing is not None
    assert not hasattr(remote, "playback") and not hasattr(listed, "profile")


def test_a_playback_away_from_home_is_not_shown(server: FakePlex, store: AppStore) -> None:
    """A friend's screen is no television to command: shown to who sees who watches, without a control."""
    store.playback.update_viewing(store.playback.now()[0].viewing.id, {"at_home": False})
    service = _remote(server, store)

    assert service.read_devices(_actor(*_HOUSEHOLD)) == []
    assert [one.state for one in service.read_devices(_actor(*_ALL))] == ["seen"]
    assert service.read_remote(_actor(*_ALL), _device(store)).controls == ()
    assert _refused(lambda: service.read_remote(_actor(*_HOUSEHOLD), _device(store))) is RefusalCode.REMOTE_NOT_LISTED


# -- Gap 4 and the states ------------------------------------------------------------


def test_a_device_never_ready_is_not_listed(server: FakePlex, store: AppStore) -> None:
    """One cannot command it, and never could."""
    server.json("/clients", {"size": 0})
    service = _remote(server, store)

    assert service.read_devices(_actor(*_HOUSEHOLD)) == []
    assert service.ever_ready() is False


def test_a_device_ready_once_is_seen_and_the_module_stays(server: FakePlex, store: AppStore) -> None:
    """Plex closed since."""
    store.playback.mark_listed(_device(store), ["playback"], _NOW - 100)
    server.json("/clients", {"size": 0})
    service = _remote(server, store)

    [device] = service.read_devices(_actor(*_HOUSEHOLD))

    assert device.state == "seen"
    assert service.ever_ready() is True


def test_an_application_too_old_is_a_state_of_its_own_until_it_is_listed(server: FakePlex, store: AppStore) -> None:
    """The version it has and the one needed; ready by itself after the update."""
    store.playback.put_device("atv-1", seen_at=_NOW, version="2026.24.1")
    server.json("/clients", {"size": 0})
    clock = [_NOW]
    service = _remote(server, store)
    service._clock = lambda: clock[0]  # noqa: SLF001 — the listing is read again later

    [device] = service.read_devices(_actor(*_HOUSEHOLD))
    remote = service.read_remote(_actor(*_HOUSEHOLD), _device(store))
    refused = _refused(lambda: service.command(_actor(*_HOUSEHOLD), _device(store), "pause", expects=(None, None)))

    assert (device.state, device.version, device.required_version) == ("outdated", "2026.24.1", "2027.0")
    assert (remote.state, remote.version, remote.required_version) == ("outdated", "2026.24.1", "2027.0")
    assert refused is RefusalCode.REMOTE_OUTDATED
    assert service.ever_ready() is False and _sent(server) == []

    server.json("/clients", {"Server": [{"machineIdentifier": "atv-1", "version": "2027.0.0"}]})
    clock[0] += 60

    assert [one.state for one in service.read_devices(_actor(*_HOUSEHOLD))] == ["ready"]
    assert service.ever_ready() is True


def test_phones_tablets_and_browsers_are_not_commanded(server: FakePlex, store: AppStore) -> None:
    """Even when Plex lists one."""
    server.json("/clients", {"Server": [{"machineIdentifier": "phone-1", "platform": "iOS", "name": "A phone"}]})
    service = _remote(server, store, listed=("atv-1", "phone-1"))

    assert service.read_devices(_actor(*_HOUSEHOLD)) == []
    phone = next(one.id for one in store.playback.devices() if one.machine_id == "phone-1")
    assert (
        _refused(lambda: service.command(_actor(*_HOUSEHOLD), phone, "pause", expects=(None, None)))
        is RefusalCode.REMOTE_NOT_LISTED
    )


# -- Gap 6: chapters and markers ----------------------------------------------------


def test_chapters_and_markers_are_read_and_a_broken_one_left_out(server: FakePlex, store: AppStore) -> None:
    """An entry Plex writes otherwise removes itself, never the page."""
    server.json(
        "/library/metadata/901",
        {
            "Metadata": [
                _item(
                    "901",
                    1,
                    2,
                    Chapter=[{"tag": "One", "startTimeOffset": 0}, {"tag": "no start"}],
                    Marker=[
                        {"type": "intro", "startTimeOffset": 1000, "endTimeOffset": 9000},
                        {"type": "credits", "startTimeOffset": "90000", "endTimeOffset": "99000"},
                        {"type": "something new", "startTimeOffset": 1, "endTimeOffset": 2},
                        {"type": "intro"},
                    ],
                )
            ]
        },
    )
    service = _remote(server, store)

    remote = service.read_remote(_actor(*_HOUSEHOLD), _device(store))

    assert [(one.title, one.start_ms) for one in remote.chapters] == [("One", 0)]
    assert [(one.kind, one.start_ms, one.end_ms) for one in remote.markers] == [
        ("intro", 1000, 9000),
        ("credits", 90000, 99000),
    ]
    assert server.asked("/library/metadata/901")[-1].query["includeMarkers"] == "1"


# -- Gap 11: next and previous ------------------------------------------------------


def test_previous_is_the_previous_episode_never_a_restart(server: FakePlex, store: AppStore) -> None:
    """``skipPrevious`` is never sent: the queue's item is jumped to."""
    _playing(server, "902", item=92)
    _Queue(server, "901", "902", "903", selected=1)
    server.raw(f"{_PLAYER}/skipTo")
    service = _remote(server, store)

    service.command(_actor(*_HOUSEHOLD), _device(store), "previous", expects=(_item_now(service, store), "playing"))

    assert server.asked(f"{_PLAYER}/skipTo")[0].query["playQueueItemID"] == "91"
    assert server.asked(f"{_PLAYER}/skipPrevious") == []


@pytest.mark.parametrize(("verb", "started"), [("previous", "901,902,903"), ("next", "903")])
def test_a_neighbour_the_queue_lacks_is_started(server: FakePlex, store: AppStore, verb: str, started: str) -> None:
    """A device that announces no skip still has both."""
    _playing(server, "902", controls="playPause,stop,seekTo")
    _Queue(server, "902")
    service = _remote(server, store)
    remote = service.read_remote(_actor(*_HOUSEHOLD), _device(store))

    assert {"next", "previous"} <= set(remote.controls)
    assert remote.now is not None
    service.command(_actor(*_HOUSEHOLD), _device(store), verb, expects=(remote.now.item, "playing"))

    assert _made(server) == [started]
    assert len(server.asked(f"{_PLAYER}/playMedia")) == 1


def test_a_refused_skip_starts_the_neighbour(server: FakePlex, store: AppStore) -> None:
    """The other way round."""
    _playing(server)
    _Queue(server, "901", "902")
    server.raw(f"{_PLAYER}/skipNext", status=400)
    service = _remote(server, store)

    service.command(_actor(*_HOUSEHOLD), _device(store), "next", expects=(_item_now(service, store), "playing"))

    assert _made(server) == ["902,903"]


def test_at_the_ends_of_the_series_the_button_is_not_offered(server: FakePlex, store: AppStore) -> None:
    """Nothing before the first, nothing after the last."""
    _playing(server, "903")
    _Queue(server, "903")
    service = _remote(server, store)

    controls = service.read_remote(_actor(*_HOUSEHOLD), _device(store)).controls

    assert "next" not in controls and "previous" in controls


def test_an_unanswered_next_is_not_sent_twice(server: FakePlex, store: AppStore) -> None:
    """It may have been done."""
    _playing(server)
    _Queue(server, "901", "902")
    server.raw(f"{_PLAYER}/skipNext", delay=1.5)
    service = _remote(server, store)
    item = _item_now(service, store)

    def press() -> None:
        service.command(_actor(*_HOUSEHOLD), _device(store), "next", expects=(item, "playing"))

    assert _refused(press) is RefusalCode.REMOTE_NO_ANSWER
    assert _refused(press) is RefusalCode.REMOTE_MOVED
    assert len(server.asked(f"{_PLAYER}/skipNext")) == 1


# -- Gaps 7 to 10: the queue --------------------------------------------------------


def _change(service: RemoteService, store: AppStore, act: str, **more: Any) -> Any:
    """Change the queue from the version a screen reads."""
    actor = _actor(*_HOUSEHOLD)
    queue = service.read_remote(actor, _device(store)).queue
    assert queue is not None
    return service.change_queue(actor, _device(store), act=act, expects_version=queue.version, **more)


def test_stop_after_takes_out_what_follows_and_puts_it_back(server: FakePlex, store: AppStore) -> None:
    """The server keeps what it cut, across a restart of the process."""
    queue = _Queue(server, "901", "902", "903")
    service = _remote(server, store)

    cut = _change(service, store, "stopAfter")

    assert queue.keys == ["901"] and cut.queue.stop_after
    back = _change(_remote(server, store), store, "stopAfter", on=False)
    assert queue.keys == ["901", "902", "903"] and not back.queue.stop_after
    assert len(server.asked(f"{_PLAYER}/refreshPlayQueue")) == 2


def test_an_order_is_put_back_after_a_shuffle_and_a_removal(server: FakePlex, store: AppStore) -> None:
    """Named as the screen read it before."""
    queue = _Queue(server, "901", "902", "903", "911")
    service = _remote(server, store)
    before = [one.item for one in service.read_remote(_actor(*_HOUSEHOLD), _device(store)).queue.items]  # type: ignore[union-attr]
    _change(service, store, "move", item=before[3], after=before[0])
    _change(service, store, "remove", item=before[1])
    assert queue.keys == ["901", "911", "903"]

    _change(service, store, "order", items=tuple(before))

    assert queue.keys == ["901", "902", "903", "911"]


def test_add_goes_to_the_end_or_after_what_is_named(server: FakePlex, store: AppStore) -> None:
    """``now.item`` makes it the next one."""
    queue = _Queue(server, "901", "902")
    service = _remote(server, store)

    _change(service, store, "add", ref=_SHOW, season=2, episode=1)
    assert queue.keys == ["901", "902", "903"]
    _change(service, store, "add", ref=_SHOW, season=0, episode=1, after=_item_now(service, store))

    assert queue.keys == ["901", "911", "902", "903"]


def test_a_queue_read_in_part_is_not_reordered_nor_added_to_in_its_middle(server: FakePlex, store: AppStore) -> None:
    """Refused before the first write: the rest of it is not known, and was lost."""
    queue = _Queue(server, "901", "902", *(str(number) for number in range(2000, 2200)))
    service = _remote(server, store)
    before = list(queue.keys)
    seen = [one.item for one in service.read_remote(_actor(*_HOUSEHOLD), _device(store)).queue.items]  # type: ignore[union-attr]

    def put_back() -> None:
        _change(service, store, "order", items=tuple(seen))

    def add_next() -> None:
        _change(service, store, "add", ref=_SHOW, season=2, episode=1, after=_item_now(service, store))

    assert _refused(put_back) is RefusalCode.REMOTE_NOT_ACCEPTED
    assert _refused(add_next) is RefusalCode.REMOTE_NOT_ACCEPTED
    assert queue.keys == before


@pytest.mark.parametrize("order", ["aired", "random"])
def test_a_long_series_makes_a_queue_that_is_read_whole(server: FakePlex, store: AppStore, order: Any) -> None:
    """Fifty episodes at most: every later change is made on all of it."""
    _Queue(server, "901")
    server.json("/playQueues", {"playQueueID": 5, "playQueueVersion": 2, "Metadata": []}, method="POST")
    server.forget("/player/timeline/poll")
    server.raw("/player/timeline/poll", b"<MediaContainer/>")
    server.forget("/library/metadata/900/allLeaves")
    server.json("/library/metadata/900/allLeaves", {"Metadata": [_item(str(3000 + n), 1, n) for n in range(1, 251)]})

    _remote(server, store).play(_actor(*_ALL), _device(store), _SHOW, kind="show", scope="show", order=order)

    [made] = _made(server)
    assert len(set(made.split(","))) == 50


def test_what_is_added_while_it_stops_after_this_one_plays_and_then_it_stops(server: FakePlex, store: AppStore) -> None:
    """The stop moves behind what was added: the screen never says it stops where it goes on."""
    queue = _Queue(server, "901", "902", "903")
    service = _remote(server, store)
    _change(service, store, "stopAfter")

    added = _change(service, store, "add", ref=_SHOW, season=0, episode=1, after=_item_now(service, store))

    assert queue.keys == ["901", "911"] and not added.queue.stop_after
    _playing(server, "911", item=queue.items[1][0])
    service = _remote(server, store)
    assert service.read_remote(_actor(*_HOUSEHOLD), _device(store)).queue.stop_after  # type: ignore[union-attr]
    _change(service, store, "stopAfter", on=False)
    assert queue.keys == ["901", "911", "902", "903"]


def test_a_cut_the_television_does_not_follow_is_put_back(server: FakePlex, store: AppStore) -> None:
    """It would play on from a queue that lost what follows."""
    queue = _Queue(server, "901", "902", "903")
    server.raw(f"{_PLAYER}/refreshPlayQueue", status=400)
    service = _remote(server, store)

    assert _refused(lambda: _change(service, store, "stopAfter")) is RefusalCode.REMOTE_NOT_ACCEPTED

    assert queue.keys == ["901", "902", "903"]
    assert not service.read_remote(_actor(*_HOUSEHOLD), _device(store)).queue.stop_after  # type: ignore[union-attr]


def test_a_queue_is_editable_only_where_the_device_follows_it(server: FakePlex, store: AppStore) -> None:
    """Announced, and not refused since."""
    _Queue(server, "901", "902")
    server.raw(f"{_PLAYER}/refreshPlayQueue", status=400)
    service = _remote(server, store)
    assert service.read_remote(_actor(*_HOUSEHOLD), _device(store)).queue.editable  # type: ignore[union-attr]

    assert _refused(lambda: _change(service, store, "shuffle")) is RefusalCode.REMOTE_NOT_ACCEPTED

    assert not service.read_remote(_actor(*_HOUSEHOLD), _device(store)).queue.editable  # type: ignore[union-attr]
    assert _refused(lambda: _change(service, store, "shuffle")) is RefusalCode.REMOTE_NOT_ACCEPTED


def test_an_ability_refused_is_withdrawn(server: FakePlex, store: AppStore) -> None:
    """``setStreams`` on an application that ignores it: the buttons leave, the rest stays."""
    server.raw(f"{_PLAYER}/setStreams", status=400)
    service = _remote(server, store)
    item = _item_now(service, store)

    assert (
        _refused(
            lambda: service.command(_actor(*_HOUSEHOLD), _device(store), "audio", value=2, expects=(item, "playing"))
        )
        is RefusalCode.REMOTE_NOT_ACCEPTED
    )
    controls = service.read_remote(_actor(*_HOUSEHOLD), _device(store)).controls

    assert "audio" not in controls and "pause" in controls


# -- Gap 5: stills ------------------------------------------------------------------


def test_an_episode_has_a_picture_of_torrentmate_s_own(server: FakePlex, store: AppStore) -> None:
    """Found by the show's id, never its title."""
    service = _remote(server, store)
    service._reads.picture = lambda key: None  # noqa: SLF001 — a Plex that relays pictures
    _Queue(server, "901", "902")

    remote = service.read_remote(_actor(*_HOUSEHOLD), _device(store))

    assert remote.queue is not None
    assert remote.queue.items[1].played.still == "/api/v1/media/tvdb/77/episodes/1/2/still"
    assert remote.queue.items[1].played.provider == "tvdb"


def test_what_the_television_plays_that_is_unknown_draws_a_page_still(server: FakePlex, store: AppStore) -> None:
    """A state never met and an item Plex says nothing of."""
    server.raw(
        "/player/timeline/poll",
        b'<MediaContainer><Timeline type="video" state="loading" controllable="playPause" new="1"/></MediaContainer>',
    )
    service = _remote(server, store)

    remote = service.read_remote(_actor(*_HOUSEHOLD), _device(store))

    assert remote.now is not None and remote.now.state == "buffering"
    assert remote.controls == ("play", "pause")


# -- What is logged, to correct from ------------------------------------------------


def test_answers_and_abilities_are_logged_without_a_title_or_a_name(server: FakePlex, store: AppStore) -> None:
    """What was written from documentation is corrected from what real devices say."""
    service = _remote(server, store)

    with capture_logs() as logged:
        service.command(_actor(*_HOUSEHOLD), _device(store), "pause", expects=(_item_now(service, store), "playing"))

    events = {one["event"]: one for one in logged}
    assert {"remote.device_abilities", "remote.command_answer"} <= set(events)
    assert events["remote.command_answer"]["answer"] == "accepted"
    assert "controllable" in events["remote.device_abilities"]
    written = repr(logged)
    assert "Living room" not in written and "Alex" not in written and "owner-token" not in written


@pytest.mark.parametrize(("heard", "said"), [("playing", "playing"), ("buffering", "playing"), ("paused", "paused")])
def test_the_list_says_whether_a_television_plays_or_is_paused(
    server: FakePlex, store: AppStore, heard: str, said: str
) -> None:
    """The card of « Lecture » wears it; a player waiting for data is playing."""
    with store.immediate():
        store.playback._conn.execute("UPDATE playback_now SET state = ?", (heard,))

    [one] = _remote(server, store).read_devices(_actor(*_HOUSEHOLD))

    assert one.playing_state == said


def test_one_episode_played_is_followed_by_those_aired_after_it(server: FakePlex, store: AppStore) -> None:
    """The triangle of an episode starts it, and the series goes on; « stop after this one » is what ends it."""
    _Queue(server, "901", "902")
    server.json("/playQueues", {"playQueueID": 5, "playQueueVersion": 2, "Metadata": []}, method="POST")
    server.forget("/player/timeline/poll")
    server.raw("/player/timeline/poll", b"<MediaContainer/>")

    _remote(server, store).play(_actor(*_ALL), _device(store), _SHOW, kind="show", scope="episode", season=1, episode=1)

    [made] = [one for one in server.asked("/playQueues") if one.method == "POST"]
    assert unquote(made.query["uri"]).rsplit("/", 1)[1].split(",") == ["901", "902", "903"]

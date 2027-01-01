"""What the watcher keeps of the downloads under way, and when it says that something moved."""

from __future__ import annotations

from collections.abc import Collection, Iterator
from contextlib import nullcontext
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.download_readings import (
    NEVER_LISTED_AFTER_S,
    DownloadReader,
    DownloadReading,
    DownloadStanding,
    standing_of,
)
from personalscraper.acquire.events import DownloadsMoved
from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem
from personalscraper.core import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

_HASH = "a" * 40
_NOW = 1_790_000_000.0


class _Client:
    """The download client: what it lists, or its silence. It has no verb: nothing here can act on a torrent."""

    def __init__(self) -> None:
        """List nothing."""
        self.items: dict[str, object] = {}
        self.silent = False
        self.asked = 0
        self.others = {f"{one:040x}" for one in range(20)}

    def every(self) -> set[str]:
        """Answer every torrent held, other people's included.

        Returns:
            Their hashes.
        """
        return self.others | self.items.keys()

    def listed(self, hashes: Collection[str]) -> dict[str, object]:
        """Answer the torrents held among *hashes*.

        Args:
            hashes: The hashes asked.

        Returns:
            Them.

        Raises:
            ApiError: The client is silent.
        """
        self.asked += 1
        if self.silent:
            raise ApiError(provider="torrent", http_status=0, message="silent")
        return {key: item for key, item in self.items.items() if key in hashes}


def _item(progress: float, state: str = "downloading", error: TorrentErrorCode | None = None) -> TorrentItem:
    """A torrent of the client.

    Args:
        progress: Its progress.
        state: Its state, in the client's own word.
        error: Its error, if any.

    Returns:
        It.
    """
    return TorrentItem(
        hash=_HASH, name="An.Invented.Show.S01", size_bytes=1, progress=progress, state=state, error_code=error
    )


class _World:
    """A store holding one season grabbed, the client, and what the bus said."""

    def __init__(self, store: ConcreteAcquireStore) -> None:
        """Grab the season.

        Args:
            store: The store.
        """
        self.store, self.client, self.said, self.coming = store, _Client(), 0, 0
        bus = EventBus()
        bus.subscribe(DownloadsMoved, self._count)
        ref = MediaRef(tvdb_id=99)
        follow = store.follow.add(FollowedSeries(media_ref=ref, title="An Invented Show", added_at=1))
        self.wanted_id = store.wanted.add(
            WantedItem(media_ref=ref, kind="season", status="pending", enqueued_at=1, followed_id=follow, season=1)
        )
        store.wanted.mark_grabbed(self.wanted_id, _HASH)
        self._reader = DownloadReader(lambda: nullcontext(store), self.client.listed, self.client.every, bus)

    def settled(self) -> None:
        """Have the client answer for long enough that it has loaded its torrents."""
        self.at(-10)

    def _count(self, event: DownloadsMoved) -> None:
        """Count one event, and whether it says that what comes changed.

        Args:
            event: It.
        """
        self.said += 1
        self.coming += event.coming

    def at(self, minute: float) -> DownloadReading | None:
        """Run the cycle of a minute.

        Args:
            minute: How many minutes after the first cycle.

        Returns:
            What is held of the torrent after it.
        """
        self.said = self.coming = 0
        self._reader.tick(_NOW + 60 * minute)
        return self.store.download_readings.get(_HASH)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """The store on disk, closed after the test."""
    store = ConcreteAcquireStore(tmp_path / "acquire.db")
    yield _World(store)
    store.close()


@pytest.mark.parametrize(
    ("state", "standing"),
    [
        ("downloading", DownloadStanding.RUNNING),
        ("forcedDL", DownloadStanding.RUNNING),
        ("pausedDL", DownloadStanding.PAUSED),
        ("stoppedDL", DownloadStanding.PAUSED),
        ("queuedDL", DownloadStanding.QUEUED),
        ("stalledDL", DownloadStanding.STILL),
        ("metaDL", DownloadStanding.STILL),
    ],
)
def test_each_word_of_the_client_reads_as_one_standing(state: str, standing: DownloadStanding) -> None:
    """QBittorrent 4 says ``pausedDL`` where 5 says ``stoppedDL``: both are a pause."""
    assert standing_of(_item(0.4, state)) is standing


def test_a_torrent_in_error_is_broken_whatever_its_state() -> None:
    """Its error outranks the state's word."""
    assert standing_of(_item(0.4, "error", TorrentErrorCode.CLIENT_ERROR)) is DownloadStanding.BROKEN


def test_a_download_that_gains_a_percent_is_said_and_one_that_gains_less_is_not(world: _World) -> None:
    """The figure a screen shows is a whole percent: an event for less would re-read every screen for nothing."""
    world.client.items[_HASH] = _item(0.401)
    world.at(0)
    assert world.said == 1

    world.client.items[_HASH] = _item(0.405)
    reading = world.at(1)
    assert (world.said, reading and reading.progress) == (0, 0.401), "nothing said, nothing written"

    world.client.items[_HASH] = _item(0.412)
    world.at(2)
    assert world.said == 1


def test_a_download_is_read_every_ten_seconds_and_a_client_with_nothing_to_send_at_leisure(world: _World) -> None:
    """One call each ten seconds while it comes; one a minute once it is whole."""
    for tenth in range(7):
        world.client.items[_HASH] = _item(0.1 * tenth)
        world.at(tenth / 6)
        assert (world.client.asked, world.said) == (tenth + 1, 1)

    world.client.items[_HASH] = _item(1.0)
    world.at(8 / 6)
    asked = world.client.asked
    for tenth in range(9, 14):
        world.at(tenth / 6)
    assert world.client.asked == asked
    world.at(14 / 6)
    assert world.client.asked == asked + 1


def test_answers_closer_than_a_minute_prove_no_more_than_one(world: _World) -> None:
    """Another download keeps the client asked every ten seconds: neither « removed » nor « still » comes sooner."""
    other = "b" * 40
    ref = MediaRef(tvdb_id=98)
    follow = world.store.follow.add(FollowedSeries(media_ref=ref, title="Another", added_at=1))
    row = WantedItem(media_ref=ref, kind="season", status="pending", enqueued_at=1, followed_id=follow, season=1)
    world.store.wanted.mark_grabbed(world.store.wanted.add(row), other)
    world.client.items |= {_HASH: _item(0.4), other: _item(0.4)}
    world.settled()
    world.client.items[other] = _item(0.4, "stalledDL")
    world.at(0)
    del world.client.items[_HASH]
    for tenth in range(1, 7):
        gone = world.at(tenth / 6)
        still = world.store.download_readings.get(other)
        assert gone is not None and gone.removed_at is None
        assert still is not None and still.state == ("still" if tenth == 6 else "running")
    gone = world.at(7 / 6)
    assert gone is not None and (gone.missed_at, gone.removed_at) == (_NOW + 10, _NOW + 70)
    assert world.client.asked == 9


def test_a_silence_is_dated_from_the_last_answer_even_one_that_wrote_nothing(world: _World) -> None:
    """The last answer wrote nothing, the figure being the same: the silence still begins there."""
    world.client.items[_HASH] = _item(0.4)
    world.at(0)
    world.at(3)
    world.client.silent = True
    reading = world.at(4)
    assert reading is not None and reading.answered_at == _NOW + 180


def test_a_removal_is_said_at_the_second_answer_without_the_torrent_never_at_the_first(world: _World) -> None:
    """Dated from the first; the row keeps its torrent: the engine's own two readings decide a new search."""
    world.client.items[_HASH] = _item(0.4)
    world.settled()
    world.at(0)
    del world.client.items[_HASH]

    first = world.at(1)
    assert first is not None and (first.removed_at, world.said) == (None, 0)

    second = world.at(2)
    assert second is not None and second.missed_at == _NOW + 60 and second.removed_at == _NOW + 120
    assert world.said == 1

    row = world.store.wanted.get(world.wanted_id)
    assert row is not None and (row.status, row.grabbed_hash) == ("grabbed", _HASH)


def test_a_removal_starts_the_reconciliation_s_count_and_a_return_ends_it(world: _World) -> None:
    """From the first answer without it; an earlier count of the reconciliation's own is left as it is."""
    marks = lambda: world.store.watch.get_marks("absent_since:")  # noqa: E731 — read at each step
    world.client.items[_HASH] = item = _item(0.4)
    world.settled()
    world.at(0)
    del world.client.items[_HASH]
    world.at(1)
    assert marks() == {}, "one answer proves nothing"
    world.at(2)
    assert marks() == {_HASH: _NOW + 60}
    world.client.items[_HASH] = item
    world.at(3)
    assert marks() == {}

    world.store.watch.set_marks("absent_since:", {_HASH: 5.0})
    del world.client.items[_HASH]
    world.at(4)
    world.at(5)
    assert marks() == {_HASH: 5.0}


def test_a_torrent_back_after_one_absence_starts_the_count_again(world: _World) -> None:
    """Two in a ROW: absent, listed, absent proves nothing."""
    world.client.items[_HASH] = item = _item(0.4)
    world.settled()
    world.at(0)
    del world.client.items[_HASH]
    world.at(1)
    world.client.items[_HASH] = item
    world.at(2)
    del world.client.items[_HASH]

    reading = world.at(3)

    assert reading is not None and reading.removed_at is None


def test_a_client_that_does_not_answer_removes_nothing_and_keeps_the_last_state(world: _World) -> None:
    """Its silence is said once when it begins and once when it ends."""
    world.client.items[_HASH] = _item(0.4)
    before = world.at(0)
    world.client.silent = True

    assert [(world.at(minute), world.said) for minute in (1, 2, 3)] == [(before, 1), (before, 0), (before, 0)]

    world.client.silent = False
    world.at(4)
    assert world.said == 1


_ALL = {f"{one:040x}" for one in range(20)}


@pytest.mark.parametrize(
    "loaded",
    [
        pytest.param([set(), set(), set(), set()], id="empty"),
        pytest.param([set(sorted(_ALL)[:count]) for count in (3, 9, 15, 19)], id="bit-by-bit"),
        pytest.param([set(sorted(_ALL)[:12])] * 4, id="stuck-half-way"),
    ],
)
@pytest.mark.parametrize("silent", [True, False], ids=["seen-silent", "restarted-between-two-looks"])
def test_a_client_that_starts_never_reads_as_a_removal(world: _World, loaded: list[set[str]], silent: bool) -> None:
    """It answers before it has loaded its torrents, one look a minute: none of them was removed."""
    world.client.items[_HASH] = item = _item(0.4)
    world.settled()
    world.at(0)
    del world.client.items[_HASH]
    world.client.silent = silent
    world.at(1)
    world.client.silent = False
    for minute, others in enumerate(loaded, start=2):
        world.client.others = others
        assert (reading := world.at(minute)) is not None and reading.removed_at is None

    world.client.others, world.client.items[_HASH] = _ALL, item
    assert (reading := world.at(7)) is not None and (reading.missed_at, reading.removed_at) == (None, None)


def test_a_torrent_removed_while_the_client_was_silent_is_said_after_the_longer_proof(world: _World) -> None:
    """Thirty minutes of answers without it, its whole list loaded."""
    world.client.items[_HASH] = _item(0.4)
    world.settled()
    world.client.silent = True
    world.at(0)
    del world.client.items[_HASH]
    world.client.silent = False
    world.at(1)
    assert (reading := world.at(30)) is not None and reading.removed_at is None
    assert (reading := world.at(31)) is not None and reading.removed_at is not None


def test_a_torrent_never_listed_is_given_the_time_a_new_one_takes(world: _World) -> None:
    """A torrent just added is listed late: two early absences say nothing."""
    world.at(0)
    assert (reading := world.at(1)) is not None and reading.removed_at is None
    assert (reading := world.at(NEVER_LISTED_AFTER_S / 60)) is not None and reading.removed_at is not None


def test_a_standstill_keeps_its_beginning_until_something_arrives(world: _World) -> None:
    """Since the first reading; a percent gained dates it anew, a transfer ends it."""
    world.client.items[_HASH] = _item(0.4, "stalledDL")
    world.at(0)
    reading = world.at(5)
    assert reading is not None and reading.still_since == _NOW

    world.client.items[_HASH] = _item(0.5, "stalledDL")
    reading = world.at(6)
    assert reading is not None and (reading.state, reading.still_since) == ("running", None)
    reading = world.at(7)
    assert reading is not None and (reading.state, reading.still_since) == ("still", _NOW + 360)

    world.client.items[_HASH] = _item(0.5)
    reading = world.at(8)
    assert reading is not None and reading.still_since is None


def test_a_row_that_let_its_torrent_go_leaves_no_reading_and_asks_the_client_nothing(world: _World) -> None:
    """A reading outliving its row would say the former torrent's end over the next one."""
    world.client.items[_HASH] = _item(0.4)
    world.at(0)
    asked = world.client.asked
    assert world.store.wanted.requeue_missing(world.wanted_id)

    assert world.at(1) is None
    assert world.client.asked == asked


def test_a_look_that_fails_never_stops_the_watch(world: _World) -> None:
    """The supervisor's loop goes on, the next cycle reads again."""
    world.store.close()

    def refuse() -> nullcontext[ConcreteAcquireStore]:
        raise RuntimeError("store")

    DownloadReader(refuse, world.client.listed, world.client.every, EventBus()).tick(_NOW)


def test_only_a_removal_and_a_return_say_that_what_comes_changed(world: _World) -> None:
    """The figures are read again then, and not at each percent, pause or silence."""
    world.client.items = {_HASH: _item(0.1)}
    world.settled()
    for minute, item in enumerate((_item(0.2), _item(0.3), _item(0.3, "pausedDL"))):
        world.client.items = {_HASH: item}
        world.at(minute)
        assert (world.said, world.coming) == (1, 0)
    world.client.items = {}
    told = [(world.at(3 + step), world.coming)[1] for step in range(20)]
    reading = world.store.download_readings.get(_HASH)
    assert reading is not None and reading.removed_at is not None
    assert sum(told) == 1

    world.client.items = {_HASH: _item(0.3)}
    world.at(30)

    assert (world.said, world.coming) == (1, 1)


def test_a_torrent_added_by_hand_is_said_at_the_next_look(world: _World) -> None:
    """No request holds it, so no reading does: « Trackers » said « Rien en cours » until the watcher's poll."""
    world.settled()
    world.at(0)
    world.client.others = world.client.others | {"c" * 40}

    world.at(1 / 6)

    assert world.said == 1
    world.at(2 / 6)
    assert world.said == 0

    world.client.others = world.client.others | {"d" * 40}
    world.at(2 / 6 + 1 / 60)
    assert world.said == 0, "the client's list is asked every ten seconds, not at every turn of the loop"

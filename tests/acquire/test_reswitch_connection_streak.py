"""A stalled download is replaced only when the client's connection was seen up for a whole deadline (row 732).

Two passes are hours apart. An outage that began and ended between them stalls a lone download for a time no
pass read: the second pass reads the client connected and another torrent transferring, and replaced the
download for it. A frequent reader (the supervisor's watch cadence) records the connection; the pass reads
its streak.
"""

from __future__ import annotations

from personalscraper.acquire._reswitch import DEFAULT_DEAD_AFTER_S, record_client_connection
from personalscraper.acquire._stall_watch import CONNECTION_READ_GAP_S
from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.core.event_bus import EventBus
from tests.acquire.test_reswitch import (  # noqa: F401 — the fixtures are used by name
    _NOW,
    _bus_capturing,
    _Journal,
    _ListingClient,
    _lone_broken_past_deadline,
    _positive_readings,
    reswitch_stalled,
    store,
)

_MINUTE = 60


def _read_every_minute(store_: ConcreteAcquireStore, start: float, end: float, *, up: bool = True) -> None:
    """Record the frequent reader's reads from *start* to *end*, one a minute."""
    at = int(start)
    while at <= end:
        store_.stall_watch.record_connection(at, up)
        at += _MINUTE


def test_an_outage_that_ended_minutes_before_the_pass_replaces_nothing(store: ConcreteAcquireStore) -> None:  # noqa: F811
    """The connection came back ten minutes ago: the stall may be the outage's, the lone grab stays."""
    rowid, item = _lone_broken_past_deadline(store, "lone0001")
    _read_every_minute(store, _NOW - 4 * 3_600, _NOW - 40 * _MINUTE)
    _read_every_minute(store, _NOW - 39 * _MINUTE, _NOW - 11 * _MINUTE, up=False)
    _read_every_minute(store, _NOW - 10 * _MINUTE, _NOW)
    client = _ListingClient([item])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.withheld == "connection_recent" and summary.reswitched == 0
    assert client.deleted == [] and seen == []
    assert store.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]
    # The marks are kept and dated now: a full deadline is counted from this pass.
    mark = store.stall_watch.get("lone0001")
    assert mark is not None and mark.stalled_since == int(_NOW)


def test_a_connection_up_for_a_whole_deadline_lets_the_pass_judge(store: ConcreteAcquireStore) -> None:  # noqa: F811
    """Every read of the last deadline found the connection up: the lone grab is replaced as before."""
    _rowid, item = _lone_broken_past_deadline(store, "lone0002")
    _read_every_minute(store, _NOW - DEFAULT_DEAD_AFTER_S - 5 * _MINUTE, _NOW)

    summary = reswitch_stalled(
        store, _ListingClient([item]), _NOW, event_bus=EventBus(), scope=None, journal=_Journal([])
    )

    assert summary.withheld is None and summary.reswitched == 1


def test_a_reader_that_stopped_reading_proves_no_streak(store: ConcreteAcquireStore) -> None:  # noqa: F811
    """The last read is older than the gap two reads may have: nothing is known since, nothing is replaced."""
    _rowid, item = _lone_broken_past_deadline(store, "lone0003")
    _read_every_minute(store, _NOW - 6 * 3_600, _NOW - CONNECTION_READ_GAP_S - _MINUTE)

    summary = reswitch_stalled(
        store, _ListingClient([item]), _NOW, event_bus=EventBus(), scope=None, journal=_Journal([])
    )

    assert summary.withheld == "connection_recent" and summary.reswitched == 0


def test_with_no_frequent_reader_the_pass_judges_as_it_did(store: ConcreteAcquireStore) -> None:  # noqa: F811
    """No reader ever recorded the connection (a command run with no supervisor): the pass's own reading decides."""
    _rowid, item = _lone_broken_past_deadline(store, "lone0004")

    summary = reswitch_stalled(
        store, _ListingClient([item]), _NOW, event_bus=EventBus(), scope=None, journal=_Journal([])
    )

    assert summary.reswitched == 1


def test_a_reader_silent_for_a_whole_deadline_is_no_reader(store: ConcreteAcquireStore) -> None:  # noqa: F811
    """A supervisor that read once and was stopped long ago: a pass run by hand judges as with no reader.

    Its last read is older than the deadline the pass judges: it recorded nothing of that time, which is
    the case of a command run with no supervisor, not a streak that ended.
    """
    _rowid, item = _lone_broken_past_deadline(store, "lone0005")
    _read_every_minute(store, _NOW - 3 * 86_400, _NOW - 2 * 86_400)

    summary = reswitch_stalled(
        store, _ListingClient([item]), _NOW, event_bus=EventBus(), scope=None, journal=_Journal([])
    )

    assert summary.withheld is None and summary.reswitched == 1


def test_a_slow_watch_cadence_still_carries_the_streak(store: ConcreteAcquireStore) -> None:  # noqa: F811
    """``watch.poll_interval_s`` may be an hour: reads an hour apart, all up, are one streak, and the pass judges."""
    _rowid, item = _lone_broken_past_deadline(store, "lone0006")
    client = _ListingClient([item])
    at = _NOW - 6 * 3_600
    while at <= _NOW:
        record_client_connection(store, client, at, cadence_s=3_600)
        at += 3_600

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert store.stall_watch.connection_streak() == (int(_NOW), int(_NOW - 6 * 3_600))
    assert summary.withheld is None and summary.reswitched == 1


def test_a_slow_reader_whose_streak_is_young_still_withholds(store: ConcreteAcquireStore) -> None:  # noqa: F811
    """The gap follows the cadence, the deadline does not: a streak an hour old replaces nothing."""
    _rowid, item = _lone_broken_past_deadline(store, "lone0007")
    client = _ListingClient([item])
    record_client_connection(store, _ListingClient([], connection="disconnected"), _NOW - 2 * 3_600, cadence_s=3_600)
    record_client_connection(store, client, _NOW - 3_600, cadence_s=3_600)
    record_client_connection(store, client, _NOW, cadence_s=3_600)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "connection_recent" and summary.reswitched == 0


class TestTheStreak:
    """What the frequent reader records."""

    def test_reads_close_together_carry_one_streak(self, store: ConcreteAcquireStore) -> None:  # noqa: F811
        """The streak starts at the first read up and holds while the reads follow one another."""
        store.stall_watch.record_connection(1_000, True)
        store.stall_watch.record_connection(1_060, True)
        assert store.stall_watch.connection_streak() == (1_060, 1_000)

    def test_a_read_down_ends_the_streak_and_the_next_up_starts_one(self, store: ConcreteAcquireStore) -> None:  # noqa: F811
        """Down: no streak. Up again: a streak from that read."""
        store.stall_watch.record_connection(1_000, True)
        store.stall_watch.record_connection(1_060, False)
        assert store.stall_watch.connection_streak() == (1_060, None)
        store.stall_watch.record_connection(1_120, True)
        assert store.stall_watch.connection_streak() == (1_120, 1_120)

    def test_a_silence_longer_than_the_gap_starts_the_streak_again(self, store: ConcreteAcquireStore) -> None:  # noqa: F811
        """What no read covered is not known up."""
        store.stall_watch.record_connection(1_000, True)
        store.stall_watch.record_connection(1_000 + CONNECTION_READ_GAP_S + 1, True)
        assert store.stall_watch.connection_streak() == (1_001 + CONNECTION_READ_GAP_S, 1_001 + CONNECTION_READ_GAP_S)

    def test_the_reader_records_what_the_client_says(self, store: ConcreteAcquireStore) -> None:  # noqa: F811
        """Connected is up; disconnected, or a read that raises, is not."""
        record_client_connection(store, _ListingClient([]), 1_000)
        assert store.stall_watch.connection_streak() == (1_000, 1_000)
        record_client_connection(store, _ListingClient([], connection="disconnected"), 1_060)
        assert store.stall_watch.connection_streak() == (1_060, None)
        record_client_connection(store, _ListingClient([], connection=RuntimeError("down")), 1_120)
        assert store.stall_watch.connection_streak() == (1_120, None)

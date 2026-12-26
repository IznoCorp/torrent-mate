"""The ratio module's arithmetic (form B, parts 2 and 4), case by case. Every figure is invented."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from personalscraper.acquire.ratio_cost import (
    CountedDownload,
    GrabCost,
    RatioCost,
    RecentUpload,
    TorrentUpload,
    UploadPoint,
    UploadReading,
    counted_by_tracker,
    local_day,
    next_reading,
    period_start,
    recent_upload,
)
from personalscraper.api.tracker._base import parse_download_factor

_DAY = 86_400
_NOW = 1_800_000_000
_ADDED = _NOW - 30 * _DAY


def _at(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    """Name an instant by its Paris wall clock.

    Args:
        year: The year.
        month: The month.
        day: The day.
        hour: The hour.
        minute: The minute.

    Returns:
        Unix epoch seconds.
    """
    return int(datetime(year, month, day, hour, minute, tzinfo=ZoneInfo("Europe/Paris")).timestamp())


def _reading(counter: int, *, added_at: int | None = _ADDED, tracker: str | None = "c411") -> UploadReading:
    """Build one reading of the client.

    Args:
        counter: What its counter says.
        added_at: When it says the torrent was added.
        tracker: The tracker it runs on.

    Returns:
        The reading.
    """
    return UploadReading("a" * 40, "Invented.Release", tracker, 1_000, added_at, counter)


@pytest.mark.parametrize(
    ("raw", "factor"),
    [
        ("0", 0.0),
        (0, 0.0),
        ("0.5", 0.5),
        (0.75, 0.75),
        ("1", 1.0),
        (None, None),
        ("", None),
        ("free", None),
        (-1, None),
        ("nan", None),
        ("inf", None),
        (False, None),
    ],
)
def test_a_factor_the_tracker_does_not_state_is_unknown_never_nil(raw: object, factor: float | None) -> None:
    """Only a stated 0 is 0."""
    assert parse_download_factor(raw) == factor


@pytest.mark.parametrize(
    ("size", "factor", "cost"),
    [(1_000, 1.0, 1_000), (1_000, 0.5, 500), (1_001, 0.5, 500), (1_000, 0.0, 0), (1_000, None, None)],
    ids=["counted", "silverleech", "rounded", "freeleech", "not_stated"],
)
def test_a_cost_is_the_size_times_the_factor(size: int, factor: float | None, cost: int | None) -> None:
    """An unstated factor makes the cost unknown."""
    assert RatioCost(size, factor).cost_bytes == cost


def test_an_unstated_size_makes_a_counted_cost_unknown_and_leaves_a_free_one_nil() -> None:
    """A size of 0 is a tracker that stated none; free costs nothing whatever the size."""
    assert RatioCost(0, 1.0).cost_bytes is None
    assert RatioCost(0, 0.0).cost_bytes == 0


def test_the_counted_download_is_totalled_by_tracker_with_the_unknown_apart() -> None:
    """A free grab counts 0, an unknown one is counted as a grab whose cost is not in the total."""
    grabs = [
        GrabCost("a", 1, "c411", RatioCost(1_000, 1.0)),
        GrabCost("b", 2, "c411", RatioCost(4_000, 0.0)),
        GrabCost("c", 3, "c411", RatioCost(2_000, None)),
        GrabCost("d", 4, "v3x", RatioCost(3_000, 0.5)),
    ]

    assert counted_by_tracker(grabs) == {
        "c411": CountedDownload(grabs=3, taken_bytes=7_000, counted_bytes=1_000, unknown_grabs=1),
        "v3x": CountedDownload(grabs=1, taken_bytes=3_000, counted_bytes=1_500, unknown_grabs=0),
    }
    assert counted_by_tracker([]) == {}


def test_a_day_starts_at_local_midnight() -> None:
    """23:59 and 00:00 in Paris are two days, though one in UTC."""
    assert local_day(_at(2026, 7, 2, 0, 0)).isoformat() == "2026-07-02"
    assert local_day(_at(2026, 7, 2, 0, 0) - 1).isoformat() == "2026-07-01"


def test_a_period_starts_at_local_midnight_through_a_clock_change() -> None:
    """Seven days, today included; the week the clocks go back is an hour longer than seven times 24 h."""
    assert period_start(_at(2026, 7, 10, 15), 7) == _at(2026, 7, 4)
    assert period_start(_at(2026, 7, 10, 15), 1) == _at(2026, 7, 10)
    # The clocks go back on 25 October 2026.
    start = period_start(_at(2026, 10, 28), 7)
    assert start == _at(2026, 10, 22)
    assert _at(2026, 10, 28) - start == 6 * _DAY + 3_600


def test_the_first_reading_takes_the_clients_counter_whole() -> None:
    """The client counts since its add, so what was sent before the first sweep is not lost."""
    kept = next_reading(None, _reading(700), _NOW)

    assert (kept.uploaded_bytes, kept.first_added_at, kept.sampled_at) == (700, _ADDED, _NOW)


@pytest.mark.parametrize(
    ("counter", "added_at", "total"),
    [
        (900, _ADDED, 900),
        (700, _ADDED, 700),
        (50, _ADDED + _DAY, 750),
        (900, _ADDED + _DAY, 1_600),
        (600, _ADDED, 700),
        (600, None, 700),
    ],
    ids=["grew", "still", "added_again", "added_again_and_past_it", "restored_older", "add_not_said"],
)
def test_a_later_reading_adds_what_was_sent_since(counter: int, added_at: int | None, total: int) -> None:
    """A counter started again by a new add counts whole; one that dips with no new add adds nothing."""
    held = next_reading(None, _reading(700), _NOW)

    kept = next_reading(held, _reading(counter, added_at=added_at), _NOW + _DAY)

    assert kept.uploaded_bytes == total
    assert kept.first_added_at == _ADDED, "the first add stays"
    assert kept.reading.counter_bytes == counter, "the next reading is compared with this one"


def test_a_dip_is_counted_from_there_on() -> None:
    """After a counter restored from an older state, what is sent next is added once."""
    held = next_reading(next_reading(None, _reading(700), _NOW), _reading(600), _NOW + 1)

    assert next_reading(held, _reading(650), _NOW + 2).uploaded_bytes == 750


def test_a_tracker_or_a_date_not_reported_this_time_is_kept() -> None:
    """An unregistered torrent loses its tracker in the client; its yield stays its tracker's."""
    held = next_reading(None, _reading(1), _NOW)

    kept = next_reading(held, _reading(1, added_at=None, tracker=None), _NOW + 1)

    assert (kept.reading.tracker, kept.reading.added_at) == ("c411", _ADDED)


def _upload(uploaded: int, *, added_days_ago: float | None = 30) -> TorrentUpload:
    """Build what is kept of a torrent last read at :data:`_NOW`.

    Args:
        uploaded: What it sent since its first add.
        added_days_ago: When it was first added, ``None`` when the client never said.

    Returns:
        The torrent.
    """
    first = None if added_days_ago is None else int(_NOW - added_days_ago * _DAY)
    return TorrentUpload(_reading(uploaded), first, uploaded, _NOW)


def _days(*points: tuple[float, int]) -> list[UploadPoint]:
    """Build daily readings.

    Args:
        *points: How many days ago, and what had been sent then.

    Returns:
        The readings, oldest first.
    """
    return [UploadPoint(int(_NOW - ago * _DAY), sent) for ago, sent in points]


@pytest.mark.parametrize(
    ("upload", "days", "recent"),
    [
        (_upload(900), _days((9, 100), (8, 200), (7, 300), (6, 400), (0, 900)), (7, 600)),
        (_upload(900), _days((12, 100), (3, 800), (0, 900)), (12, 800)),
        (_upload(900), _days((3, 500), (0, 900)), (3, 400)),
        (_upload(900, added_days_ago=4), _days((3, 500), (0, 900)), (4, 900)),
        (_upload(900, added_days_ago=0.5), _days((0, 900)), None),
        (_upload(900), _days((0, 900)), None),
        (_upload(900, added_days_ago=None), _days((2, 850), (0, 900)), (2, 50)),
        (_upload(500), _days((7, 500), (0, 500)), (7, 0)),
        (_upload(500), [], None),
    ],
    ids=[
        "seven_days",
        "a_gap_lengthens_the_period",
        "a_short_history_says_its_length",
        "a_young_torrent_is_read_since_its_add",
        "under_a_day",
        "one_reading_of_an_old_torrent",
        "add_never_said",
        "nothing_sent_is_a_measured_zero",
        "no_daily_reading",
    ],
)
def test_the_recent_upload_says_the_period_it_rests_on(
    upload: TorrentUpload, days: list[UploadPoint], recent: tuple[int, int] | None
) -> None:
    """The figure always comes with its real period, and too short a history gives none."""
    expected = None if recent is None else RecentUpload(recent[0] * _DAY, recent[1])

    assert recent_upload(upload, days) == expected

"""The ledger's arithmetic: days, trend, thresholds, and what is unknown (IMPLEMENTATION.md § 5, form B part 1).

Every figure is invented. The instants are written as Paris wall-clock times, so the day boundaries and the
two days the clock changes are read in the calendar the ledger cuts.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from personalscraper.acquire.domain import TrackerDay, TrackerObservation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.trackers.ledger import (
    DayState,
    LedgerRead,
    LedgerTrend,
    Outlook,
    RoomUnknownReason,
    ThresholdKind,
    TrackerLedger,
    fold_days,
    fresh_days,
    threshold_of,
    trend_of,
)
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config

_ZONE = ZoneInfo("Europe/Paris")
_GIB = 1024**3
_DAY = 86_400


def _at(text: str) -> int:
    """Read a Paris wall-clock time.

    Args:
        text: ``YYYY-MM-DD HH:MM``.

    Returns:
        Unix epoch seconds.
    """
    return int(datetime.fromisoformat(text).replace(tzinfo=_ZONE).timestamp())


def _read(at: str | int, up: int, down: int, **extra: object) -> TrackerObservation:
    """Build a reading; its ratio is Upload over Download unless given.

    Args:
        at: Its Paris wall-clock time, or its epoch.
        up: The Upload counter.
        down: The Download counter.
        **extra: Fields to override.

    Returns:
        The reading.
    """
    fields: dict[str, object] = {"ratio": up / down if down else None, "ratio_infinite": down == 0}
    fields.update(extra)
    when = _at(at) if isinstance(at, str) else at
    return TrackerObservation("v3x", when, up, down, **fields)  # type: ignore[arg-type]


def _hourly(start: str, hours: int, up: int = 0, down: int = 0, base: tuple[int, int] = (1_000, 500)) -> list:  # type: ignore[type-arg]
    """Build hourly readings that move at a steady rate.

    Args:
        start: The first reading's Paris wall-clock time.
        hours: How many hours after it the last one stands.
        up: Bytes uploaded each hour.
        down: Bytes downloaded each hour.
        base: The two counters at the first reading.

    Returns:
        The readings.
    """
    first = _at(start)
    return [_read(first + 3600 * n, base[0] + up * n, base[1] + down * n) for n in range(hours + 1)]


class TestFoldDays:
    """Readings into Paris calendar days."""

    def test_a_volume_is_the_difference_between_counters_and_falls_on_the_later_reading_s_day(self) -> None:
        """The step across midnight goes to the day it ends on."""
        days = fold_days(
            [
                _read("2026-03-02 23:10", 100, 10),
                _read("2026-03-03 00:10", 130, 14),
                _read("2026-03-03 23:10", 200, 20),
            ]
        )
        assert [(day.day, day.uploaded_delta, day.downloaded_delta) for day in days] == [
            ("2026-03-02", None, None),
            ("2026-03-03", 100, 10),
        ]
        assert [day.from_start for day in days] == [False, True]

    def test_the_day_is_cut_at_the_operator_s_midnight_not_in_utc(self) -> None:
        """A quarter past midnight in Paris is still the day before in UTC."""
        (day,) = fold_days([_read("2026-07-10 00:15", 1, 1)])
        assert day.day == "2026-07-10"

    @pytest.mark.parametrize(
        ("eve", "changing", "hours"), [("2026-03-28", "2026-03-29", 23), ("2026-10-24", "2026-10-25", 25)]
    )
    def test_the_days_the_clock_changes_hold_their_own_hours(self, eve: str, changing: str, hours: int) -> None:
        """23 hours in March and 25 in October: a steady hourly rate moves that many times it."""
        days = fold_days(_hourly(f"{eve} 00:00", 24 + hours - 1, up=10, down=1))
        assert days[1].day == changing
        assert (days[1].uploaded_delta, days[1].downloaded_delta) == (10 * hours, hours)

    def test_a_day_that_moved_nothing_is_measured_at_zero(self) -> None:
        """Zero is a measure, None is not."""
        days = fold_days(_hourly("2026-03-02 22:00", 20))
        assert (days[1].uploaded_delta, days[1].downloaded_delta) == (0, 0)

    def test_a_gap_over_midnight_is_given_to_neither_day(self) -> None:
        """Nothing says how what moved from 20:00 to 09:00 was shared between the two days."""
        days = fold_days(
            [
                _read("2026-03-02 19:00", 100, 10),
                _read("2026-03-02 20:00", 110, 11),
                _read("2026-03-03 09:00", 500, 90),
                _read("2026-03-03 10:00", 505, 92),
            ]
        )
        assert [(day.uploaded_delta, day.downloaded_delta) for day in days] == [(10, 1), (5, 2)]
        assert not days[1].from_start

    def test_a_gap_inside_a_day_is_that_day_s(self) -> None:
        """The counters are cumulative: whatever the hour, it moved that day."""
        days = fold_days(
            [
                _read("2026-03-02 23:30", 100, 10),
                _read("2026-03-03 00:30", 101, 10),
                _read("2026-03-03 23:30", 400, 40),
            ]
        )
        assert (days[1].uploaded_delta, days[1].downloaded_delta) == (300, 30)

    def test_a_counter_that_goes_down_is_no_volume(self) -> None:
        """An account reset: the step is left out, what follows it is counted."""
        days = fold_days(
            [
                _read("2026-03-03 09:00", 900, 300),
                _read("2026-03-03 10:00", 950, 310),
                _read("2026-03-03 11:00", 0, 0),
                _read("2026-03-03 12:00", 7, 2),
            ]
        )
        assert (days[0].uploaded_delta, days[0].downloaded_delta, days[0].restarted) == (57, 12, True)

    def test_a_counter_that_goes_down_across_a_gap_still_ends_the_count(self) -> None:
        """No step is measured there, and the days before it are another account's count."""
        days = fold_days([_read("2026-03-02 12:00", 900, 300), _read("2026-03-04 12:00", 3, 1)])
        assert [day.restarted for day in days] == [False, True]


def _day(day: int, up: int, down: int, *, restarted: bool = False, at: str = "23:00") -> TrackerDay:
    """Build a kept day of March 2026.

    Args:
        day: Its number.
        up: The Upload counter at its last reading.
        down: The Download counter.
        restarted: Whether a counter went down during it.
        at: Its last reading's time.

    Returns:
        The day.
    """
    last = _at(f"2026-03-{day:02d} {at}")
    return TrackerDay("v3x", f"2026-03-{day:02d}", last, last, up, down, 0, 0, True, restarted)


class TestTrend:
    """The rate, and the period it rests on."""

    def test_it_is_the_counters_difference_over_the_time_between_the_readings(self) -> None:
        """Four days, 400 up and 80 down."""
        days = [_day(2, 1_000, 500), _day(4, 1_300, 520), _day(6, 1_400, 580)]
        trend = trend_of(days, days[-1].last_at + 60)
        assert trend == LedgerTrend(days[0].last_at, days[-1].last_at, 100, 20)

    def test_a_gap_in_the_readings_loses_nothing(self) -> None:
        """The same two ends give the same rate, whatever was read between."""
        days = [_day(2, 1_000, 500), _day(6, 1_400, 580)]
        trend = trend_of(days, days[-1].last_at)
        assert trend is not None and trend.uploaded_per_day == 100

    def test_under_three_days_of_readings_it_is_not_said(self) -> None:
        """Two days and 23 hours are too short; three days are enough."""
        assert trend_of([_day(2, 0, 0), _day(5, 9, 9, at="22:00")], _at("2026-03-05 22:00")) is None
        assert trend_of([_day(2, 0, 0), _day(5, 9, 9)], _at("2026-03-05 23:00")) is not None

    def test_no_reading_or_only_old_ones_say_no_present_rate(self) -> None:
        """An account not read for more than two days has a past rate, not a present one."""
        assert trend_of([], 0) is None
        days = [_day(2, 1_000, 500), _day(6, 1_400, 580)]
        assert trend_of(days, days[-1].last_at + 2 * _DAY + 1) is None

    def test_it_starts_again_at_a_reset(self) -> None:
        """What stood before the reset is another count."""
        days = [_day(1, 9_000, 9_000), _day(3, 10, 10, restarted=True), _day(7, 410, 50)]
        trend = trend_of(days, days[-1].last_at)
        assert trend is not None
        assert (trend.since, trend.uploaded_per_day, trend.downloaded_per_day) == (days[1].last_at, 100, 10)
        assert trend_of([*days[:1], _day(6, 10, 10, restarted=True), days[-1]], days[-1].last_at) is None


_NOW = _at("2026-03-10 12:00")


def _trend(up: int, down: int) -> LedgerTrend:
    """Build a trend of the week before now.

    Args:
        up: Bytes uploaded per day.
        down: Bytes downloaded per day.

    Returns:
        The trend.
    """
    return LedgerTrend(_NOW - 7 * _DAY, _NOW, up, down)


class TestThreshold:
    """The room before a threshold and the date it is crossed."""

    def test_the_room_is_what_can_be_downloaded_before_the_ratio_goes_under(self) -> None:
        """300 up over 100 down: at 1.5, 100 more bytes can be downloaded, and the ratio is then 1.5."""
        found = threshold_of(ThresholdKind.TARGET, 1.5, _read(_NOW, 300, 100), None, _NOW)
        assert (found.below, found.download_room_bytes, found.upload_missing_bytes) == (False, 100, None)
        assert found.outlook is Outlook.UNKNOWN and found.crosses_at is None

    def test_a_threshold_already_crossed_says_the_upload_that_is_missing(self) -> None:
        """100 up over 100 down: at 1.5, 50 bytes are missing."""
        found = threshold_of(ThresholdKind.TARGET, 1.5, _read(_NOW, 100, 100), None, _NOW)
        assert (found.below, found.download_room_bytes, found.upload_missing_bytes) == (True, None, 50)

    def test_exactly_at_the_threshold_there_is_no_room_and_it_is_not_under(self) -> None:
        """The alert fires under the threshold, not at it."""
        found = threshold_of(ThresholdKind.ALERT, 1.5, _read(_NOW, 150, 100), _trend(0, 10), _NOW)
        assert (found.below, found.download_room_bytes) == (False, 0)
        assert (found.outlook, found.crosses_at) == (Outlook.DATED, _NOW)

    def test_the_crossing_is_dated_from_both_rates(self) -> None:
        """Margin 150, eaten at 1.5 × 20 − 15 = 15 a day: ten days."""
        found = threshold_of(ThresholdKind.TARGET, 1.5, _read(_NOW, 300, 100), _trend(15, 20), _NOW)
        assert (found.outlook, found.crosses_at) == (Outlook.DATED, _NOW + 10 * _DAY)

    @pytest.mark.parametrize(("up", "down"), [(0, 0), (30, 20), (40, 20)])
    def test_a_flat_or_rising_account_never_crosses(self, up: int, down: int) -> None:
        """Nothing moves, or the upload keeps up with the threshold exactly, or outruns it."""
        found = threshold_of(ThresholdKind.TARGET, 1.5, _read(_NOW, 300, 100), _trend(up, down), _NOW)
        assert (found.outlook, found.crosses_at) == (Outlook.NEVER, None)

    def test_an_account_under_its_threshold_is_dated_when_it_comes_back(self) -> None:
        """50 missing, regained at 25 − 1.5 × 10 = 10 a day: five days; falling further, never."""
        rising = threshold_of(ThresholdKind.TARGET, 1.5, _read(_NOW, 100, 100), _trend(25, 10), _NOW)
        assert (rising.outlook, rising.crosses_at) == (Outlook.DATED, _NOW + 5 * _DAY)
        falling = threshold_of(ThresholdKind.TARGET, 1.5, _read(_NOW, 100, 100), _trend(0, 10), _NOW)
        assert falling.outlook is Outlook.NEVER

    def test_a_crossing_more_than_a_year_away_is_not_dated(self) -> None:
        """Two weeks of readings do not carry that far."""
        found = threshold_of(ThresholdKind.TARGET, 1.0, _read(_NOW, 1_000, 100), _trend(0, 2), _NOW)
        assert (found.outlook, found.crosses_at) == (Outlook.BEYOND_YEAR, None)

    def test_a_crossing_due_since_the_last_reading_is_now(self) -> None:
        """Never a date gone by for a threshold not yet crossed."""
        latest = _read(_NOW - _DAY, 151, 100)
        found = threshold_of(ThresholdKind.TARGET, 1.5, latest, _trend(0, 10), _NOW)
        assert (found.outlook, found.crosses_at) == (Outlook.DATED, _NOW)

    def test_an_account_that_downloaded_nothing_has_its_whole_upload_as_room(self) -> None:
        """An infinite ratio: 300 up leaves 200 at 1.5."""
        found = threshold_of(ThresholdKind.TARGET, 1.5, _read(_NOW, 300, 0), None, _NOW)
        assert (found.below, found.download_room_bytes) == (False, 200)


@pytest.fixture
def db(tmp_path: Path) -> AcquireConfig:
    """Say where the test's ``acquire.db`` is.

    Args:
        tmp_path: Pytest temp directory.

    Returns:
        The acquire configuration.
    """
    return AcquireConfig(db_path=tmp_path / "acquire.db")


@pytest.fixture
def store(db: AcquireConfig) -> Iterator[ConcreteAcquireStore]:
    """Yield the store the readings are written to.

    Args:
        db: The acquire configuration.

    Yields:
        The store.
    """
    opened = build_acquire_store(db)
    try:
        yield opened
    finally:
        opened.close()


def _keep(store: ConcreteAcquireStore, readings: list[TrackerObservation]) -> None:
    """Write readings.

    Args:
        store: The store.
        readings: The readings.
    """
    for reading in readings:
        store.tracker_observations.append(reading)


class TestFreshDays:
    """What the poll keeps, pass after pass, and once the readings are pruned."""

    def test_folding_pass_by_pass_keeps_what_one_fold_would(self, store: ConcreteAcquireStore) -> None:
        """The last kept day is folded again: it went on since."""
        readings = _hourly("2026-03-02 21:00", 60, up=10, down=3)
        for reading in readings:
            store.tracker_observations.append(reading)
            store.tracker_observations.keep_days(fresh_days(store.tracker_observations, "v3x"))
        assert store.tracker_observations.days("v3x", "2026-01-01") == fold_days(readings)

    def test_a_kept_day_survives_the_loss_of_its_readings(self, store: ConcreteAcquireStore) -> None:
        """A tracker read again after a month: its last day, pruned in part, is not folded into less."""
        readings = _hourly("2026-03-02 21:00", 26, up=10, down=3)
        _keep(store, readings)
        observations = store.tracker_observations
        observations.keep_days(fresh_days(observations, "v3x"))
        kept = observations.days("v3x", "2026-01-01")
        observations.prune_before(_at("2026-03-03 12:00"))
        _keep(store, [_read("2026-04-20 08:00", 5_000, 2_000)])
        observations.keep_days(fresh_days(observations, "v3x"))
        after = observations.days("v3x", "2026-01-01")
        assert after[:-1] == kept
        assert (after[-1].day, after[-1].uploaded_delta) == ("2026-04-20", None)

    def test_a_tracker_without_a_reading_has_no_day(self, store: ConcreteAcquireStore) -> None:
        """Nothing is invented."""
        assert fresh_days(store.tracker_observations, "v3x") == []


@pytest.fixture
def ledger(test_config: Config, db: AcquireConfig, store: ConcreteAcquireStore) -> LedgerRead:
    """Build the read over one tracker with its three thresholds.

    Args:
        test_config: The synthetic configuration.
        db: The acquire configuration.
        store: The store, opened first.

    Returns:
        The read.
    """
    economy = TrackerEconomyConfig(
        target_ratio=2.0, min_ratio=1.0, account_min_ratio=1.0, min_seed_time=0, alert_threshold=1.5
    )
    bare = TrackerEconomyConfig(target_ratio=1.0, min_seed_time=0, alert_threshold=None, account_min_ratio=0)
    trackers = TrackerConfig(
        providers={"v3x": TrackerProviderConfig(economy=economy), "c411": TrackerProviderConfig(economy=bare)},
        priority=["v3x", "c411"],
    )
    return LedgerRead(test_config.model_copy(update={"tracker": trackers}), lambda: build_acquire_store(db))


def _of(ledger: LedgerRead, now: int, tracker: str = "v3x", days: int = 5) -> TrackerLedger:
    """Read one tracker's ledger.

    Args:
        ledger: The read.
        now: The instant.
        tracker: The tracker.
        days: How many days.

    Returns:
        The ledger.
    """
    found = ledger.read(tracker, now, days)
    assert found is not None
    return found


class TestLedgerRead:
    """The whole answer, over a real store."""

    def test_an_account_never_read_is_unknown_everywhere(self, ledger: LedgerRead) -> None:
        """No figure, no zero: every day unread, no rate, no room."""
        found = _of(ledger, _NOW)
        assert found.observed_at is None and found.trend is None
        assert found.room_unknown_reason is RoomUnknownReason.NOT_READ
        assert [(day.uploaded_bytes, day.state) for day in found.days] == [(None, DayState.UNREAD)] * 5
        assert {(one.below, one.download_room_bytes, one.outlook) for one in found.thresholds} == {
            (None, None, Outlook.UNKNOWN)
        }

    def test_a_tracker_not_configured_has_no_ledger(self, ledger: LedgerRead) -> None:
        """The caller answers « not found »."""
        assert ledger.read("elsewhere", _NOW) is None

    def test_the_days_say_how_much_of_them_is_measured(self, ledger: LedgerRead, store: ConcreteAcquireStore) -> None:
        """Unread, first read in the middle of the day, whole, whole, and today so far."""
        _keep(store, _hourly("2026-03-07 12:00", 72, up=_GIB, down=0, base=(10 * _GIB, 5 * _GIB)))
        found = _of(ledger, _NOW)
        assert [(day.day[-2:], day.state) for day in found.days] == [
            ("06", DayState.UNREAD),
            ("07", DayState.PARTIAL),
            ("08", DayState.WHOLE),
            ("09", DayState.WHOLE),
            ("10", DayState.RUNNING),
        ]
        assert [day.uploaded_bytes for day in found.days] == [None, 11 * _GIB, 24 * _GIB, 24 * _GIB, 13 * _GIB]

    def test_a_day_whose_evening_was_not_read_is_partial(self, ledger: LedgerRead, store: ConcreteAcquireStore) -> None:
        """Its figure is a minimum."""
        _keep(store, _hourly("2026-03-07 22:00", 20, up=1))
        assert _of(ledger, _NOW).days[2].state is DayState.PARTIAL

    @pytest.mark.parametrize(
        ("next_reading", "state"),
        [
            # 5 h 30 after the last one: what moved between them is counted on the day it was read.
            ("2026-03-08 02:30", DayState.PARTIAL),
            ("2026-03-09 10:00", DayState.PARTIAL),
            # 3 h 15 after it, the most that is no gap: the step is the next day's, nothing is lost.
            ("2026-03-08 00:15", DayState.WHOLE),
        ],
    )
    def test_a_day_whose_last_step_was_given_to_no_day_is_partial(
        self, ledger: LedgerRead, store: ConcreteAcquireStore, next_reading: str, state: DayState
    ) -> None:
        """Its last reading stands close to midnight; it is the reading after it that says what was lost."""
        _keep(store, _hourly("2026-03-06 21:00", 24, up=_GIB))
        _keep(store, [_read(next_reading, 200 * _GIB, 500)])
        day = _of(ledger, _NOW).days[1]
        assert (day.day, day.uploaded_bytes, day.state) == ("2026-03-07", 22 * _GIB, state)

    @pytest.mark.parametrize(("now", "state"), [("00:30", DayState.WHOLE), ("02:30", DayState.PARTIAL)])
    def test_yesterday_not_followed_by_a_reading_is_whole_until_the_next_one_is_overdue(
        self, ledger: LedgerRead, store: ConcreteAcquireStore, now: str, state: DayState
    ) -> None:
        """No reading since 22:00: past the longest step that is no gap, the evening is lost."""
        _keep(store, _hourly("2026-03-06 22:00", 24, up=_GIB))
        day = _of(ledger, _at(f"2026-03-08 {now}")).days[-2]
        assert (day.day, day.state) == ("2026-03-07", state)

    def test_a_first_reading_measures_nothing_and_the_next_day_s_counts_from_it(
        self, ledger: LedgerRead, store: ConcreteAcquireStore
    ) -> None:
        """The first day was read, its volume is unknown; what moved over the night's outage is the next day's."""
        _keep(store, [_read("2026-03-09 20:00", 100, 10), _read("2026-03-10 09:00", 500, 90)])
        found = _of(ledger, _NOW)
        assert [(day.uploaded_bytes, day.downloaded_bytes, day.state) for day in found.days[-3:]] == [
            (None, None, DayState.UNREAD),
            (None, None, DayState.UNMEASURED),
            (400, 80, DayState.PARTIAL),
        ]

    def test_what_moved_between_two_days_far_apart_is_counted_where_it_was_read(
        self, ledger: LedgerRead, store: ConcreteAcquireStore
    ) -> None:
        """The days all read nothing beside a rate that had seen the rise; a counter gone down counts nothing."""
        _keep(store, [_read("2026-03-06 23:30", 1_000, 100), _read("2026-03-07 08:00", 5_000, 400)])
        _keep(store, [_read("2026-03-07 09:00", 5_010, 400), _read("2026-03-09 12:00", 9_000, 400)])
        _keep(store, [_read("2026-03-10 09:00", 3, 1)])
        measured = {
            day.day[-2:]: (day.uploaded_bytes, day.downloaded_bytes, day.state) for day in _of(ledger, _NOW).days
        }
        assert measured["07"] == (4_010, 300, DayState.PARTIAL)
        assert measured["08"] == (None, None, DayState.UNREAD)
        assert measured["09"] == (3_990, 0, DayState.PARTIAL)
        assert measured["10"] == (None, None, DayState.UNMEASURED)

    def test_the_thresholds_are_the_ones_set_in_their_order(self, ledger: LedgerRead) -> None:
        """An alert switched off and a floor at 0 are no threshold."""
        assert [(one.kind.value, one.ratio) for one in _of(ledger, _NOW).thresholds] == [
            ("alert", 1.5),
            ("floor", 1.0),
            ("target", 2.0),
        ]
        assert [one.kind.value for one in _of(ledger, _NOW, "c411").thresholds] == ["target"]

    @pytest.mark.parametrize(
        ("reading", "reason"),
        [
            (_read(_NOW, 300, 100), None),
            (_read(_NOW, 3_004, 1_000, ratio=3.0), None),
            (_read(_NOW, 300, 0), None),
            (_read(_NOW, 300, 100, ratio=None), RoomUnknownReason.RATIO_NOT_PUBLISHED),
            (_read(_NOW, 300, 100, ratio=4.2), RoomUnknownReason.RATIO_NOT_FROM_VOLUMES),
            (_read(_NOW, 300, 100, ratio=None, ratio_infinite=True), RoomUnknownReason.RATIO_NOT_FROM_VOLUMES),
            (_read(_NOW, 300, 0, ratio=0.0, ratio_infinite=False), RoomUnknownReason.RATIO_NOT_FROM_VOLUMES),
        ],
    )
    def test_no_room_is_computed_for_a_ratio_the_volumes_do_not_give(
        self,
        ledger: LedgerRead,
        store: ConcreteAcquireStore,
        reading: TrackerObservation,
        reason: RoomUnknownReason | None,
    ) -> None:
        """The ratio that counts is the tracker's (product-intent § 18), not one computed here."""
        _keep(store, [reading])
        found = _of(ledger, _NOW)
        assert found.room_unknown_reason is reason
        assert all((one.below is None) == (reason is not None) for one in found.thresholds)

    def test_the_rate_rests_on_the_period_asked_and_the_day_before_it(
        self, ledger: LedgerRead, store: ConcreteAcquireStore
    ) -> None:
        """Older readings are outside it, and the period is said."""
        _keep(store, _hourly("2026-02-20 12:00", 18 * 24, up=_GIB, base=(10 * _GIB, 5 * _GIB)))
        trend = _of(ledger, _NOW).trend
        assert trend is not None
        assert (trend.since, trend.until) == (_at("2026-03-05 23:00"), _NOW)
        assert trend.uploaded_per_day == 24 * _GIB

    def test_days_pruned_from_the_readings_are_still_answered(
        self, ledger: LedgerRead, store: ConcreteAcquireStore
    ) -> None:
        """The kept days carry the history the readings no longer do."""
        _keep(store, _hourly("2026-01-01 00:00", 68 * 24 + 12, up=2, down=1))
        store.tracker_observations.keep_days(fresh_days(store.tracker_observations, "v3x"))
        store.tracker_observations.prune_before(_NOW - 30 * _DAY)
        found = _of(ledger, _NOW, days=60)
        assert [day.uploaded_bytes for day in found.days[:-1]] == [48] * 59
        first = datetime.fromtimestamp(_NOW, _ZONE).date() - timedelta(days=59)
        assert found.days[0].day == first.isoformat()

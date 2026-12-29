"""``readTrackerLedger``: what a tracker account moves day by day, and the room before each threshold.

IMPLEMENTATION.md § 5, « The ratio module », form B, part 1: measure and show. Nothing here starts, prefers,
refuses or stops a download, and nothing reads this ledger to decide one.

THE FACTS are the readings of ``tracker_observation``: the account's own counters, as the tracker published
them. An account is shared by every environment and by the torrents added by hand, so a day's volume is the
ACCOUNT's, never this environment's. :func:`fold_days` turns the readings into calendar days in Europe/Paris;
the statistics poll keeps them in ``tracker_day`` before it prunes the readings.

WHAT IS NOT KNOWN IS SAID SO: a day no two readings measure has no figure and says whether it was
read, a day partly read says it is, a trend needs :data:`MIN_TREND_SECONDS` of readings, and no room is
computed for an account whose published ratio is not its Upload over its Download.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from datetime import time as wall_time
from enum import StrEnum
from typing import TYPE_CHECKING, Final
from zoneinfo import ZoneInfo

from personalscraper.acquire.domain import TrackerDay
from personalscraper.conf.models.api_config import alert_threshold_of

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore, TrackerObservationSubStore
    from personalscraper.acquire.domain import TrackerObservation
    from personalscraper.conf.models.api_config import TrackerProviderConfig
    from personalscraper.conf.models.config import Config

__all__ = [
    "LEDGER_DAYS",
    "MIN_TREND_SECONDS",
    "DayState",
    "LedgerDay",
    "LedgerRead",
    "LedgerThreshold",
    "LedgerTrend",
    "Outlook",
    "RoomUnknownReason",
    "ThresholdKind",
    "TrackerLedger",
    "calendar_day",
    "fold_days",
    "fresh_days",
    "threshold_of",
    "trend_of",
]

#: The calendar the days are cut by: the operator's.
_ZONE: Final = ZoneInfo("Europe/Paris")

#: How many days a ledger covers when nothing else is asked, today included; the trend rests on the same ones.
LEDGER_DAYS: Final = 14

_DAY_SECONDS: Final = 24 * 60 * 60

#: Two readings further apart than this leave a gap: what moved between them is given to no kept day when they stand
#: on two. The poll reads hourly; a missed pass or two is no gap.
_GAP_SECONDS: Final = 3 * 60 * 60 + 15 * 60

#: Under this span between its first and last reading, a trend is not said.
MIN_TREND_SECONDS: Final = 3 * _DAY_SECONDS

#: A last reading older than this says nothing of the present rate.
_STALE_SECONDS: Final = 2 * _DAY_SECONDS

#: Past this, a crossing is not dated: two weeks of readings do not carry further.
_HORIZON_SECONDS: Final = 365 * _DAY_SECONDS

#: How far the published ratio may stand from Upload over Download and still be that quotient, rounded.
_RATIO_TOLERANCE: Final = 0.01


class DayState(StrEnum):
    """How much of a day its figures cover; the values are the contract's ``TrackerLedgerDay.state`` words."""

    #: Measured from midnight to midnight.
    WHOLE = "whole"
    #: Today: measured from midnight to the last reading.
    RUNNING = "running"
    #: Readings are missing, or a counter went down: what moved unread is counted on the day it was read.
    PARTIAL = "partial"
    #: Read, and no two readings measure any of it: its volumes are unknown.
    UNMEASURED = "unmeasured"
    #: No reading was made that day.
    UNREAD = "unread"


class ThresholdKind(StrEnum):
    """Which threshold; the values are the contract's ``TrackerLedgerThreshold.kind`` words."""

    #: The ratio under which the operator is alerted.
    ALERT = "alert"
    #: The account's floor.
    FLOOR = "floor"
    #: The ratio the account is meant to hold.
    TARGET = "target"


class Outlook(StrEnum):
    """What the trend says of a threshold; the values are ``TrackerLedgerThreshold.outlook`` words."""

    #: Crossed on ``crosses_at`` at the present rate.
    DATED = "dated"
    #: Crossed at the present rate, more than a year from now.
    BEYOND_YEAR = "beyondYear"
    #: Never crossed at the present rate.
    NEVER = "never"
    #: Too few recent readings, or no ratio to measure against.
    UNKNOWN = "unknown"


class RoomUnknownReason(StrEnum):
    """Why no room is computed; the values are the contract's ``TrackerLedger.roomUnknownReason`` words."""

    #: The account was never read.
    NOT_READ = "notRead"
    #: The tracker publishes volumes and no ratio.
    RATIO_NOT_PUBLISHED = "ratioNotPublished"
    #: The ratio the tracker publishes is not Upload over Download: its own rule is not known here.
    RATIO_NOT_FROM_VOLUMES = "ratioNotFromVolumes"


@dataclass(frozen=True)
class LedgerDay:
    """One day of an account.

    Attributes:
        day: The calendar day in Europe/Paris, ``YYYY-MM-DD``.
        uploaded_bytes: Bytes the account uploaded, ``None`` when not measured.
        downloaded_bytes: Bytes it downloaded, ``None`` when not measured.
        state: How much of the day the two figures cover.
    """

    day: str
    uploaded_bytes: int | None
    downloaded_bytes: int | None
    state: DayState


@dataclass(frozen=True)
class LedgerTrend:
    """The rate an account moves at, between two readings.

    Attributes:
        since: The reading the period starts at, Unix epoch seconds.
        until: The reading it ends at.
        uploaded_per_day: Bytes uploaded per day over it.
        downloaded_per_day: Bytes downloaded per day over it.
    """

    since: int
    until: int
    uploaded_per_day: int
    downloaded_per_day: int


@dataclass(frozen=True)
class LedgerThreshold:
    """One threshold of an account's ratio, and how far the account stands from it.

    Attributes:
        kind: Which threshold.
        ratio: Its value.
        below: Whether the account is under it, ``None`` when that cannot be computed.
        download_room_bytes: What the account can still download, uploading nothing, before its ratio goes
            under; ``None`` when it is under already or cannot be computed.
        upload_missing_bytes: What it must upload, downloading nothing, to be back at it; ``None`` when it is
            not under or cannot be computed.
        outlook: What the trend says of the crossing: going under when above, coming back when below.
        crosses_at: The date of the crossing, Unix epoch seconds, set with :attr:`Outlook.DATED` alone.
    """

    kind: ThresholdKind
    ratio: float
    below: bool | None
    download_room_bytes: int | None
    upload_missing_bytes: int | None
    outlook: Outlook
    crosses_at: int | None = None


@dataclass(frozen=True)
class TrackerLedger:
    """A tracker account's ledger (the contract's ``TrackerLedger``).

    Attributes:
        tracker: The tracker's configured name.
        observed_at: The last reading, Unix epoch seconds; ``None`` when the account was never read.
        days: The period's days, oldest first, today last, none left out.
        trend: The rate over the period, ``None`` with too few recent readings.
        thresholds: The thresholds that are set, in the order alert, floor, target.
        room_unknown_reason: Why the thresholds carry no room; ``None`` when they do.
    """

    tracker: str
    observed_at: int | None
    days: tuple[LedgerDay, ...]
    trend: LedgerTrend | None
    thresholds: tuple[LedgerThreshold, ...]
    room_unknown_reason: RoomUnknownReason | None


def _day_of(at: float) -> date:
    """Return the Paris calendar day an instant falls on.

    Args:
        at: Unix epoch seconds.

    Returns:
        The day.
    """
    return datetime.fromtimestamp(at, _ZONE).date()


def calendar_day(at: float) -> str:
    """Write the Paris calendar day an instant falls on.

    Args:
        at: Unix epoch seconds.

    Returns:
        The day, ``YYYY-MM-DD``.
    """
    return _day_of(at).isoformat()


def _midnight(day: date) -> int:
    """Return the instant a Paris calendar day begins; a day lasts 23, 24 or 25 hours.

    Args:
        day: The day.

    Returns:
        Unix epoch seconds.
    """
    return int(datetime.combine(day, wall_time(), _ZONE).timestamp())


def _went_down(earlier: TrackerObservation, later: TrackerObservation) -> bool:
    """Say whether one of an account's counters fell between two readings.

    Args:
        earlier: The first reading.
        later: The second.

    Returns:
        ``True`` when it did: the account was reset, or the tracker corrected it.
    """
    return later.uploaded_bytes < earlier.uploaded_bytes or later.downloaded_bytes < earlier.downloaded_bytes


def _fold_day(day: date, readings: Sequence[TrackerObservation], previous: TrackerObservation | None) -> TrackerDay:
    """Fold one day's readings.

    Args:
        day: The day.
        readings: Its readings, oldest first, at least one.
        previous: The last reading before the day, ``None`` when none is held.

    Returns:
        The day.
    """
    first, last = readings[0], readings[-1]
    from_start = previous is not None and first.observed_at - previous.observed_at <= _GAP_SECONDS
    measured = [previous, *readings] if previous is not None and from_start else list(readings)
    steps = list(zip(measured, measured[1:], strict=False))
    rising = [(one, two) for one, two in steps if not _went_down(one, two)]
    return TrackerDay(
        tracker=last.tracker,
        day=day.isoformat(),
        first_at=first.observed_at,
        last_at=last.observed_at,
        uploaded_bytes=last.uploaded_bytes,
        downloaded_bytes=last.downloaded_bytes,
        uploaded_delta=sum(two.uploaded_bytes - one.uploaded_bytes for one, two in rising) if rising else None,
        downloaded_delta=sum(two.downloaded_bytes - one.downloaded_bytes for one, two in rising) if rising else None,
        from_start=from_start,
        # Across a gap too: that step is given to no day, and still ends the count that came before it.
        restarted=len(rising) < len(steps) or (previous is not None and _went_down(previous, first)),
    )


def fold_days(readings: Sequence[TrackerObservation], before: TrackerObservation | None = None) -> list[TrackerDay]:
    """Fold one tracker's readings into the days they were made on.

    The volume between two readings goes to the later one's day. When they stand on two days and more than
    :data:`_GAP_SECONDS` apart it goes to neither (nothing says how it was shared), and both days are partial.
    A counter that goes down is not a volume: that step is left out.

    Args:
        readings: The readings, oldest first.
        before: The reading made just before them, ``None`` when none is held.

    Returns:
        One :class:`TrackerDay` per day that holds a reading, oldest first.
    """
    groups: dict[date, list[TrackerObservation]] = {}
    for reading in readings:
        groups.setdefault(_day_of(reading.observed_at), []).append(reading)
    days: list[TrackerDay] = []
    previous = before
    for day, group in groups.items():
        days.append(_fold_day(day, group, previous))
        previous = group[-1]
    return days


def fresh_days(store: TrackerObservationSubStore, tracker: str) -> list[TrackerDay]:
    """Fold a tracker's readings from its last kept day on, that day included: it may have gone on since.

    Args:
        store: The readings and the kept days.
        tracker: The tracker's name.

    Returns:
        The days to keep, oldest first; every day that holds a reading when none was ever kept.
    """
    kept = store.last_day(tracker)
    if kept is None:
        return fold_days(store.readings_from(tracker, 0))
    start = _midnight(date.fromisoformat(kept.day))
    readings, before = store.readings_from(tracker, start), store.newest_before(tracker, start - 1)
    # The kept day's own readings pruned in part would fold into less than what was kept of it.
    if (readings and readings[0].observed_at > kept.first_at) or (kept.from_start and before is None):
        start = _midnight(date.fromisoformat(kept.day) + timedelta(days=1))
        readings, before = store.readings_from(tracker, start), store.newest_before(tracker, start - 1)
    return fold_days(readings, before)


def _with_the_rise_before(days: Sequence[TrackerDay]) -> list[TrackerDay]:
    """Count on each day what moved since the last reading of the day before it that holds one.

    The fold gives a rise across a long gap to no day (:func:`fold_days`), and a ledger of days all reading
    nothing stood beside a rate that had seen it. It is counted on the day it was READ, which stays partial
    (``from_start`` is false): nothing says how it was shared. The counters are cumulative, so the days already
    kept are counted right too. A day a counter went down on keeps what it measured by itself.

    Args:
        days: The days that hold a reading, oldest first.

    Returns:
        The same days, in the same order.
    """
    counted = list(days[:1])
    for earlier, day in zip(days, days[1:], strict=False):
        if not day.from_start and not day.restarted:
            day = replace(
                day,
                uploaded_delta=day.uploaded_bytes - earlier.uploaded_bytes,
                downloaded_delta=day.downloaded_bytes - earlier.downloaded_bytes,
            )
        counted.append(day)
    return counted


def _state_of(day: TrackerDay, today: date, followed_at: float) -> DayState:
    """Say how much of a day its figures cover.

    A past day is whole when the reading after its last one came in time: later than :data:`_GAP_SECONDS`,
    what moved between the two is in neither day (:func:`fold_days`), however close to midnight the last stood.

    Args:
        day: The day.
        today: The day it is read on.
        followed_at: Unix epoch seconds of the first reading after the day, now while none was made.

    Returns:
        The state.
    """
    if day.uploaded_delta is None:
        return DayState.UNMEASURED
    if not day.from_start or day.restarted:
        return DayState.PARTIAL
    if day.day == today.isoformat():
        return DayState.RUNNING
    return DayState.WHOLE if followed_at - day.last_at <= _GAP_SECONDS else DayState.PARTIAL


def trend_of(days: Sequence[TrackerDay], now: float) -> LedgerTrend | None:
    """Measure the rate an account moves at, from the first of these days' last reading to the last one's.

    The counters are cumulative, so a gap in the readings loses nothing here. A day a counter went down on
    starts the period again: what stood before it is another count.

    Args:
        days: The period's days that hold a reading, oldest first.
        now: Unix epoch seconds now.

    Returns:
        The trend, ``None`` when the readings span less than :data:`MIN_TREND_SECONDS`, or when the last one
        is too old to say the present rate.
    """
    start = max((index for index, day in enumerate(days) if day.restarted), default=0)
    period = days[start:]
    if not period or now - period[-1].last_at > _STALE_SECONDS:
        return None
    first, last = period[0], period[-1]
    span = last.last_at - first.last_at
    if span < MIN_TREND_SECONDS:
        return None
    return LedgerTrend(
        since=first.last_at,
        until=last.last_at,
        uploaded_per_day=round((last.uploaded_bytes - first.uploaded_bytes) * _DAY_SECONDS / span),
        downloaded_per_day=round((last.downloaded_bytes - first.downloaded_bytes) * _DAY_SECONDS / span),
    )


def _room_unknown(latest: TrackerObservation | None) -> RoomUnknownReason | None:
    """Say why the room before a threshold cannot be computed from an account's volumes.

    Args:
        latest: The account's last reading.

    Returns:
        The reason, ``None`` when the published ratio is Upload over Download.
    """
    if latest is None:
        return RoomUnknownReason.NOT_READ
    if latest.ratio is None and not latest.ratio_infinite:
        return RoomUnknownReason.RATIO_NOT_PUBLISHED
    if latest.ratio is None or latest.downloaded_bytes == 0:
        # An infinite ratio is the one of an account that downloaded nothing, and of no other.
        agree = latest.ratio is None and latest.downloaded_bytes == 0
    else:
        quotient = latest.uploaded_bytes / latest.downloaded_bytes
        agree = abs(quotient - latest.ratio) <= _RATIO_TOLERANCE * max(1.0, quotient)
    return None if agree else RoomUnknownReason.RATIO_NOT_FROM_VOLUMES


def threshold_of(
    kind: ThresholdKind,
    ratio: float,
    latest: TrackerObservation | None,
    trend: LedgerTrend | None,
    now: float,
) -> LedgerThreshold:
    """Say how far an account stands from one threshold of its ratio, and when the trend crosses it.

    With U uploaded, D downloaded and T the threshold, the room is U / T - D bytes; at u and d bytes a day,
    the ratio reaches T after (U - T·D) / (T·d - u) days, when that is a date to come.

    Args:
        kind: Which threshold.
        ratio: Its value, over 0.
        latest: The account's last reading, ``None`` when its room cannot be computed.
        trend: The present rate, ``None`` when it is not known.
        now: Unix epoch seconds now.

    Returns:
        The threshold.
    """
    if latest is None:
        return LedgerThreshold(kind, ratio, None, None, None, Outlook.UNKNOWN)
    # What the account uploaded beyond what this ratio asks for its download: negative when it is under.
    margin = latest.uploaded_bytes - ratio * latest.downloaded_bytes
    below = margin < 0
    outlook, crosses_at = Outlook.UNKNOWN, None
    if trend is not None:
        # How much of that margin a day eats.
        eaten = ratio * trend.downloaded_per_day - trend.uploaded_per_day
        if eaten == 0 or (eaten > 0) == below:
            outlook = Outlook.NEVER
        else:
            at = latest.observed_at + margin / eaten * _DAY_SECONDS
            if at - now > _HORIZON_SECONDS:
                outlook = Outlook.BEYOND_YEAR
            else:
                # A crossing announced for an hour that passed since the last reading is now.
                outlook, crosses_at = Outlook.DATED, int(max(at, now))
    return LedgerThreshold(
        kind=kind,
        ratio=ratio,
        below=below,
        download_room_bytes=None if below else math.floor(margin / ratio),
        upload_missing_bytes=math.ceil(-margin) if below else None,
        outlook=outlook,
        crosses_at=crosses_at,
    )


def _thresholds_set(provider: TrackerProviderConfig) -> list[tuple[ThresholdKind, float]]:
    """List the thresholds a tracker's configuration sets.

    Args:
        provider: The tracker's block.

    Returns:
        Each kind with its ratio. One left unset, or set at 0, which no ratio can go under, is left out.
    """
    economy = provider.economy
    written = [
        (ThresholdKind.ALERT, alert_threshold_of(provider)),
        (ThresholdKind.FLOOR, None if economy is None else economy.account_min_ratio),
        (ThresholdKind.TARGET, None if economy is None else economy.target_ratio),
    ]
    return [(kind, ratio) for kind, ratio in written if ratio]


class LedgerRead:
    """The ledger of a configured tracker, read from ``acquire.db`` alone: no tracker is called."""

    def __init__(self, config: Config, open_store: Callable[[], AcquireStore]) -> None:
        """Wire the read.

        Args:
            config: The loaded configuration, whose trackers carry their thresholds.
            open_store: Opens ``acquire.db`` for one read; the store is closed after it.
        """
        self._config = config
        self._open_store = open_store

    def read(self, tracker: str, now: float, days: int = LEDGER_DAYS) -> TrackerLedger | None:
        """Read one tracker's ledger.

        The days not yet kept are folded from the readings on the way: the answer never waits on a poll.

        Args:
            tracker: The tracker's configured name.
            now: Unix epoch seconds now.
            days: How many days the ledger covers, today included.

        Returns:
            The ledger, ``None`` when the configuration names no such tracker.
        """
        provider = self._config.tracker.providers.get(tracker)
        if provider is None:
            return None
        today = _day_of(now)
        first = today - timedelta(days=days - 1)
        # One day more: the period's rate starts at the last reading of the day before it.
        since = (first - timedelta(days=1)).isoformat()
        with closing(self._open_store()) as store:
            readings = store.tracker_observations
            latest = readings.latest(tracker)
            held = {day.day: day for day in readings.days(tracker, since)}
            held.update((day.day, day) for day in fresh_days(readings, tracker) if day.day >= since)
        ordered = _with_the_rise_before([held[day] for day in sorted(held)])
        held = {day.day: day for day in ordered}
        trend = trend_of(ordered, now)
        # Each day that holds a reading with the first reading made after it; none yet, now stands for it.
        followed = {day.day: later.first_at for day, later in zip(ordered, ordered[1:], strict=False)}
        unknown = _room_unknown(latest)
        return TrackerLedger(
            tracker=tracker,
            observed_at=None if latest is None else latest.observed_at,
            days=tuple(
                _ledger_day((first + timedelta(days=offset)).isoformat(), held, followed, now) for offset in range(days)
            ),
            trend=trend,
            thresholds=tuple(
                threshold_of(kind, ratio, latest if unknown is None else None, trend, now)
                for kind, ratio in _thresholds_set(provider)
            ),
            room_unknown_reason=unknown,
        )


def _ledger_day(day: str, held: dict[str, TrackerDay], followed: dict[str, int], now: float) -> LedgerDay:
    """Answer one day of the period.

    Args:
        day: The day, ``YYYY-MM-DD``.
        held: The days that hold a reading, by their day.
        followed: The first reading made after each of them, by their day; the newest has none.
        now: Unix epoch seconds now.

    Returns:
        The day, unread when no reading was made on it.
    """
    row = held.get(day)
    if row is None:
        return LedgerDay(day, None, None, DayState.UNREAD)
    state = _state_of(row, _day_of(now), followed.get(day, now))
    return LedgerDay(day, row.uploaded_delta, row.downloaded_delta, state)

"""``AccountPoints.of``: an account's seeding points, in the tracker's own unit."""

from __future__ import annotations

from personalscraper.acquire.domain import TrackerObservation
from personalscraper.app.trackers.model import AccountPoints, PointsEarned, PointsUnit

_DAY = 24 * 60 * 60
_NOW = 100 * _DAY


def _reading(
    at: int,
    *,
    tracker: str = "c411",
    balance: float | None = None,
    earned: float | None = None,
    per_hour: float | None = None,
) -> TrackerObservation:
    """Build one reading of an account.

    Args:
        at: Unix epoch seconds of the reading.
        tracker: The tracker read.
        balance: The published balance.
        earned: The published total ever earned.
        per_hour: The published rate.

    Returns:
        The observation.
    """
    return TrackerObservation(
        tracker=tracker,
        observed_at=at,
        uploaded_bytes=1,
        downloaded_bytes=1,
        bonus=balance,
        bonus_earned=earned,
        bonus_per_hour=per_hour,
    )


def test_each_tracker_keeps_its_own_unit() -> None:
    """C411 counts in Zen, v3x in tokens: two units are never one figure."""
    zen = AccountPoints.of([_reading(_NOW, balance=30.0)])
    tokens = AccountPoints.of([_reading(_NOW, tracker="v3x", balance=640.0, per_hour=4.25)])

    assert zen == AccountPoints(unit=PointsUnit.ZEN, balance=30.0, per_hour=None, earned=None)
    assert tokens == AccountPoints(unit=PointsUnit.TOKENS, balance=640.0, per_hour=4.25, earned=None)


def test_a_tracker_with_no_known_unit_has_no_points() -> None:
    """A balance whose unit nobody named is not served; nor is a reading that does not exist."""
    assert AccountPoints.of([_reading(_NOW, tracker="digitalcore", balance=5.0)]) is None
    assert AccountPoints.of([]) is None


def test_a_balance_the_tracker_did_not_give_is_absent_and_a_zero_is_a_zero() -> None:
    """Unread and empty are two facts."""
    unread = AccountPoints.of([_reading(_NOW)])
    empty = AccountPoints.of([_reading(_NOW, balance=0.0)])

    assert unread is not None and unread.balance is None
    assert empty is not None and empty.balance == 0.0


def test_the_gain_is_counted_from_the_oldest_reading_that_carries_the_total() -> None:
    """A reading older than the column holds no total: the gain starts at the first one that does, and dates it."""
    points = AccountPoints.of(
        [
            _reading(_NOW - 6 * _DAY),
            _reading(_NOW - 3 * _DAY, balance=50.0, earned=100.0),
            _reading(_NOW - _DAY, balance=10.0, earned=106.0),
            _reading(_NOW, balance=13.0, earned=109.0),
        ]
    )

    assert points is not None
    # Zen was spent meanwhile: the balance fell, the gain did not.
    assert points.earned == PointsEarned(amount=9.0, since=_NOW - 3 * _DAY)


def test_a_gain_needs_a_day_of_readings() -> None:
    """The tracker pays once a night: under a day, a gain says nothing."""
    first = _reading(_NOW - _DAY + 1, earned=100.0)

    points = AccountPoints.of([first, _reading(_NOW, earned=103.0)])

    assert points is not None and points.earned is None


def test_a_total_that_went_down_gives_no_gain() -> None:
    """The site corrected it: no gain is made up, least of all a negative one."""
    points = AccountPoints.of([_reading(_NOW - 2 * _DAY, earned=100.0), _reading(_NOW, earned=90.0)])

    assert points is not None and points.earned is None


def test_no_gain_is_a_zero_and_not_an_unknown() -> None:
    """Two readings with the same total: nothing was earned, and that is known."""
    points = AccountPoints.of([_reading(_NOW - 2 * _DAY, earned=100.0), _reading(_NOW, earned=100.0)])

    assert points is not None and points.earned == PointsEarned(amount=0.0, since=_NOW - 2 * _DAY)

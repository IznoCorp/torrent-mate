"""``Trend.of``: where a tracker's ratio is heading (K5 DESIGN § 2.2, O-3 A)."""

from __future__ import annotations

import pytest

from personalscraper.acquire.domain import TrackerObservation
from personalscraper.app.trackers.model import TREND_SPAN_SECONDS, Trend

_NOW = 1_000_000


def _reading(at: int, ratio: float | None, *, infinite: bool = False) -> TrackerObservation:
    """Build one reading of a tracker.

    Args:
        at: Unix epoch seconds of the reading.
        ratio: The published ratio.
        infinite: Whether the tracker published an infinite one.

    Returns:
        The observation.
    """
    return TrackerObservation(
        tracker="v3x",
        observed_at=at,
        uploaded_bytes=1,
        downloaded_bytes=1,
        ratio=ratio,
        ratio_infinite=infinite,
    )


def _old(ratio: float | None, *, infinite: bool = False) -> TrackerObservation:
    """Build the comparison reading, exactly one span old.

    Args:
        ratio: The published ratio.
        infinite: Whether the tracker published an infinite one.

    Returns:
        The observation.
    """
    return _reading(_NOW - TREND_SPAN_SECONDS, ratio, infinite=infinite)


def test_the_span_is_a_day() -> None:
    """The trend compares readings at least 24 h apart."""
    assert TREND_SPAN_SECONDS == 24 * 60 * 60


@pytest.mark.parametrize(
    ("latest", "older", "expected"),
    [
        (1.50, 1.00, Trend.UP),
        (1.00, 1.50, Trend.DOWN),
        (1.00, 1.00, Trend.STABLE),
        (1.01, 1.00, Trend.STABLE),
        (0.99, 1.00, Trend.STABLE),
        (1.02, 1.00, Trend.UP),
        (0.98, 1.00, Trend.DOWN),
    ],
)
def test_a_difference_within_one_hundredth_is_stable(latest: float, older: float, expected: Trend) -> None:
    """±0.01 is stable, anything beyond it is a movement."""
    assert Trend.of(_reading(_NOW, latest), _old(older)) is expected


def test_the_members_are_the_contracts_words() -> None:
    """The values are the ``trend`` enum of the contract's ``Tracker``."""
    assert [member.value for member in Trend] == ["up", "stable", "down"]


def test_without_two_readings_there_is_no_trend() -> None:
    """No reading, or only one, says nothing."""
    assert Trend.of(None, None) is None
    assert Trend.of(_reading(_NOW, 1.0), None) is None
    assert Trend.of(None, _old(1.0)) is None


def test_a_comparison_reading_younger_than_a_day_gives_no_trend() -> None:
    """An hour-to-hour difference is noise, not a trend."""
    assert Trend.of(_reading(_NOW, 2.0), _reading(_NOW - TREND_SPAN_SECONDS + 1, 1.0)) is None


def test_an_infinite_ratio_is_above_every_figure() -> None:
    """Reaching infinite is up, leaving it is down, staying is stable."""
    assert Trend.of(_reading(_NOW, None, infinite=True), _old(3.0)) is Trend.UP
    assert Trend.of(_reading(_NOW, 3.0), _old(None, infinite=True)) is Trend.DOWN
    assert Trend.of(_reading(_NOW, None, infinite=True), _old(None, infinite=True)) is Trend.STABLE


def test_a_reading_without_a_ratio_gives_no_trend() -> None:
    """Volumes without a ratio are never divided into one."""
    assert Trend.of(_reading(_NOW, None), _old(1.0)) is None
    assert Trend.of(_reading(_NOW, 1.0), _old(None)) is None
    assert Trend.of(_reading(_NOW, None), _old(None, infinite=True)) is None

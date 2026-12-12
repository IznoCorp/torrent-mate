"""Tests for :func:`personalscraper.scheduler.next_fire`, the cron reading every schedule shares.

v0's ``schedule`` loop and its PM2 double-tick regressions went with v0 (K9 P16); the supervisor's
scheduler holds the once-per-boundary rule (``tests/unit/app/schedulers/test_scheduler.py``).
"""

from __future__ import annotations

from datetime import datetime

import pytest

from personalscraper import scheduler


@pytest.mark.parametrize(
    ("cron", "after", "expected"),
    [
        ("0 1 * * 1", datetime(2026, 10, 2, 12, 0), datetime(2026, 10, 5, 1, 0)),  # Monday 01:00
        ("30 4 * * 0", datetime(2026, 10, 2, 12, 0), datetime(2026, 10, 4, 4, 30)),  # Sunday
        ("30 4 * * 7", datetime(2026, 10, 2, 12, 0), datetime(2026, 10, 4, 4, 30)),  # Sunday as 7
        ("10 3,15 * * *", datetime(2026, 10, 2, 3, 10), datetime(2026, 10, 2, 15, 10)),  # strictly after
        ("0 3 * * *", datetime(2026, 10, 2, 3, 0, 0, 500), datetime(2026, 10, 3, 3, 0)),
        ("15 * * * *", datetime(2026, 10, 2, 23, 15), datetime(2026, 10, 3, 0, 15)),
        ("*/20 * * * *", datetime(2026, 10, 2, 10, 21), datetime(2026, 10, 2, 10, 40)),
        ("0 0 31 * *", datetime(2026, 10, 2, 0, 0), datetime(2026, 10, 31, 0, 0)),
    ],
)
def test_next_fire_matches_cron_semantics(cron: str, after: datetime, expected: datetime) -> None:
    """``next_fire`` is the first matching minute strictly after the instant given."""
    assert scheduler.next_fire(cron, after) == expected


@pytest.mark.parametrize("bad", ["", "* * * *", "61 * * * *", "* 24 * * *", "a * * * *", "*/0 * * * *"])
def test_a_malformed_cron_is_refused(bad: str) -> None:
    """A bad expression fails at start, not silently never."""
    with pytest.raises(ValueError):
        scheduler.next_fire(bad, datetime(2026, 10, 2))

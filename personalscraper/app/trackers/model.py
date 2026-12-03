"""The rules on a tracker's recorded figures (K5 DESIGN § 2.1).

:class:`Trend` says where a tracker's ratio is heading, from two readings the tracker itself published
(``tracker_observation``). Nothing here computes a ratio from volumes.
"""

from __future__ import annotations

import math
from enum import StrEnum
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from personalscraper.acquire.domain import TrackerObservation

__all__ = ["TREND_SPAN_SECONDS", "Trend"]

#: The comparison reading is at least this much older than the latest one (O-3 A): hour to hour is noise.
TREND_SPAN_SECONDS: Final = 24 * 60 * 60

#: A difference of ratio within this, either way, is stable.
_STABLE_BAND: Final = 0.01


class Trend(StrEnum):
    """Where a tracker's ratio is heading; the values are the contract's ``Tracker.trend`` words."""

    UP = "up"
    STABLE = "stable"
    DOWN = "down"

    @classmethod
    def of(cls, latest: TrackerObservation | None, older: TrackerObservation | None) -> Trend | None:
        """Compare the latest reading with one at least a day older.

        Args:
            latest: The tracker's newest reading.
            older: The newest reading at least :data:`TREND_SPAN_SECONDS` before it
                (``newest_before(tracker, latest.observed_at - TREND_SPAN_SECONDS)``).

        Returns:
            The trend, ``None`` (absent) when either reading is missing, when *older* is not a day
            older than *latest*, or when one of the two carries no ratio. An infinite ratio is above
            every figure.
        """
        if latest is None or older is None or latest.observed_at - older.observed_at < TREND_SPAN_SECONDS:
            return None
        now = math.inf if latest.ratio_infinite else latest.ratio
        then = math.inf if older.ratio_infinite else older.ratio
        if now is None or then is None:
            return None
        if now == then:
            return cls.STABLE
        # Rounded so that a difference of exactly 0.01 is not pushed out of the band by float arithmetic.
        difference = round(now - then, 9)
        if abs(difference) <= _STABLE_BAND:
            return cls.STABLE
        return cls.UP if difference > 0 else cls.DOWN

"""The rules on a tracker's recorded figures, and what the trackers' read side answers (K5 DESIGN § 2.1).

:class:`Trend` says where a tracker's ratio is heading, from two readings the tracker itself published
(``tracker_observation``; C411's ratio is its client's, its site's formula over its own totals). Nothing here
computes a ratio from volumes. :class:`Tracker` is the contract's
``Tracker``, built by :class:`~personalscraper.app.trackers.roster.TrackerRoster`: an account the engine
holds no reading of is UNKNOWN (``figures`` absent), never zero.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence

    from personalscraper.acquire.domain import TrackerDisabledReason, TrackerObservation

__all__ = [
    "POINTS_SPAN_SECONDS",
    "TREND_SPAN_SECONDS",
    "AccountFigures",
    "AccountPoints",
    "BrokenObligation",
    "CrossSeedSummary",
    "Disablement",
    "PointsEarned",
    "PointsUnit",
    "RatioUnknownReason",
    "Tracker",
    "Trend",
]

#: The comparison reading is at least this much older than the latest one (O-3 A): hour to hour is noise.
TREND_SPAN_SECONDS: Final = 24 * 60 * 60

#: What an account earned of its points is counted over at most this long: a week evens out the nightly payment.
POINTS_SPAN_SECONDS: Final = 7 * 24 * 60 * 60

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


class RatioUnknownReason(StrEnum):
    """Why a tracker's ratio is unknown, as a code the interface words (DOIT-2: every « nothing » has its reason).

    The values are the contract's ``Tracker.ratioUnknownReason`` words.
    """

    #: The tracker publishes no ratio: its client reads no account (digitalcore has no endpoint for a normal key)
    #: or the account answered volumes only.
    NOT_PUBLISHED = "notPublished"
    #: The tracker refused the account read for want of a right while the key itself is good (c411's key
    #: without ``profile:read``): the operator issues a key with that scope.
    KEY_LACKS_SCOPE = "keyLacksScope"
    #: The tracker refused the key (HTTP 401).
    KEY_REFUSED = "keyRefused"
    #: The tracker did not answer the account read (circuit open, timeout, connection).
    UNREACHABLE = "unreachable"
    #: The tracker answered the account read with an error, or one the client could not read.
    ERROR = "error"
    #: The tracker is switched off, so no account is read.
    SWITCHED_OFF = "switchedOff"
    #: The tracker is read and nothing failed, but no reading has landed yet (a fresh tracker, a fresh store).
    NOT_READ_YET = "notReadYet"


class PointsUnit(StrEnum):
    """What a tracker calls its points; the values are the contract's ``TrackerPoints.unit`` words."""

    ZEN = "zen"
    TOKENS = "tokens"


#: The trackers whose points are shown, and the unit each counts them in: two units are never one figure.
_POINTS_UNITS: Final = {"c411": PointsUnit.ZEN, "v3x": PointsUnit.TOKENS}


@dataclass(frozen=True)
class PointsEarned:
    """What an account earned of its points between two readings (the contract's ``TrackerPointsEarned``).

    Attributes:
        amount: The points earned, spent ones included.
        since: The earlier reading, Unix epoch seconds; the later one is the figures' own.
    """

    amount: float
    since: int


@dataclass(frozen=True)
class AccountPoints:
    """An account's points, in the tracker's own unit (the contract's ``TrackerPoints``).

    Attributes:
        unit: What the tracker calls them.
        balance: The balance; ``None`` when the tracker did not give it, never 0 for an unknown one.
        per_hour: What the account earns an hour; ``None`` when the tracker does not publish it.
        earned: What it earned over the last readings; ``None`` when the tracker publishes no total, or less
            than a day of readings holds one.
    """

    unit: PointsUnit
    balance: float | None
    per_hour: float | None
    earned: PointsEarned | None

    @classmethod
    def of(cls, readings: Sequence[TrackerObservation]) -> AccountPoints | None:
        """Read the points of an account from its latest readings.

        Args:
            readings: Readings of one tracker, oldest first.

        Returns:
            The points at the last reading; ``None`` without a reading, or for a tracker whose points are not shown.
        """
        if not readings or (unit := _POINTS_UNITS.get(readings[-1].tracker)) is None:
            return None
        latest = readings[-1]
        earned = None
        first = next((reading for reading in readings if reading.bonus_earned is not None), latest)
        if (
            first.bonus_earned is not None
            and latest.bonus_earned is not None
            and latest.observed_at - first.observed_at >= TREND_SPAN_SECONDS
            # A total that went down was corrected by the site: no gain can be read across the correction.
            and latest.bonus_earned >= first.bonus_earned
        ):
            earned = PointsEarned(amount=latest.bonus_earned - first.bonus_earned, since=first.observed_at)
        return cls(unit=unit, balance=latest.bonus, per_hour=latest.bonus_per_hour, earned=earned)


@dataclass(frozen=True)
class AccountFigures:
    """A tracker account's figures at an instant, as the tracker published them (the contract's ``TrackerFigures``).

    Attributes:
        ratio: The account's ratio; ``None`` when the tracker published none (C411 excepted: its client
            divides its totals), or it is infinite.
        ratio_infinite: The tracker says the ratio is infinite (``ratio`` is then ``None``).
        downloaded_bytes: The account's Download volume.
        uploaded_bytes: The account's Upload volume.
        observed_at: When the engine read them, Unix epoch seconds.
        points: The account's points; ``None`` for a tracker whose points are not shown.
    """

    ratio: float | None
    ratio_infinite: bool
    downloaded_bytes: int
    uploaded_bytes: int
    observed_at: int
    points: AccountPoints | None = None


@dataclass(frozen=True)
class Disablement:
    """Why a tracker is off (the contract's ``TrackerDisabled``).

    Attributes:
        by: ``"operator"`` (the setting is off), ``"failure"`` (the engine switched it off) or ``"noClient"``
            (the engine has no client for this tracker: its configuration block does nothing).
        reason: The failure's kind, ``None`` otherwise.
        since: Unix epoch seconds it has been off by failure, ``None`` otherwise.
    """

    by: Literal["operator", "failure", "noClient"]
    reason: TrackerDisabledReason | None
    since: int | None


@dataclass(frozen=True)
class BrokenObligation:
    """An obligation the engine broke whose torrent has left the client (the contract's ``BrokenObligation``).

    Attributes:
        info_hash: The torrent it was owed on.
        title: The title the engine composes for it; the hash when it composes none.
        broken_at: When it was broken, Unix epoch seconds.
        seen: Whether the operator marked it seen; seen is not gone.
    """

    info_hash: str
    title: str
    broken_at: int
    seen: bool


@dataclass(frozen=True)
class CrossSeedSummary:
    """One tracker's cross-seed at rest (the contract's ``TrackerCrossSeed``).

    Attributes:
        enabled: The tracker's own ``cross_seed`` switch.
        accepts_uploads: The tracker's own ``accepts_uploads`` switch.
        engine_enabled: The engine's ``cross_seed.enabled``.
        active: The pairs of the client's origins running on this tracker.
        failed: Those in error for a failure; a mismatch is not counted.
        last_injected_at: The last injection, stopped pairs included, Unix epoch seconds.
    """

    enabled: bool
    accepts_uploads: bool
    engine_enabled: bool
    active: int
    failed: int = 0
    last_injected_at: float | None = None


@dataclass(frozen=True)
class Tracker:
    """One configured tracker as its own subject (the contract's ``Tracker``).

    Attributes:
        name: Its configured name.
        figures: The account's latest figures, ``None`` when UNKNOWN.
        trend: Where the ratio heads, ``None`` with too little history.
        alert_threshold: The ratio under which it is in alert, ``None`` when the alert is off.
        broken_obligations: Its broken obligations whose torrent left the client.
        release_ratio: The ratio that frees a torrent written on it today, its floor plus the judge's
            margin; ``None`` when seed time alone frees one, or its rules are not written.
        enabled: The ``tracker.providers.<name>.enabled`` setting.
        disabled: ``None`` while on; who switched it off and why otherwise.
        cross_seed: Its cross-seed at rest.
        reachable: Whether it answers.
        unreachable_since: Since when it does not, ``None`` while it answers.
        ratio_unknown_reason: Why its ratio is unknown; ``None`` when the ratio is known (finite or infinite).
    """

    name: str
    figures: AccountFigures | None
    trend: Trend | None
    alert_threshold: float | None
    broken_obligations: tuple[BrokenObligation, ...]
    enabled: bool
    disabled: Disablement | None
    cross_seed: CrossSeedSummary
    reachable: bool
    unreachable_since: int | None
    ratio_unknown_reason: RatioUnknownReason | None
    release_ratio: float | None = None

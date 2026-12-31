"""The ``trackers`` tag's bodies: the contract's ``Tracker`` and what it is made of (§ 18, NE-DOIT-PAS-1).

An account the engine holds no reading of is ``figures: null``, never a zero; a field the contract
requires is always served, ``null`` included.
"""

from __future__ import annotations

from typing import Literal

from personalscraper.app.trackers.ledger import LedgerDay, LedgerThreshold, LedgerTrend, TrackerLedger
from personalscraper.app.trackers.model import (
    AccountFigures,
    AccountPoints,
    BrokenObligation,
    CrossSeedSummary,
    Disablement,
    PointsEarned,
    Tracker,
)
from personalscraper.http_v1.contract import ContractModel


class TrackerPointsEarnedModel(ContractModel):
    """The contract's ``TrackerPointsEarned``: what an account earned of its points since a reading.

    Attributes:
        amount: The points earned, spent ones included.
        since: The reading they are counted from (epoch seconds).
    """

    amount: float
    since: float

    @classmethod
    def from_earned(cls, earned: PointsEarned) -> TrackerPointsEarnedModel:
        """Map the engine's gain.

        Args:
            earned: The gain.

        Returns:
            The body.
        """
        return cls(amount=earned.amount, since=earned.since)


class TrackerPointsModel(ContractModel):
    """The contract's ``TrackerPoints``: an account's points, in the tracker's own unit.

    Attributes:
        unit: What the tracker calls them, as a code the interface words.
        balance: The balance; ``None`` when the tracker did not give it.
        per_hour: What the account earns an hour; ``None`` when the tracker does not publish it.
        earned: What it earned over the last readings; ``None`` when nothing measures it.
    """

    unit: Literal["zen", "tokens"]
    balance: float | None
    per_hour: float | None
    earned: TrackerPointsEarnedModel | None

    @classmethod
    def from_points(cls, points: AccountPoints) -> TrackerPointsModel:
        """Map the engine's points.

        Args:
            points: The points.

        Returns:
            The body.
        """
        return cls(
            unit=points.unit.value,
            balance=points.balance,
            per_hour=points.per_hour,
            earned=None if points.earned is None else TrackerPointsEarnedModel.from_earned(points.earned),
        )


class TrackerFiguresModel(ContractModel):
    """The contract's ``TrackerFigures``: an account's figures, as the tracker published them.

    Attributes:
        ratio: The account's ratio; ``None`` when none was published (C411 excepted: its site's formula
            over its own totals), or it is infinite.
        ratio_infinite: The tracker says the ratio is infinite.
        downloaded_bytes: The account's Download volume.
        uploaded_bytes: The account's Upload volume.
        observed_at: When the engine read them (epoch seconds).
        points: The account's points; ``None`` for a tracker whose points are not shown.
    """

    ratio: float | None
    ratio_infinite: bool
    downloaded_bytes: int
    uploaded_bytes: int
    observed_at: float
    points: TrackerPointsModel | None

    @classmethod
    def from_figures(cls, figures: AccountFigures) -> TrackerFiguresModel:
        """Map the engine's figures.

        Args:
            figures: The figures.

        Returns:
            The body.
        """
        return cls(
            ratio=figures.ratio,
            ratio_infinite=figures.ratio_infinite,
            downloaded_bytes=figures.downloaded_bytes,
            uploaded_bytes=figures.uploaded_bytes,
            observed_at=figures.observed_at,
            points=None if figures.points is None else TrackerPointsModel.from_points(figures.points),
        )


class TrackerDisabledModel(ContractModel):
    """The contract's ``TrackerDisabled``: who switched a tracker off, and why.

    Attributes:
        by: The operator, a failure, or ``noClient``: the engine has no client for this tracker.
        reason: The failure's kind; ``None`` otherwise.
        since: Since when it is off by failure (epoch seconds); ``None`` otherwise.
    """

    by: Literal["operator", "failure", "noClient"]
    reason: Literal["identifierRefused", "unreachable", "other", None]
    since: float | None

    @classmethod
    def from_disablement(cls, disabled: Disablement) -> TrackerDisabledModel:
        """Map the engine's disablement.

        Args:
            disabled: The disablement.

        Returns:
            The body.
        """
        return cls(by=disabled.by, reason=disabled.reason, since=disabled.since)


class BrokenObligationModel(ContractModel):
    """The contract's ``BrokenObligation``: an obligation broken whose torrent left the client.

    Attributes:
        info_hash: The torrent it was owed on.
        title: The title the engine composes for it.
        broken_at: When it was broken (epoch seconds).
        seen: Whether the operator marked it seen; seen is not gone.
    """

    info_hash: str
    title: str
    broken_at: float
    seen: bool

    @classmethod
    def from_broken(cls, broken: BrokenObligation) -> BrokenObligationModel:
        """Map the engine's broken obligation.

        Args:
            broken: The obligation.

        Returns:
            The body.
        """
        return cls(info_hash=broken.info_hash, title=broken.title, broken_at=broken.broken_at, seen=broken.seen)


class TrackerCrossSeedModel(ContractModel):
    """The contract's ``TrackerCrossSeed``: one tracker's cross-seed at rest.

    Attributes:
        enabled: The tracker's own cross-seed switch.
        accepts_uploads: The tracker's own « accepte les uploads » switch.
        engine_enabled: The engine's cross-seed switch.
        active: Pairs running on this tracker now.
        failed: Pairs in error for a failure.
        last_injected_at: The last injection (epoch seconds); ``None`` when none.
    """

    enabled: bool
    accepts_uploads: bool
    engine_enabled: bool
    active: int
    failed: int
    last_injected_at: float | None

    @classmethod
    def from_summary(cls, summary: CrossSeedSummary) -> TrackerCrossSeedModel:
        """Map the engine's summary.

        Args:
            summary: The summary.

        Returns:
            The body.
        """
        return cls(
            enabled=summary.enabled,
            accepts_uploads=summary.accepts_uploads,
            engine_enabled=summary.engine_enabled,
            active=summary.active,
            failed=summary.failed,
            last_injected_at=summary.last_injected_at,
        )


class TrackerModel(ContractModel):
    """The contract's ``Tracker``: one configured tracker as its own subject.

    Attributes:
        name: Its configured name.
        figures: The account's latest figures; ``None`` when unknown.
        trend: Where the ratio heads; ``None`` with too little history.
        alert_threshold: The ratio under which it is in alert; ``None`` when the alert is off.
        release_ratio: The ratio that frees a torrent written on it today; ``None`` when none does.
        broken_obligations: Its broken obligations whose torrent left the client.
        enabled: The tracker's ``enabled`` setting.
        disabled: ``None`` while on; who switched it off and why otherwise.
        cross_seed: Its cross-seed at rest.
        reachable: Whether it answers.
        unreachable_since: Since when it does not (epoch seconds).
        ratio_unknown_reason: Why its ratio is unknown, as a code the interface words; ``None`` when it is known.
    """

    name: str
    figures: TrackerFiguresModel | None
    trend: Literal["up", "stable", "down", None]
    alert_threshold: float | None
    release_ratio: float | None
    broken_obligations: list[BrokenObligationModel]
    enabled: bool
    disabled: TrackerDisabledModel | None
    cross_seed: TrackerCrossSeedModel
    reachable: bool
    unreachable_since: float | None
    ratio_unknown_reason: Literal[
        "notPublished", "keyLacksScope", "keyRefused", "unreachable", "error", "switchedOff", "notReadYet", None
    ]

    @classmethod
    def from_tracker(cls, tracker: Tracker) -> TrackerModel:
        """Map the read model's tracker.

        Args:
            tracker: The tracker.

        Returns:
            The body.
        """
        return cls(
            name=tracker.name,
            figures=None if tracker.figures is None else TrackerFiguresModel.from_figures(tracker.figures),
            trend=None if tracker.trend is None else tracker.trend.value,
            alert_threshold=tracker.alert_threshold,
            release_ratio=tracker.release_ratio,
            broken_obligations=[BrokenObligationModel.from_broken(one) for one in tracker.broken_obligations],
            enabled=tracker.enabled,
            disabled=None if tracker.disabled is None else TrackerDisabledModel.from_disablement(tracker.disabled),
            cross_seed=TrackerCrossSeedModel.from_summary(tracker.cross_seed),
            reachable=tracker.reachable,
            unreachable_since=tracker.unreachable_since,
            ratio_unknown_reason=(None if tracker.ratio_unknown_reason is None else tracker.ratio_unknown_reason.value),
        )


class TrackerLedgerDayModel(ContractModel):
    """The contract's ``TrackerLedgerDay``: what an account moved in one day.

    Attributes:
        day: The calendar day in Europe/Paris, ``YYYY-MM-DD``.
        uploaded_bytes: Bytes uploaded; ``None`` when nothing measures it.
        downloaded_bytes: Bytes downloaded; ``None`` when nothing measures it.
        state: How much of the day the figures cover.
    """

    day: str
    uploaded_bytes: int | None
    downloaded_bytes: int | None
    state: Literal["whole", "running", "partial", "unmeasured", "unread"]

    @classmethod
    def from_day(cls, day: LedgerDay) -> TrackerLedgerDayModel:
        """Map the ledger's day.

        Args:
            day: The day.

        Returns:
            The body.
        """
        return cls(
            day=day.day,
            uploaded_bytes=day.uploaded_bytes,
            downloaded_bytes=day.downloaded_bytes,
            state=day.state.value,
        )


class TrackerLedgerTrendModel(ContractModel):
    """The contract's ``TrackerLedgerTrend``: the rate an account moves at, and the period it rests on.

    Attributes:
        since: The reading the period starts at (epoch seconds).
        until: The reading it ends at (epoch seconds).
        uploaded_per_day: Bytes uploaded per day.
        downloaded_per_day: Bytes downloaded per day.
    """

    since: float
    until: float
    uploaded_per_day: int
    downloaded_per_day: int

    @classmethod
    def from_trend(cls, trend: LedgerTrend) -> TrackerLedgerTrendModel:
        """Map the ledger's trend.

        Args:
            trend: The trend.

        Returns:
            The body.
        """
        return cls(
            since=trend.since,
            until=trend.until,
            uploaded_per_day=trend.uploaded_per_day,
            downloaded_per_day=trend.downloaded_per_day,
        )


class TrackerLedgerThresholdModel(ContractModel):
    """The contract's ``TrackerLedgerThreshold``: the room before one threshold, and when it is crossed.

    Attributes:
        kind: The operator's alert, the account's floor or the target.
        ratio: Its value.
        below: Whether the account is under it; ``None`` when unknown.
        download_room_bytes: What can still be downloaded before it is crossed; ``None`` when under, or unknown.
        upload_missing_bytes: What must be uploaded to be back at it; ``None`` when not under, or unknown.
        outlook: What the present rate says of the crossing.
        crosses_at: The crossing's date (epoch seconds), with the outlook ``dated`` alone.
    """

    kind: Literal["alert", "floor", "target"]
    ratio: float
    below: bool | None
    download_room_bytes: int | None
    upload_missing_bytes: int | None
    outlook: Literal["dated", "beyondYear", "never", "unknown"]
    crosses_at: float | None

    @classmethod
    def from_threshold(cls, threshold: LedgerThreshold) -> TrackerLedgerThresholdModel:
        """Map the ledger's threshold.

        Args:
            threshold: The threshold.

        Returns:
            The body.
        """
        return cls(
            kind=threshold.kind.value,
            ratio=threshold.ratio,
            below=threshold.below,
            download_room_bytes=threshold.download_room_bytes,
            upload_missing_bytes=threshold.upload_missing_bytes,
            outlook=threshold.outlook.value,
            crosses_at=threshold.crosses_at,
        )


class TrackerLedgerModel(ContractModel):
    """The contract's ``TrackerLedger``: a tracker account day by day, its rate and its room.

    Attributes:
        tracker: The tracker's configured name.
        observed_at: The last reading (epoch seconds); ``None`` when the account was never read.
        days: The period's days, oldest first, today last, none left out.
        trend: The rate over the period; ``None`` with too few recent readings.
        thresholds: The thresholds that are set.
        room_unknown_reason: Why they carry no room, as a code the interface words; ``None`` when they do.
    """

    tracker: str
    observed_at: float | None
    days: list[TrackerLedgerDayModel]
    trend: TrackerLedgerTrendModel | None
    thresholds: list[TrackerLedgerThresholdModel]
    room_unknown_reason: Literal["notRead", "ratioNotPublished", "ratioNotFromVolumes", None]

    @classmethod
    def from_ledger(cls, ledger: TrackerLedger) -> TrackerLedgerModel:
        """Map the read model's ledger.

        Args:
            ledger: The ledger.

        Returns:
            The body.
        """
        return cls(
            tracker=ledger.tracker,
            observed_at=ledger.observed_at,
            days=[TrackerLedgerDayModel.from_day(one) for one in ledger.days],
            trend=None if ledger.trend is None else TrackerLedgerTrendModel.from_trend(ledger.trend),
            thresholds=[TrackerLedgerThresholdModel.from_threshold(one) for one in ledger.thresholds],
            room_unknown_reason=(None if ledger.room_unknown_reason is None else ledger.room_unknown_reason.value),
        )

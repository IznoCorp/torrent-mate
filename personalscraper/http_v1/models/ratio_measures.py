"""The ratio module's bodies (form B): the contract's ``RatioCost``, ``RatioCosts`` and ``TorrentYield``.

An unknown cost is ``null`` and never 0; a period says where its figures really start; every figure is this
environment's own, never an account's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.http_v1.contract import ContractModel

if TYPE_CHECKING:
    from personalscraper.acquire.ratio_cost import CountedDownload, RatioCost
    from personalscraper.app.trackers.ratio_measures import RatioCosts, TorrentYield


class RatioCostModel(ContractModel):
    """The contract's ``RatioCost``: what taking one release adds to the account's counted download.

    Attributes:
        size_bytes: The release's size.
        download_factor: The share of it the tracker counts (0 freeleech, 0.5 silverleech, 1 whole); ``None``
            when it did not say.
        cost_bytes: The bytes counted; ``None``, unknown, when the factor or the size is.
    """

    size_bytes: int
    download_factor: float | None
    cost_bytes: int | None

    @classmethod
    def from_cost(cls, cost: RatioCost) -> RatioCostModel:
        """Map one cost.

        Args:
            cost: The release's size and factor.

        Returns:
            The body.
        """
        return cls(size_bytes=cost.size_bytes, download_factor=cost.download_factor, cost_bytes=cost.cost_bytes)


class CountedDownloadModel(ContractModel):
    """The contract's ``CountedDownload``: what this environment took from one tracker over a period.

    Attributes:
        tracker: The tracker's configured name.
        grabs: The releases taken.
        taken_bytes: Their sizes added up.
        counted_bytes: The bytes counted, of the grabs whose cost is known.
        unknown_grabs: The grabs whose cost is unknown, of which ``counted_bytes`` holds nothing.
    """

    tracker: str
    grabs: int
    taken_bytes: int
    counted_bytes: int
    unknown_grabs: int

    @classmethod
    def from_counted(cls, tracker: str, counted: CountedDownload) -> CountedDownloadModel:
        """Map one tracker's total.

        Args:
            tracker: The tracker's configured name.
            counted: Its total.

        Returns:
            The body.
        """
        return cls(
            tracker=tracker,
            grabs=counted.grabs,
            taken_bytes=counted.taken_bytes,
            counted_bytes=counted.counted_bytes,
            unknown_grabs=counted.unknown_grabs,
        )


class CountedPeriodModel(ContractModel):
    """The contract's ``CountedPeriod``: one period's totals.

    Attributes:
        days: How many days it holds, today included; ``None`` for everything recorded.
        starts_at: Where the figures really start (epoch seconds): the recording's start when it is later
            than the period's.
        trackers: One per tracker something was taken from.
    """

    days: int | None
    starts_at: float
    trackers: list[CountedDownloadModel]


class RatioCostsModel(ContractModel):
    """The contract's ``RatioCosts``: what this environment's own grabs cost in ratio.

    Attributes:
        since: When the grabs started to be recorded (epoch seconds); ``None`` when nothing dates it.
        periods: The periods, the shortest first; none without a start.
    """

    since: float | None
    periods: list[CountedPeriodModel]

    @classmethod
    def from_costs(cls, costs: RatioCosts) -> RatioCostsModel:
        """Map the totals.

        Args:
            costs: The totals.

        Returns:
            The body.
        """
        return cls(
            since=costs.since,
            periods=[
                CountedPeriodModel(
                    days=period.days,
                    starts_at=period.starts_at,
                    trackers=[
                        CountedDownloadModel.from_counted(name, counted)
                        for name, counted in sorted(period.trackers.items())
                    ],
                )
                for period in costs.periods
            ],
        )


class RecentYieldModel(ContractModel):
    """The contract's ``RecentYield``: a torrent's yield over its last days.

    Attributes:
        days: How many days the figure really rests on.
        uploaded_bytes: What was sent in them.
        ratio: GiB sent per GiB kept, in them.
    """

    days: float
    uploaded_bytes: int
    ratio: float


class TorrentYieldModel(ContractModel):
    """The contract's ``TorrentYield``: what one torrent gave back for the room it takes.

    Attributes:
        info_hash: Its hash.
        tracker: The configured tracker it runs on; ``None`` when none.
        size_bytes: Its size.
        uploaded_bytes: What it sent since the client first added it.
        ratio: GiB sent per GiB kept, since then.
        added_at: When the client first added it (epoch seconds); ``None`` when it did not say.
        sampled_at: When its counter was last read (epoch seconds).
        recent: The same over its last days; ``None`` when the readings are too few.
    """

    info_hash: str
    tracker: str | None
    size_bytes: int
    uploaded_bytes: int
    ratio: float
    added_at: float | None
    sampled_at: float
    recent: RecentYieldModel | None

    @classmethod
    def from_yield(cls, given: TorrentYield) -> TorrentYieldModel:
        """Map one torrent's yield.

        Args:
            given: The yield; its size is above 0 (the sweep samples no other).

        Returns:
            The body.
        """
        upload, recent = given.upload, given.recent
        size = upload.reading.size_bytes
        return cls(
            info_hash=upload.reading.info_hash,
            tracker=upload.reading.tracker,
            size_bytes=size,
            uploaded_bytes=upload.uploaded_bytes,
            ratio=upload.uploaded_bytes / size,
            added_at=upload.first_added_at,
            sampled_at=upload.sampled_at,
            recent=None
            if recent is None
            else RecentYieldModel(
                days=recent.seconds / 86400,
                uploaded_bytes=recent.uploaded_bytes,
                ratio=recent.uploaded_bytes / size,
            ),
        )

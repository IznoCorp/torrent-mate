"""What a release costs in ratio, and what a held torrent gives back: the arithmetic (ratio module, form B).

Measured and computed, never decided on: nothing here starts, prefers, refuses or stops a download, removes
a torrent or changes a seeding obligation (the operator's ruling of 2026-12-25).

* :class:`RatioCost`: a release's size times the share of it its tracker counts. A share the tracker did
  not state, or a size it did not state, makes the cost UNKNOWN: never 0, never free.
* :func:`counted_by_tracker`: the counted download of this environment's own grabs. A tracker account is
  shared by three environments and by torrents added by hand: this is never the account's volume.
* :func:`next_reading` and :func:`recent_upload`: a torrent's upload since its first add, through a counter
  that starts again, and over the last days, with the period the figure really rests on.

Pure: no clock, no store.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

__all__ = [
    "COUNTED_PERIODS_DAYS",
    "RECENT_DAYS",
    "CountedDownload",
    "GrabCost",
    "RatioCost",
    "RecentUpload",
    "TorrentUpload",
    "UploadPoint",
    "UploadReading",
    "counted_by_tracker",
    "next_reading",
    "local_day",
    "period_start",
    "recent_upload",
]

#: The operator's days: a period starts at midnight in Paris, whatever the machine's own zone.
_DAY_ZONE: Final = ZoneInfo("Europe/Paris")

#: The periods the counted download is totalled over, in Paris days, today included.
COUNTED_PERIODS_DAYS: Final = (7, 30)

#: How many days back the recent yield looks.
RECENT_DAYS: Final = 7

_DAY_SECONDS: Final = 24 * 60 * 60


@dataclass(frozen=True)
class RatioCost:
    """What taking a release adds to the account's counted download.

    Attributes:
        size_bytes: The release's size, 0 when the tracker stated none.
        download_factor: The share of the size the tracker counts (0 freeleech, 0.5 silverleech, 1 whole),
            ``None`` when it stated none.
    """

    size_bytes: int
    download_factor: float | None

    @property
    def cost_bytes(self) -> int | None:
        """The bytes the tracker counts.

        Returns:
            The size times the factor; ``None``, unknown, when the factor or a needed size was not stated.
        """
        if self.download_factor is None:
            return None
        if self.download_factor == 0:
            return 0
        return None if self.size_bytes <= 0 else round(self.size_bytes * self.download_factor)


@dataclass(frozen=True)
class GrabCost:
    """One grab's cost, fixed at the instant of the take (``grab_cost``, migration 054).

    Attributes:
        info_hash: The torrent taken, lower-case.
        taken_at: When, Unix epoch seconds.
        tracker: The tracker it was taken from.
        cost: The release's size and the factor the grab's own search read.
    """

    info_hash: str
    taken_at: int
    tracker: str
    cost: RatioCost


@dataclass(frozen=True)
class CountedDownload:
    """What this environment took from one tracker over a period.

    Attributes:
        grabs: The releases taken.
        taken_bytes: Their sizes added up.
        counted_bytes: The bytes counted, of the grabs whose cost is known.
        unknown_grabs: The grabs whose cost is unknown: ``counted_bytes`` holds nothing of them.
    """

    grabs: int = 0
    taken_bytes: int = 0
    counted_bytes: int = 0
    unknown_grabs: int = 0


@dataclass(frozen=True)
class UploadReading:
    """What the client says of one complete torrent at a sweep.

    Attributes:
        info_hash: Its hash, lower-case.
        name: Its name.
        tracker: The configured tracker it runs on, ``None`` when none.
        size_bytes: Its size.
        added_at: When the client added it, Unix epoch seconds; ``None`` when it does not say.
        counter_bytes: The client's own counter of what it sent.
    """

    info_hash: str
    name: str
    tracker: str | None
    size_bytes: int
    added_at: int | None
    counter_bytes: int


@dataclass(frozen=True)
class TorrentUpload:
    """What is kept of one torrent, after its removal too (``torrent_upload``, migration 054).

    Attributes:
        reading: The client's last reading of it.
        first_added_at: When the client first added it, ``None`` when it never said.
        uploaded_bytes: What it sent since then.
        sampled_at: When the last reading was made, Unix epoch seconds.
    """

    reading: UploadReading
    first_added_at: int | None
    uploaded_bytes: int
    sampled_at: int


@dataclass(frozen=True)
class UploadPoint:
    """A torrent's upload since its first add, at an instant.

    Attributes:
        at: Unix epoch seconds.
        uploaded_bytes: What it had sent then.
    """

    at: int
    uploaded_bytes: int


@dataclass(frozen=True)
class RecentUpload:
    """A torrent's upload over its last days.

    Attributes:
        seconds: The period the figure rests on, which a gap in the readings makes longer than asked.
        uploaded_bytes: What was sent in it.
    """

    seconds: int
    uploaded_bytes: int


def local_day(at: int) -> date:
    """Name the day of an instant, in Paris.

    Args:
        at: Unix epoch seconds.

    Returns:
        The day.
    """
    return datetime.fromtimestamp(at, tz=UTC).astimezone(_DAY_ZONE).date()


def period_start(now: int, days: int) -> int:
    """Say when a period of whole Paris days starts, today being its last.

    Args:
        now: Unix epoch seconds.
        days: How many days it holds, today included.

    Returns:
        Midnight in Paris of its first day, Unix epoch seconds (a day of 23 or 25 hours counts as one).
    """
    first = local_day(now) - timedelta(days=days - 1)
    return int(datetime.combine(first, time.min, tzinfo=_DAY_ZONE).timestamp())


def counted_by_tracker(grabs: Iterable[GrabCost]) -> dict[str, CountedDownload]:
    """Total the counted download of grabs, tracker by tracker.

    Args:
        grabs: This environment's own grabs, over the period asked.

    Returns:
        Tracker name to its total; a tracker nothing was taken from is absent.
    """
    totals: dict[str, CountedDownload] = {}
    for grab in grabs:
        held = totals.get(grab.tracker, CountedDownload())
        counted = grab.cost.cost_bytes
        totals[grab.tracker] = CountedDownload(
            grabs=held.grabs + 1,
            taken_bytes=held.taken_bytes + grab.cost.size_bytes,
            counted_bytes=held.counted_bytes + (counted or 0),
            unknown_grabs=held.unknown_grabs + (counted is None),
        )
    return totals


def next_reading(held: TorrentUpload | None, reading: UploadReading, now: int) -> TorrentUpload:
    """Add a reading of the client's counter to what is kept of a torrent.

    The counter is the client's: it starts again at 0 when the torrent is removed then added again, which a
    later ``added_at`` tells. A counter that goes DOWN with no later add is the client restored from an
    older state (a machine that stopped short): nothing is added for it, and the count goes on from there.

    Args:
        held: What is kept of the torrent, ``None`` at its first reading.
        reading: What the client says now.
        now: Unix epoch seconds of the reading.

    Returns:
        What to keep.
    """
    if held is None:
        return TorrentUpload(reading, reading.added_at, reading.counter_bytes, now)
    before = held.reading
    added_again = reading.added_at is not None and before.added_at is not None and reading.added_at > before.added_at
    gained = reading.counter_bytes if added_again else max(0, reading.counter_bytes - before.counter_bytes)
    return TorrentUpload(
        # A tracker or a date the client does not report this time is not taken away.
        replace(
            reading,
            tracker=before.tracker if reading.tracker is None else reading.tracker,
            added_at=before.added_at if reading.added_at is None else reading.added_at,
        ),
        reading.added_at if held.first_added_at is None else held.first_added_at,
        held.uploaded_bytes + gained,
        now,
    )


def recent_upload(upload: TorrentUpload, days: Sequence[UploadPoint]) -> RecentUpload | None:
    """Say what a torrent sent over its last days, and over how long that was measured.

    Args:
        upload: What is kept of the torrent.
        days: Its daily readings, oldest first.

    Returns:
        The upload since the newest reading at least :data:`RECENT_DAYS` days before the last one (older
        when the readings have a gap); since its first add when that is more recent; else since its oldest
        reading. ``None`` when less than a day separates the two: too short a history says nothing.
    """
    window_start = upload.sampled_at - RECENT_DAYS * _DAY_SECONDS
    start = next((point for point in reversed(days) if point.at <= window_start), None)
    if start is None and upload.first_added_at is not None and upload.first_added_at >= window_start:
        start = UploadPoint(upload.first_added_at, 0)
    if start is None and days:
        start = days[0]
    if start is None or upload.sampled_at - start.at < _DAY_SECONDS:
        return None
    return RecentUpload(upload.sampled_at - start.at, upload.uploaded_bytes - start.uploaded_bytes)

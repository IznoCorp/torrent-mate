"""The ratio module's own measures, as served (form B, parts 2 and 4): the counted downloads and the yields.

What this environment took, from its own recorded grabs, and what each of its torrents gave back, from the
client's own counters. Never an account's volume: a tracker account is shared by three environments and by
torrents added by hand. Read from ``acquire.db`` alone: no tracker and no download client is called, and
nothing here decides anything.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING

from personalscraper.acquire.ratio_cost import (
    COUNTED_PERIODS_DAYS,
    CountedDownload,
    RecentUpload,
    TorrentUpload,
    counted_by_tracker,
    period_start,
    recent_upload,
)
from personalscraper.app.accounts.authorise import requires

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.app.accounts.actor import Actor

__all__ = ["CountedPeriod", "RatioCosts", "RatioMeasureService", "TorrentYield"]


@dataclass(frozen=True)
class CountedPeriod:
    """The counted download of this environment over one period.

    Attributes:
        days: How many Paris days it holds, today included; ``None`` for everything recorded.
        starts_at: Where the figures really start: the period's first midnight, or the start of the
            recording when it is later. Unix epoch seconds.
        trackers: Tracker name to its total; one nothing was taken from is absent.
    """

    days: int | None
    starts_at: int
    trackers: dict[str, CountedDownload]


@dataclass(frozen=True)
class RatioCosts:
    """What this environment's own grabs cost in ratio.

    Attributes:
        since: When the grabs started to be recorded; ``None`` when nothing dates it, and no period is
            then served.
        periods: The periods, the shortest first.
    """

    since: int | None
    periods: tuple[CountedPeriod, ...]


@dataclass(frozen=True)
class TorrentYield:
    """What one torrent gave back for the room it takes.

    Attributes:
        upload: What is kept of it, after its removal too.
        recent: Its upload over its last days, ``None`` when the readings are too few to say.
    """

    upload: TorrentUpload
    recent: RecentUpload | None


class RatioMeasureService:
    """``readRatioCosts`` and ``readTorrentYields``."""

    def __init__(self, open_store: Callable[[], AcquireStore], *, clock: Callable[[], float] = time.time) -> None:
        """Bind the reads to their store.

        Args:
            open_store: Opens ``acquire.db`` for one read; the store is closed after it.
            clock: Unix epoch seconds now, which the periods end at.
        """
        self._open_store = open_store
        self._clock = clock

    @requires("readRatioCosts")
    def read_costs(self, actor: Actor) -> RatioCosts:
        """Total what this environment's grabs cost, by tracker and by period.

        Args:
            actor: Who asks; needs ``trackers.view``.

        Returns:
            The totals.
        """
        now = int(self._clock())
        with closing(self._open_store()) as store:
            since = store.grab_costs.recorded_since()
            if since is None:
                return RatioCosts(None, ())
            grabs = store.grab_costs.taken_since(0)
        starts = [(days, max(since, period_start(now, days))) for days in COUNTED_PERIODS_DAYS]
        periods = [
            CountedPeriod(days, start, counted_by_tracker(grab for grab in grabs if grab.taken_at >= start))
            for days, start in starts
        ]
        return RatioCosts(since, (*periods, CountedPeriod(None, since, counted_by_tracker(grabs))))

    @requires("readTorrentYields")
    def read_yields(self, actor: Actor) -> tuple[TorrentYield, ...]:
        """Read what each torrent of this environment gave back, the removed ones included.

        Args:
            actor: Who asks; needs ``trackers.view``.

        Returns:
            One per torrent a sweep has read.
        """
        with closing(self._open_store()) as store:
            return tuple(
                TorrentYield(upload, recent_upload(upload, days)) for upload, days in store.torrent_uploads.all()
            )

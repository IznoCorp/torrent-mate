"""Tracker family public surface.

Exposes the tracker-agnostic fetch boundary (D1) and the tracker-family error
types so callers can resolve a :class:`~personalscraper.api.tracker._base.TrackerResult`
into a :class:`~personalscraper.api.torrent._base.TorrentSource` without reaching
into private modules.

It also exposes the ranking surface (:class:`TrackerResult`, :class:`RankingConfig`, :func:`rank`)
so the application layer scores results with the engine's own ``rank()`` rather than a copy.

Finally the health probe's surface (K5): the capability protocols a probe asks of a client
(:class:`AccountStatsReadable`, :class:`CategoryListable`), the boot-config error and
:func:`failure_kind`, which names what a failed call says about the tracker.

Design: §5.2, §5.3, §7 (D1/D4).
"""

from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._contracts import AccountStatsReadable, CategoryListable
from personalscraper.api.tracker._errors import TorrentFetchError, TrackerAuthError, TrackerConfigError
from personalscraper.api.tracker._fetch import fetch_torrent_source, resolve_source
from personalscraper.api.tracker._ranking import RankingConfig, rank
from personalscraper.api.tracker._registry import failure_kind

__all__ = [
    "AccountStatsReadable",
    "CategoryListable",
    "RankingConfig",
    "TorrentFetchError",
    "TrackerAuthError",
    "TrackerConfigError",
    "TrackerResult",
    "failure_kind",
    "fetch_torrent_source",
    "rank",
    "resolve_source",
]

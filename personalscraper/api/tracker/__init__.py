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

The seed sweep job's two names (``build_tracker_client``, ``resolve_active``) are resolved on first
access: the factory pulls every tracker client.

Design: §5.2, §5.3, §7 (D1/D4).
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._contracts import AccountStatsReadable, CategoryListable, RecentListable
from personalscraper.api.tracker._errors import TorrentFetchError, TrackerAuthError, TrackerConfigError, TrackerError
from personalscraper.api.tracker._fetch import fetch_torrent_source, resolve_source
from personalscraper.api.tracker._ranking import RankingConfig, rank
from personalscraper.api.tracker._registry import failure_kind

if TYPE_CHECKING:
    from personalscraper.api._activation import resolve_active as resolve_active
    from personalscraper.api.tracker._factory import build_tracker_client as build_tracker_client
    from personalscraper.api.tracker._factory import publishes_account_stats as publishes_account_stats
    from personalscraper.api.tracker._publish import CategoryNamer as CategoryNamer
    from personalscraper.api.tracker._publish import DraftKeeper as DraftKeeper

#: Public name -> the module that defines it, imported on first access.
_LAZY: dict[str, str] = {
    "CategoryNamer": "personalscraper.api.tracker._publish",
    "DraftKeeper": "personalscraper.api.tracker._publish",
    "build_tracker_client": "personalscraper.api.tracker._factory",
    "publishes_account_stats": "personalscraper.api.tracker._factory",
    "resolve_active": "personalscraper.api._activation",
}

__all__ = [
    "AccountStatsReadable",
    "CategoryListable",
    "CategoryNamer",
    "DraftKeeper",
    "RankingConfig",
    "RecentListable",
    "TorrentFetchError",
    "TrackerAuthError",
    "TrackerConfigError",
    "TrackerError",
    "TrackerResult",
    "build_tracker_client",
    "failure_kind",
    "fetch_torrent_source",
    "publishes_account_stats",
    "rank",
    "resolve_active",
    "resolve_source",
]


def __getattr__(name: str) -> Any:
    """Resolve a lazy public name on first access (PEP 562).

    Args:
        name: The attribute looked up on the package.

    Returns:
        The object the name stands for.

    Raises:
        AttributeError: ``name`` is not one of this package's public names.
    """
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(module), name)

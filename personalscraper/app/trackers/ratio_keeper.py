"""RWK's room (the Ratio Warm Keeper): what its torrents take of their ceiling, all environments together.

A read alone: nothing here searches, downloads or removes. The environments share one client and one
disk, so the room counts every torrent carrying a ``rwk-`` tag, whichever added it. What cannot be read
is unknown, never 0: a zero would read as room left.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from personalscraper.api.torrent import is_ratio
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.trackers.entries import list_client, own_entries
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.trackers.entries import ClientSession
    from personalscraper.conf.models.config import Config

__all__ = ["RatioKeeper", "RatioKeeperService"]

log = get_logger("app.trackers.ratio_keeper")

_GIB: Final = 1024**3


@dataclass(frozen=True)
class RatioKeeper:
    """The room RWK takes, and its bounds.

    Attributes:
        client_available: Whether the download client answered.
        client_off: Whether it is switched off, rather than silent.
        tag: The tag of this environment's ratio torrents, ``None`` when none is set.
        ceiling_bytes: The most every environment's may take together.
        used_bytes: What they take, ``None`` when it is not known.
        others_bytes: The part of it the other environments' take, ``None`` likewise.
        free_space_floor_bytes: The free space their disk must keep.
        free_space_bytes: Its free space now, ``None`` when no folder is set or it cannot be read.
        folder_set: Whether the arrival folder is set.
    """

    client_available: bool
    client_off: bool
    tag: str | None
    ceiling_bytes: int
    used_bytes: int | None
    others_bytes: int | None
    free_space_floor_bytes: int
    free_space_bytes: int | None
    folder_set: bool


def ratio_bytes(items: Iterable[TorrentItem]) -> int | None:
    """Add up the full sizes of the ratio torrents.

    Args:
        items: Torrents of the client.

    Returns:
        The bytes, ``None`` when the size of one of them is not known (a magnet still reading its files).
    """
    sizes = [item.size_bytes for item in items if is_ratio(item)]
    return sum(sizes) if all(size > 0 for size in sizes) else None


def _free_space(folder: Path | None) -> int | None:
    """Read the free space of the disk a folder is on.

    Args:
        folder: The folder, ``None`` when none is set.

    Returns:
        The bytes, ``None`` with no folder or when it cannot be read.
    """
    if folder is None:
        return None
    try:
        return shutil.disk_usage(folder).free
    except OSError as exc:
        log.warning("app.trackers.ratio_keeper.disk_unread", error=type(exc).__name__)
        return None


class RatioKeeperService:
    """``readRatioKeeper``."""

    def __init__(self, session: ClientSession, *, switches: Callable[[], Config]) -> None:
        """Bind the read to the client and the settings.

        Args:
            session: Borrows the download client.
            switches: The configuration, RWK's settings as the files say them now.
        """
        self._session = session
        self._switches = switches

    @requires("readRatioKeeper")
    def read(self, actor: Actor) -> RatioKeeper:
        """Read the room RWK takes.

        Args:
            actor: Who asks; needs ``trackers.view``.

        Returns:
            The room and its bounds.
        """
        config = self._switches()
        scope = config.torrent.active_scope()
        items = list_client(self._session)
        used = None if items is None else ratio_bytes(items)
        own = None if items is None else ratio_bytes(own_entries(items, config.torrent))
        return RatioKeeper(
            client_available=items is not None,
            client_off=items is None and config.torrent.client_off(),
            tag=None if scope is None else scope.ratio_tag,
            ceiling_bytes=round(config.rwk.disk_ceiling_gb * _GIB),
            used_bytes=used,
            others_bytes=None if used is None or own is None else used - own,
            free_space_floor_bytes=round(config.rwk.free_space_floor_gb * _GIB),
            free_space_bytes=_free_space(config.rwk.download_dir),
            folder_set=config.rwk.download_dir is not None,
        )

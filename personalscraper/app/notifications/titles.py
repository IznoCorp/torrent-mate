"""The medium an obligation's push names (``PushCode``: « ``title`` as the engine composes it »).

The events of an obligation carry its torrent's hash, never a title. :func:`medium_title` reads it from
``acquire.db``, most telling first: the follow the grab served (with its season and episode), the release
that was grabbed, then the folder or file the media went to, and last the short hash. Never invented.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.store import ConcreteAcquireStore

__all__ = ["medium_title"]

log = get_logger("app.notifications.titles")

#: The video extensions a file's name loses to read as a title.
_VIDEO_SUFFIXES: Final = (".mkv", ".mp4", ".avi")


def _path_title(path: str | None) -> str | None:
    """Name a dispatched folder or file.

    Args:
        path: The path, or ``None``.

    Returns:
        Its last part, a video extension stripped; ``None`` when there is none.
    """
    if not path:
        return None
    name = PurePosixPath(path.rstrip("/")).name
    if name.lower().endswith(_VIDEO_SUFFIXES):
        name = PurePosixPath(name).stem
    return name or None


def _stored_title(store: ConcreteAcquireStore, info_hash: str, dispatched_path: str | None) -> str | None:
    """Read the title from ``acquire.db``.

    Args:
        store: The acquire store.
        info_hash: The torrent's hash.
        dispatched_path: Where the event says the files went, if it says.

    Returns:
        The title, ``None`` when nothing names the torrent.
    """
    row = store.provenance.by_hash(info_hash)
    if row is not None and row.followed_id is not None:
        followed = store.follow.get(row.followed_id)
        if followed is not None:
            if row.season is not None and row.episode is not None:
                return f"{followed.title} S{row.season:02d}E{row.episode:02d}"
            if row.season is not None:
                return f"{followed.title} S{row.season:02d}"
            return followed.title
    if row is not None and row.release_name:
        return row.release_name
    named = _path_title(dispatched_path) or (_path_title(row.dispatch_path) if row is not None else None)
    if named:
        return named
    obligation = store.seed.find_active_by_hash(info_hash)
    return _path_title(obligation.dispatched_path) if obligation is not None else None


def medium_title(open_store: Callable[[], ConcreteAcquireStore], info_hash: str, dispatched_path: str | None) -> str:
    """Name the medium of a torrent, fail-soft.

    Args:
        open_store: Builds an acquire store of this call's own, closed here: the call may come from any
            thread, and a connection belongs to the thread that opened it.
        info_hash: The torrent's hash, in any letter case.
        dispatched_path: Where the event says the files went, if it says.

    Returns:
        The title; the dispatched folder's name, then the short hash, when ``acquire.db`` cannot be read.
    """
    lower = info_hash.lower()
    try:
        store = open_store()
        try:
            title = _stored_title(store, lower, dispatched_path)
        finally:
            store.close()
    except Exception:  # an unreadable store must not cost the push its send
        log.warning("push_title_unreadable", exc_info=True)
        title = _path_title(dispatched_path)
    return title or lower[:12]

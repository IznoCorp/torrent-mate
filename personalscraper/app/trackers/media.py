"""Which medium a torrent is, and the title the engine composes for it (K5 DESIGN §§ 2.3, 2.5).

The acquisition that grabbed a hash (``wanted.grabbed_hash``) names its medium: its follow's title,
its season and episode, its provider ids. The composed title of an obligation falls back to the name
of the file the dispatch filed.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.core.identity import MediaRef

__all__ = ["composed_title", "follow_title", "ids_of", "wanted_by_hash"]

#: The extensions dropped from a filed file's name when it stands for the title.
_VIDEO_EXTENSIONS: Final = frozenset({".mkv", ".mp4", ".avi"})


def wanted_by_hash(store: AcquireStore, hashes: Iterable[str]) -> dict[str, WantedItem]:
    """Read the acquisition that grabbed each hash, whatever its status.

    A season pack held by several rows reads as the season's, else as the oldest row's.

    Args:
        store: The open store.
        hashes: Info hashes, in any letter case.

    Returns:
        Lower-case hash → wanted row; a hash nothing grabbed is absent.
    """
    found: dict[str, WantedItem] = {}
    for item in store.wanted.list_by_grabbed_hashes(hashes):
        info_hash = (item.grabbed_hash or "").lower()
        held = found.get(info_hash)
        if held is None or (item.kind == "season" and held.kind != "season"):
            found[info_hash] = item
    return found


def follow_title(store: AcquireStore, followed_id: int | None) -> str | None:
    """Read a follow's title.

    Args:
        store: The open store.
        followed_id: The follow, if any.

    Returns:
        Its title, ``None`` with no follow or an empty title.
    """
    if followed_id is None:
        return None
    follow = store.follow.get(followed_id)
    return None if follow is None else follow.title or None


def composed_title(store: AcquireStore, wanted: WantedItem | None, dispatched_path: str | None) -> str | None:
    """Compose an obligation's title.

    ``"<title> S01E10"`` for an episode, ``"<title> S01"`` for a season pack, the title alone for a
    film; else the filed file's name without its video extension.

    Args:
        store: The open store.
        wanted: The acquisition that grabbed the torrent, if any.
        dispatched_path: Where the dispatch filed the files, if it did.

    Returns:
        The title, or ``None`` when neither names one.
    """
    title = follow_title(store, wanted.followed_id) if wanted is not None else None
    if wanted is not None and title is not None:
        if wanted.season is not None and wanted.episode is not None:
            return f"{title} S{wanted.season:02d}E{wanted.episode:02d}"
        if wanted.season is not None:
            return f"{title} S{wanted.season:02d}"
        return title
    if not dispatched_path:
        return None
    path = PurePosixPath(dispatched_path)
    return (path.stem if path.suffix.lower() in _VIDEO_EXTENSIONS else path.name) or None


def ids_of(media_key: str | None) -> MediaRef | None:
    """Read the provider ids a tunnel's key names.

    Args:
        media_key: The ``<provider>:<id>`` wire key, if any.

    Returns:
        The reference, ``None`` with no key or one that names no provider id.
    """
    if media_key is None:
        return None
    try:
        return AcquisitionKey.parse(media_key).ref()
    except AppBadRequest:
        return None

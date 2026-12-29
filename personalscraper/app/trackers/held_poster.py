"""What the library holds of a torrent's medium: what to draw it with, and which one its filed folder is.

The library's tile draws a medium from three sources, in one order (``poster_of_medium``): the poster a
follow of it holds, its folder's poster file, the provider URL its NFO names. A torrent card draws its
follow's poster; without one it reads the same three here, so the card and the tile of one medium draw
one poster.

A torrent no acquisition and no journey names (filed before they were kept) is named by the folder its seeding
record says it was filed in.

Fail-soft: an index that cannot be read answers nothing, and the card draws no poster.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from personalscraper.acquire.follow_posters import poster_for, read_follow_posters
from personalscraper.app.errors import AppUnavailable
from personalscraper.app.library.facts import https_url
from personalscraper.app.library.listing import held_of, open_reader
from personalscraper.app.trackers.downloads import HeldPoster

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef
    from personalscraper.indexer.library_view import IndexItem, LibraryIndex

__all__ = ["held_poster_of", "media_in"]


def held_poster_of(
    index: LibraryIndex, acquire_db: Path, ref: MediaRef, kind: Literal["movie", "show"]
) -> HeldPoster | None:
    """Read what the library holds to draw one medium with.

    Args:
        index: ``library.db``, read-only.
        acquire_db: ``acquire.db``, where the follows keep their posters.
        ref: The medium.
        kind: ``"movie"`` or ``"show"``: a film and a show can share a provider number.

    Returns:
        The sources of the lowest row holding it with live files; ``None`` when the library holds no
        live file of it, or cannot be read.
    """
    try:
        with open_reader(index) as reader:
            holders, folders = held_of(reader, ref, kind)
    except AppUnavailable:
        return None
    live = [row for row in holders if row.item_id in folders]
    if not live:
        return None
    row = live[0]
    return HeldPoster(
        kind=row.kind,
        ids=dict(row.ids),
        folder_poster=row.has_local_poster,
        provider_url=https_url(row.poster_url),
        language_poster_url=poster_for(read_follow_posters(acquire_db), row.kind, row.ids),
    )


def media_in(index: LibraryIndex, folders: Iterable[str]) -> dict[str, IndexItem]:
    """Read which medium each library folder holds.

    Args:
        index: ``library.db``, read-only.
        folders: The folders' absolute paths.

    Returns:
        The medium by folder, for the folders exactly one medium has live files in; empty when the library cannot
        be read.
    """
    try:
        with open_reader(index) as reader:
            return reader.media_of_paths(folders)
    except AppUnavailable:
        return {}

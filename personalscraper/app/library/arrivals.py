"""When a library title last received a video: the date « Ajout récent » follows.

``media_item.date_created`` says when a title ENTERED the library, and never moves: a followed show whose new
season was filed yesterday stayed at the date of its first episode. What was filed since is written in ``app.db``:

- ``filed_release``: each film or episode a journey filed, by the medium's key;
- ``destructive_op``: the line a filing leaves on the folder it completes or replaces, which reaches back to the
  filings made before the journeys existed.

Both are written by a filing alone, so a rename, a rescrape, an image, a trailer or a subtitle moves no title. A
folder corrected into another medium keeps both its date of entry and what was filed in it: the video is the same. The
date of the video files is NOT read: a trailer is a video too, and a copy keeps the date of its source.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Final

from personalscraper.app.tunnels.repository import media_filed_at
from personalscraper.core.path_forms import fold_text
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    OP_MOVE,
    PARTIAL_PREFIX,
    UNKNOWN_PREFIX,
    filings_and_moves,
    renamed_to,
)
from personalscraper.indexer.library_view import Arrived, parse_ids
from personalscraper.logger import get_logger

log = get_logger("app.library.arrivals")

#: What opens the line of a filing that placed nothing, or whose end is not known.
_NOT_FILED: Final = (INTENT_PREFIX, FAILED_PREFIX, PARTIAL_PREFIX, UNKNOWN_PREFIX)


def _folder_key(folder: str) -> str:
    """Name a media folder wherever its disk is mounted: a disk renamed since would hide its older filings.

    Args:
        folder: The absolute path of a media folder.

    Returns:
        ``<category folder>/<media folder>``, folded.
    """
    path = PurePosixPath(folder)
    return fold_text(f"{path.parent.name}/{path.name}")


def _by_folder(app_db: Path) -> dict[str, float]:
    """Read when each folder was last completed or replaced by a filing.

    Args:
        app_db: Path of ``app.db``.

    Returns:
        The instant by :func:`_folder_key`, a folder renamed since under its new name.
    """
    filed: dict[str, float] = {}
    for ts, op, path, detail in filings_and_moves(app_db):
        folder = _folder_key(path)
        if op != OP_MOVE:
            if not (detail or "").startswith(_NOT_FILED):
                filed[folder] = ts
        elif folder in filed and (name := renamed_to(op, path, detail)) is not None:
            filed[_folder_key(str(PurePosixPath(path).with_name(name)))] = filed[folder]
    return filed


def arrivals_of(app_db: Path) -> Callable[[], Arrived]:
    """Build the read of what was filed, over one ``app.db``.

    Args:
        app_db: Path of ``app.db``.

    Returns:
        The read, made once by each listing that orders by arrival.
    """

    def read() -> Arrived:
        """Read the filings.

        Returns:
            The answer for one title; it knows no filing when ``app.db`` cannot be read, and the listing then
            follows the dates of entry.
        """
        folders: dict[str, float] = {}
        keys: dict[tuple[str, str], float] = {}
        try:
            folders, keys = _by_folder(app_db), media_filed_at(app_db)
        except sqlite3.Error as exc:
            log.warning("library.arrivals_unreadable", path=str(app_db), error=str(exc))

        def arrived(kind: str, folder: str | None, external_ids_json: str | None) -> float:
            """Say when a title last received a video.

            Args:
                kind: ``"movie"`` or ``"show"``.
                folder: Its media folder, when the index knows it.
                external_ids_json: Its provider ids.

            Returns:
                The instant, 0 when nothing filed it.
            """
            named = [
                keys.get((kind, f"{provider}:{value}"), 0.0) for provider, value in parse_ids(external_ids_json).items()
            ]
            return max(folders.get(_folder_key(folder), 0.0) if folder else 0.0, *named, 0.0)

        return arrived

    return read

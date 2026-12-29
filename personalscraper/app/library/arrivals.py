"""When a library title last received a video: the date « Ajout récent » follows.

``media_item.date_created`` says when a title ENTERED the library, and never moves: a followed show whose new
season was filed yesterday stayed at the date of its first episode. What was filed since is written in ``app.db``:

- ``filed_release``: each film or episode a journey filed, by the medium's key;
- ``destructive_op``: the line a filing leaves on the folder it completes or replaces, which reaches back to the
  filings made before the journeys existed.

Both are written by a filing alone, so a rename, a rescrape, an image, a trailer or a subtitle moves no title. The
date of the video files is NOT read: a trailer is a video too, and a copy keeps the date of its source.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Final

from personalscraper.core.path_forms import fold_text
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    OP_METADATA_REFRESH,
    OP_MOVE,
    OP_OVERWRITE,
    PARTIAL_PREFIX,
    UNKNOWN_PREFIX,
    renamed_to,
)
from personalscraper.indexer.library_view import Arrived, parse_ids
from personalscraper.logger import get_logger

log = get_logger("app.library.arrivals")

#: The actor of a filing's lines.
_FILING_ACTOR: Final = "dispatch"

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


def _by_folder(conn: sqlite3.Connection) -> dict[str, float]:
    """Read when each folder was last completed or replaced by a filing.

    Args:
        conn: An open connection to ``app.db``.

    Returns:
        The instant by :func:`_folder_key`, a folder renamed since under its new name.
    """
    filed: dict[str, float] = {}
    rows = conn.execute(
        "SELECT ts, op, path, detail FROM destructive_op WHERE op = ? OR (actor = ? AND op IN (?, ?)) ORDER BY ts, id",
        (OP_MOVE, _FILING_ACTOR, OP_OVERWRITE, OP_METADATA_REFRESH),
    )
    for ts, op, path, detail in rows:
        folder = _folder_key(path)
        if op != OP_MOVE:
            if not (detail or "").startswith(_NOT_FILED):
                filed[folder] = ts
        elif folder in filed and (name := renamed_to(op, path, detail)) is not None:
            filed[_folder_key(str(PurePosixPath(path).with_name(name)))] = filed[folder]
    return filed


def _by_key(conn: sqlite3.Connection) -> dict[tuple[str, str], float]:
    """Read when a journey last filed something of each medium.

    Args:
        conn: An open connection to ``app.db``.

    Returns:
        The instant by kind and ``<provider>:<id>``: one number names a film and a show.
    """
    return {
        (str(kind), str(key)): float(at)
        for kind, key, at in conn.execute(
            "SELECT CASE WHEN season IS NULL THEN 'movie' ELSE 'show' END AS kind, media_key, MAX(filed_at)"
            " FROM filed_release GROUP BY kind, media_key"
        )
    }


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
            conn = connect_read_only(app_db)
            try:
                folders, keys = _by_folder(conn), _by_key(conn)
            finally:
                conn.close()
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

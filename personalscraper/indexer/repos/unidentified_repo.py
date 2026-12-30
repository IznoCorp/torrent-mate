"""Repository for the ``unidentified_folder`` table: the library folders a scan saw and could not index.

A row of the index has a provider id, always: a folder nothing identifies is kept here instead, so that a person sees
it and says what it is. It leaves the table the moment the index gets a row for it, or once it is gone from its disk.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from personalscraper.core.listed_absent import listed_absent
from personalscraper.indexer.repos.item_repo import dispatch_path_key


@dataclass(frozen=True, slots=True)
class UnidentifiedFolderRow:
    """One library folder no provider id names.

    Attributes:
        path: The folder, as its disk spells it.
        disk: The configured id of its disk.
        kind: ``movie`` or ``show``.
        title: Its name, the year left out.
        reason: Why it has no id.
    """

    path: str
    disk: str
    kind: str
    title: str
    reason: str


def record(conn: sqlite3.Connection, row: UnidentifiedFolderRow, seen_at: int) -> bool:
    """Keep a folder the index refused.

    Args:
        conn: Open connection on the index.
        row: The folder.
        seen_at: When it was seen so (epoch seconds).

    Returns:
        Whether it says something new: the folder was not listed, or was for another reason.
    """
    key = dispatch_path_key(row.path)
    known = conn.execute("SELECT reason FROM unidentified_folder WHERE folder_key = ?", (key,)).fetchone()
    conn.execute(
        "INSERT INTO unidentified_folder (folder_key, path, disk, kind, title, reason, seen_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(folder_key) DO UPDATE SET path = excluded.path,"
        " disk = excluded.disk, kind = excluded.kind, title = excluded.title, reason = excluded.reason,"
        " seen_at = excluded.seen_at",
        (key, row.path, row.disk, row.kind, row.title, row.reason, seen_at),
    )
    return known is None or known[0] != row.reason


def forget(conn: sqlite3.Connection, path: str) -> None:
    """Take a folder out of the list: the index holds it now, or it bears another name.

    Args:
        conn: Open connection on the index.
        path: The folder, in any spelling.
    """
    conn.execute("DELETE FROM unidentified_folder WHERE folder_key = ?", (dispatch_path_key(path),))


def list_all(conn: sqlite3.Connection) -> list[UnidentifiedFolderRow]:
    """List the folders kept.

    Args:
        conn: Open connection on the index.

    Returns:
        Them, by title then path.
    """
    rows = conn.execute("SELECT path, disk, kind, title, reason FROM unidentified_folder ORDER BY title, path")
    return [UnidentifiedFolderRow(*(str(value) for value in tuple(row))) for row in rows]


def keep_seen(conn: sqlite3.Connection, seen: Collection[str], away: Collection[str]) -> int:
    """After a walk of the whole library, take out what it did not see.

    A DISK AWAY IS NOT AN EMPTY ONE: its folders stay as the last walk that read it left them.

    Args:
        conn: Open connection on the index.
        seen: Every media folder the walk met.
        away: The configured ids of the disks it could not read.

    Returns:
        How many were taken out.
    """
    met = {dispatch_path_key(one) for one in seen}
    rows = conn.execute("SELECT folder_key, disk FROM unidentified_folder").fetchall()
    unseen = [(key,) for key, disk in rows if key not in met and disk not in away]
    conn.executemany("DELETE FROM unidentified_folder WHERE folder_key = ?", unseen)
    return len(unseen)


def gone_from(conn: sqlite3.Connection, mount: Path) -> list[str]:
    """List the folders kept that a mounted disk positively does not hold any more.

    Args:
        conn: Open connection on the index.
        mount: Where the disk is mounted; the caller verified it.

    Returns:
        Their paths.
    """
    paths = [Path(row.path) for row in list_all(conn)]
    return [str(one) for one in paths if one.is_relative_to(mount) and listed_absent(one, mount)]


__all__ = ["UnidentifiedFolderRow", "forget", "gone_from", "keep_seen", "list_all", "record"]

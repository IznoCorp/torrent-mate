"""Whether the obligations of ``acquire.db`` were read against the torrent client since this file was put here.

A store put back from a backup is healthy and wrong: it knows nothing of what was taken since. A torrent grabbed and
filed that day owes its seeding in no row of it, and « no row » lets its folder go. So each obligation sweep that read
the client leaves one mark in two places: a word in the store, and a small file beside it that holds the same word and
the store's inode. A restored store has last night's word, or another inode, or no file beside it. Until the next
sweep has read the client against it, what its torrents owe is unknown, and every deleter refuses.

The file beside the store is in no backup on purpose (``tm-data-snapshot.sh`` takes ``*.db`` and ``*.json`` alone).
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final, Literal, get_args

from personalscraper.logger import get_logger

__all__ = [
    "COMPARED_KEY",
    "HELD_KEY",
    "ComparisonHeld",
    "HeldCause",
    "hold_comparison",
    "is_compared",
    "mark_compared",
    "mark_path",
    "read_held",
    "was_compared",
]

log = get_logger("acquire.client_comparison")

#: The key of ``watch_state`` the word is under.
COMPARED_KEY: Final = "client_compared"

#: The key of ``watch_state`` that says why the last sweep could not settle it.
HELD_KEY: Final = "client_comparison_held"

#: ``waiting``: no sweep has tried yet; ``client_silent``: the client did not answer; ``client_short``: it holds
#: too few of the torrents that owe; ``disk_away``: a library disk cannot be read;
#: ``unsettled``: the name of a torrent taken in archives fits no folder; ``unread``: else, which
#: the log names.
HeldCause = Literal["waiting", "client_silent", "client_short", "disk_away", "unsettled", "unread"]


@dataclass(frozen=True)
class ComparisonHeld:
    """Why every deletion is refused for now.

    Attributes:
        cause: What is missing.
        disk: The disk that is away, by its configured id; with ``disk_away`` alone.
        owed: How many torrents owed their seeding when the backup was made; with ``client_short`` alone.
        present: How many of them the client holds; with it.
    """

    cause: HeldCause = "waiting"
    disk: str | None = None
    owed: int | None = None
    present: int | None = None


def read_held(conn: sqlite3.Connection, db_path: Path) -> ComparisonHeld | None:
    """Say why deletions are refused, ``None`` when they are not for this reason.

    Args:
        conn: A connection to the store.
        db_path: Its path.

    Returns:
        The last sweep's word; ``waiting`` when none was left or it cannot be read.

    Raises:
        sqlite3.Error: The store cannot be read.
    """
    if is_compared(conn, db_path):
        return None
    row = conn.execute("SELECT value FROM watch_state WHERE key = ?", (HELD_KEY,)).fetchone()
    try:
        kept = json.loads(row[0]) if row is not None else {}
        held = ComparisonHeld(**kept)
    except (TypeError, ValueError):
        return ComparisonHeld()
    return held if held.cause in get_args(HeldCause) else ComparisonHeld()


def hold_comparison(conn: sqlite3.Connection, held: ComparisonHeld) -> None:
    """Keep why this sweep could not settle it, for the screens.

    Args:
        conn: A writable connection to the store, in no transaction.
        held: What is missing.

    Raises:
        sqlite3.Error: The store refuses the write.
    """
    conn.execute(
        "INSERT INTO watch_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (HELD_KEY, json.dumps(asdict(held))),
    )


def mark_path(db_path: Path) -> Path:
    """Name the file beside a store that says it was compared.

    Args:
        db_path: The path of ``acquire.db``.

    Returns:
        Its path.
    """
    return db_path.with_name(f"{db_path.name}.compared")


def is_compared(conn: sqlite3.Connection, db_path: Path) -> bool:
    """Say whether a sweep read the client against this very store.

    Args:
        conn: A connection to the store.
        db_path: Its path.

    Returns:
        ``False`` for a store put back or moved since, and for one no sweep has read yet; an unreadable mark is none.

    Raises:
        sqlite3.Error: The store cannot be read.
    """
    row = conn.execute("SELECT value FROM watch_state WHERE key = ?", (COMPARED_KEY,)).fetchone()
    if row is None:
        return False
    try:
        kept = json.loads(mark_path(db_path).read_text(encoding="utf-8"))
        return bool(kept == {"word": row[0], "inode": db_path.stat().st_ino})
    except (OSError, ValueError):
        return False


def was_compared(conn: sqlite3.Connection) -> bool:
    """Say whether a sweep ever read the client against this store, or the one it is a copy of.

    Args:
        conn: A connection to the store.

    Returns:
        ``True`` for a store put back from a backup; ``False`` for one no sweep of this application has read, as the
        store the previous version left.

    Raises:
        sqlite3.Error: The store cannot be read.
    """
    return conn.execute("SELECT 1 FROM watch_state WHERE key = ?", (COMPARED_KEY,)).fetchone() is not None


def mark_compared(conn: sqlite3.Connection, db_path: Path) -> None:
    """Leave a new mark: the client was read against this store.

    The store first: a stop between the two leaves marks that differ, which the next sweep settles.

    Args:
        conn: A writable connection to the store, in no transaction.
        db_path: Its path.

    Raises:
        sqlite3.Error: The store refuses the write.
        OSError: The file beside it cannot be written.
    """
    word = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO watch_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (COMPARED_KEY, word),
    )
    conn.execute("DELETE FROM watch_state WHERE key = ?", (HELD_KEY,))
    target = mark_path(db_path)
    draft = target.with_name(f"{target.name}.tmp")
    draft.write_text(json.dumps({"word": word, "inode": db_path.stat().st_ino}), encoding="utf-8")
    os.replace(draft, target)

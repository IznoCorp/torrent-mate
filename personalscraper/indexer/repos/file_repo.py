"""Repository for the ``media_file`` and ``media_stream`` tables.

Provides CRUD operations for physical file rows and their associated stream metadata.
All write methods emit structlog events following the ``indexer.{component}.{action}``
convention (DESIGN §6.6).

Only raw ``sqlite3`` is used — no ORM.
"""

from __future__ import annotations

import sqlite3

from personalscraper.indexer.schema import MediaFileRow
from personalscraper.logger import get_logger

log = get_logger("indexer.file")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _set_row_factory(conn: sqlite3.Connection) -> None:
    """Set ``conn.row_factory = sqlite3.Row`` before any SELECT.

    Args:
        conn: Open SQLite connection to configure.
    """
    conn.row_factory = sqlite3.Row


def _row_to_file(row: sqlite3.Row) -> MediaFileRow:
    """Convert a ``sqlite3.Row`` from ``media_file`` to a :class:`MediaFileRow`.

    Args:
        row: A row fetched with ``conn.row_factory = sqlite3.Row``.

    Returns:
        Populated :class:`MediaFileRow` instance.
    """
    return MediaFileRow(
        id=row["id"],
        release_id=row["release_id"],
        path_id=row["path_id"],
        filename=row["filename"],
        size_bytes=row["size_bytes"],
        mtime_ns=row["mtime_ns"],
        ctime_ns=row["ctime_ns"],
        oshash=row["oshash"],
        xxh3_partial=row["xxh3_partial"],
        xxh3_full=row["xxh3_full"],
        scan_generation=row["scan_generation"],
        last_verified_at=row["last_verified_at"],
        enriched_at=row["enriched_at"],
        miss_strikes=row["miss_strikes"],
        deleted_at=row["deleted_at"],
    )


# ---------------------------------------------------------------------------
# media_file table operations
# ---------------------------------------------------------------------------


def insert(conn: sqlite3.Connection, row: MediaFileRow) -> int:
    """Insert a new file row and return the assigned rowid.

    Args:
        conn: Open SQLite connection.
        row: :class:`MediaFileRow` to insert.  The ``id`` field is ignored.

    Returns:
        The ``rowid`` (= ``id``) of the newly inserted row.

    Raises:
        sqlite3.IntegrityError: If the ``(path_id, filename)`` pair is not unique.
    """
    cursor = conn.execute(
        """
        INSERT INTO media_file (
            release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns,
            oshash, xxh3_partial, xxh3_full, scan_generation,
            last_verified_at, enriched_at, miss_strikes, deleted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.release_id,
            row.path_id,
            row.filename,
            row.size_bytes,
            row.mtime_ns,
            row.ctime_ns,
            row.oshash,
            row.xxh3_partial,
            row.xxh3_full,
            row.scan_generation,
            row.last_verified_at,
            row.enriched_at,
            row.miss_strikes,
            row.deleted_at,
        ),
    )
    rowid: int = cursor.lastrowid  # type: ignore[assignment]
    log.info("indexer.file.insert", filename=row.filename, path_id=row.path_id, rowid=rowid)
    return rowid


def get_by_id(conn: sqlite3.Connection, id: int) -> MediaFileRow | None:
    """Fetch a file row by its primary key.

    Args:
        conn: Open SQLite connection.
        id: Primary key value.

    Returns:
        :class:`MediaFileRow` if found, ``None`` otherwise.
    """
    _set_row_factory(conn)
    row = conn.execute("SELECT * FROM media_file WHERE id = ?", (id,)).fetchone()
    if row is None:
        return None
    return _row_to_file(row)


def find_by_path_and_filename(conn: sqlite3.Connection, path_id: int, filename: str) -> MediaFileRow | None:
    """Fetch a file row by its ``(path_id, filename)`` unique key.

    Args:
        conn: Open SQLite connection.
        path_id: FK referencing the ``path`` table.
        filename: Bare filename (no directory component).

    Returns:
        :class:`MediaFileRow` if found, ``None`` otherwise.
    """
    _set_row_factory(conn)
    row = conn.execute(
        "SELECT * FROM media_file WHERE path_id = ? AND filename = ?",
        (path_id, filename),
    ).fetchone()
    if row is None:
        return None
    return _row_to_file(row)

"""Index management helpers for the scanner (drop_indexes_during_full_scan, DESIGN §11.7).

Provides:
- :func:`_capture_index_ddl` — capture CREATE INDEX statements.
- :func:`_drop_secondary_indexes` — drop non-autoindex secondary indexes.
- :func:`_recreate_indexes` — recreate indexes from captured DDL.
- :func:`restore_missing_indexes` — recreate the secondary indexes the schema declares
  and the database lacks (left dropped by a run killed mid-walk).
"""

from __future__ import annotations

import sqlite3

from personalscraper.logger import get_logger

log = get_logger("indexer.scan")


def _capture_index_ddl(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Capture CREATE INDEX statements for ``media_file`` and ``media_stream``.

    Excludes SQLite auto-indexes (``sqlite_autoindex_*``) that are tied to
    ``UNIQUE`` constraints and cannot be recreated manually.

    Args:
        conn: Open SQLite connection.

    Returns:
        List of ``(index_name, create_sql)`` tuples for non-autoindex entries.
    """
    rows = conn.execute(
        """
        SELECT name, sql
        FROM sqlite_master
        WHERE type = 'index'
          AND tbl_name IN ('media_file', 'media_stream')
          AND sql IS NOT NULL
          AND name NOT LIKE 'sqlite_autoindex_%'
        """
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def _declared_index_ddl() -> list[tuple[str, str]]:
    """Return the ``media_file`` / ``media_stream`` secondary indexes the migrations declare.

    The migrations are run on an empty in-memory database and its indexes are read back:
    the schema's own declaration, which a dropped index cannot erase.

    Returns:
        ``(index_name, create_sql)`` pairs, as :func:`_capture_index_ddl` returns them.
    """
    from personalscraper.indexer.db import _apply_pragmas  # noqa: PLC0415
    from personalscraper.indexer.migrations import MIGRATIONS_DIR  # noqa: PLC0415

    scratch = sqlite3.connect(":memory:")
    # The canonical set, as every store connection: the migrations run here as they do
    # on the real store (an in-memory database keeps its own journal mode).
    _apply_pragmas(scratch)
    try:
        for script in sorted(MIGRATIONS_DIR.glob("*.sql")):
            scratch.executescript(script.read_text(encoding="utf-8"))
        return _capture_index_ddl(scratch)
    finally:
        scratch.close()


def restore_missing_indexes(conn: sqlite3.Connection) -> list[str]:
    """Recreate every secondary index the schema declares and *conn*'s database lacks.

    A full walk drops the secondary indexes for its duration and recreates them from the
    DDL it captured, held in the process only: a run killed mid-walk (SIGKILL, power) left
    them dropped for good, since the next run captured what existed and so recreated
    nothing (J-11). Asked before each capture, the schema's declaration brings them back.

    Args:
        conn: Open SQLite connection on the indexer database.

    Returns:
        The names of the indexes recreated (empty when none was missing).
    """
    present = {name for name, _ in _capture_index_ddl(conn)}
    restored: list[str] = []
    for name, sql in _declared_index_ddl():
        if name in present:
            continue
        try:
            _recreate_indexes(conn, [(name, sql)])
        except sqlite3.Error as exc:
            # A database whose table differs from the declaration: the walk still runs,
            # and the index stays missing, named in the log.
            log.warning("indexer.scan.index_restore_failed", index_name=name, error=str(exc))
            continue
        restored.append(name)
    if restored:
        log.warning("indexer.scan.indexes_restored", index_names=restored)
    return restored


def _drop_secondary_indexes(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Drop all non-autoindex secondary indexes on ``media_file`` and ``media_stream``.

    Captures the DDL first, drops each index, and returns the captured DDL so
    the caller can recreate the indexes via :func:`_recreate_indexes`.

    Args:
        conn: Open SQLite connection.

    Returns:
        List of ``(index_name, create_sql)`` pairs that were dropped.
    """
    ddl_pairs = _capture_index_ddl(conn)
    for name, _ in ddl_pairs:
        conn.execute(f"DROP INDEX IF EXISTS {name}")
        log.debug("indexer.scan.index_dropped", index_name=name)
    return ddl_pairs


def _recreate_indexes(conn: sqlite3.Connection, ddl_pairs: list[tuple[str, str]]) -> None:
    """Recreate indexes from previously captured CREATE INDEX statements.

    The captured DDL comes verbatim from ``sqlite_master.sql``, which omits
    the ``IF NOT EXISTS`` clause. When several disk workers run the full
    scan concurrently they each drop + recreate the same set of indexes
    against the shared database; the first worker to recreate wins and the
    others raise ``index <name> already exists`` (DEV #13, C5 race in
    matrix v2.0 invariants). Injecting ``IF NOT EXISTS`` makes the
    recreate idempotent so concurrent workers cannot race each other.

    Args:
        conn: Open SQLite connection.
        ddl_pairs: List of ``(index_name, create_sql)`` tuples as returned by
            :func:`_drop_secondary_indexes`.
    """
    for name, sql in ddl_pairs:
        idempotent_sql = sql.replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1)
        conn.execute(idempotent_sql)
        log.debug("indexer.scan.index_recreated", index_name=name)

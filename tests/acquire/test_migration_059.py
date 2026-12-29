"""Migration 059 of ``acquire.db``: the two reasons a corrected film's publication is refused for.

``cross_seed_pair`` is rebuilt, its CHECK being fixed at its creation. These tests pin that every row and column goes
through it, and that the column takes every issue the domain names.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import get_args

import pytest

from personalscraper.acquire.domain import CrossSeedReason, CrossSeedUploadIssue
from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import SqliteMigrationError, SqliteSchemaNewerError, apply_migrations

#: The table's columns.
_COLUMNS = (
    *("source_hash", "tracker", "state", "reason", "candidate", "via", "at", "stopped_at", "stop_cause", "entry_hash"),
    *("attempt_hash", "attempt_at", "absent_since", "tracker_reason", "adopted", "upload_issue"),
)
_STATES = ("active", "stopped", "error", "noMatch", None)
_REASONS = get_args(CrossSeedReason)
_FORMER_ISSUES = [
    one for one in get_args(CrossSeedUploadIssue) if one not in ("correction_unfinished", "other_medium_named")
]
#: One row with every column of the table filled.
_ROW = (
    *("a" * 40, "c411", "error", "creation_failed", "Release", "upload", 1.5, 2.5, "switch", "b" * 40),
    *("c" * 40, 3.5, 4.5, "Duplicate", 1, "sheet_changed"),
)


def _shipped_upto(number: int, where: Path) -> Path:
    """Copy the shipped scripts numbered up to *number* into *where*.

    Args:
        number: The last script to keep.
        where: A directory that does not exist yet.

    Returns:
        *where*.
    """
    where.mkdir()
    for script in sorted(Path(_MIGRATIONS_DIR).glob("*.sql")):
        if int(script.name.split("_", 1)[0]) <= number:
            shutil.copy(script, where / script.name)
    return where


def _store_before(tmp_path: Path) -> sqlite3.Connection:
    """Open a store at 058 that holds one pair.

    Args:
        tmp_path: The test's directory.

    Returns:
        Its connection.
    """
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(58, tmp_path / "before"))
    conn.execute(f"INSERT INTO cross_seed_pair VALUES ({', '.join('?' * len(_ROW))})", _ROW)
    return conn


def _content(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    """Read the table as the version before 059 names its columns.

    Args:
        conn: The store.

    Returns:
        Every row, in the key's order.
    """
    return conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM cross_seed_pair ORDER BY source_hash, tracker").fetchall()


def _filled(tmp_path: Path) -> tuple[sqlite3.Connection, list[tuple[object, ...]]]:
    """Open a store at 058 holding one full pair, and one pair in each state, reason and issue 058 knows.

    Args:
        tmp_path: The test's directory.

    Returns:
        Its connection, and what the table holds.
    """
    conn = _store_before(tmp_path)
    conn.executemany(
        "INSERT INTO cross_seed_pair (source_hash, tracker, state, reason, upload_issue, adopted)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [
            *((f"{n:040d}", "v3x", state, None, None, n % 2) for n, state in enumerate(_STATES)),
            *((f"{n:040d}", "digitalcore", "error", reason, None, 0) for n, reason in enumerate(_REASONS)),
            *(
                (f"{n:040d}", "draupnirr", "error", "creation_failed", issue, 0)
                for n, issue in enumerate(_FORMER_ISSUES)
            ),
        ],
    )
    held = _content(conn)
    assert len(held) == 1 + len(_STATES) + len(_REASONS) + len(_FORMER_ISSUES)
    return conn, held


def _shape(
    conn: sqlite3.Connection,
) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]], list[tuple[object, ...]]]:
    """Read the table's columns, its indexes with their columns, and what else hangs on it.

    Args:
        conn: The store.

    Returns:
        The columns, the indexes and the triggers.
    """
    indexes = [
        (*index[1:], tuple(conn.execute(f"PRAGMA index_info('{index[1]}')").fetchall()))
        for index in conn.execute("PRAGMA index_list(cross_seed_pair)")
    ]
    triggers = conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'cross_seed_pair'")
    return conn.execute("PRAGMA table_info(cross_seed_pair)").fetchall(), indexes, triggers.fetchall()


def test_every_row_column_and_index_goes_through(tmp_path: Path) -> None:
    """The rows are counted and compared one by one; the key's index is the table's only one, before and after."""
    conn, held = _filled(tmp_path)
    shape = _shape(conn)
    others = conn.execute("SELECT name, sql FROM sqlite_master WHERE tbl_name <> 'cross_seed_pair'").fetchall()

    apply_migrations(conn, _shipped_upto(59, tmp_path / "at59"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 59
    assert _content(conn) == held
    assert _shape(conn) == shape
    assert len(shape[1]) == 1
    assert conn.execute("SELECT name, sql FROM sqlite_master WHERE tbl_name <> 'cross_seed_pair'").fetchall() == others
    assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_a_migration_cut_before_its_commit_is_undone_and_taken_again(tmp_path: Path) -> None:
    """A process killed on the way leaves nothing: the next start finds the store at 058 and migrates it whole."""
    conn, held = _filled(tmp_path)
    shipped = _shipped_upto(59, tmp_path / "at59")
    body = next(shipped.glob("059_*.sql")).read_text(encoding="utf-8")
    cut, committed, _rest = body.partition("COMMIT;")
    assert committed
    conn.executescript(cut)
    conn.close()  # with its transaction open, as a killed process leaves it

    reopened = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    assert reopened.execute("PRAGMA user_version").fetchone()[0] == 58
    assert _content(reopened) == held

    apply_migrations(reopened, shipped)
    assert (reopened.execute("PRAGMA user_version").fetchone()[0], _content(reopened)) == (59, held)


def test_the_way_back_is_the_snapshot(tmp_path: Path) -> None:
    """The version before refuses a store at 059, as any newer one; it opens the snapshot the migration took."""
    conn, held = _filled(tmp_path)
    before = tmp_path / "before"
    apply_migrations(conn, _shipped_upto(59, tmp_path / "at59"))

    with pytest.raises(SqliteSchemaNewerError):
        apply_migrations(conn, before)

    snapshot = sqlite3.connect(tmp_path / "acquire.db.pre-migration-59.bak", isolation_level=None)
    apply_migrations(snapshot, before)
    assert _content(snapshot) == held


def test_the_column_takes_every_issue_the_domain_names(tmp_path: Path) -> None:
    """An issue the CHECK refuses fails the worker in place of saying why nothing was sent."""
    conn = _store_before(tmp_path)
    apply_migrations(conn, _shipped_upto(59, tmp_path / "at59"))

    for issue in get_args(CrossSeedUploadIssue):
        conn.execute("UPDATE cross_seed_pair SET upload_issue = ?", (issue,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE cross_seed_pair SET upload_issue = 'another'")


def test_a_failure_before_the_end_leaves_the_store_as_it_was(tmp_path: Path) -> None:
    """The former table and its row are kept: the rebuild is one transaction."""
    conn = _store_before(tmp_path)
    broken = _shipped_upto(59, tmp_path / "broken")
    script = next(broken.glob("059_*.sql"))
    body = script.read_text(encoding="utf-8")
    renamed = "ALTER TABLE cross_seed_pair_new RENAME TO cross_seed_pair;\n"
    assert renamed in body
    script.write_text(body.replace(renamed, "INSERT INTO no_such_table VALUES (1);\n"), encoding="utf-8")

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, broken)

    reopened = sqlite3.connect(tmp_path / "acquire.db")
    try:
        assert reopened.execute("PRAGMA user_version").fetchone()[0] == 58
        assert reopened.execute("SELECT * FROM cross_seed_pair").fetchall() == [_ROW]
    finally:
        reopened.close()

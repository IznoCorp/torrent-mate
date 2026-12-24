"""Migration 043 of ``acquire.db``: when the detect back-fill last tried a follow (row 950).

The back-fill takes the follows it never tried first, then the one tried longest ago, so each attempt is
stamped on the follow row. 043 adds that stamp, empty. These tests pin what the runner does with it: a store
at 042 takes it with every row and count untouched, a store already at 043 is left alone, and a script failing
after its ALTER leaves the store as it was.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import SqliteMigrationError, apply_migrations

#: The last version before 043 the shipped chain holds.
_BEFORE = 42

#: The table counts the migration must leave alone.
_TABLES = ("followed_series", "wanted")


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


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """Return the column names of *table*, in order."""
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Return the row count of each table in :data:`_TABLES`."""
    return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in _TABLES}


def _store_before_043(tmp_path: Path) -> sqlite3.Connection:
    """Open a store migrated to the version before 043, holding two follows and one wanted row."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(_BEFORE, tmp_path / "before"))
    for number in (1, 2):
        conn.execute(
            "INSERT INTO followed_series (id, media_ref_json, title, added_at, kind, original_language)"
            " VALUES (?, ?, ?, 1, 'movie', ?)",
            (number, f'{{"tmdb_id": 99000{number}}}', f"Invented Harbour {number}", "fr" if number == 1 else None),
        )
    conn.execute(
        "INSERT INTO wanted (followed_id, media_ref_json, kind, status, enqueued_at)"
        " VALUES (1, '{\"tmdb_id\": 990001}', 'movie', 'pending', 1)"
    )
    return conn


def test_a_store_before_043_takes_it_and_keeps_its_rows(tmp_path: Path) -> None:
    """The stamp is added empty: every row and count written before reads as « never tried »."""
    conn = _store_before_043(tmp_path)
    follows = conn.execute("SELECT * FROM followed_series").fetchall()
    wanted = conn.execute("SELECT * FROM wanted").fetchall()
    counts = _counts(conn)

    apply_migrations(conn, _shipped_upto(43, tmp_path / "at43"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 43
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 43").fetchone() is not None
    assert _columns(conn, "followed_series")[-1] == "original_backfill_attempted_at"
    assert [row[:-1] for row in conn.execute("SELECT * FROM followed_series")] == follows
    assert conn.execute("SELECT * FROM wanted").fetchall() == wanted
    assert _counts(conn) == counts
    assert conn.execute("SELECT original_backfill_attempted_at FROM followed_series").fetchall() == [(None,), (None,)]


def test_a_store_already_at_043_is_left_alone(tmp_path: Path) -> None:
    """A second run skips 043: no snapshot taken, no column added twice, the version unchanged."""
    conn = _store_before_043(tmp_path)
    shipped = _shipped_upto(43, tmp_path / "at43")
    apply_migrations(conn, shipped)
    snapshot = tmp_path / "acquire.db.pre-migration-43.bak"
    snapshot.unlink()
    columns = _columns(conn, "followed_series")

    apply_migrations(conn, shipped)

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 43
    assert _columns(conn, "followed_series") == columns
    assert not snapshot.exists(), "a skipped script takes no snapshot"


def test_a_failure_after_the_alter_leaves_the_store_as_it_was(tmp_path: Path) -> None:
    """043 failing after its ALTER: the column absent, the version unchanged, the rows kept."""
    conn = _store_before_043(tmp_path)
    follows = conn.execute("SELECT * FROM followed_series").fetchall()
    broken = _shipped_upto(_BEFORE, tmp_path / "broken")
    script = next(Path(_MIGRATIONS_DIR).glob("043_*.sql"))
    body = script.read_text(encoding="utf-8")
    after_alter = "ALTER TABLE followed_series ADD COLUMN original_backfill_attempted_at INTEGER;\n"
    assert after_alter in body, "the script's ALTER moved: the failure would not sit after it"
    (broken / script.name).write_text(
        body.replace(after_alter, after_alter + "INSERT INTO no_such_table VALUES (1);\n"), encoding="utf-8"
    )

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, broken)

    reopened = sqlite3.connect(tmp_path / "acquire.db")
    try:
        assert reopened.execute("PRAGMA user_version").fetchone()[0] == _BEFORE
        assert "original_backfill_attempted_at" not in _columns(reopened, "followed_series")
        assert reopened.execute("SELECT 1 FROM schema_version WHERE version = 43").fetchone() is None
        assert reopened.execute("SELECT * FROM followed_series").fetchall() == follows
    finally:
        reopened.close()

"""Migration 044 of ``acquire.db``: the downloads whose replacement the reswitch holds back (row 954).

The reswitch records, per download judged dead whose replacement a pass held back, the cause and the start of the
run. 044 adds that table, empty. These tests pin what the runner does with it: a store at 043 takes it with its rows
untouched, a store already at 044 is left alone, and a script failing after its CREATE leaves the store as it was.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import SqliteMigrationError, apply_migrations

#: The last version before 044 the shipped chain holds.
_BEFORE = 43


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


def _store_before_044(tmp_path: Path) -> sqlite3.Connection:
    """Open a store migrated to the version before 044, holding one stall mark."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(_BEFORE, tmp_path / "before"))
    conn.execute("INSERT INTO stall_watch (info_hash, stalled_since, progress) VALUES ('dead0001', 1, 0.2)")
    return conn


def test_a_store_before_044_takes_it_and_keeps_its_rows(tmp_path: Path) -> None:
    """The table is created empty: no download reads as held back until the next pass says so."""
    conn = _store_before_044(tmp_path)
    marks = conn.execute("SELECT * FROM stall_watch").fetchall()

    apply_migrations(conn, _shipped_upto(44, tmp_path / "at44"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 44
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 44").fetchone() is not None
    assert [row[1] for row in conn.execute("PRAGMA table_info(reswitch_withheld)")] == [
        "info_hash",
        "reason",
        "since",
        "read_at",
        "progress",
    ]
    assert conn.execute("SELECT * FROM reswitch_withheld").fetchall() == []
    assert conn.execute("SELECT * FROM stall_watch").fetchall() == marks


def test_a_store_already_at_044_is_left_alone(tmp_path: Path) -> None:
    """A second run skips 044: no snapshot taken, the rows it holds kept, the version unchanged."""
    conn = _store_before_044(tmp_path)
    shipped = _shipped_upto(44, tmp_path / "at44")
    apply_migrations(conn, shipped)
    conn.execute(
        "INSERT INTO reswitch_withheld (info_hash, reason, since, read_at, progress) "
        "VALUES ('dead0001', 'disk_full', 1, 2, 0.5)"
    )
    snapshot = tmp_path / "acquire.db.pre-migration-44.bak"
    snapshot.unlink()

    apply_migrations(conn, shipped)

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 44
    assert conn.execute("SELECT * FROM reswitch_withheld").fetchall() == [("dead0001", "disk_full", 1, 2, 0.5)]
    assert not snapshot.exists(), "a skipped script takes no snapshot"


def test_a_failure_after_the_create_leaves_the_store_as_it_was(tmp_path: Path) -> None:
    """044 failing after its CREATE: the table absent, the version unchanged, the marks kept."""
    conn = _store_before_044(tmp_path)
    broken = _shipped_upto(_BEFORE, tmp_path / "broken")
    script = next(Path(_MIGRATIONS_DIR).glob("044_*.sql"))
    body = script.read_text(encoding="utf-8")
    after_create = "    progress  REAL NOT NULL\n);\n"
    assert after_create in body, "the script's CREATE moved: the failure would not sit after it"
    (broken / script.name).write_text(
        body.replace(after_create, after_create + "INSERT INTO no_such_table VALUES (1);\n"), encoding="utf-8"
    )

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, broken)

    reopened = sqlite3.connect(tmp_path / "acquire.db")
    try:
        assert reopened.execute("PRAGMA user_version").fetchone()[0] == _BEFORE
        assert reopened.execute("SELECT 1 FROM sqlite_master WHERE name = 'reswitch_withheld'").fetchone() is None
        assert reopened.execute("SELECT 1 FROM schema_version WHERE version = 44").fetchone() is None
        assert reopened.execute("SELECT info_hash FROM stall_watch").fetchall() == [("dead0001",)]
    finally:
        reopened.close()

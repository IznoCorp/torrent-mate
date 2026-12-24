"""Migration 044 of ``acquire.db``: when a suggestion card was completed from TMDB (rows 941, 942).

The deck stores, at refresh time, each card's title in the configured metadata language and its poster, read from
TMDB by the card's id. A card not completed yet (a bounded pass, an outage) is marked by ``details_at`` left NULL
and taken again by the next refresh. 044 adds the column, empty. These tests pin what the runner does with it: a
store at 043 takes it with its rows untouched, a store already at 044 is left alone, and a script failing after its
ALTER leaves the store as it was.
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


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """Return the column names of *table*, in order."""
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def _store_before_044(tmp_path: Path) -> sqlite3.Connection:
    """Open a store migrated to the version before 044, holding one suggestion."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(_BEFORE, tmp_path / "before"))
    conn.execute(
        "INSERT INTO suggestion (provider, provider_id, kind, title, year, rating, poster, reason, seed_key,"
        " refreshed_at, external_ids) VALUES ('trakt', '990001', 'show', 'Invented Harbour', 2020, 7.0, NULL,"
        " 'similar_to_owned', 'tmdb:1', 1, '{}')"
    )
    return conn


def test_a_store_before_044_takes_it_and_keeps_its_rows(tmp_path: Path) -> None:
    """The column is added empty: a card stored before reads as « not completed », taken by the next refresh."""
    conn = _store_before_044(tmp_path)
    rows = conn.execute("SELECT * FROM suggestion").fetchall()

    apply_migrations(conn, _shipped_upto(44, tmp_path / "at44"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 44
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 44").fetchone() is not None
    assert _columns(conn, "suggestion")[-1] == "details_at"
    assert [row[:-1] for row in conn.execute("SELECT * FROM suggestion")] == rows
    assert conn.execute("SELECT details_at FROM suggestion").fetchall() == [(None,)]


def test_a_store_already_at_044_is_left_alone(tmp_path: Path) -> None:
    """A second run skips 044: no snapshot taken, no column added twice, the version unchanged."""
    conn = _store_before_044(tmp_path)
    shipped = _shipped_upto(44, tmp_path / "at44")
    apply_migrations(conn, shipped)
    snapshot = tmp_path / "acquire.db.pre-migration-44.bak"
    snapshot.unlink()
    columns = _columns(conn, "suggestion")

    apply_migrations(conn, shipped)

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 44
    assert _columns(conn, "suggestion") == columns
    assert not snapshot.exists(), "a skipped script takes no snapshot"


def test_a_failure_after_the_alter_leaves_the_store_as_it_was(tmp_path: Path) -> None:
    """044 failing after its ALTER: the column absent, the version unchanged, the rows kept."""
    conn = _store_before_044(tmp_path)
    rows = conn.execute("SELECT * FROM suggestion").fetchall()
    broken = _shipped_upto(_BEFORE, tmp_path / "broken")
    script = next(Path(_MIGRATIONS_DIR).glob("044_*.sql"))
    body = script.read_text(encoding="utf-8")
    after_alter = "ALTER TABLE suggestion ADD COLUMN details_at INTEGER;\n"
    assert after_alter in body, "the script's ALTER moved: the failure would not sit after it"
    (broken / script.name).write_text(
        body.replace(after_alter, after_alter + "INSERT INTO no_such_table VALUES (1);\n"), encoding="utf-8"
    )

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, broken)

    reopened = sqlite3.connect(tmp_path / "acquire.db")
    try:
        assert reopened.execute("PRAGMA user_version").fetchone()[0] == _BEFORE
        assert "details_at" not in _columns(reopened, "suggestion")
        assert reopened.execute("SELECT 1 FROM schema_version WHERE version = 44").fetchone() is None
        assert reopened.execute("SELECT * FROM suggestion").fetchall() == rows
    finally:
        reopened.close()

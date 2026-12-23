"""Migration 042 of ``acquire.db``: a follow's original language and a search's refusals (row 857).

The acquisition takes an untagged release only when the medium's original language is French, so the follow
row holds that language; a search that found releases and kept none stores what refused them. 042 adds the two
columns, empty. These tests pin what the runner does with it: a store at 040 takes it with its rows untouched,
a store already at 042 is left alone, and a script failing after its ALTER leaves the store as it was.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations
from personalscraper.core.sqlite._migrate import SqliteMigrationError

#: The last version before 042 the shipped chain holds on ``develop`` (041 belongs to another lane).
_BEFORE = 40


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


def _store_before_042(tmp_path: Path) -> sqlite3.Connection:
    """Open a store migrated to the version before 042, holding one follow and one wanted row."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(_BEFORE, tmp_path / "before"))
    conn.execute(
        "INSERT INTO followed_series (id, media_ref_json, title, added_at, kind)"
        " VALUES (1, '{\"tmdb_id\": 990001}', 'Invented Harbour', 1, 'movie')"
    )
    conn.execute(
        "INSERT INTO wanted (followed_id, media_ref_json, kind, status, enqueued_at)"
        " VALUES (1, '{\"tmdb_id\": 990001}', 'movie', 'pending', 1)"
    )
    return conn


def test_a_store_before_042_takes_it_and_keeps_its_rows(tmp_path: Path) -> None:
    """The two columns are added empty: the rows written before read as « no language, no refusal »."""
    conn = _store_before_042(tmp_path)
    follows = conn.execute("SELECT * FROM followed_series").fetchall()
    wanted = conn.execute("SELECT * FROM wanted").fetchall()

    apply_migrations(conn, _shipped_upto(42, tmp_path / "at42"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 42
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 42").fetchone() is not None
    assert _columns(conn, "followed_series")[-1] == "original_language"
    assert _columns(conn, "wanted")[-1] == "last_search_refusals_json"
    assert [row[:-1] for row in conn.execute("SELECT * FROM followed_series")] == follows
    assert [row[:-1] for row in conn.execute("SELECT * FROM wanted")] == wanted
    assert conn.execute("SELECT original_language FROM followed_series").fetchall() == [(None,)]
    assert conn.execute("SELECT last_search_refusals_json FROM wanted").fetchall() == [(None,)]


def test_a_store_already_at_042_is_left_alone(tmp_path: Path) -> None:
    """A second run skips 042: no snapshot taken, no column added twice, the version unchanged."""
    conn = _store_before_042(tmp_path)
    shipped = _shipped_upto(42, tmp_path / "at42")
    apply_migrations(conn, shipped)
    snapshot = tmp_path / "acquire.db.pre-migration-42.bak"
    snapshot.unlink()
    columns = _columns(conn, "followed_series"), _columns(conn, "wanted")

    apply_migrations(conn, shipped)

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 42
    assert (_columns(conn, "followed_series"), _columns(conn, "wanted")) == columns
    assert not snapshot.exists(), "a skipped script takes no snapshot"


def test_a_failure_after_the_alter_leaves_the_store_as_it_was(tmp_path: Path) -> None:
    """042 failing after its ALTERs: the column absent, the version unchanged, the rows kept."""
    conn = _store_before_042(tmp_path)
    follows = conn.execute("SELECT * FROM followed_series").fetchall()
    broken = _shipped_upto(_BEFORE, tmp_path / "broken")
    script = next(Path(_MIGRATIONS_DIR).glob("042_*.sql"))
    body = script.read_text(encoding="utf-8")
    after_alter = "ALTER TABLE wanted ADD COLUMN last_search_refusals_json TEXT;\n"
    assert after_alter in body, "the script's second ALTER moved: the failure would not sit after it"
    (broken / script.name).write_text(
        body.replace(after_alter, after_alter + "INSERT INTO no_such_table VALUES (1);\n"), encoding="utf-8"
    )

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, broken)

    reopened = sqlite3.connect(tmp_path / "acquire.db")
    try:
        assert reopened.execute("PRAGMA user_version").fetchone()[0] == _BEFORE
        assert "original_language" not in _columns(reopened, "followed_series")
        assert "last_search_refusals_json" not in _columns(reopened, "wanted")
        assert reopened.execute("SELECT 1 FROM schema_version WHERE version = 42").fetchone() is None
        assert reopened.execute("SELECT * FROM followed_series").fetchall() == follows
    finally:
        reopened.close()

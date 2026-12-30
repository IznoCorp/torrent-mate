"""Migration 060 of ``acquire.db``: a season's row holds why the engine asked it whole.

A store at 059 takes the column with its rows kept: no reason is invented for what was asked before.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations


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


def test_a_store_before_060_takes_it_with_its_rows_and_no_reason(tmp_path: Path) -> None:
    """The rows are the same, column for column, and none says a reason."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(59, tmp_path / "before"))
    conn.execute(
        "INSERT INTO followed_series (id, media_ref_json, title, added_at) VALUES (1, '{\"tvdb_id\": 99}', 'Show', 1)"
    )
    conn.execute(
        "INSERT INTO wanted (followed_id, media_ref_json, kind, season, status, enqueued_at, trigger) "
        "VALUES (1, '{\"tvdb_id\": 99}', 'season', 1, 'pending', 1, 'automatic')"
    )
    before = conn.execute("SELECT * FROM wanted").fetchall()

    apply_migrations(conn, _shipped_upto(60, tmp_path / "at60"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 60
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 60").fetchone() is not None
    assert conn.execute("SELECT * FROM wanted").fetchall() == [(*row, None) for row in before]

"""Migration 044 of ``acquire.db``: ``suggestion_source`` (row 916).

Trakt refused the key at every call of the suggestions refresh and no screen knew: the refusal reached the log only.
044 creates the table the refresh writes each source's last outcome in. It creates one table and touches no other:
a store at 043 (dev's, preprod's) takes it with every other table's schema and rows unchanged.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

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


def _schema(conn: sqlite3.Connection) -> dict[str, str]:
    """Every table's and index's definition, by name."""
    return dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall())


def test_a_store_at_043_takes_044_one_new_table_and_nothing_else(tmp_path: Path) -> None:
    """The table is created empty; every other table keeps its schema and its rows."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(43, tmp_path / "at43"))
    conn.execute("INSERT INTO suggestion_seed (seed_key, asked_at) VALUES ('imdb:tt1', 100)")
    before = _schema(conn)

    apply_migrations(conn, _shipped_upto(44, tmp_path / "at44"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 44
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 44").fetchone() is not None
    after = _schema(conn)
    assert set(after) - set(before) == {"suggestion_source"}
    assert {name: after[name] for name in before} == before
    assert conn.execute("SELECT seed_key, asked_at FROM suggestion_seed").fetchall() == [("imdb:tt1", 100)]
    assert [row[1] for row in conn.execute("PRAGMA table_info(suggestion_source)")] == [
        "provider",
        "outcome",
        "http_status",
        "asked_at",
    ]
    assert conn.execute("SELECT COUNT(*) FROM suggestion_source").fetchone()[0] == 0


def test_an_outcome_the_refresh_does_not_derive_is_refused(tmp_path: Path) -> None:
    """``never_asked`` is the read's word for a missing row, never a stored outcome."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(44, tmp_path / "at44"))

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO suggestion_source VALUES ('trakt', 'never_asked', NULL, 1)")

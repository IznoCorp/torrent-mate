"""063: the ratio table nothing reads any more is dropped."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations


def _shipped_upto(version: int, where: Path) -> Path:
    """Copy the shipped scripts up to one of them.

    Args:
        version: The last one copied.
        where: The folder made for them.

    Returns:
        The folder.
    """
    where.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) <= version:
            shutil.copy(script, where)
    return where


def _held(conn: sqlite3.Connection) -> dict[str, tuple[str, list[tuple[object, ...]]]]:
    """Read every table with its definition and its rows, the versions apart.

    Args:
        conn: The base.

    Returns:
        By table, its ``CREATE`` text and its rows.
    """
    tables = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name != 'schema_version'")
    return {name: (sql, conn.execute(f'SELECT * FROM "{name}"').fetchall()) for name, sql in tables.fetchall()}  # noqa: S608


def test_an_old_base_loses_the_ratio_table_and_nothing_else(tmp_path: Path) -> None:
    """A base at 62 holding a ratio row: the seeding obligations and the trackers' readings are as they were."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(62, tmp_path / "before"))
    conn.execute("INSERT INTO ratio_state (tracker_name, observed_ratio, updated_at) VALUES ('c411', 1.5, 1)")
    conn.execute(
        "INSERT INTO seed_obligation (info_hash, source_tracker, min_seed_time_s, min_ratio, added_at)"
        " VALUES (?, 'c411', 259200, 1.0, 1)",
        ("a" * 40,),
    )
    before = _held(conn)

    apply_migrations(conn, _shipped_upto(63, tmp_path / "at63"))

    assert conn.execute("PRAGMA user_version").fetchone() == (63,)
    assert before.pop("ratio_state")[1]
    assert _held(conn) == before
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()

"""Unit tests for ``022_tunnel_carried.sql`` — the episodes a tunnel's release carries, learned at its sort.

A store already holding tunnels keeps every row, the new column empty; afterwards a tunnel keeps its
episodes as a JSON array.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_INSERT_TUNNEL = "INSERT INTO tunnel (id, info_hash, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?)"


def _scripts_up_to(tmp_path: Path, version: int) -> Path:
    """Copy the shipped scripts numbered at or below *version* into a directory of their own.

    Args:
        tmp_path: The test's temporary directory.
        version: The last migration to copy.

    Returns:
        The directory holding the copies.
    """
    scripts = tmp_path / f"scripts-{version}"
    scripts.mkdir(exist_ok=True)
    for script in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        if int(script.stem.split("_")[0]) <= version:
            shutil.copy(script, scripts / script.name)
    return scripts


@pytest.fixture
def before(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A store as the scripts before 022 leave it, holding one tunnel.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _scripts_up_to(tmp_path, 21))
    conn.execute(_INSERT_TUNNEL, ("old", "a" * 40, "queued", 100, 100))
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def test_a_populated_store_keeps_its_tunnels_with_nothing_carried(before: sqlite3.Connection, tmp_path: Path) -> None:
    """Every row is there as it was, its new column empty, and the version reads 22."""
    rows = "SELECT id, info_hash, state, created_at, updated_at FROM tunnel ORDER BY id"
    kept = before.execute(rows).fetchall()

    apply_migrations(before, _scripts_up_to(tmp_path, 22))

    assert before.execute("PRAGMA user_version").fetchone()[0] == 22
    assert before.execute(rows).fetchall() == kept
    assert before.execute("SELECT carried_json FROM tunnel WHERE id = 'old'").fetchone() == (None,)

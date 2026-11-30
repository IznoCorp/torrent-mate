"""Unit tests for ``020_tunnel_folder_taken_by.sql`` — a closed tunnel keeps who took its held folder away.

One nullable column on ``tunnel``: a store already holding tunnels keeps every row, each with no
medium named, and takes one afterwards.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_INSERT_TUNNEL = (
    "INSERT INTO tunnel (id, state, staging_path, closure_reason, closed_at, created_at, updated_at)"
    " VALUES (?, ?, ?, ?, ?, ?, ?)"
)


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
    """A store as the scripts before 020 leave it, holding a closed and a queued tunnel.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _scripts_up_to(tmp_path, 19))
    conn.execute(_INSERT_TUNNEL, ("held", "closed", "/s/movies/Film", "superseded", 200, 100, 200))
    conn.execute(_INSERT_TUNNEL, ("queued", "queued", "/s/movies/Other", None, None, 300, 300))
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def test_a_populated_store_keeps_its_tunnels_and_names_no_medium(before: sqlite3.Connection, tmp_path: Path) -> None:
    """Every row is there as it was, with a NULL ``folder_taken_by`` that then takes a medium."""
    rows = "SELECT id, state, staging_path, closure_reason, closed_at, created_at, updated_at FROM tunnel ORDER BY id"
    kept = before.execute(rows).fetchall()

    apply_migrations(before, _scripts_up_to(tmp_path, 20))

    assert before.execute("PRAGMA user_version").fetchone()[0] == 20
    assert before.execute(rows).fetchall() == kept
    taken = "SELECT folder_taken_by FROM tunnel ORDER BY id"
    assert [row[0] for row in before.execute(taken)] == [None, None]
    before.execute("UPDATE tunnel SET folder_taken_by = ? WHERE id = ?", ("a" * 32, "held"))
    assert [row[0] for row in before.execute(taken)] == ["a" * 32, None]

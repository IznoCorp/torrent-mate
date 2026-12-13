"""Unit tests for ``021_tunnel_info_hash_open.sql`` — a release back later opens a new tunnel on its hash.

The unique index on ``tunnel.info_hash`` covers the tunnels not closed only: a store already holding
tunnels keeps every row; afterwards a hash whose tunnels closed takes another, and two tunnels not
closed on one hash are still refused.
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
    "INSERT INTO tunnel (id, info_hash, state, closure_reason, closed_at, created_at, updated_at)"
    " VALUES (?, ?, ?, ?, ?, ?, ?)"
)

_HASH = "a" * 40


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
    """A store as the scripts before 021 leave it, holding a tunnel closed on the hash and a dropped folder's.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _scripts_up_to(tmp_path, 20))
    conn.execute(_INSERT_TUNNEL, ("closed", _HASH, "closed", "files_absent", 200, 100, 200))
    conn.execute(_INSERT_TUNNEL, ("dropped", None, "queued", None, None, 300, 300))
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def test_a_populated_store_keeps_its_tunnels(before: sqlite3.Connection, tmp_path: Path) -> None:
    """Every row is there as it was, and the version reads 21."""
    rows = "SELECT id, info_hash, state, closure_reason, closed_at, created_at, updated_at FROM tunnel ORDER BY id"
    kept = before.execute(rows).fetchall()

    apply_migrations(before, _scripts_up_to(tmp_path, 21))

    assert before.execute("PRAGMA user_version").fetchone()[0] == 21
    assert before.execute(rows).fetchall() == kept


def test_a_hash_whose_tunnel_closed_takes_another(before: sqlite3.Connection, tmp_path: Path) -> None:
    """The release back later: a second tunnel opens on the hash, and closes beside the first."""
    apply_migrations(before, _scripts_up_to(tmp_path, 21))

    before.execute(_INSERT_TUNNEL, ("again", _HASH, "queued", None, None, 400, 400))
    before.execute("UPDATE tunnel SET state = 'closed', closure_reason = 'files_absent' WHERE id = 'again'")
    before.execute(_INSERT_TUNNEL, ("third", _HASH, "queued", None, None, 500, 500))

    count = "SELECT COUNT(*) FROM tunnel WHERE info_hash = ?"
    assert before.execute(count, (_HASH,)).fetchone()[0] == 3


@pytest.mark.parametrize("state", ["queued", "running", "blocked", "done"])
def test_two_tunnels_not_closed_on_one_hash_are_refused(before: sqlite3.Connection, tmp_path: Path, state: str) -> None:
    """A tunnel on its way, or done, holds its hash alone.

    Args:
        before: The store before 021.
        tmp_path: The test's temporary directory.
        state: The first tunnel's state.
    """
    apply_migrations(before, _scripts_up_to(tmp_path, 21))
    before.execute(_INSERT_TUNNEL, ("first", "b" * 40, state, None, None, 400, 400))

    with pytest.raises(sqlite3.IntegrityError):
        before.execute(_INSERT_TUNNEL, ("second", "b" * 40, "queued", None, None, 500, 500))


def test_a_tunnel_reopened_on_a_closed_one_s_hash_cannot_be_reopened_twice(
    before: sqlite3.Connection, tmp_path: Path
) -> None:
    """Closing a tunnel releases its hash; a tunnel not closed takes it, and keeps it from a third."""
    apply_migrations(before, _scripts_up_to(tmp_path, 21))
    before.execute(_INSERT_TUNNEL, ("again", _HASH, "queued", None, None, 400, 400))

    with pytest.raises(sqlite3.IntegrityError):
        before.execute(_INSERT_TUNNEL, ("third", _HASH, "queued", None, None, 500, 500))

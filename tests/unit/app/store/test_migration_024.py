"""Unit tests for ``024_run_request_cross_seed.sql`` — one more request kind.

SQLite cannot alter a ``CHECK``, so the migration rebuilds ``run_request`` as ``023`` did: every row
of a 023 store must come out identical (each column, each storage class), the
``run_request_state_asked`` index must exist again, and ``user_version`` must read 24. A row of kind
``cross_seed`` is accepted after the migration (refused before it), the six older kinds are kept, and
an unknown kind is still refused.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_VERSION = 24

_COLUMNS = (
    "uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid,"
    " heartbeat_at, settled_at, settlement, wait_reason"
)
_INSERT = f"INSERT INTO run_request ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"  # noqa: S608 — fixed names

# One row per kind a 023 store accepts, across the three states.
_ROWS = [
    ("uid-1", "pipeline", "manual", '{"dry_run": true}', "alice", 100.0, "queued", None, None, None, None, None, None),
    ("uid-2", "rescrape", "web", "{}", "system", 200.5, "running", 201.0, 4242, 230.25, None, None, None),
    (
        "uid-3",
        "acquisition",
        "cli",
        '{"kind": "grab"}',
        "bob",
        300.0,
        "settled",
        301.0,
        99,
        320.0,
        340.75,
        "error",
        None,
    ),
    ("uid-4", "tunnel", "system", "{}", "system", 400.0, "queued", None, None, None, None, None, "behind_run"),
    ("uid-5", "maintenance", "web", "{}", "alice", 500.0, "queued", None, None, None, None, None, "paused"),
    ("uid-6", "job", "schedule", "{}", "system", 600.0, "running", 601.0, 7, 602.0, None, None, None),
]


def _scripts_up_to(tmp_path: Path, version: int) -> Path:
    """Copy the shipped migration scripts numbered at or below *version* into a scratch directory.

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
def store_023(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A 023 store holding one request of each kind it accepts.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _scripts_up_to(tmp_path, _VERSION - 1))
    conn.executemany(_INSERT, _ROWS)
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def _storage_classes(conn: sqlite3.Connection) -> list[tuple[str, ...]]:
    """Read the SQLite storage class of every column of every ``run_request`` row.

    Args:
        conn: The connection of the store.

    Returns:
        One tuple of ``typeof()`` names per row, ordered by ``asked_at``.
    """
    typeofs = ", ".join(f"typeof({column})" for column in _COLUMNS.split(", "))
    rows = conn.execute(f"SELECT {typeofs} FROM run_request ORDER BY asked_at").fetchall()  # noqa: S608 — fixed names
    return [tuple(row) for row in rows]


def _queued_row(uid: str, kind: str) -> tuple[object, ...]:
    """Build a queued request of *kind*.

    Args:
        uid: The request's uid.
        kind: The request's kind.

    Returns:
        The values of one ``run_request`` row.
    """
    return (uid, kind, "completion", "{}", "system", 700.0, "queued", None, None, None, None, None, None)


def test_the_new_kind_is_refused_before_the_migration(store_023: sqlite3.Connection) -> None:
    """A 023 store accepts the six older kinds only."""
    with pytest.raises(sqlite3.IntegrityError):
        store_023.execute(_INSERT, _queued_row("uid-new", "cross_seed"))


def test_every_row_survives_column_for_column(store_023: sqlite3.Connection, tmp_path: Path) -> None:
    """Each column of each row, its storage class too, is as the 023 store held it."""
    types_before = _storage_classes(store_023)
    columns_before = store_023.execute("PRAGMA table_info(run_request)").fetchall()

    apply_migrations(store_023, _scripts_up_to(tmp_path, _VERSION))

    rows = store_023.execute(f"SELECT {_COLUMNS} FROM run_request ORDER BY asked_at").fetchall()  # noqa: S608 — fixed names
    assert [tuple(row) for row in rows] == _ROWS
    assert _storage_classes(store_023) == types_before
    assert store_023.execute("PRAGMA table_info(run_request)").fetchall() == columns_before


def test_the_state_index_exists_and_user_version_reads_twenty_four(
    store_023: sqlite3.Connection, tmp_path: Path
) -> None:
    """The index is recreated on ``(state, asked_at)``; the version commits with the rebuild."""
    apply_migrations(store_023, _scripts_up_to(tmp_path, _VERSION))

    assert store_023.execute("PRAGMA user_version").fetchone()[0] == _VERSION
    index = store_023.execute("PRAGMA index_info(run_request_state_asked)").fetchall()
    assert [row[2] for row in index] == ["state", "asked_at"]
    assert store_023.execute("SELECT 1 FROM sqlite_master WHERE name = 'run_request_new'").fetchone() is None


def test_the_new_kind_is_accepted_and_another_is_still_refused(store_023: sqlite3.Connection, tmp_path: Path) -> None:
    """The widened ``CHECK`` takes ``cross_seed`` and stays a closed list; the other constraints stand."""
    apply_migrations(store_023, _scripts_up_to(tmp_path, _VERSION))

    store_023.execute(_INSERT, _queued_row("uid-c", "cross_seed"))

    kinds = {row[0] for row in store_023.execute("SELECT kind FROM run_request")}
    assert kinds == {"pipeline", "rescrape", "acquisition", "tunnel", "maintenance", "job", "cross_seed"}
    bad_state = ("uid-s", "job", "web", "{}", "alice", 1.0, "paused", None, None, None, None, None, None)
    bad_settlement = ("uid-t", "job", "web", "{}", "alice", 1.0, "settled", None, None, None, 2.0, "lost", None)
    for row in (_queued_row("uid-bad", "unknown"), bad_state, bad_settlement, _ROWS[0]):
        with pytest.raises(sqlite3.IntegrityError):
            store_023.execute(_INSERT, row)

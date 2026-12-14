"""Unit tests for ``026_writer_hold.sql`` — the child's pid and the lease's holder kind.

Three columns are added and no row is rewritten: a 025 store keeps every ``run_request`` and the
``run_lease`` row column for column, its lease reads as the supervisor's, its requests have no child,
the kind of a lease is a closed list, and ``user_version`` reads 26.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_VERSION = 26

_REQUEST_COLUMNS = (
    "uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid,"
    " heartbeat_at, settled_at, settlement, wait_reason"
)
_REQUEST_INSERT = f"INSERT INTO run_request ({_REQUEST_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"  # noqa: S608 — fixed names
_LEASE_COLUMNS = "holder_pid, holder_host, taken_at, renewed_at, expires_at"

_REQUESTS = [
    ("uid-1", "pipeline", "manual", "{}", "alice", 100.0, "queued", None, None, None, None, None, None),
    ("uid-2", "maintenance", "web", "{}", "alice", 200.5, "running", 201.0, 4242, 230.25, None, None, None),
    ("uid-3", "job", "cli", "{}", "bob", 300.0, "settled", 301.0, 99, 320.0, 340.75, "error", None),
]
_LEASE = (4242, "host-a", 1000.0, 1010.0, 1060.0)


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
def store_025(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A 025 store holding three requests and the supervisor's lease.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _scripts_up_to(tmp_path, _VERSION - 1))
    conn.executemany(_REQUEST_INSERT, _REQUESTS)
    conn.execute(f"INSERT INTO run_lease (id, {_LEASE_COLUMNS}) VALUES (1, ?, ?, ?, ?, ?)", _LEASE)  # noqa: S608 — fixed names
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def test_a_store_at_025_migrates_to_026_and_keeps_its_rows(store_025: sqlite3.Connection, tmp_path: Path) -> None:
    """Every request and the lease read as they did; the version commits with the columns."""
    assert store_025.execute("PRAGMA user_version").fetchone()[0] == _VERSION - 1

    apply_migrations(store_025, _scripts_up_to(tmp_path, _VERSION))

    assert store_025.execute("PRAGMA user_version").fetchone()[0] == _VERSION
    rows = store_025.execute(f"SELECT {_REQUEST_COLUMNS} FROM run_request ORDER BY asked_at").fetchall()  # noqa: S608 — fixed names
    assert [tuple(row) for row in rows] == _REQUESTS
    lease = store_025.execute(f"SELECT {_LEASE_COLUMNS} FROM run_lease").fetchall()  # noqa: S608 — fixed names
    assert [tuple(row) for row in lease] == [_LEASE]


def test_a_request_has_no_child_and_a_lease_is_the_supervisors(store_025: sqlite3.Connection, tmp_path: Path) -> None:
    """The columns the old rows get: no child pid, the supervisor as holder, no command."""
    apply_migrations(store_025, _scripts_up_to(tmp_path, _VERSION))

    children = store_025.execute("SELECT child_pid FROM run_request").fetchall()
    assert [row[0] for row in children] == [None, None, None]
    assert tuple(store_025.execute("SELECT holder_kind, holder_command FROM run_lease").fetchone()) == (
        "supervisor",
        None,
    )


def test_the_holder_kind_is_a_closed_list(store_025: sqlite3.Connection, tmp_path: Path) -> None:
    """A lease is the supervisor's or a command's; another kind is refused."""
    apply_migrations(store_025, _scripts_up_to(tmp_path, _VERSION))

    store_025.execute("UPDATE run_lease SET holder_kind = 'command', holder_command = 'library-gc'")
    assert tuple(store_025.execute("SELECT holder_kind, holder_command FROM run_lease").fetchone()) == (
        "command",
        "library-gc",
    )
    with pytest.raises(sqlite3.IntegrityError):
        store_025.execute("UPDATE run_lease SET holder_kind = 'operator'")
    with pytest.raises(sqlite3.IntegrityError):
        store_025.execute("UPDATE run_lease SET holder_kind = NULL")

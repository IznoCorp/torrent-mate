"""Unit tests for ``023_jobs_and_components.sql`` — two more request kinds and three new tables.

SQLite cannot alter a ``CHECK``, so the migration rebuilds ``run_request`` as ``013`` did: every row
of a 022 store must come out identical (each column, each storage class), the
``run_request_state_asked`` index must exist again, and ``user_version`` must read 23. A row of kind
``maintenance`` or ``job`` is accepted after the migration (refused before it), the four older kinds
are kept, and an unknown kind is still refused. ``schedule_state``, ``component_state`` and
``configuration_boot`` are created empty.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_VERSION = 23

_COLUMNS = (
    "uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid,"
    " heartbeat_at, settled_at, settlement, wait_reason"
)
_INSERT = f"INSERT INTO run_request ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"  # noqa: S608 — fixed names

# One row per kind a 022 store accepts, across the three states.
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


def _apply_023(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Apply the shipped scripts past the file's current version (``023`` only).

    Args:
        conn: The connection of a 022 store.
        tmp_path: The test's temporary directory.
    """
    apply_migrations(conn, _scripts_up_to(tmp_path, _VERSION))


@pytest.fixture
def store_022(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A 022 store holding one request of each kind it accepts.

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
    return (uid, kind, "schedule", "{}", "system", 500.0, "queued", None, None, None, None, None, None)


@pytest.mark.parametrize("kind", ["maintenance", "job"])
def test_the_new_kinds_are_refused_before_the_migration(store_022: sqlite3.Connection, kind: str) -> None:
    """A 022 store accepts the four older kinds only."""
    with pytest.raises(sqlite3.IntegrityError):
        store_022.execute(_INSERT, _queued_row("uid-new", kind))


def test_every_row_survives_column_for_column(store_022: sqlite3.Connection, tmp_path: Path) -> None:
    """Each column of each row, its storage class too, is as the 022 store held it."""
    types_before = _storage_classes(store_022)
    columns_before = store_022.execute("PRAGMA table_info(run_request)").fetchall()

    _apply_023(store_022, tmp_path)

    rows = store_022.execute(f"SELECT {_COLUMNS} FROM run_request ORDER BY asked_at").fetchall()  # noqa: S608 — fixed names
    assert [tuple(row) for row in rows] == _ROWS
    assert _storage_classes(store_022) == types_before
    assert store_022.execute("PRAGMA table_info(run_request)").fetchall() == columns_before


def test_the_state_index_exists_and_user_version_reads_twenty_three(
    store_022: sqlite3.Connection, tmp_path: Path
) -> None:
    """The index is recreated on ``(state, asked_at)``; the version commits with the rebuild."""
    _apply_023(store_022, tmp_path)

    assert store_022.execute("PRAGMA user_version").fetchone()[0] == _VERSION
    index = store_022.execute("PRAGMA index_info(run_request_state_asked)").fetchall()
    assert [row[2] for row in index] == ["state", "asked_at"]
    assert store_022.execute("SELECT 1 FROM sqlite_master WHERE name = 'run_request_new'").fetchone() is None


def test_the_two_new_kinds_are_accepted(store_022: sqlite3.Connection, tmp_path: Path) -> None:
    """The widened ``CHECK`` takes ``maintenance`` and ``job`` and keeps the four older kinds."""
    _apply_023(store_022, tmp_path)

    store_022.execute(_INSERT, _queued_row("uid-m", "maintenance"))
    store_022.execute(_INSERT, _queued_row("uid-j", "job"))

    kinds = {row[0] for row in store_022.execute("SELECT kind FROM run_request")}
    assert kinds == {"pipeline", "rescrape", "acquisition", "tunnel", "maintenance", "job"}


def test_another_kind_is_still_refused(store_022: sqlite3.Connection, tmp_path: Path) -> None:
    """The ``CHECK`` stays a closed list, and the other constraints stand."""
    _apply_023(store_022, tmp_path)

    bad_state = ("uid-s", "job", "web", "{}", "alice", 1.0, "paused", None, None, None, None, None, None)
    bad_settlement = ("uid-t", "job", "web", "{}", "alice", 1.0, "settled", None, None, None, 2.0, "lost", None)
    for row in (_queued_row("uid-bad", "unknown"), bad_state, bad_settlement, _ROWS[0]):
        with pytest.raises(sqlite3.IntegrityError):
            store_022.execute(_INSERT, row)


@pytest.mark.parametrize(
    ("table", "columns", "key"),
    [
        ("schedule_state", ["job", "last_boundary", "last_asked_at", "last_uid"], ["job"]),
        ("component_state", ["kind", "id", "state", "since", "checked_at", "failures"], ["kind", "id"]),
        ("configuration_boot", ["process", "booted_at", "digests_json"], ["process"]),
    ],
)
def test_the_new_tables_are_created_empty(
    store_022: sqlite3.Connection, tmp_path: Path, table: str, columns: list[str], key: list[str]
) -> None:
    """Each of the three tables has its columns and its primary key, and no row."""
    _apply_023(store_022, tmp_path)

    info = store_022.execute(f"PRAGMA table_info({table})").fetchall()
    assert [row[1] for row in info] == columns
    assert [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]] == key
    assert store_022.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0  # noqa: S608 — fixed names


@pytest.mark.parametrize(
    ("kind", "state"),
    [("daemon", "reachable"), ("service", "unknown")],
)
def test_a_component_takes_the_closed_kinds_and_states_only(
    store_022: sqlite3.Connection, tmp_path: Path, kind: str, state: str
) -> None:
    """``component_state.kind`` and ``.state`` are closed sets."""
    _apply_023(store_022, tmp_path)

    with pytest.raises(sqlite3.IntegrityError):
        store_022.execute(
            "INSERT INTO component_state (kind, id, state, since, checked_at, failures) VALUES (?, ?, ?, ?, ?, ?)",
            (kind, "web", state, 1.0, 1.0, 0),
        )

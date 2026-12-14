"""Unit tests for ``027_history_decisions_journal.sql`` — the three tables that left ``library.db`` (k9 P17a).

``pipeline_run``, ``scrape_decision`` and ``destructive_op`` are created in ``app.db`` with the shapes the
library chain ended on (011, 012, 013, 015, 016, 018). A 026 store keeps every row it holds and gains the
three empty tables; the version reads 27.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_VERSION = 27


def _scripts_up_to(tmp_path: Path, version: int) -> Path:
    """Copy the shipped migration scripts numbered at or below *version* into a scratch directory.

    Args:
        tmp_path: The test's temporary directory.
        version: The last script to copy.

    Returns:
        The directory holding the copies.
    """
    scripts = tmp_path / f"scripts-{version}"
    scripts.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_", 1)[0]) <= version:
            shutil.copy(script, scripts / script.name)
    return scripts


def _store_at(tmp_path: Path, version: int) -> sqlite3.Connection:
    """Migrate a new ``app.db`` up to *version* only.

    Args:
        tmp_path: The test's temporary directory.
        version: The last script to apply.

    Returns:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _scripts_up_to(tmp_path, version))
    return conn


@pytest.fixture
def store(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A new ``app.db`` migrated to the head.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _MIGRATIONS_DIR)
    try:
        yield conn
    finally:
        conn.close()


def _columns(conn: sqlite3.Connection, table: str) -> dict[str, tuple[str, int, object]]:
    """Read a table's columns as ``name -> (type, notnull, default)``.

    Args:
        conn: The store.
        table: A table name.

    Returns:
        The columns.
    """
    return {row[1]: (row[2], row[3], row[4]) for row in conn.execute(f"PRAGMA table_info('{table}')")}  # noqa: S608


def _tables(conn: sqlite3.Connection) -> set[str]:
    """Name the store's tables, SQLite's own bookkeeping apart.

    Args:
        conn: The store.

    Returns:
        The names.
    """
    return {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    }


def test_a_026_store_keeps_its_rows_and_gains_the_three_tables(tmp_path: Path) -> None:
    """The migration adds three empty tables to a store that holds data; nothing else changes."""
    conn = _store_at(tmp_path, 26)
    conn.execute("INSERT INTO app_setting (key, value) VALUES ('probe', '1')")
    conn.commit()
    before = _tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 26

    apply_migrations(conn, _scripts_up_to(tmp_path, _VERSION))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == _VERSION
    assert _tables(conn) - before == {"pipeline_run", "scrape_decision", "destructive_op"}
    assert conn.execute("SELECT key, value FROM app_setting").fetchall() == [("probe", "1")]
    for table in ("pipeline_run", "scrape_decision", "destructive_op"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0  # noqa: S608 — fixed names
    conn.close()


def test_pipeline_run_has_the_columns_the_library_chain_ended_on(tmp_path: Path) -> None:
    """A run keeps every column it had: 011, 012 (maintenance) and 016's open-run index (the store at 027)."""
    store = _store_at(tmp_path, _VERSION)
    columns = _columns(store, "pipeline_run")
    store.close()

    assert set(columns) == {
        "id",
        "run_uid",
        "trigger",
        "dry_run",
        "started_at",
        "ended_at",
        "outcome",
        "steps_json",
        "error",
        "pid",
        "kind",
        "command",
        "options_json",
        "output_tail",
    }
    assert columns["kind"][1:] == (1, "'pipeline'")


def test_the_run_uid_is_unique(store: sqlite3.Connection) -> None:
    """Two rows of one run are refused: the writers' ``INSERT OR IGNORE`` relies on it."""
    insert = "INSERT INTO pipeline_run (run_uid, trigger, started_at) VALUES ('same', 'cli', 1)"
    store.execute(insert)

    with pytest.raises(sqlite3.IntegrityError):
        store.execute(insert)


def test_the_partial_index_over_open_runs_backs_the_open_run_probe(store: sqlite3.Connection) -> None:
    """The index is partial (``ended_at IS NULL``) and the planner uses it for the open-run probe."""
    row = store.execute(
        "SELECT tbl_name, sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_pipeline_run_open_command'"
    ).fetchone()
    assert row is not None
    assert row[0] == "pipeline_run"
    assert "WHERE ended_at IS NULL" in row[1]

    plan = " ".join(
        str(part)
        for line in store.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM pipeline_run WHERE command = ? AND ended_at IS NULL", ("grab",)
        )
        for part in line
    )
    assert "idx_pipeline_run_open_command" in plan


def test_scrape_decision_columns_and_index(store: sqlite3.Connection) -> None:
    """The decision queue keeps its columns, its unique staging path and its status index."""
    columns = _columns(store, "scrape_decision")

    assert columns["staging_path"][:2] == ("TEXT", 1)
    assert columns["status"] == ("TEXT", 1, "'pending'")
    assert columns["extracted_year"][:2] == ("INTEGER", 0)
    assert columns["created_at"][:2] == ("REAL", 1)
    assert columns["resolved_at"][:2] == ("REAL", 0)
    assert columns["settled_by"][:2] == ("TEXT", 0)
    assert store.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_scrape_decision_status'"
    ).fetchall() == [("idx_scrape_decision_status",)]


_DECISION = (
    'INSERT INTO scrape_decision (staging_path, media_kind, extracted_title, "trigger", candidates_json,'
    " created_at, updated_at, settled_by) VALUES (?, 'movie', 'T', 'ambiguous', '[]', 1, 1, ?)"
)


@pytest.mark.parametrize("settler", ["operator", "engine", None])
def test_a_decision_is_settled_by_an_operator_an_engine_or_nobody(
    store: sqlite3.Connection, settler: str | None
) -> None:
    """``settled_by`` takes ``operator``, ``engine`` or NULL.

    Args:
        store: The head store.
        settler: A value the column takes.
    """
    store.execute(_DECISION, ("/staging/a", settler))

    assert store.execute("SELECT settled_by FROM scrape_decision").fetchall() == [(settler,)]


@pytest.mark.parametrize("settler", ["robot", "", "Operator"])
def test_any_other_settler_is_refused(store: sqlite3.Connection, settler: str) -> None:
    """Any other value is refused by the CHECK.

    Args:
        store: The head store.
        settler: An unknown settler.
    """
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(_DECISION, ("/staging/a", settler))


def test_the_staging_path_of_a_decision_is_unique(store: sqlite3.Connection) -> None:
    """One decision per folder: the writer's ``ON CONFLICT(staging_path)`` relies on it."""
    store.execute(_DECISION, ("/staging/a", None))

    with pytest.raises(sqlite3.IntegrityError):
        store.execute(_DECISION, ("/staging/a", None))


def test_destructive_op_columns_and_index(store: sqlite3.Connection) -> None:
    """The journal keeps its six columns and its date index; every line is appended, none is unique."""
    assert set(_columns(store, "destructive_op")) == {"id", "ts", "op", "path", "actor", "detail", "run_uid"}
    assert store.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_destructive_op_ts'"
    ).fetchall() == [("idx_destructive_op_ts",)]
    line = "INSERT INTO destructive_op (ts, op, path, actor) VALUES (1.0, 'delete', '/p', 'a')"
    store.execute(line)
    store.execute(line)
    assert store.execute("SELECT COUNT(*) FROM destructive_op").fetchone()[0] == 2

"""Unit tests for ``028_run_error_code.sql`` — the code of a run's failure and its facts (i18n W-2).

Two nullable columns are added to ``pipeline_run`` and no row is rewritten: a 027 store keeps every run
column for column, its rows read with no code, and ``user_version`` reads 28.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_VERSION = 28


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
    for script in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        if int(script.stem.split("_")[0]) <= version:
            shutil.copy(script, scripts / script.name)
    return scripts


@pytest.fixture
def store_027(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A 027 store holding one finished run.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _scripts_up_to(tmp_path, 27))
    conn.execute(
        "INSERT INTO pipeline_run (run_uid, trigger, started_at, ended_at, outcome, error)"
        " VALUES ('old', 'web', 100.0, 110.0, 'error', 'Some line')"
    )
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def test_a_027_store_keeps_its_runs_and_gains_two_empty_columns(store_027: sqlite3.Connection) -> None:
    """The migration adds ``error_code`` and ``error_params``, both NULL on a run written before it."""
    assert store_027.execute("PRAGMA user_version").fetchone()[0] == 27

    apply_migrations(store_027, _MIGRATIONS_DIR)

    assert store_027.execute("PRAGMA user_version").fetchone()[0] == _VERSION
    row = store_027.execute(
        "SELECT run_uid, outcome, error, error_code, error_params FROM pipeline_run WHERE run_uid = 'old'"
    ).fetchone()
    assert row == ("old", "error", "Some line", None, None)


def test_a_code_and_its_facts_are_stored_beside_the_error(store_027: sqlite3.Connection) -> None:
    """The two columns take a text each, written with the error in one statement."""
    apply_migrations(store_027, _MIGRATIONS_DIR)

    store_027.execute(
        'UPDATE pipeline_run SET error_code = \'step_timeout\', error_params = \'{"step": "x", "seconds": 5}\''
        " WHERE run_uid = 'old'"
    )

    assert store_027.execute("SELECT error_code, error_params FROM pipeline_run").fetchone() == (
        "step_timeout",
        '{"step": "x", "seconds": 5}',
    )

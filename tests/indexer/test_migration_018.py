"""Unit tests for migration 018 — ``scrape_decision.settled_by`` (K4b P13a, DESIGN § 2.10, ruling O-9 A).

Additive: a 017 index keeps every decision row, each reading ``settled_by`` NULL; the column
takes ``operator`` or ``engine`` and refuses any other value; the version is 18 and registered.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations, open_db
from personalscraper.indexer.migrations import MIGRATIONS_DIR

_INSERT = (
    'INSERT INTO scrape_decision (staging_path, media_kind, extracted_title, extracted_year, "trigger",'
    " candidates_json, status, resolution_json, run_uid, created_at, updated_at, resolved_at)"
    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
_ROWS = [
    ("/staging/a", "movie", "Inception", 2010, "mid_band", "[]", "pending", None, "run-1", 1.0, 1.0, None),
    (
        "/staging/b",
        "tvshow",
        "Friends",
        None,
        "ambiguous",
        '[{"provider": "tvdb"}]',
        "resolved",
        '{"provider": "tvdb", "provider_id": 79168, "via": "pick"}',
        "run-2",
        2.0,
        3.0,
        3.0,
    ),
    ("/staging/c", "movie", "Dune", 2021, "below_threshold", "[]", "dismissed", None, None, 4.0, 5.0, None),
]
_COLUMNS = (
    'staging_path, media_kind, extracted_title, extracted_year, "trigger", candidates_json, status,'
    " resolution_json, run_uid, created_at, updated_at, resolved_at"
)


@pytest.fixture
def index_017(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A 017 index holding a pending, a resolved and a dismissed decision.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    scripts = tmp_path / "scripts-017"
    scripts.mkdir()
    for script in MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_", 1)[0]) <= 17:
            shutil.copy(script, scripts / script.name)
    conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
    apply_migrations(conn, scripts)
    conn.executemany(_INSERT, _ROWS)
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def test_a_017_index_keeps_its_decisions_settled_by_null(index_017: sqlite3.Connection) -> None:
    """Every row comes out as it went in, its ``settled_by`` NULL."""
    assert index_017.execute("PRAGMA user_version").fetchone()[0] == 17

    apply_migrations(index_017, MIGRATIONS_DIR)

    # The full chain: 018, then 019 (the failure code of a run), which touches no decision.
    assert index_017.execute("PRAGMA user_version").fetchone()[0] == 19
    rows = index_017.execute(f"SELECT {_COLUMNS} FROM scrape_decision ORDER BY id").fetchall()  # noqa: S608 — fixed names
    assert [tuple(row) for row in rows] == _ROWS
    settled = index_017.execute("SELECT settled_by FROM scrape_decision").fetchall()
    assert settled == [(None,)] * len(_ROWS)


def test_version_18_is_registered(index_017: sqlite3.Connection) -> None:
    """The house pattern: the version is a ``schema_version`` row too."""
    apply_migrations(index_017, MIGRATIONS_DIR)

    assert index_017.execute("SELECT version FROM schema_version WHERE version = 18").fetchall() == [(18,)]


@pytest.mark.parametrize("settler", ["operator", "engine"])
def test_the_two_settlers_are_accepted(index_017: sqlite3.Connection, settler: str) -> None:
    """``operator`` and ``engine`` are the column's values.

    Args:
        index_017: The index before the migration.
        settler: A known settler.
    """
    apply_migrations(index_017, MIGRATIONS_DIR)

    index_017.execute("UPDATE scrape_decision SET settled_by = ? WHERE staging_path = '/staging/b'", (settler,))
    row = index_017.execute("SELECT settled_by FROM scrape_decision WHERE staging_path = '/staging/b'").fetchone()
    assert row == (settler,)


@pytest.mark.parametrize("settler", ["robot", "", "Operator"])
def test_a_bad_value_is_refused(index_017: sqlite3.Connection, settler: str) -> None:
    """Any other value is refused by the CHECK.

    Args:
        index_017: The index before the migration.
        settler: An unknown settler.
    """
    apply_migrations(index_017, MIGRATIONS_DIR)

    with pytest.raises(sqlite3.IntegrityError):
        index_017.execute("UPDATE scrape_decision SET settled_by = ? WHERE staging_path = '/staging/a'", (settler,))

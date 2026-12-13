"""Migration 031: cross-seed pairs, exclusions and the search clock (additive).

Three new tables and no existing one touched: a store written by 030 keeps its search history, its quota
and its seed obligations. Every closed set the pair and the exclusion carry is held by a CHECK; the reasons
are the contract's own.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.core.sqlite import apply_migrations

_REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = _REPO_ROOT / "personalscraper" / "acquire" / "migrations"

_CONTRACT_REASONS = json.loads((_REPO_ROOT / "contract" / "openapi.json").read_text(encoding="utf-8"))["components"][
    "schemas"
]["CrossSeedPair"]["properties"]["reason"]["oneOf"][0]["enum"]

_KEPT_TABLES = ("cross_seed_history", "cross_seed_quota", "seed_obligation")


def _dump(conn: sqlite3.Connection, table: str) -> list[tuple[object, ...]]:
    """Return every row of *table*, in a stable order.

    Args:
        conn: The open database.
        table: One of the tables named by this module.

    Returns:
        The rows as tuples.
    """
    return [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A fresh store with the whole chain applied.

    Args:
        tmp_path: Pytest's temporary directory.

    Yields:
        The open connection.
    """
    connection = sqlite3.connect(str(tmp_path / "acquire.db"))
    apply_migrations(connection, MIGRATIONS_DIR)
    yield connection
    connection.close()


def _insert_pair(conn: sqlite3.Connection, **columns: object) -> None:
    """Insert one ``cross_seed_pair`` row with the given columns beside its key.

    Args:
        conn: The open database.
        **columns: Column names and values.
    """
    values: dict[str, object] = {"source_hash": "aa", "tracker": "v3x", **columns}
    names = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO cross_seed_pair ({names}) VALUES ({marks})", tuple(values.values()))


def test_a_030_store_opens_at_031_with_its_rows_unchanged(tmp_path: Path) -> None:
    """History, quota and obligations written under 030 read the same once the store has migrated."""
    before = tmp_path / "scripts"
    before.mkdir()
    for script in MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) <= 30:
            shutil.copy(script, before / script.name)
    db_path = tmp_path / "acquire.db"
    old = sqlite3.connect(str(db_path))
    apply_migrations(old, before)
    old.execute("INSERT INTO cross_seed_history (source_hash, tracker, searched_at) VALUES ('aa', 'v3x', 10.5)")
    old.execute("INSERT INTO cross_seed_quota (date, count) VALUES ('2026-12-01', 7)")
    old.execute(
        "INSERT INTO seed_obligation (info_hash, source_tracker, dispatched_path, min_seed_time_s, min_ratio, added_at)"
        " VALUES ('bb', 'c411', '/media/x', 60, 1.0, 5)"
    )
    old.commit()
    rows = {table: _dump(old, table) for table in _KEPT_TABLES}
    assert old.execute("PRAGMA user_version").fetchone()[0] == 30
    old.close()

    store = ConcreteAcquireStore(db_path)
    assert store.cross_seed_pairs.all() == []
    store.close()

    new = sqlite3.connect(str(db_path))
    assert new.execute("PRAGMA user_version").fetchone()[0] >= 31
    assert new.execute("SELECT 1 FROM schema_version WHERE version = 31").fetchone() is not None
    assert {table: _dump(new, table) for table in _KEPT_TABLES} == rows
    new.close()


def test_every_reason_of_the_contract_is_accepted(conn: sqlite3.Connection) -> None:
    """The CHECK on ``reason`` admits the contract's fourteen codes, and no reason at all."""
    assert len(_CONTRACT_REASONS) == 14
    for index, reason in enumerate([*_CONTRACT_REASONS, None]):
        _insert_pair(conn, source_hash=f"h{index}", state="error", reason=reason)


@pytest.mark.parametrize(
    ("column", "accepted"),
    [
        ("state", ("active", "stopped", "error", "noMatch", None)),
        ("via", ("search", "upload", None)),
        ("stop_cause", ("switch", "removed", "gone", None)),
    ],
)
def test_a_closed_set_of_the_pair_admits_its_members(
    conn: sqlite3.Connection, column: str, accepted: tuple[str | None, ...]
) -> None:
    """Each member of the set is written."""
    for index, value in enumerate(accepted):
        _insert_pair(conn, source_hash=f"h{index}", **{column: value})


@pytest.mark.parametrize(
    ("column", "wrong"),
    [
        ("state", "notSearched"),
        ("state", "trackerWithout"),
        ("reason", "category_missing"),
        ("via", "manual"),
        ("stop_cause", "engine"),
    ],
)
def test_a_wrong_code_of_the_pair_is_refused(conn: sqlite3.Connection, column: str, wrong: str) -> None:
    """A code outside the closed set never reaches the table."""
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        _insert_pair(conn, **{column: wrong})


def test_the_exclusion_scope_is_closed(conn: sqlite3.Connection) -> None:
    """An exclusion is of a pair or of a title, nothing else."""
    insert = "INSERT INTO cross_seed_exclusion (scope, key, tracker, excluded_at) VALUES (?, 'k', '', 1.0)"
    conn.execute(insert, ("pair",))
    conn.execute(insert, ("title",))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        conn.execute(insert, ("tracker",))


def test_the_clock_holds_one_row(conn: sqlite3.Connection) -> None:
    """The delay is shared by every process, so there is only one last search."""
    conn.execute("INSERT INTO cross_seed_clock (id, last_search_at) VALUES (1, 1.0)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO cross_seed_clock (id, last_search_at) VALUES (2, 2.0)")

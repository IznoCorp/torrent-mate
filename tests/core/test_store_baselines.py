"""``acquire.db`` and ``app.db`` are built by one baseline script each, in place of their chains (k9 P17b).

DESIGN § 2.6: « one script per store in place of the chain ». ``acquire/migrations/037_baseline.sql`` and
``app/store/migrations/028_baseline.sql`` build the schema the chains 001–037 and 001–028 left at their
heads; the chains stay as fixtures (``tests/fixtures/store_chains/``) so that this file can run them and
compare. A store that is neither empty nor at the baseline's number is refused, with its path and the two
numbers, and left as it was.

Covers, for each of the two stores:

- the directory holds the baseline (and, for ``acquire.db``, the ordinary migrations that follow it);
- a store made by the baseline and one made by the old chain at its head have the same schema, read from
  SQLite, the same seeded rows, and the same ``user_version``;
- a store of the old chain below the baseline (v0's acquire store, at 24) is refused and unchanged;
- a store of the old chain AT the baseline's number is accepted (the preprod's and dev's), keeps its rows.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.acquire.store import _MIGRATIONS_DIR as ACQUIRE_DIR
from personalscraper.app.store.store import _MIGRATIONS_DIR as APP_DIR
from personalscraper.core.sqlite import SqliteBaselineError, apply_migrations
from personalscraper.core.sqlite._migrate import _migration_version
from tests._store_chains import ACQUIRE_CHAIN, APP_CHAIN, chain_upto

# (name, baseline script's directory, the old chain's copy, the baseline's number)
STORES = [
    pytest.param("acquire", ACQUIRE_DIR, ACQUIRE_CHAIN, 37, id="acquire"),
    pytest.param("app", APP_DIR, APP_CHAIN, 28, id="app"),
]


def _canonical(sql: str | None) -> str:
    """Return a statement as SQLite would read it, free of layout.

    The baseline is laid out for a reader (one column per line, comments kept) where the chain left
    ``ALTER TABLE ... ADD COLUMN`` trailers and renamed tables' quotes; none of it is schema. What is
    compared is the statement without comments, quotes and blanks around punctuation.

    Args:
        sql: A ``sqlite_master`` statement, or ``None`` for an automatic index.

    Returns:
        The statement with comments, double quotes and layout blanks removed.
    """
    text = re.sub(r"--[^\n]*", "", sql or "").replace('"', "")
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s*([(),])\s*", r"\1", text)


def _schema(conn: sqlite3.Connection) -> list[tuple[str, str, str, str]]:
    """Read every schema object of a store as SQLite holds it.

    Args:
        conn: An open connection to the store.

    Returns:
        ``(type, name, table, canonical statement)`` for each object, sorted.
    """
    rows = conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    return sorted((t, n, tb, _canonical(s)) for t, n, tb, s in rows)


def _rows(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Read the rows of every table (``schema_version`` included), sorted.

    Args:
        conn: An open connection to the store.

    Returns:
        Table name → its rows.
    """
    names = [
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    ]
    return {
        name: sorted(conn.execute(f'SELECT * FROM "{name}"').fetchall(), key=repr)  # noqa: S608 — names read from sqlite_master
        for name in names
    }


def _baseline_alone(scripts: Path, where: Path) -> Path:
    """Copy the baseline script, and no later migration, into *where*.

    Args:
        scripts: The store's real script directory.
        where: An empty directory.

    Returns:
        *where*.
    """
    where.mkdir()
    for script in scripts.glob("*_baseline.sql"):
        shutil.copy(script, where / script.name)
    return where


def _store(path: Path, scripts: Path) -> sqlite3.Connection:
    """Create the store at *path* by applying *scripts*.

    Args:
        path: The store file.
        scripts: The directory of scripts to apply.

    Returns:
        An open connection to the store.
    """
    conn = sqlite3.connect(path)
    apply_migrations(conn, scripts)
    return conn


@pytest.mark.parametrize(("name", "scripts", "chain", "number"), STORES)
def test_the_directory_holds_the_baseline_and_not_the_chain(name: str, scripts: Path, chain: Path, number: int) -> None:
    """Only the baseline and the migrations numbered above it are shipped: no script below the baseline remains."""
    shipped = sorted(p.name for p in scripts.glob("*.sql"))
    assert f"{number:03d}_baseline.sql" in shipped
    assert [p for p in shipped if _migration_version(scripts / p) < number] == [], name
    assert len(list(chain.glob("*.sql"))) == number, "the chain's copy is whole"


@pytest.mark.parametrize(("name", "scripts", "chain", "number"), STORES)
def test_the_baseline_builds_the_schema_the_old_chain_left_at_its_head(
    tmp_path: Path, name: str, scripts: Path, chain: Path, number: int
) -> None:
    """Object for object, and row for row of what the chain seeds: the same store, read from SQLite."""
    made_by_chain = _store(tmp_path / "chain.db", chain)
    made_by_baseline = _store(tmp_path / "baseline.db", _baseline_alone(scripts, tmp_path / "only"))

    assert made_by_baseline.execute("PRAGMA user_version").fetchone()[0] == number
    assert made_by_chain.execute("PRAGMA user_version").fetchone()[0] == number
    assert _schema(made_by_baseline) == _schema(made_by_chain), name
    assert _rows(made_by_baseline) == _rows(made_by_chain), name


@pytest.mark.parametrize(("name", "scripts", "chain", "number"), STORES)
@pytest.mark.parametrize("version", [24, 1])
def test_a_store_below_the_baseline_is_refused_with_its_path_and_both_numbers_and_unchanged(
    tmp_path: Path, name: str, scripts: Path, chain: Path, number: int, version: int
) -> None:
    """v0's acquire store sits at 24: opened by v1, it is refused whole, never half-written."""
    path = tmp_path / f"{name}.db"
    conn = _store(path, chain_upto(chain, version, tmp_path / "old"))
    conn.close()
    before = path.read_bytes()

    conn = sqlite3.connect(path)
    with pytest.raises(SqliteBaselineError) as refused:
        apply_migrations(conn, scripts)

    sentence = str(refused.value)
    assert str(path) in sentence
    assert f"({number})" in sentence
    assert f"version {version}," in sentence
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.bak")), "nothing was snapshotted, nothing was written"


@pytest.mark.parametrize(("name", "scripts", "chain", "number"), STORES)
def test_a_store_the_chain_brought_to_the_baselines_number_is_taken_as_it_is(
    tmp_path: Path, name: str, scripts: Path, chain: Path, number: int
) -> None:
    """The preprod's and dev's stores took the last ordinary migration: they keep their rows and their history."""
    conn = _store(tmp_path / f"{name}.db", chain)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == number
    before = _schema(conn)

    apply_migrations(conn, scripts)

    final = max(_migration_version(p) for p in scripts.glob("*.sql"))
    assert conn.execute("PRAGMA user_version").fetchone()[0] == final
    if final == number:
        assert _schema(conn) == before

"""A store whose directory holds a baseline is created empty, kept at its number, or refused.

``personalscraper.core.sqlite._migrate.apply_migrations`` meets two kinds of directory: a chain of
``NNN_*.sql`` scripts, applied in order, and a baseline — one ``NNN_baseline.sql`` that builds the whole
schema at version ``NNN``. A baseline store is never migrated: an empty one takes the script, one
already at ``NNN`` is left as it is, and any other is refused with its path and the two numbers,
unchanged (k9 P17a, DESIGN § 2.6).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from personalscraper.core.sqlite import SqliteBaselineError, SqliteSchemaNewerError, apply_migrations

_BASELINE = "BEGIN TRANSACTION;\nCREATE TABLE thing (id INTEGER PRIMARY KEY);\nPRAGMA user_version = 19;\nCOMMIT;\n"


def _dir(tmp_path: Path) -> Path:
    """Write a one-script baseline directory.

    Args:
        tmp_path: The test's folder.

    Returns:
        The directory holding ``019_baseline.sql``.
    """
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "019_baseline.sql").write_text(_BASELINE, encoding="utf-8")
    return scripts


def _schema(path: Path) -> tuple[int, list[str]]:
    """Read a store's version and object names, as SQLite holds them.

    Args:
        path: The store file.

    Returns:
        ``(user_version, names of its tables)``.
    """
    conn = sqlite3.connect(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master ORDER BY name")]
    finally:
        conn.close()
    return version, names


def test_an_empty_store_takes_the_baseline(tmp_path: Path) -> None:
    """A new store is built by the one script, without a ``.bak`` (nothing to protect)."""
    store = tmp_path / "library.db"
    conn = sqlite3.connect(store)
    apply_migrations(conn, _dir(tmp_path))
    conn.close()

    assert _schema(store) == (19, ["thing"])
    assert not list(tmp_path.glob("*.bak"))


def test_a_store_at_the_baseline_is_left_alone(tmp_path: Path) -> None:
    """Opening a store already at the baseline's number runs nothing."""
    scripts = _dir(tmp_path)
    store = tmp_path / "library.db"
    conn = sqlite3.connect(store)
    apply_migrations(conn, scripts)
    conn.execute("INSERT INTO thing (id) VALUES (7)")
    conn.commit()
    apply_migrations(conn, scripts)
    assert conn.execute("SELECT id FROM thing").fetchall() == [(7,)]
    conn.close()


@pytest.mark.parametrize("version", [18, 1])
def test_a_store_below_the_baseline_is_refused_and_unchanged(tmp_path: Path, version: int) -> None:
    """A store made by the old chain is refused with its path and the two numbers; its bytes stay."""
    store = tmp_path / "library.db"
    conn = sqlite3.connect(store)
    conn.execute("CREATE TABLE old (id INTEGER)")
    conn.execute(f"PRAGMA user_version = {version}")
    conn.commit()
    conn.close()
    before = store.read_bytes()

    conn = sqlite3.connect(store)
    with pytest.raises(SqliteBaselineError) as raised:
        apply_migrations(conn, _dir(tmp_path))

    assert str(store) in str(raised.value)
    assert str(version) in str(raised.value)
    assert "19" in str(raised.value)
    assert store.read_bytes() == before
    assert _schema(store) == (version, ["old"])
    assert not list(tmp_path.glob("*.bak"))


def test_a_store_with_tables_and_no_version_is_refused(tmp_path: Path) -> None:
    """A file holding tables but a version 0 is neither empty nor at the baseline."""
    store = tmp_path / "library.db"
    conn = sqlite3.connect(store)
    conn.execute("CREATE TABLE stray (id INTEGER)")
    conn.commit()
    conn.close()

    conn = sqlite3.connect(store)
    with pytest.raises(SqliteBaselineError):
        apply_migrations(conn, _dir(tmp_path))

    assert _schema(store) == (0, ["stray"])


def test_a_store_above_the_baseline_is_refused_as_newer(tmp_path: Path) -> None:
    """A store at 24 is the newer-schema refusal, unchanged: the code does not know its tables."""
    store = tmp_path / "library.db"
    conn = sqlite3.connect(store)
    conn.execute("CREATE TABLE newer (id INTEGER)")
    conn.execute("PRAGMA user_version = 24")
    conn.commit()
    conn.close()
    before = store.read_bytes()

    conn = sqlite3.connect(store)
    with pytest.raises(SqliteSchemaNewerError):
        apply_migrations(conn, _dir(tmp_path))

    assert store.read_bytes() == before


def _with_later_migration(scripts: Path) -> Path:
    """Add the ordinary migration following the baseline to a baseline directory.

    Args:
        scripts: The directory holding ``019_baseline.sql``.

    Returns:
        The same directory, now holding ``020_more.sql`` too.
    """
    (scripts / "020_more.sql").write_text(
        "BEGIN TRANSACTION;\nCREATE TABLE more (id INTEGER PRIMARY KEY);\nPRAGMA user_version = 20;\nCOMMIT;\n",
        encoding="utf-8",
    )
    return scripts


def test_an_empty_store_takes_the_baseline_then_the_later_migrations(tmp_path: Path) -> None:
    """A new store takes the baseline, then each ordinary migration numbered above it."""
    store = tmp_path / "library.db"
    conn = sqlite3.connect(store)
    apply_migrations(conn, _with_later_migration(_dir(tmp_path)))
    conn.close()

    assert _schema(store) == (20, ["more", "thing"])


def test_a_store_at_the_baseline_takes_the_later_migrations(tmp_path: Path) -> None:
    """A store at 19 steps to 20: the baseline directory is still a chain above its own number."""
    scripts = _dir(tmp_path)
    store = tmp_path / "library.db"
    conn = sqlite3.connect(store)
    apply_migrations(conn, scripts)
    conn.close()
    _with_later_migration(scripts)

    conn = sqlite3.connect(store)
    apply_migrations(conn, scripts)
    conn.close()

    assert _schema(store) == (20, ["more", "thing"])


def test_a_store_between_the_baseline_and_the_head_is_not_refused(tmp_path: Path) -> None:
    """A store at 20 of a directory whose head is 21 is above the baseline: it is migrated, never refused."""
    scripts = _with_later_migration(_dir(tmp_path))
    (scripts / "021_last.sql").write_text(
        "BEGIN TRANSACTION;\nCREATE TABLE last (id INTEGER PRIMARY KEY);\nPRAGMA user_version = 21;\nCOMMIT;\n",
        encoding="utf-8",
    )
    store = tmp_path / "library.db"
    conn = sqlite3.connect(store)
    conn.execute("CREATE TABLE thing (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE more (id INTEGER PRIMARY KEY)")
    conn.execute("PRAGMA user_version = 20")
    conn.commit()
    conn.close()

    conn = sqlite3.connect(store)
    apply_migrations(conn, scripts)
    conn.close()

    assert _schema(store) == (21, ["last", "more", "thing"])

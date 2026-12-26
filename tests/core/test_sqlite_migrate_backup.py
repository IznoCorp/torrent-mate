"""The pre-migration ``.bak`` is a real SQLite backup, not a copy of the main file's bytes.

A raw copy after a WAL checkpoint holds every committed write only when the checkpoint ran to
its end; a reader pinning an older snapshot of the WAL stops it, and the copy then silently lacks
what the WAL still holds. The backup API reads through the WAL and so cannot.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from personalscraper.core.sqlite import _migrate as migrate_module
from personalscraper.core.sqlite import apply_migrations
from personalscraper.core.sqlite.errors import SqliteMigrationError

_CREATE = "BEGIN TRANSACTION;\nCREATE TABLE item (name TEXT NOT NULL);\nPRAGMA user_version = 1;\nCOMMIT;\n"
_ADD_COLUMN = "BEGIN TRANSACTION;\nALTER TABLE item ADD COLUMN note TEXT;\nPRAGMA user_version = 2;\nCOMMIT;\n"


def _scripts(dir_: Path, *, upto: int) -> Path:
    """Write the migration scripts 001 … *upto* into *dir_*.

    Args:
        dir_: The directory to create.
        upto: The highest script to write (1 or 2).

    Returns:
        The directory.
    """
    dir_.mkdir(exist_ok=True)
    (dir_ / "001_create.sql").write_text(_CREATE, encoding="utf-8")
    if upto >= 2:
        (dir_ / "002_add_column.sql").write_text(_ADD_COLUMN, encoding="utf-8")
    return dir_


def _wal_store_at_version_1(tmp_path: Path) -> tuple[Path, sqlite3.Connection]:
    """Create a WAL-mode store at schema 1, the way a live environment's store is.

    Args:
        tmp_path: Pytest temporary directory.

    Returns:
        The store's path and its writer connection (no busy wait: a blocked checkpoint answers at once).
    """
    db_path = tmp_path / "store.db"
    conn = sqlite3.connect(db_path, timeout=0)
    conn.execute("PRAGMA journal_mode = WAL")
    apply_migrations(conn, _scripts(tmp_path / "migrations", upto=1))
    return db_path, conn


def _backup_rows(bak_path: Path) -> list[str]:
    """Read the ``item`` rows of a backup file, opened on its own.

    Args:
        bak_path: The ``.pre-migration`` file.

    Returns:
        The names, in insertion order.
    """
    bak = sqlite3.connect(bak_path)
    try:
        return [name for (name,) in bak.execute("SELECT name FROM item ORDER BY rowid")]
    finally:
        bak.close()


def test_the_backup_holds_the_writes_a_pinned_reader_keeps_in_the_wal(tmp_path: Path) -> None:
    """A reader pinning the WAL stops the checkpoint: the backup still holds every committed row."""
    db_path, conn = _wal_store_at_version_1(tmp_path)
    reader = sqlite3.connect(db_path)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM item").fetchall()  # pins the WAL as it stands
    conn.executemany("INSERT INTO item (name) VALUES (?)", [("a",), ("b",), ("c",)])
    conn.commit()

    apply_migrations(conn, _scripts(tmp_path / "migrations", upto=2))
    reader.close()
    conn.close()

    assert _backup_rows(tmp_path / "store.db.pre-migration-2.bak") == ["a", "b", "c"]


def test_the_backup_is_a_whole_store_at_the_version_before_the_script(tmp_path: Path) -> None:
    """The ``.bak`` opens alone, passes the integrity check, and is the schema the script found."""
    db_path, conn = _wal_store_at_version_1(tmp_path)
    conn.execute("INSERT INTO item (name) VALUES ('kept')")
    conn.commit()

    apply_migrations(conn, _scripts(tmp_path / "migrations", upto=2))
    conn.close()

    # Looked at before the backup is opened: opening a WAL store is what makes its siblings.
    assert sorted(path.name for path in tmp_path.iterdir() if path.name.startswith("store.db.pre-migration")) == [
        "store.db.pre-migration-2.bak"
    ], "the backup leaves no temporary or WAL sibling behind"
    bak_path = tmp_path / "store.db.pre-migration-2.bak"
    bak = sqlite3.connect(bak_path)
    try:
        assert bak.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert bak.execute("PRAGMA user_version").fetchone() == (1,)
        assert [row[1] for row in bak.execute("PRAGMA table_info(item)")] == ["name"]
    finally:
        bak.close()


def test_a_backup_of_the_same_version_replaces_the_one_a_failed_attempt_left(tmp_path: Path) -> None:
    """The next attempt at a script snapshots the store as it is then, over the stale ``.bak``."""
    db_path, conn = _wal_store_at_version_1(tmp_path)
    stale = tmp_path / "store.db.pre-migration-2.bak"
    stale.write_bytes(b"left by an attempt that died halfway")
    conn.execute("INSERT INTO item (name) VALUES ('now')")
    conn.commit()

    apply_migrations(conn, _scripts(tmp_path / "migrations", upto=2))
    conn.close()

    assert _backup_rows(stale) == ["now"]


_FAILS_IN_ITS_TRANSACTION = (
    "BEGIN TRANSACTION;\nALTER TABLE item ADD COLUMN note TEXT;\nINSERT INTO missing VALUES (1);\n"
    "PRAGMA user_version = 2;\nCOMMIT;\n"
)
_FAILS_HALF_APPLIED = "ALTER TABLE item ADD COLUMN note TEXT;\nINSERT INTO missing VALUES (1);\n"


def _columns(conn: sqlite3.Connection) -> list[str]:
    """Name the columns of ``item`` as a connection reads them.

    Args:
        conn: The connection.

    Returns:
        The column names.
    """
    return [row[1] for row in conn.execute("PRAGMA table_info(item)")]


def test_a_script_that_fails_in_its_transaction_overwrites_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed script whose transaction rolled back leaves the store as it is: what another process wrote stays.

    The runner restored its snapshot by writing the backup's bytes over the store file, whatever the failure
    (BUGS.md, old row 917): a write another process of the environment committed after the snapshot was lost,
    though the rollback had already undone everything the script did.
    """
    db_path, conn = _wal_store_at_version_1(tmp_path)
    other = sqlite3.connect(db_path)
    snapshot = migrate_module._snapshot

    def snapshot_then_the_other_process_writes(source: sqlite3.Connection, bak_path: Path) -> None:
        """Take the snapshot, then commit a row as another process of the environment would."""
        snapshot(source, bak_path)
        other.execute("INSERT INTO item (name) VALUES ('written meanwhile')")
        other.commit()

    monkeypatch.setattr(migrate_module, "_snapshot", snapshot_then_the_other_process_writes)
    scripts = _scripts(tmp_path / "migrations", upto=1)
    (scripts / "002_fails.sql").write_text(_FAILS_IN_ITS_TRANSACTION, encoding="utf-8")

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, scripts)

    assert [name for (name,) in other.execute("SELECT name FROM item")] == ["written meanwhile"]
    assert _columns(other) == ["name"]
    assert other.execute("PRAGMA user_version").fetchone()[0] == 1
    other.close()


def test_a_half_applied_script_is_undone_for_a_process_that_holds_the_store_open(tmp_path: Path) -> None:
    """A script that committed part of itself is restored through SQLite, so every open connection reads the restore.

    The backup's bytes written over the main file left the WAL as it was: with another process holding the store
    open, the half-applied change was still what every reader saw, and the file beneath no longer matched its WAL.
    """
    db_path, conn = _wal_store_at_version_1(tmp_path)
    conn.execute("INSERT INTO item (name) VALUES ('kept')")
    conn.commit()
    other = sqlite3.connect(db_path)
    assert _columns(other) == ["name"]
    scripts = _scripts(tmp_path / "migrations", upto=1)
    (scripts / "002_fails.sql").write_text(_FAILS_HALF_APPLIED, encoding="utf-8")

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, scripts)

    assert _columns(other) == ["name"]
    assert [name for (name,) in other.execute("SELECT name FROM item")] == ["kept"]
    assert other.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    # The other process still writes the store it holds.
    other.execute("INSERT INTO item (name) VALUES ('after')")
    other.commit()
    other.close()
    fresh = sqlite3.connect(db_path)
    assert [name for (name,) in fresh.execute("SELECT name FROM item ORDER BY rowid")] == ["kept", "after"]
    fresh.close()


_ENDS_ITS_TRANSACTION_THEN_FAILS = (
    "BEGIN TRANSACTION;\nINSERT INTO item (name) VALUES ('of the script');\nROLLBACK;\n"
    "INSERT INTO missing VALUES (1);\n"
)
_FAILS_HALF_APPLIED_ROWS_ONLY = "UPDATE item SET name = 'changed';\nINSERT INTO missing VALUES (1);\n"


def test_a_script_whose_transaction_was_ended_with_nothing_committed_overwrites_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure that finds no transaction open and nothing committed restores nothing: another process's write stays.

    SQLite ends a transaction itself on a full disk or an I/O error; the connection is then outside any
    transaction with nothing of the script in the store, the state this script reaches by rolling back before
    it fails. The runner took « no transaction open » for « committed part of itself » and copied the whole
    snapshot back over what another process had committed since.
    """
    db_path, conn = _wal_store_at_version_1(tmp_path)
    other = sqlite3.connect(db_path)
    snapshot = migrate_module._snapshot

    def snapshot_then_the_other_process_writes(source: sqlite3.Connection, bak_path: Path) -> None:
        """Take the snapshot, then commit a row as another process of the environment would."""
        snapshot(source, bak_path)
        other.execute("INSERT INTO item (name) VALUES ('written meanwhile')")
        other.commit()

    monkeypatch.setattr(migrate_module, "_snapshot", snapshot_then_the_other_process_writes)
    scripts = _scripts(tmp_path / "migrations", upto=1)
    (scripts / "002_fails.sql").write_text(_ENDS_ITS_TRANSACTION_THEN_FAILS, encoding="utf-8")

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, scripts)

    assert [name for (name,) in other.execute("SELECT name FROM item")] == ["written meanwhile"]
    other.close()


def test_a_script_that_committed_rows_only_is_still_undone(tmp_path: Path) -> None:
    """A script that committed a change of rows, the schema untouched, is restored from the snapshot."""
    db_path, conn = _wal_store_at_version_1(tmp_path)
    conn.execute("INSERT INTO item (name) VALUES ('kept')")
    conn.commit()
    scripts = _scripts(tmp_path / "migrations", upto=1)
    (scripts / "002_fails.sql").write_text(_FAILS_HALF_APPLIED_ROWS_ONLY, encoding="utf-8")

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, scripts)

    fresh = sqlite3.connect(db_path)
    assert [name for (name,) in fresh.execute("SELECT name FROM item")] == ["kept"]
    fresh.close()


class _StoreMigrationError(Exception):
    """Stands for the error a store builds from the failed version (``error_factory``)."""


def test_a_restore_that_fails_closes_the_connection_and_raises_the_migration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restore refused by SQLite (a full disk) leaves the caller the migration's error and a closed connection.

    The raw ``sqlite3`` error escaped the failure path: the store's own error was never built and the
    connection stayed open, against what the runner promises on every failure.
    """
    db_path, conn = _wal_store_at_version_1(tmp_path)
    scripts = _scripts(tmp_path / "migrations", upto=1)
    (scripts / "002_fails.sql").write_text(_FAILS_HALF_APPLIED, encoding="utf-8")

    def restore_refused(target: sqlite3.Connection, bak_path: Path) -> None:
        """Fail as SQLite does when the disk is full."""
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(migrate_module, "_restore", restore_refused)

    with pytest.raises(_StoreMigrationError) as raised:
        apply_migrations(conn, scripts, error_factory=lambda version: _StoreMigrationError(version))

    assert raised.value.args == (2,)
    assert "no such table: missing" in str(raised.value.__cause__), "the script's failure stays the cause"
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    assert (tmp_path / "store.db.pre-migration-2.bak").exists(), "the backup is kept for the owner"

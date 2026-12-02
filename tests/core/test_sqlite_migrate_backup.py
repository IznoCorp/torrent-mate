"""The pre-migration ``.bak`` is a real SQLite backup, not a copy of the main file's bytes.

A raw copy after a WAL checkpoint holds every committed write only when the checkpoint ran to
its end; a reader pinning an older snapshot of the WAL stops it, and the copy then silently lacks
what the WAL still holds. The backup API reads through the WAL and so cannot.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from personalscraper.core.sqlite import apply_migrations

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

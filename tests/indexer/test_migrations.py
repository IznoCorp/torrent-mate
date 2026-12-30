"""Unit tests for personalscraper.indexer.db.apply_migrations on ``library.db``'s baseline.

``library.db`` is the index alone (k9 P17a, DESIGN § 2.6): its migration directory holds one script,
``019_baseline.sql``, in place of the chain 001–018. The run history, the scraping decisions and the
destructive journal live in ``app.db`` (``tests/unit/app/store/test_migration_027.py``).

Covers:
- A fresh store takes the baseline: version 19, the index's tables, its ``schema_version`` row.
- Idempotence (a second apply is a no-op).
- Schema identity: a store made by the baseline has the schema the old chain left at its head (18),
  less the three tables that moved, their indexes, ``_migration_007_changes`` and the unique index on
  ``(title, kind, year)`` (K2).
- Failure rollback: a malformed migration after the baseline raises ``IndexerMigrationError`` and restores the store.
- A store written by a newer code is refused and left untouched.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import SqliteSchemaNewerError
from personalscraper.indexer.db import IndexerMigrationError, apply_migrations, open_db

# ---------------------------------------------------------------------------
# Paths to real migration artefacts
# ---------------------------------------------------------------------------

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"
FIXTURES_DIR = Path(__file__).parent / "migration_fixtures"

# The version the baseline stands at.
_HEAD_VERSION = 22

# Expected tables of the baseline: the index alone.
_EXPECTED_TABLES = {
    "disk",
    "path",
    "unidentified_folder",
    "unread_video",
    "media_item",
    "item_attribute",
    "season",
    "episode",
    "media_release",
    "media_file",
    "media_stream",
    "item_issue",
    "index_outbox",
    "pending_op",
    "repair_queue",
    "scan_run",
    "scan_event",
    "deleted_item",
    "schema_version",
}

# What moved to app.db, or went (K2), and so is in no store made by the baseline.
_GONE_TABLES = {"pipeline_run", "scrape_decision", "destructive_op", "_migration_007_changes"}


def dump_schema(conn: sqlite3.Connection) -> str:
    """Return a deterministic string representation of the database schema.

    Queries ``sqlite_master`` for all objects (tables, indexes, triggers,
    views), sorts the results, and joins them into a single string.  Used for
    structural equality assertions between two databases that should have
    arrived at the same schema via different paths.

    Args:
        conn: An open :class:`sqlite3.Connection`.

    Returns:
        A sorted, newline-joined string of ``(type, name, sql)`` rows from
        ``sqlite_master``, excluding auto-generated ``sqlite_*`` internals.
    """
    rows = conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    return "\n".join(f"{r[0]}|{r[1]}|{r[2]}" for r in rows)


def _table_names(conn: sqlite3.Connection) -> set[str]:
    """Return the set of user table names in *conn*.

    Args:
        conn: An open :class:`sqlite3.Connection`.

    Returns:
        A set of table name strings (excludes ``sqlite_*`` system tables).
    """
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
    return {r[0] for r in rows}


def _user_version(conn: sqlite3.Connection) -> int:
    """Return the current ``PRAGMA user_version`` of *conn*.

    Args:
        conn: An open :class:`sqlite3.Connection`.

    Returns:
        The integer schema version stored in the DB header.
    """
    return conn.execute("PRAGMA user_version").fetchone()[0]  # type: ignore[no-any-return]


# ---------------------------------------------------------------------------
# Test: the baseline on a fresh store
# ---------------------------------------------------------------------------


class TestBaseline:
    """A fresh ``library.db`` takes the baseline script, then the migrations after it."""

    def test_user_version_is_the_last_script_s(self, tmp_path: Path) -> None:
        """After applying the directory, PRAGMA user_version is the highest script's number."""
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        assert _user_version(conn) == _HEAD_VERSION

    def test_the_directory_holds_the_baseline_and_what_came_after(self) -> None:
        """P17a replaces the chain: ``019_baseline.sql``, then one script a change."""
        assert sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql")) == [
            "019_baseline.sql",
            "020_unidentified_folder.sql",
            "021_unread_video.sql",
            "022_track_title.sql",
        ]

    def test_all_tables_present(self, tmp_path: Path) -> None:
        """The index's tables exist, and none of the three that moved."""
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        assert _table_names(conn) == _EXPECTED_TABLES

    def test_schema_version_row_exists(self, tmp_path: Path) -> None:
        """The ``schema_version`` audit table holds one row per number up to the last script's."""
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        rows = conn.execute("SELECT version FROM schema_version ORDER BY version").fetchall()
        assert rows == [(number,) for number in range(1, _HEAD_VERSION + 1)]

    def test_no_build_leaves_a_snapshot_behind(self, tmp_path: Path) -> None:
        """A new store has nothing to protect: no ``.bak`` is written."""
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        assert list(tmp_path.glob("*.bak")) == []

    def test_second_call_does_not_change_version(self, tmp_path: Path) -> None:
        """user_version stays the last script's after a second apply_migrations call."""
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        apply_migrations(conn, MIGRATIONS_DIR)
        assert _user_version(conn) == _HEAD_VERSION

    def test_second_call_does_not_change_table_set(self, tmp_path: Path) -> None:
        """Table set is identical after the second apply_migrations call."""
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        tables_after_first = _table_names(conn)
        apply_migrations(conn, MIGRATIONS_DIR)
        assert _table_names(conn) == tables_after_first


# ---------------------------------------------------------------------------
# Test: schema identity with the old chain's head
# ---------------------------------------------------------------------------


def _normalised(sql: str | None) -> str:
    """Return a statement without identifier quoting, which SQLite adds when a table is renamed.

    Args:
        sql: The ``sqlite_master`` statement, or ``None`` for an automatic index.

    Returns:
        The statement with its double quotes removed.
    """
    return (sql or "").replace('"', "")


class TestSchemaIdentity:
    """The baseline builds the schema the old chain 001–018 left, less what moved or went."""

    def test_baseline_schema_is_the_chains_head_minus_what_left(self, tmp_path: Path) -> None:
        """Every object of the chain's head that stayed is in the baseline, byte for byte; nothing is added.

        The fixture is ``sqlite_master`` of a store the chain made at 18, less the three tables, their
        indexes, ``_migration_007_changes`` and ``idx_item_title_kind_year``.
        """
        baseline = tmp_path / "baseline"
        baseline.mkdir()
        shutil.copy(MIGRATIONS_DIR / "019_baseline.sql", baseline)
        expected = json.loads((FIXTURES_DIR / "index_schema_at_18.json").read_text(encoding="utf-8"))
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, baseline)
        rows = conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()

        actual = [{"type": t, "name": n, "table": tb, "sql": _normalised(s)} for t, n, tb, s in rows]

        assert actual == expected

    def test_no_object_of_what_left_remains(self, tmp_path: Path) -> None:
        """No table, index or trigger of the three tables, ``_migration_007_changes`` or the unique key is left."""
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        rows = conn.execute("SELECT name, tbl_name FROM sqlite_master").fetchall()
        assert [name for name, table in rows if table in _GONE_TABLES] == []
        assert "idx_item_title_kind_year" not in {name for name, _ in rows}

    def test_two_films_of_the_same_title_and_year_are_two_rows(self, tmp_path: Path) -> None:
        """K2: ``UNIQUE(title, kind, year)`` is gone, the identity is the external ids."""
        conn = open_db(tmp_path / "lib.db", event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        for tmdb in (11, 22):
            conn.execute(
                "INSERT INTO media_item (kind, title, title_sort, year, category_id, external_ids_json,"
                " date_created, date_modified, is_locked, preferred_lang)"
                " VALUES ('movie', 'Dune', 'Dune', 1984, 'movies', ?, 1, 1, 0, 'fr')",
                (json.dumps({"tmdb": tmdb}),),
            )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM media_item WHERE title = 'Dune'").fetchone()[0] == 2


# ---------------------------------------------------------------------------
# Test: failure rollback
# ---------------------------------------------------------------------------


class TestApplyMigrationsFailureRollback:
    """A failing migration script triggers IndexerMigrationError and restores DB state.

    Test setup:
    - Apply the real scripts first (via MIGRATIONS_DIR) to reach version 22.
    - Build a ``mig_dir`` with two scripts: ``023_noop.sql`` (valid) and ``999_bad.sql``
      (malformed). Both are processed in a single ``apply_migrations(conn, mig_dir)``
      call: ``023`` succeeds (version -> 23, ``noop`` table created), then the snapshot
      is taken just before ``999``, ``999`` fails, the DB is restored from that snapshot
      (preserving ``noop``), and ``IndexerMigrationError(999)`` is raised.
    """

    def _setup_db_and_mig_dir(self, tmp_path: Path) -> tuple[Path, sqlite3.Connection, Path]:
        """Create a seeded DB at the head and a mig_dir with 023_noop + 999_bad.

        Args:
            tmp_path: Pytest-provided temporary directory.

        Returns:
            A tuple of ``(db_path, conn, mig_dir)`` ready for the rollback scenario.
        """
        mig_dir = tmp_path / "migrations"
        mig_dir.mkdir()
        (mig_dir / "023_noop.sql").write_text(
            "CREATE TABLE noop (id INTEGER PRIMARY KEY);\nPRAGMA user_version = 23;\n",
            encoding="utf-8",
        )
        (mig_dir / "999_bad.sql").write_text("CREATE TABLE foo (BAD SQL;", encoding="utf-8")
        db_path = tmp_path / "lib.db"
        conn = open_db(db_path, event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        return db_path, conn, mig_dir

    def test_bad_migration_raises_indexer_migration_error(self, tmp_path: Path) -> None:
        """IndexerMigrationError is raised with version=999 when migration 999 is malformed."""
        _, conn, mig_dir = self._setup_db_and_mig_dir(tmp_path)

        with pytest.raises(IndexerMigrationError) as exc_info:
            apply_migrations(conn, mig_dir)

        assert exc_info.value.version == 999

    def test_backup_file_created_before_failing_migration(self, tmp_path: Path) -> None:
        """A .pre-migration-999.bak snapshot is created before the failing migration is attempted."""
        db_path, conn, mig_dir = self._setup_db_and_mig_dir(tmp_path)

        with pytest.raises(IndexerMigrationError):
            apply_migrations(conn, mig_dir)

        bak_path = db_path.parent / f"{db_path.name}.pre-migration-999.bak"
        assert bak_path.exists(), f"Expected backup at {bak_path} but it does not exist"

    def test_db_restored_no_foo_table_after_rollback(self, tmp_path: Path) -> None:
        """After rollback, the ``foo`` table from the malformed migration does not exist.

        The snapshot for version 999 is taken after 023 has been applied (``noop`` exists).
        """
        db_path, conn, mig_dir = self._setup_db_and_mig_dir(tmp_path)

        with pytest.raises(IndexerMigrationError):
            apply_migrations(conn, mig_dir)

        conn2 = open_db(db_path, event_bus=EventBus())
        tables = _table_names(conn2)
        assert "foo" not in tables, "foo table should not exist after rollback"
        assert "noop" in tables, "noop table from migration 022 should be preserved in snapshot"


# ---------------------------------------------------------------------------
# Test: a library.db written by a newer code is refused
# ---------------------------------------------------------------------------


class TestLibraryNewerThanCode:
    """A ``library.db`` whose ``user_version`` is past the last indexer migration is not migrated."""

    def test_refused_and_left_untouched(self, tmp_path: Path) -> None:
        """``SqliteSchemaNewerError`` is raised and the store keeps its version, with no new ``.bak``."""
        db_path = tmp_path / "library.db"
        conn = open_db(db_path, event_bus=EventBus())
        apply_migrations(conn, MIGRATIONS_DIR)
        newer = max(int(path.name.split("_")[0]) for path in MIGRATIONS_DIR.glob("*.sql")) + 1
        conn.execute(f"PRAGMA user_version = {newer}")
        schema_before = dump_schema(conn)
        baks_before = sorted(tmp_path.glob("*.bak"))

        with pytest.raises(SqliteSchemaNewerError):
            apply_migrations(conn, MIGRATIONS_DIR)

        assert sorted(tmp_path.glob("*.bak")) == baks_before
        reopened = open_db(db_path, event_bus=EventBus())
        assert _user_version(reopened) == newer
        assert dump_schema(reopened) == schema_before
        reopened.close()

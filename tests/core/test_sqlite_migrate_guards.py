"""Guards of the core migration runner, ``personalscraper.core.sqlite._migrate.apply_migrations``.

Covers:
- A store whose ``PRAGMA user_version`` is HIGHER than the code's highest migration is refused:
  a typed error, nothing migrated, nothing written, ``store.schema_newer_than_code`` logged.
- A script that fails inside its transaction leaves the schema, ``user_version`` and the
  pre-migration ``.bak`` as they were before it.
- Every migration script of the three stores runs inside one explicit transaction, the
  version bump included (legacy scripts already applied everywhere are listed by name).
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from personalscraper.core.sqlite import (
    SqliteMigrationError,
    SqliteSchemaNewerError,
    apply_migrations,
    open_db,
    refuse_newer_schema,
)

_PACKAGE_DIR = Path(__file__).parent.parent.parent / "personalscraper"

#: The migration directories of the three stores (library.db, acquire.db, app.db).
_MIGRATION_DIRS = {
    "indexer": _PACKAGE_DIR / "indexer" / "migrations",
    "acquire": _PACKAGE_DIR / "acquire" / "migrations",
    "app": _PACKAGE_DIR / "app" / "store" / "migrations",
}


def _write_scripts(dir_: Path, scripts: dict[str, str]) -> Path:
    """Write migration scripts into *dir_*.

    Args:
        dir_: The directory to create.
        scripts: File name → SQL text.

    Returns:
        The directory.
    """
    dir_.mkdir()
    for name, sql in scripts.items():
        (dir_ / name).write_text(sql, encoding="utf-8")
    return dir_


def _schema(conn: sqlite3.Connection) -> list[tuple[str, str, str | None]]:
    """Return the store's schema as sorted ``(type, name, sql)`` rows.

    Args:
        conn: An open connection.

    Returns:
        Every non-internal ``sqlite_master`` row.
    """
    return conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()


def _user_version(conn: sqlite3.Connection) -> int:
    """Return the store's ``PRAGMA user_version``.

    Args:
        conn: An open connection.

    Returns:
        The schema version in the header.
    """
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _statements(sql: str) -> list[str]:
    """Split a migration script into its top-level statements, comments stripped.

    Args:
        sql: The script text.

    Returns:
        Each complete statement, whitespace-normalised and upper-cased.
    """
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            text = " ".join(re.sub(r"--[^\n]*", "", buffer).split())
            if text:
                statements.append(text.upper())
            buffer = ""
    return statements


class TestSchemaNewerThanCode:
    """A store written by a newer code is refused before anything touches it."""

    def _newer_store(self, tmp_path: Path) -> tuple[Path, Path]:
        """Build a store at version 5 and a migration directory that knows up to 3.

        Args:
            tmp_path: The test's temporary directory.

        Returns:
            ``(db_path, migrations_dir)``.
        """
        db_path = tmp_path / "store.db"
        with sqlite3.connect(db_path) as seed:
            seed.execute("CREATE TABLE kept (id INTEGER PRIMARY KEY)")
            seed.execute("PRAGMA user_version = 5")
        seed.close()
        migrations = _write_scripts(
            tmp_path / "migrations",
            {
                "001_a.sql": "CREATE TABLE a (id INTEGER);\nPRAGMA user_version = 1;\n",
                "002_b.sql": "CREATE TABLE b (id INTEGER);\nPRAGMA user_version = 2;\n",
                "003_c.sql": "CREATE TABLE c (id INTEGER);\nPRAGMA user_version = 3;\n",
            },
        )
        return db_path, migrations

    def test_refused_with_a_typed_error(self, tmp_path: Path) -> None:
        """A store at 5 under a code that knows 3 raises ``SqliteSchemaNewerError``."""
        db_path, migrations = self._newer_store(tmp_path)
        conn = sqlite3.connect(db_path, isolation_level=None)

        with pytest.raises(SqliteSchemaNewerError) as raised:
            apply_migrations(conn, migrations)

        assert isinstance(raised.value, SqliteMigrationError)
        assert "5" in str(raised.value) and "3" in str(raised.value)

    def test_the_typed_error_wins_over_the_error_factory(self, tmp_path: Path) -> None:
        """A store's ``error_factory`` builds « migration N failed »; a newer schema is not that."""
        db_path, migrations = self._newer_store(tmp_path)
        conn = sqlite3.connect(db_path, isolation_level=None)

        with pytest.raises(SqliteSchemaNewerError):
            apply_migrations(conn, migrations, error_factory=lambda version: ValueError(version))

    def test_nothing_is_migrated_nor_written(self, tmp_path: Path) -> None:
        """The file's bytes are unchanged, no table was added and no ``.bak`` was taken."""
        db_path, migrations = self._newer_store(tmp_path)
        before = db_path.read_bytes()
        conn = sqlite3.connect(db_path, isolation_level=None)

        with pytest.raises(SqliteSchemaNewerError):
            apply_migrations(conn, migrations)

        assert db_path.read_bytes() == before
        assert list(tmp_path.glob("*.bak")) == []
        with sqlite3.connect(db_path) as check:
            assert _user_version(check) == 5
            assert [row[1] for row in _schema(check)] == ["kept"]
        check.close()

    def test_the_connection_is_closed(self, tmp_path: Path) -> None:
        """The refused connection is closed, like on every other failure path of the runner."""
        db_path, migrations = self._newer_store(tmp_path)
        conn = sqlite3.connect(db_path, isolation_level=None)

        with pytest.raises(SqliteSchemaNewerError):
            apply_migrations(conn, migrations)

        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    def test_the_refusal_is_logged(self, tmp_path: Path, logged_events) -> None:  # type: ignore[no-untyped-def]
        """``store.schema_newer_than_code`` names the path, the found and the known versions."""
        db_path, migrations = self._newer_store(tmp_path)
        conn = sqlite3.connect(db_path, isolation_level=None)

        with logged_events() as events, pytest.raises(SqliteSchemaNewerError):
            apply_migrations(conn, migrations)

        refusals = [event for event in events if event["event"] == "store.schema_newer_than_code"]
        assert len(refusals) == 1
        assert refusals[0]["path"] == str(db_path.resolve())
        assert refusals[0]["found"] == 5
        assert refusals[0]["known"] == 3
        assert refusals[0]["log_level"] == "error"

    def test_a_store_at_the_code_version_opens(self, tmp_path: Path) -> None:
        """Equal versions are the steady state: a no-op, no refusal."""
        db_path, migrations = self._newer_store(tmp_path)
        (migrations / "005_e.sql").write_text("PRAGMA user_version = 5;\n", encoding="utf-8")
        conn = sqlite3.connect(db_path, isolation_level=None)

        apply_migrations(conn, migrations)

        assert _user_version(conn) == 5
        conn.close()


class TestRefuseNewerSchema:
    """The check a raw writer connection runs before it writes, shared with the migration runner."""

    def test_a_newer_store_is_refused_closed_and_logged(self, tmp_path: Path, logged_events) -> None:  # type: ignore[no-untyped-def]
        """A store at 5 under a code that knows 3: typed error, connection closed, one event."""
        db_path, migrations = TestSchemaNewerThanCode()._newer_store(tmp_path)
        conn = sqlite3.connect(db_path, isolation_level=None)

        with logged_events() as events, pytest.raises(SqliteSchemaNewerError):
            refuse_newer_schema(conn, migrations)

        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
        refusals = [event for event in events if event["event"] == "store.schema_newer_than_code"]
        assert [(r["path"], r["found"], r["known"]) for r in refusals] == [(str(db_path.resolve()), 5, 3)]

    @pytest.mark.parametrize("version", [0, 3])
    def test_a_store_the_code_knows_is_left_open(self, tmp_path: Path, version: int) -> None:
        """A store at or below the code's highest migration passes and stays usable.

        Args:
            tmp_path: The test's temporary directory.
            version: The store's ``user_version``.
        """
        db_path, migrations = TestSchemaNewerThanCode()._newer_store(tmp_path)
        conn = sqlite3.connect(db_path, isolation_level=None)
        conn.execute(f"PRAGMA user_version = {version}")

        refuse_newer_schema(conn, migrations)

        assert _user_version(conn) == version
        conn.close()


class TestFailedScriptLeavesTheStoreAsBefore:
    """A script that fails mid-way inside its transaction changes nothing, its ``.bak`` included."""

    def test_schema_version_and_bak_intact(self, tmp_path: Path) -> None:
        """The failing 002 leaves schema and version at 001, and its ``.bak`` is the state before it."""
        migrations = _write_scripts(
            tmp_path / "migrations",
            {"001_a.sql": "BEGIN TRANSACTION;\nCREATE TABLE a (id INTEGER);\nPRAGMA user_version = 1;\nCOMMIT;\n"},
        )
        db_path = tmp_path / "store.db"
        conn = open_db(db_path)
        apply_migrations(conn, migrations)
        before_schema = _schema(conn)
        (migrations / "002_b.sql").write_text(
            "BEGIN TRANSACTION;\nCREATE TABLE b (id INTEGER);\nALTER TABLE a ADD COLUMN x TEXT;\n"
            "INSERT INTO missing_table VALUES (1);\nPRAGMA user_version = 2;\nCOMMIT;\n",
            encoding="utf-8",
        )

        with pytest.raises(SqliteMigrationError):
            apply_migrations(conn, migrations)

        bak_path = tmp_path / "store.db.pre-migration-2.bak"
        assert bak_path.exists()
        reopened = open_db(db_path)
        assert _user_version(reopened) == 1
        assert _schema(reopened) == before_schema
        reopened.close()
        with sqlite3.connect(bak_path) as bak:
            assert _user_version(bak) == 1
            assert _schema(bak) == before_schema
        bak.close()


class TestFailedScriptRestoresThePreFailureBytes:
    """A failed script's ``.bak`` is the store before it, and the restore puts its content back."""

    def test_bak_holds_the_pre_failure_store_and_the_store_is_restored_from_it(self, tmp_path: Path) -> None:
        """A script that half-applies (auto-committed DDL, then an error) leaves no trace once restored.

        The script is deliberately non-transactional: its first statement is committed before the
        second fails, so only the restore from the ``.bak`` can put the store back.
        """
        migrations = _write_scripts(
            tmp_path / "migrations",
            {"001_a.sql": "BEGIN TRANSACTION;\nCREATE TABLE a (id INTEGER);\nPRAGMA user_version = 1;\nCOMMIT;\n"},
        )
        db_path = tmp_path / "store.db"
        conn = sqlite3.connect(db_path, isolation_level=None)  # rollback journal: the file holds every write
        apply_migrations(conn, migrations)
        conn.execute("INSERT INTO a VALUES (7)")
        before = db_path.read_bytes()
        (migrations / "002_b.sql").write_text(
            "CREATE TABLE b (id INTEGER);\nINSERT INTO missing_table VALUES (1);\nPRAGMA user_version = 2;\n",
            encoding="utf-8",
        )

        with pytest.raises(SqliteMigrationError):
            apply_migrations(conn, migrations)

        # The .bak is a SQLite backup, and the restore copies it back through SQLite (never by writing
        # over the file): the same store but not the same bytes (the header's change counter
        # differs), so the three are compared by content: schema and rows.
        (tmp_path / "before.db").write_bytes(before)
        contents = []
        for path in (tmp_path / "before.db", tmp_path / "store.db.pre-migration-2.bak", db_path):
            with sqlite3.connect(path) as opened:
                contents.append(
                    (
                        opened.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY name").fetchall(),
                        opened.execute("SELECT id FROM a").fetchall(),
                    )
                )
        assert contents[1] == contents[0]
        assert contents[2] == contents[0]


@pytest.mark.parametrize(
    "script",
    [
        pytest.param(path, id=f"{store}/{path.name}")
        for store, dir_ in _MIGRATION_DIRS.items()
        for path in sorted(dir_.glob("*.sql"))
    ],
)
def test_every_migration_runs_inside_one_transaction(script: Path) -> None:
    """Every statement but the ``foreign_keys`` toggles sits between one BEGIN and its COMMIT.

    ``executescript`` auto-commits each statement outside an explicit transaction: a crash
    mid-script leaves a half-applied schema, which the next attempt snapshots into its ``.bak``.
    ``PRAGMA foreign_keys`` is a no-op inside a transaction, so its toggles sit outside it.

    Args:
        script: A migration script of one of the three stores.
    """
    statements = [
        statement
        for statement in _statements(script.read_text(encoding="utf-8"))
        if not statement.startswith("PRAGMA FOREIGN_KEYS") and not statement.startswith("PRAGMA FOREIGN_KEY_CHECK")
    ]

    assert statements[0] in {"BEGIN;", "BEGIN TRANSACTION;", "BEGIN IMMEDIATE;", "BEGIN IMMEDIATE TRANSACTION;"}
    assert statements[-1] in {"COMMIT;", "COMMIT TRANSACTION;", "END;", "END TRANSACTION;"}
    assert statements[-2].startswith("PRAGMA USER_VERSION")


class TestNumbering:
    """A script the runner would skip in silence is refused, at boot or in CI (BUGS.md, old row 926)."""

    def test_two_scripts_sharing_a_number_are_refused_before_anything_is_applied(self, tmp_path: Path) -> None:
        """The runner applied the first of two scripts sharing a number and skipped the second, saying nothing."""
        migrations = _write_scripts(
            tmp_path / "migrations",
            {
                "001_a.sql": "BEGIN;\nCREATE TABLE a (id INTEGER);\nPRAGMA user_version = 1;\nCOMMIT;\n",
                "002_b.sql": "BEGIN;\nCREATE TABLE b (id INTEGER);\nPRAGMA user_version = 2;\nCOMMIT;\n",
                "002_c.sql": "BEGIN;\nCREATE TABLE c (id INTEGER);\nPRAGMA user_version = 2;\nCOMMIT;\n",
            },
        )
        db_path = tmp_path / "store.db"
        conn = sqlite3.connect(db_path)

        with pytest.raises(SqliteMigrationError, match="002_b.sql.*002_c.sql"):
            apply_migrations(conn, migrations)

        with sqlite3.connect(db_path) as opened:
            assert opened.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0

    @pytest.mark.parametrize("store", sorted(_MIGRATION_DIRS))
    def test_every_store_s_scripts_are_numbered_one_by_one(self, store: str) -> None:
        """No gap in any of the three stores: a script merged after a higher number would be skipped on a store past it.

        A pull request that takes a number while a lower one is still open leaves a gap, and is red here until
        the lower one merges: the numbers merge in order.

        Args:
            store: The store whose directory is read.
        """
        numbers = sorted(int(path.name.split("_")[0]) for path in _MIGRATION_DIRS[store].glob("*.sql"))
        assert numbers == list(range(numbers[0], numbers[0] + len(numbers))), numbers

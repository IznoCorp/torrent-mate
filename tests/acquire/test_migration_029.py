"""Migration 029: obligation facts, tracker observations and tracker health (K5 P1, additive).

Covers the script on a fresh store and on a 028 store (rows kept, the new columns NULL), the
columns the DESIGN § 2.2 / § 2.3 / § 2.4 name, and the CHECK constraints that refuse an unknown
``satisfied_by`` / ``released_by`` / ``disabled_reason`` (or a ratio-infinite flag that is not 0/1).
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.core.sqlite import apply_migrations, open_db

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"

_NEW_OBLIGATION_COLUMNS = {
    "satisfied_by",
    "released_by",
    "breach_seen_at",
    "cross_seed_of",
    "observed_ratio",
    "observed_seed_time_s",
    "observed_at",
}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    """Return a table's column names.

    Args:
        conn: An open connection.
        table: The table to describe.

    Returns:
        The column names.
    """
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}  # noqa: S608 — a test literal


def _insert_obligation(conn: sqlite3.Connection, **extra: object) -> None:
    """Insert one obligation row, the columns of ``extra`` added to the mandatory ones.

    Args:
        conn: A migrated connection.
        **extra: More columns, by name.
    """
    values: dict[str, object] = {
        "info_hash": "a" * 40,
        "source_tracker": "c411",
        "min_seed_time_s": 100,
        "min_ratio": 1.0,
        "added_at": 1,
    }
    values.update(extra)
    names = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO seed_obligation ({names}) VALUES ({marks})", tuple(values.values()))  # noqa: S608 — test literal


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """Yield a fully migrated acquire connection, opened as the store opens it.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        A connection with ``foreign_keys=ON`` and every migration applied.
    """
    connection = open_db(tmp_path / "acquire.db")
    apply_migrations(connection, MIGRATIONS_DIR)
    try:
        yield connection
    finally:
        connection.close()


class TestFreshStore:
    """029 applied on a fresh store."""

    def test_version_is_recorded(self, conn: sqlite3.Connection) -> None:
        """The marker row is written and user_version reaches 29."""
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 29
        assert conn.execute("SELECT 1 FROM schema_version WHERE version = 29").fetchone() is not None

    def test_seed_obligation_gains_the_fact_columns(self, conn: sqlite3.Connection) -> None:
        """The seven columns of DESIGN § 2.3 exist."""
        assert _NEW_OBLIGATION_COLUMNS <= _columns(conn, "seed_obligation")

    def test_tracker_observation_columns(self, conn: sqlite3.Connection) -> None:
        """The observation table carries the account's figures of DESIGN § 2.2."""
        assert _columns(conn, "tracker_observation") == {
            "tracker",
            "observed_at",
            "uploaded_bytes",
            "downloaded_bytes",
            "ratio",
            "ratio_infinite",
            "bonus",
            "hnr_count",
        }

    def test_tracker_observation_primary_key_is_tracker_and_instant(self, conn: sqlite3.Connection) -> None:
        """Two observations of one tracker at one instant collide; at two instants they do not."""
        insert = (
            "INSERT INTO tracker_observation (tracker, observed_at, uploaded_bytes, downloaded_bytes) "
            "VALUES (?, ?, 1, 1)"
        )
        conn.execute(insert, ("c411", 10))
        conn.execute(insert, ("c411", 11))
        conn.execute(insert, ("draupnirr", 10))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, ("c411", 10))

    def test_tracker_health_columns(self, conn: sqlite3.Connection) -> None:
        """The health table carries what DESIGN § 2.4 records."""
        assert _columns(conn, "tracker_health") == {
            "tracker",
            "reachable",
            "unreachable_since",
            "last_ok_at",
            "last_failure_at",
            "failure_kind",
            "auth_failures",
            "first_auth_failure_at",
            "disabled_reason",
            "disabled_message",
            "disabled_since",
            "ratio_alerted_at",
            "updated_at",
        }

    def test_a_new_obligation_has_every_fact_null(self, conn: sqlite3.Connection) -> None:
        """An obligation written the old way leaves the new columns NULL."""
        _insert_obligation(conn)
        row = conn.execute(
            "SELECT satisfied_by, released_by, breach_seen_at, cross_seed_of, observed_ratio, "
            "observed_seed_time_s, observed_at FROM seed_obligation"
        ).fetchone()
        assert tuple(row) == (None,) * 7


class TestFrom028:
    """029 applied on a store migrated to 028."""

    def test_a_028_store_keeps_its_rows_with_the_new_columns_null(self, tmp_path: Path) -> None:
        """Additive: an obligation written at 028 survives, its new columns NULL."""
        partial = tmp_path / "migrations"
        partial.mkdir()
        for script in MIGRATIONS_DIR.glob("*.sql"):
            if int(script.name.split("_", 1)[0]) <= 28:
                shutil.copy(script, partial / script.name)
        connection = open_db(tmp_path / "acquire.db")
        apply_migrations(connection, partial)
        _insert_obligation(connection, satisfied_at=50, absent_since=40)
        connection.commit()
        assert "satisfied_by" not in _columns(connection, "seed_obligation")
        assert connection.execute("SELECT name FROM sqlite_master WHERE name = 'tracker_health'").fetchone() is None

        apply_migrations(connection, MIGRATIONS_DIR)

        row = connection.execute(
            "SELECT info_hash, satisfied_at, absent_since, satisfied_by, released_by, breach_seen_at, "
            "cross_seed_of, observed_ratio, observed_seed_time_s, observed_at FROM seed_obligation"
        ).fetchone()
        assert tuple(row) == ("a" * 40, 50, 40, None, None, None, None, None, None, None)
        assert connection.execute("SELECT COUNT(*) FROM tracker_observation").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM tracker_health").fetchone()[0] == 0
        connection.close()


class TestChecks:
    """The CHECK constraints name the codes the engine writes."""

    @pytest.mark.parametrize("value", ["seedTime", "ratio", None])
    def test_a_known_satisfied_by_is_accepted(self, conn: sqlite3.Connection, value: str | None) -> None:
        """``seedTime``, ``ratio`` and NULL pass."""
        _insert_obligation(conn, satisfied_by=value)

    @pytest.mark.parametrize("value", ["removedHere", "goneFromClient", None])
    def test_a_known_released_by_is_accepted(self, conn: sqlite3.Connection, value: str | None) -> None:
        """``removedHere``, ``goneFromClient`` and NULL pass."""
        _insert_obligation(conn, released_by=value)

    @pytest.mark.parametrize("value", ["identifierRefused", "unreachable", None])
    def test_a_known_disabled_reason_is_accepted(self, conn: sqlite3.Connection, value: str | None) -> None:
        """``identifierRefused``, ``unreachable`` and NULL pass."""
        conn.execute(
            "INSERT INTO tracker_health (tracker, disabled_reason, updated_at) VALUES ('c411', ?, 1)", (value,)
        )

    def test_an_unknown_satisfied_by_is_refused(self, conn: sqlite3.Connection) -> None:
        """A value outside ``seedTime`` / ``ratio`` is refused."""
        with pytest.raises(sqlite3.IntegrityError):
            _insert_obligation(conn, satisfied_by="time")

    def test_an_unknown_released_by_is_refused(self, conn: sqlite3.Connection) -> None:
        """A value outside ``removedHere`` / ``goneFromClient`` is refused."""
        with pytest.raises(sqlite3.IntegrityError):
            _insert_obligation(conn, released_by="deleted")

    def test_an_unknown_disabled_reason_is_refused(self, conn: sqlite3.Connection) -> None:
        """A value outside ``identifierRefused`` / ``unreachable`` is refused."""
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO tracker_health (tracker, disabled_reason, updated_at) VALUES ('c411', 'banned', 1)"
            )

    def test_a_ratio_infinite_flag_is_zero_or_one(self, conn: sqlite3.Connection) -> None:
        """``ratio_infinite`` is a boolean."""
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO tracker_observation "
                "(tracker, observed_at, uploaded_bytes, downloaded_bytes, ratio_infinite) "
                "VALUES ('c411', 1, 1, 1, 2)"
            )

"""Unit tests for personalscraper.acquire migration chain.

Covers:
- Applying the full migration chain (001 + 002 + 003 + 004) to a fresh DB.
- All 7 domain tables + schema_version table exist (cross-seed from 002, watch from 003).
- PRAGMA user_version == 4 after fresh apply.
- Partial indexes idx_wanted_pending + idx_seed_dispatched_path exist (001).
- UNIQUE index ux_followed_media_ref exists (004).
- schema_version contains versions 1..4.
- Idempotence (second apply is a no-op).
- seed_obligation CHECK constraints (001).
- 004 dedup: collapses duplicate followed_series rows on a populated DB and
  reattaches dependent wanted.followed_id to the surviving (lowest-id) row.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.core.sqlite import SqliteSchemaNewerError, apply_migrations

# ---------------------------------------------------------------------------
# Paths to real migration artefacts
# ---------------------------------------------------------------------------

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"

# Latest applied migration of the full chain (bump alongside every new script).
_LATEST_VERSION = 74

_EXPECTED_TABLES = {
    "followed_series",
    "wanted",
    "seed_obligation",
    "cross_seed_history",
    "cross_seed_quota",
    "watch_state",
    "catalogue_union_difference",
    "episode_set_aside",
    "long_wait_kept",
    "staging_provenance",
    "download_marks",
    "catalogue_show",
    "catalogue_episode",
    "acquisition_requester",
    "wanted_candidate",
    "suggestion",
    "suggestion_seed",
    "suggestion_seen",
    "viewed_seed",
    "viewed_suggestion",
    "viewed_waiting",
    "tracker_observation",
    "tracker_day",
    "tracker_health",
    "cross_seed_pair",
    "cross_seed_exclusion",
    "cross_seed_clock",
    "cross_seed_publication",
    "stall_watch",
    "download_reading",
    "suggestion_source",
    "reswitch_withheld",
    "grab_cost",
    "ratio_pass",
    "ratio_take",
    "torrent_upload",
    "torrent_upload_day",
    "library_synopsis",
    "explore_kept",
    "loose_filing",
    "schema_version",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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
# Test: apply full migration chain to fresh DB
# ---------------------------------------------------------------------------


def _add_follow(conn: sqlite3.Connection) -> None:
    """Make follow 1 (a wanted row belongs to a follow since 038), once.

    Args:
        conn: A migrated store.
    """
    conn.execute("INSERT OR IGNORE INTO followed_series (id, media_ref_json, title, added_at) VALUES (1, '{}', 'F', 1)")


class TestAcquireMigrations:
    """Full migration chain (001 → 004) creates 7 domain tables + schema_version."""

    def test_user_version_is_latest(self, tmp_path: Path) -> None:
        """After applying the full chain, PRAGMA user_version equals the latest version."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        assert _user_version(conn) == _LATEST_VERSION

    def test_all_tables_present(self, tmp_path: Path) -> None:
        """After applying the full chain, all 6 domain tables + schema_version exist."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        assert _table_names(conn) == _EXPECTED_TABLES

    def test_schema_version_row_exists(self, tmp_path: Path) -> None:
        """After applying the full chain, schema_version carries every marker-writing script.

        014 is absent on purpose: it bumps ``user_version`` without inserting a
        ``schema_version`` marker. The list is the set of scripts that DO insert one.
        """
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        rows = conn.execute("SELECT version FROM schema_version ORDER BY version").fetchall()
        expected = [
            (v,)
            for v in (
                1,
                2,
                3,
                4,
                5,
                6,
                7,
                8,
                9,
                10,
                11,
                12,
                13,
                15,
                16,
                17,
                18,
                19,
                20,
                21,
                22,
                23,
                24,
                25,
                26,
                27,
                28,
                29,
                30,
                31,
                32,
                33,
                34,
                35,
                36,
                37,
                38,
                39,
                40,
                41,
                42,
                43,
                44,
                45,
                46,
                47,
                48,
                49,
                50,
                51,
                52,
                53,
                54,
                55,
                56,
                57,
                58,
                59,
                60,
                61,
                62,
                63,
                64,
                65,
                66,
                67,
                68,
                69,
                70,
                71,
                72,
                73,
                74,
            )
        ]
        assert rows == expected

    def test_unique_index_followed_media_ref_is_gone(self, tmp_path: Path) -> None:
        """After applying the full chain, ux_followed_media_ref (004) is dropped by 037 (k9 P17a, K3)."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='ux_followed_media_ref'"
        ).fetchall()
        assert rows == []

    def test_partial_index_wanted_pending_exists(self, tmp_path: Path) -> None:
        """After applying the full chain, the partial index idx_wanted_pending exists (001)."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_wanted_pending'"
        ).fetchall()
        assert len(rows) == 1

    def test_partial_index_seed_dispatched_path_exists(self, tmp_path: Path) -> None:
        """After applying the full chain, the partial index idx_seed_dispatched_path exists (001)."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_seed_dispatched_path'"
        ).fetchall()
        assert len(rows) == 1

    def test_idempotent_second_call(self, tmp_path: Path) -> None:
        """Calling apply_migrations twice is a no-op on the second call."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        version_after_first = _user_version(conn)
        apply_migrations(conn, MIGRATIONS_DIR)
        assert _user_version(conn) == version_after_first

    def test_seed_obligation_rejects_negative_min_seed_time(self, tmp_path: Path) -> None:
        """T1: the seed_obligation CHECK rejects a negative min_seed_time_s.

        Defense-in-depth at the DB boundary: even bypassing the domain
        __post_init__ guard via raw SQL, a negative floor is refused.
        """
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO seed_obligation "
                "(info_hash, source_tracker, min_seed_time_s, min_ratio, added_at) "
                "VALUES ('abc', 'c411', -1, 1.0, 1)"
            )
            conn.commit()

    def test_seed_obligation_rejects_negative_min_ratio(self, tmp_path: Path) -> None:
        """T1: the seed_obligation CHECK rejects a negative min_ratio."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO seed_obligation "
                "(info_hash, source_tracker, min_seed_time_s, min_ratio, added_at) "
                "VALUES ('abc', 'c411', 100, -0.5, 1)"
            )
            conn.commit()

    def test_seed_obligation_accepts_zero_floors(self, tmp_path: Path) -> None:
        """T1: zero floors are accepted by the CHECK (non-negative, not positive)."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        conn.execute(
            "INSERT INTO seed_obligation "
            "(info_hash, source_tracker, min_seed_time_s, min_ratio, added_at) "
            "VALUES ('abc', 'c411', 0, 0.0, 1)"
        )
        conn.commit()
        count = conn.execute("SELECT COUNT(*) FROM seed_obligation").fetchone()[0]
        assert count == 1


# ---------------------------------------------------------------------------
# Migration 004: dedup existing rows on a POPULATED db (with pre-existing dups)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Helpers for migration 008
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Migration 008: available status + verdict columns on wanted (table rebuild)
# ---------------------------------------------------------------------------


class TestMigration008:
    """008 adds 'available' status + last_search_outcome / last_search_found to wanted."""

    # ── (a) fresh DB → new columns + 'available' accepted ─────────────────

    def test_fresh_db_has_new_columns(self, tmp_path: Path) -> None:
        """After applying the full chain, wanted has last_search_outcome and last_search_found."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        # Verify the two new columns exist on the wanted table.
        cols = {row[1] for row in conn.execute("PRAGMA table_info('wanted')").fetchall()}
        assert "last_search_outcome" in cols
        assert "last_search_found" in cols

    def test_fresh_db_accepts_available_status(self, tmp_path: Path) -> None:
        """After migration, INSERT with status='available' succeeds."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        _add_follow(conn)
        conn.execute(
            "INSERT INTO wanted (followed_id, media_ref_json, kind, status, enqueued_at) "
            "VALUES (1, '{}', 'episode', 'available', 1)"
        )
        conn.commit()
        row = conn.execute("SELECT status FROM wanted WHERE id = 1").fetchone()
        assert row[0] == "available"

    # ── (b) idempotence ───────────────────────────────────────────────────

    def test_idempotent_second_call(self, tmp_path: Path) -> None:
        """Calling apply_migrations twice leaves wanted unchanged on second call."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        version_after_first = _user_version(conn)

        # Insert a row so we can verify it survives a second apply untouched.
        _add_follow(conn)
        conn.execute(
            "INSERT INTO wanted (followed_id, media_ref_json, kind, status, enqueued_at) "
            "VALUES (1, '{}', 'episode', 'available', 1)"
        )
        conn.commit()

        apply_migrations(conn, MIGRATIONS_DIR)
        assert _user_version(conn) == version_after_first

        # The row we inserted must still be there — the second apply didn't
        # re-execute the rebuild (user_version was already 8).
        count = conn.execute("SELECT COUNT(*) FROM wanted").fetchone()[0]
        assert count == 1

    # ── (c) data preservation ─────────────────────────────────────────────

    # ── (d) partial index preservation ────────────────────────────────────

    def test_idx_wanted_pending_is_partial(self, tmp_path: Path) -> None:
        """After 008 rebuild, idx_wanted_pending exists and is still partial."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        row = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'idx_wanted_pending'").fetchone()
        assert row is not None, "idx_wanted_pending must exist after rebuild"
        assert "WHERE" in row[0], "idx_wanted_pending must be a partial index (contain WHERE)"

    # ── (e) FK integrity ──────────────────────────────────────────────────

    def test_foreign_key_check_clean(self, tmp_path: Path) -> None:
        """After 008, PRAGMA foreign_key_check returns no violations."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        assert len(violations) == 0, f"foreign_key_check found violations: {violations}"

    # ── (f) CHECK constraint: 'available' OK, bogus rejected ──────────────

    def test_insert_available_succeeds(self, tmp_path: Path) -> None:
        """INSERT with status='available' succeeds (new status in CHECK)."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        _add_follow(conn)
        conn.execute(
            "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, "
            "status, enqueued_at) "
            "VALUES (1, '{}', 'episode', 1, 1, 'available', 1)"
        )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM wanted WHERE status = 'available'").fetchone()[0] == 1

    def test_insert_bogus_rejected(self, tmp_path: Path) -> None:
        """INSERT with status='bogus' raises IntegrityError (CHECK constraint)."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        _add_follow(conn)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO wanted (followed_id, media_ref_json, kind, status, enqueued_at) "
                "VALUES (1, '{}', 'episode', 'bogus', 1)"
            )
            conn.commit()

    # ── (f) atomicity: user_version advances only on success ──────────────


# ---------------------------------------------------------------------------
# Migration 013: season kind + absorbed/fallback_episodes statuses + absorbed_by
# ---------------------------------------------------------------------------


class TestMigration013:
    """013 widens kind/status CHECKs and adds absorbed_by column (season-grab)."""

    def test_fresh_db_accepts_season_kind(self, tmp_path: Path) -> None:
        """After applying the full chain, INSERT with kind='season' succeeds."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        _add_follow(conn)
        conn.execute(
            "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, "
            "status, enqueued_at) "
            "VALUES (1, '{}', 'season', 3, NULL, 'pending', 1)"
        )
        conn.commit()
        row = conn.execute("SELECT kind, season, episode FROM wanted WHERE id = 1").fetchone()
        assert row == ("season", 3, None)

    def test_fresh_db_accepts_absorbed_status(self, tmp_path: Path) -> None:
        """After migration, INSERT with status='absorbed' succeeds."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        _add_follow(conn)
        conn.execute(
            "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, "
            "status, enqueued_at) "
            "VALUES (1, '{}', 'episode', 1, 1, 'absorbed', 1)"
        )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM wanted WHERE status = 'absorbed'").fetchone()[0] == 1

    def test_fresh_db_accepts_fallback_episodes_status(self, tmp_path: Path) -> None:
        """After migration, INSERT with status='fallback_episodes' succeeds."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        _add_follow(conn)
        conn.execute(
            "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, "
            "status, enqueued_at) "
            "VALUES (1, '{}', 'season', 3, NULL, 'fallback_episodes', 1)"
        )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM wanted WHERE status = 'fallback_episodes'").fetchone()[0] == 1

    def test_fresh_db_has_absorbed_by_column(self, tmp_path: Path) -> None:
        """After applying the full chain, wanted has absorbed_by column."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        cols = {row[1] for row in conn.execute("PRAGMA table_info('wanted')").fetchall()}
        assert "absorbed_by" in cols

    def test_absorbed_by_is_nullable(self, tmp_path: Path) -> None:
        """absorbed_by defaults to NULL for new rows."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        _add_follow(conn)
        conn.execute(
            "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, "
            "status, enqueued_at) "
            "VALUES (1, '{}', 'episode', 1, 2, 'pending', 1)"
        )
        conn.commit()
        row = conn.execute("SELECT absorbed_by FROM wanted WHERE id = 1").fetchone()
        assert row[0] is None

    def test_idx_wanted_pending_preserved(self, tmp_path: Path) -> None:
        """After 013 rebuild, idx_wanted_pending still exists and is partial."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        row = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'idx_wanted_pending'").fetchone()
        assert row is not None, "idx_wanted_pending must exist after rebuild"
        assert "WHERE" in row[0], "idx_wanted_pending must be a partial index"

    def test_foreign_key_check_clean(self, tmp_path: Path) -> None:
        """After 013, PRAGMA foreign_key_check returns no violations."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)

        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        assert len(violations) == 0, f"foreign_key_check found violations: {violations}"


class TestMigration024FollowedOriginalTitle:
    """024: followed_series.original_title — cross-language movie identity (#435)."""

    def test_fresh_db_has_original_title_column(self, tmp_path: Path) -> None:
        """A fresh db carries the nullable original_title column at user_version >= 24."""
        conn = sqlite3.connect(str(tmp_path / "acquire.db"))
        apply_migrations(conn, MIGRATIONS_DIR)

        cols = {row[1] for row in conn.execute("PRAGMA table_info(followed_series)").fetchall()}
        assert "original_title" in cols
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 24

    def test_existing_rows_default_to_null(self, tmp_path: Path) -> None:
        """Rows created before 024 read back original_title IS NULL (un-healed)."""
        conn = sqlite3.connect(str(tmp_path / "acquire.db"))
        apply_migrations(conn, MIGRATIONS_DIR)
        conn.execute(
            "INSERT INTO followed_series (media_ref_json, title, active, added_at, kind)"
            " VALUES ('{\"tmdb_id\": 204922}', 'Avant d''aller dormir', 1, 100, 'movie')"
        )
        conn.commit()
        row = conn.execute("SELECT original_title FROM followed_series").fetchone()
        assert row[0] is None


class TestAcquireNewerThanCode:
    """An ``acquire.db`` whose ``user_version`` is past the last acquire migration is not migrated."""

    def test_refused_and_left_untouched(self, tmp_path: Path) -> None:
        """Opening the store raises ``SqliteSchemaNewerError``; the version and schema stay as they were."""
        db_path = tmp_path / "acquire.db"
        newer = _LATEST_VERSION + 1
        with sqlite3.connect(db_path) as seed:
            seed.execute("CREATE TABLE written_by_a_newer_code (id INTEGER PRIMARY KEY)")
            seed.execute(f"PRAGMA user_version = {newer}")
        seed.close()
        store = ConcreteAcquireStore(db_path)

        with pytest.raises(SqliteSchemaNewerError):
            _ = store.follow

        assert list(tmp_path.glob("*.bak")) == []
        with sqlite3.connect(db_path) as conn:
            assert _user_version(conn) == newer
            assert _table_names(conn) == {"written_by_a_newer_code"}
        conn.close()


def test_migrating_an_empty_acquire_db_writes_no_backup(tmp_path: Path) -> None:
    """A new / empty DB has nothing to protect: every migration of a fresh store leaves no ``.bak``."""
    import sqlite3

    from personalscraper.acquire.store import _MIGRATIONS_DIR
    from personalscraper.core.sqlite import apply_migrations

    db_path = tmp_path / "acquire-staging.db"
    conn = sqlite3.connect(str(db_path))
    apply_migrations(conn, _MIGRATIONS_DIR)
    conn.close()
    assert list(tmp_path.glob("*.bak")) == []


# ---------------------------------------------------------------------------
# A failed script leaves no open transaction (regression, PR #320 review M8)
# ---------------------------------------------------------------------------


def _scripts_with_a_failing_038(where: Path) -> Path:
    """Build a script directory: the shipped baseline, then a 038 that fails after it opened its transaction.

    The failing script creates a table, then an index whose name the baseline already holds, so it raises
    with its own ``BEGIN`` still open, the state a destructive rebuild (013, 038) fails in.

    Args:
        where: A directory that does not exist yet.

    Returns:
        *where*.
    """
    where.mkdir()
    for script in MIGRATIONS_DIR.glob("*_baseline.sql"):
        (where / script.name).write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    (where / "038_fails.sql").write_text(
        "BEGIN TRANSACTION;\n"
        "CREATE TABLE half_done (id INTEGER PRIMARY KEY);\n"
        "CREATE INDEX idx_wanted_pending ON wanted (status);\n"
        "INSERT OR IGNORE INTO schema_version(version) VALUES (38);\n"
        "PRAGMA user_version = 38;\n"
        "COMMIT;\n",
        encoding="utf-8",
    )
    return where


class TestMigrationFailureLeavesNoOpenTransaction:
    """The applier never hands back a connection stuck inside a failed script's tx."""

    def test_failure_without_a_snapshot_rolls_back_and_closes(self, tmp_path: Path) -> None:
        """Regression (PR #320 review, M8): the no-snapshot raise path must clean up.

        An in-memory DB gets no ``.bak``, so the restore branch is skipped. A script that opens an explicit
        ``BEGIN`` and then fails leaves that transaction OPEN. The applier used to raise straight through,
        handing the caller a connection with ``in_transaction=True`` still holding the writer lock: every
        later write on it failed for reasons no log explained. Both failure paths now leave it closed.
        """
        from personalscraper.core.sqlite.errors import SqliteMigrationError

        conn = sqlite3.connect(":memory:")

        with pytest.raises(SqliteMigrationError):
            apply_migrations(conn, _scripts_with_a_failing_038(tmp_path / "scripts"))

        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    def test_a_fresh_connection_can_still_migrate_afterwards(self, tmp_path: Path) -> None:
        """The failure is recoverable: the store is as it was, and the shipped scripts then complete."""
        from personalscraper.core.sqlite.errors import SqliteMigrationError

        db_path = tmp_path / "acquire.db"
        baseline = tmp_path / "baseline"
        baseline.mkdir()
        for script in MIGRATIONS_DIR.glob("*_baseline.sql"):
            (baseline / script.name).write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
        seed = sqlite3.connect(str(db_path))
        apply_migrations(seed, baseline)
        seed.close()

        conn = sqlite3.connect(str(db_path))
        with pytest.raises(SqliteMigrationError):
            apply_migrations(conn, _scripts_with_a_failing_038(tmp_path / "scripts"))

        repair = sqlite3.connect(str(db_path))
        assert _user_version(repair) == 37
        assert "half_done" not in _table_names(repair)
        apply_migrations(repair, MIGRATIONS_DIR)
        assert _user_version(repair) == _LATEST_VERSION
        repair.close()

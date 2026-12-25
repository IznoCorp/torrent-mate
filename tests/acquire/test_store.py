"""Non-vacuous tests for the concrete AcquireStore (RP3, lock-model corrected).

Covers:
- Lazy open: build_acquire_store creates NO db file / connection / lock until
  the first sub-store access (the corrected concurrency model — DESIGN §6.3).
- Migration: on first access PRAGMA user_version == 1 (001_init.sql applied).
- Protocol conformance: ConcreteAcquireStore satisfies the AcquireStore Protocol.
- CONCURRENCY REGRESSION: two stores on the SAME db_path both open + read with
  NO AcquireLockError (proves the lifetime-writer-lock regression is fixed).
- WRITE SERIALIZATION: a write through one store is visible to a second store's
  read (BEGIN IMMEDIATE commits are durable + shared cross-handle); _write_tx
  issues the BEGIN IMMEDIATE serialization primitive.
- close() fail-soft + idempotent + close-without-open no-op.
- Round-trip per sub-store with field-level frozen-VO equality (incl. MediaRef
  JSON round-trip), wanted status transition, partial-index pending query.
- CHECK-constraint liveness (mutation-proof guard).
- isinstance: Acquire* errors subclass the core Sqlite* markers.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.acquire._ports import AcquireStore as AcquireStoreProtocol
from personalscraper.acquire.domain import (
    FollowedSeries,
    RatioState,
    SeedObligation,
    WantedItem,
)
from personalscraper.acquire.errors import (
    AcquireCorruptError,
    AcquireLockError,
    AcquireMigrationError,
)
from personalscraper.acquire.store import (
    ConcreteAcquireStore,
    _write_tx,
    build_acquire_store,
)
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite.errors import (
    SqliteCorruptError,
    SqliteLockError,
    SqliteMigrationError,
)
from tests._follows import follow_of, seeded


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards.

    The store is inert until a sub-store is accessed; the tests that use this
    fixture access a sub-store, which lazily opens the connection.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        A :class:`ConcreteAcquireStore` (opens on first sub-store access).
    """
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    try:
        yield s
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Lazy open (corrected concurrency model — DESIGN §6.3)
# ---------------------------------------------------------------------------


def test_build_is_inert_no_db_file_until_first_access(tmp_path: Path) -> None:
    """build_acquire_store opens nothing: the db file is absent until first use.

    Proves the laziness contract: no mkdir, no connection, no lock and no
    migration happen at build.  The db file appears only after a sub-store is
    touched.
    """
    db_path = tmp_path / "subdir" / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    s = build_acquire_store(cfg)
    try:
        # Inert: file (and even the parent dir) must not exist yet.
        assert not db_path.exists()
        assert not db_path.parent.exists()
        assert s._conn is None  # type: ignore[unreachable]
        # First sub-store access opens the connection + migrates.
        _ = s.follow
        assert db_path.exists()
        assert s._conn is not None
    finally:
        s.close()


def test_build_runs_migration_user_version_on_first_access(tmp_path: Path) -> None:
    """After first sub-store access PRAGMA user_version reflects latest migration."""
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    try:
        _ = s.follow  # triggers open + migrate
        # Read user_version through a throwaway connection (reads are lock-free).
        conn = sqlite3.connect(str(tmp_path / "acquire.db"))
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        conn.close()
        assert version >= 2  # latest migration is 002_cross_seed.sql
    finally:
        s.close()


def test_all_tables_exist(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """All domain tables (including cross-seed) are present after the store opens."""
    _ = store.follow  # ensure the store has opened + migrated
    conn = sqlite3.connect(str(tmp_path / "acquire.db"))
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert {
        "followed_series",
        "wanted",
        "seed_obligation",
        "ratio_state",
        "cross_seed_history",
        "cross_seed_quota",
        "watch_state",
    } <= tables


def test_build_requires_resolved_db_path() -> None:
    """build_acquire_store raises ValueError when db_path is unresolved (None)."""
    cfg = AcquireConfig(db_path=None)
    with pytest.raises(ValueError, match="db_path must be resolved"):
        build_acquire_store(cfg)


def test_store_satisfies_protocol(store: ConcreteAcquireStore) -> None:
    """ConcreteAcquireStore is a runtime instance of the AcquireStore Protocol."""
    assert isinstance(store, AcquireStoreProtocol)
    # All four sub-store namespaces are present (as ensure-open properties).
    assert all(hasattr(store, ns) for ns in ("follow", "wanted", "seed", "ratio"))


# ---------------------------------------------------------------------------
# Concurrency regression — two stores on one db_path coexist (lock-free reads)
# ---------------------------------------------------------------------------


def test_two_stores_same_path_both_open_and_read_no_lock_error(tmp_path: Path) -> None:
    """REGRESSION: two stores on the SAME db_path both open + read concurrently.

    The committed 3.3 store held the writer flock for its lifetime, so a
    second store on the same path crashed with AcquireLockError — which broke
    the shared composition root (e.g. the library-index cron during a pipeline
    run).  With the corrected model (SQLite-native single-writer, lock-free
    reads), both stores open and read with NO AcquireLockError.
    """
    db_path = tmp_path / "acquire.db"
    s1 = build_acquire_store(AcquireConfig(db_path=db_path))
    s2 = build_acquire_store(AcquireConfig(db_path=db_path))
    try:
        # Open store A (access a sub-store → opens the connection + migrates).
        assert s1.wanted.list_pending() == []
        # Build + access store B on the SAME path — must NOT raise AcquireLockError.
        assert s2.wanted.list_pending() == []
        # Both connections are independently live and lock-free for reads.
        assert s1.follow.get(123) is None
        assert s2.follow.get(123) is None
    finally:
        s1.close()
        s2.close()


def test_write_through_one_store_visible_to_another(tmp_path: Path) -> None:
    """SINGLE-WRITER CORRECTNESS: a committed write is visible across handles.

    A FollowedSeries written through store A is read back through a *separate*
    store B opened on the same db_path — proving BEGIN IMMEDIATE commits are
    durable and shared cross-process/cross-handle (the SQLite-native serializer
    that replaced the lifetime flock).
    """
    db_path = tmp_path / "acquire.db"
    writer = build_acquire_store(AcquireConfig(db_path=db_path))
    reader = build_acquire_store(AcquireConfig(db_path=db_path))
    try:
        series = FollowedSeries(
            media_ref=MediaRef(tvdb_id=999),
            title="Cross-Handle Show",
            added_at=1_700_000_000,
            active=True,
        )
        row_id = writer.follow.add(series)
        # A fresh handle on the same DB sees the committed row.
        fetched = reader.follow.get(row_id)
        assert fetched == replace(series, id=row_id)
    finally:
        writer.close()
        reader.close()


def test_write_tx_issues_begin_immediate(tmp_path: Path) -> None:
    """_write_tx opens an IMMEDIATE write transaction (the serialization primitive).

    Asserts the serializer directly: while a _write_tx block is open, the
    connection is in an active transaction (in_transaction True), and a SECOND
    connection with a tiny busy_timeout cannot acquire the write lock and gets
    SQLITE_BUSY (OperationalError "database is locked").  This proves BEGIN
    IMMEDIATE — not a deferred transaction — is the cross-process write gate.
    """
    db_path = tmp_path / "acquire.db"
    s = build_acquire_store(AcquireConfig(db_path=db_path))
    try:
        _ = s.follow  # open + migrate
        conn = s._conn
        assert conn is not None
        # A competing connection with a near-zero busy_timeout.
        rival = sqlite3.connect(str(db_path), timeout=0)
        try:
            with _write_tx(conn):
                assert conn.in_transaction  # IMMEDIATE took the write lock
                with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                    rival.execute("BEGIN IMMEDIATE")
            # After COMMIT the write lock is released; the rival can now write.
            rival.execute("BEGIN IMMEDIATE")
            rival.execute("ROLLBACK")
        finally:
            rival.close()
    finally:
        s.close()


def test_a_unit_of_work_commits_its_writes_together(store: ConcreteAcquireStore) -> None:
    """Writes inside ``transaction()`` join it: none is visible to another connection before the block ends."""
    other = sqlite3.connect(str(store._db_path))
    try:
        with store.transaction():
            followed_id = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="A", added_at=1))
            store.follow.set_active(followed_id, False)
            assert other.execute("SELECT COUNT(*) FROM followed_series").fetchone()[0] == 0
        assert other.execute("SELECT active FROM followed_series").fetchone()[0] == 0
    finally:
        other.close()


def test_a_unit_of_work_that_raises_leaves_nothing(store: ConcreteAcquireStore) -> None:
    """An exception leaving the block rolls back every write it joined."""
    with pytest.raises(RuntimeError), store.transaction():
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="A", added_at=1))
        raise RuntimeError("part-way")

    assert store.follow.list_all() == []


def test_a_joined_write_that_fails_undoes_only_itself(store: ConcreteAcquireStore) -> None:
    """A write failing inside the unit (caught by its caller) rolls back to its savepoint; the rest commits."""
    with store.transaction():
        kept = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="A", added_at=1))
        with pytest.raises(RuntimeError), _write_tx(store._conn):  # type: ignore[arg-type]
            store._conn.execute("UPDATE followed_series SET title = 'B' WHERE id = ?", (kept,))  # type: ignore[union-attr]
            raise RuntimeError("this write only")

    (row,) = store.follow.list_all()
    assert (row.id, row.title) == (kept, "A")


# ---------------------------------------------------------------------------
# close() — fail-soft, idempotent, no-op when never opened
# ---------------------------------------------------------------------------


def test_close_is_idempotent_and_fail_soft(tmp_path: Path) -> None:
    """Double close() does not raise (fail-soft, idempotent)."""
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    _ = s.follow  # open it so there is a real connection to close
    s.close()
    s.close()  # must not raise


def test_close_without_open_is_noop(tmp_path: Path) -> None:
    """close() on a never-accessed store is a pure no-op (no I/O, no raise).

    No connection was opened and no lock taken, so close() touches nothing and
    the db file is never created.
    """
    db_path = tmp_path / "acquire.db"
    s = build_acquire_store(AcquireConfig(db_path=db_path))
    s.close()  # must not raise
    assert not db_path.exists()  # nothing was ever opened


def test_close_fail_soft_even_if_conn_already_closed(tmp_path: Path) -> None:
    """close() swallows errors when the underlying connection is already closed."""
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    _ = s.follow  # open it
    assert s._conn is not None
    s._conn.close()  # simulate an externally-closed connection
    s.close()  # must not raise despite the already-closed conn


def test_access_after_close_raises(tmp_path: Path) -> None:
    """Accessing a sub-store after close() raises (closed handle is unusable)."""
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    _ = s.follow
    s.close()
    with pytest.raises(RuntimeError, match="closed"):
        _ = s.follow


# ---------------------------------------------------------------------------
# Round-trip per sub-store (field-level frozen-VO equality)
# ---------------------------------------------------------------------------


def test_follow_round_trip(store: ConcreteAcquireStore) -> None:
    """A FollowedSeries inserts and reads back as an equal frozen VO (MediaRef incl.)."""
    series = FollowedSeries(
        media_ref=MediaRef(tvdb_id=12345, tmdb_id=678, imdb_id="tt0011223"),
        title="The Example Show",
        added_at=1_700_000_000,
        active=True,
        quality_profile_json='{"profile": "1080p"}',
        cadence_json='{"every": "weekly"}',
    )
    row_id = store.follow.add(series)
    fetched = store.follow.get(row_id)
    assert fetched is not None
    # fetched carries the persisted rowid; the fresh VO does not.
    assert fetched == replace(series, id=row_id)
    # MediaRef must round-trip identically (no provider-ID contamination).
    assert fetched.media_ref == MediaRef(tvdb_id=12345, tmdb_id=678, imdb_id="tt0011223")


def test_follow_add_persists_year(store: ConcreteAcquireStore) -> None:
    """#31: follow.add persists ``year`` on the INSERT (defends the #28 filter).

    The INSERT used to omit the ``year`` column, so a ``FollowedSeries(year=X)``
    was silently stored NULL and the #28 movie-identity year guard — which reads
    ``follow.year`` via the year_resolver — was inert for any follow created
    without a later ``merge_metadata`` call. The old round-trip test never set a
    year, so both sides were None and the drop was invisible.
    """
    series = FollowedSeries(
        media_ref=MediaRef(tmdb_id=1195803),
        title="Wicker",
        added_at=1_700_000_000,
        kind="movie",
        year=2026,
    )
    row_id = store.follow.add(series)
    fetched = store.follow.get(row_id)
    assert fetched is not None
    assert fetched.year == 2026, "follow.add must persist the year (else #28 is inert)"


def test_follow_get_missing_returns_none(store: ConcreteAcquireStore) -> None:
    """follow.get on an unknown id returns None."""
    assert store.follow.get(99999) is None


def test_follow_get_round_trips_id(store: ConcreteAcquireStore) -> None:
    """follow.get populates FollowedSeries.id with the rowid."""
    series = FollowedSeries(
        media_ref=MediaRef(tvdb_id=10001),
        title="Id Roundtrip Show",
        added_at=1_700_000_000,
        active=True,
    )
    row_id = store.follow.add(series)
    fetched = store.follow.get(row_id)
    assert fetched is not None
    assert fetched.id == row_id, f"Expected id={row_id}, got {fetched.id}"


def test_follow_find_by_ref_returns_none_when_absent(store: ConcreteAcquireStore) -> None:
    """find_by_ref returns None when no matching row exists."""
    assert store.follow.find_by_ref(MediaRef(tvdb_id=99999)) is None


def test_follow_find_by_ref_round_trips_id(store: ConcreteAcquireStore) -> None:
    """find_by_ref locates the row and populates .id correctly (LOAD-BEARING dedup check)."""
    series = FollowedSeries(
        media_ref=MediaRef(tvdb_id=55555),
        title="Dedup Show",
        added_at=1_700_000_000,
        active=True,
    )
    row_id = store.follow.add(series)
    found = store.follow.find_by_ref(MediaRef(tvdb_id=55555))
    assert found is not None
    assert found.id == row_id
    assert found.media_ref == series.media_ref

    # LOAD-BEARING: second call with the same ref finds the SAME row (1 row only).
    found2 = store.follow.find_by_ref(MediaRef(tvdb_id=55555))
    assert found2 is not None
    assert found2.id == row_id  # same rowid, no duplicate


def test_follow_find_by_ref_cross_key_tvdb_primary(store: ConcreteAcquireStore) -> None:
    """C1 REGRESSION: add tvdb+tmdb → find_by_ref(tvdb-only) matches (cross-key dedup).

    A series stored with both tvdb_id and tmdb_id MUST be found by a
    tvdb-only lookup — the primary id drives the match, not the exact tuple.
    """
    series = FollowedSeries(
        media_ref=MediaRef(tvdb_id=81189, tmdb_id=1396),
        title="Breaking Bad",
        added_at=1_700_000_000,
        active=True,
    )
    store.follow.add(series)
    found = store.follow.find_by_ref(MediaRef(tvdb_id=81189))
    assert found is not None, "C1 MISS: tvdb-only lookup must match a row stored with tvdb+tmdb"
    assert found.media_ref.tvdb_id == 81189
    assert found.media_ref.tmdb_id == 1396


def test_follow_find_by_ref_cross_key_tmdb_fallback(store: ConcreteAcquireStore) -> None:
    """C1 REGRESSION: add tvdb+tmdb → find_by_ref(tmdb-only) also matches (fallback).

    When the lookup ref has only tmdb_id, it should fall back to matching on
    tmdb_id in stored rows.
    """
    series = FollowedSeries(
        media_ref=MediaRef(tvdb_id=81189, tmdb_id=1396),
        title="Breaking Bad",
        added_at=1_700_000_000,
        active=True,
    )
    store.follow.add(series)
    found = store.follow.find_by_ref(MediaRef(tmdb_id=1396))
    assert found is not None, "C1 MISS: tmdb-only lookup must match a row stored with tvdb+tmdb"
    assert found.media_ref.tmdb_id == 1396


def test_follow_find_by_ref_no_false_merge(store: ConcreteAcquireStore) -> None:
    """C1 REGRESSION: two series with different tvdb_ids → find_by_ref(one) returns only that one.

    The cross-key match must NOT merge unrelated series that share no primary id.
    """
    store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tvdb_id=81189),
            title="Breaking Bad",
            added_at=1_700_000_000,
            active=True,
        )
    )
    store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tvdb_id=121361),
            title="Better Call Saul",
            added_at=1_700_000_001,
            active=True,
        )
    )
    found = store.follow.find_by_ref(MediaRef(tvdb_id=81189))
    assert found is not None
    assert found.media_ref.tvdb_id == 81189, "C1 FALSE-MERGE: find_by_ref(81189) must not return the other series"
    assert found.title == "Breaking Bad"


def test_follow_list_active_excludes_inactive(store: ConcreteAcquireStore) -> None:
    """list_active returns only active=True rows (LOAD-BEARING filter check)."""
    active_series = FollowedSeries(
        media_ref=MediaRef(tvdb_id=1001),
        title="Active Show",
        added_at=1_700_000_001,
        active=True,
    )
    inactive_series = FollowedSeries(
        media_ref=MediaRef(tvdb_id=1002),
        title="Inactive Show",
        added_at=1_700_000_002,
        active=False,
    )
    store.follow.add(active_series)
    store.follow.add(inactive_series)

    active_list = store.follow.list_active()
    assert len(active_list) == 1, f"Expected 1 active row, got {len(active_list)}"
    assert active_list[0].title == "Active Show"
    assert active_list[0].active is True


def test_follow_list_all_includes_both(store: ConcreteAcquireStore) -> None:
    """list_all returns all rows regardless of active flag."""
    store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=2001), title="A", added_at=1, active=True))
    store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=2002), title="B", added_at=2, active=False))
    all_rows = store.follow.list_all()
    assert len(all_rows) == 2
    tvdb_ids = {r.media_ref.tvdb_id for r in all_rows}
    assert tvdb_ids == {2001, 2002}


def test_follow_set_active_flips_flag(store: ConcreteAcquireStore) -> None:
    """set_active(id, False) soft-unfollows; set_active(id, True) reactivates (LOAD-BEARING)."""
    series = FollowedSeries(
        media_ref=MediaRef(tvdb_id=77777),
        title="Flip Show",
        added_at=1_700_000_000,
        active=True,
    )
    row_id = store.follow.add(series)

    # Soft unfollow.
    store.follow.set_active(row_id, False)
    after_unfollow = store.follow.get(row_id)
    assert after_unfollow is not None
    assert after_unfollow.active is False, "Expected active=False after set_active(id, False)"

    # Reactivate — must be the SAME row, not a new one.
    store.follow.set_active(row_id, True)
    after_reactivate = store.follow.get(row_id)
    assert after_reactivate is not None
    assert after_reactivate.active is True, "Expected active=True after set_active(id, True)"
    assert after_reactivate.id == row_id, "Reactivate must update the existing row, not insert a new one"

    # list_active reflects the change.
    active_list = store.follow.list_active()
    assert any(s.id == row_id for s in active_list), "Reactivated row must appear in list_active()"


def test_follow_merge_metadata_is_additive(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """merge_metadata writes poster_url/overview/year additively — the web write path (ACQUIRE-09).

    Owns the write the web layer used to do with a raw ``UPDATE
    followed_series`` (single-writer discipline). ``None`` means « not known
    right now », never « clear »: the acq-states server-side enrichment resolves
    each field independently and a provider that cannot answer must not erase a
    value a previous add path already stored (the reactivate path re-runs the
    enrichment on a row that may already carry a poster).
    """
    import sqlite3

    row_id = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=88888), title="Card Show", added_at=1_700_000_000)
    )

    def _cols() -> sqlite3.Row:
        with sqlite3.connect(str(tmp_path / "acquire.db")) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(
                "SELECT poster_url, overview, year FROM followed_series WHERE id = ?", (row_id,)
            ).fetchone()

    store.follow.merge_metadata(row_id, poster_url="https://x/p.jpg", overview="A synopsis.", year=2023)
    row = _cols()
    assert row["poster_url"] == "https://x/p.jpg"
    assert row["overview"] == "A synopsis."
    assert row["year"] == 2023

    # A None LEAVES its column intact — an unresolved field never erases a
    # stored one; a supplied field still overwrites.
    store.follow.merge_metadata(row_id, poster_url=None, overview="replaced", year=None)
    row = _cols()
    assert row["poster_url"] == "https://x/p.jpg", "A None poster must not erase the stored poster"
    assert row["overview"] == "replaced"
    assert row["year"] == 2023, "A None year must not erase the stored year"


def test_follow_add_same_ref_twice_no_duplicate_reactivates(store: ConcreteAcquireStore) -> None:
    """RACE/IDEMPOTENCY: two adds of the same media_ref → ONE active row, same id, no IntegrityError.

    The ux_followed_media_ref UNIQUE index (migration 004) + ON CONFLICT DO UPDATE
    make add() idempotent: the second add hits the conflict path, returns the SAME
    surviving rowid, leaves exactly one row, and keeps it active — never leaking a
    sqlite3.IntegrityError to the caller.
    """
    ref = MediaRef(tvdb_id=424242)
    first = FollowedSeries(media_ref=ref, title="First Title", added_at=1_700_000_000, active=True)
    second = FollowedSeries(media_ref=ref, title="Second Title", added_at=1_700_000_500, active=True)

    id1 = store.follow.add(first)
    id2 = store.follow.add(second)  # must NOT raise IntegrityError

    assert id1 == id2, "second add of the same ref must return the same surviving rowid"
    # Exactly one row for this ref.
    all_rows = [s for s in store.follow.list_all() if s.media_ref == ref]
    assert len(all_rows) == 1, f"expected exactly one row for the ref, got {len(all_rows)}"
    # Title refreshed from the second payload; row stays active.
    survivor = store.follow.get(id1)
    assert survivor is not None
    assert survivor.title == "Second Title", "ON CONFLICT DO UPDATE must refresh the title"
    assert survivor.active is True


def test_follow_add_reactivates_inactive_ref(store: ConcreteAcquireStore) -> None:
    """RE-ADD of an inactive ref reactivates it (active flips 0 → 1) on the SAME row."""
    ref = MediaRef(tvdb_id=515151)
    row_id = store.follow.add(FollowedSeries(media_ref=ref, title="Show", added_at=1, active=True))
    store.follow.set_active(row_id, False)
    assert store.follow.get(row_id).active is False  # type: ignore[union-attr]

    # Re-add the same ref → reactivate via ON CONFLICT DO UPDATE SET active=1.
    re_id = store.follow.add(FollowedSeries(media_ref=ref, title="Show", added_at=2, active=True))
    assert re_id == row_id, "re-add must target the existing row, not insert a new one"
    reactivated = store.follow.get(row_id)
    assert reactivated is not None
    assert reactivated.active is True, "re-add of an inactive ref must reactivate it"


def test_follow_add_distinct_refs_are_independent(store: ConcreteAcquireStore) -> None:
    """Two DIFFERENT media_refs produce two distinct rows (no false-merge via ON CONFLICT)."""
    id_a = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=6001), title="A", added_at=1, active=True))
    id_b = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=6002), title="B", added_at=2, active=True))
    assert id_a != id_b
    assert len(store.follow.list_all()) == 2


def test_follow_kind_roundtrip_movie_and_default_show(store: ConcreteAcquireStore) -> None:
    """§5 films: a follow persists its kind; legacy-style adds default to 'show'.

    The follow table was series-shaped — nothing recorded WHAT was followed, so
    no film acquisition flow could exist. The kind must round-trip through add →
    get / list_active.
    """
    movie_id = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tmdb_id=1184918), title="Le Robot sauvage", added_at=1, kind="movie")
    )
    show_id = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="Breaking Bad", added_at=2))

    movie = store.follow.get(movie_id)
    show = store.follow.get(show_id)
    assert movie is not None and movie.kind == "movie"
    assert show is not None and show.kind == "show"
    assert {f.kind for f in store.follow.list_active()} == {"movie", "show"}


def test_follow_kind_rejects_invalid_literal() -> None:
    """FollowedSeries validates its kind at construction."""
    with pytest.raises(ValueError, match="kind"):
        FollowedSeries(media_ref=MediaRef(tmdb_id=1), title="X", added_at=1, kind="film")  # type: ignore[arg-type]


def test_wanted_mark_done_by_hash_closes_grabbed_rows(store: ConcreteAcquireStore) -> None:
    """§5 closure: dispatching a torrent flips its grabbed wanted rows to 'done'.

    'done' existed in the status CHECK with ZERO writers — grabbed rows froze
    forever and a followed film could never be auto-removed once acquired.
    mark_done_by_hash must transition only the matching grabbed rows (hash
    matched case-insensitively) and return them so the caller can unfollow
    acquired movies.
    """
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tmdb_id=1184918), title="Le Robot sauvage", added_at=1, kind="movie")
    )
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tmdb_id=1184918),
            kind="movie",
            status="pending",
            enqueued_at=1_700_000_100,
            followed_id=fid,
        )
    )
    other = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=42),
            kind="episode",
            status="pending",
            enqueued_at=1_700_000_101,
            followed_id=follow_of(store, MediaRef(tvdb_id=42), "episode"),
        )
    )
    store.wanted.claim_for_search(wid, 1_700_000_200)
    store.wanted.mark_grabbed(wid, "ABCDEF0123456789")

    closed = store.wanted.mark_done_by_hash("abcdef0123456789")  # case-insensitive

    assert [w.id for w in closed] == [wid]
    assert closed[0].followed_id == fid
    assert closed[0].kind == "movie"
    done = store.wanted.get(wid)
    assert done is not None and done.status == "done"
    # Unrelated rows are untouched; an unknown hash closes nothing.
    untouched = store.wanted.get(other)
    assert untouched is not None and untouched.status == "pending"
    assert store.wanted.mark_done_by_hash("feedface") == []


def test_wanted_mark_done_by_hash_closes_an_available_row(store: ConcreteAcquireStore) -> None:
    """Regression (PR #320 review, m3): 'available' is an OPEN status and must close.

    The IN clause used to be the literal ``('grabbed',)``, so a row force-reset
    to 'available' while retaining its ``grabbed_hash`` — the shape the grab
    pass's retryable path produced — was invisible to the §5 dispatch closure
    and froze forever: nothing else closes it. Building the filter from
    ``OPEN_WANTED_STATUSES`` (the single source) removes the drift by
    construction.
    """
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tmdb_id=1184918),
            kind="movie",
            status="pending",
            enqueued_at=1_700_000_100,
            followed_id=follow_of(store, MediaRef(tmdb_id=1184918), "movie"),
        )
    )
    store.wanted.claim_for_search(wid, 1_700_000_200)
    store.wanted.mark_grabbed(wid, "ABCDEF0123456789")
    # Force-reset to 'available' while KEEPING the hash (the retryable shape).
    store.wanted.set_status(wid, "available")

    closed = store.wanted.mark_done_by_hash("abcdef0123456789")

    assert [w.id for w in closed] == [wid]
    done = store.wanted.get(wid)
    assert done is not None and done.status == "done"


def test_wanted_mark_done_by_hash_closes_a_searching_row(store: ConcreteAcquireStore) -> None:
    """Regression (PR #320 review, F-B2): the §11(d) crash window must be closable.

    ``reclaim_stale_searching`` deliberately REFUSES to revert a 'searching'
    row that already carries a ``grabbed_hash``: the torrent was added, only the
    status write was lost. That leaves ``mark_done_by_hash`` as the ONLY path
    that can close it, so its status filter has to include 'searching' — else
    the row is stuck open with nobody able to touch it.
    """
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=77),
            kind="episode",
            status="pending",
            enqueued_at=1_700_000_100,
            followed_id=follow_of(store, MediaRef(tvdb_id=77), "episode"),
        )
    )
    store.wanted.claim_for_search(wid, 1_700_000_200)
    store.wanted.mark_grabbed(wid, "cafebabe")
    # The crash window: hash persisted, status rolled back to 'searching'.
    store.wanted.set_status(wid, "searching")

    closed = store.wanted.mark_done_by_hash("cafebabe")

    assert [w.id for w in closed] == [wid]
    done = store.wanted.get(wid)
    assert done is not None and done.status == "done"


def test_wanted_mark_done_by_hash_never_closes_terminal_rows(store: ConcreteAcquireStore) -> None:
    """The widened filter still stops at the CLOSED statuses (done / abandoned)."""
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=78),
            kind="episode",
            status="pending",
            enqueued_at=1_700_000_100,
            followed_id=follow_of(store, MediaRef(tvdb_id=78), "episode"),
        )
    )
    store.wanted.claim_for_search(wid, 1_700_000_200)
    store.wanted.mark_grabbed(wid, "deadbeef")
    store.wanted.set_status(wid, "abandoned")

    assert store.wanted.mark_done_by_hash("deadbeef") == []
    row = store.wanted.get(wid)
    assert row is not None and row.status == "abandoned"


def test_reclaim_stale_searching_recovers_only_a_stale_hashless_row(store: ConcreteAcquireStore) -> None:
    """The atomic recovery is rowcount-gated on stale AND hash-less AND 'searching'."""
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=1),
            kind="episode",
            status="pending",
            enqueued_at=1_700_000_000,
            followed_id=follow_of(store, MediaRef(tvdb_id=1), "episode"),
        )
    )
    store.wanted.claim_for_search(wid, 1_700_000_100)

    # Not stale yet (last_search_at == threshold is NOT < threshold).
    assert store.wanted.reclaim_stale_searching(wid, 1_700_000_100) is False
    still = store.wanted.get(wid)
    assert still is not None and still.status == "searching"

    # Stale → recovered exactly once; the second call finds nothing to recover.
    assert store.wanted.reclaim_stale_searching(wid, 1_700_000_200) is True
    recovered = store.wanted.get(wid)
    assert recovered is not None and recovered.status == "pending"
    assert store.wanted.reclaim_stale_searching(wid, 1_700_000_200) is False


def test_reclaim_stale_searching_never_reverts_a_completed_grab(store: ConcreteAcquireStore) -> None:
    """Regression (PR #320 review, F-B2): the recovery must not clobber a grab.

    The get-then-set form read ``status='searching'`` at the top of the pass and
    wrote ``'pending'`` seconds later — by which time a concurrent runner could
    have completed the grab. The write then DELETED that grab's status while its
    torrent kept downloading. The atomic form refuses both shapes: a row already
    'grabbed', and a 'searching' row that still holds its hash (the §11(d)
    crash window).
    """
    grabbed = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=2),
            kind="episode",
            status="pending",
            enqueued_at=1_700_000_000,
            followed_id=follow_of(store, MediaRef(tvdb_id=2), "episode"),
        )
    )
    store.wanted.claim_for_search(grabbed, 1_700_000_100)
    store.wanted.mark_grabbed(grabbed, "beefcafe")

    assert store.wanted.reclaim_stale_searching(grabbed, 1_700_000_999) is False
    row = store.wanted.get(grabbed)
    assert row is not None
    assert row.status == "grabbed", f"a completed grab must never be reverted; got {row.status!r}"
    assert row.grabbed_hash == "beefcafe"

    # Same refusal for the crash window: 'searching' but hash already persisted.
    store.wanted.set_status(grabbed, "searching")
    assert store.wanted.reclaim_stale_searching(grabbed, 1_700_000_999) is False
    crash_window = store.wanted.get(grabbed)
    assert crash_window is not None and crash_window.status == "searching"
    assert crash_window.grabbed_hash == "beefcafe"


def test_reclaim_stale_searching_second_concurrent_caller_loses(tmp_path: Path) -> None:
    """Two stores racing the SAME stale row: exactly one recovery wins."""
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    store_a = seeded(build_acquire_store(cfg))
    store_b = build_acquire_store(cfg)
    try:
        wid = store_a.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=3),
                kind="episode",
                status="pending",
                enqueued_at=1_700_000_000,
                followed_id=1,
            )
        )
        store_a.wanted.claim_for_search(wid, 1_700_000_100)

        first = store_a.wanted.reclaim_stale_searching(wid, 1_700_000_200)
        second = store_b.wanted.reclaim_stale_searching(wid, 1_700_000_200)

        assert [first, second] == [True, False], "exactly one caller may win the recovery"
    finally:
        store_a.close()
        store_b.close()


def test_wanted_list_grabbed_returns_only_grabbed_rows(store: ConcreteAcquireStore) -> None:
    """list_grabbed (A4 downloads read-model) returns grabbed rows with their hash.

    A pending row must NOT surface; a grabbed row must carry its ``grabbed_hash``
    so the downloads panel can join it to the torrent client.
    """
    grabbed_id = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tmdb_id=1184918),
            kind="movie",
            status="pending",
            enqueued_at=1_700_000_100,
            followed_id=follow_of(store, MediaRef(tmdb_id=1184918), "movie"),
        )
    )
    store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=42),
            kind="episode",
            status="pending",
            enqueued_at=1_700_000_101,
            followed_id=follow_of(store, MediaRef(tvdb_id=42), "episode"),
        )
    )
    store.wanted.claim_for_search(grabbed_id, 1_700_000_200)
    store.wanted.mark_grabbed(grabbed_id, "ABCDEF0123456789")

    grabbed = store.wanted.list_grabbed()

    assert [w.id for w in grabbed] == [grabbed_id]
    assert grabbed[0].grabbed_hash == "ABCDEF0123456789"
    assert grabbed[0].status == "grabbed"
    # The still-pending row is not in list_grabbed (and vice-versa).
    assert grabbed_id not in {w.id for w in store.wanted.list_pending()}


def test_follow_substore_satisfies_protocol(store: ConcreteAcquireStore) -> None:
    """_FollowSubStore satisfies the FollowSubStore Protocol (all new methods present)."""
    from personalscraper.acquire._ports import FollowSubStore as FollowSubStoreProto

    follow_sub = store.follow
    expected_methods = ("add", "get", "find_by_ref", "list_active", "list_all", "set_active")
    missing = [m for m in expected_methods if not hasattr(follow_sub, m)]
    assert isinstance(follow_sub, FollowSubStoreProto), (
        f"Expected _FollowSubStore to satisfy the FollowSubStore Protocol; missing: {missing}"
    )


def test_wanted_round_trip_and_status_transition(store: ConcreteAcquireStore) -> None:
    """A WantedItem round-trips, then a status transition is observable."""
    item = WantedItem(
        media_ref=MediaRef(tvdb_id=42),
        kind="episode",
        status="pending",
        enqueued_at=1_700_000_100,
        season=2,
        episode=5,
        attempts=0,
        followed_id=follow_of(store, MediaRef(tvdb_id=42), "episode"),
    )
    wid = store.wanted.add(item)
    fetched = store.wanted.get(wid)
    # The fetched item carries the persisted rowid (RP5b WantedItem.id); a fresh
    # 'pending' row has no grabbed_hash. Compare against the item with id set.
    assert fetched == replace(item, id=wid)

    store.wanted.set_status(wid, "grabbed")
    after = store.wanted.get(wid)
    assert after is not None
    assert after.status == "grabbed"
    # All other fields are unchanged by the transition.
    assert after.media_ref == item.media_ref
    assert after.season == 2
    assert after.episode == 5


def test_wanted_list_pending_partial_index_path(store: ConcreteAcquireStore) -> None:
    """list_pending returns only 'pending' rows (exercises idx_wanted_pending)."""
    pending = WantedItem(
        media_ref=MediaRef(tvdb_id=1),
        kind="movie",
        status="pending",
        enqueued_at=10,
        followed_id=follow_of(store, MediaRef(tvdb_id=1), "movie"),
    )
    grabbed = WantedItem(
        media_ref=MediaRef(tvdb_id=2),
        kind="movie",
        status="grabbed",
        enqueued_at=20,
        followed_id=follow_of(store, MediaRef(tvdb_id=2), "movie"),
    )
    done = WantedItem(
        media_ref=MediaRef(tvdb_id=3),
        kind="episode",
        status="done",
        enqueued_at=30,
        season=1,
        episode=1,
        followed_id=follow_of(store, MediaRef(tvdb_id=3), "episode"),
    )
    pid = store.wanted.add(pending)
    store.wanted.add(grabbed)
    store.wanted.add(done)

    listed = store.wanted.list_pending()
    assert [w.media_ref.tvdb_id for w in listed] == [1]
    # Round-trip equality on the single pending item too (id now populated).
    assert store.wanted.get(pid) == replace(pending, id=pid)


# ---------------------------------------------------------------------------
# acq-states — search verdict + available status
# ---------------------------------------------------------------------------


def test_wanted_round_trips_search_verdict_fields(store: ConcreteAcquireStore) -> None:
    """The two new verdict fields round-trip through add() + get()."""
    item = WantedItem(
        media_ref=MediaRef(tvdb_id=99),
        kind="episode",
        status="pending",
        enqueued_at=1_700_000_300,
        season=1,
        episode=6,
        last_search_outcome="no_candidates",
        last_search_found=0,
        followed_id=follow_of(store, MediaRef(tvdb_id=99), "episode"),
    )
    wid = store.wanted.add(item)
    fetched = store.wanted.get(wid)
    assert fetched is not None
    assert fetched.last_search_outcome == "no_candidates"
    assert fetched.last_search_found == 0


def test_wanted_verdict_defaults_to_none_for_new_item(store: ConcreteAcquireStore) -> None:
    """A WantedItem without verdict fields stores and returns None (not 0)."""
    item = WantedItem(
        media_ref=MediaRef(tvdb_id=100),
        kind="movie",
        status="pending",
        enqueued_at=1_700_000_400,
        followed_id=follow_of(store, MediaRef(tvdb_id=100), "movie"),
    )
    wid = store.wanted.add(item)
    fetched = store.wanted.get(wid)
    assert fetched is not None
    assert fetched.last_search_outcome is None
    assert fetched.last_search_found is None


def test_record_search_outcome_persists_and_get_returns(store: ConcreteAcquireStore) -> None:
    """record_search_outcome writes outcome+found; get() reads them back."""
    item = WantedItem(
        media_ref=MediaRef(tvdb_id=101),
        kind="episode",
        status="pending",
        enqueued_at=1_700_000_500,
        season=2,
        episode=3,
        followed_id=follow_of(store, MediaRef(tvdb_id=101), "episode"),
    )
    wid = store.wanted.add(item)
    store.wanted.record_search_outcome(wid, "all_filtered", 0)
    fetched = store.wanted.get(wid)
    assert fetched is not None
    assert fetched.last_search_outcome == "all_filtered"
    assert fetched.last_search_found == 0


def test_record_search_outcome_counts_the_outages_in_a_row(store: ConcreteAcquireStore) -> None:
    """Each search an outage ended adds one to the row's streak; a search a tracker answered ends it."""
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=103),
            kind="episode",
            status="pending",
            enqueued_at=1_700_000_500,
            season=2,
            episode=3,
            followed_id=follow_of(store, MediaRef(tvdb_id=103), "episode"),
        )
    )

    def streak() -> int:
        fetched = store.wanted.get(wid)
        assert fetched is not None
        return fetched.outage_streak

    assert streak() == 0
    for expected, outcome in enumerate(("trackers_unavailable", "circuit_open", "search_api_error"), start=1):
        store.wanted.record_search_outcome(wid, outcome, None)
        assert streak() == expected
    assert [row.outage_streak for row in store.wanted.list_pending() if row.id == wid] == [3]
    store.wanted.record_search_outcome(wid, "trackers_degraded", None)
    assert streak() == 0, "a healthy tracker answered: the outage is over for this row"
    store.wanted.record_search_outcome(wid, "trackers_unavailable", None)
    store.wanted.record_search_outcome(wid, "no_candidates", 0)
    assert streak() == 0


def test_record_search_outcome_found_none_round_trips_none(store: ConcreteAcquireStore) -> None:
    """found=None round-trips None (not 0): outage ≠ empty result."""
    item = WantedItem(
        media_ref=MediaRef(tvdb_id=102),
        kind="episode",
        status="pending",
        enqueued_at=1_700_000_600,
        season=1,
        episode=1,
        followed_id=follow_of(store, MediaRef(tvdb_id=102), "episode"),
    )
    wid = store.wanted.add(item)
    store.wanted.record_search_outcome(wid, "trackers_unavailable", None)
    fetched = store.wanted.get(wid)
    assert fetched is not None
    assert fetched.last_search_outcome == "trackers_unavailable"
    assert fetched.last_search_found is None


def test_list_available_returns_only_available_rows(store: ConcreteAcquireStore) -> None:
    """list_available returns only status='available' rows, FIFO order."""
    pending = WantedItem(
        media_ref=MediaRef(tvdb_id=1),
        kind="movie",
        status="pending",
        enqueued_at=10,
        followed_id=follow_of(store, MediaRef(tvdb_id=1), "movie"),
    )
    avail1 = WantedItem(
        media_ref=MediaRef(tvdb_id=2),
        kind="movie",
        status="available",
        enqueued_at=20,
        followed_id=follow_of(store, MediaRef(tvdb_id=2), "movie"),
    )
    avail2 = WantedItem(
        media_ref=MediaRef(tvdb_id=3),
        kind="episode",
        status="available",
        enqueued_at=30,
        season=1,
        episode=1,
        followed_id=follow_of(store, MediaRef(tvdb_id=3), "episode"),
    )
    grabbed = WantedItem(
        media_ref=MediaRef(tvdb_id=4),
        kind="episode",
        status="grabbed",
        enqueued_at=40,
        season=2,
        episode=5,
        followed_id=follow_of(store, MediaRef(tvdb_id=4), "episode"),
    )
    store.wanted.add(pending)
    aid1 = store.wanted.add(avail1)
    aid2 = store.wanted.add(avail2)
    store.wanted.add(grabbed)

    available = store.wanted.list_available()
    assert len(available) == 2
    assert [w.id for w in available] == [aid1, aid2]  # FIFO order
    assert all(w.status == "available" for w in available)


def test_add_wanted_item_with_status_available_round_trips(store: ConcreteAcquireStore) -> None:
    """A WantedItem constructed with status='available' round-trips correctly."""
    item = WantedItem(
        media_ref=MediaRef(tvdb_id=103),
        kind="episode",
        status="available",
        enqueued_at=1_700_000_700,
        season=3,
        episode=4,
        last_search_outcome="available",
        last_search_found=3,
        followed_id=follow_of(store, MediaRef(tvdb_id=103), "episode"),
    )
    wid = store.wanted.add(item)
    fetched = store.wanted.get(wid)
    assert fetched is not None
    assert fetched.status == "available"
    assert fetched.last_search_outcome == "available"
    assert fetched.last_search_found == 3

    # It also shows up in list_available.
    available = store.wanted.list_available()
    assert wid in [w.id for w in available]


def test_claim_for_grab_claims_an_available_row_and_stamps_it(store: ConcreteAcquireStore) -> None:
    """claim_for_grab wins on an 'available' row and stamps last_search_at, never attempts."""
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=201),
            kind="movie",
            status="available",
            enqueued_at=1_700_000_000,
            last_search_outcome="available",
            last_search_found=4,
            followed_id=follow_of(store, MediaRef(tvdb_id=201), "movie"),
        )
    )

    assert store.wanted.claim_for_grab(wid, 1_700_000_900) is True

    claimed = store.wanted.get(wid)
    assert claimed is not None
    assert claimed.status == "searching"
    assert claimed.attempts == 0, "a grab claim is no search: it never feeds the counter the escalation reads"
    assert claimed.last_search_at == 1_700_000_900
    # The claim never touches the search pass's verdict.
    assert claimed.last_search_outcome == "available"
    assert claimed.last_search_found == 4


def test_claim_for_grab_refuses_a_pending_row(store: ConcreteAcquireStore) -> None:
    """A 'pending' row is the SEARCH pass's — claim_for_grab must not take it.

    Without the ``status='available'`` guard the grab pass would reach into the
    pending backlog and re-search the whole queue (NE-DOIT-PAS-8).
    """
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=202),
            kind="movie",
            status="pending",
            enqueued_at=1_700_000_000,
            followed_id=follow_of(store, MediaRef(tvdb_id=202), "movie"),
        )
    )

    assert store.wanted.claim_for_grab(wid, 1_700_000_900) is False

    untouched = store.wanted.get(wid)
    assert untouched is not None
    assert untouched.status == "pending"
    assert untouched.attempts == 0, "a lost claim must not stamp attempts"
    assert untouched.last_search_at is None


def test_claim_for_grab_second_concurrent_claim_loses(tmp_path: Path) -> None:
    """Two handles racing on one 'available' row → exactly one True (atomic claim).

    Same serialisation guarantee as ``claim_for_search``: ``BEGIN IMMEDIATE`` +
    ``WHERE status='available'`` means the loser sees 'searching' (rowcount==0)
    and must skip, so one item is never grabbed twice.
    """
    cfg = AcquireConfig(db_path=tmp_path / "acquire_grab_race.db")
    store1 = seeded(build_acquire_store(cfg))
    store2 = build_acquire_store(cfg)
    try:
        wid = store1.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=203),
                kind="movie",
                status="available",
                enqueued_at=1_700_000_000,
                followed_id=1,
            )
        )
        result1 = store1.wanted.claim_for_grab(wid, 1_700_000_900)
        result2 = store2.wanted.claim_for_grab(wid, 1_700_000_900)

        assert [result1, result2].count(True) == 1, f"exactly one claim must win; got {result1=}, {result2=}"
        item = store1.wanted.get(wid)
        assert item is not None
        assert item.status == "searching"
        assert item.attempts == 0, "a grab claim stamps no attempt, the loser's no-op included"
    finally:
        store1.close()
        store2.close()


def test_seed_round_trip_and_marks(store: ConcreteAcquireStore) -> None:
    """A SeedObligation round-trips and find_by_dispatched_path resolves it."""
    obligation = SeedObligation(
        info_hash="abcdef0123456789",
        source_tracker="draupnirr",
        min_seed_time_s=259200,
        min_ratio=1.5,
        added_at=1_700_000_200,
        dispatched_path="/Volumes/Disk1/Movies/Example (2024)",
    )
    oid = store.seed.add(obligation)
    found = store.seed.find_by_dispatched_path(Path("/Volumes/Disk1/Movies/Example (2024)"))
    assert found == replace(obligation, id=oid)

    # mark_satisfied makes it inactive → no longer found.
    store.seed.mark_satisfied(oid, satisfied_at=1_700_000_999)
    assert store.seed.find_by_dispatched_path(Path("/Volumes/Disk1/Movies/Example (2024)")) is None


def test_seed_reads_carry_the_row_id(store: ConcreteAcquireStore) -> None:
    """Every seed read returns the obligation with its row id (K0 P6)."""
    obligation = SeedObligation(
        info_hash="feedface00112233",
        source_tracker="draupnirr",
        min_seed_time_s=259200,
        min_ratio=1.5,
        added_at=1_700_000_200,
        dispatched_path="/Volumes/Disk1/Movies/Id (2024)",
    )
    oid = store.seed.add(obligation)
    by_hash = store.seed.find_active_by_hash("feedface00112233")
    by_path = store.seed.find_by_dispatched_path(Path("/Volumes/Disk1/Movies/Id (2024)"))
    under = store.seed.find_active_under(Path("/Volumes/Disk1/Movies"))
    assert by_hash is not None and by_hash.id == oid
    assert by_path is not None and by_path.id == oid
    assert [o.id for o in under] == [oid]
    assert obligation.id is None, "constructions without an id stay valid"


def test_seed_mark_breached(store: ConcreteAcquireStore) -> None:
    """mark_breached sets breached_at without satisfying the obligation."""
    obligation = SeedObligation(
        info_hash="ff00ff00",
        source_tracker="c411",
        min_seed_time_s=100,
        min_ratio=2.0,
        added_at=500,
        dispatched_path="/data/x",
    )
    oid = store.seed.add(obligation)
    store.seed.mark_breached(oid, breached_at=777)
    # Still active (not satisfied/released) so still found; breached_at is set.
    found = store.seed.find_by_dispatched_path(Path("/data/x"))
    assert found is not None
    assert found.breached_at == 777
    assert found.satisfied_at is None


def test_mark_breached_under_descendant_and_count(store: ConcreteAcquireStore) -> None:
    """mark_breached_under breaches an active descendant obligation and returns the count."""
    obligation = SeedObligation(
        info_hash="under111",
        source_tracker="draupnirr",
        min_seed_time_s=999999,
        min_ratio=1.0,
        added_at=1_700_000_000,
        dispatched_path="/data/tv/Show/Season 01/ep.mkv",
    )
    store.seed.add(obligation)

    # Breach by parent directory — the descendant obligation is stamped.
    count = store.seed.mark_breached_under(Path("/data/tv/Show"), breached_at=4242)
    assert count == 1

    found = store.seed.find_by_dispatched_path(Path("/data/tv/Show/Season 01/ep.mkv"))
    assert found is not None
    assert found.breached_at == 4242
    assert found.satisfied_at is None


def test_mark_breached_under_boundary_safe_no_sibling(store: ConcreteAcquireStore) -> None:
    """mark_breached_under does NOT breach a sibling-prefix obligation (boundary-safe LIKE)."""
    obligation = SeedObligation(
        info_hash="under222",
        source_tracker="c411",
        min_seed_time_s=999999,
        min_ratio=1.0,
        added_at=1_700_000_001,
        dispatched_path="/data/tv/Show-Other/stray.mkv",
    )
    store.seed.add(obligation)

    # "/data/tv/Show" must NOT match "/data/tv/Show-Other/...".
    count = store.seed.mark_breached_under(Path("/data/tv/Show"), breached_at=99)
    assert count == 0

    found = store.seed.find_by_dispatched_path(Path("/data/tv/Show-Other/stray.mkv"))
    assert found is not None
    assert found.breached_at is None


def test_mark_breached_under_excludes_released(store: ConcreteAcquireStore) -> None:
    """mark_breached_under skips already-released obligations (released_at IS NOT NULL)."""
    obligation = SeedObligation(
        info_hash="under333",
        source_tracker="draupnirr",
        min_seed_time_s=999999,
        min_ratio=1.0,
        added_at=1_700_000_002,
        dispatched_path="/data/movies/Film",
        released_at=1_700_000_900,
    )
    store.seed.add(obligation)

    count = store.seed.mark_breached_under(Path("/data/movies/Film"), breached_at=55)
    assert count == 0


def test_mark_breached_under_idempotent_skips_already_breached(store: ConcreteAcquireStore) -> None:
    """A second mark_breached_under on the same path is a no-op (idempotent count=0)."""
    obligation = SeedObligation(
        info_hash="under444",
        source_tracker="draupnirr",
        min_seed_time_s=999999,
        min_ratio=1.0,
        added_at=1_700_000_003,
        dispatched_path="/data/movies/Repeat",
    )
    store.seed.add(obligation)

    first = store.seed.mark_breached_under(Path("/data/movies/Repeat"), breached_at=10)
    assert first == 1
    # Second call must not re-stamp (breached_at IS NULL guard) → count 0.
    second = store.seed.mark_breached_under(Path("/data/movies/Repeat"), breached_at=20)
    assert second == 0
    found = store.seed.find_by_dispatched_path(Path("/data/movies/Repeat"))
    assert found is not None
    assert found.breached_at == 10


def test_find_active_under_exact_match(store: ConcreteAcquireStore) -> None:
    """find_active_under returns an obligation whose dispatched_path exactly matches path."""
    obligation = SeedObligation(
        info_hash="aaa111",
        source_tracker="draupnirr",
        min_seed_time_s=100,
        min_ratio=1.0,
        added_at=1_700_000_000,
        dispatched_path="/data/tv/The Show",
    )
    store.seed.add(obligation)

    results = store.seed.find_active_under(Path("/data/tv/The Show"))
    assert len(results) == 1
    assert results[0].info_hash == "aaa111"


def test_find_active_under_descendant(store: ConcreteAcquireStore) -> None:
    """find_active_under matches a dispatched_path that is a descendant of path."""
    obligation = SeedObligation(
        info_hash="bbb222",
        source_tracker="c411",
        min_seed_time_s=200,
        min_ratio=2.0,
        added_at=1_700_000_001,
        dispatched_path="/data/tv/The Show/Season 01/episode.mkv",
    )
    store.seed.add(obligation)

    # Querying the parent directory finds the file obligation underneath.
    results = store.seed.find_active_under(Path("/data/tv/The Show"))
    assert len(results) == 1
    assert results[0].info_hash == "bbb222"

    # Querying a higher ancestor also finds it.
    results = store.seed.find_active_under(Path("/data/tv"))
    assert len(results) == 1


def test_find_active_under_no_sibling_prefix_match(store: ConcreteAcquireStore) -> None:
    """find_active_under does NOT match a sibling-prefix path.

    ``/a/b`` must NOT match ``/a/bc`` or ``/a/b-other`` — the LIKE is boundary-safe.
    """
    obligation = SeedObligation(
        info_hash="ccc333",
        source_tracker="draupnirr",
        min_seed_time_s=300,
        min_ratio=1.0,
        added_at=1_700_000_002,
        dispatched_path="/data/tv/The Show-Other/stray.mkv",
    )
    store.seed.add(obligation)

    # /data/tv/The Show should NOT match /data/tv/The Show-Other/stray.mkv
    results = store.seed.find_active_under(Path("/data/tv/The Show"))
    assert len(results) == 0

    # /data/tv/The should NOT match /data/tv/The Show-Other/stray.mkv either
    results = store.seed.find_active_under(Path("/data/tv/The"))
    assert len(results) == 0


def test_find_active_under_excludes_released(store: ConcreteAcquireStore) -> None:
    """find_active_under excludes obligations with released_at IS NOT NULL."""
    obligation = SeedObligation(
        info_hash="ddd444",
        source_tracker="c411",
        min_seed_time_s=400,
        min_ratio=1.0,
        added_at=1_700_000_003,
        dispatched_path="/data/movies/Film",
        released_at=1_700_000_999,  # already released
    )
    store.seed.add(obligation)

    results = store.seed.find_active_under(Path("/data/movies/Film"))
    assert len(results) == 0


def test_find_active_under_returns_multiple_descendants(store: ConcreteAcquireStore) -> None:
    """find_active_under returns all active obligations under a directory."""
    obligations = [
        SeedObligation(
            info_hash="eee1",
            source_tracker="draupnirr",
            min_seed_time_s=100,
            min_ratio=1.0,
            added_at=1_700_000_100,
            dispatched_path="/data/tv/Show/S01/E01.mkv",
        ),
        SeedObligation(
            info_hash="eee2",
            source_tracker="draupnirr",
            min_seed_time_s=200,
            min_ratio=1.0,
            added_at=1_700_000_200,
            dispatched_path="/data/tv/Show/S01/E02.mkv",
        ),
        SeedObligation(
            info_hash="eee3",
            source_tracker="c411",
            min_seed_time_s=300,
            min_ratio=2.0,
            added_at=1_700_000_300,
            dispatched_path="/data/tv/Show/S02/E01.mkv",
        ),
    ]
    for obl in obligations:
        store.seed.add(obl)

    results = store.seed.find_active_under(Path("/data/tv/Show"))
    assert len(results) == 3
    info_hashes = {r.info_hash for r in results}
    assert info_hashes == {"eee1", "eee2", "eee3"}


def test_ratio_upsert_round_trip(store: ConcreteAcquireStore) -> None:
    """ratio.upsert inserts then updates the same PK row (data-carrier)."""
    initial = RatioState(
        tracker_name="draupnirr",
        observed_ratio=1.2,
        accumulated_seed_time_s=3600,
        hnr_count=0,
        updated_at=1000,
    )
    store.ratio.upsert(initial)
    assert store.ratio.get("draupnirr") == initial

    # Upsert again on the same PK must REPLACE, not duplicate.
    updated = RatioState(
        tracker_name="draupnirr",
        observed_ratio=1.9,
        accumulated_seed_time_s=7200,
        hnr_count=1,
        updated_at=2000,
    )
    store.ratio.upsert(updated)
    assert store.ratio.get("draupnirr") == updated


def test_ratio_get_missing_returns_none(store: ConcreteAcquireStore) -> None:
    """ratio.get on an unknown tracker returns None."""
    assert store.ratio.get("nonexistent") is None


# ---------------------------------------------------------------------------
# CHECK-constraint liveness (mutation-proof guard)
# ---------------------------------------------------------------------------


def test_wanted_status_check_is_live(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Writing an out-of-CHECK status via raw SQL is rejected (CHECK is live).

    Proves the schema CHECK constraints are enforced, not decorative.  We open a
    SECOND connection bypassing the store's transaction wrappers and attempt a
    direct UPDATE to an illegal status.
    """
    item = WantedItem(
        media_ref=MediaRef(tvdb_id=7),
        kind="movie",
        status="pending",
        enqueued_at=1,
        followed_id=follow_of(store, MediaRef(tvdb_id=7), "movie"),
    )
    wid = store.wanted.add(item)

    raw = sqlite3.connect(str(tmp_path / "acquire.db"))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute("UPDATE wanted SET status = 'bogus_status' WHERE id = ?", (wid,))
            raw.commit()
    finally:
        raw.close()
    # The stored value is still the legal one.
    fetched = store.wanted.get(wid)
    assert fetched is not None
    assert fetched.status == "pending"


def test_wanted_kind_check_is_live(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Inserting an out-of-CHECK kind via raw SQL is rejected (CHECK is live)."""
    _ = store.wanted  # ensure the schema exists before the raw connection probes it
    raw = sqlite3.connect(str(tmp_path / "acquire.db"))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "INSERT INTO wanted (media_ref_json, kind, status, enqueued_at) "
                "VALUES ('{}', 'bogus_kind', 'pending', 1)"
            )
            raw.commit()
    finally:
        raw.close()


@pytest.mark.parametrize("fresh_store_beside", [False, True], ids=["no-store", "fresh-store-beside"])
def test_a_quarantined_store_is_never_replaced_by_a_fresh_one(tmp_path: Path, fresh_store_beside: bool) -> None:
    """A quarantine file beside acquire.db: every open raises, and no fresh database is created (row 696).

    An empty store holds no obligation, and every deleter would read it as « nothing owed ». The
    quarantine stays a standing unknown until a hand moves the file aside or restores a backup.

    Design: docs/reference/storage.md#acquire-store-quarantine
    Contract: While a ``<db>.corrupt-*`` file sits beside acquire.db, every writable open raises
    AcquireCorruptError and no database is created.
    """
    db = tmp_path / "acquire.db"
    if fresh_store_beside:
        # The empty, schema-complete store an earlier code created after the quarantine.
        earlier = ConcreteAcquireStore(db)
        _ = earlier.seed
        earlier.close()
    quarantine = tmp_path / "acquire.db.corrupt-1700000000"
    quarantine.write_bytes(b"the corrupt store, moved aside")

    store = ConcreteAcquireStore(db)
    try:
        with pytest.raises(AcquireCorruptError) as raised:
            _ = store.seed
    finally:
        store.close()

    assert raised.value.quarantine_path == quarantine
    assert "no database is created" in str(raised.value)
    assert db.exists() is fresh_store_beside


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
@pytest.mark.parametrize("quarantined", [True, False], ids=["quarantine-beside", "nothing-beside"])
def test_a_directory_that_cannot_be_listed_is_an_unknown_and_no_fresh_store_is_created(
    tmp_path: Path, quarantined: bool
) -> None:
    """The store's folder cannot be listed: the open raises, and no fresh database is created (row 696, a1 #1).

    A folder that cannot be listed cannot tell whether a quarantine file lies in it; an empty store
    opened there would answer « nothing owed » to every deleter.

    Design: docs/reference/storage.md#acquire-store-quarantine
    Contract: While the folder of acquire.db cannot be listed, every writable open raises
    AcquireCorruptError and no database is created.
    """
    folder = tmp_path / "data"
    folder.mkdir()
    db = folder / "acquire.db"
    if quarantined:
        (folder / "acquire.db.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")

    store = ConcreteAcquireStore(db)
    folder.chmod(0o300)
    try:
        with pytest.raises(AcquireCorruptError, match="cannot be listed"):
            _ = store.seed
    finally:
        folder.chmod(0o700)
        store.close()

    assert not db.exists()


# ---------------------------------------------------------------------------
# Error isinstance hierarchy
# ---------------------------------------------------------------------------


def test_acquire_errors_subclass_core_markers() -> None:
    """Each Acquire* error isinstance-matches its core Sqlite* marker."""
    assert issubclass(AcquireLockError, SqliteLockError)
    assert issubclass(AcquireCorruptError, SqliteCorruptError)
    assert issubclass(AcquireMigrationError, SqliteMigrationError)

    lock_err = AcquireLockError(4321)
    assert isinstance(lock_err, SqliteLockError)
    assert lock_err.pid == 4321
    assert "4321" in str(lock_err)

    mig_err = AcquireMigrationError(1)
    assert isinstance(mig_err, SqliteMigrationError)
    assert mig_err.version == 1
    assert "001" in str(mig_err)

    corrupt_err = AcquireCorruptError(Path("/db/acquire.db"), Path("/db/acquire.db.corrupt-1"))
    assert isinstance(corrupt_err, SqliteCorruptError)
    assert corrupt_err.db_path == Path("/db/acquire.db")
    assert corrupt_err.quarantine_path == Path("/db/acquire.db.corrupt-1")


# ---------------------------------------------------------------------------
# _WatchSubStore — real round-trip on tmp acquire.db
# ---------------------------------------------------------------------------


def test_watch_get_returns_none_when_never_set(store):
    """watch.get_last_successful_run_at returns None before any write."""
    assert store.watch.get_last_successful_run_at() is None


def test_watch_set_then_get_round_trip(store):
    """watch.set_last_successful_run_at persists a value readable by get."""
    store.watch.set_last_successful_run_at(1234.5)
    assert store.watch.get_last_successful_run_at() == 1234.5


def test_watch_set_upsert_overwrites_previous_value(store):
    """A second set_last_successful_run_at upserts (replaces, not duplicates)."""
    store.watch.set_last_successful_run_at(1234.5)
    store.watch.set_last_successful_run_at(2000.0)
    assert store.watch.get_last_successful_run_at() == 2000.0
    # Verify no duplicate rows — only one canonical key should exist.
    conn = store.watch._conn
    conn.row_factory = lambda cursor, row: row[0]
    count: int = conn.execute("SELECT COUNT(*) FROM watch_state WHERE key = 'last_successful_run_at'").fetchone()
    assert count == 1


def test_mark_done_closes_an_available_row(store: ConcreteAcquireStore) -> None:
    """Regression (PR #320 review cycle 2, M3): 'available' is OPEN and must close.

    ``mark_done``'s status filter was the literal
    ``('pending', 'searching', 'grabbed')`` — written before the ``available``
    state existed and never updated. An owned row sitting at ``available``
    therefore refused to close, even though ownership (the file is ON DISK) is
    the strongest signal there is. The row stayed « À récupérer » and the grab
    pass kept a standing order to re-download media the library already had.
    """
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=91),
            kind="episode",
            status="pending",
            enqueued_at=1_700_000_100,
            followed_id=follow_of(store, MediaRef(tvdb_id=91), "episode"),
        )
    )
    store.wanted.claim_for_search(wid, 1_700_000_200)
    store.wanted.record_search_outcome(wid, "available", 3)
    store.wanted.set_status(wid, "available")

    assert store.wanted.mark_done(wid) is True
    row = store.wanted.get(wid)
    assert row is not None and row.status == "done"


def test_mark_done_covers_every_open_status_and_no_closed_one(store: ConcreteAcquireStore) -> None:
    """The filter is derived from OPEN_WANTED_STATUSES — all four, and only those."""
    from personalscraper.acquire.domain import OPEN_WANTED_STATUSES

    for offset, status in enumerate(sorted(OPEN_WANTED_STATUSES)):
        wid = store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=1000 + offset),
                kind="episode",
                status="pending",
                enqueued_at=1_700_000_100,
                followed_id=follow_of(store, MediaRef(tvdb_id=1000 + offset), "episode"),
            )
        )
        store.wanted.set_status(wid, status)  # type: ignore[arg-type]
        assert store.wanted.mark_done(wid) is True, f"an owned {status!r} row must close"
        assert store.wanted.mark_done(wid) is False, "closing twice must be a no-op (idempotent)"

    for offset, status in enumerate(("done", "abandoned")):
        wid = store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=2000 + offset),
                kind="episode",
                status="pending",
                enqueued_at=1_700_000_100,
                followed_id=follow_of(store, MediaRef(tvdb_id=2000 + offset), "episode"),
            )
        )
        store.wanted.set_status(wid, status)  # type: ignore[arg-type]
        assert store.wanted.mark_done(wid) is False, f"a closed {status!r} row must never be touched"


# ---------------------------------------------------------------------------
# Season-grab store methods — absorb_episodes / fallback_season
# ---------------------------------------------------------------------------


def test_absorb_episodes_transitions_status(store: ConcreteAcquireStore) -> None:
    """absorb_episodes() sets status='absorbed' + absorbed_by on matching rows."""
    now = 1_700_000_000
    # Create a season wanted (will get id assigned by INSERT).
    season_wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="season",
            status="pending",
            enqueued_at=now,
            season=3,
            episode=None,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "season"),
        )
    )
    # Create 3 episode wanteds.
    ep1 = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="episode",
            status="pending",
            enqueued_at=now,
            season=3,
            episode=1,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "episode"),
        )
    )
    ep2 = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="episode",
            status="pending",
            enqueued_at=now,
            season=3,
            episode=2,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "episode"),
        )
    )
    ep3 = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="episode",
            status="pending",
            enqueued_at=now,
            season=3,
            episode=3,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "episode"),
        )
    )

    absorbed = store.wanted.absorb_episodes(season_wid, (ep1, ep2, ep3))
    assert absorbed == (ep1, ep2, ep3), "the store answers with the ids it absorbed"

    for eid in (ep1, ep2, ep3):
        row = store.wanted.get(eid)
        assert row is not None
        assert row.status == "absorbed"
        assert row.absorbed_by == season_wid


def test_absorb_episodes_empty_ids_returns_zero(store: ConcreteAcquireStore) -> None:
    """absorb_episodes() with empty tuple returns no id without error."""
    assert store.wanted.absorb_episodes(1, ()) == ()


def test_absorb_episodes_skips_already_closed(store: ConcreteAcquireStore) -> None:
    """absorb_episodes() skips rows that are already done/abandoned."""
    now = 1_700_000_000
    season_wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="season",
            status="pending",
            enqueued_at=now,
            season=3,
            episode=None,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "season"),
        )
    )
    done_ep = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="episode",
            status="done",
            enqueued_at=now,
            season=3,
            episode=1,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "episode"),
        )
    )

    absorbed = store.wanted.absorb_episodes(season_wid, (done_ep,))
    assert absorbed == ()  # already closed, not absorbed
    row = store.wanted.get(done_ep)
    assert row is not None and row.status == "done"


def test_fallback_season_transitions_season_row(store: ConcreteAcquireStore) -> None:
    """fallback_season() transitions only an OPEN season row."""
    now = 1_700_000_000
    season_wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="season",
            status="pending",
            enqueued_at=now,
            season=3,
            episode=None,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "season"),
        )
    )

    ok = store.wanted.fallback_season(season_wid)
    assert ok
    row = store.wanted.get(season_wid)
    assert row is not None
    assert row.status == "fallback_episodes"


def test_fallback_season_refuses_episode_row(store: ConcreteAcquireStore) -> None:
    """fallback_season() refuses a non-season row (kind guard)."""
    now = 1_700_000_000
    ep_id = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="episode",
            status="pending",
            enqueued_at=now,
            season=3,
            episode=1,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "episode"),
        )
    )

    ok = store.wanted.fallback_season(ep_id)
    assert not ok
    row = store.wanted.get(ep_id)
    assert row is not None and row.status == "pending"


def test_fallback_season_refuses_already_closed(store: ConcreteAcquireStore) -> None:
    """fallback_season() refuses a row that is already closed (not OPEN)."""
    now = 1_700_000_000
    season_wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="season",
            status="done",
            enqueued_at=now,
            season=3,
            episode=None,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "season"),
        )
    )

    ok = store.wanted.fallback_season(season_wid)
    assert not ok


def test_fallback_season_idempotent(store: ConcreteAcquireStore) -> None:
    """fallback_season() is idempotent — second call returns False."""
    now = 1_700_000_000
    season_wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="season",
            status="pending",
            enqueued_at=now,
            season=3,
            episode=None,
            followed_id=follow_of(store, MediaRef(tvdb_id=12345), "season"),
        )
    )

    assert store.wanted.fallback_season(season_wid) is True
    assert store.wanted.fallback_season(season_wid) is False  # already fallback_episodes


# ---------------------------------------------------------------------------
# original_title (migration 024 — cross-language movie identity, #435)
# ---------------------------------------------------------------------------


def test_follow_add_persists_original_title(store: ConcreteAcquireStore) -> None:
    """#435: follow.add persists ``original_title`` on the INSERT.

    A movie followed under its French display title (« Avant d'aller dormir »)
    is released under its original English title (`Before I Go to Sleep`); the
    movie identity filter needs BOTH, so the column must survive the add.
    """
    series = FollowedSeries(
        media_ref=MediaRef(tmdb_id=204922),
        title="Avant d'aller dormir",
        added_at=1_700_000_000,
        kind="movie",
        year=2014,
        original_title="Before I Go to Sleep",
    )
    row_id = store.follow.add(series)
    fetched = store.follow.get(row_id)
    assert fetched is not None
    assert fetched.original_title == "Before I Go to Sleep"


def test_follow_add_conflict_does_not_erase_original_title(store: ConcreteAcquireStore) -> None:
    """#435: a re-add WITHOUT the original title must not erase the stored one.

    The ON CONFLICT reactivate path refreshes title/kind from the new payload;
    an add path that does not know the original title (older client, manual
    form) sends None, and COALESCE must keep the healed value.
    """
    ref = MediaRef(tmdb_id=204922)
    row_id = store.follow.add(
        FollowedSeries(
            media_ref=ref,
            title="Avant d'aller dormir",
            added_at=1_700_000_000,
            kind="movie",
            original_title="Before I Go to Sleep",
        )
    )
    again = store.follow.add(
        FollowedSeries(media_ref=ref, title="Avant d'aller dormir", added_at=1_700_000_100, kind="movie")
    )
    assert again == row_id
    fetched = store.follow.get(row_id)
    assert fetched is not None
    assert fetched.original_title == "Before I Go to Sleep", "conflict re-add must not erase original_title"


def test_follow_list_active_carries_original_title(store: ConcreteAcquireStore) -> None:
    """#435: list_active decodes original_title (the detect backfill reads it there)."""
    store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tmdb_id=204922),
            title="Avant d'aller dormir",
            added_at=1_700_000_000,
            kind="movie",
            original_title="Before I Go to Sleep",
        )
    )
    rows = store.follow.list_active()
    assert any(r.original_title == "Before I Go to Sleep" for r in rows)


def test_follow_merge_metadata_original_title_additive(store: ConcreteAcquireStore) -> None:
    """#435: merge_metadata writes original_title additively (COALESCE — None never clears)."""
    row_id = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tmdb_id=204922), title="Avant d'aller dormir", added_at=1, kind="movie")
    )
    store.follow.merge_metadata(
        row_id, poster_url=None, overview=None, year=None, original_title="Before I Go to Sleep"
    )
    fetched = store.follow.get(row_id)
    assert fetched is not None
    assert fetched.original_title == "Before I Go to Sleep"

    store.follow.merge_metadata(row_id, poster_url=None, overview=None, year=None, original_title=None)
    fetched = store.follow.get(row_id)
    assert fetched is not None
    assert fetched.original_title == "Before I Go to Sleep", "a None original_title must not erase the stored one"


@pytest.mark.parametrize(("held", "wrote"), [("searching", True), ("abandoned", False)])
def test_set_status_from_writes_only_over_the_status_named(store: ConcreteAcquireStore, held: str, wrote: bool) -> None:
    """``set_status_from`` writes only over the status it names, and says whether it wrote."""
    seeded(store)
    wanted_id = store.wanted.add(
        WantedItem(media_ref=MediaRef(tvdb_id=7), kind="movie", status="pending", enqueued_at=1, followed_id=1)
    )
    store.wanted.set_status(wanted_id, held)  # type: ignore[arg-type]

    assert store.wanted.set_status_from(wanted_id, "available", expected="searching") is wrote

    row = store.wanted.get(wanted_id)
    assert row is not None and row.status == ("available" if wrote else held)

"""Tests for outbox_repo plan §5.1 and outbox drainer plan §5.2.

§5.1 — OutboxRepo and PendingOpRepo public APIs:
- insert / fetch_pending round-trip for index_outbox
- mark_done / mark_failed / mark_deferred status transitions
- insert_pending_op_row / fetch_for_disk round-trip
- mark_replayed sets replayed_at
- purge_expired deletes rows older than TTL and returns correct count

§5.2 — Outbox drainer + publish_event:
- FIFO processing order
- Deduplication: 3 rows for same (disk_id, rel_path, filename) → only latest applied
- Retry on locked DB (mock OperationalError up to 3×)
- Deferred to pending_op when disk unreachable; replayed on remount
- All four op idempotence proofs (move, nfo_write, artwork_write, trailer_download)
- publish_event swallows exceptions and logs indexer.db.outbox_lost
- Drain idempotence property test (@given with Hypothesis)
"""

from __future__ import annotations

import json
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from personalscraper.indexer.config import IndexerConfig
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.outbox._disk import disk_id_for_path
from personalscraper.indexer.outbox._drain import drain, drain_if_present
from personalscraper.indexer.outbox._publish import publish_event
from personalscraper.indexer.outbox._types import DrainStats
from personalscraper.indexer.repos import outbox_repo
from personalscraper.indexer.schema import DiskRow, MediaItemRow, PathRow

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"

# Suppress "unused" F401 — ruff cannot see all uses when imports span both §5.1 and §5.2 sections.
__all__ = [
    "Any",
    "DrainStats",
    "drain",
    "drain_if_present",
    "publish_event",
    "IndexerConfig",
    "MediaItemRow",
    "PathRow",
    "json",
    "patch",
    "given",
    "settings",
    "st",
]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB seeded with the full migration chain.

    Returns:
        An open :class:`sqlite3.Connection` with the full schema applied.
    """
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    return c


def _insert_disk(conn: sqlite3.Connection, label: str = "TestDisk") -> int:
    """Insert a minimal disk row and return its id.

    Args:
        conn: Open SQLite connection.
        label: Display label for the disk.

    Returns:
        Rowid of the newly inserted disk row.
    """
    from personalscraper.indexer.repos import disk_repo

    row = DiskRow(
        id=0,
        uuid=f"uuid-{label}",
        label=label,
        mount_path=f"/Volumes/{label}",
        last_seen_at=int(time.time()),
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )
    return disk_repo.insert(conn, row)


# ---------------------------------------------------------------------------
# OutboxRepo — insert / fetch_pending
# ---------------------------------------------------------------------------


def test_insert_returns_positive_rowid(conn: sqlite3.Connection) -> None:
    """insert() returns a positive integer rowid on success."""
    rowid = outbox_repo.insert(conn, source="dispatch", op="move", payload_json='{"op":"move"}')
    assert isinstance(rowid, int)
    assert rowid > 0


def test_insert_sets_pending_status(conn: sqlite3.Connection) -> None:
    """Inserted row has status='pending' and processed_at=NULL."""
    rowid = outbox_repo.insert(conn, source="scraper", op="nfo_write", payload_json='{"op":"nfo_write"}')
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM index_outbox WHERE id = ?", (rowid,)).fetchone()
    assert row is not None
    assert row["status"] == "pending"
    assert row["processed_at"] is None


def test_fetch_pending_returns_fifo_order(conn: sqlite3.Connection) -> None:
    """fetch_pending() returns pending rows ordered by id ASC (FIFO)."""
    id1 = outbox_repo.insert(conn, source="dispatch", op="move", payload_json='{"n":1}')
    id2 = outbox_repo.insert(conn, source="scraper", op="nfo_write", payload_json='{"n":2}')
    id3 = outbox_repo.insert(conn, source="trailers", op="trailer_download", payload_json='{"n":3}')

    rows = outbox_repo.fetch_pending(conn)
    assert len(rows) == 3
    assert [r.id for r in rows] == [id1, id2, id3]


def test_fetch_pending_respects_limit(conn: sqlite3.Connection) -> None:
    """fetch_pending(limit=2) returns at most 2 rows even when more exist."""
    for i in range(5):
        outbox_repo.insert(conn, source="dispatch", op="move", payload_json=f'{{"n":{i}}}')

    rows = outbox_repo.fetch_pending(conn, limit=2)
    assert len(rows) == 2


def test_fetch_pending_excludes_non_pending(conn: sqlite3.Connection) -> None:
    """fetch_pending() excludes rows already marked done/failed/deferred."""
    id_pending = outbox_repo.insert(conn, source="dispatch", op="move", payload_json='{"n":1}')
    id_done = outbox_repo.insert(conn, source="scraper", op="nfo_write", payload_json='{"n":2}')
    outbox_repo.mark_done(conn, id_done)

    rows = outbox_repo.fetch_pending(conn)
    ids = [r.id for r in rows]
    assert id_pending in ids
    assert id_done not in ids


# ---------------------------------------------------------------------------
# OutboxRepo — mark_done / mark_failed / mark_deferred
# ---------------------------------------------------------------------------


def test_mark_done_sets_status_and_processed_at(conn: sqlite3.Connection) -> None:
    """mark_done() sets status='done' and a non-NULL processed_at."""
    row_id = outbox_repo.insert(conn, source="dispatch", op="move", payload_json="{}")
    before = int(time.time())
    outbox_repo.mark_done(conn, row_id)
    after = int(time.time())

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert row is not None
    assert row["status"] == "done"
    assert before <= row["processed_at"] <= after


def test_mark_failed_sets_status(conn: sqlite3.Connection) -> None:
    """mark_failed() sets status='failed' and records processed_at."""
    row_id = outbox_repo.insert(conn, source="dispatch", op="move", payload_json="{}")
    outbox_repo.mark_failed(conn, row_id)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert row is not None
    assert row["status"] == "failed"
    assert row["processed_at"] is not None


def test_mark_deferred_sets_status(conn: sqlite3.Connection) -> None:
    """mark_deferred() sets status='deferred' and records processed_at."""
    row_id = outbox_repo.insert(conn, source="trailers", op="trailer_download", payload_json="{}")
    outbox_repo.mark_deferred(conn, row_id)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert row is not None
    assert row["status"] == "deferred"
    assert row["processed_at"] is not None


def test_mark_done_removes_row_from_fetch_pending(conn: sqlite3.Connection) -> None:
    """A row marked done no longer appears in fetch_pending results."""
    row_id = outbox_repo.insert(conn, source="dispatch", op="move", payload_json="{}")
    assert len(outbox_repo.fetch_pending(conn)) == 1

    outbox_repo.mark_done(conn, row_id)
    assert outbox_repo.fetch_pending(conn) == []


# ---------------------------------------------------------------------------
# PendingOpRepo — insert_pending_op_row / fetch_for_disk
# ---------------------------------------------------------------------------


def test_insert_pending_op_row_returns_positive_rowid(conn: sqlite3.Connection) -> None:
    """insert_pending_op_row() returns a positive rowid on success."""
    disk_id = _insert_disk(conn)
    rowid = outbox_repo.insert_pending_op_row(conn, disk_id=disk_id, op="move", payload_json='{"op":"move"}')
    assert isinstance(rowid, int)
    assert rowid > 0


def test_fetch_for_disk_returns_inserted_rows(conn: sqlite3.Connection) -> None:
    """fetch_for_disk() returns all rows inserted for that disk, FIFO."""
    disk_id = _insert_disk(conn)
    id1 = outbox_repo.insert_pending_op_row(conn, disk_id=disk_id, op="move", payload_json='{"n":1}')
    id2 = outbox_repo.insert_pending_op_row(conn, disk_id=disk_id, op="nfo_write", payload_json='{"n":2}')

    rows = outbox_repo.fetch_for_disk(conn, disk_id)
    assert len(rows) == 2
    assert [r.id for r in rows] == [id1, id2]


def test_fetch_for_disk_isolates_by_disk(conn: sqlite3.Connection) -> None:
    """fetch_for_disk() does not return rows belonging to a different disk."""
    disk_a = _insert_disk(conn, label="DiskA")
    disk_b = _insert_disk(conn, label="DiskB")
    outbox_repo.insert_pending_op_row(conn, disk_id=disk_a, op="move", payload_json='{"disk":"A"}')
    outbox_repo.insert_pending_op_row(conn, disk_id=disk_b, op="move", payload_json='{"disk":"B"}')

    rows_a = outbox_repo.fetch_for_disk(conn, disk_a)
    rows_b = outbox_repo.fetch_for_disk(conn, disk_b)
    assert len(rows_a) == 1
    assert len(rows_b) == 1
    assert rows_a[0].disk_id == disk_a
    assert rows_b[0].disk_id == disk_b


# ---------------------------------------------------------------------------
# PendingOpRepo — mark_replayed
# ---------------------------------------------------------------------------


def test_mark_replayed_sets_replayed_at(conn: sqlite3.Connection) -> None:
    """mark_replayed() sets replayed_at to a non-NULL unix timestamp."""
    disk_id = _insert_disk(conn)
    row_id = outbox_repo.insert_pending_op_row(conn, disk_id=disk_id, op="move", payload_json="{}")

    before = int(time.time())
    outbox_repo.mark_replayed(conn, row_id)
    after = int(time.time())

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM pending_op WHERE id = ?", (row_id,)).fetchone()
    assert row is not None
    assert before <= row["replayed_at"] <= after


def test_mark_replayed_initially_null(conn: sqlite3.Connection) -> None:
    """replayed_at is NULL immediately after insertion."""
    disk_id = _insert_disk(conn)
    row_id = outbox_repo.insert_pending_op_row(conn, disk_id=disk_id, op="move", payload_json="{}")

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM pending_op WHERE id = ?", (row_id,)).fetchone()
    assert row is not None
    assert row["replayed_at"] is None


# ---------------------------------------------------------------------------
# PendingOpRepo — purge_expired
# ---------------------------------------------------------------------------


def test_purge_expired_removes_old_rows(conn: sqlite3.Connection) -> None:
    """purge_expired() deletes rows whose created_at is older than ttl_days."""
    disk_id = _insert_disk(conn)
    # Insert a row with created_at far in the past (40 days ago).
    old_ts = int(time.time()) - 40 * 86400
    conn.execute(
        "INSERT INTO pending_op (disk_id, op, payload_json, created_at, replayed_at) VALUES (?, ?, ?, ?, NULL)",
        (disk_id, "move", '{"old":true}', old_ts),
    )
    # Insert a recent row.
    outbox_repo.insert_pending_op_row(conn, disk_id=disk_id, op="move", payload_json='{"recent":true}')

    purged = outbox_repo.purge_expired(conn, ttl_days=30)
    assert purged == 1

    remaining = outbox_repo.fetch_for_disk(conn, disk_id)
    assert len(remaining) == 1
    assert remaining[0].payload_json == '{"recent":true}'


def test_purge_expired_returns_zero_when_nothing_to_purge(conn: sqlite3.Connection) -> None:
    """purge_expired() returns 0 when all rows are within the TTL window."""
    disk_id = _insert_disk(conn)
    outbox_repo.insert_pending_op_row(conn, disk_id=disk_id, op="move", payload_json="{}")

    purged = outbox_repo.purge_expired(conn, ttl_days=30)
    assert purged == 0


def test_purge_expired_removes_all_old_rows(conn: sqlite3.Connection) -> None:
    """purge_expired() removes all rows past the threshold, not just one."""
    disk_id = _insert_disk(conn)
    old_ts = int(time.time()) - 60 * 86400
    for i in range(3):
        conn.execute(
            "INSERT INTO pending_op (disk_id, op, payload_json, created_at, replayed_at) VALUES (?, ?, ?, ?, NULL)",
            (disk_id, "move", f'{{"i":{i}}}', old_ts),
        )

    purged = outbox_repo.purge_expired(conn, ttl_days=30)
    assert purged == 3
    assert outbox_repo.fetch_for_disk(conn, disk_id) == []


# ===========================================================================
# §5.2 — Outbox drainer tests
# ===========================================================================

# ---------------------------------------------------------------------------
# Shared helpers for drainer tests
# ---------------------------------------------------------------------------


def _make_config() -> IndexerConfig:
    """Return a default IndexerConfig suitable for unit tests.

    Returns:
        :class:`IndexerConfig` with all defaults.
    """
    return IndexerConfig()


def _insert_path(conn: sqlite3.Connection, disk_id: int, rel_path: str = "movies/TestMovie (2020)") -> int:
    """Insert a path row and return its id.

    Args:
        conn: Open SQLite connection.
        disk_id: FK to the disk row.
        rel_path: Relative path string.

    Returns:
        Rowid of the newly inserted path row.
    """
    from personalscraper.indexer.repos import disk_repo

    row = PathRow(
        id=0,
        disk_id=disk_id,
        rel_path=rel_path,
        dir_mtime_ns=None,
        last_walked_at=int(time.time()),
    )
    return disk_repo.upsert_path(conn, row)


def _insert_media_item(conn: sqlite3.Connection) -> int:
    """Insert a minimal media_item row and return its id.

    Args:
        conn: Open SQLite connection.

    Returns:
        Rowid of the newly inserted media_item row.
    """
    from personalscraper.indexer.repos import item_repo

    now = int(time.time())
    row = MediaItemRow(
        id=0,
        kind="movie",
        title="TestMovie",
        title_sort="TestMovie",
        original_title=None,
        year=2020,
        category_id="movies",
        external_ids_json="{}",
        ratings_json=None,
        canonical_provider=None,
        nfo_status=None,
        artwork_json=None,
        date_created=now,
        date_modified=now,
        date_metadata_refreshed=None,
        is_locked=0,
        preferred_lang="fr",
    )
    return item_repo.insert(conn, row)


def _insert_release(conn: sqlite3.Connection, item_id: int) -> int:
    """Insert a minimal media_release row linking to item_id and return its id.

    Args:
        conn: Open SQLite connection.
        item_id: FK to media_item.id.

    Returns:
        Rowid of the newly inserted media_release row.
    """
    sql = (
        "INSERT INTO media_release (item_id, episode_id, quality, edition, primary_lang)"
        " VALUES (?, NULL, NULL, NULL, NULL)"
    )
    cursor = conn.execute(sql, (item_id,))
    rowid: int = cursor.lastrowid  # type: ignore[assignment]
    return rowid


def _insert_media_file(
    conn: sqlite3.Connection,
    path_id: int,
    release_id: int,
    filename: str = "TestMovie.mkv",
) -> int:
    """Insert a minimal media_file row and return its id.

    Args:
        conn: Open SQLite connection.
        path_id: FK to path.id.
        release_id: FK to media_release.id.
        filename: Bare filename.

    Returns:
        Rowid of the newly inserted media_file row.
    """
    now = int(time.time())
    cursor = conn.execute(
        """
        INSERT INTO media_file (
            release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns,
            oshash, xxh3_partial, xxh3_full, scan_generation,
            last_verified_at, enriched_at, miss_strikes, deleted_at
        ) VALUES (?, ?, ?, 1024, 1000000000, NULL, NULL, NULL, NULL, 0, ?, NULL, 0, NULL)
        """,
        (release_id, path_id, filename, now),
    )
    rowid: int = cursor.lastrowid  # type: ignore[assignment]
    return rowid


def _seed_linked_item(
    conn: sqlite3.Connection,
    disk_id: int,
    rel_path: str = "movies/TestMovie (2020)",
    filename: str = "TestMovie.mkv",
) -> tuple[int, int, int, int]:
    """Create a fully-linked disk → path → media_item → release → file chain.

    Args:
        conn: Open SQLite connection.
        disk_id: FK for the disk row.
        rel_path: Directory path relative to disk root.
        filename: Bare filename for the media_file row.

    Returns:
        Tuple of (path_id, item_id, release_id, file_id).
    """
    path_id = _insert_path(conn, disk_id, rel_path)
    item_id = _insert_media_item(conn)
    release_id = _insert_release(conn, item_id)
    file_id = _insert_media_file(conn, path_id, release_id, filename)
    return path_id, item_id, release_id, file_id


# ---------------------------------------------------------------------------
# drain() — FIFO processing order
# ---------------------------------------------------------------------------


def test_drain_processes_rows_fifo(conn: sqlite3.Connection) -> None:
    """drain() applies rows in id ASC (FIFO) order."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/Alpha (2020)"
    path_id = _insert_path(conn, disk_id, rel_path)

    # Insert two move rows referencing different filenames to avoid deduplication.
    outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {"disk_id": disk_id, "dst_rel_path": rel_path, "filename": "alpha.mkv", "size_bytes": 100, "mtime_ns": 1000}
        ),
    )
    outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {
                "disk_id": disk_id,
                "dst_rel_path": rel_path,
                "filename": "beta.mkv",
                "size_bytes": 200,
                "mtime_ns": 2000,
            }
        ),
    )

    cfg = _make_config()
    stats = drain(conn, cfg)

    assert stats.applied == 2
    # Both files should now exist in media_file.
    conn.row_factory = sqlite3.Row
    files = conn.execute("SELECT filename FROM media_file WHERE path_id = ? ORDER BY filename", (path_id,)).fetchall()
    assert [r["filename"] for r in files] == ["alpha.mkv", "beta.mkv"]


# ---------------------------------------------------------------------------
# drain() — FIFO order drains outbox to empty
# ---------------------------------------------------------------------------


def test_drain_empties_outbox(conn: sqlite3.Connection) -> None:
    """drain() leaves no pending rows after it runs."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/Empty (2021)"
    _insert_path(conn, disk_id, rel_path)

    for i in range(3):
        outbox_repo.insert(
            conn,
            source="dispatch",
            op="move",
            payload_json=json.dumps(
                {
                    "disk_id": disk_id,
                    "dst_rel_path": rel_path,
                    "filename": f"file_{i}.mkv",
                    "size_bytes": i * 100,
                    "mtime_ns": i * 1000,
                }
            ),
        )

    drain(conn, _make_config())

    assert outbox_repo.fetch_pending(conn) == []


# ---------------------------------------------------------------------------
# drain() — deduplication (3 rows for same file → only latest applied)
# ---------------------------------------------------------------------------


def test_drain_deduplication_only_latest_applied(conn: sqlite3.Connection) -> None:
    """3 rows for same (disk_id, rel_path, filename) → latest applied, others marked done."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/Dup (2020)"
    _insert_path(conn, disk_id, rel_path)
    filename = "dup.mkv"

    payload_base = {"disk_id": disk_id, "dst_rel_path": rel_path, "filename": filename, "mtime_ns": 1000}
    id1 = outbox_repo.insert(
        conn, source="dispatch", op="move", payload_json=json.dumps({**payload_base, "size_bytes": 100})
    )
    id2 = outbox_repo.insert(
        conn, source="dispatch", op="move", payload_json=json.dumps({**payload_base, "size_bytes": 200})
    )
    id3 = outbox_repo.insert(
        conn, source="dispatch", op="move", payload_json=json.dumps({**payload_base, "size_bytes": 300})
    )

    cfg = _make_config()
    stats = drain(conn, cfg)

    # 1 row applied (latest), 2 rows deduped.
    assert stats.applied == 1
    assert stats.deduped == 2

    # The applied file should have size_bytes=300 (from the latest row).
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT size_bytes FROM media_file WHERE filename = ?", (filename,)).fetchone()
    assert row is not None
    assert row["size_bytes"] == 300

    # All three outbox rows must be marked done (deduped rows also get done).
    for row_id in (id1, id2, id3):
        r = conn.execute("SELECT status FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
        assert r is not None
        assert r["status"] == "done"


# ---------------------------------------------------------------------------
# drain() — retry on locked DB (testing _apply_row_with_retry directly)
# ---------------------------------------------------------------------------


def test_apply_row_with_retry_succeeds_on_uncontended_db(conn: sqlite3.Connection) -> None:
    """_apply_row_with_retry returns 'done' when the DB is not locked."""
    from personalscraper.indexer.outbox._drain import _apply_row_with_retry  # noqa: PLC0415
    from personalscraper.indexer.schema import IndexOutboxRow  # noqa: PLC0415

    disk_id = _insert_disk(conn)
    rel_path = "movies/LockRetry (2020)"
    _insert_path(conn, disk_id, rel_path)
    filename = "lockretry.mkv"

    row_id = outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {"disk_id": disk_id, "dst_rel_path": rel_path, "filename": filename, "size_bytes": 1, "mtime_ns": 1}
        ),
    )

    conn.row_factory = sqlite3.Row
    raw = conn.execute("SELECT * FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert raw is not None
    row = IndexOutboxRow(
        id=raw["id"],
        source=raw["source"],
        op=raw["op"],
        payload_json=raw["payload_json"],
        created_at=raw["created_at"],
        processed_at=raw["processed_at"],
        status=raw["status"],
    )

    result = _apply_row_with_retry(conn, row)
    assert result == "done"


def test_apply_row_with_retry_returns_failed_on_bad_payload(conn: sqlite3.Connection) -> None:
    """_apply_row_with_retry returns 'skip' for malformed payload JSON."""
    from personalscraper.indexer.outbox._drain import _apply_row_with_retry  # noqa: PLC0415
    from personalscraper.indexer.schema import IndexOutboxRow  # noqa: PLC0415

    row = IndexOutboxRow(
        id=99,
        source="dispatch",
        op="move",
        payload_json="NOT_JSON{{{",
        created_at=1,
        processed_at=None,
        status="pending",
    )
    result = _apply_row_with_retry(conn, row)
    assert result == "skip"


def test_drain_marks_failed_after_exhausting_retries(conn: sqlite3.Connection) -> None:
    """drain() marks a row failed when _apply_row_with_retry returns 'failed'."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/AlwaysLocked (2020)"
    _insert_path(conn, disk_id, rel_path)

    row_id = outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {
                "disk_id": disk_id,
                "dst_rel_path": rel_path,
                "filename": "always_locked.mkv",
                "size_bytes": 512,
                "mtime_ns": 9999,
            }
        ),
    )

    # Patch _apply_row_with_retry to always return 'failed' (simulating exhaustion).
    with patch(
        "personalscraper.indexer.outbox._drain._apply_row_with_retry",
        return_value="failed",
    ):
        stats = drain(conn, _make_config())

    assert stats.failed == 1
    assert stats.applied == 0

    # The row must be marked failed by drain().
    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT status FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert r is not None
    assert r["status"] == "failed"


def test_drain_marks_malformed_payload_terminal(conn: sqlite3.Connection) -> None:
    """Malformed JSON rows are marked failed so drain() cannot spin forever."""
    row_id = outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json="NOT_JSON{{{",
    )

    stats = drain(conn, IndexerConfig())

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT status, processed_at FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert row is not None
    assert row["status"] == "failed"
    assert row["processed_at"] is not None
    assert stats.failed == 1
    assert conn.execute("SELECT COUNT(*) FROM index_outbox WHERE status = 'pending'").fetchone()[0] == 0


def test_apply_row_with_retry_retries_on_lock_then_succeeds(conn: sqlite3.Connection) -> None:
    """_apply_row_with_retry succeeds after initial lock: patches _apply_move to fail once."""
    from personalscraper.indexer.outbox._drain import _apply_row_with_retry  # noqa: PLC0415
    from personalscraper.indexer.schema import IndexOutboxRow  # noqa: PLC0415

    disk_id = _insert_disk(conn)
    rel_path = "movies/RetrySuccess (2020)"
    _insert_path(conn, disk_id, rel_path)
    filename = "retry_ok.mkv"

    row_id = outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {"disk_id": disk_id, "dst_rel_path": rel_path, "filename": filename, "size_bytes": 10, "mtime_ns": 10}
        ),
    )

    conn.row_factory = sqlite3.Row
    raw = conn.execute("SELECT * FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert raw is not None
    row = IndexOutboxRow(
        id=raw["id"],
        source=raw["source"],
        op=raw["op"],
        payload_json=raw["payload_json"],
        created_at=raw["created_at"],
        processed_at=raw["processed_at"],
        status=raw["status"],
    )

    from personalscraper.indexer.outbox import _apply as _apply_mod  # noqa: PLC0415

    apply_calls = 0
    # Access private names via getattr to avoid mypy attr-defined errors.
    original_move = _apply_mod._apply_move
    handlers: dict[str, Any] = _apply_mod._OP_HANDLERS

    def move_raises_once(c: sqlite3.Connection, payload: dict[str, Any]) -> None:
        nonlocal apply_calls
        apply_calls += 1
        if apply_calls == 1:
            raise sqlite3.OperationalError("database is locked")
        original_move(c, payload)

    # Patch _OP_HANDLERS in-place so _apply_row_with_retry picks up the wrapper.
    saved_move = handlers["move"]
    handlers["move"] = move_raises_once
    try:
        with patch("personalscraper.indexer.outbox._drain.time.sleep"):
            result = _apply_row_with_retry(conn, row)
    finally:
        handlers["move"] = saved_move

    # Should succeed on the second attempt.
    assert result == "done"
    assert apply_calls == 2


# ---------------------------------------------------------------------------
# drain() — deferred to pending_op when disk unreachable
# ---------------------------------------------------------------------------


def test_drain_defers_when_disk_unreachable(conn: sqlite3.Connection) -> None:
    """drain() moves a row to pending_op when its disk is not mounted."""
    disk_id = _insert_disk(conn)
    # Mark disk unmounted.
    conn.execute("UPDATE disk SET is_mounted = 0, mount_path = NULL WHERE id = ?", (disk_id,))

    row_id = outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {
                "disk_id": disk_id,
                "dst_rel_path": "movies/Unreachable (2020)",
                "filename": "unreachable.mkv",
                "size_bytes": 100,
                "mtime_ns": 1000,
            }
        ),
    )

    stats = drain(conn, _make_config())

    assert stats.deferred == 1
    assert stats.applied == 0

    # The outbox row must be marked deferred.
    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT status FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert r is not None
    assert r["status"] == "deferred"

    # A pending_op row must have been created for the disk.
    pending = outbox_repo.fetch_for_disk(conn, disk_id)
    assert len(pending) == 1
    assert pending[0].op == "move"


# ---------------------------------------------------------------------------
# drain() — replay on remount
# ---------------------------------------------------------------------------


def test_drain_replays_pending_op_on_remount(conn: sqlite3.Connection) -> None:
    """drain() replays pending_op rows when a disk is found mounted."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/Remount (2020)"
    _insert_path(conn, disk_id, rel_path)
    filename = "remount.mkv"

    # Seed a pending_op row (simulating prior deferral).
    outbox_repo.insert_pending_op_row(
        conn,
        disk_id=disk_id,
        op="move",
        payload_json=json.dumps(
            {"disk_id": disk_id, "dst_rel_path": rel_path, "filename": filename, "size_bytes": 777, "mtime_ns": 7777}
        ),
    )

    # Disk is mounted — drain should replay.
    stats = drain(conn, _make_config())

    assert stats.replayed == 1

    # The pending_op row must have replayed_at set.
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT replayed_at FROM pending_op WHERE disk_id = ?", (disk_id,)).fetchall()
    assert len(rows) == 1
    assert rows[0]["replayed_at"] is not None

    # The file should now be in media_file.
    f = conn.execute("SELECT filename FROM media_file WHERE filename = ?", (filename,)).fetchone()
    assert f is not None


# ---------------------------------------------------------------------------
# drain() — op idempotence proofs
# ---------------------------------------------------------------------------


def test_drain_move_idempotent(conn: sqlite3.Connection) -> None:
    """Replaying a 'move' row twice produces the same media_file state."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/Idempotent (2020)"
    _insert_path(conn, disk_id, rel_path)
    filename = "idempotent.mkv"

    payload = json.dumps(
        {"disk_id": disk_id, "dst_rel_path": rel_path, "filename": filename, "size_bytes": 999, "mtime_ns": 12345}
    )

    # Apply once.
    outbox_repo.insert(conn, source="dispatch", op="move", payload_json=payload)
    drain(conn, _make_config())

    # Apply again.
    outbox_repo.insert(conn, source="dispatch", op="move", payload_json=payload)
    drain(conn, _make_config())

    # Exactly one media_file row.
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM media_file WHERE filename = ?", (filename,)).fetchall()
    assert len(rows) == 1
    assert rows[0]["size_bytes"] == 999


def test_drain_nfo_write_idempotent(conn: sqlite3.Connection) -> None:
    """Replaying an 'nfo_write' row twice yields nfo_status='valid' once, not duplicated."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/NfoIdempotent (2020)"
    _, item_id, release_id, _ = _seed_linked_item(conn, disk_id, rel_path)

    # rel_path in the payload must be a FILE path (e.g. the .nfo file);
    # _apply_nfo_write resolves path_id via its parent directory (Bug 3 fix).
    nfo_file_path = rel_path + "/NfoIdempotent (2020).nfo"
    payload = json.dumps(
        {"disk_id": disk_id, "rel_path": nfo_file_path, "item_kind": "movie", "tmdb_id": 42, "imdb_id": "tt0000042"}
    )

    # Apply twice.
    outbox_repo.insert(conn, source="scraper", op="nfo_write", payload_json=payload)
    drain(conn, _make_config())
    outbox_repo.insert(conn, source="scraper", op="nfo_write", payload_json=payload)
    drain(conn, _make_config())

    conn.row_factory = sqlite3.Row
    item = conn.execute(
        "SELECT nfo_status, json_extract(external_ids_json, '$.tmdb.series_id') AS tmdb_id "
        "FROM media_item WHERE id = ?",
        (item_id,),
    ).fetchone()
    assert item is not None
    assert item["nfo_status"] == "valid"
    assert item["tmdb_id"] == "42"


def test_drain_artwork_write_idempotent(conn: sqlite3.Connection) -> None:
    """Replaying an 'artwork_write' row twice sets the artwork bit once, not twice."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/ArtIdempotent (2020)"
    _, item_id, release_id, _ = _seed_linked_item(conn, disk_id, rel_path)

    # rel_path in the payload must be a FILE path (e.g. the artwork file);
    # _apply_artwork_write resolves path_id via its parent directory (Bug 3 fix).
    artwork_file_path = rel_path + "/ArtIdempotent (2020)-poster.jpg"
    payload = json.dumps({"disk_id": disk_id, "rel_path": artwork_file_path, "kind": "poster"})

    # Apply twice.
    outbox_repo.insert(conn, source="scraper", op="artwork_write", payload_json=payload)
    drain(conn, _make_config())
    outbox_repo.insert(conn, source="scraper", op="artwork_write", payload_json=payload)
    drain(conn, _make_config())

    conn.row_factory = sqlite3.Row
    item = conn.execute("SELECT artwork_json FROM media_item WHERE id = ?", (item_id,)).fetchone()
    assert item is not None
    artwork = json.loads(item["artwork_json"] or "{}")
    assert artwork.get("poster") is True


def test_drain_trailer_download_idempotent(conn: sqlite3.Connection) -> None:
    """Replaying a 'trailer_download' row twice produces one item_attribute row."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/TrailerIdempotent (2020)"
    _, item_id, release_id, _ = _seed_linked_item(conn, disk_id, rel_path)
    trailer_path = "/Volumes/Disk1/movies/TrailerIdempotent (2020)/trailer.mp4"

    # rel_path in the payload must be a FILE path (e.g. the trailer file);
    # _apply_trailer_download resolves path_id via its parent directory (Bug 3 fix).
    trailer_rel_path = rel_path + "/trailer.mp4"
    payload = json.dumps({"disk_id": disk_id, "rel_path": trailer_rel_path, "trailer_path": trailer_path})

    # Apply twice.
    outbox_repo.insert(conn, source="trailers", op="trailer_download", payload_json=payload)
    drain(conn, _make_config())
    outbox_repo.insert(conn, source="trailers", op="trailer_download", payload_json=payload)
    drain(conn, _make_config())

    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT value FROM item_attribute WHERE item_id = ? AND key = 'trailer_found'",
        (item_id,),
    ).fetchall()
    # Only one row (UPSERT idempotent).
    assert len(rows) == 1
    assert rows[0]["value"] == trailer_path


# ---------------------------------------------------------------------------
# Bug hardening tests (Phase 5 between-phase fixes)
# ---------------------------------------------------------------------------


def test_drain_defer_with_nonexistent_disk_marks_row_failed(conn: sqlite3.Connection) -> None:
    """drain() marks a row 'failed' (not loops forever) when defer insert fails.

    Bug 1: When the disk row referenced by disk_id does not exist in the disk
    table, insert_pending_op_row raises an FK violation.  Without the fix, the
    defer transaction rolls back, the outbox row stays 'pending', and
    fetch_pending re-fetches it forever.  With the fix, the row is marked
    'failed' and stats.failed == 1.
    """
    # Insert a disk and then DELETE it so disk_id has no matching disk row
    # (FK violation when we try to insert into pending_op).
    disk_id = _insert_disk(conn)
    conn.execute("DELETE FROM disk WHERE id = ?", (disk_id,))

    row_id = outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {
                "disk_id": disk_id,
                "dst_rel_path": "movies/Ghost (2020)",
                "filename": "ghost.mkv",
                "size_bytes": 100,
                "mtime_ns": 1000,
            }
        ),
    )

    # Patch _disk_is_mounted so the drainer thinks the disk is unreachable
    # (it no longer exists, so is_mounted lookup returns False anyway, but
    # we make it explicit to isolate the behaviour under test).
    with patch("personalscraper.indexer.outbox._drain._disk_is_mounted", return_value=False):
        stats = drain(conn, _make_config())

    # Drainer must not loop: exactly one row processed, marked failed.
    assert stats.failed == 1
    assert stats.deferred == 0

    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT status FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert r is not None
    assert r["status"] == "failed", f"Expected 'failed', got {r['status']!r}"


def test_drain_move_with_none_size_bytes_marks_row_failed(conn: sqlite3.Connection) -> None:
    """drain() marks a 'move' row 'failed' when size_bytes/mtime_ns are None.

    Its apply cannot write the file row, and it used to return normally so the row went
    'done' having written nothing — a treatment that did nothing (the X-7 family). The
    row now fails and stays counted until a completed walk of its disk retires it.
    """
    disk_id = _insert_disk(conn)
    rel_path = "movies/NullFields (2021)"
    _insert_path(conn, disk_id, rel_path)

    row_id = outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {
                "disk_id": disk_id,
                "dst_rel_path": rel_path,
                "filename": "nullfields.mkv",
                "size_bytes": None,
                "mtime_ns": None,
            }
        ),
    )

    stats = drain(conn, _make_config())

    assert stats.applied == 0
    assert stats.failed == 1

    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT status FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert r is not None
    assert r["status"] == "failed", f"Expected 'failed', got {r['status']!r}"

    # No media_file row should have been created (size_bytes was None).
    mf = conn.execute("SELECT id FROM media_file WHERE filename = 'nullfields.mkv'").fetchone()
    assert mf is None, "media_file row must NOT be created when size_bytes/mtime_ns are None"


def test_drain_a_folder_deletion_retires_the_files_gone_from_the_disk(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """The deletion event of a folder removed part-way retires the files gone, tombstoned, and keeps the one left."""
    mount = tmp_path / "Disk"
    folder = mount / "movies" / "Gone (2020)"
    folder.mkdir(parents=True)
    (folder / "left.nfo").write_bytes(b"n")
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    path_id, _item, release_id, gone_id = _seed_linked_item(conn, disk_id, "movies/Gone (2020)", "Gone.mkv")
    left_id = _insert_media_file(conn, path_id, release_id, "left.nfo")
    outbox_repo.insert(
        conn,
        source="scanner",
        op="move",
        payload_json=json.dumps(
            {
                "disk_id": disk_id,
                "src_rel_path": "movies/Gone (2020)",
                "dst_rel_path": "",
                "filename": "Gone (2020)",
                "size_bytes": None,
                "mtime_ns": None,
            }
        ),
    )

    drain(conn, _make_config())

    live = {row[0] for row in conn.execute("SELECT id FROM media_file WHERE deleted_at IS NULL")}
    assert live == {left_id}
    tombstoned = [row[0] for row in conn.execute("SELECT original_id FROM deleted_item WHERE kind = 'file'")]
    assert tombstoned == [gone_id]


def _deletion_row(conn: sqlite3.Connection, disk_id: int, rel: str) -> None:
    """Queue the outbox row a folder's deletion publishes.

    Args:
        conn: Open SQLite connection.
        disk_id: The disk holding the folder.
        rel: The folder, relative to the disk's mount point.
    """
    payload = {"disk_id": disk_id, "src_rel_path": rel, "dst_rel_path": "", "filename": Path(rel).name}
    outbox_repo.insert(
        conn, source="scanner", op="move", payload_json=json.dumps({**payload, "size_bytes": None, "mtime_ns": None})
    )


def test_apply_removal_on_an_unmounted_disk_retires_nothing(conn: sqlite3.Connection) -> None:
    """The disk is not mounted (the drain defers such rows; this is its guard), so every file stays live."""
    from personalscraper.indexer.outbox._apply import _apply_removal

    disk_id = _insert_disk(conn)
    _seed_linked_item(conn, disk_id, "movies/Gone (2020)", "Gone.mkv")
    conn.execute("UPDATE disk SET is_mounted = 0, mount_path = NULL WHERE id = ?", (disk_id,))

    _apply_removal(conn, disk_id, "movies/Gone (2020)")

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 1


def test_drain_a_folder_deletion_keeps_a_file_the_disk_cannot_answer_for(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file whose folder lists with another error than "no such file" is unknown: it stays live, the event fails."""
    from personalscraper.core import listed_absent

    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(tmp_path), disk_id))
    _seed_linked_item(conn, disk_id, "movies/Gone (2020)", "Gone.mkv")

    def refused(path: object) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(listed_absent.os, "listdir", refused)
    _deletion_row(conn, disk_id, "movies/Gone (2020)")

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (0, 1)  # row 885: unknown keeps, its row fails to be retried, never done

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 1


def test_drain_a_folder_deletion_keeps_a_ghost_its_folder_still_lists(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file whose stat answers "no such file" while its folder still lists it is a ghost, and stays live."""
    import os

    mount = tmp_path / "Disk"
    folder = mount / "movies" / "Ghost (2020)"
    folder.mkdir(parents=True)
    ghost = folder / "Ghost.mkv"
    ghost.write_bytes(b"g")
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _seed_linked_item(conn, disk_id, "movies/Ghost (2020)", "Ghost.mkv")
    real_lstat = os.lstat

    def ghost_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == ghost:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", ghost_lstat)
    _deletion_row(conn, disk_id, "movies/Ghost (2020)")

    drain(conn, _make_config())

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 1


def test_apply_removal_under_a_mount_path_on_the_system_root_retires_nothing(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index still says mounted, but the mount path is a plain folder of the system root: nothing retired."""
    from personalscraper.core.sqlite import _fs_probe
    from personalscraper.indexer.outbox._apply import _apply_removal

    # The disk dropped off: the only mount point above its mount path is the system root.
    monkeypatch.setattr(_fs_probe, "_is_mount_root", lambda path: Path(path) == Path("/"))

    disk_id = _insert_disk(conn)
    _seed_linked_item(conn, disk_id, "movies/Gone (2020)", "Gone.mkv")
    conn.execute("UPDATE disk SET is_mounted = 1, mount_path = ? WHERE id = ?", (str(tmp_path), disk_id))

    _apply_removal(conn, disk_id, "movies/Gone (2020)")

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 1


def test_drain_two_deletions_of_same_named_folders_both_retire(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Two folders of one name in two categories, both deleted: neither event is deduplicated away."""
    mount = tmp_path / "Disk"
    mount.mkdir()
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _seed_linked_item(conn, disk_id, "movies/Same", "a.mkv")
    _seed_linked_item(conn, disk_id, "tv/Same", "b.mkv")
    for rel in ("movies/Same", "tv/Same"):
        outbox_repo.insert(
            conn,
            source="scanner",
            op="move",
            payload_json=json.dumps(
                {
                    "disk_id": disk_id,
                    "src_rel_path": rel,
                    "dst_rel_path": "",
                    "filename": "Same",
                    "size_bytes": None,
                    "mtime_ns": None,
                }
            ),
        )

    drain(conn, _make_config())

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# A folder's deletion removes its path rows (row 923)
# ---------------------------------------------------------------------------


def _insert_loose_file(conn: sqlite3.Connection, path_id: int, filename: str, deleted_at: int | None = None) -> int:
    """Insert a ``media_file`` row with no release (an NFO, a trailer), live unless *deleted_at* is given.

    Args:
        conn: Open SQLite connection.
        path_id: FK to path.id.
        filename: Bare filename.
        deleted_at: Its soft-delete stamp, ``None`` for a live row.

    Returns:
        Rowid of the newly inserted media_file row.
    """
    cursor = conn.execute(
        "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
        " last_verified_at, miss_strikes, deleted_at) VALUES (NULL, ?, ?, 1, 1, 0, 0, 0, ?)",
        (path_id, filename, deleted_at),
    )
    rowid: int = cursor.lastrowid  # type: ignore[assignment]
    return rowid


def _seed_deleted_folder(conn: sqlite3.Connection, tmp_path: Path) -> tuple[int, int]:
    """Index a film folder a web deletion removed, beside sibling folders, and queue its deletion event.

    The gone folder ``movies/Gone (2020)`` and its ``Extras`` subfolder held the medium's linked files; the
    medium's row is removed as the web deletion removes it (``remove_items``), so its files leave by cascade
    and both path rows hold no file row. The sibling ``movies/Kept (2020)`` is on the disk with its live
    video, below the ``movies`` row; the sibling ``movies/Elsewhere (2019)`` is gone from the disk too,
    holds nothing, and is no part of the event.

    Args:
        conn: Open SQLite connection.
        tmp_path: The test's directory, under which the disk is mounted.

    Returns:
        ``(disk id, the sibling's live file id)``.
    """
    mount = tmp_path / "Disk"
    (mount / "movies" / "Kept (2020)").mkdir(parents=True)
    (mount / "movies" / "Kept (2020)" / "Kept.mkv").write_bytes(b"k")
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _insert_path(conn, disk_id, "movies")
    _kept_path, _item, _release, kept_id = _seed_linked_item(conn, disk_id, "movies/Kept (2020)", "Kept.mkv")
    _gone_path, gone_item, gone_release, _video = _seed_linked_item(conn, disk_id, "movies/Gone (2020)", "Gone.mkv")
    extras = _insert_path(conn, disk_id, "movies/Gone (2020)/Extras")
    _insert_media_file(conn, extras, gone_release, "trailer.mkv")
    _insert_path(conn, disk_id, "movies/Elsewhere (2019)")
    conn.execute("DELETE FROM media_item WHERE id = ?", (gone_item,))
    _deletion_row(conn, disk_id, "movies/Gone (2020)")
    return disk_id, kept_id


def _gone_folder_row(conn: sqlite3.Connection) -> int:
    """The path row id of the gone folder ``movies/Gone (2020)``.

    Args:
        conn: Open SQLite connection.

    Returns:
        Its id.
    """
    return int(conn.execute("SELECT id FROM path WHERE rel_path = 'movies/Gone (2020)'").fetchone()[0])


def _path_rows(conn: sqlite3.Connection) -> set[str]:
    """Every ``path`` row's relative path.

    Args:
        conn: Open SQLite connection.

    Returns:
        The stored relative paths.
    """
    return {row[0] for row in conn.execute("SELECT rel_path FROM path")}


def _outbox_statuses(conn: sqlite3.Connection) -> list[str]:
    """Every outbox row's status, in id order.

    Args:
        conn: Open SQLite connection.

    Returns:
        The statuses.
    """
    return [row[0] for row in conn.execute("SELECT status FROM index_outbox ORDER BY id")]


_SIBLINGS = {"movies", "movies/Kept (2020)", "movies/Elsewhere (2019)"}
_GONE_ROWS = {"movies/Gone (2020)", "movies/Gone (2020)/Extras"}


def test_drain_a_folder_deletion_removes_the_path_rows_of_the_folder_gone(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Row 923: the folder's path row and its subfolder's leave; the parent and the siblings stay."""
    _seed_deleted_folder(conn, tmp_path)

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (1, 0)
    assert _outbox_statuses(conn) == ["done"]
    assert _path_rows(conn) == _SIBLINGS
    assert {row[0] for row in conn.execute("SELECT filename FROM media_file")} == {"Kept.mkv"}


def test_drain_a_folder_deletion_keeps_a_path_row_holding_a_retired_file(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """A row holding a file row, even a retired one, stays with it; the subfolder holding none still leaves."""
    _seed_deleted_folder(conn, tmp_path)
    nfo_id = _insert_loose_file(conn, _gone_folder_row(conn), "Gone.nfo")

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (1, 0)
    assert _path_rows(conn) == _SIBLINGS | {"movies/Gone (2020)"}
    deleted_at = conn.execute("SELECT deleted_at FROM media_file WHERE id = ?", (nfo_id,)).fetchone()[0]
    assert deleted_at is not None  # retired by the event, its row kept


def test_drain_a_folder_deletion_keeps_a_path_row_whose_subfolder_holds_a_retired_file(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The folder's own row holds no file row, a row below it holds a retired one: both rows stay."""
    disk_id, _kept_id = _seed_deleted_folder(conn, tmp_path)
    _insert_loose_file(conn, _insert_path(conn, disk_id, "movies/Gone (2020)/Subs"), "Gone.srt", deleted_at=1)

    drain(conn, _make_config())

    assert _path_rows(conn) == _SIBLINGS | {"movies/Gone (2020)", "movies/Gone (2020)/Subs"}


def test_drain_a_folder_deletion_keeps_a_path_row_whose_subfolder_holds_a_live_file(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder's own row holds no file row, a row below it holds a live one: both rows stay, read gone or not."""
    from personalscraper.indexer.outbox import _apply

    disk_id, _kept_id = _seed_deleted_folder(conn, tmp_path)
    subs = tmp_path / "Disk" / "movies" / "Gone (2020)" / "Subs"
    subs.mkdir(parents=True)
    (subs / "Gone.srt").write_bytes(b"s")
    srt_id = _insert_loose_file(conn, _insert_path(conn, disk_id, "movies/Gone (2020)/Subs"), "Gone.srt")
    monkeypatch.setattr(_apply, "absence", lambda path, root: True)  # every folder reads gone to the prune

    drain(conn, _make_config())

    assert {"movies/Gone (2020)", "movies/Gone (2020)/Subs"} <= _path_rows(conn)
    assert conn.execute("SELECT deleted_at FROM media_file WHERE id = ?", (srt_id,)).fetchone()[0] is None


def test_drain_a_folder_deletion_leaves_an_empty_folder_whose_name_extends_its_own(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """A gone, empty sibling whose name starts with the folder's, with no « / » boundary, is no candidate."""
    disk_id, _kept_id = _seed_deleted_folder(conn, tmp_path)
    _insert_path(conn, disk_id, "movies/Gone (2020) Extended")

    drain(conn, _make_config())

    assert _path_rows(conn) == _SIBLINGS | {"movies/Gone (2020) Extended"}


def test_drain_a_folder_deletion_keeps_the_path_row_of_a_folder_still_listed(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """A removal stopped part-way: the folder still listed keeps its row; its subfolder gone leaves."""
    _seed_deleted_folder(conn, tmp_path)
    (tmp_path / "Disk" / "movies" / "Gone (2020)").mkdir()

    drain(conn, _make_config())

    assert _path_rows(conn) == _SIBLINGS | {"movies/Gone (2020)"}


def test_drain_a_folder_deletion_keeps_the_path_row_of_a_folder_recreated_in_another_case(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The listing names the folder under a fold-equal spelling: it is there, its row stays."""
    _seed_deleted_folder(conn, tmp_path)
    (tmp_path / "Disk" / "movies" / "gone (2020)").mkdir()

    drain(conn, _make_config())

    assert "movies/Gone (2020)" in _path_rows(conn)


@pytest.mark.parametrize("answer", [None, OSError("listing refused")])
def test_drain_a_folder_deletion_keeps_a_path_row_no_listing_answers_for(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: object
) -> None:
    """A path row whose absence reads unknown, or whose read raises, stays; the event ends done."""
    from personalscraper.indexer.outbox import _apply

    def unknown(path: Path, root: Path) -> bool | None:
        if isinstance(answer, Exception):
            raise answer
        return None

    monkeypatch.setattr(_apply, "absence", unknown)
    _seed_deleted_folder(conn, tmp_path)

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (1, 0)
    assert _outbox_statuses(conn) == ["done"]
    assert _path_rows(conn) == _SIBLINGS | _GONE_ROWS


def test_drain_a_folder_deletion_whose_disk_drops_before_the_prune_removes_no_path_row(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mount, read again after the listings, is gone: no path row is deleted, the event ends done."""
    from personalscraper.indexer.outbox import _apply

    answers = iter([True, False])  # the removal's own check, then the prune's
    monkeypatch.setattr(_apply, "is_mounted", lambda path: next(answers))
    _seed_deleted_folder(conn, tmp_path)

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (1, 0)
    assert _outbox_statuses(conn) == ["done"]
    assert _path_rows(conn) == _SIBLINGS | _GONE_ROWS


def test_drain_a_folder_deletion_whose_path_delete_fails_undoes_the_path_step_alone(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """A failing path DELETE undoes every delete of the step and leaves the files retired and the row done."""
    disk_id, _kept_id = _seed_deleted_folder(conn, tmp_path)
    nfo_id = _insert_loose_file(conn, _insert_path(conn, disk_id, "movies/Gone (2020)/Subs"), "Gone.srt")
    conn.execute("CREATE TRIGGER refuse_path_delete BEFORE DELETE ON path BEGIN SELECT RAISE(ABORT, 'refused'); END")

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (1, 0)
    assert _outbox_statuses(conn) == ["done"]
    assert _path_rows(conn) == _SIBLINGS | _GONE_ROWS | {"movies/Gone (2020)/Subs"}
    deleted_at = conn.execute("SELECT deleted_at FROM media_file WHERE id = ?", (nfo_id,)).fetchone()[0]
    assert deleted_at is not None  # the event's retire stands


def test_drain_a_folder_deletion_whose_prune_read_fails_rolls_the_whole_event_back(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store error in a read that decides a delete fails the row whole: nothing pruned, the retire undone."""
    from personalscraper.indexer.outbox import _apply

    _seed_deleted_folder(conn, tmp_path)
    nfo_id = _insert_loose_file(conn, _gone_folder_row(conn), "Gone.nfo")

    def failing(conn: sqlite3.Connection, disk_id: int, rel: str) -> bool:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(_apply, "_holds_file_rows", failing)

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (0, 1)
    assert _outbox_statuses(conn) == ["failed"]
    assert _path_rows(conn) == _SIBLINGS | _GONE_ROWS
    assert conn.execute("SELECT deleted_at FROM media_file WHERE id = ?", (nfo_id,)).fetchone()[0] is None


def test_drain_a_folder_deletion_never_removes_a_path_row_holding_a_retired_file(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Were the file-row guard to answer wrong, the foreign key refuses: the whole step is undone, nothing lost."""
    from personalscraper.indexer.outbox import _apply

    _seed_deleted_folder(conn, tmp_path)
    extras = int(conn.execute("SELECT id FROM path WHERE rel_path = 'movies/Gone (2020)/Extras'").fetchone()[0])
    nfo_id = _insert_loose_file(conn, extras, "trailer.nfo")
    monkeypatch.setattr(_apply, "_holds_file_rows", lambda conn, disk_id, rel: False)

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (1, 0)
    assert _outbox_statuses(conn) == ["done"]
    assert _path_rows(conn) == _SIBLINGS | _GONE_ROWS  # the folder's row, deleted before the refusal, is back
    deleted_at = conn.execute("SELECT deleted_at FROM media_file WHERE id = ?", (nfo_id,)).fetchone()[0]
    assert deleted_at is not None


def test_drain_nfo_write_resolves_path_from_file_path(conn: sqlite3.Connection) -> None:
    """_apply_nfo_write resolves path_id from the parent directory of rel_path.

    Bug 3: rel_path in the nfo_write payload is a FILE path (e.g.
    "Movies/Test/Test.nfo"), but the path table stores DIRECTORY paths
    (e.g. "Movies/Test").  Before the fix, _resolve_path_id returned None
    because the full file path is not in the path table.  After the fix,
    the parent directory is used for the lookup.
    """
    disk_id = _insert_disk(conn)
    dir_rel_path = "movies/Test (2024)"
    _, item_id, _, _ = _seed_linked_item(conn, disk_id, dir_rel_path)

    # Payload uses a FILE path pointing into the directory.
    nfo_file_rel_path = dir_rel_path + "/Test (2024).nfo"
    row_id = outbox_repo.insert(
        conn,
        source="scraper",
        op="nfo_write",
        payload_json=json.dumps(
            {
                "disk_id": disk_id,
                "rel_path": nfo_file_rel_path,
                "item_kind": "movie",
                "tmdb_id": 99,
                "imdb_id": "tt9999999",
            }
        ),
    )

    stats = drain(conn, _make_config())

    # Row must be 'done' (path was resolved correctly via parent dir).
    assert stats.applied == 1
    assert stats.failed == 0

    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT status FROM index_outbox WHERE id = ?", (row_id,)).fetchone()
    assert r is not None
    assert r["status"] == "done", f"Expected 'done', got {r['status']!r}"

    # The media_item must have been updated with nfo_status='valid' and tmdb_id=99
    # (the latter now lives in ``external_ids_json``).
    item = conn.execute(
        "SELECT nfo_status, json_extract(external_ids_json, '$.tmdb.series_id') AS tmdb_id "
        "FROM media_item WHERE id = ?",
        (item_id,),
    ).fetchone()
    assert item is not None
    assert item["nfo_status"] == "valid", f"Expected nfo_status='valid', got {item['nfo_status']!r}"
    assert item["tmdb_id"] == "99", f"Expected tmdb_id='99', got {item['tmdb_id']!r}"


# ---------------------------------------------------------------------------
# publish_event() — swallows exceptions, logs indexer.db.outbox_lost
# ---------------------------------------------------------------------------


def test_publish_event_swallows_bad_db_path(tmp_path: Path) -> None:
    """publish_event() returns silently when the DB path does not exist (bad path)."""
    bad_db_path = tmp_path / "nonexistent_dir" / "library.db"
    # Should not raise.
    publish_event(
        disk_id=1,
        op="move",
        payload={"dst_rel_path": "foo", "filename": "bar.mkv", "size_bytes": 1, "mtime_ns": 1},
        db_path=bad_db_path,
    )


def test_publish_event_swallows_exception_on_sqlite_error(tmp_path: Path) -> None:
    """publish_event() returns silently on any sqlite3 exception."""
    with patch("personalscraper.indexer.outbox._publish.sqlite3.connect") as mock_connect:
        mock_connect.side_effect = sqlite3.OperationalError("database is locked")
        # Should not raise.
        publish_event(
            disk_id=99,
            op="nfo_write",
            payload={"rel_path": "foo", "item_kind": "movie"},
            db_path=tmp_path / "library.db",
        )


def test_publish_event_inserts_row(tmp_path: Path) -> None:
    """publish_event() inserts a pending row when the DB path is valid."""
    db_path = tmp_path / "library.db"
    c = sqlite3.connect(str(db_path), isolation_level=None)
    c.execute("PRAGMA foreign_keys=ON")
    from personalscraper.indexer.db import apply_migrations as _am  # noqa: PLC0415

    _am(c, MIGRATIONS_DIR)
    c.close()

    publish_event(
        disk_id=1,
        op="move",
        payload={"dst_rel_path": "movies/Foo", "filename": "foo.mkv", "size_bytes": 10, "mtime_ns": 100},
        db_path=db_path,
    )

    c2 = sqlite3.connect(str(db_path), isolation_level=None)
    c2.row_factory = sqlite3.Row
    rows = c2.execute("SELECT * FROM index_outbox WHERE status = 'pending'").fetchall()
    c2.close()
    assert len(rows) == 1
    assert rows[0]["op"] == "move"


def test_publish_event_uses_custom_db_path(tmp_path: Path) -> None:
    """publish_event() writes to the supplied db_path, not the default IndexerConfig path.

    This is the acceptance test for DESIGN §9.4: customising ``Config.indexer.db_path``
    must cause all write-through events to land in the user-configured database, not the
    default ``.data/library.db``.

    Steps:
    - Create two separate databases: ``custom.db`` (the target) and ``other.db``
      (a control DB — must remain empty after the call).
    - Apply migrations to both so the schema exists in each.
    - Call publish_event with ``db_path=custom_db_path``.
    - Assert index_outbox in ``custom.db`` has exactly one row.
    - Assert ``other.db`` remains empty (no accidental write to a default path).
    """
    custom_db_path = tmp_path / "custom.db"
    other_db_path = tmp_path / "other.db"

    for path in (custom_db_path, other_db_path):
        c = sqlite3.connect(str(path), isolation_level=None)
        c.execute("PRAGMA foreign_keys=ON")
        apply_migrations(c, MIGRATIONS_DIR)
        c.close()

    publish_event(
        disk_id=1,
        op="move",
        payload={"dst_rel_path": "movies/Custom", "filename": "custom.mkv", "size_bytes": 42, "mtime_ns": 999},
        db_path=custom_db_path,
    )

    # The row must land in the custom DB.
    c_custom = sqlite3.connect(str(custom_db_path), isolation_level=None)
    c_custom.row_factory = sqlite3.Row
    custom_rows = c_custom.execute("SELECT * FROM index_outbox").fetchall()
    c_custom.close()
    assert len(custom_rows) == 1, f"Expected 1 row in custom.db, got {len(custom_rows)}"
    assert custom_rows[0]["op"] == "move"

    # The other DB must be untouched (proves the default path is not used).
    c_other = sqlite3.connect(str(other_db_path), isolation_level=None)
    c_other.row_factory = sqlite3.Row
    other_rows = c_other.execute("SELECT * FROM index_outbox").fetchall()
    c_other.close()
    assert len(other_rows) == 0, f"Expected 0 rows in other.db, got {len(other_rows)}"


# ---------------------------------------------------------------------------
# drain_if_present() — convenience wrapper
# ---------------------------------------------------------------------------


def test_drain_if_present_returns_applied_count(conn: sqlite3.Connection) -> None:
    """drain_if_present() returns the number of successfully applied rows."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/DIP (2020)"
    _insert_path(conn, disk_id, rel_path)

    for i in range(3):
        outbox_repo.insert(
            conn,
            source="dispatch",
            op="move",
            payload_json=json.dumps(
                {
                    "disk_id": disk_id,
                    "dst_rel_path": rel_path,
                    "filename": f"dip_{i}.mkv",
                    "size_bytes": i * 10,
                    "mtime_ns": i * 100,
                }
            ),
        )

    count = drain_if_present(conn)
    assert count == 3


def test_drain_if_present_accepts_none_config(conn: sqlite3.Connection) -> None:
    """drain_if_present() works with config=None (uses default IndexerConfig)."""
    disk_id = _insert_disk(conn)
    rel_path = "movies/NoneConfig (2020)"
    _insert_path(conn, disk_id, rel_path)
    outbox_repo.insert(
        conn,
        source="dispatch",
        op="move",
        payload_json=json.dumps(
            {"disk_id": disk_id, "dst_rel_path": rel_path, "filename": "nc.mkv", "size_bytes": 1, "mtime_ns": 1}
        ),
    )

    # Pass no config argument — must not raise.
    count = drain_if_present(conn, config=None)
    assert count == 1


# ---------------------------------------------------------------------------
# Drain idempotence property test (Hypothesis) — DESIGN §9.3
# ---------------------------------------------------------------------------


def _valid_outbox_payload() -> st.SearchStrategy[str]:
    """Hypothesis strategy producing a valid 'move' op payload JSON string.

    Returns:
        Strategy yielding JSON strings with disk_id=1 and random filenames/sizes.
    """
    return st.builds(
        lambda fname, size, mtime: json.dumps(
            {
                "disk_id": 1,
                "dst_rel_path": "movies/PropTest (2020)",
                "filename": fname + ".mkv",
                "size_bytes": size,
                "mtime_ns": mtime,
            }
        ),
        fname=st.text(
            alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="_-"),
            min_size=1,
            max_size=20,
        ),
        size=st.integers(min_value=1, max_value=10_000_000),
        mtime=st.integers(min_value=1_000_000_000_000_000_000, max_value=2_000_000_000_000_000_000),
    )


@given(payloads=st.lists(_valid_outbox_payload(), min_size=1, max_size=10))
@settings(max_examples=40, deadline=10_000)
def test_drain_idempotence_property(payloads: list[str]) -> None:
    """Applying the drainer twice to the same set of rows yields identical DB state.

    Verifies the idempotence contract from DESIGN §9.3: replaying a fully-drained
    set of outbox rows produces no change to the indexer tables.
    """
    # Build an isolated in-memory DB per hypothesis example.
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)

    # Insert the disk and path that the payloads reference.
    from personalscraper.indexer.repos import disk_repo  # noqa: PLC0415

    disk_row = DiskRow(
        id=0,
        uuid="uuid-prop",
        label="PropDisk",
        mount_path="/Volumes/PropDisk",
        last_seen_at=int(time.time()),
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )
    disk_id = disk_repo.insert(c, disk_row)

    # Ensure disk.id = 1 matches the payload disk_id=1 we baked in.
    # If the auto-assigned id differs (first row should be 1), adjust payloads.
    patched_payloads = [p.replace('"disk_id": 1', f'"disk_id": {disk_id}') for p in payloads]

    path_row = PathRow(
        id=0,
        disk_id=disk_id,
        rel_path="movies/PropTest (2020)",
        dir_mtime_ns=None,
        last_walked_at=int(time.time()),
    )
    disk_repo.upsert_path(c, path_row)

    cfg = IndexerConfig()

    # First pass: insert all payloads and drain.
    for p in patched_payloads:
        outbox_repo.insert(c, source="dispatch", op="move", payload_json=p)
    drain(c, cfg)

    # Snapshot the media_file table.
    c.row_factory = sqlite3.Row
    snapshot_1 = {
        (r["path_id"], r["filename"]): (r["size_bytes"], r["mtime_ns"])
        for r in c.execute("SELECT path_id, filename, size_bytes, mtime_ns FROM media_file").fetchall()
    }

    # Second pass: insert the same payloads again and drain.
    for p in patched_payloads:
        outbox_repo.insert(c, source="dispatch", op="move", payload_json=p)
    drain(c, cfg)

    snapshot_2 = {
        (r["path_id"], r["filename"]): (r["size_bytes"], r["mtime_ns"])
        for r in c.execute("SELECT path_id, filename, size_bytes, mtime_ns FROM media_file").fetchall()
    }

    assert snapshot_1 == snapshot_2, "Drainer is not idempotent: DB state changed on second drain"
    c.close()


# ===========================================================================
# §5.3a — disk_id_for_path helper
# ===========================================================================


def _make_disk_row(uuid: str, label: str, mount_path: str | None, is_mounted: int) -> DiskRow:
    """Construct a DiskRow with sensible defaults for non-essential fields.

    Args:
        uuid: Volume UUID string.
        label: Display label.
        mount_path: Current mount point; ``None`` when unmounted.
        is_mounted: 0 or 1.

    Returns:
        A fully-populated :class:`DiskRow`.
    """
    return DiskRow(
        id=0,
        uuid=uuid,
        label=label,
        mount_path=mount_path,
        last_seen_at=int(time.time()),
        merkle_root=None,
        is_mounted=is_mounted,
        unreachable_strikes=0,
    )


class TestDiskIdForPath:
    """Tests for the disk_id_for_path helper."""

    def test_returns_disk_id_and_rel_path_for_mounted_disk(self, tmp_path: Path) -> None:
        """Returns (disk_id, rel_path) for a path under a mounted disk."""
        from personalscraper.indexer.repos import disk_repo  # noqa: PLC0415

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            apply_migrations(conn, MIGRATIONS_DIR)
            disk_id = disk_repo.insert(
                conn,
                _make_disk_row(uuid="u1", label="L1", mount_path="/Volumes/D1", is_mounted=1),
            )
        finally:
            conn.close()

        result = disk_id_for_path(Path("/Volumes/D1/movies/foo.mp4"), db_path)
        assert result == (disk_id, "movies/foo.mp4")

    def test_returns_none_for_unmounted_or_no_match(self, tmp_path: Path) -> None:
        """Returns None when no mounted disk matches the path prefix."""
        from personalscraper.indexer.repos import disk_repo  # noqa: PLC0415

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            apply_migrations(conn, MIGRATIONS_DIR)
            # mount_path must be NULL when is_mounted=0 (schema CHECK constraint).
            disk_repo.insert(
                conn,
                _make_disk_row(uuid="u1", label="L1", mount_path=None, is_mounted=0),
            )
        finally:
            conn.close()

        # Path under unmounted disk → None
        assert disk_id_for_path(Path("/Volumes/D1/movies/foo.mp4"), db_path) is None
        # Path with no matching disk → None
        assert disk_id_for_path(Path("/some/other/path"), db_path) is None

    def test_returns_none_on_db_error(self) -> None:
        """Returns None when DB cannot be opened (best-effort contract)."""
        assert disk_id_for_path(Path("/Volumes/D1/movies/foo.mp4"), Path("/nonexistent/dir/library.db")) is None

    def test_longest_prefix_match_wins(self, tmp_path: Path) -> None:
        """When two disks have nested mount_paths, the longest match wins."""
        from personalscraper.indexer.repos import disk_repo  # noqa: PLC0415

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            apply_migrations(conn, MIGRATIONS_DIR)
            disk_repo.insert(
                conn,
                _make_disk_row(uuid="u1", label="L1", mount_path="/Volumes", is_mounted=1),
            )
            d2 = disk_repo.insert(
                conn,
                _make_disk_row(uuid="u2", label="L2", mount_path="/Volumes/D1", is_mounted=1),
            )
        finally:
            conn.close()

        result = disk_id_for_path(Path("/Volumes/D1/foo.mp4"), db_path)
        assert result == (d2, "foo.mp4")


# ---------------------------------------------------------------------------
# §9.6 — Artwork kind whitelist in _apply_artwork_write
# ---------------------------------------------------------------------------


def test_apply_artwork_write_rejects_unknown_kind(conn: sqlite3.Connection) -> None:
    """_apply_artwork_write raises OutboxPayloadError for an unknown artwork kind.

    A payload with kind='malicious; DROP TABLE' must be rejected before any DB
    UPDATE is executed, demonstrating defensive depth in the JSON path builder.
    """
    from personalscraper.indexer.outbox._apply import _apply_artwork_write  # noqa: PLC0415
    from personalscraper.indexer.outbox._types import OutboxPayloadError  # noqa: PLC0415

    disk_id = _insert_disk(conn)
    rel_path = "movies/ArtKindTest (2020)"
    _seed_linked_item(conn, disk_id, rel_path)

    payload: dict[str, object] = {
        "disk_id": disk_id,
        "rel_path": rel_path + "/ArtKindTest (2020)-poster.jpg",
        "kind": "malicious; DROP TABLE",
    }
    with pytest.raises(OutboxPayloadError, match="unknown artwork kind"):
        _apply_artwork_write(conn, payload)  # type: ignore[arg-type]

    # No UPDATE should have been executed — media_item.artwork_json stays NULL.
    row = conn.execute("SELECT artwork_json FROM media_item").fetchone()
    assert row is None or row[0] is None


# ---------------------------------------------------------------------------
# A folder's deletion event, its folder spelt in another Unicode form (row 885)
# ---------------------------------------------------------------------------

#: An invented folder whose name has two Unicode spellings.
_E_ACUTE = unicodedata.lookup("LATIN CAPITAL LETTER E WITH ACUTE")
_ACCENTED = f"movies/{_E_ACUTE}t{_E_ACUTE.lower()} Invent{_E_ACUTE.lower()} (2031)"


@pytest.mark.parametrize(("stored", "published"), [("NFC", "NFD"), ("NFD", "NFC")])
def test_drain_a_folder_deletion_spelt_in_the_other_form_retires_its_files(
    conn: sqlite3.Connection, tmp_path: Path, stored: str, published: str
) -> None:
    """The row is stored in one form, the event names the folder in the other: its files gone are retired."""
    import unicodedata

    mount = tmp_path / "Disk"
    (mount / "movies").mkdir(parents=True)
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _seed_linked_item(conn, disk_id, unicodedata.normalize(stored, _ACCENTED), "Gone.mkv")
    _deletion_row(conn, disk_id, unicodedata.normalize(published, _ACCENTED))

    drain(conn, _make_config())

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 0


def test_drain_one_of_two_folders_differing_by_form_keeps_the_others_files(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A byte-exact disk held the folder in both forms and one went: the other's files stay live.

    The disk is simulated: this machine folds the two names into one folder. The composed folder is
    deleted, the decomposed one still lists its file. The other folder, listed as spelt, is no spelling of
    the event's: its file is neither retired nor counted in the warning. The deleted folder's own file stays
    live too, on the safe side: its parent lists a name of the same fold, which the one rule reads « there ».
    """
    import logging
    import unicodedata

    from personalscraper.core import listed_absent

    caplog.set_level(logging.WARNING)
    mount = tmp_path / "Disk"
    composed = unicodedata.normalize("NFC", _ACCENTED)
    decomposed = unicodedata.normalize("NFD", _ACCENTED)
    tree = {str(mount / "movies"): [Path(decomposed).name], str(mount / decomposed): ["Kept.mkv"]}

    def byte_exact(path: object) -> list[str]:
        if str(path) not in tree:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return tree[str(path)]

    mount.mkdir()
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _, _, _, gone = _seed_linked_item(conn, disk_id, composed, "Gone.mkv")
    _, _, _, kept = _seed_linked_item(conn, disk_id, decomposed, "Kept.mkv")
    monkeypatch.setattr(listed_absent.os, "listdir", byte_exact)
    _deletion_row(conn, disk_id, composed)

    drain(conn, _make_config())

    live = {row[0] for row in conn.execute("SELECT id FROM media_file WHERE deleted_at IS NULL")}
    assert (kept in live, gone in live) == (True, True)
    [warned] = [record for record in caplog.records if "indexer.outbox.removal.nothing_retired" in record.getMessage()]
    assert "'left': 1" in warned.getMessage()


def test_drain_a_folder_deletion_retiring_nothing_while_files_stay_live_warns(
    conn: sqlite3.Connection, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Every file of the deleted folder is still on the disk: nothing retired, and the drain says so."""
    import logging

    caplog.set_level(logging.WARNING)
    mount = tmp_path / "Disk"
    folder = mount / "movies" / "Stayed (2031)"
    folder.mkdir(parents=True)
    (folder / "Stayed.mkv").write_bytes(b"s")
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _seed_linked_item(conn, disk_id, "movies/Stayed (2031)", "Stayed.mkv")
    _deletion_row(conn, disk_id, "movies/Stayed (2031)")

    drain(conn, _make_config())

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 1
    assert "indexer.outbox.removal.nothing_retired" in caplog.text


@pytest.mark.parametrize("code", [13, 5], ids=["refused", "io-error"])
def test_drain_a_folder_deletion_whose_listing_fails_retires_nothing_and_fails_its_row(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    """Row 885: unknown keeps. A listing refused (EACCES) or failing (EIO) retires nothing; the row is not done."""
    from personalscraper.core import listed_absent

    mount = tmp_path / "Disk"
    mount.mkdir()
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _seed_linked_item(conn, disk_id, "movies/Unread (2031)", "Unread.mkv")
    _seed_linked_item(conn, disk_id, "movies/Unread (2031)/Extras", "Gone.mkv")

    def failing(path: object) -> list[str]:
        if str(path).endswith("Extras"):
            return []
        raise OSError(code, "listing failed", str(path))

    monkeypatch.setattr(listed_absent.os, "listdir", failing)
    _deletion_row(conn, disk_id, "movies/Unread (2031)")

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (0, 1)
    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 2
    assert [row[0] for row in conn.execute("SELECT status FROM index_outbox")] == ["failed"]


def test_two_drains_holding_one_fetched_batch_apply_each_row_once_and_never_an_older_after_a_newer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 885: two drains on two connections to one ``library.db`` file hold the same fetched row.

    The first drain fetched the older row of a file's key; before it applies it, a newer row of that key is
    published and a second drain (the web deletion's) fetches both, deduplicates the older and applies the
    newer. The first drain then finds its row no longer pending: it leaves it, counted neither applied nor
    failed, and the file keeps the newer row's size.
    """
    from personalscraper.indexer.outbox import _drain as drain_module

    db_path = tmp_path / "library.db"
    first = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    first.execute("PRAGMA foreign_keys=ON")
    apply_migrations(first, MIGRATIONS_DIR)
    second = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    disk_id = _insert_disk(first)
    _insert_path(first, disk_id, "movies/Twice (2031)")

    def publish(size: int) -> None:
        payload = {
            "disk_id": disk_id,
            "dst_rel_path": "movies/Twice (2031)",
            "filename": "Twice.mkv",
            "size_bytes": size,
            "mtime_ns": size,
        }
        outbox_repo.insert(first, source="dispatch", op="move", payload_json=json.dumps(payload))

    publish(1)
    real_fetch = outbox_repo.fetch_pending
    held: list[object] = []

    def fetch_then_lose_the_race(conn: sqlite3.Connection, limit: int = 100, *, after_id: int = 0) -> list[Any]:
        rows = real_fetch(conn, limit=limit, after_id=after_id)
        if conn is first and not held:
            held.append(rows)
            publish(2)
            drain(second, _make_config())
        return rows

    monkeypatch.setattr(drain_module.outbox_repo, "fetch_pending", fetch_then_lose_the_race)

    stats = drain(first, _make_config())

    assert held, "the first drain never fetched"
    sizes = [row[0] for row in first.execute("SELECT size_bytes FROM media_file")]
    applied = first.execute("SELECT COUNT(*) FROM scan_event WHERE event = 'outbox.move'").fetchone()[0]
    statuses = [row[0] for row in first.execute("SELECT status FROM index_outbox ORDER BY id")]
    assert (sizes, applied, statuses) == ([2], 1, ["done", "done"])
    assert (stats.applied, stats.failed) == (0, 0)
    first.close()
    second.close()


def test_drain_library_drains_on_its_own_connection_with_the_indexers_pragmas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 885: the public drain opens ``library.db`` as ``publish_event`` does, busy_timeout 5 s, and closes it."""
    from personalscraper.indexer.outbox import _drain as drain_module
    from personalscraper.indexer.outbox import drain_library

    db_path = tmp_path / "library.db"
    seeded = sqlite3.connect(str(db_path), isolation_level=None)
    apply_migrations(seeded, MIGRATIONS_DIR)
    seeded.close()
    seen: list[sqlite3.Connection] = []
    timeouts: list[int] = []
    modes: list[str] = []

    def watched(conn: sqlite3.Connection, config: IndexerConfig | None = None) -> int:
        seen.append(conn)
        timeouts.append(conn.execute("PRAGMA busy_timeout").fetchone()[0])
        modes.append(conn.execute("PRAGMA journal_mode").fetchone()[0])
        return 0

    monkeypatch.setattr(drain_module, "drain_if_present", watched)

    assert drain_library(db_path) == 0
    assert (timeouts, modes) == ([5000], ["wal"])
    with pytest.raises(sqlite3.ProgrammingError):
        seen[0].execute("SELECT 1")


def test_drain_library_refuses_a_store_newer_than_its_code(tmp_path: Path) -> None:
    """Row 885: a ``library.db`` migrated past this code is refused before any row is applied."""
    from personalscraper.core.sqlite.errors import SqliteSchemaNewerError
    from personalscraper.indexer.outbox import drain_library

    db_path = tmp_path / "library.db"
    seeded = sqlite3.connect(str(db_path), isolation_level=None)
    apply_migrations(seeded, MIGRATIONS_DIR)
    seeded.execute("PRAGMA user_version = 9999")
    seeded.close()

    with pytest.raises(SqliteSchemaNewerError):
        drain_library(db_path)


def test_drain_a_folder_deletion_whose_sibling_spelling_cannot_be_listed_fails_its_row(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 885: a stored spelling whose parent will not list is matched as the event's folder, its files unknown.

    The index stores the folder decomposed, the event names it composed. The category folder refuses its
    listing (EACCES): nothing tells whether the decomposed folder is another one, so it is matched, its file
    is asked its own listing, which answers nothing, and the row fails with nothing retired.
    """
    from personalscraper.core import listed_absent

    mount = tmp_path / "Disk"
    mount.mkdir()
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _seed_linked_item(conn, disk_id, unicodedata.normalize("NFD", _ACCENTED), "Gone.mkv")

    def refused(path: object) -> list[str]:
        if str(path) == str(mount / "movies"):
            raise PermissionError(13, "Permission denied", str(path))
        raise FileNotFoundError(2, "No such file or directory", str(path))

    monkeypatch.setattr(listed_absent.os, "listdir", refused)
    _deletion_row(conn, disk_id, unicodedata.normalize("NFC", _ACCENTED))

    drain(conn, _make_config())

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0] == 1
    assert [row[0] for row in conn.execute("SELECT status FROM index_outbox")] == ["failed"]


def test_drain_a_folder_deletion_published_in_decomposed_unicode_finds_the_composed_rows(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """A deletion event naming its folder in decomposed Unicode retires the rows indexed in the composed form.

    The preprod's reading: the event of a deleted film whose title carries an accent named the folder as
    the filesystem spelled it (a letter and a combining accent), the index held it composed, and the write
    stayed pending. The paths are compared in one normal form; no file is renamed for it.
    """
    composed = unicodedata.normalize("NFC", "movies/R\u00e8gne invent\u00e9 (2031)")
    decomposed = unicodedata.normalize("NFD", composed)
    assert composed != decomposed
    mount = tmp_path / "Disk"
    (mount / "movies").mkdir(parents=True)
    disk_id = _insert_disk(conn)
    conn.execute("UPDATE disk SET mount_path = ? WHERE id = ?", (str(mount), disk_id))
    _insert_path(conn, disk_id, "movies")
    _path, _item, _release, gone_id = _seed_linked_item(conn, disk_id, composed, "film.mkv")
    _deletion_row(conn, disk_id, decomposed)

    stats = drain(conn, _make_config())

    assert (stats.applied, stats.failed) == (1, 0)
    assert _outbox_statuses(conn) == ["done"]
    assert conn.execute("SELECT deleted_at IS NOT NULL FROM media_file WHERE id = ?", (gone_id,)).fetchone()[0] == 1
    # The row still holds its retired file, so it stays (row 923's rule); nothing else was touched.
    assert _path_rows(conn) == {"movies", composed}

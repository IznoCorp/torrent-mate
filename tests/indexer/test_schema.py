"""Round-trip tests for the indexer schema dataclasses and repository modules.

Covers:
- Insert + read-back round-trips for every repo (disk, item, file, tv, log).
- Trigger enforcement: inserting a season under a ``kind='movie'`` item raises IntegrityError.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import (
    disk_repo,
    file_repo,
    item_repo,
    log_repo,
    tv_repo,
)
from personalscraper.indexer.schema import (
    DeletedItemRow,
    DiskRow,
    EpisodeRow,
    ItemAttributeRow,
    MediaFileRow,
    MediaItemRow,
    MediaStreamRow,
    PathRow,
    ScanEventRow,
    ScanRunRow,
    SeasonRow,
)

# ---------------------------------------------------------------------------
# Fixture: in-memory DB seeded with the full migration chain
# ---------------------------------------------------------------------------

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB and apply all migrations.

    Returns:
        An open :class:`sqlite3.Connection` with the full schema applied.
    """
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    return c


# ---------------------------------------------------------------------------
# Helper to insert a minimal disk + path + media_item for FK scaffolding
# ---------------------------------------------------------------------------


def _insert_disk(c: sqlite3.Connection) -> int:
    """Insert a minimal disk row and return its id.

    Args:
        c: Open SQLite connection.

    Returns:
        The rowid of the inserted disk.
    """
    row = DiskRow(
        id=0,
        uuid="test-uuid-1",
        label="TestDisk",
        mount_path="/Volumes/TestDisk",
        last_seen_at=int(time.time()),
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )
    return disk_repo.insert(c, row)


def _insert_path(c: sqlite3.Connection, disk_id: int) -> int:
    """Insert a minimal path row and return its id.

    Args:
        c: Open SQLite connection.
        disk_id: FK to the disk row.

    Returns:
        The rowid of the inserted path.
    """
    row = PathRow(
        id=0,
        disk_id=disk_id,
        rel_path="001-MOVIES/Test Movie (2024)",
        dir_mtime_ns=None,
        last_walked_at=None,
    )
    return disk_repo.insert_path(c, row)


def _insert_show_item(c: sqlite3.Connection) -> int:
    """Insert a minimal media_item with kind='show' and return its id.

    Args:
        c: Open SQLite connection.

    Returns:
        The rowid of the inserted media item.
    """
    now = int(time.time())
    row = MediaItemRow(
        id=0,
        kind="show",
        title="Test Show",
        title_sort="Test Show",
        original_title=None,
        year=2024,
        category_id="tv_shows",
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
    return item_repo.insert(c, row)


def _insert_movie_item(c: sqlite3.Connection) -> int:
    """Insert a minimal media_item with kind='movie' and return its id.

    Args:
        c: Open SQLite connection.

    Returns:
        The rowid of the inserted media item.
    """
    now = int(time.time())
    row = MediaItemRow(
        id=0,
        kind="movie",
        title="Test Movie",
        title_sort="Test Movie",
        original_title=None,
        year=2024,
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
    return item_repo.insert(c, row)


def _insert_release(c: sqlite3.Connection, item_id: int) -> int:
    """Insert a minimal media_release row and return its id.

    Args:
        c: Open SQLite connection.
        item_id: FK to the media_item row.

    Returns:
        The rowid of the inserted release.
    """
    cur = c.execute(
        "INSERT INTO media_release (item_id, quality, primary_lang) VALUES (?, '1080p', 'fr')",
        (item_id,),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


# ---------------------------------------------------------------------------
# disk_repo round-trip tests
# ---------------------------------------------------------------------------


class TestDiskRepo:
    """Round-trip tests for disk_repo."""

    def test_insert_and_get_by_uuid(self, conn: sqlite3.Connection) -> None:
        """Inserting a disk and fetching by UUID returns equal data.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        fetched = disk_repo.get_by_uuid(conn, "test-uuid-1")
        assert fetched is not None
        assert fetched.id == disk_id
        assert fetched.uuid == "test-uuid-1"
        assert fetched.label == "TestDisk"
        assert fetched.is_mounted == 1

    def test_get_by_id(self, conn: sqlite3.Connection) -> None:
        """Fetching disk by PK matches inserted row.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        fetched = disk_repo.get_by_id(conn, disk_id)
        assert fetched is not None
        assert fetched.id == disk_id

    def test_get_by_uuid_missing(self, conn: sqlite3.Connection) -> None:
        """Fetching a non-existent UUID returns None.

        Args:
            conn: In-memory DB fixture.
        """
        assert disk_repo.get_by_uuid(conn, "no-such-uuid") is None

    def test_update_mount_path(self, conn: sqlite3.Connection) -> None:
        """update_mount_path persists the new path and is_mounted flag.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        result = disk_repo.update_mount_path(conn, disk_id, "/Volumes/Other")
        assert result is True
        fetched = disk_repo.get_by_id(conn, disk_id)
        assert fetched is not None
        assert fetched.mount_path == "/Volumes/Other"
        assert fetched.is_mounted == 1

    def test_update_mount_path_none(self, conn: sqlite3.Connection) -> None:
        """Setting mount_path to None marks disk as unmounted.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        disk_repo.update_mount_path(conn, disk_id, None)
        fetched = disk_repo.get_by_id(conn, disk_id)
        assert fetched is not None
        assert fetched.mount_path is None
        assert fetched.is_mounted == 0

    def test_update_merkle_root(self, conn: sqlite3.Connection) -> None:
        """update_merkle_root persists the new value.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        disk_repo.update_merkle_root(conn, disk_id, "abcdef0123456789")
        fetched = disk_repo.get_by_id(conn, disk_id)
        assert fetched is not None
        assert fetched.merkle_root == "abcdef0123456789"

    def test_upsert_path_roundtrip(self, conn: sqlite3.Connection) -> None:
        """Upserting a path twice only keeps one row with the latest values.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        now_ns = time.time_ns()
        r1 = PathRow(id=0, disk_id=disk_id, rel_path="Movies/Foo", dir_mtime_ns=now_ns, last_walked_at=1000)
        pid = disk_repo.upsert_path(conn, r1)
        r2 = PathRow(id=0, disk_id=disk_id, rel_path="Movies/Foo", dir_mtime_ns=now_ns + 1, last_walked_at=2000)
        pid2 = disk_repo.upsert_path(conn, r2)
        # Both calls should resolve to the same row
        assert pid == pid2
        assert conn.execute("SELECT id, last_walked_at FROM path").fetchall() == [(pid, 2000)]


# ---------------------------------------------------------------------------
# item_repo round-trip tests
# ---------------------------------------------------------------------------


class TestItemRepo:
    """Round-trip tests for item_repo."""

    def test_insert_and_get_by_id(self, conn: sqlite3.Connection) -> None:
        """Inserting a media item and fetching by id returns equal data.

        Args:
            conn: In-memory DB fixture.
        """
        item_id = _insert_movie_item(conn)
        fetched = item_repo.get_by_id(conn, item_id)
        assert fetched is not None
        assert fetched.id == item_id
        assert fetched.kind == "movie"
        assert fetched.title == "Test Movie"

    def test_delete(self, conn: sqlite3.Connection) -> None:
        """Deleting a media item makes get_by_id return None.

        Args:
            conn: In-memory DB fixture.
        """
        item_id = _insert_movie_item(conn)
        assert item_repo.remove_by_id(conn, item_id) is True
        assert item_repo.get_by_id(conn, item_id) is None

    def test_upsert_attr(self, conn: sqlite3.Connection) -> None:
        """upsert_attr stores and updates a flex attribute.

        Args:
            conn: In-memory DB fixture.
        """
        item_id = _insert_movie_item(conn)
        attr = ItemAttributeRow(item_id=item_id, key="trailer_found", value="1")
        item_repo.upsert_attr(conn, attr)
        fetched = item_repo.get_attr(conn, item_id, "trailer_found")
        assert fetched is not None
        assert fetched.value == "1"

        # Overwrite
        attr2 = ItemAttributeRow(item_id=item_id, key="trailer_found", value="0")
        item_repo.upsert_attr(conn, attr2)
        fetched2 = item_repo.get_attr(conn, item_id, "trailer_found")
        assert fetched2 is not None
        assert fetched2.value == "0"


# ---------------------------------------------------------------------------
# file_repo round-trip tests
# ---------------------------------------------------------------------------


class TestFileRepo:
    """Round-trip tests for file_repo."""

    def _make_file_row(self, release_id: int, path_id: int) -> MediaFileRow:
        """Build a minimal MediaFileRow for testing.

        Args:
            release_id: FK to the release row.
            path_id: FK to the path row.

        Returns:
            A :class:`MediaFileRow` ready for insertion.
        """
        now = int(time.time())
        return MediaFileRow(
            id=0,
            release_id=release_id,
            path_id=path_id,
            filename="movie.mkv",
            size_bytes=4_000_000_000,
            mtime_ns=time.time_ns(),
            ctime_ns=None,
            oshash="abcdef0123456789",
            xxh3_partial=None,
            xxh3_full=None,
            scan_generation=1,
            last_verified_at=now,
            enriched_at=None,
            miss_strikes=0,
            deleted_at=None,
        )

    def test_insert_and_get_by_id(self, conn: sqlite3.Connection) -> None:
        """Inserting a file and fetching by id returns equal data.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        path_id = _insert_path(conn, disk_id)
        item_id = _insert_movie_item(conn)
        release_id = _insert_release(conn, item_id)
        row = self._make_file_row(release_id, path_id)
        file_id = file_repo.insert(conn, row)
        fetched = file_repo.get_by_id(conn, file_id)
        assert fetched is not None
        assert fetched.id == file_id
        assert fetched.filename == "movie.mkv"
        assert fetched.oshash == "abcdef0123456789"

    def test_find_by_path_and_filename(self, conn: sqlite3.Connection) -> None:
        """find_by_path_and_filename returns the correct row.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        path_id = _insert_path(conn, disk_id)
        item_id = _insert_movie_item(conn)
        release_id = _insert_release(conn, item_id)
        row = self._make_file_row(release_id, path_id)
        file_id = file_repo.insert(conn, row)
        fetched = file_repo.find_by_path_and_filename(conn, path_id, "movie.mkv")
        assert fetched is not None
        assert fetched.id == file_id

    def test_insert_stream_and_get_streams(self, conn: sqlite3.Connection) -> None:
        """Inserting streams and fetching for a file returns them ordered by idx.

        Args:
            conn: In-memory DB fixture.
        """
        disk_id = _insert_disk(conn)
        path_id = _insert_path(conn, disk_id)
        item_id = _insert_movie_item(conn)
        release_id = _insert_release(conn, item_id)
        row = self._make_file_row(release_id, path_id)
        file_id = file_repo.insert(conn, row)

        s1 = MediaStreamRow(
            id=0,
            file_id=file_id,
            idx=0,
            kind="video",
            codec="h264",
            lang=None,
            channels=None,
            width=1920,
            height=1080,
            duration_ms=7200000,
            bitrate=8000000,
        )
        s2 = MediaStreamRow(
            id=0,
            file_id=file_id,
            idx=1,
            kind="audio",
            codec="ac3",
            lang="fr",
            channels=6,
            width=None,
            height=None,
            duration_ms=None,
            bitrate=448000,
        )
        file_repo.insert_stream(conn, s2)
        file_repo.insert_stream(conn, s1)

        streams = file_repo.get_streams_for_file(conn, file_id)
        assert len(streams) == 2
        # Ordered by idx, so s1 (idx=0) comes first
        assert streams[0].idx == 0
        assert streams[0].kind == "video"
        assert streams[1].idx == 1
        assert streams[1].kind == "audio"


# ---------------------------------------------------------------------------
# tv_repo round-trip tests
# ---------------------------------------------------------------------------


class TestTvRepo:
    """Round-trip tests for tv_repo."""

    def test_insert_season_and_get(self, conn: sqlite3.Connection) -> None:
        """Inserting a season under a show item and fetching by id returns equal data.

        Args:
            conn: In-memory DB fixture.
        """
        item_id = _insert_show_item(conn)
        season_row = SeasonRow(
            id=0,
            item_id=item_id,
            number=1,
            episode_count=0,
            has_poster=0,
            episodes_with_nfo=0,
        )
        season_id = tv_repo.insert_season(conn, season_row)
        fetched = tv_repo.get_season_by_id(conn, season_id)
        assert fetched is not None
        assert fetched.id == season_id
        assert fetched.item_id == item_id
        assert fetched.number == 1

    def test_insert_episode_and_get(self, conn: sqlite3.Connection) -> None:
        """Inserting an episode and fetching by id returns equal data.

        Args:
            conn: In-memory DB fixture.
        """
        item_id = _insert_show_item(conn)
        season_row = SeasonRow(id=0, item_id=item_id, number=1, episode_count=0, has_poster=0, episodes_with_nfo=0)
        season_id = tv_repo.insert_season(conn, season_row)
        ep_row = EpisodeRow(id=0, season_id=season_id, number=3, title="Pilot")
        ep_id = tv_repo.insert_episode(conn, ep_row)
        fetched = tv_repo.get_episode_by_id(conn, ep_id)
        assert fetched is not None
        assert fetched.id == ep_id
        assert fetched.number == 3
        assert fetched.title == "Pilot"

    def test_get_episodes_for_season_ordered(self, conn: sqlite3.Connection) -> None:
        """Episodes are returned ordered by number.

        Args:
            conn: In-memory DB fixture.
        """
        item_id = _insert_show_item(conn)
        season_row = SeasonRow(id=0, item_id=item_id, number=2, episode_count=0, has_poster=0, episodes_with_nfo=0)
        season_id = tv_repo.insert_season(conn, season_row)
        tv_repo.insert_episode(conn, EpisodeRow(id=0, season_id=season_id, number=5, title="E5"))
        tv_repo.insert_episode(conn, EpisodeRow(id=0, season_id=season_id, number=1, title="E1"))
        tv_repo.insert_episode(conn, EpisodeRow(id=0, season_id=season_id, number=3, title="E3"))
        episodes = tv_repo.get_episodes_for_season(conn, season_id)
        assert [e.number for e in episodes] == [1, 3, 5]

    def test_trigger_season_requires_show(self, conn: sqlite3.Connection) -> None:
        """trg_season_requires_show fires when item kind is 'movie'.

        Args:
            conn: In-memory DB fixture.
        """
        movie_id = _insert_movie_item(conn)
        season_row = SeasonRow(id=0, item_id=movie_id, number=1, episode_count=0, has_poster=0, episodes_with_nfo=0)
        with pytest.raises(sqlite3.IntegrityError):
            tv_repo.insert_season(conn, season_row)


# ---------------------------------------------------------------------------
# log_repo round-trip tests
# ---------------------------------------------------------------------------


class TestLogRepo:
    """Round-trip tests for log_repo."""

    def test_insert_scan_run_and_get(self, conn: sqlite3.Connection) -> None:
        """Inserting a scan run and fetching by id returns equal data.

        Args:
            conn: In-memory DB fixture.
        """
        now = int(time.time())
        row = ScanRunRow(
            id=0,
            generation=1,
            mode="full",
            disk_filter=None,
            started_at=now,
            finished_at=None,
            last_path=None,
            status="running",
            stats_json=None,
        )
        run_id = log_repo.insert_scan_run(conn, row)
        fetched = log_repo.get_scan_run_by_id(conn, run_id)
        assert fetched is not None
        assert fetched.id == run_id
        assert fetched.mode == "full"
        assert fetched.status == "running"

    def test_update_scan_run_status(self, conn: sqlite3.Connection) -> None:
        """update_scan_run_status changes status and finished_at.

        Args:
            conn: In-memory DB fixture.
        """
        now = int(time.time())
        row = ScanRunRow(
            id=0,
            generation=2,
            mode="quick",
            disk_filter=None,
            started_at=now,
            finished_at=None,
            last_path=None,
            status="running",
            stats_json=None,
        )
        run_id = log_repo.insert_scan_run(conn, row)
        log_repo.update_scan_run_status(conn, run_id, "ok", finished_at=now + 30)
        fetched = log_repo.get_scan_run_by_id(conn, run_id)
        assert fetched is not None
        assert fetched.status == "ok"
        assert fetched.finished_at == now + 30

    def test_insert_scan_run_sweeps_stale_running_rows(self, conn: sqlite3.Connection) -> None:
        """Stale ``running`` scan_run rows are aborted on next insert.

        Regression for the BDD audit (P10): a new ``insert_scan_run``
        marks any prior ``status='running'`` rows older than the stale
        threshold as ``aborted``. Without the sweep, killed scans
        accumulate as perpetually-running rows that confuse
        ``library-status`` and the resume heuristics.
        """
        now = int(time.time())
        stale_started = now - (7 * 3600)  # 7 hours ago — past the 6h cutoff
        # Seed a stale row pretending a previous scan was killed.
        stale_id = log_repo.insert_scan_run(
            conn,
            ScanRunRow(
                id=0,
                generation=1,
                mode="quick",
                disk_filter=None,
                started_at=stale_started,
                finished_at=None,
                last_path=None,
                status="running",
                stats_json=None,
            ),
        )

        # New scan starts. The sweep should fire as part of insert_scan_run.
        log_repo.insert_scan_run(
            conn,
            ScanRunRow(
                id=0,
                generation=2,
                mode="quick",
                disk_filter=None,
                started_at=now,
                finished_at=None,
                last_path=None,
                status="running",
                stats_json=None,
            ),
        )

        stale = log_repo.get_scan_run_by_id(conn, stale_id)
        assert stale is not None
        assert stale.status == "aborted"
        assert stale.finished_at == now

    def test_insert_scan_run_does_not_sweep_recent_running_rows(self, conn: sqlite3.Connection) -> None:
        """Recent ``status='running'`` rows must NOT be touched.

        Two concurrent scans (legitimate parallel mode + quick) would
        both be ``running`` ; the sweep must only target rows past the
        6-hour staleness threshold.
        """
        now = int(time.time())
        recent_id = log_repo.insert_scan_run(
            conn,
            ScanRunRow(
                id=0,
                generation=1,
                mode="full",
                disk_filter=None,
                started_at=now - 300,  # 5 minutes ago — well within threshold
                finished_at=None,
                last_path=None,
                status="running",
                stats_json=None,
            ),
        )
        log_repo.insert_scan_run(
            conn,
            ScanRunRow(
                id=0,
                generation=2,
                mode="quick",
                disk_filter=None,
                started_at=now,
                finished_at=None,
                last_path=None,
                status="running",
                stats_json=None,
            ),
        )
        recent = log_repo.get_scan_run_by_id(conn, recent_id)
        assert recent is not None
        assert recent.status == "running"  # untouched

    def test_insert_scan_event(self, conn: sqlite3.Connection) -> None:
        """Inserting a scan event succeeds and returns a positive rowid.

        Args:
            conn: In-memory DB fixture.
        """
        now = int(time.time())
        run_row = ScanRunRow(
            id=0,
            generation=3,
            mode="incremental",
            disk_filter=None,
            started_at=now,
            finished_at=None,
            last_path=None,
            status="running",
            stats_json=None,
        )
        run_id = log_repo.insert_scan_run(conn, run_row)
        ev_row = ScanEventRow(
            id=0,
            scan_id=run_id,
            ts=now,
            item_id=None,
            file_id=None,
            event="indexer.scan.started",
            payload_json=None,
        )
        ev_id = log_repo.insert_scan_event(conn, ev_row)
        assert ev_id > 0

    def test_insert_deleted_item(self, conn: sqlite3.Connection) -> None:
        """Inserting a deleted_item tombstone returns a positive rowid.

        Args:
            conn: In-memory DB fixture.
        """
        now = int(time.time())
        row = DeletedItemRow(
            id=0,
            kind="file",
            original_id=42,
            deleted_at=now,
            reason="miss_strikes",
            payload_json=None,
        )
        di_id = log_repo.insert_deleted_item(conn, row)
        assert di_id > 0

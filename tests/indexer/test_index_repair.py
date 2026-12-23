"""The index reads « gone » only from a listing, and a run reads only what it can see (row 663, group C).

Each test builds a real tree under ``tmp_path`` and runs the code under test on it. A
« ghost » (an entry its folder lists but no stat resolves, as macFUSE shows on NTFS) is a
dangling symlink; an unreadable folder is a folder with mode ``000``. Only the seams
around the code under test are stubbed (the volume check, where a ``tmp_path`` folder
cannot be a mounted volume), never the function itself.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.merkle import DiskMountStatus, verify_disk_mounted
from personalscraper.indexer.repos import disk_repo, outbox_repo
from personalscraper.indexer.scanner import ScanMode, scan
from personalscraper.indexer.schema import DiskRow

_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "personalscraper" / "indexer" / "migrations"
_GUARD_PATCH = "personalscraper.indexer.scanner.guard_disk_mounted"
_RECONCILE_VERIFY_PATCH = "personalscraper.indexer.reconcile.verify_disk_mounted"
_VERIFIED = DiskMountStatus.MOUNTED_AND_VERIFIED


def _conn(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a store with every migration applied, in memory or at *db_path*."""
    conn = sqlite3.connect(str(db_path) if db_path else ":memory:", isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    apply_migrations(conn, _MIGRATIONS_DIR)
    return conn


def _disk(conn: sqlite3.Connection, mount: Path, label: str = "Repair") -> DiskRow:
    """Insert one mounted disk row at *mount*."""
    row = DiskRow(
        id=0,
        uuid=f"uuid-{label}",
        label=label,
        mount_path=str(mount),
        last_seen_at=int(time.time()),
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )
    return dataclasses.replace(row, id=disk_repo.insert(conn, row))


def _film(mount: Path, name: str = "Film (2020)") -> Path:
    """One film folder holding one video under ``films/``; returns the folder."""
    folder = mount / "films" / name
    folder.mkdir(parents=True)
    (folder / f"{name}.mkv").write_bytes(os.urandom(4096))
    return folder


def _full_scan(conn: sqlite3.Connection, disk: DiskRow, **kwargs: object) -> object:
    """Run one real full scan of *disk*, its volume guard answering « mounted »."""
    with patch(_GUARD_PATCH, return_value=None):
        return scan([disk], ScanMode.full, generation=1, conn=conn, event_bus=EventBus(), **kwargs)  # type: ignore[arg-type]


@contextmanager
def _unreadable(folder: Path) -> Iterator[None]:
    """Make *folder* refuse its listing and every stat below it, then restore it."""
    folder.chmod(0)
    try:
        yield
    finally:
        folder.chmod(0o755)


# ---------------------------------------------------------------------------
# X-1 — reconcile reads a path missing only on a verified disk, from a listing
# ---------------------------------------------------------------------------


@pytest.mark.real_mount_check
def test_reconcile_reads_no_path_missing_on_a_disk_that_does_not_verify(tmp_path: Path) -> None:
    """X-1: the ``is_mounted`` column let every path of an unplugged disk read missing.

    A ``tmp_path`` folder lies on the system volume, which the one mount rule refuses: it
    is exactly a stale mount path left behind by a disk that dropped off.
    """
    from personalscraper.indexer.reconcile import detect_path_missing

    conn = _conn()
    disk = _disk(conn, tmp_path)
    conn.execute("INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Gone (2020)')", (disk.id,))

    assert detect_path_missing(conn) == []


def test_reconcile_reads_a_ghost_folder_as_present_and_a_gone_one_as_missing(tmp_path: Path) -> None:
    """X-1: ``Path.exists()`` read a ghost entry its folder still lists as missing."""
    from personalscraper.indexer.reconcile import detect_path_missing

    conn = _conn()
    disk = _disk(conn, tmp_path)
    (tmp_path / "films").mkdir()
    (tmp_path / "films" / "Ghost (2020)").symlink_to(tmp_path / "nowhere")
    ghost = conn.execute("INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Ghost (2020)')", (disk.id,)).lastrowid
    gone = conn.execute("INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Gone (2020)')", (disk.id,)).lastrowid

    with patch(_RECONCILE_VERIFY_PATCH, return_value=_VERIFIED):
        missing = detect_path_missing(conn)

    assert ghost not in missing
    assert missing == [gone]


# ---------------------------------------------------------------------------
# X-8 — a content-drift repair that cannot read its file is not done
# ---------------------------------------------------------------------------


def test_a_content_drift_repair_that_cannot_read_its_file_stays_pending(tmp_path: Path) -> None:
    """X-8: an unreadable file completed the repair as a no-op; no later scan saw the drift again."""
    from personalscraper.indexer.repair import CONTENT_DRIFT_REASON, drain, enqueue_repair, repair_processor

    conn = _conn()
    folder = _film(tmp_path)
    disk = _disk(conn, tmp_path)
    _full_scan(conn, disk)
    file_id = conn.execute("SELECT id FROM media_file").fetchone()[0]
    enqueue_repair(conn, scope="file", scope_id=file_id, reason=CONTENT_DRIFT_REASON, payload={})
    conn.commit()

    with _unreadable(folder):
        stats = drain(conn, budget_seconds=30, processor=repair_processor)
    assert conn.execute("SELECT status FROM repair_queue").fetchone()[0] == "pending"
    assert stats.deferred == 1

    stats = drain(conn, budget_seconds=30, processor=repair_processor)
    assert conn.execute("SELECT status FROM repair_queue").fetchone()[0] == "done"


# ---------------------------------------------------------------------------
# J-4 — a disk path on the system volume is unmounted, read before any sentinel
# ---------------------------------------------------------------------------


@pytest.mark.real_mount_check
def test_a_disk_path_on_the_system_volume_is_unmounted(tmp_path: Path) -> None:
    """J-4: the volume root resolved to the system volume, which IS a mount, and read NO_SENTINEL.

    The mount guard answers NO_SENTINEL by writing a sentinel at that root.
    """
    conn = _conn()
    disk = _disk(conn, tmp_path)

    assert verify_disk_mounted(disk) is DiskMountStatus.UNMOUNTED


# ---------------------------------------------------------------------------
# J-11 — a secondary index a killed run left dropped comes back
# ---------------------------------------------------------------------------


def _file_indexes(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name IN ('media_file', 'media_stream')"
        " AND sql IS NOT NULL"
    ).fetchall()
    return {r[0] for r in rows}


def test_a_full_scan_restores_a_secondary_index_a_killed_run_left_dropped(tmp_path: Path) -> None:
    """J-11: the DDL lived in the killed process; every later run captured nothing to recreate."""
    conn = _conn()
    _film(tmp_path)
    disk = _disk(conn, tmp_path)
    declared = _file_indexes(conn)
    dropped = sorted(declared)[0]
    conn.execute(f'DROP INDEX "{dropped}"')

    _full_scan(conn, disk)

    assert _file_indexes(conn) == declared


# ---------------------------------------------------------------------------
# J-13 — a crashed run's position is read, and the resumed walk completes nothing
# ---------------------------------------------------------------------------


def test_a_crashed_runs_position_is_taken_and_its_resumed_disk_is_not_completed(tmp_path: Path) -> None:
    """J-13: the query read this run's own row, so a crashed run was never resumed nor closed.

    Resumed, the walk skips every file before the position: the disk must not count as
    completed, or the strikes, the ghost pass and the lost-row exits would read the
    skipped files as gone.
    """
    db_path = tmp_path / "library.db"
    conn = _conn(db_path)
    mount = tmp_path / "disk"
    first = _film(mount, "Alpha (2020)")
    _film(mount, "Omega (2021)")
    disk = _disk(conn, mount)
    crashed = conn.execute(
        "INSERT INTO scan_run (generation, mode, started_at, last_path, status) VALUES (1, 'full', ?, ?, 'running')",
        (int(time.time()) - 600, f"{disk.label}/films/{first.name}/{first.name}.mkv"),
    ).lastrowid
    conn.commit()

    result = _full_scan(conn, disk, db_path=db_path)

    status = conn.execute("SELECT status FROM scan_run WHERE id = ?", (crashed,)).fetchone()[0]
    assert status == "aborted", "the predecessor's position was taken: it must not be resumed again"
    assert disk.id in result.unfinished_disk_ids  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# IX-8 — a file the linker has not linked yet keeps its item
# ---------------------------------------------------------------------------


def test_an_item_whose_folder_holds_an_unlinked_live_file_holds_live_files(tmp_path: Path) -> None:
    """IX-8: the phantom-row removal counted release-linked files only and deleted a live item."""
    from personalscraper.indexer.phantom_rows import item_holds_live_files

    conn = _conn()
    folder = _film(tmp_path)
    disk = _disk(conn, tmp_path)
    path_id = conn.execute(
        "INSERT INTO path (disk_id, rel_path) VALUES (?, ?)", (disk.id, str(folder.relative_to(tmp_path)))
    ).lastrowid
    conn.execute(
        "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
        " last_verified_at, miss_strikes) VALUES (NULL, ?, ?, 4096, 1, 1, 1, 0)",
        (path_id, f"{folder.name}.mkv"),
    )
    item_id = conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, category_id, date_created, date_modified)"
        " VALUES ('movie', 'Film', 'Film', 'movies', 1, 1)"
    ).lastrowid
    conn.execute(
        "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)", (item_id, str(folder))
    )

    assert item_holds_live_files(conn, int(item_id))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# IX-9 — pass 1 reads a differently named NFO by the one rule
# ---------------------------------------------------------------------------


def test_pass_one_reads_an_nfo_not_named_after_its_folder_as_valid(tmp_path: Path) -> None:
    """IX-9: pass 1 read ``<title>.nfo`` only; the enrich pass read any ``*.nfo``: the status flipped."""
    from personalscraper.indexer.scanner._modes._item_stage import _nfo_metadata_for_dir

    folder = _film(tmp_path)
    (folder / "movie.nfo").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>Film</title>'
        '<uniqueid type="tmdb" default="true">4242</uniqueid></movie>\n',
        encoding="utf-8",
    )

    meta, status = _nfo_metadata_for_dir(folder, folder.name, is_tvshow=False)

    assert status == "valid"
    # The identity is read from the canonical name only (row 805).
    assert (meta["tmdb_id"], meta["imdb_id"], meta["tvdb_id"]) == (None, None, None)


# ---------------------------------------------------------------------------
# IX-10 — verify's drift is a content-drift repair, which a handler treats
# ---------------------------------------------------------------------------


def test_verify_enqueues_its_drift_as_the_treated_content_drift_repair(tmp_path: Path) -> None:
    """IX-10: verify enqueued its drift under its own reason, which nothing treated (marked done)."""
    from personalscraper.indexer.repair import has_treatment

    conn = _conn()
    folder = _film(tmp_path)
    disk = _disk(conn, tmp_path)
    _full_scan(conn, disk)
    (folder / f"{folder.name}.mkv").write_bytes(os.urandom(8192))

    with patch(_GUARD_PATCH, return_value=None):
        scan([disk], ScanMode.verify, generation=2, conn=conn, event_bus=EventBus())

    rows = conn.execute("SELECT scope, reason, payload_json FROM repair_queue").fetchall()
    assert [(scope, reason) for scope, reason, _ in rows] == [("file", "content_drift")]
    assert has_treatment(rows[0][0], rows[0][1], json.loads(rows[0][2]))


# ---------------------------------------------------------------------------
# IX-12 — a file whose stat fails counts as differing in the bulk-change sample
# ---------------------------------------------------------------------------


def test_a_file_whose_stat_fails_counts_as_differing_in_the_bulk_change_sample(tmp_path: Path) -> None:
    """IX-12: every stat failing gave an empty sample, a delta of 0, and the disk never froze."""
    from personalscraper.indexer.scanner._walker import _sample_fresh_fingerprints

    conn = _conn()
    folder = _film(tmp_path)
    disk = _disk(conn, tmp_path)
    _full_scan(conn, disk)
    assert [tuple(r) for r in conn.execute("SELECT size_bytes FROM media_file")] == [(4096,)]

    with _unreadable(folder):
        sample = _sample_fresh_fingerprints(conn, disk.id, str(tmp_path))

    assert [fp.size for fp in sample] == [-1]


# ---------------------------------------------------------------------------
# Outbox — a move is keyed on both its paths
# ---------------------------------------------------------------------------


def test_two_moves_into_one_destination_from_two_sources_are_two_changes(tmp_path: Path) -> None:
    """Keyed on the destination alone, the older move was marked done unapplied."""
    from personalscraper.indexer.config import IndexerConfig
    from personalscraper.indexer.outbox._drain import drain

    conn = _conn()
    disk = _disk(conn, tmp_path)
    for src in ("films/A (2020)", "films/B (2020)"):
        payload = {
            "disk_id": disk.id,
            "src_rel_path": src,
            "dst_rel_path": "films/Film (2020)",
            "filename": "Film (2020).mkv",
            "size_bytes": 4096,
            "mtime_ns": 1,
        }
        outbox_repo.insert(conn, source="scanner", op="move", payload_json=json.dumps(payload))

    stats = drain(conn, IndexerConfig())

    assert (stats.applied, stats.deduped) == (2, 0)


# ---------------------------------------------------------------------------
# X-1 / repair drain — a queued prune is asked again, on the same evidence
# ---------------------------------------------------------------------------


def _queued_prune(conn: sqlite3.Connection, disk: DiskRow, rel: str) -> int:
    """Index one live file under *rel* and queue the prune ``detect_path_missing`` enqueues; returns the file id."""
    from personalscraper.indexer.repair import SOFT_DELETE_SUBTREE_ACTION, enqueue_repair

    path_id = conn.execute("INSERT INTO path (disk_id, rel_path) VALUES (?, ?)", (disk.id, rel)).lastrowid
    file_id = conn.execute(
        "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
        " last_verified_at, miss_strikes) VALUES (NULL, ?, 'f.mkv', 1, 1, 1, 1, 0)",
        (path_id,),
    ).lastrowid
    enqueue_repair(
        conn,
        scope="path",
        scope_id=int(path_id),  # type: ignore[arg-type]
        reason="path_missing",
        payload={"action": SOFT_DELETE_SUBTREE_ACTION},
    )
    conn.commit()
    return int(file_id)  # type: ignore[arg-type]


def _live(conn: sqlite3.Connection, file_id: int) -> bool:
    """Whether the file row is still there without a tombstone."""
    row = conn.execute("SELECT deleted_at FROM media_file WHERE id = ?", (file_id,)).fetchone()
    return row is not None and row[0] is None


def test_a_queued_prune_of_a_folder_its_parent_still_lists_prunes_nothing(tmp_path: Path) -> None:
    """The drain pruned on the enqueue-time evidence; an entry its parent lists is not gone.

    A dangling symlink is listed and ``lstat`` resolves it: the folder reads present again,
    the row is done with nothing pruned. (A macFUSE ghost, whose ``lstat`` fails too, waits
    as deferred: it cannot be built on a ``tmp_path`` tree.)
    """
    from personalscraper.indexer.repair import drain, repair_processor

    conn = _conn()
    disk = _disk(conn, tmp_path)
    (tmp_path / "films").mkdir()
    (tmp_path / "films" / "Ghost (2020)").symlink_to(tmp_path / "nowhere")
    file_id = _queued_prune(conn, disk, "films/Ghost (2020)")

    with patch(_RECONCILE_VERIFY_PATCH, return_value=_VERIFIED):
        drain(conn, budget_seconds=30, processor=repair_processor)

    assert _live(conn, file_id)


@pytest.mark.real_mount_check
def test_a_queued_prune_on_a_disk_that_does_not_verify_waits_and_prunes_nothing(tmp_path: Path) -> None:
    """A row may wait in the queue while its disk drops: the drain asks the volume again."""
    from personalscraper.indexer.repair import drain, repair_processor

    conn = _conn()
    disk = _disk(conn, tmp_path)
    file_id = _queued_prune(conn, disk, "films/Gone (2020)")

    stats = drain(conn, budget_seconds=30, processor=repair_processor)

    assert (stats.deferred, _live(conn, file_id)) == (1, True)


def test_a_queued_prune_of_a_folder_its_parent_lists_without_prunes_it(tmp_path: Path) -> None:
    """The control: a folder positively gone from a verified disk is pruned and the row done."""
    from personalscraper.indexer.repair import drain, repair_processor

    conn = _conn()
    disk = _disk(conn, tmp_path)
    (tmp_path / "films").mkdir()
    file_id = _queued_prune(conn, disk, "films/Gone (2020)")

    with patch(_RECONCILE_VERIFY_PATCH, return_value=_VERIFIED):
        drain(conn, budget_seconds=30, processor=repair_processor)

    assert _live(conn, file_id) is False
    assert conn.execute("SELECT status FROM repair_queue").fetchone()[0] == "done"


# ---------------------------------------------------------------------------
# Correction round 1 (review of torrent-mate#1440)
# ---------------------------------------------------------------------------


def _incremental_scan(conn: sqlite3.Connection, disk: DiskRow, **kwargs: object) -> object:
    """Run one real incremental scan of *disk*, its volume guard answering « mounted »."""
    with patch(_GUARD_PATCH, return_value=None):
        return scan([disk], ScanMode.incremental, generation=2, conn=conn, event_bus=EventBus(), **kwargs)  # type: ignore[arg-type]


def test_an_oshash_collision_is_counted_in_the_scan_summary_and_never_enqueued(tmp_path: Path) -> None:
    """Finding 3: drift enqueued an untreated ``oshash_collision`` row, which the drain failed uncounted.

    A copy of an indexed film under another folder carries the same content hash while the
    original is still there: a collision. The queue's gate keeps it out and the scan counts it.
    """
    conn = _conn()
    folder = _film(tmp_path)
    disk = _disk(conn, tmp_path)
    _full_scan(conn, disk)
    copy = tmp_path / "films" / "Copy (2020)"
    copy.mkdir()
    (copy / "Copy (2020).mkv").write_bytes((folder / f"{folder.name}.mkv").read_bytes())

    result = _incremental_scan(conn, disk)

    assert result.oshash_collisions == 1  # type: ignore[attr-defined]
    assert conn.execute("SELECT COUNT(*) FROM repair_queue").fetchone()[0] == 0


def test_the_queue_gate_keeps_out_a_kind_no_handler_treats(tmp_path: Path) -> None:
    """Finding 3: the one gate is the enqueue helper itself, whoever the producer."""
    from personalscraper.indexer.repair import enqueue_repair

    conn = _conn()

    assert enqueue_repair(conn, scope="file", scope_id=7, reason="oshash_collision") is None
    assert enqueue_repair(conn, scope="file", scope_id=8, reason="content_drift") is not None
    assert [tuple(r) for r in conn.execute("SELECT scope_id, reason FROM repair_queue")] == [(8, "content_drift")]


def test_a_crashed_full_walks_position_is_not_taken_by_a_post_dispatch_incremental_scan(tmp_path: Path) -> None:
    """Finding 4: any run took a crash position, mode and disk ignored.

    A full walk killed on disk « Zeta » left a position the post-dispatch incremental scan
    of disk « Alpha » took: every Alpha path sorts below it, so the freshly dispatched film
    was skipped. Only the same mode over the same disks resumes; this run closes the
    predecessor and starts from nothing.
    """
    db_path = tmp_path / "library.db"
    conn = _conn(db_path)
    mount = tmp_path / "alpha"
    disk = _disk(conn, mount, label="Alpha")
    mount.mkdir()
    crashed = conn.execute(
        "INSERT INTO scan_run (generation, mode, started_at, last_path, status) VALUES (1, 'full', ?, ?, 'running')",
        (int(time.time()) - 600, "Zeta/films/Last (2020)/Last (2020).mkv"),
    ).lastrowid
    conn.commit()
    dispatched = _film(mount, "Fresh (2024)")

    _incremental_scan(conn, disk, db_path=db_path, disk_filter="Alpha")

    names = [r[0] for r in conn.execute("SELECT filename FROM media_file")]
    assert names == [f"{dispatched.name}.mkv"]
    assert conn.execute("SELECT status FROM scan_run WHERE id = ?", (crashed,)).fetchone()[0] == "aborted"


def test_a_content_drift_repair_whose_file_its_folder_still_lists_stays_pending(tmp_path: Path) -> None:
    """Finding 5: « no such file » for an entry its folder still lists (a ghost) is not « gone ».

    The file is replaced by a dangling symlink of its name: the folder lists it, every stat
    answers ENOENT. The row stays pending and the stored fingerprint is untouched.
    """
    from personalscraper.indexer.repair import CONTENT_DRIFT_REASON, drain, enqueue_repair, repair_processor

    conn = _conn()
    folder = _film(tmp_path)
    disk = _disk(conn, tmp_path)
    _full_scan(conn, disk)
    file_id, before = conn.execute("SELECT id, xxh3_partial FROM media_file").fetchone()
    enqueue_repair(conn, scope="file", scope_id=file_id, reason=CONTENT_DRIFT_REASON, payload={})
    conn.commit()
    video = folder / f"{folder.name}.mkv"
    video.unlink()
    video.symlink_to(tmp_path / "nowhere.mkv")

    stats = drain(conn, budget_seconds=30, processor=repair_processor)

    assert stats.deferred == 1
    assert conn.execute("SELECT status FROM repair_queue").fetchone()[0] == "pending"
    assert conn.execute("SELECT xxh3_partial FROM media_file WHERE id = ?", (file_id,)).fetchone()[0] == before


def test_a_sampled_file_gone_counts_as_differing_in_the_bulk_change_sample(tmp_path: Path) -> None:
    """Finding 7: a sampled ENOENT was skipped; a disk whose files had all vanished gave a delta of 0."""
    from personalscraper.indexer.merkle import compute_merkle_delta
    from personalscraper.indexer.scanner._walker import _build_disk_fingerprints, _sample_fresh_fingerprints

    conn = _conn()
    folder = _film(tmp_path)
    disk = _disk(conn, tmp_path)
    _full_scan(conn, disk)
    (folder / f"{folder.name}.mkv").unlink()

    sample = _sample_fresh_fingerprints(conn, disk.id, str(tmp_path))

    assert [fp.size for fp in sample] == [-1]
    assert compute_merkle_delta(_build_disk_fingerprints(conn, disk.id), sample) == 1.0


def test_a_disk_whose_sampled_files_all_vanished_freezes(tmp_path: Path) -> None:
    """Finding 7: a mass disappearance on a verified disk is the bulk change the guard exists for."""
    from personalscraper.indexer.merkle import DiskBulkChangeDetected

    conn = _conn()
    disk = _disk(conn, tmp_path)
    videos = [_film(tmp_path, f"Film {n} (2020)") / f"Film {n} (2020).mkv" for n in range(3)]
    _full_scan(conn, disk)
    for video in videos:
        video.unlink()
    # The root gate compares the index with itself: a walk (and the guard) runs only on a
    # miss, which a write to the index since the last walk causes. Stand one in.
    disk_repo.update_merkle_root(conn, disk.id, "stale-root")
    disk = disk_repo.get_by_id(conn, disk.id)  # type: ignore[assignment]

    with pytest.raises(DiskBulkChangeDetected):
        _incremental_scan(conn, disk)


def test_a_drain_that_defers_more_rows_than_sqlite_takes_variables_finishes(tmp_path: Path) -> None:
    """Note 2(a): the drain kept its deferred rows out with ``id NOT IN (...)``, one variable each.

    The connection's real variable limit is lowered to 20: past it, the batch SELECT raised
    outside the per-row handling and the drain stopped. Each row is attempted once.
    """
    from personalscraper.indexer.repair import CONTENT_DRIFT_REASON, RepairDeferred, drain, enqueue_repair

    conn = _conn()
    for file_id in range(1, 31):
        enqueue_repair(conn, scope="file", scope_id=file_id, reason=CONTENT_DRIFT_REASON)
    conn.commit()
    conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 20)

    def _unreadable(_conn: sqlite3.Connection, _row: object) -> None:
        raise RepairDeferred("disk off its volume")

    stats = drain(conn, budget_seconds=30, processor=_unreadable)

    assert (stats.processed, stats.deferred, stats.budget_exhausted) == (30, 30, False)
    assert {r[0] for r in conn.execute("SELECT attempts FROM repair_queue")} == {1}


def test_a_stray_complete_nfo_of_another_film_gives_no_identity_and_no_dispatch_match(tmp_path: Path) -> None:
    """Row 805: an NFO under another name, complete, named the staging folder's identity.

    The dispatch matches a staging folder to a library entry by that identity, and a movie
    target's folder is replaced: a stray copy of another film's NFO aimed the dispatch at
    that film's folder. Only the canonical ``<title>.nfo`` gives an identity.
    """
    from personalscraper.core.event_bus import EventBus
    from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
    from personalscraper.indexer.scanner._modes._item_stage import _nfo_metadata_for_dir

    def _nfo(path: Path, uniqueid: str) -> None:
        path.write_text(
            f'<?xml version="1.0" encoding="UTF-8"?>\n<movie><title>{path.stem}</title>{uniqueid}</movie>\n',
            encoding="utf-8",
        )

    other = tmp_path / "disk1" / "films" / "Other Picture (1998)"
    other.mkdir(parents=True)
    _nfo(other / "Other Picture.nfo", '<uniqueid type="tmdb" default="true">795</uniqueid>')
    staging = tmp_path / "staging" / "Brand New Picture (2024)"
    staging.mkdir(parents=True)
    _nfo(staging / "Brand New Picture.nfo", "")  # incomplete: no provider id
    _nfo(staging / "Other Picture.nfo", '<uniqueid type="tmdb" default="true">795</uniqueid>')

    meta, _status = _nfo_metadata_for_dir(staging, "Brand New Picture", is_tvshow=False)
    idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
    idx.add(IndexEntry(name=other.name, disk="disk1", category="movies", path=str(other), media_type="movie"))
    found = idx.find(staging.name, "movie", media_dir=staging)

    assert (meta["tmdb_id"], meta["imdb_id"], meta["tvdb_id"]) == (None, None, None)
    assert found is None

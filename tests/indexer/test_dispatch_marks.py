"""What a dispatch keeps on a disk while it copies is never indexed, and a row written for it goes at once."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.conf.sandbox_guard import ROOT_MARKERS
from personalscraper.core.dispatch_marks import KEPT_DIR
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import apply_migrations
from personalscraper.dispatch.copy_hold import COPY_RECORD_PREFIX
from personalscraper.dispatch.crash_recovery import MERGE_BACKUP_NAME, dispatch_tmp_dir, replace_tmp_dirs
from personalscraper.indexer.merkle import DiskMountStatus
from personalscraper.indexer.repos import disk_repo
from personalscraper.indexer.scanner import ScanMode, scan
from personalscraper.indexer.schema import DiskRow

MIGRATIONS = Path(__file__).parents[2] / "personalscraper" / "indexer" / "migrations"
_FILM = "films/Film (2020)/Film.mkv"
_EPISODE = "series/Serie/Saison 01/S01E01.mkv"


@pytest.fixture
def disk(tmp_path: Path) -> Path:
    """A disk holding a film, an episode, and everything a dispatch writes there while it copies."""
    root = tmp_path / "Disk1"
    replaced_new, replaced_old = replace_tmp_dirs(root / "films" / "Film (2020)")
    for path in (
        root / _FILM,
        root / _EPISODE,
        *_marks(root, replaced_new, replaced_old),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(str(path.relative_to(root)).encode() * 20000)
    return root


def _marks(root: Path, replaced_new: Path, replaced_old: Path) -> tuple[Path, ...]:
    """One file in each of the places a dispatch writes beside the media, and one a correction keeps apart."""
    return (
        dispatch_tmp_dir(root / "films" / "Autre (2021)") / "Autre.mkv",
        replaced_new / "Film.mkv",
        replaced_old / "Film.mkv",
        root / f"{COPY_RECORD_PREFIX}0123abcd",
        root / "series" / "Serie" / MERGE_BACKUP_NAME / "Saison 01" / "S01E01.mkv",
        root / KEPT_DIR / "0123456789ab-Film (2020)" / "Film-trailer.mp4",
    )


def _disk(conn: sqlite3.Connection) -> DiskRow:
    """The disk, as the index holds it."""
    found = disk_repo.get_by_label(conn, "Disk1")
    assert found is not None
    return found


def _index(root: Path) -> tuple[sqlite3.Connection, DiskRow]:
    """An empty index knowing the disk."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    apply_migrations(conn, MIGRATIONS)
    row = DiskRow(
        id=0,
        uuid="u",
        label="Disk1",
        mount_path=str(root),
        last_seen_at=0,
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )
    disk_repo.insert(conn, row)
    found = _disk(conn)
    return conn, found


def _scan(conn: sqlite3.Connection, disk: DiskRow, mode: ScanMode, generation: int) -> None:
    """Scan the disk, read as mounted."""
    with (
        patch("personalscraper.indexer.scanner.guard_disk_mounted"),
        patch("personalscraper.indexer.scanner.verify_disk_mounted", return_value=DiskMountStatus.MOUNTED_AND_VERIFIED),
    ):
        scan([disk], mode, generation, conn, event_bus=EventBus(), confirm_bulk_change=True)


def _live(conn: sqlite3.Connection) -> set[str]:
    """The files the index holds as owned."""
    return {
        f"{folder}/{name}"
        for folder, name in conn.execute(
            "SELECT p.rel_path, f.filename FROM media_file f JOIN path p ON p.id = f.path_id WHERE f.deleted_at IS NULL"
        )
    }


@pytest.mark.parametrize("mode", [ScanMode.full, ScanMode.incremental, ScanMode.quick])
def test_a_scan_beside_a_copy_indexes_the_media_alone(disk: Path, mode: ScanMode) -> None:
    """Every walk passes the stages, the parked film, the copy's record and the merge's backup.

    Design: docs/reference/indexer.md#the-dispatchs-own-folders
    Contract: no walk, whatever its mode, writes a row under a name the dispatch owns.
    """
    conn, row = _index(disk)

    _scan(conn, row, mode, 1)

    assert _live(conn) == {_FILM, _EPISODE}


@pytest.mark.parametrize("mode", [ScanMode.full, ScanMode.incremental, ScanMode.quick])
def test_the_rows_an_earlier_scan_wrote_for_a_copy_go_at_the_next(disk: Path, mode: ScanMode) -> None:
    """Rows an older scan wrote for a copy leave at the first pass, and the media keep theirs.

    Design: docs/reference/indexer.md#the-dispatchs-own-folders
    Contract: the next scan retires those rows at once and those alone; no file is touched.
    """
    conn, row = _index(disk)
    with (
        patch("personalscraper.indexer.scanner._exclusions.is_dispatch_mark", return_value=False),
        patch("personalscraper.indexer.scanner.retire_dispatch_marks", return_value=0),
    ):
        _scan(conn, row, ScanMode.full, 1)
    assert len(_live(conn)) == 8

    _scan(conn, _disk(conn), mode, 2)

    assert _live(conn) == {_FILM, _EPISODE}
    assert _rows(conn) == 2, "a mark's row leaves the index outright: soft-deleted, it stood as a lost file for ever"
    assert sum(1 for one in disk.rglob("*") if one.is_file()) == 8, "no file on the disk was touched"


@pytest.mark.parametrize("marker", sorted(ROOT_MARKERS.values()))
def test_a_sandbox_s_root_marker_is_no_medium(disk: Path, marker: str) -> None:
    """It declares the disk a sandbox's: indexed, it was one file of the library no medium owns.

    Design: docs/reference/indexer.md#the-dispatchs-own-folders
    Contract: no walk writes a row for it, and one an older scan wrote goes at the next.
    """
    (disk / marker).write_text("")
    conn, row = _index(disk)
    with (
        patch("personalscraper.indexer.scanner._exclusions.EXCLUDED_NAMES", frozenset()),
        patch("personalscraper.indexer.scanner.retire_dispatch_marks", return_value=0),
    ):
        _scan(conn, row, ScanMode.full, 1)
    assert any(path.endswith(marker) for path in _live(conn))

    _scan(conn, _disk(conn), ScanMode.quick, 2)

    assert _live(conn) == {_FILM, _EPISODE}
    assert _rows(conn) == 2
    assert (disk / marker).exists()


def _rows(conn: sqlite3.Connection) -> int:
    """Every file row, live or not."""
    count: int = conn.execute("SELECT COUNT(*) FROM media_file").fetchone()[0]
    return count


def test_a_marker_soft_deleted_before_goes_with_what_hangs_on_it(disk: Path) -> None:
    """The preprod's case: soft-deleted by the former sweep, it stood as « 1 fichier marqué absent » for ever.

    Contract: its row leaves with its streams and the release no other file is of; a real file gone keeps its row.
    """
    marker = min(ROOT_MARKERS.values())
    (disk / marker).write_text("")
    conn, row = _index(disk)
    with (
        patch("personalscraper.indexer.scanner._exclusions.EXCLUDED_NAMES", frozenset()),
        patch("personalscraper.indexer.scanner.retire_dispatch_marks", return_value=0),
    ):
        _scan(conn, row, ScanMode.full, 1)
    conn.execute("UPDATE media_file SET deleted_at = 100")
    conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind) SELECT id, 0, 'video' FROM media_file WHERE filename = ?",
        (marker,),
    )
    (disk / _FILM).unlink()

    _scan(conn, _disk(conn), ScanMode.quick, 2)

    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE filename = ?", (marker,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM media_stream").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM media_file WHERE filename = 'Film.mkv'").fetchone()[0] == 1


def test_an_unmounted_disk_loses_no_row(disk: Path) -> None:
    """Nothing is taken out of the index for a disk that does not answer."""
    marker = min(ROOT_MARKERS.values())
    (disk / marker).write_text("")
    conn, row = _index(disk)
    with (
        patch("personalscraper.indexer.scanner._exclusions.EXCLUDED_NAMES", frozenset()),
        patch("personalscraper.indexer.scanner.retire_dispatch_marks", return_value=0),
    ):
        _scan(conn, row, ScanMode.full, 1)
    before = _rows(conn)

    with (
        patch("personalscraper.indexer.scanner.guard_disk_mounted"),
        patch("personalscraper.indexer.scanner.verify_disk_mounted", return_value=DiskMountStatus.UNMOUNTED),
    ):
        scan([_disk(conn)], ScanMode.quick, 2, conn, event_bus=EventBus())

    assert _rows(conn) == before == 3

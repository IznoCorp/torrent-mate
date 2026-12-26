"""An index copied into a sandbox: its disk rows are neither walked where they point nor repointed (row 815).

Matched by label, the copied rows point at the other environment's roots: the sandbox's scan walked
production's disk and never saw the medium it had just filed. An unmounted copied row could also be
pointed at the sandbox's own root by the mount restore; a full scan then found none of its files there
and retired them all.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.conf.models.disks import DiskConfig
from personalscraper.indexer import merkle
from personalscraper.indexer.commands import _bootstrap
from personalscraper.indexer.commands._bootstrap import _restore_disk_mounts, _rows_outside_sandbox
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import disk_repo

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    """A fresh indexer database."""
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    yield c
    c.close()


def _disk(conn: sqlite3.Connection, label: str, mount_path: str | None) -> int:
    """Insert one disk row."""
    cursor = conn.execute(
        "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES (?, ?, ?, ?)",
        (f"VOLUME-{label}", label, mount_path, 0 if mount_path is None else 1),
    )
    return int(cursor.lastrowid or 0)


def _live_file(conn: sqlite3.Connection, disk_id: int) -> None:
    """Index one live file on the disk."""
    path_id = conn.execute("INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Film (2031)')", (disk_id,)).lastrowid
    conn.execute(
        "INSERT INTO media_file (path_id, filename, size_bytes, mtime_ns, scan_generation, last_verified_at)"
        " VALUES (?, 'f.mkv', 1, 1, 1, 1)",
        (path_id,),
    )


def test_a_row_mounted_outside_the_sandbox_roots_is_named(conn: sqlite3.Connection) -> None:
    """The copied row pointing at another environment's disk is refused; the sandbox's own are walked."""
    own = _disk(conn, "disk_own", "/Volumes/Sandbox/tm-dev/disk1")
    below = _disk(conn, "disk_below", "/Volumes/Sandbox/tm-dev/disk2/medias")
    copied = _disk(conn, "disk_copied", "/Volumes/Disk1/medias")
    _disk(conn, "disk_unmounted", None)
    rows = [disk_repo.get_by_id(conn, row_id) for row_id in (own, below, copied)]
    roots = [Path("/Volumes/Sandbox/tm-dev/disk1"), Path("/Volumes/Sandbox/tm-dev/disk2")]

    outside = _rows_outside_sandbox([row for row in rows if row is not None], roots)

    assert [row.label for row in outside] == ["disk_copied"]


def test_a_root_sharing_only_a_name_prefix_is_outside(conn: sqlite3.Connection) -> None:
    """``…/disk1-old`` is not under ``…/disk1``: paths are compared by their parts, never as text."""
    row = disk_repo.get_by_id(conn, _disk(conn, "disk", "/Volumes/Sandbox/tm-dev/disk1-old"))
    assert row is not None

    assert _rows_outside_sandbox([row], [Path("/Volumes/Sandbox/tm-dev/disk1")]) == [row]


def _restore(conn: sqlite3.Connection, tmp_path: Path, *, sandboxed: bool) -> int:
    """Run the mount restore over one configured disk whose volume verifies."""
    listed = [DiskConfig(id="disk", path=tmp_path, categories=["movies"])]
    with (
        patch.object(_bootstrap, "is_sandboxed", return_value=sandboxed),
        patch.object(merkle, "verify_disk_mounted", return_value=merkle.DiskMountStatus.MOUNTED_AND_VERIFIED),
    ):
        return _restore_disk_mounts(conn, listed)


def test_a_sandbox_does_not_repoint_a_row_whose_files_are_elsewhere(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """The copied row keeps no mount path: no full scan can retire the files it holds."""
    disk_id = _disk(conn, "disk", None)
    _live_file(conn, disk_id)

    assert _restore(conn, tmp_path, sandboxed=True) == 0
    row = conn.execute("SELECT mount_path, is_mounted FROM disk WHERE id = ?", (disk_id,)).fetchone()
    assert tuple(row) == (None, 0)


def test_a_sandbox_restores_an_empty_row(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """A row holding no file has nothing a scan could retire: its mount comes back."""
    disk_id = _disk(conn, "disk", None)

    assert _restore(conn, tmp_path, sandboxed=True) == 1
    assert conn.execute("SELECT mount_path FROM disk WHERE id = ?", (disk_id,)).fetchone()[0] == str(tmp_path)


def test_a_sandbox_restores_its_own_row_whose_files_are_there(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """The sandbox's own disk that went away and came back holds its files under its root: its mount comes back."""
    disk_id = _disk(conn, "disk", None)
    _live_file(conn, disk_id)
    film = tmp_path / "films" / "Film (2031)"
    film.mkdir(parents=True)
    (film / "f.mkv").write_bytes(b"v")

    assert _restore(conn, tmp_path, sandboxed=True) == 1
    assert conn.execute("SELECT mount_path FROM disk WHERE id = ?", (disk_id,)).fetchone()[0] == str(tmp_path)


def test_production_still_restores_a_row_that_holds_files(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Outside a sandbox the restore is unchanged: a disk that comes back returns to the scan."""
    disk_id = _disk(conn, "disk", None)
    _live_file(conn, disk_id)

    assert _restore(conn, tmp_path, sandboxed=False) == 1
    assert conn.execute("SELECT mount_path FROM disk WHERE id = ?", (disk_id,)).fetchone()[0] == str(tmp_path)

"""A disk added to the config after the index was filled gets its row before the scan reads the rows (row 728).

The ``disk`` table was filled from the config only while empty. A disk listed later got its row from the
full scan's first pass, after the command had read the rows it hands to the walk: the first full scan
staged its media, never walked its files and said it unfinished though mounted and read.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.conf.models.disks import DiskConfig
from personalscraper.indexer.commands._bootstrap import _register_newly_listed_disks
from personalscraper.indexer.db import apply_migrations

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"
_IDENTITY = "personalscraper.indexer.merkle.bootstrap_disk_identity"
_MOUNTED = "personalscraper.core.sqlite.is_mounted"


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    """A fresh indexer database holding one disk already registered."""
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    c.execute("INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('VOLUME-OLD', 'disk_old', '/vol/old', 1)")
    yield c
    c.close()


def _disks(tmp_path: Path, *labels: str) -> list[DiskConfig]:
    """One configured disk per label, its folder made."""
    listed = []
    for label in labels:
        root = tmp_path / label / "medias"
        root.mkdir(parents=True)
        listed.append(DiskConfig(id=label, path=root, categories=["movies"]))
    return listed


def _rows(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """The ``(label, uuid)`` of every disk row, by label."""
    return [(row[0], row[1]) for row in conn.execute("SELECT label, uuid FROM disk ORDER BY label")]


def test_a_newly_listed_mounted_disk_gets_its_row_under_its_volume_identity(
    tmp_path: Path, conn: sqlite3.Connection
) -> None:
    """The disk the config lists and the table does not is registered with its volume's identity."""
    disks = _disks(tmp_path, "disk_old", "disk_new")

    with patch(_MOUNTED, return_value=True), patch(_IDENTITY, return_value="VOLUME-NEW") as identity:
        registered = _register_newly_listed_disks(conn, disks)

    assert registered == 1
    assert _rows(conn) == [("disk_new", "VOLUME-NEW"), ("disk_old", "VOLUME-OLD")]
    # The disk already registered is not asked its identity again.
    assert identity.call_count == 1


def test_a_newly_listed_disk_whose_volume_is_absent_gets_no_row(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """An unmounted disk's path resolves to the system disk: its identity is never written under the disk's name."""
    disks = _disks(tmp_path, "disk_old", "disk_new")

    with patch(_MOUNTED, return_value=False), patch(_IDENTITY, return_value="SYSTEM-DISK") as identity:
        registered = _register_newly_listed_disks(conn, disks)

    assert registered == 0
    assert _rows(conn) == [("disk_old", "VOLUME-OLD")]
    identity.assert_not_called()


def test_the_scan_command_registers_them_before_it_reads_the_rows() -> None:
    """The command calls the registration between the mount restore and the read of the ``disk`` table."""
    source = (Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "commands" / "scan.py").read_text()

    registered = source.index("indexer_cli._register_newly_listed_disks(conn, cfg.disks)")
    read = source.index('"SELECT id, uuid, label, mount_path, last_seen_at, merkle_root, "')

    assert registered < read

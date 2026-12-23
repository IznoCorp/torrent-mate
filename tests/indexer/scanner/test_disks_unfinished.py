"""A full scan says which of the disks listed in the config it did not finish (row 703, delta 2).

``stats_json.disks_skipped`` counts Merkle short-circuits, never skipped disks: a full scan always writes
0 there. The ownership rule needs the disks the scan was to read and did not finish, so a clean full scan
persists ``disks_unfinished``, a list of ``{"id", "label"}``. Every test runs the real ``scan()`` in full
mode over tmp disks and reads the row it wrote.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.breaker import DiskCircuitBreaker
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.merkle import DiskMismatchError, DiskUnmountedError
from personalscraper.indexer.repos import disk_repo
from personalscraper.indexer.scanner import ScanMode, scan
from personalscraper.indexer.schema import DiskRow
from tests.fixtures.config import CANONICAL_STAGING_DIRS

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "personalscraper" / "indexer" / "migrations"
_GUARD_PATCH = "personalscraper.indexer.scanner.guard_disk_mounted"


def _config(tmp_path: Path, *labels: str) -> Config:
    """A config listing one empty tmp disk per label."""
    disks = []
    for label in labels:
        root = tmp_path / label / "medias"
        root.mkdir(parents=True)
        disks.append(DiskConfig(id=label, path=root, categories=["movies"]))
    return Config(
        paths=PathConfig(
            torrent_complete_dir=tmp_path / "torrents", staging_dir=tmp_path / "staging", data_dir=tmp_path / ".data"
        ),
        disks=disks,
        categories={"movies": CategoryConfig(folder_name="films")},
        staging_dirs=CANONICAL_STAGING_DIRS,
    )


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    """A fresh indexer database."""
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    yield c
    c.close()


def _disk(conn: sqlite3.Connection, cfg: Config, label: str, *, mount_path: str | None = "") -> DiskRow:
    """Register the disk of *label* (mounted at its configured path unless *mount_path* says otherwise)."""
    configured = next(d for d in cfg.disks if d.id == label)
    path = str(configured.path) if mount_path == "" else mount_path
    row = DiskRow(
        id=0,
        uuid=f"uuid-{label}",
        label=label,
        mount_path=path,
        last_seen_at=int(time.time()),
        merkle_root=None,
        is_mounted=0 if path is None else 1,
        unreachable_strikes=0,
    )
    row_id = disk_repo.insert(conn, row)
    return replace(row, id=row_id)


def _full_scan(
    conn: sqlite3.Connection,
    cfg: Config,
    disks: list[DiskRow],
    *,
    guard: Callable[[DiskRow], None] | None = None,
    breaker: DiskCircuitBreaker | None = None,
    disk_filter: str | None = None,
) -> dict[str, object]:
    """Run a real full scan and return the ``stats_json`` it wrote."""
    with patch(_GUARD_PATCH, side_effect=guard):
        result = scan(
            disks,
            mode=ScanMode.full,
            generation=1,
            conn=conn,
            config=cfg,
            event_bus=EventBus(),
            disk_filter=disk_filter,
            disk_breaker=breaker or DiskCircuitBreaker(event_bus=EventBus()),
            max_workers=1,
        )
    assert result.status == "ok"
    raw = conn.execute("SELECT stats_json FROM scan_run WHERE id = ?", (result.scan_run_id,)).fetchone()[0]
    return json.loads(raw)  # type: ignore[no-any-return]


def _unmounted(label: str) -> Callable[[DiskRow], None]:
    """A guard under which the disk of *label* is not mounted and every other one is."""

    def guard(disk: DiskRow) -> None:
        if disk.label == label:
            raise DiskUnmountedError(disk.uuid)

    return guard


def test_a_full_scan_over_disks_that_all_finished_lists_none(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """Both disks read to their end: the list is there and empty (never absent, never a count)."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    disks = [_disk(conn, cfg, "disk_a"), _disk(conn, cfg, "disk_b")]

    stats = _full_scan(conn, cfg, disks)

    assert stats["disks_unfinished"] == []


def test_an_unmounted_disk_is_listed_with_its_id_and_label(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """The reproduction of finding 7: one of two disks unmounted, the scan still ``ok`` and still says which."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    disk_a, disk_b = _disk(conn, cfg, "disk_a"), _disk(conn, cfg, "disk_b")

    stats = _full_scan(conn, cfg, [disk_a, disk_b], guard=_unmounted("disk_b"))

    assert stats["disks_unfinished"] == [{"id": disk_b.id, "label": "disk_b"}]


def test_a_disk_with_no_mount_path_is_listed(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """Early return ``no mount_path`` (``_scan_one_disk``): the disk row says it is unmounted."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    disk_a = _disk(conn, cfg, "disk_a")
    disk_b = _disk(conn, cfg, "disk_b", mount_path=None)

    stats = _full_scan(conn, cfg, [disk_a, disk_b])

    assert stats["disks_unfinished"] == [{"id": disk_b.id, "label": "disk_b"}]


def test_a_disk_behind_an_open_breaker_is_listed(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """Early return ``circuit_open_skip``: the disk failed three times in a row and is not read."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    disk_a, disk_b = _disk(conn, cfg, "disk_a"), _disk(conn, cfg, "disk_b")
    breaker = DiskCircuitBreaker(event_bus=EventBus())
    for _ in range(breaker.failure_threshold):
        breaker.record_failure(disk_b.uuid)
    assert breaker.is_open(disk_b.uuid)

    stats = _full_scan(conn, cfg, [disk_a, disk_b], breaker=breaker)

    assert stats["disks_unfinished"] == [{"id": disk_b.id, "label": "disk_b"}]


def test_a_disk_whose_sentinel_does_not_match_is_listed(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """Early return on ``DiskMismatchError``: another volume is mounted where the disk should be."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    disk_a, disk_b = _disk(conn, cfg, "disk_a"), _disk(conn, cfg, "disk_b")

    def guard(disk: DiskRow) -> None:
        if disk.label == "disk_b":
            raise DiskMismatchError(disk.uuid, expected=disk.uuid, found="someone-else")

    stats = _full_scan(conn, cfg, [disk_a, disk_b], guard=guard)

    assert stats["disks_unfinished"] == [{"id": disk_b.id, "label": "disk_b"}]


def test_a_listed_disk_with_no_row_in_the_index_is_listed(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """A disk unmounted when the table was first filled has no row: the config still lists it, so it is unfinished."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    disk_a = _disk(conn, cfg, "disk_a")

    stats = _full_scan(conn, cfg, [disk_a])

    assert stats["disks_unfinished"] == [{"id": None, "label": "disk_b"}]


def test_a_disk_no_longer_listed_in_the_config_never_counts(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """The operator's remedy for a disk gone for good: take it out of the config, its stale row blinds nothing."""
    cfg = _config(tmp_path, "disk_a")
    disk_a = _disk(conn, cfg, "disk_a")
    gone = _disk(conn, _config(tmp_path / "old", "disk_gone"), "disk_gone")

    stats = _full_scan(conn, cfg, [disk_a, gone], guard=_unmounted("disk_gone"))

    assert stats["disks_unfinished"] == []


def test_a_one_disk_run_does_not_list_the_disks_it_was_not_asked_for(tmp_path: Path, conn: sqlite3.Connection) -> None:
    """``--disk disk_a`` holds the row of disk_b out of its list: it is not « unfinished », it was not requested."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    disk_a = _disk(conn, cfg, "disk_a")
    _disk(conn, cfg, "disk_b")

    stats = _full_scan(conn, cfg, [disk_a], disk_filter="disk_a")

    assert stats["disks_unfinished"] == []

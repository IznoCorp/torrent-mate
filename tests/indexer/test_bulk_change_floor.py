"""A handful of changed files is no bulk change, whatever share of a small disk it is (row 804).

On a disk holding few indexed files, the one replacement a dispatch makes changed more than half of the
sample: the next walk froze (``DiskBulkChangeDetected``, exit 3) until ``--confirm-bulk-change``. The freeze
now also needs an absolute count of differing files, unless every sampled file differs.
"""

from __future__ import annotations

import sqlite3
from unittest.mock import patch

import pytest

from personalscraper.indexer.merkle import DiskBulkChangeDetected, FileFingerprint
from personalscraper.indexer.scanner import _merkle_gate
from personalscraper.indexer.scanner._merkle_gate import BULK_CHANGE_FLOOR, guard_bulk_change
from personalscraper.indexer.schema import DiskRow

_DISK = DiskRow(
    id=1,
    uuid="VOLUME",
    label="disk",
    mount_path="/vol/disk",
    last_seen_at=0,
    merkle_root="stored-root",
    is_mounted=1,
    unreachable_strikes=0,
)


def _stored(count: int) -> list[FileFingerprint]:
    """The fingerprints the index holds of *count* files."""
    return [FileFingerprint(path_id=index, size=100, mtime_ns=1, oshash=f"{index:016x}") for index in range(count)]


def _guard(stored: list[FileFingerprint], changed: int) -> None:
    """Run the guard over a disk where the first *changed* files have another size."""
    fresh = [
        FileFingerprint(fp.path_id, 999 if index < changed else fp.size, fp.mtime_ns, fp.oshash)
        for index, fp in enumerate(stored)
    ]
    with patch.object(_merkle_gate, "_sample_fresh_fingerprints", return_value=fresh):
        guard_bulk_change(
            sqlite3.connect(":memory:"),
            _DISK,
            "/vol/disk",
            stored,
            confirm_bulk_change=False,
            merkle_delta_freeze_threshold=0.5,
        )


def test_one_replacement_on_a_disk_of_few_files_does_not_freeze_the_walk() -> None:
    """Two of three files changed is two thirds of the sample and two files: the walk goes on."""
    _guard(_stored(3), changed=2)


def test_most_files_of_a_small_disk_changed_under_the_floor_do_not_freeze() -> None:
    """All but one file of a small disk changed, under the floor: no freeze."""
    _guard(_stored(BULK_CHANGE_FLOOR), changed=BULK_CHANGE_FLOOR - 1)


def test_every_sampled_file_differing_freezes_however_few() -> None:
    """Every file of the sample differs: another disk stands under the path, and the walk is frozen."""
    with pytest.raises(DiskBulkChangeDetected):
        _guard(_stored(2), changed=2)


def test_a_bulk_change_still_freezes_the_walk() -> None:
    """The floor reached and more than the share allowed: the walk is frozen, as before."""
    with pytest.raises(DiskBulkChangeDetected):
        _guard(_stored(BULK_CHANGE_FLOOR * 2 - 2), changed=BULK_CHANGE_FLOOR)


def test_many_changed_files_under_the_share_do_not_freeze() -> None:
    """The floor reached on a large disk, under the share allowed: organic drift, no freeze."""
    _guard(_stored(BULK_CHANGE_FLOOR * 10), changed=BULK_CHANGE_FLOOR)

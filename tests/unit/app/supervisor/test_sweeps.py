"""Unit tests for the sweep records the run follower reads (K4b P8, DESIGN O-7 A).

Each sweep writes ``<data_dir>/sweeps/<uid>.json`` and prunes the records older than
``SWEEP_RECORD_TTL_S``: the bound that keeps one file per run asked from piling up for ever.
"""

from __future__ import annotations

import os
from pathlib import Path

from personalscraper.app.supervisor.sweeps import SWEEP_RECORD_TTL_S, read_sweep, record_sweep, sweeps_dir_for

#: The epoch of the second sweep, the one whose prune is judged.
_NOW = 1_000_000.0


def _age(data_dir: Path, uid: str, mtime: float) -> None:
    """Date a record's file as written at *mtime*.

    Args:
        data_dir: The data directory.
        uid: The record's request uid.
        mtime: The epoch its file is dated.
    """
    os.utime(sweeps_dir_for(data_dir) / f"{uid}.json", (mtime, mtime))


def test_a_sweep_prunes_the_records_older_than_a_day_and_keeps_the_younger(tmp_path: Path) -> None:
    """A record past the TTL is gone at the next sweep; one inside it, and the new one, are kept."""
    record_sweep(tmp_path, ["old"], ["tunnel-a"], now=_NOW)
    record_sweep(tmp_path, ["young"], ["tunnel-b"], now=_NOW)
    _age(tmp_path, "old", _NOW - SWEEP_RECORD_TTL_S - 1)
    _age(tmp_path, "young", _NOW - SWEEP_RECORD_TTL_S + 60)

    record_sweep(tmp_path, ["new"], [], now=_NOW)

    assert read_sweep(tmp_path, "old") is None
    assert not (sweeps_dir_for(tmp_path) / "old.json").exists()
    assert read_sweep(tmp_path, "young") == ["tunnel-b"]
    assert read_sweep(tmp_path, "new") == []

"""The one authority on the free space of each disk: what is free, and what of it is already promised."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections import namedtuple
from dataclasses import dataclass
from pathlib import Path

import pytest

from personalscraper.core import disk_space

_Usage = namedtuple("_Usage", "total used free")
_GIB = 1024**3


@dataclass
class _Download:
    """A torrent as far as room is concerned."""

    size_bytes: int
    progress: float
    download_path: str = ""
    save_path: str = ""


@pytest.fixture
def disks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Two invented disks with 100 GiB free each, told apart by their folder."""
    first, second = tmp_path / "disk_a", tmp_path / "disk_b"
    first.mkdir()
    second.mkdir()
    monkeypatch.setattr(shutil, "disk_usage", lambda path: _Usage(500 * _GIB, 400 * _GIB, 100 * _GIB))
    monkeypatch.setattr(disk_space, "_device", lambda path: 2 if Path(path).is_relative_to(second) else 1)
    return first, second


def test_nothing_promised_leaves_the_disk_as_it_says(disks: tuple[Path, Path]) -> None:
    """With nothing under way, both readings are the disk's own."""
    first, _ = disks
    assert disk_space.free_for_filing(first) == 100 * _GIB
    assert disk_space.free_for_module(first) == 100 * _GIB


def test_a_filing_under_way_holds_its_room_on_its_disk_alone(disks: tuple[Path, Path]) -> None:
    """A filing's room is taken from its disk, and given back when it ends.

    Design: docs/reference/storage.md#free-space-one-authority
    Contract: a filing under way holds its room on its own disk until it ends.
    """
    first, second = disks
    with disk_space.filing_promise(first, 30 * _GIB, landing=()):
        assert disk_space.free_for_filing(first) == 70 * _GIB
        assert disk_space.free_for_module(first) == 70 * _GIB
        assert disk_space.free_for_filing(second) == 100 * _GIB
    assert disk_space.free_for_filing(first) == 100 * _GIB


def test_what_is_already_written_is_not_counted_twice(disks: tuple[Path, Path]) -> None:
    """Written bytes are no longer free: they are no longer promised."""
    first, _ = disks
    stage = first / "stage"
    stage.mkdir()
    with disk_space.filing_promise(first, 1000, landing=(stage, first / "absent")):
        (stage / "half").write_bytes(b"x" * 400)
        assert disk_space.promised_by_filings(first) == 600
        (stage / "rest").write_bytes(b"x" * 900)
        assert disk_space.promised_by_filings(first) == 0


def test_a_promise_ends_when_its_work_raises(disks: tuple[Path, Path]) -> None:
    """A failed copy reserves nothing."""
    first, _ = disks
    with pytest.raises(RuntimeError), disk_space.filing_promise(first, _GIB, landing=()):
        raise RuntimeError("the copy failed")
    assert disk_space.promised_by_filings(first) == 0


def test_a_run_that_dies_reserves_nothing(tmp_path: Path) -> None:
    """A process killed with a promise held reserves nothing.

    Design: docs/reference/storage.md#free-space-one-authority
    Contract: a run that dies reserves nothing.
    """
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from personalscraper.core import disk_space\n"
        "disk_space.promises_dir = lambda: Path(sys.argv[1])\n"
        "held = disk_space.filing_promise(Path(sys.argv[2]), 10**9, landing=())\n"
        "held.__enter__()\n"
        "print(disk_space.promised_by_filings(Path(sys.argv[2])), flush=True)\n"
        "os._exit(9)\n"
    )
    said = subprocess.run(
        [sys.executable, "-c", script, str(disk_space.promises_dir()), str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (said.returncode, said.stdout.strip()) == (9, str(10**9))
    assert disk_space.promised_by_filings(tmp_path) == 0


def test_downloads_under_way_are_held_from_modules_not_from_a_filing(disks: tuple[Path, Path]) -> None:
    """A module waits behind the downloads of its disk; a filing does not.

    Design: docs/reference/storage.md#free-space-one-authority
    Contract: a filing goes before every download and module.
    """
    first, second = disks
    downloads = [
        _Download(10 * _GIB, 0.4, download_path=str(first / "incomplete")),
        _Download(8 * _GIB, 0.5, save_path=str(second / "complete")),
        _Download(6 * _GIB, 0.5),
        _Download(4 * _GIB, 1.0, save_path=str(first)),
    ]
    (first / "incomplete").mkdir()
    (second / "complete").mkdir()
    # 6 of the first, nothing of the other disk's, 3 of the one whose folder is not said.
    assert disk_space.free_for_module(first, downloads) == 91 * _GIB
    assert disk_space.free_for_filing(first) == 100 * _GIB


def test_an_unreadable_disk_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreadable disk is no number.

    Design: docs/reference/storage.md#free-space-one-authority
    Contract: an unreadable disk is unknown, never zero nor endless.
    """

    def _fail(path: object) -> None:
        """Refuse the read."""
        raise PermissionError("unreadable")

    monkeypatch.setattr(shutil, "disk_usage", _fail)
    assert disk_space.free_bytes(tmp_path) is None
    with pytest.raises(OSError):
        disk_space.free_for_filing(tmp_path)
    with pytest.raises(OSError):
        disk_space.free_for_module(tmp_path)


def test_unreadable_promises_hold_a_module_and_never_a_filing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A filing goes first, even with the promises unreadable."""
    unlistable = tmp_path / "a_file"
    unlistable.write_text("not a folder")
    monkeypatch.setattr(disk_space, "promises_dir", lambda: unlistable)
    assert disk_space.promised_by_filings(tmp_path) is None
    assert disk_space.free_for_filing(tmp_path) > 0
    with pytest.raises(OSError):
        disk_space.free_for_module(tmp_path)

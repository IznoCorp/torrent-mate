"""A real copy into the staging promises its room for as long as it writes; a clone promises none."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from personalscraper.core import disk_space
from personalscraper.ingest import ingest


@pytest.mark.parametrize("clones", [False, True], ids=["copy", "clone"])
def test_a_copy_promises_what_it_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clones: bool) -> None:
    """The room is held while the bytes are written and given back after."""
    source = tmp_path / "downloaded" / "Invented Lantern"
    source.mkdir(parents=True)
    (source / "video.mkv").write_bytes(b"x" * 500)
    dest = tmp_path / "staging" / "Invented Lantern"
    dest.parent.mkdir()
    real_copy = shutil.copy2
    during: list[int | None] = []

    def _copy(src: str, dst: str) -> str:
        during.append(disk_space.promised_by_filings(dest.parent))
        return str(real_copy(src, dst))

    monkeypatch.setattr(ingest, "_clones_in_place", lambda source, dest_dir: clones)
    # The copy function the transfer picks is the one watched.
    if clones:
        monkeypatch.setattr(ingest, "_clone_or_copy", _copy)
    else:
        monkeypatch.setattr(shutil, "copy2", _copy)

    assert ingest.copy_verified(source, dest, clone=True)
    assert during == [0 if clones else 500]
    assert disk_space.promised_by_filings(dest.parent) == 0

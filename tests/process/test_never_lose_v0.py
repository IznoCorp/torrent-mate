"""The clean and cleanup steps never remove media on a name, an unread listing or a refused move (v0 hotfix wave 2).

Row 660 (N-2 a medium named « Sample » or « Proof » stripped as a preview folder, N-7 a full-size video named
like a sample unlinked, a ``Sample/`` folder removed on its name alone, a cleanup that unlinks entries it never
listed, a merge that deletes the target's item before the source's item has moved in). Real ``tmp_path`` trees.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import pytest

from personalscraper.process import cleanup as cleanup_mod
from personalscraper.process.cleanup import cleanup_empty_dirs
from personalscraper.process.extract import strip_sample_artifacts
from personalscraper.scraper.rename_service import _merge_dirs

#: A size above the sample-clip ceiling (100 MB), written sparse so the test costs no disk.
_FULL_SIZE = 150 * 1024 * 1024


def _sparse(path: Path, size: int) -> Path:
    """Create *path* as a sparse file of *size* bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.truncate(size)
    return path


def test_medium_named_sample_is_not_stripped(tmp_path: Path) -> None:
    """N-2: a film folder named « Sample » directly under the category is a medium, never a preview folder."""
    film = tmp_path / "Sample"
    (film).mkdir()
    (film / "Sample.nfo").write_text("<movie/>")

    strip_sample_artifacts(tmp_path, dry_run=False)

    assert film.is_dir()
    assert (film / "Sample.nfo").exists()


def test_full_size_video_named_like_a_sample_is_kept(tmp_path: Path) -> None:
    """N-7: an episode whose title ends in « sample » but weighs a full video is never unlinked on its name."""
    episode = _sparse(tmp_path / "Show (2025)" / "Show.S02E03.The.sample.mkv", _FULL_SIZE)

    strip_sample_artifacts(tmp_path, dry_run=False)

    assert episode.exists()


def test_sample_folder_holding_a_full_size_video_is_kept(tmp_path: Path) -> None:
    """A ``Sample/`` folder that holds a full-size video stays: a name is no proof of a preview."""
    video = _sparse(tmp_path / "Film (2025)" / "Sample" / "Film.2025.mkv", _FULL_SIZE)

    strip_sample_artifacts(tmp_path, dry_run=False)

    assert video.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists a folder whatever its mode")
def test_sample_folder_that_cannot_be_listed_is_kept(tmp_path: Path) -> None:
    """A ``Sample/`` folder whose content cannot be listed stays: what cannot be read is not judged a preview."""
    sample = tmp_path / "Film (2025)" / "Sample"
    hidden = sample / "inner"
    hidden.mkdir(parents=True)
    (hidden / "Film.2025.mkv").write_bytes(b"\x00")
    hidden.chmod(0)
    try:
        strip_sample_artifacts(tmp_path, dry_run=False)
        assert sample.is_dir()
    finally:
        hidden.chmod(0o755)


def test_sample_folder_with_a_readable_file_and_an_unlisted_folder_keeps_both(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The full-video guard is the one thing between a readable file and its removal (row 776).

    ``Sample/`` holds a readable file and a subfolder that cannot be listed. Without the guard, ``rmtree``
    removes the readable file before it fails on the subfolder. With it, nothing is removed and the folder is
    said by name.
    """
    sample = tmp_path / "Film (2025)" / "Sample"
    readable = sample / "Film.2025.sample.nfo"
    hidden = sample / "inner"
    hidden.mkdir(parents=True)
    readable.write_bytes(b"readable")
    (hidden / "Film.2025.mkv").write_bytes(b"\x00")
    hidden.chmod(0)
    try:
        with caplog.at_level(logging.INFO):
            strip_sample_artifacts(tmp_path, dry_run=False)
        assert readable.read_bytes() == b"readable"
    finally:
        hidden.chmod(0o755)
    events = [r.msg for r in caplog.records if isinstance(r.msg, dict)]
    kept = [e for e in events if e.get("event") == "process_sample_dir_kept"]
    assert [k["path"] for k in kept] == [str(Path("Film (2025)") / "Sample")]


def test_cleanup_unlinks_only_what_it_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file that lands in a folder after it was judged empty is never unlinked by the removal."""
    category = tmp_path / "001-MOVIES"
    leftover = category / "Film (2025)"
    leftover.mkdir(parents=True)
    (leftover / ".DS_Store").write_bytes(b"junk")
    judge = cleanup_mod._is_effectively_empty

    def _judge_then_a_file_lands(directory: Path) -> bool:
        verdict = judge(directory)
        if directory == leftover:
            (directory / "Film.mkv").write_bytes(b"arrived late")
        return verdict

    monkeypatch.setattr(cleanup_mod, "_is_effectively_empty", _judge_then_a_file_lands)

    cleanup_empty_dirs(category)

    assert (leftover / "Film.mkv").read_bytes() == b"arrived late"


def test_merge_keeps_the_target_item_when_the_move_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A merge whose move of the source's item fails leaves the target's item whole: nothing is deleted first."""
    source = tmp_path / "Film.2025.MULTI"
    target = tmp_path / "Film (2025)"
    source.mkdir()
    target.mkdir()
    (source / "Film.mkv").write_bytes(b"new")
    (target / "Film.mkv").write_bytes(b"old, the only copy")

    def _refused(src: str, dst: str) -> str:
        raise OSError("no space left on device")

    monkeypatch.setattr(shutil, "move", _refused)

    moved, failed = _merge_dirs(source, target)

    assert (moved, failed) == (0, 1)
    assert (target / "Film.mkv").read_bytes() == b"old, the only copy"
    assert (source / "Film.mkv").read_bytes() == b"new"

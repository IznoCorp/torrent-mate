"""A merge landing is said, never removed, by any v0 step that deletes where one can sit (wave 3, correction 1).

``_merge_dirs`` moves a replacing item beside what it replaces under a ``.merging-`` name, then renames it into
place. An interrupted merge leaves that landing, which may hold the only copy. Each test below puts a landing
where one cleanup deletes and shows it survives. On the round-1 head every one of them was removed.

Ported from production (619144473, torrent-mate#1434) under the same names; the bodies differ only where
develop's signatures do (a destructive journal, the staging root, the reasons of a result).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.dispatch import _movie
from personalscraper.enforce.structure_validator import _validate_movie
from personalscraper.naming_patterns import is_merge_landing, merge_landings_in
from personalscraper.process.extract import strip_sample_artifacts
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs
from tests._destruction_journal import RecordingJournal


def _write(path: Path, data: bytes = b"landing") -> Path:
    """Create *path* with its parents and *data*."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_a_landing_is_read_as_one_at_any_depth() -> None:
    """The predicate reads a landing name and any path inside a landing folder, nothing else."""
    assert is_merge_landing(Path("/staging/Film (2025)/.merging-Film.mkv"))
    assert is_merge_landing(Path("/staging/Show (2024)/.merging-Extras/sub.srt"))
    assert not is_merge_landing(Path("/staging/Film (2025)/Film.mkv"))
    assert not is_merge_landing(Path("/staging/Film (2025)/merging-Film.mkv"))


def test_the_extra_nfo_removal_keeps_a_landing(tmp_path: Path) -> None:
    """Enforce: a ``.merging-`` NFO with no id is no residual sheet, it stays and is said."""
    movie = tmp_path / "Film (2025)"
    _write(movie / "Film.nfo", b"<movie/>")
    landing = _write(movie / ".merging-Film.nfo", b"<movie><title>Film</title></movie>")

    result = _validate_movie(movie, dry_run=False)

    assert landing.exists()
    assert f"Merge landing kept, to check by hand: {landing}" in result.warnings
    assert [r.code for r in result.reasons] == [StepReasonCode.ENFORCE_MERGE_LANDING_KEPT]


def test_the_duplicate_artwork_removal_keeps_a_landing(tmp_path: Path) -> None:
    """Enforce: a ``.merging-`` poster is no duplicate of the canonical poster, it stays and is said."""
    movie = tmp_path / "Film (2025)"
    _write(movie / "Film-poster.jpg", b"canonical")
    landing = _write(movie / ".merging-Film-poster.jpg")

    result = _validate_movie(movie, dry_run=False)

    assert landing.exists()
    assert f"Merge landing kept, to check by hand: {landing}" in result.warnings
    assert [r.code for r in result.reasons] == [StepReasonCode.ENFORCE_MERGE_LANDING_KEPT]


def test_the_release_dir_cleanup_keeps_a_folder_holding_a_landing(tmp_path: Path) -> None:
    """A leftover release folder holding a landing (no real video) stays whole."""
    show = tmp_path / "Show (2020)"
    landing = _write(show / "Release.Dir" / ".merging-Show.S01E01.nfo")

    removed = _cleanup_empty_release_dirs(show, staging_dir=None, journal=RecordingJournal())

    assert removed == 0
    assert landing.exists()


def test_the_loose_sample_strip_keeps_a_landing(tmp_path: Path) -> None:
    """Process: a ``.merging-`` file with a sample's name and size is never stripped as a sample."""
    landing = _write(tmp_path / "Film (2025)" / ".merging-Film-sample.mkv")

    strip_sample_artifacts(tmp_path, dry_run=False, journal=RecordingJournal())

    assert landing.exists()


def test_the_sample_dir_strip_keeps_a_folder_holding_a_landing(tmp_path: Path) -> None:
    """Process: a ``Sample/`` folder holding a landing is never removed with it."""
    landing = _write(tmp_path / "Film (2025)" / "Sample" / ".merging-Film.mkv")

    strip_sample_artifacts(tmp_path, dry_run=False, journal=RecordingJournal())

    assert landing.exists()


def test_the_sample_dir_strip_keeps_a_sample_dir_inside_a_landing(tmp_path: Path) -> None:
    """Process: a ``Sample/`` lying INSIDE a landing folder is part of that landing, never removed with its clip.

    ``merge_landings_in`` reads below ``Sample/`` only: the parent landing is seen by ``is_merge_landing`` on the
    folder itself (review c1 of torrent-mate#1475, finding 2).
    """
    clip = _write(tmp_path / "Film (2025)" / ".merging-Film (2025)" / "Sample" / "Film-sample.mkv")

    strip_sample_artifacts(tmp_path, dry_run=False, journal=RecordingJournal())

    assert clip.read_bytes() == b"landing"


def test_the_dispatch_replace_refuses_a_disk_folder_holding_a_landing(tmp_path: Path) -> None:
    """Dispatch: a movie replace never removes a disk folder holding a landing, whatever the identity says."""
    staged = _write(tmp_path / "staging" / "Film (2025)" / "Film.mkv", b"new").parent
    target = tmp_path / "disk" / "Film (2025)"
    _write(target / "Film.mkv", b"old")
    _write(target / ".merging-Film.mkv")

    with patch.object(_movie, "replace_identity_conflict", return_value=None):
        reason = _movie._replace_guard(staged, target)

    assert reason == f"Not replaced: {target} holds a merge landing, to check by hand: {target / '.merging-Film.mkv'}"


@pytest.mark.parametrize("locked", ["top", "below"])
def test_a_folder_that_cannot_be_listed_reads_as_holding_a_landing(tmp_path: Path, locked: str) -> None:
    """A real folder at ``chmod 000``, the top one or one below, answers ``None``: never « nothing found ».

    On c36a9d0 ``rglob`` skipped the locked folder in silence and answered ``[]``, which let a replace go over a
    landing it could not see (correction 2, finding A).
    """
    film = tmp_path / "Film (2025)"
    _write(film / "video.mkv", b"video")
    _write(film / "sub" / ".merging-video.mkv")
    lock = film if locked == "top" else film / "sub"
    lock.chmod(0)
    try:
        assert merge_landings_in(film) is None
    finally:
        lock.chmod(0o755)


def test_the_dispatch_replace_refuses_a_disk_folder_with_a_folder_it_cannot_list(tmp_path: Path) -> None:
    """Dispatch: a landing behind an unlistable subfolder blocks the replace like a seen one."""
    staged = _write(tmp_path / "staging" / "Film (2025)" / "Film.mkv", b"new").parent
    target = tmp_path / "disk" / "Film (2025)"
    _write(target / "Film.mkv", b"old")
    _write(target / "sub" / ".merging-Film.mkv")
    (target / "sub").chmod(0)
    try:
        with patch.object(_movie, "replace_identity_conflict", return_value=None):
            reason = _movie._replace_guard(staged, target)
    finally:
        (target / "sub").chmod(0o755)

    assert reason == f"Not replaced: {target} cannot be listed, what it holds is unknown"


def test_the_release_dir_cleanup_keeps_a_folder_it_cannot_list_whole(tmp_path: Path) -> None:
    """A release folder with a readable file and an unlistable subfolder stays whole (correction 2).

    On c36a9d0 ``rglob`` skipped the subfolder, read no video and no landing, and ``rmtree`` removed the readable
    file before it failed on the subfolder.
    """
    show = tmp_path / "Show (2020)"
    readable = _write(show / "Release.Dir" / "Show.S01E01.srt", b"subtitles")
    locked = show / "Release.Dir" / "inner"
    _write(locked / ".merging-Show.S01E01.mkv")
    locked.chmod(0)
    try:
        removed = _cleanup_empty_release_dirs(show, staging_dir=None, journal=RecordingJournal())
    finally:
        locked.chmod(0o755)

    assert removed == 0
    assert readable.read_bytes() == b"subtitles"


def test_the_sample_dir_strip_keeps_a_landing_behind_a_folder_it_cannot_list(tmp_path: Path) -> None:
    """Process: a ``Sample/`` holding a readable file and a landing behind an unlistable folder stays whole."""
    sample = tmp_path / "Film (2025)" / "Sample"
    readable = _write(sample / "Film.sample.nfo", b"readable")
    locked = sample / "inner"
    _write(locked / ".merging-Film.mkv")
    locked.chmod(0)
    try:
        strip_sample_artifacts(tmp_path, dry_run=False, journal=RecordingJournal())
    finally:
        locked.chmod(0o755)

    assert readable.read_bytes() == b"readable"
    assert (locked / ".merging-Film.mkv").read_bytes() == b"landing"

"""The clean step asks its journal before destroying, and strips a ``Sample/`` directory only if it holds a clip.

Every tree is real, under ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path

from personalscraper.process.cleanup import cleanup_empty_dirs
from personalscraper.process.extract import strip_sample_artifacts
from personalscraper.reports.reasons import StepReasonCode
from tests._destruction_journal import RecordingJournal

_FULL_SIZE = 200 * 1024 * 1024


def _full_size_video(path: Path) -> None:
    """Write a sparse video well above the clip size: the size counts, not the bytes.

    Args:
        path: The video to create; its folder is created too.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.truncate(_FULL_SIZE)


def test_a_journal_that_does_not_answer_lets_no_destroying_act_start(tmp_path: Path) -> None:
    """R-5: with the journal unreachable the sample clip and the empty directory stay, and nothing is recorded."""
    movies = tmp_path / "001-MOVIES"
    clip = movies / "Movie (2020)" / "movie-sample.mkv"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"clip")
    empty = movies / "Empty"
    empty.mkdir()
    journal = RecordingJournal(reachable=False)

    stripped = strip_sample_artifacts(movies, journal=journal)
    cleaned = cleanup_empty_dirs(movies, journal=journal)

    assert clip.is_file()
    assert empty.is_dir()
    assert journal.rows == []
    assert stripped.error_count == 1
    assert cleaned.error_count == 1


def test_a_sample_directory_holding_a_full_size_video_stays_with_a_reason(tmp_path: Path) -> None:
    """N-7: ``Sample/`` is removed only when every video in it is under the clip size; else it stays, told."""
    movies = tmp_path / "001-MOVIES"
    real = movies / "Movie (2020)" / "Sample" / "Movie.2020.1080p.mkv"
    _full_size_video(real)
    small = movies / "Other (2021)" / "Sample" / "other-sample.mkv"
    small.parent.mkdir(parents=True)
    small.write_bytes(b"clip")

    report = strip_sample_artifacts(movies, journal=RecordingJournal())

    assert real.is_file()
    assert not small.parent.exists()
    kept = [r for r in report.reasons if r.code is StepReasonCode.CLEAN_SAMPLE_DIR_KEPT]
    assert [r.params["path"] for r in kept] == [real.parent.relative_to(tmp_path).as_posix()]


def test_a_sample_directory_holding_a_folder_that_cannot_be_listed_stays_with_a_reason(tmp_path: Path) -> None:
    """A listing that fails is no proof of a clip: ``Sample/`` with an unlistable subfolder stays, told.

    ``rglob`` skips a folder it cannot list without an error, so a full video behind it read as absent.
    """
    movies = tmp_path / "001-MOVIES"
    sample = movies / "Movie (2020)" / "Sample"
    (sample / "clip.mkv").parent.mkdir(parents=True)
    (sample / "clip.mkv").write_bytes(b"clip")
    locked = sample / "locked"
    _full_size_video(locked / "full.mkv")
    locked.chmod(0)
    try:
        report = strip_sample_artifacts(movies, journal=RecordingJournal())
    finally:
        locked.chmod(0o755)

    assert (locked / "full.mkv").is_file()
    kept = [r for r in report.reasons if r.code is StepReasonCode.CLEAN_SAMPLE_DIR_KEPT]
    assert [r.params["path"] for r in kept] == [sample.relative_to(tmp_path).as_posix()]


def test_a_readable_file_beside_an_unlistable_subfolder_of_sample_survives(tmp_path: Path) -> None:
    """Row 777: ``Sample/`` holding ONE readable file and ONE subfolder that cannot be listed loses nothing.

    The guard is ``_holds_full_size_video``'s ``except OSError: return True`` (``process/extract.py``): a
    listing that fails keeps the directory, told. Without it the readable file went and ``Sample/`` was
    left half emptied (``CLEAN_SAMPLE_STRIP_FAILED``).
    """
    movies = tmp_path / "001-MOVIES"
    sample = movies / "Movie (2020)" / "Sample"
    readable = sample / "clip.mkv"
    readable.parent.mkdir(parents=True)
    readable.write_bytes(b"clip")
    locked = sample / "locked"
    locked.mkdir()
    locked.chmod(0)
    journal = RecordingJournal()
    try:
        report = strip_sample_artifacts(movies, journal=journal)
    finally:
        locked.chmod(0o755)

    assert readable.read_bytes() == b"clip"
    assert locked.is_dir()
    assert journal.rows == []
    kept = [r for r in report.reasons if r.code is StepReasonCode.CLEAN_SAMPLE_DIR_KEPT]
    assert [r.params["path"] for r in kept] == [sample.relative_to(tmp_path).as_posix()]

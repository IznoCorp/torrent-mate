"""Tests for process/cleanup.py — recursive empty directory removal."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.process.cleanup import cleanup_empty_dirs
from personalscraper.process.run import run_cleanup
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def category_dir(tmp_path):
    """Create a category directory for cleanup tests."""
    d = tmp_path / "001-MOVIES"
    d.mkdir()
    return d


class TestCleanupEmptyDirs:
    """Tests for cleanup_empty_dirs() recursive removal."""

    def test_nested_empty_dirs_removed(self, category_dir):
        """Nested empty directories are all removed bottom-up."""
        # Create: root/A/B/C (all empty)
        c = category_dir / "A" / "B" / "C"
        c.mkdir(parents=True)

        report = cleanup_empty_dirs(category_dir, journal=RecordingJournal())

        assert report.success_count == 3
        assert not (category_dir / "A").exists()

    def test_dir_with_files_not_removed(self, category_dir):
        """Directory containing files is not removed."""
        movie = category_dir / "The Matrix (1999)"
        movie.mkdir()
        (movie / "movie.mkv").write_text("video")

        report = cleanup_empty_dirs(category_dir, journal=RecordingJournal())

        assert report.success_count == 0
        assert movie.exists()

    def test_ds_store_only_treated_as_empty(self, category_dir):
        """Directory with only .DS_Store is treated as empty."""
        folder = category_dir / "empty_with_ds"
        folder.mkdir()
        (folder / ".DS_Store").write_bytes(b"\x00")

        report = cleanup_empty_dirs(category_dir, journal=RecordingJournal())

        assert report.success_count == 1
        assert not folder.exists()

    def test_category_root_never_removed(self, category_dir):
        """The category root directory is never removed even if empty."""
        report = cleanup_empty_dirs(category_dir, journal=RecordingJournal())

        assert report.success_count == 0
        assert category_dir.exists()

    def test_dry_run_no_removal(self, category_dir):
        """Dry-run counts but does not remove."""
        empty = category_dir / "empty_folder"
        empty.mkdir()

        report = cleanup_empty_dirs(category_dir, dry_run=True, journal=RecordingJournal())

        assert report.success_count == 1
        assert empty.exists()
        assert any("[DRY-RUN]" in d for d in report.details)

    def test_mixed_empty_and_nonempty(self, category_dir):
        """Only empty dirs are removed, non-empty are kept."""
        # Non-empty
        movie = category_dir / "Movie (2024)"
        movie.mkdir()
        (movie / "movie.mkv").write_text("video")

        # Empty
        empty = category_dir / "empty_folder"
        empty.mkdir()

        report = cleanup_empty_dirs(category_dir, journal=RecordingJournal())

        assert report.success_count == 1
        assert not empty.exists()
        assert movie.exists()

    def test_desktop_ini_only_treated_as_empty(self, category_dir):
        """Directory with only desktop.ini is treated as empty (NTFS junk)."""
        folder = category_dir / "Empty Movie (2025)"
        folder.mkdir()
        (folder / "desktop.ini").write_text("[ViewState]\nMode=4\n")

        report = cleanup_empty_dirs(category_dir, journal=RecordingJournal())

        assert report.success_count == 1
        assert not folder.exists()

    def test_thumbs_db_only_treated_as_empty(self, category_dir):
        """Directory with only Thumbs.db is treated as empty (Windows junk)."""
        folder = category_dir / "Empty Movie (2024)"
        folder.mkdir()
        (folder / "Thumbs.db").write_bytes(b"\x00" * 100)

        report = cleanup_empty_dirs(category_dir, journal=RecordingJournal())

        assert report.success_count == 1
        assert not folder.exists()

    def test_nonexistent_dir_returns_empty_report(self, tmp_path):
        """Non-existent directory returns empty report."""
        report = cleanup_empty_dirs(tmp_path / "nonexistent", journal=RecordingJournal())
        assert report.success_count == 0


def test_the_batch_cleanup_keeps_a_failed_removal(tmp_path: Path) -> None:
    """``run_cleanup`` carries a directory it could not remove into the step's report."""
    config = MagicMock()
    config.staging_dirs = CANONICAL_STAGING_DIRS
    config.paths.staging_dir = tmp_path
    (tmp_path / "001-MOVIES" / "Empty").mkdir(parents=True)

    with patch("pathlib.Path.rmdir", side_effect=PermissionError("denied")):
        report = run_cleanup(MagicMock(), config, event_bus=EventBus(), journal=RecordingJournal())

    assert report.error_count == 1
    assert report.warnings == []
    assert report.reasons == [
        StepReason(StepReasonCode.CLEANUP_REMOVE_FAILED, {"path": "001-MOVIES/Empty", "errorClass": "PermissionError"})
    ]

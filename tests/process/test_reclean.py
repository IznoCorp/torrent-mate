"""Tests for process/reclean.py — is_title_polluted and reclean_folders."""

from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.process.reclean import (
    _format_clean_name,
    is_title_polluted,
    reclean_folder,
    reclean_folders,
)
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.sorter.cleaner import NameCleaner
from tests._destruction_journal import RecordingJournal
from tests._provider_ids import same_identity
from tests.fixtures.config import CANONICAL_STAGING_DIRS


class TestIsTitlePolluted:
    """Tests for release token detection in folder names."""

    def test_raw_release_name_detected(self):
        """Full release name with codec, resolution, group → polluted."""
        assert is_title_polluted("Movie.Title.2024.1080p.BluRay.x264-GROUP") is True

    def test_avatar_neostark_detected(self):
        """Real-world case: Avatar with release group → polluted."""
        assert is_title_polluted("Avatar de feu et de cendres 7 1 neostark") is True

    def test_tvshow_release_detected(self):
        """TV show release name with resolution and group → polluted."""
        assert is_title_polluted("The.Boys.S05E01.MULTi.1080p-R3MiX") is True

    def test_clean_title_not_flagged(self):
        """Clean title 'The Matrix' → not polluted."""
        assert is_title_polluted("The Matrix") is False

    def test_scream_7_not_flagged(self):
        """Title with number 'Scream 7' → not polluted (7 is not a resolution)."""
        assert is_title_polluted("Scream 7") is False

    def test_title_with_year_not_flagged(self):
        """Clean 'Title (Year)' format → not polluted."""
        assert is_title_polluted("Shrinking (2023)") is False

    def test_2001_space_odyssey_not_flagged(self):
        """Title starting with year-like number → not polluted."""
        assert is_title_polluted("2001 A Space Odyssey") is False

    def test_jury_duty_not_flagged(self):
        """Simple clean title → not polluted."""
        assert is_title_polluted("Jury Duty") is False


@pytest.fixture
def movies_dir(tmp_path):
    """Create a category directory with some media folders."""
    d = tmp_path / "001-MOVIES"
    d.mkdir()
    return d


class TestRecleanFolders:
    """Tests for reclean_folders() folder re-cleaning."""

    def test_polluted_folder_renamed(self, movies_dir):
        """Folder with release tokens is re-cleaned to 'Title (Year)'."""
        polluted = movies_dir / "Movie.Title.2024.1080p.BluRay.x264-GROUP"
        polluted.mkdir()
        (polluted / "movie.mkv").write_text("video")

        report = reclean_folders(movies_dir, journal=RecordingJournal(), media_type="movie")

        assert report.success_count == 1
        assert not polluted.exists()
        # Should be renamed to clean format
        clean = movies_dir / "Movie Title (2024)"
        assert clean.exists()
        assert (clean / "movie.mkv").exists()

    def test_clean_folder_skipped(self, movies_dir):
        """Folder with clean name is skipped."""
        clean = movies_dir / "The Matrix (1999)"
        clean.mkdir()
        (clean / "movie.mkv").write_text("video")

        report = reclean_folders(movies_dir, journal=RecordingJournal(), media_type="movie")

        assert report.skip_count == 1
        assert report.success_count == 0
        assert clean.exists()

    def test_target_exists_merges(self, movies_dir):
        """When clean target already exists, polluted folder is merged into it."""
        # Existing clean folder
        existing = movies_dir / "Movie Title (2024)"
        existing.mkdir()
        (existing / "existing.nfo").write_text("nfo")

        # Polluted duplicate
        polluted = movies_dir / "Movie.Title.2024.1080p.BluRay.x264-GROUP"
        polluted.mkdir()
        (polluted / "movie.mkv").write_text("video")

        same_identity("movie", polluted, existing)  # row 660: a merge needs a proven identity
        report = reclean_folders(movies_dir, journal=RecordingJournal(), media_type="movie")

        assert report.success_count == 1
        assert not polluted.exists()
        # Both files should be in the clean folder
        assert (existing / "existing.nfo").exists()
        assert (existing / "movie.mkv").exists()

    def test_dry_run_no_rename(self, movies_dir):
        """Dry-run logs but does not rename."""
        polluted = movies_dir / "Movie.Title.2024.1080p.BluRay.x264-GROUP"
        polluted.mkdir()
        (polluted / "movie.mkv").write_text("video")

        report = reclean_folders(movies_dir, dry_run=True, journal=RecordingJournal(), media_type="movie")

        assert report.success_count == 1
        assert polluted.exists()  # Not renamed
        assert [r.code for r in report.reasons] == [StepReasonCode.CLEAN_WOULD_RENAME]
        assert report.details == []

    def test_hidden_folders_ignored(self, movies_dir):
        """Hidden folders (.actors, .DS_Store) are not processed."""
        hidden = movies_dir / ".actors"
        hidden.mkdir()

        report = reclean_folders(movies_dir, journal=RecordingJournal(), media_type="movie")

        assert report.success_count == 0
        assert report.skip_count == 0

    def test_empty_dir_returns_empty_report(self, tmp_path):
        """Non-existent category dir returns empty report."""
        report = reclean_folders(tmp_path / "nonexistent", journal=RecordingJournal(), media_type="movie")

        assert report.success_count == 0
        assert report.skip_count == 0
        assert report.error_count == 0


def test_reclean_removes_colon_from_folder_name(tmp_path: Path) -> None:
    """Reclean should sanitize folder names — colons must be stripped.

    When NameCleaner.clean() preserves a colon that is part of the title
    (e.g. "Mission: Impossible"), _format_clean_name returns a name with
    a colon. sanitize_filename() must be applied to strip it.
    """
    category_dir = tmp_path / "001-MOVIES"
    category_dir.mkdir()

    # Folder whose title portion retains a colon after guessit parsing.
    # NameCleaner.clean() yields "Mission: Impossible", so _format_clean_name
    # produces "Mission: Impossible (2024)" — sanitize_filename must strip the colon.
    dirty = category_dir / "Mission: Impossible 2024 1080p BluRay"
    dirty.mkdir()
    (dirty / "video.mkv").write_bytes(b"\x00" * 1000)

    reclean_folders(category_dir, dry_run=False, journal=RecordingJournal(), media_type="movie")

    # The colon should be gone from every resulting folder name
    result_dirs = [d.name for d in category_dir.iterdir() if d.is_dir()]
    for name in result_dirs:
        assert ":" not in name, f"Colon found in folder name: {name}"


# ---------------------------------------------------------------------------
# Helper: build a multi-disk Config for propagation tests.
# ---------------------------------------------------------------------------


def _make_config_with_disks(tmp_path: Path, disk_paths: list[Path]) -> Config:
    """Build a Config with the given disk paths (id = disk-N).

    Args:
        tmp_path: pytest tmp_path for default sub-paths.
        disk_paths: One mount-point Path per disk.

    Returns:
        A Config instance configured with one ``movies`` category mapped to
        ``001-MOVIES`` on every disk.
    """
    return Config(
        paths=PathConfig(
            torrent_complete_dir=tmp_path / "torrents",
            staging_dir=tmp_path / "staging",
            data_dir=tmp_path / ".data",
        ),
        disks=[DiskConfig(id=f"disk_{i}", path=p, categories=["movies"]) for i, p in enumerate(disk_paths)],
        categories={"movies": CategoryConfig(folder_name="001-MOVIES")},
        staging_dirs=CANONICAL_STAGING_DIRS,
    )


class TestFormatCleanName:
    """Tests for the small _format_clean_name helper."""

    def test_with_year(self) -> None:
        """Year is appended in parentheses."""
        assert _format_clean_name("Foo", 2024) == "Foo (2024)"

    def test_without_year(self) -> None:
        """No year → bare title returned."""
        assert _format_clean_name("Foo", None) == "Foo"


class TestRecleanFoldersBranches:
    """Cover the remaining branches of reclean_folders."""

    def test_clean_name_equals_existing_skips(self, tmp_path: Path) -> None:
        """When the cleaned name matches the current folder name, it is skipped.

        Forces the path where ``is_title_polluted`` returns True but the
        cleaner produces the exact same string, so no rename is performed.
        """
        category_dir = tmp_path / "001-MOVIES"
        category_dir.mkdir()
        polluted_name = "Movie.Title.2024.1080p.BluRay.x264-GROUP"
        polluted = category_dir / polluted_name
        polluted.mkdir()

        # Patch the cleaner so the clean_name comes back identical to the source.
        with patch(
            "personalscraper.process.reclean.canonical_name",
            return_value=polluted_name,
        ):
            report = reclean_folders(category_dir, journal=RecordingJournal(), media_type="movie")

        assert report.skip_count == 1
        assert report.success_count == 0
        assert polluted.exists()

    def test_merge_failed_warning_recorded(self, tmp_path: Path) -> None:
        """When _merge_dirs reports failures, they appear as a reason."""
        category = tmp_path / "001-MOVIES"
        category.mkdir()
        polluted_name = "Movie.Title.2024.1080p.BluRay.x264-GROUP"
        polluted = category / polluted_name
        polluted.mkdir()
        (polluted / "video.mkv").write_text("x")
        clean_name = "Movie Title (2024)"
        (category / clean_name).mkdir()  # target exists -> merge path

        # Patch _merge_dirs to report 1 moved + 2 failed.
        same_identity("movie", polluted, category / clean_name)  # row 660: a merge needs a proven identity
        with patch(
            "personalscraper.scraper.scraper._merge_dirs",
            return_value=(1, 2),
        ):
            report = reclean_folders(category, dry_run=False, journal=RecordingJournal(), media_type="movie")

        assert report.success_count == 1
        assert StepReason(StepReasonCode.CLEAN_MERGE_INCOMPLETE, {"name": polluted_name, "count": 2}) in report.reasons
        assert report.warnings == []

    def test_oserror_during_rename_recorded(self, tmp_path: Path) -> None:
        """OSError raised by Path.rename is recorded as an error."""
        category = tmp_path / "001-MOVIES"
        category.mkdir()
        polluted_name = "Movie.Title.2024.1080p.BluRay.x264-GROUP"
        polluted = category / polluted_name
        polluted.mkdir()

        with patch.object(Path, "rename", side_effect=OSError("rename denied")):
            report = reclean_folders(category, dry_run=False, journal=RecordingJournal(), media_type="movie")

        assert report.error_count == 1
        assert report.reasons == [
            StepReason(StepReasonCode.CLEAN_RENAME_FAILED, {"name": polluted_name, "errorClass": "OSError"})
        ]
        assert report.warnings == []

    def test_unexpected_exception_recorded(self, tmp_path: Path) -> None:
        """Non-OSError exceptions are captured as a failed rename, by their class."""
        category = tmp_path / "001-MOVIES"
        category.mkdir()
        polluted_name = "Movie.Title.2024.1080p.BluRay.x264-GROUP"
        polluted = category / polluted_name
        polluted.mkdir()

        with patch.object(Path, "rename", side_effect=RuntimeError("boom")):
            report = reclean_folders(category, dry_run=False, journal=RecordingJournal(), media_type="movie")

        assert report.error_count == 1
        assert report.reasons == [
            StepReason(StepReasonCode.CLEAN_RENAME_FAILED, {"name": polluted_name, "errorClass": "RuntimeError"})
        ]
        assert report.warnings == []


@pytest.mark.parametrize(
    ("dropped", "media_type", "named"),
    [
        ("Maid.S01E05.MULTi.1080p.WEB-GRP", "tvshow", "Maid"),
        ("Maid.2021.S01.FRENCH.1080p.WEB-GRP", "tvshow", "Maid (2021)"),
        ("24.S01E05.1080p.WEB-GRP", "tvshow", "24"),
        ("S4C.Documentary.1080p.WEB-GRP", "tvshow", "S4C Documentary"),
    ],
)
def test_a_series_folder_takes_the_series_name_not_its_episodes(
    tmp_path: Path, dropped: str, media_type: str, named: str
) -> None:
    """A release of one episode dropped by hand is searched as its series: « Maid S01E05 » finds nothing."""
    folder = tmp_path / dropped
    folder.mkdir()

    result = reclean_folder(folder, NameCleaner(), journal=RecordingJournal(), media_type=media_type)

    assert result.folder.name == named

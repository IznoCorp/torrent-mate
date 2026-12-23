"""Tests for the scrape step runner (run_scrape).

Tests the conversion from ScrapeResult to StepReport and the
orchestration of movie + tvshow processing.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper.run import _build_scrape_report, run_scrape
from personalscraper.scraper.scraper import ScrapeResult
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS

# ---------------------------------------------------------------------------
# StepReport conversion
# ---------------------------------------------------------------------------


class TestToStepReport:
    """Tests for _build_scrape_report conversion."""

    def test_empty_results(self) -> None:
        """Should return zero counts for empty list."""
        report = _build_scrape_report([])
        assert report.name == "scrape"
        assert report.success_count == 0
        assert report.skip_count == 0
        assert report.error_count == 0

    def test_counts_scraped(self) -> None:
        """Should count scraped items as success."""
        results = [
            ScrapeResult(media_path=Path("a"), media_type="movie", action="scraped", nfo_written=True),
            ScrapeResult(media_path=Path("b"), media_type="tvshow", action="scraped"),
        ]
        report = _build_scrape_report(results)
        assert report.success_count == 2

    def test_counts_skipped(self) -> None:
        """Should count skipped items."""
        results = [
            ScrapeResult(media_path=Path("a"), media_type="movie", action="skipped_already_done"),
            ScrapeResult(media_path=Path("b"), media_type="movie", action="skipped_low_confidence"),
        ]
        report = _build_scrape_report(results)
        assert report.skip_count == 2

    def test_counts_errors(self) -> None:
        """Should count error items and give them a reason, not their message."""
        results = [
            ScrapeResult(
                media_path=Path("bad"),
                media_type="movie",
                action="error",
                error="API down",
            ),
        ]
        report = _build_scrape_report(results)
        assert report.error_count == 1
        assert [r.code for r in report.reasons] == [StepReasonCode.SCRAPE_FAILED]
        assert report.warnings == []
        assert "API down" not in repr(report.reasons)

    def test_details_include_artwork_count(self) -> None:
        """The scrape reason carries the artwork download count."""
        results = [
            ScrapeResult(
                media_path=Path("Movie"),
                media_type="movie",
                action="scraped",
                artwork_downloaded=["poster.jpg", "landscape.jpg"],
            ),
        ]
        report = _build_scrape_report(results)
        assert report.reasons[0].params["artwork"] == 2
        assert report.details == []

    def test_details_include_episode_count(self) -> None:
        """The scrape reason carries the renamed episode count."""
        results = [
            ScrapeResult(
                media_path=Path("Show"),
                media_type="tvshow",
                action="scraped",
                episodes_renamed=8,
            ),
        ]
        report = _build_scrape_report(results)
        assert report.reasons[0].params["episodes"] == 8
        assert report.details == []


# ---------------------------------------------------------------------------
# run_scrape integration
# ---------------------------------------------------------------------------


class TestRunScrape:
    """Tests for run_scrape function."""

    def test_processes_movies_and_tvshows(self, tmp_path: Path) -> None:
        """Should process both 001-MOVIES and 002-TVSHOWS."""
        settings = MagicMock()
        settings.tmdb_api_key = "fake"
        settings.tvdb_api_key = "fake"

        config = MagicMock()
        config.staging_dirs = CANONICAL_STAGING_DIRS
        config.paths.staging_dir = tmp_path

        movies_dir = tmp_path / "001-MOVIES"
        movies_dir.mkdir()
        tvshows_dir = tmp_path / "002-TVSHOWS"
        tvshows_dir.mkdir()

        with (
            patch("personalscraper.scraper.run._has_unscraped_items", return_value=True),
            patch("personalscraper.scraper.run.Scraper") as MockScraper,
        ):
            mock_scraper = MockScraper.return_value
            mock_scraper.process_movies.return_value = []
            mock_scraper.process_tvshows.return_value = []

            report = run_scrape(
                settings, config=config, event_bus=EventBus(), registry=MagicMock(), journal=RecordingJournal()
            )

        assert report.name == "scrape"
        mock_scraper.process_movies.assert_called_once()
        mock_scraper.process_tvshows.assert_called_once()

    def test_movies_only(self, tmp_path: Path) -> None:
        """--movies-only should skip TV shows."""
        settings = MagicMock()
        settings.tmdb_api_key = "fake"
        settings.tvdb_api_key = "fake"

        config = MagicMock()
        config.staging_dirs = CANONICAL_STAGING_DIRS
        config.paths.staging_dir = tmp_path

        (tmp_path / "001-MOVIES").mkdir()
        (tmp_path / "002-TVSHOWS").mkdir()

        with (
            patch("personalscraper.scraper.run._has_unscraped_items", return_value=True),
            patch("personalscraper.scraper.run.Scraper") as MockScraper,
        ):
            mock_scraper = MockScraper.return_value
            mock_scraper.process_movies.return_value = []

            run_scrape(
                settings,
                config=config,
                movies_only=True,
                event_bus=EventBus(),
                registry=MagicMock(),
                journal=RecordingJournal(),
            )

        mock_scraper.process_movies.assert_called_once()
        mock_scraper.process_tvshows.assert_not_called()

    def test_tvshows_only(self, tmp_path: Path) -> None:
        """--tvshows-only should skip movies."""
        settings = MagicMock()
        settings.tmdb_api_key = "fake"
        settings.tvdb_api_key = "fake"

        config = MagicMock()
        config.staging_dirs = CANONICAL_STAGING_DIRS
        config.paths.staging_dir = tmp_path

        (tmp_path / "001-MOVIES").mkdir()
        (tmp_path / "002-TVSHOWS").mkdir()

        with (
            patch("personalscraper.scraper.run._has_unscraped_items", return_value=True),
            patch("personalscraper.scraper.run.Scraper") as MockScraper,
        ):
            mock_scraper = MockScraper.return_value
            mock_scraper.process_tvshows.return_value = []

            run_scrape(
                settings,
                config=config,
                tvshows_only=True,
                event_bus=EventBus(),
                registry=MagicMock(),
                journal=RecordingJournal(),
            )

        mock_scraper.process_movies.assert_not_called()
        mock_scraper.process_tvshows.assert_called_once()


# ---------------------------------------------------------------------------
# _needs_repair detection
# ---------------------------------------------------------------------------


def test_needs_repair_false_when_clean(tmp_path):
    """Clean show dir (episodes in Saison XX/, no residuals) → False."""
    from personalscraper.scraper.run import _needs_repair

    show_dir = tmp_path / "002-TVSHOWS" / "The Boys (2019)"
    show_dir.mkdir(parents=True)
    (show_dir / "tvshow.nfo").write_text("<tvshow><title>The Boys</title></tvshow>")
    s01 = show_dir / "Saison 01"
    s01.mkdir()
    (s01 / "S01E01 - Episode.mkv").write_bytes(b"\x00")
    assert _needs_repair(tmp_path / "002-TVSHOWS", FileType.TVSHOW) is False


def test_needs_repair_true_raw_torrent_dir(tmp_path):
    """Episode in raw torrent subdir → True."""
    from personalscraper.scraper.run import _needs_repair

    show_dir = tmp_path / "002-TVSHOWS" / "The Boys (2019)"
    show_dir.mkdir(parents=True)
    (show_dir / "tvshow.nfo").write_text("<tvshow><title>The Boys</title></tvshow>")
    raw = show_dir / "The.Boys.S05E01.MULTi"
    raw.mkdir()
    (raw / "S05E01.mkv").write_bytes(b"\x00")
    assert _needs_repair(tmp_path / "002-TVSHOWS", FileType.TVSHOW) is True


def test_needs_repair_true_duplicate_nfo(tmp_path):
    """Movie with 2 NFOs → True."""
    from personalscraper.scraper.run import _needs_repair

    movie_dir = tmp_path / "001-MOVIES" / "Scream 7 (2026)"
    movie_dir.mkdir(parents=True)
    (movie_dir / "Scream 7.nfo").write_text("<movie><title>Scream 7</title></movie>")
    (movie_dir / "Scream.7.2026.MULTI.nfo").write_text("<movie/>")
    (movie_dir / "Scream 7.mkv").write_bytes(b"\x00")
    assert _needs_repair(tmp_path / "001-MOVIES", FileType.MOVIE) is True


def test_needs_repair_true_root_mkv_with_season(tmp_path):
    """MKV at root when Saison XX/ exists → True."""
    from personalscraper.scraper.run import _needs_repair

    show_dir = tmp_path / "002-TVSHOWS" / "Show (2025)"
    show_dir.mkdir(parents=True)
    (show_dir / "tvshow.nfo").write_text("<tvshow/>")
    s02 = show_dir / "Saison 02"
    s02.mkdir()
    (s02 / "S02E01 - Ep.mkv").write_bytes(b"\x00")
    (show_dir / "Show.S02E01.mkv").write_bytes(b"\x00")
    assert _needs_repair(tmp_path / "002-TVSHOWS", FileType.TVSHOW) is True

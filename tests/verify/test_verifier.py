"""Tests for the Verifier orchestrator and run_verify runner.

Tests verify flow (check → fix → re-check), batch processing,
get_dispatchable filtering, and StepReport conversion.
"""

import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.models import StepReport
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.verify.checks.base import CheckContext, CheckResult, CheckStage, Severity
from personalscraper.verify.run import _record_verify_terminal, run_verify
from personalscraper.verify.verifier import Verifier, VerifyResult
from tests._media_files import write_placeholder_media


def _make_valid_movie(parent: Path, title: str = "Movie", year: int = 2024) -> Path:
    """Create a minimal valid movie directory."""
    d = parent / f"{title} ({year})"
    d.mkdir()
    write_placeholder_media(d / f"{title}.mkv", 200 * 1024 * 1024)
    root = ET.Element("movie")
    ET.SubElement(root, "title").text = title
    ET.SubElement(root, "year").text = str(year)
    uid = ET.SubElement(root, "uniqueid")
    uid.set("type", "tmdb")
    uid.text = "123"
    uid2 = ET.SubElement(root, "uniqueid")
    uid2.set("type", "imdb")
    uid2.text = "tt123"
    ET.SubElement(root, "genre").text = "Drame"
    fi = ET.SubElement(root, "fileinfo")
    ET.SubElement(ET.SubElement(fi, "streamdetails"), "video")
    ET.ElementTree(root).write(d / f"{title}.nfo", encoding="unicode")
    (d / f"{title}-poster.jpg").write_bytes(b"\xff")
    (d / f"{title}-landscape.jpg").write_bytes(b"\xff")
    return d


# ---------------------------------------------------------------------------
# Verifier orchestrator
# ---------------------------------------------------------------------------


class TestVerifyMovie:
    """Tests for Verifier.verify_movie."""

    def test_valid_movie(self, tmp_path: Path, test_config: Config) -> None:
        """Valid movie should have status='valid' with category."""
        d = _make_valid_movie(tmp_path)
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_movie(d)
        assert result.status == "valid"
        assert result.category is not None

    def test_blocked_movie_no_video(self, tmp_path: Path, test_config: Config) -> None:
        """Movie without video should be blocked."""
        d = tmp_path / "Empty (2024)"
        d.mkdir()
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_movie(d)
        assert result.status == "blocked"
        assert len(result.errors) > 0

    def test_fixed_movie_dir_naming(self, tmp_path: Path, test_config: Config) -> None:
        """Badly named movie with NFO should be fixed."""
        d = tmp_path / "bad.name"
        d.mkdir()
        write_placeholder_media(d / "Fight Club.mkv", 200 * 1024 * 1024)
        root = ET.Element("movie")
        ET.SubElement(root, "title").text = "Fight Club"
        ET.SubElement(root, "year").text = "1999"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tmdb")
        uid.text = "550"
        uid2 = ET.SubElement(root, "uniqueid")
        uid2.set("type", "imdb")
        uid2.text = "tt0137523"
        ET.SubElement(root, "genre").text = "Drame"
        fi = ET.SubElement(root, "fileinfo")
        ET.SubElement(ET.SubElement(fi, "streamdetails"), "video")
        ET.ElementTree(root).write(d / "Fight Club.nfo", encoding="unicode")
        (d / "Fight Club-poster.jpg").write_bytes(b"\xff")
        (d / "Fight Club-landscape.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config, fix=True)
        result = v.verify_movie(d)
        assert result.status == "fixed"
        assert len(result.fixes_applied) > 0
        assert (tmp_path / "Fight Club (1999)").exists()


class TestGetDispatchable:
    """Tests for get_dispatchable filtering."""

    def test_filters_blocked(self) -> None:
        """Should exclude blocked items."""
        results = [
            VerifyResult(Path("a"), "movie", status="valid", category="films"),
            VerifyResult(Path("b"), "movie", status="blocked"),
            VerifyResult(Path("c"), "movie", status="fixed", category="films"),
        ]
        dispatchable = Verifier.get_dispatchable(results)
        assert len(dispatchable) == 2
        assert all(r.status in ("valid", "fixed") for r in dispatchable)


# ---------------------------------------------------------------------------
# StepReport conversion
# ---------------------------------------------------------------------------


class TestRecordVerifyTerminal:
    """Counter/detail semantics of the per-item verify terminal reporter."""

    def test_counts(self) -> None:
        """valid+fixed → success; blocked → SKIP (+reason), never an error.

        Regression: a blocked item must NOT count as ``error_count`` — it is
        content awaiting manual attention, already excluded from dispatch and
        surfaced as a warning. Counting it as an error made the whole run exit
        non-zero (and the Watcher log watcher_run_failed) while any item sat
        blocked.
        """
        results = [
            VerifyResult(Path("a"), "movie", status="valid", category="films"),
            VerifyResult(Path("b"), "movie", status="fixed", category="films", fixes_applied=["Fixed dir"]),
            VerifyResult(Path("c"), "movie", status="blocked", errors=["No video"]),
        ]
        report = StepReport(name="verify")
        bus = EventBus()
        for r in results:
            _record_verify_terminal(report, bus, r)
        assert report.success_count == 2
        assert report.error_count == 0
        assert report.skip_count == 1
        assert [r.code for r in report.reasons] == [
            StepReasonCode.VERIFY_VALID,
            StepReasonCode.VERIFY_FIXED,
            StepReasonCode.VERIFY_BLOCKED,
        ]
        assert report.warnings == []


# ---------------------------------------------------------------------------
# run_verify integration
# ---------------------------------------------------------------------------


class TestVerifyCheckFixCycle:
    """Tests for the check → fix → re-check cycle."""

    def test_verify_check_fix_recheck_cycle(self, tmp_path: Path, test_config: Config) -> None:
        """Item with fixable error should be fixed and re-checked.

        Design: docs/reference/pipeline-internals.md#verify
        Contract: The verify step performs a check→fix→re-check cycle.
        A movie with fixable naming errors is fixed (directory renamed
        to match NFO title+year), then re-checked, and the final result
        carries the corrected path with status ``fixed``.
        """
        # Create a movie with bad naming (fixable) but otherwise valid
        d = tmp_path / "bad.name"
        d.mkdir()
        write_placeholder_media(d / "GoodMovie.mkv", 200 * 1024 * 1024)
        root = ET.Element("movie")
        ET.SubElement(root, "title").text = "GoodMovie"
        ET.SubElement(root, "year").text = "2024"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tmdb")
        uid.text = "999"
        uid2 = ET.SubElement(root, "uniqueid")
        uid2.set("type", "imdb")
        uid2.text = "tt9999"
        ET.SubElement(root, "genre").text = "Drame"
        fi = ET.SubElement(root, "fileinfo")
        ET.SubElement(ET.SubElement(fi, "streamdetails"), "video")
        ET.ElementTree(root).write(d / "GoodMovie.nfo", encoding="unicode")
        (d / "GoodMovie-poster.jpg").write_bytes(b"\xff")
        (d / "GoodMovie-landscape.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config, fix=True)
        result = v.verify_movie(d)

        assert result.status == "fixed"
        assert len(result.fixes_applied) > 0
        # After fix, directory should be renamed
        assert (tmp_path / "GoodMovie (2024)").exists()

    def test_verify_multiple_issues_all_fixed(self, tmp_path: Path, test_config: Config) -> None:
        """Multiple fixable issues should all be corrected."""
        d = tmp_path / "bad.name.2024"
        d.mkdir()
        write_placeholder_media(d / "Movie.mkv", 200 * 1024 * 1024)
        root = ET.Element("movie")
        ET.SubElement(root, "title").text = "Movie"
        ET.SubElement(root, "year").text = "2024"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tmdb")
        uid.text = "111"
        uid2 = ET.SubElement(root, "uniqueid")
        uid2.set("type", "imdb")
        uid2.text = "tt111"
        ET.SubElement(root, "genre").text = "Drame"
        fi = ET.SubElement(root, "fileinfo")
        ET.SubElement(ET.SubElement(fi, "streamdetails"), "video")
        ET.ElementTree(root).write(d / "Movie.nfo", encoding="unicode")
        (d / "Movie-poster.jpg").write_bytes(b"\xff")
        (d / "Movie-landscape.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config, fix=True)
        result = v.verify_movie(d)

        # Should be fixed (dir rename is a fix)
        assert result.status in ("fixed", "valid")

    def test_verify_partial_fix_blocked(self, tmp_path: Path, test_config: Config) -> None:
        """Non-fixable issues should leave status as blocked."""
        # Movie with no video file at all — unfixable
        d = tmp_path / "NoVideo (2024)"
        d.mkdir()
        (d / "readme.txt").write_text("no video")

        v = Verifier(MagicMock(), NamingPatterns(), test_config, fix=True)
        result = v.verify_movie(d)

        assert result.status == "blocked"
        assert len(result.errors) > 0

    def test_verify_category_correct(self, tmp_path: Path, test_config: Config) -> None:
        """Generic 'Drame' genre should fall through to default movies category (V15 'movies' ID)."""
        d = _make_valid_movie(tmp_path, "Drama Movie", 2024)
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_movie(d)

        assert result.category == "movies"

    def test_verify_dispatchable_filter(self) -> None:
        """Only valid/fixed items with category should be dispatchable."""
        results = [
            VerifyResult(Path("a"), "movie", status="valid", category="films"),
            VerifyResult(Path("b"), "movie", status="fixed", category="series"),
            VerifyResult(Path("c"), "movie", status="blocked", category=None),
            VerifyResult(Path("d"), "movie", status="blocked", category="films"),
        ]
        dispatchable = Verifier.get_dispatchable(results)

        assert len(dispatchable) == 2
        assert all(r.status in ("valid", "fixed") for r in dispatchable)


class TestVerifyTvshow:
    """Tests for Verifier.verify_tvshow."""

    def test_valid_tvshow(self, tmp_path: Path, test_config: Config) -> None:
        """Valid TV show should have status='valid'."""
        show_dir = tmp_path / "Show (2024)"
        show_dir.mkdir()
        season_dir = show_dir / "Saison 01"
        season_dir.mkdir()
        write_placeholder_media(season_dir / "S01E01 - Pilot.mkv", 200 * 1024 * 1024)
        # Phase 9 verify hardening requires episode NFOs to carry the
        # canonical uniqueid (tvdb here, matching tvshow.nfo below).
        (season_dir / "S01E01 - Pilot.nfo").write_text(
            '<episodedetails><uniqueid type="tvdb" default="true">9001</uniqueid></episodedetails>'
        )

        # Create tvshow.nfo
        root = ET.Element("tvshow")
        ET.SubElement(root, "title").text = "Show"
        ET.SubElement(root, "year").text = "2024"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tvdb")
        uid.text = "123"
        uid2 = ET.SubElement(root, "uniqueid")
        uid2.set("type", "imdb")
        uid2.text = "tt123"
        ET.SubElement(root, "genre").text = "Drame"
        ET.ElementTree(root).write(show_dir / "tvshow.nfo", encoding="unicode")
        (show_dir / "poster.jpg").write_bytes(b"\xff")
        (show_dir / "fanart.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_tvshow(show_dir)

        assert result.status in ("valid", "fixed")
        assert result.media_type == "tvshow"

    def test_verify_all_movies_empty(self, tmp_path: Path, test_config: Config) -> None:
        """Empty movies directory should return empty results."""
        movies_dir = tmp_path / "001-MOVIES"
        movies_dir.mkdir()

        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        results = v.verify_all_movies(movies_dir)

        assert results == []

    def test_verify_all_movies_nonexistent(self, tmp_path: Path, test_config: Config) -> None:
        """Nonexistent movies directory should return empty results."""
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        results = v.verify_all_movies(tmp_path / "nonexistent")
        assert results == []

    def test_verify_all_movies_with_error(self, tmp_path: Path, test_config: Config) -> None:
        """Exception during verify should produce blocked result."""
        movies_dir = tmp_path / "001-MOVIES"
        movies_dir.mkdir()
        (movies_dir / "Bad (2024)").mkdir()

        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        with patch.object(v, "verify_movie", side_effect=RuntimeError("crash")):
            results = v.verify_all_movies(movies_dir)

        assert len(results) == 1
        assert results[0].status == "blocked"


class TestReinforcedChecks:
    """Tests for V9 reinforced verify checks — poster, episodes, empty dirs."""

    def test_a_film_nobody_has_a_poster_for_is_filed(self, tmp_path: Path, test_config: Config) -> None:
        """No provider has its poster: held back, it would never be in the library. It is filed, and it is said."""
        d = _make_valid_movie(tmp_path)
        # Remove poster
        poster = d / "Movie-poster.jpg"
        poster.unlink()
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_movie(d)
        assert (result.status, result.errors) == ("valid", [])
        assert any("Poster not found" in one for one in result.warnings)

    def test_movie_with_empty_subdir_fixed(self, tmp_path: Path, test_config: Config) -> None:
        """Movie with empty subdirectory is auto-fixed (Phase 7 behavior change)."""
        d = _make_valid_movie(tmp_path)
        (d / "empty_subdir").mkdir()
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_movie(d)
        assert result.status in ("valid", "fixed")
        assert not (d / "empty_subdir").exists()
        assert any("empty" in f.lower() for f in result.fixes_applied)

    @pytest.mark.parametrize("raw", ["Saison 01/show.s01e02.1080p.mkv", "show.s01e02.1080p.mkv"])
    @pytest.mark.parametrize("placed", [True, False], ids=["beside-a-placed-one", "alone"])
    @pytest.mark.parametrize("staged", [True, False], ids=["staged", "in-the-library"])
    def test_a_raw_episode_refuses_no_staged_show_that_holds_a_placed_one(
        self, tmp_path: Path, test_config: Config, raw: str, placed: bool, staged: bool
    ) -> None:
        """The filing leaves it in the staging; with nothing placed, or once in the library, it is an error."""
        show = (test_config.paths.staging_dir if staged else tmp_path / "disk") / "Show (2024)"
        (show / "Saison 01").mkdir(parents=True)
        (show / "tvshow.nfo").write_text("<tvshow><title>Show</title></tvshow>")
        write_placeholder_media(show / raw, 200 * 1024 * 1024)
        if placed:
            write_placeholder_media(show / "Saison 01" / "S01E01 - Pilot.mkv", 200 * 1024 * 1024)

        result = Verifier(MagicMock(), NamingPatterns(), test_config).verify_tvshow(show)

        check = "episode_renamed" if raw.startswith("Saison") else "root_video_files"
        assert (check in result.error_codes) is not (staged and placed)
        assert any("show.s01e02.1080p.mkv" in said for said in (*result.errors, *result.warnings))

    def test_tvshow_unrenamed_episode_blocked(self, tmp_path: Path, test_config: Config) -> None:
        """TV show with unrenamed episode file is blocked."""
        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        # Properly named episode
        write_placeholder_media(season / "S01E01 - Pilot.mkv", 200 * 1024 * 1024)
        (season / "S01E01 - Pilot.nfo").write_text("<episodedetails/>")
        # Unrenamed episode (raw release name)
        write_placeholder_media(season / "show.s01e02.1080p.mkv", 200 * 1024 * 1024)

        root = ET.Element("tvshow")
        ET.SubElement(root, "title").text = "Show"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tvdb")
        uid.text = "123"
        ET.SubElement(root, "genre").text = "Drame"
        ET.ElementTree(root).write(show / "tvshow.nfo", encoding="unicode")
        (show / "poster.jpg").write_bytes(b"\xff")
        (show / "fanart.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_tvshow(show)
        assert result.status == "blocked"
        assert any("Unrenamed episodes" in e for e in result.errors)

    def test_valid_movie_with_poster_passes(self, tmp_path: Path, test_config: Config) -> None:
        """Movie with poster and no empty dirs passes all V9 checks."""
        d = _make_valid_movie(tmp_path)
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_movie(d)
        assert result.status == "valid"
        assert len(result.errors) == 0

    def test_tvshow_nfo_without_uniqueid_blocked(self, tmp_path: Path, test_config: Config) -> None:
        """TV show with tvshow.nfo missing <uniqueid> is blocked."""
        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        write_placeholder_media(season / "S01E01 - Pilot.mkv", 200 * 1024 * 1024)
        (season / "S01E01 - Pilot.nfo").write_text("<episodedetails/>")

        # NFO without uniqueid
        root = ET.Element("tvshow")
        ET.SubElement(root, "title").text = "Show"
        ET.SubElement(root, "genre").text = "Drame"
        ET.ElementTree(root).write(show / "tvshow.nfo", encoding="unicode")
        (show / "poster.jpg").write_bytes(b"\xff")
        (show / "fanart.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = v.verify_tvshow(show)
        assert result.status == "blocked"
        assert any("uniqueid" in e.lower() for e in result.errors)


class TestRunVerify:
    """Tests for run_verify."""

    def test_processes_both_dirs(self, tmp_path: Path) -> None:
        """Should process both movies and tvshows."""
        from tests.fixtures.config import CANONICAL_STAGING_DIRS

        settings = MagicMock()

        config = MagicMock()
        config.staging_dirs = CANONICAL_STAGING_DIRS
        config.paths.staging_dir = tmp_path

        movies = tmp_path / "001-MOVIES"
        movies.mkdir()
        tvshows = tmp_path / "002-TVSHOWS"
        tvshows.mkdir()

        # Create a media folder so fast-skip doesn't trigger
        (movies / "Movie (2024)").mkdir()

        with patch("personalscraper.verify.run.Verifier") as MockVerifier:
            mock_v = MockVerifier.return_value
            mock_v.verify_all_movies.return_value = []
            mock_v.verify_all_tvshows.return_value = []

            report, dispatchable = run_verify(settings, config, event_bus=EventBus())

        assert report.name == "verify"
        mock_v.verify_all_movies.assert_called_once()
        mock_v.verify_all_tvshows.assert_called_once()


# ---------------------------------------------------------------------------
# Edge cases — missing-branch coverage
# ---------------------------------------------------------------------------


class TestVerifierEdgeCases:
    """Edge-case branches in Verifier (dry-run, no NFO, errors, missing dirs)."""

    def test_verify_movie_dry_run_does_not_update_path(self, tmp_path: Path, test_config: Config) -> None:
        """In dry-run, fix produces a FixAction with new_path but movie_dir is NOT updated."""
        d = tmp_path / "bad.name"
        d.mkdir()
        write_placeholder_media(d / "Fight Club.mkv", 200 * 1024 * 1024)
        root = ET.Element("movie")
        ET.SubElement(root, "title").text = "Fight Club"
        ET.SubElement(root, "year").text = "1999"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tmdb")
        uid.text = "550"
        uid2 = ET.SubElement(root, "uniqueid")
        uid2.set("type", "imdb")
        uid2.text = "tt0137523"
        ET.SubElement(root, "genre").text = "Drame"
        fi = ET.SubElement(root, "fileinfo")
        ET.SubElement(ET.SubElement(fi, "streamdetails"), "video")
        ET.ElementTree(root).write(d / "Fight Club.nfo", encoding="unicode")
        (d / "Fight Club-poster.jpg").write_bytes(b"\xff")
        (d / "Fight Club-landscape.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config, dry_run=True, fix=True)
        result = v.verify_movie(d)

        # In dry-run, path stays the same (no rename applied).
        assert result.media_path == d
        # Original dir not renamed
        assert d.exists()
        assert not (tmp_path / "Fight Club (1999)").exists()

    def test_verify_tvshow_with_fixable_renames(self, tmp_path: Path, test_config: Config) -> None:
        """verify_tvshow with fix=True renames a misnamed show via tvshow.nfo."""
        bad = tmp_path / "show.bad.name"
        bad.mkdir()
        season = bad / "Saison 01"
        season.mkdir()
        write_placeholder_media(season / "S01E01 - Pilot.mkv", 200 * 1024 * 1024)
        (season / "S01E01 - Pilot.nfo").write_text("<episodedetails/>")

        root = ET.Element("tvshow")
        ET.SubElement(root, "title").text = "Show"
        ET.SubElement(root, "year").text = "2024"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tvdb")
        uid.text = "123"
        uid2 = ET.SubElement(root, "uniqueid")
        uid2.set("type", "imdb")
        uid2.text = "tt123"
        ET.SubElement(root, "genre").text = "Drame"
        ET.ElementTree(root).write(bad / "tvshow.nfo", encoding="unicode")
        (bad / "poster.jpg").write_bytes(b"\xff")
        (bad / "fanart.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config, fix=True)
        result = v.verify_tvshow(bad)

        # The dir naming fix should have renamed it to "Show (2024)"
        renamed = tmp_path / "Show (2024)"
        assert renamed.exists()
        assert result.media_path == renamed
        assert len(result.fixes_applied) > 0

    def test_verify_tvshow_dry_run_no_path_update(self, tmp_path: Path, test_config: Config) -> None:
        """verify_tvshow in dry-run leaves media_path unchanged even with fixes_applied."""
        bad = tmp_path / "bad.show.name"
        bad.mkdir()
        season = bad / "Saison 01"
        season.mkdir()
        write_placeholder_media(season / "S01E01 - Pilot.mkv", 200 * 1024 * 1024)
        (season / "S01E01 - Pilot.nfo").write_text("<episodedetails/>")

        root = ET.Element("tvshow")
        ET.SubElement(root, "title").text = "Show"
        ET.SubElement(root, "year").text = "2024"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tvdb")
        uid.text = "123"
        ET.SubElement(root, "genre").text = "Drame"
        ET.ElementTree(root).write(bad / "tvshow.nfo", encoding="unicode")
        (bad / "poster.jpg").write_bytes(b"\xff")
        (bad / "fanart.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config, dry_run=True, fix=True)
        result = v.verify_tvshow(bad)
        # Dry-run: original dir stays in place
        assert result.media_path == bad
        assert bad.exists()

    def test_verify_all_tvshows_nonexistent(self, tmp_path: Path, test_config: Config) -> None:
        """verify_all_tvshows on nonexistent dir returns []."""
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        results = v.verify_all_tvshows(tmp_path / "missing")
        assert results == []

    def test_verify_all_tvshows_with_error(self, tmp_path: Path, test_config: Config) -> None:
        """Exception during verify_tvshow produces blocked result with error message."""
        tv_dir = tmp_path / "002-TVSHOWS"
        tv_dir.mkdir()
        (tv_dir / "Bad Show").mkdir()

        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        with patch.object(v, "verify_tvshow", side_effect=RuntimeError("boom")):
            results = v.verify_all_tvshows(tv_dir)

        assert len(results) == 1
        assert results[0].status == "blocked"
        assert "boom" in results[0].errors[0]

    def test_verify_tvshow_no_fix(self, tmp_path: Path, test_config: Config) -> None:
        """verify_tvshow with fix=False skips fixer entirely (branch 124->135)."""
        bad = tmp_path / "bad.show"
        bad.mkdir()
        season = bad / "Saison 01"
        season.mkdir()
        write_placeholder_media(season / "S01E01 - Pilot.mkv", 200 * 1024 * 1024)
        (season / "S01E01 - Pilot.nfo").write_text("<episodedetails/>")
        root = ET.Element("tvshow")
        ET.SubElement(root, "title").text = "Show"
        ET.SubElement(root, "year").text = "2024"
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tvdb")
        uid.text = "123"
        ET.SubElement(root, "genre").text = "Drame"
        ET.ElementTree(root).write(bad / "tvshow.nfo", encoding="unicode")
        (bad / "poster.jpg").write_bytes(b"\xff")
        (bad / "fanart.jpg").write_bytes(b"\xff")

        v = Verifier(MagicMock(), NamingPatterns(), test_config, fix=False)
        result = v.verify_tvshow(bad)

        # No fix attempted → original dir stays in place
        assert bad.exists()
        assert result.fixes_applied == []

    def test_classify_no_nfo_keeps_category_none(self, tmp_path: Path, test_config: Config) -> None:
        """Classify fallback yields None when ctx.resolved_category and NFO are absent.

        Exercises the fallback branch taken when the ``category`` plugin never
        ran on this ctx (resolved_category is None) — _classify falls back to
        classify_from_nfo, which yields nothing because _find_nfo is None.
        """
        v = Verifier(MagicMock(), NamingPatterns(), test_config)
        result = VerifyResult(media_path=tmp_path, media_type="movie")
        cat = CheckResult("category", True, Severity.WARNING, "ok")
        ctx = CheckContext(
            media_dir=tmp_path,
            media_type="movie",
            stage=CheckStage.DISPATCH,
            config=test_config,
            patterns=NamingPatterns(),
        )
        # resolved_category stays None → _classify takes the _find_nfo fallback.
        with patch.object(Verifier, "_find_nfo", return_value=None):
            v._classify(result, [cat], tmp_path, "movie", ctx)
        assert result.category is None
        assert result.status == "valid"


class TestFindNfoAppleDouble:
    """Regression: ``Verifier._find_nfo`` must skip macOS AppleDouble shadows.

    Before commit c296e41 (phase 11.3) ``_find_nfo`` used a raw
    ``media_dir.glob("*.nfo")``.  On NTFS / SMB shares macOS creates
    ``._<name>.nfo`` extended-attribute sidecars that sort BEFORE the real
    ``<name>.nfo`` alphabetically, so ``nfo_files[0]`` returned the binary
    AppleDouble instead of the legitimate NFO — every downstream XML parse
    then failed with ``ParseError`` and the item was misclassified.
    """

    def test_find_nfo_skips_apple_double_shadow(self, tmp_path: Path) -> None:
        """A binary ``._Title (2010).nfo`` sidecar must NOT shadow the real NFO."""
        # Binary AppleDouble blob — would fail ET.parse with a ParseError.
        (tmp_path / "._Title (2010).nfo").write_bytes(b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        ")
        real_nfo = tmp_path / "Title (2010).nfo"
        real_nfo.write_text("<movie><title>Title</title></movie>", encoding="utf-8")

        result = Verifier._find_nfo(tmp_path, "movie")

        assert result == real_nfo, f"expected real NFO, got {result}"

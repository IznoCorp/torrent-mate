"""Tests for the media directory checker.

Tests movie and TV show quality checks including video presence,
naming conventions, NFO validation, artwork, and categorization.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.verify.checker import MediaChecker
from personalscraper.verify.checks.base import Severity
from tests._media_files import write_placeholder_media


@pytest.fixture
def checker(test_config: Config) -> MediaChecker:
    """Create a MediaChecker with default patterns and a synthetic V15 Config."""
    return MediaChecker(NamingPatterns(), test_config)


def _make_movie_dir(tmp_path: Path, title: str = "Fight Club", year: int = 1999) -> Path:
    """Create a valid movie directory with NFO and video."""
    name = f"{title} ({year})"
    d = tmp_path / name
    d.mkdir()
    # Video file
    video = d / f"{title}.mkv"
    write_placeholder_media(video, 200 * 1024 * 1024)
    # NFO
    root = ET.Element("movie")
    ET.SubElement(root, "title").text = title
    ET.SubElement(root, "year").text = str(year)
    uid_tmdb = ET.SubElement(root, "uniqueid")
    uid_tmdb.set("type", "tmdb")
    uid_tmdb.text = "550"
    uid_imdb = ET.SubElement(root, "uniqueid")
    uid_imdb.set("type", "imdb")
    uid_imdb.text = "tt0137523"
    ET.SubElement(root, "genre").text = "Drame"
    fileinfo = ET.SubElement(root, "fileinfo")
    ET.SubElement(ET.SubElement(fileinfo, "streamdetails"), "video")
    ET.ElementTree(root).write(d / f"{title}.nfo", encoding="unicode")
    # Artwork
    (d / f"{title}-poster.jpg").write_bytes(b"\xff")
    (d / f"{title}-landscape.jpg").write_bytes(b"\xff")
    return d


def _make_tvshow_dir(tmp_path: Path, title: str = "Fallout", year: int = 2024) -> Path:
    """Create a valid TV show directory with NFO, season, and episodes."""
    name = f"{title} ({year})"
    d = tmp_path / name
    d.mkdir()
    # tvshow.nfo
    root = ET.Element("tvshow")
    ET.SubElement(root, "title").text = title
    ET.SubElement(root, "year").text = str(year)
    uid_tmdb = ET.SubElement(root, "uniqueid")
    uid_tmdb.set("type", "tmdb")
    uid_tmdb.text = "106379"
    uid_tvdb = ET.SubElement(root, "uniqueid")
    uid_tvdb.set("type", "tvdb")
    uid_tvdb.text = "416744"
    ET.SubElement(root, "genre").text = "Action & Adventure"
    ET.ElementTree(root).write(d / "tvshow.nfo", encoding="unicode")
    # Artwork
    (d / "poster.jpg").write_bytes(b"\xff")
    (d / "landscape.jpg").write_bytes(b"\xff")
    (d / "season01-poster.jpg").write_bytes(b"\xff")
    # Season dir with episode
    season = d / "Saison 01"
    season.mkdir()
    (season / "S01E01 - La Fin.mkv").write_bytes(b"\x00" * 1024)
    # Episode NFO — phase 9 verify hardening requires the canonical
    # uniqueid (tmdb here, matching the first <uniqueid> on tvshow.nfo)
    # plus xref + IMDb rows to clear the WARNING checks. The fixture
    # represents a fully valid TV show ready for dispatch.
    ep_root = ET.Element("episodedetails")
    ET.SubElement(ep_root, "title").text = "La Fin"
    ep_tmdb = ET.SubElement(ep_root, "uniqueid")
    ep_tmdb.set("type", "tmdb")
    ep_tmdb.set("default", "true")
    ep_tmdb.text = "5001"
    ep_tvdb = ET.SubElement(ep_root, "uniqueid")
    ep_tvdb.set("type", "tvdb")
    ep_tvdb.text = "9001"
    ep_imdb = ET.SubElement(ep_root, "uniqueid")
    ep_imdb.set("type", "imdb")
    ep_imdb.text = "tt0000001"
    ET.ElementTree(ep_root).write(season / "S01E01 - La Fin.nfo", encoding="unicode")
    return d


# ---------------------------------------------------------------------------
# Movie checks
# ---------------------------------------------------------------------------


class TestCheckMovieBase:
    """Tests for basic movie checks."""

    def test_valid_movie_all_pass(self, checker: MediaChecker, tmp_path: Path) -> None:
        """A valid movie should pass all checks."""
        d = _make_movie_dir(tmp_path)
        results = checker.check_movie(d)
        errors = [r for r in results if not r.passed and r.severity == Severity.ERROR]
        assert errors == [], f"Unexpected errors: {[r.message for r in errors]}"

    def test_no_video_file(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Should fail video_present check."""
        d = tmp_path / "Movie (2024)"
        d.mkdir()
        results = checker.check_movie(d)
        video_check = next(r for r in results if r.name == "video_present")
        assert not video_check.passed
        assert video_check.severity == Severity.ERROR

    def test_bad_dir_naming(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Should fail dir_naming for 'Movie' without year."""
        d = tmp_path / "Movie"
        d.mkdir()
        (d / "Movie.mkv").write_bytes(b"\x00" * 1024)
        results = checker.check_movie(d)
        naming = next(r for r in results if r.name == "dir_naming")
        assert not naming.passed
        assert naming.fixable

    def test_sample_warning(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Small video should trigger not_sample WARNING."""
        d = tmp_path / "Movie (2024)"
        d.mkdir()
        (d / "Movie.mkv").write_bytes(b"\x00" * 1024)  # 1 KB
        results = checker.check_movie(d)
        sample_check = next(r for r in results if r.name == "not_sample")
        assert not sample_check.passed
        assert sample_check.severity == Severity.WARNING


class TestCheckMovieNFO:
    """Tests for NFO-related movie checks."""

    def test_missing_nfo(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Should fail nfo_present if no NFO file."""
        d = tmp_path / "Movie (2024)"
        d.mkdir()
        write_placeholder_media(d / "Movie.mkv", 200 * 1024 * 1024)
        results = checker.check_movie(d)
        nfo_check = next(r for r in results if r.name == "nfo_present")
        assert not nfo_check.passed

    def test_invalid_nfo_xml(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Should fail nfo_valid for malformed XML."""
        d = tmp_path / "Movie (2024)"
        d.mkdir()
        write_placeholder_media(d / "Movie.mkv", 200 * 1024 * 1024)
        (d / "Movie.nfo").write_text("not xml <><<>")
        results = checker.check_movie(d)
        valid_check = next(r for r in results if r.name == "nfo_valid")
        assert not valid_check.passed


# ---------------------------------------------------------------------------
# TV show checks
# ---------------------------------------------------------------------------


class TestCheckTvshow:
    """Tests for TV show checks."""

    def test_valid_tvshow_no_errors(self, checker: MediaChecker, tmp_path: Path) -> None:
        """A valid TV show should have no ERROR-level failures."""
        d = _make_tvshow_dir(tmp_path)
        results = checker.check_tvshow(d)
        errors = [r for r in results if not r.passed and r.severity == Severity.ERROR]
        assert errors == [], f"Unexpected errors: {[r.message for r in errors]}"

    def test_missing_tvshow_nfo(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Should fail nfo_present if tvshow.nfo missing."""
        d = tmp_path / "Show (2024)"
        d.mkdir()
        season = d / "Saison 01"
        season.mkdir()
        (season / "S01E01 - Pilot.mkv").write_bytes(b"\x00" * 1024)
        results = checker.check_tvshow(d)
        nfo_check = next(r for r in results if r.name == "nfo_present")
        assert not nfo_check.passed

    def test_no_season_structure(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Should fail season_structure if no Saison XX/ dirs."""
        d = _make_tvshow_dir(tmp_path)
        # Remove the season dir contents
        import shutil

        shutil.rmtree(d / "Saison 01")
        results = checker.check_tvshow(d)
        season_check = next(r for r in results if r.name == "season_structure")
        assert not season_check.passed

    def test_missing_season_poster_warning(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Missing season poster should be a WARNING."""
        d = _make_tvshow_dir(tmp_path)
        (d / "season01-poster.jpg").unlink()
        results = checker.check_tvshow(d)
        poster_checks = [r for r in results if r.name == "season_posters"]
        failed = [r for r in poster_checks if not r.passed]
        assert len(failed) >= 1
        assert failed[0].severity == Severity.WARNING

    @pytest.mark.parametrize(
        ("poster", "missing"),
        [
            ("season-specials-poster.jpg", []),
            ("season00-poster.jpg", []),
            (None, ["Missing season-specials-poster.jpg"]),
        ],
    )
    def test_specials_poster_is_read_under_either_name(
        self, checker: MediaChecker, tmp_path: Path, poster: str | None, missing: list[str]
    ) -> None:
        """Plex reads the poster of season 0 under two names: either will do, and none is said once."""
        d = _make_tvshow_dir(tmp_path)
        (d / "Saison 00").mkdir()
        (d / "Saison 00" / "S00E01 - Special.mkv").write_bytes(b"\x00" * 1024)
        if poster:
            (d / poster).write_bytes(b"\xff\xd8")

        results = checker.check_tvshow(d)

        assert [r.message for r in results if r.name == "season_posters" and not r.passed] == missing

    def test_a_specials_folder_has_its_poster_under_either_name(self, checker: MediaChecker, tmp_path: Path) -> None:
        """« Specials » is season 0: its check runs, and knows both names of its poster."""
        d = _make_tvshow_dir(tmp_path)
        (d / "Specials").mkdir()
        missing = [r.message for r in checker.check_tvshow(d) if r.name == "season_posters" and not r.passed]
        (d / "season-specials-poster.jpg").write_bytes(b"x")
        held = [r for r in checker.check_tvshow(d) if r.name == "season_posters" and not r.passed]

        assert len(missing) == 1 and "season-specials-poster.jpg" in missing[0]
        assert held == []

    def test_title_less_fallback_episode_accepted(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Title-less SxxExx.ext (fallback rename) must satisfy episode checks.

        Regression: verify's episode pattern previously required ``SxxExx - Title``,
        which blocked dispatch on the fallback move produced when the provider
        lacks an episode (see episode_manager.rename_episodes).
        """
        d = _make_tvshow_dir(tmp_path)
        # Add a title-less fallback alongside the canonical episode.
        season = d / "Saison 01"
        (season / "S01E08.mkv").write_bytes(b"\x00" * 1024)

        results = checker.check_tvshow(d)

        season_struct = next(r for r in results if r.name == "season_structure")
        assert season_struct.passed
        renamed = next(r for r in results if r.name == "episode_renamed")
        assert renamed.passed, renamed.message

    @pytest.mark.parametrize(
        "name",
        [
            "S01E148 - Invented Title.mkv",
            "S01E101-102 - Invented Title.avi",
            "S01E024.mkv",
        ],
    )
    def test_three_digit_episode_shapes_accepted(self, checker: MediaChecker, tmp_path: Path, name: str) -> None:
        """An episode numbered 100 or more, its bare range and the zero-padded form pass the episode checks.

        Regression (row 649): the pattern read two episode digits only, so the show was blocked and
        dispatch never filed it.
        """
        d = _make_tvshow_dir(tmp_path)
        (d / "Saison 01" / name).write_bytes(b"\x00" * 1024)

        results = checker.check_tvshow(d)

        renamed = next(r for r in results if r.name == "episode_renamed")
        assert renamed.passed, renamed.message

    def test_year_numbered_season_accepted(self, checker: MediaChecker, tmp_path: Path) -> None:
        """A show whose only season is numbered by year passes season_structure and episode_renamed.

        Regression (row 649): ``S1946E14`` was refused, so the show was blocked.
        """
        import shutil

        d = _make_tvshow_dir(tmp_path)
        shutil.rmtree(d / "Saison 01")
        (d / "Saison 1946").mkdir()
        (d / "Saison 1946" / "S1946E14 - Invented Title.mkv").write_bytes(b"\x00" * 1024)

        results = checker.check_tvshow(d)

        season_struct = next(r for r in results if r.name == "season_structure")
        assert season_struct.passed, season_struct.message
        renamed = next(r for r in results if r.name == "episode_renamed")
        assert renamed.passed, renamed.message

    @pytest.mark.parametrize("name", ["S01E10000 - Invented Title.mkv", "S01E10-99 - Invented Title.mkv"])
    def test_a_name_dispatch_misreads_stays_refused(self, checker: MediaChecker, tmp_path: Path, name: str) -> None:
        """A five-digit episode, or a bare range past dispatch's bound, still blocks the show."""
        d = _make_tvshow_dir(tmp_path)
        (d / "Saison 01" / name).write_bytes(b"\x00" * 1024)

        results = checker.check_tvshow(d)

        renamed = next(r for r in results if r.name == "episode_renamed")
        assert not renamed.passed


# ---------------------------------------------------------------------------
# NTFS-safe filename checks
# ---------------------------------------------------------------------------


class TestNtfsSafeNames:
    """Tests for NTFS-illegal character detection in verify checker."""

    def test_colon_in_artwork_fails_check(self, tmp_path: Path, test_config: Config) -> None:
        """Artwork file with ':' should fail ntfs_safe_names check."""
        movie_dir = tmp_path / "Movie (2025)"
        movie_dir.mkdir()
        (movie_dir / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie_dir / "Movie.nfo").write_text("<movie><title>Movie</title></movie>")
        (movie_dir / "Movie-poster.jpg").write_bytes(b"poster")
        # This file has illegal ':' character
        (movie_dir / "Movie : Special-landscape.jpg").write_bytes(b"bad")

        from personalscraper.verify.checker import MediaChecker

        checker = MediaChecker(NamingPatterns(), test_config)
        results = checker.check_movie(movie_dir)

        ntfs_check = next((r for r in results if r.name == "ntfs_safe_names"), None)
        assert ntfs_check is not None, "ntfs_safe_names check should exist"
        assert ntfs_check.passed is False
        assert ":" in ntfs_check.message

    def test_clean_names_pass_check(self, tmp_path: Path, test_config: Config) -> None:
        """Files with NTFS-safe names should pass the check."""
        movie_dir = tmp_path / "Movie (2025)"
        movie_dir.mkdir()
        (movie_dir / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie_dir / "Movie.nfo").write_text("<movie><title>Movie</title></movie>")
        (movie_dir / "Movie-poster.jpg").write_bytes(b"poster")

        from personalscraper.verify.checker import MediaChecker

        checker = MediaChecker(NamingPatterns(), test_config)
        results = checker.check_movie(movie_dir)

        ntfs_check = next((r for r in results if r.name == "ntfs_safe_names"), None)
        assert ntfs_check is not None
        assert ntfs_check.passed is True

    def test_tvshow_with_colon_in_nfo_fails(self, tmp_path: Path, test_config: Config) -> None:
        """TV show with ':' in a filename should also fail."""
        show_dir = tmp_path / "Show (2025)"
        show_dir.mkdir()
        (show_dir / "tvshow.nfo").write_text("<tvshow><title>Show</title></tvshow>")
        (show_dir / "poster.jpg").write_bytes(b"poster")
        season_dir = show_dir / "Saison 01"
        season_dir.mkdir()
        (season_dir / "S01E01 - Title.mkv").write_bytes(b"\x00" * 1000)
        # Illegal file
        (season_dir / "S01E01 : Title.nfo").write_bytes(b"bad_nfo")

        from personalscraper.verify.checker import MediaChecker

        checker = MediaChecker(NamingPatterns(), test_config)
        results = checker.check_tvshow(show_dir)

        ntfs_check = next((r for r in results if r.name == "ntfs_safe_names"), None)
        assert ntfs_check is not None
        assert ntfs_check.passed is False


# ---------------------------------------------------------------------------
# Stray root video check (Bug 2)
# ---------------------------------------------------------------------------


class TestRootVideoCheck:
    """Tests for the stray root-level video check in check_tvshow.

    Reproduces Bug 2: a TV show with tvshow.nfo plus .mkv at folder root
    (not inside Saison XX/) should fail verification so dispatch is blocked.
    """

    def test_root_mkv_beside_a_placed_episode_is_a_warning(self, checker: MediaChecker, test_config: Config) -> None:
        """A stray .mkv at the root of a staged show whose Saison XX/ is valid is said: the filing leaves it there."""
        test_config.paths.staging_dir.mkdir(parents=True, exist_ok=True)
        d = _make_tvshow_dir(test_config.paths.staging_dir)
        # Drop a stray .mkv at root level (simulates new episode not yet organized)
        (d / "The.Boys.S05E03.2160p.mkv").write_bytes(b"\x00" * 1024)

        results = checker.check_tvshow(d)
        root_check = next((r for r in results if r.name == "root_video_files"), None)
        assert root_check is not None, "root_video_files check should be present"
        assert root_check.passed is False
        assert root_check.severity == Severity.WARNING
        assert "The.Boys.S05E03.2160p.mkv" in root_check.message

    def test_root_mkv_blocks_a_show_with_no_episode_placed(self, checker: MediaChecker, tmp_path: Path) -> None:
        """With no episode in a season folder, the filing would take the stray .mkv: the show is blocked."""
        d = _make_tvshow_dir(tmp_path)
        for video in d.glob("*/*.mkv"):
            video.unlink()
        (d / "The.Boys.S05E03.2160p.mkv").write_bytes(b"\x00" * 1024)

        root_check = next(r for r in checker.check_tvshow(d) if r.name == "root_video_files")
        assert (root_check.passed, root_check.severity) == (False, Severity.ERROR)

    def test_multiple_root_mkvs_blocked(self, checker: MediaChecker, tmp_path: Path) -> None:
        """Multiple stray .mkv files at root are all reported."""
        d = _make_tvshow_dir(tmp_path)
        (d / "Show.S05E03.4k.mkv").write_bytes(b"\x00" * 1024)
        (d / "Show.S05E03.1080p.mkv").write_bytes(b"\x00" * 512)

        results = checker.check_tvshow(d)
        root_check = next((r for r in results if r.name == "root_video_files"), None)
        assert root_check is not None
        assert root_check.passed is False

    def test_no_root_video_passes(self, checker: MediaChecker, tmp_path: Path) -> None:
        """A clean tvshow with no root video files passes the check."""
        d = _make_tvshow_dir(tmp_path)

        results = checker.check_tvshow(d)
        root_check = next((r for r in results if r.name == "root_video_files"), None)
        assert root_check is not None, "root_video_files check should always be present"
        assert root_check.passed is True

    def test_root_video_check_only_when_nfo_exists(self, checker: MediaChecker, tmp_path: Path) -> None:
        """The root_video_files check is only applied when tvshow.nfo exists."""
        d = tmp_path / "Show (2025)"
        d.mkdir()
        # No tvshow.nfo — show not yet scraped
        season = d / "Saison 01"
        season.mkdir()
        (season / "S01E01 - Pilot.mkv").write_bytes(b"\x00" * 1024)
        # Root video without NFO — should NOT block (scraper handles it)
        (d / "Show.S01E02.mkv").write_bytes(b"\x00" * 1024)

        results = checker.check_tvshow(d)
        root_check = next((r for r in results if r.name == "root_video_files"), None)
        # Either the check is absent or passes when there's no tvshow.nfo
        if root_check is not None:
            assert root_check.passed is True

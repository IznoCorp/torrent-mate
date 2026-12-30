"""Tests for personalscraper.sorter.file_type — FileType enum and detection."""

from pathlib import Path

import pytest

from personalscraper.core.media_types import FileType
from personalscraper.sorter.file_type import (
    _has_tvshow_markers,
    detect_dir_type,
    detect_file_type,
)

# --- FileType enum ---


class TestFileType:
    """FileType enum basic properties."""

    def test_all_types_exist(self):
        """All 6 expected types are defined."""
        expected = {"movie", "tvshow", "ebook", "audio", "app", "other"}
        assert {ft.value for ft in FileType} == expected


# --- detect_file_type ---


class TestDetectFileType:
    """Extension-based file type detection."""

    @pytest.mark.parametrize("ext", ["mkv", "mp4", "avi", "mov", "wmv", "flv", "webm", "m4v", "ts"])
    def test_video_without_markers_is_movie(self, ext):
        """Video files without S/E markers are classified as MOVIE."""
        assert detect_file_type(Path(f"Your.Friends.H265-TFA.{ext}")) == FileType.MOVIE

    @pytest.mark.parametrize(
        "name",
        [
            "Shrinking.S03.MULTi.1080p.mkv",
            "The.Boys.S05E01.MULTi.1080p.mkv",
            "show.1x04.episode.mkv",
            "Show.Saison.3.MULTi.mkv",
            "Show.Season.2.1080p.mkv",
            "show.s01e04.mkv",
        ],
    )
    def test_video_with_markers_is_tvshow(self, name):
        """Video files with season/episode markers are classified as TVSHOW."""
        assert detect_file_type(Path(name)) == FileType.TVSHOW

    @pytest.mark.parametrize("ext", ["pdf", "epub", "mobi", "azw3", "cbz", "cbr"])
    def test_ebook_extensions(self, ext):
        """Ebook extensions are classified as EBOOK."""
        assert detect_file_type(Path(f"book.{ext}")) == FileType.EBOOK

    @pytest.mark.parametrize("ext", ["mp3", "flac", "ogg", "m4a", "m4b", "opus"])
    def test_audio_extensions(self, ext):
        """Audio extensions are classified as AUDIO."""
        assert detect_file_type(Path(f"track.{ext}")) == FileType.AUDIO

    @pytest.mark.parametrize("ext", ["exe", "msi", "dmg", "pkg", "apk"])
    def test_app_extensions(self, ext):
        """App/installer extensions are classified as APP."""
        assert detect_file_type(Path(f"setup.{ext}")) == FileType.APP

    @pytest.mark.parametrize("ext", ["nfo", "txt", "jpg", "png", "srt", "sub"])
    def test_unknown_extensions_are_other(self, ext):
        """Extensions not in any category are classified as OTHER."""
        assert detect_file_type(Path(f"file.{ext}")) == FileType.OTHER

    def test_no_extension_is_other(self):
        """Files without extension are classified as OTHER."""
        assert detect_file_type(Path("README")) == FileType.OTHER

    @pytest.mark.parametrize(
        "name",
        [
            # The Holy Boy (2025), grabbed as a movie on 2026-12-12: the release group
            # « 9minus5in » carries an ``s5`` the bare season arm read as a season pack.
            "The.Holy.Boy.2025.1080p.web.h264-9minus5in.mkv",
            # The audio token ``DTS5.1`` carries an ``S5`` the same way.
            "Alien.1979.1080p.BluRay.DTS5.1.x264-GRP.mkv",
            # A resolution ``1920x1080`` carries a ``20x108`` the NxNN arm read as an episode.
            "Movie.2020.1920x1080.mkv",
        ],
    )
    def test_marker_inside_a_word_is_not_a_tvshow(self, name):
        """A season or episode marker glued inside another token is not a marker."""
        assert detect_file_type(Path(name)) == FileType.MOVIE

    @pytest.mark.parametrize(
        "name",
        [
            "S01E01.mkv",
            "Show_S01E01.mkv",
            "Show - S01E01.mkv",
            "[Grp] Show (S01).mkv",
            "Show.S01E04v2.mkv",
            "Show.1x04v2.mkv",
            "Show.1x04x05.mkv",
            "Show.1x04E05.mkv",
            "Show.1x04-1x05.mkv",
            "[Grp] Show - 1x04 [1080p].mkv",
        ],
    )
    def test_marker_at_the_start_of_a_token_is_a_tvshow(self, name):
        """A marker that starts a token stays a marker, whatever follows it."""
        assert detect_file_type(Path(name)) == FileType.TVSHOW

    def test_case_insensitive_extension(self):
        """Extension matching is case-insensitive."""
        assert detect_file_type(Path("movie.MKV")) == FileType.MOVIE
        assert detect_file_type(Path("book.EPUB")) == FileType.EBOOK


# --- _has_tvshow_markers ---


class TestHasTvshowMarkers:
    """TV show pattern detection in filenames."""

    @pytest.mark.parametrize(
        "name,expected",
        [
            ("Show.S01E04.1080p.mkv", True),
            ("Show.s03.MULTi.mkv", True),
            ("Show.1x04.mkv", True),
            ("Show.Saison.1.mkv", True),
            ("Show.Season.2.mkv", True),
            ("Show.S01-S08.Complete.mkv", True),
            ("Movie.2024.1080p.mkv", False),
            ("Your.Friends.H265.mkv", False),
        ],
    )
    def test_tvshow_marker_detection(self, name, expected):
        """Detects various TV show naming conventions."""
        assert _has_tvshow_markers(name) is expected


# --- detect_dir_type ---


class TestDetectDirType:
    """Directory type detection via name and children."""

    def test_dir_name_with_tvshow_markers(self, tmp_path):
        """Directory name containing S01E04 is TVSHOW without checking children."""
        d = tmp_path / "Shrinking.S03.MULTi.1080p"
        d.mkdir()
        assert detect_dir_type(d) == FileType.TVSHOW

    def test_dir_with_movie_files(self, tmp_path):
        """Directory containing only video files without markers is MOVIE."""
        d = tmp_path / "Some.Movie.2024"
        d.mkdir()
        (d / "movie.mkv").touch()
        (d / "movie.nfo").touch()  # OTHER, ignored in vote
        assert detect_dir_type(d) == FileType.MOVIE

    def test_dir_with_tvshow_files(self, tmp_path):
        """Directory with episode files is TVSHOW."""
        d = tmp_path / "SomeShow"
        d.mkdir()
        (d / "Show.S01E01.mkv").touch()
        (d / "Show.S01E02.mkv").touch()
        assert detect_dir_type(d) == FileType.TVSHOW

    def test_empty_dir_is_other(self, tmp_path):
        """Empty directories are classified as OTHER."""
        d = tmp_path / "empty"
        d.mkdir()
        assert detect_dir_type(d) == FileType.OTHER

    def test_dir_with_only_nfo_is_other(self, tmp_path):
        """Directory with only non-sortable files is OTHER."""
        d = tmp_path / "nfo_only"
        d.mkdir()
        (d / "info.nfo").touch()
        (d / "poster.jpg").touch()
        assert detect_dir_type(d) == FileType.OTHER

    def test_dir_with_audio_files(self, tmp_path):
        """Directory with audio files is AUDIO."""
        d = tmp_path / "audiobook"
        d.mkdir()
        (d / "chapter1.mp3").touch()
        (d / "chapter2.mp3").touch()
        assert detect_dir_type(d) == FileType.AUDIO

    def test_majority_vote_movie_wins(self, tmp_path):
        """Majority vote picks the most common type among children."""
        d = tmp_path / "mixed"
        d.mkdir()
        (d / "movie1.mkv").touch()
        (d / "movie2.mkv").touch()
        (d / "bonus.S01E01.mkv").touch()  # 1 TVSHOW vs 2 MOVIE
        assert detect_dir_type(d) == FileType.MOVIE

    def test_dir_holding_only_season_subdir_is_tvshow(self, tmp_path):
        """A show folder whose only child is a ``Saison 1/`` folder of episodes is TVSHOW.

        Regression: the torrent folder "Star Trek Strange New Worlds" has no direct
        video child and no marker in its own name, so it typed OTHER and was stranded
        in 098-AUTRES with its season folder, never scraped.
        """
        d = tmp_path / "Star Trek Strange New Worlds"
        season = d / "Saison 1"
        season.mkdir(parents=True)
        (season / "Star.Trek.Strange.New.Worlds.S01E01.MULTi.1080p.mkv").touch()
        (season / "Star.Trek.Strange.New.Worlds.S01E02.MULTi.1080p.mkv").touch()
        assert detect_dir_type(d) == FileType.TVSHOW

    def test_dir_holding_only_plain_subdir_is_other(self, tmp_path):
        """A folder whose only child is a non-season subfolder of videos stays OTHER."""
        d = tmp_path / "Some Collection"
        sub = d / "Extras"
        sub.mkdir(parents=True)
        (sub / "bonus.mkv").touch()
        assert detect_dir_type(d) == FileType.OTHER

    def test_movie_collection_with_audio_token_is_other(self, tmp_path):
        """A collection of BluRay movie releases is not a show because of ``DTS5.1``.

        Regression guard: the bare ``s<digits>`` arm of the TV marker pattern reads the
        ``S5`` of ``DTS5.1`` as a season, on the release folder name and on its file.
        """
        d = tmp_path / "Alien Quadrilogy"
        release = d / "Alien.1979.1080p.BluRay.DTS5.1.x264-GRP"
        release.mkdir(parents=True)
        (release / "Alien.1979.1080p.BluRay.DTS5.1.x264-GRP.mkv").touch()
        assert detect_dir_type(d) == FileType.OTHER

    def test_season_named_subdir_of_movies_is_other(self, tmp_path):
        """A season-named subfolder holding movie files (no episode marker) stays OTHER."""
        d = tmp_path / "Collection"
        sub = d / "Saison 1"
        sub.mkdir(parents=True)
        (sub / "Movie.2020.1080p.mkv").touch()
        assert detect_dir_type(d) == FileType.OTHER

    def test_archive_only_movie_release_is_movie(self, tmp_path):
        """A RAR-packed scene movie release (no direct video child) is MOVIE, not OTHER.

        Regression (operator report): the real video is inside a multi-part RAR set,
        so extension-only voting saw no video child and returned OTHER — the film was
        stranded in 098-AUTRES and never reached the Phase-3 RAR extraction (which only
        scans the movies/tvshows dirs), so it was never extracted, scraped, or
        dispatched. detect_dir_type must fall back to name-based (guessit) typing when a
        release directory holds only archive parts. Exact release name from the report.
        """
        d = tmp_path / "Remarkably.Bright.Creatures.2026.1080p.WEB.h264-EDITH"
        d.mkdir()
        (d / "edith-rbc.rar").touch()
        (d / "edith-rbc.r00").touch()
        (d / "edith-rbc.r01").touch()
        (d / "edith-rbc.nfo").touch()
        (d / "edith-rbc.sfv").touch()
        sample = d / "Sample"
        sample.mkdir()
        (sample / "edith-rbc-sample.mkv").touch()  # nested sample must not leak into the vote
        assert detect_dir_type(d) == FileType.MOVIE

    def test_archive_only_tvshow_release_is_tvshow(self, tmp_path):
        """A RAR-packed release whose name marks it as a show is TVSHOW."""
        d = tmp_path / "Some.Show.2024.S02.1080p.WEB.h264-GRP"
        d.mkdir()
        (d / "grp-show.rar").touch()
        (d / "grp-show.r00").touch()
        (d / "grp-show.sfv").touch()
        assert detect_dir_type(d) == FileType.TVSHOW

    def test_dir_with_only_non_archive_junk_stays_other(self, tmp_path):
        """A dir with only .nfo/.sfv and no archive part remains OTHER (no over-reach)."""
        d = tmp_path / "just.some.metadata"
        d.mkdir()
        (d / "info.nfo").touch()
        (d / "hashes.sfv").touch()
        assert detect_dir_type(d) == FileType.OTHER

    def test_archive_only_non_media_pack_stays_other(self, tmp_path):
        """A RAR pack with a filmish name but NO video-release token stays OTHER (AUTRES).

        Mirror over-reach guard (§méthode rule 4 arbitrage): the archive fallback must
        not route EVERY non-episode archive dir to MOVIE — a game/app RePack (no
        resolution/source/codec token) would then pollute 001-MOVIES and be scraped
        as a film. It stays OTHER (→ 098-AUTRES), where it is interactively resolvable
        if it turns out to be media. The RAR-packed MOVIE case (with a 1080p/WEB/h264
        signal) still routes to MOVIE — that path is unchanged.
        """
        d = tmp_path / "Cyberpunk.2077.Update.v2.1.RePack-FitGirl"
        d.mkdir()
        (d / "fitgirl.rar").touch()
        (d / "fitgirl.r00").touch()
        (d / "fitgirl.sfv").touch()
        assert detect_dir_type(d) == FileType.OTHER


@pytest.mark.parametrize(
    "name",
    [
        "One.Piece.E1071.VOSTFR.1080p.WEB.x264-FANSUB.mkv",
        "Les.Entrechats.Ep01-59.FRENCH.DVDRIP.x264-Casper2b.mkv",
        "[SubsPlease] Sousou no Frieren - 28 (1080p) [4A3B2C1D].mkv",
        "[SubsPlease] One Piece - 1100 (1080p) [7E9A3B4C].mkv",
        "[Erai-raws] Jujutsu Kaisen 2nd Season - 05 [1080p][Multiple Subtitle].mkv",
        "[SubsPlease] Dandadan - 05v2 (1080p).mkv",
        "[Group] Bleach - 366.mkv",
    ],
)
def test_an_episode_numbered_without_its_season_is_a_shows(name: str) -> None:
    """An anime's episode bears its number alone: it was filed with the films."""
    assert detect_file_type(Path(name)) == FileType.TVSHOW


@pytest.mark.parametrize(
    "name",
    [
        "WALL-E.2008.MULTi.1080p.mkv",
        "Apollo.13.1995.1080p.mkv",
        "Room.237.VOSTFR.1080p.mkv",
        "Star.Wars.EP05.The.Empire.Strikes.Back.1980.1080p.mkv",
        "Star.Wars.EP05.The.Empire.Strikes.Back.1080p.mkv",
        "Star Wars - E04 - A New Hope 1977.mkv",
        "[Group] Ocean's - 11 (2001) [1080p].mkv",
        "[Group] Your Name - 2016 [1080p].mkv",
        "[Group] Detective Conan Movie - 05 [BD].mkv",
        "[Group] Akira (1988) [1080p][E1071F2C].mkv",
        "[Group] Evangelion - 3.0 [1080p].mkv",
        "S.W.A.T.2003.1080p.E-AC3.mkv",
    ],
)
def test_a_film_with_a_number_stays_a_film(name: str) -> None:
    """A year, a title's number, a numbered film and a checksum are no episode."""
    assert detect_file_type(Path(name)) == FileType.MOVIE


@pytest.mark.parametrize(
    ("folder", "file", "expected"),
    [
        ("[Team] Berserk - 41 (Digital)", "Berserk 41.cbz", FileType.EBOOK),
        ("[Team] One Piece - 1100 (Digital)", "One Piece 1100.epub", FileType.EBOOK),
        ("Bone.Thugs-N-Harmony-E1999.Eternal.1995.FLAC", "01 - Da Introduction.flac", FileType.AUDIO),
        ("Artist.E404.2018.FLAC", "01 - Song.flac", FileType.AUDIO),
        ("[SubsPlease] Sousou no Frieren - 28 (1080p)", "video.mkv", FileType.TVSHOW),
        ("One.Piece.E1071.VOSTFR.1080p.WEB.x264-FANSUB", "video.mkv", FileType.TVSHOW),
        ("Star.Wars.EP05.The.Empire.Strikes.Back.1980.1080p", "video.mkv", FileType.MOVIE),
        ("One.Piece.E1071.VOSTFR.1080p.WEB.x264-FANSUB", "video.r00", FileType.TVSHOW),
    ],
)
def test_a_folders_number_is_an_episodes_only_when_it_holds_videos(
    tmp_path: Path, folder: str, file: str, expected: FileType
) -> None:
    """A manga's volume and an album bear a number too: what the folder holds is read first."""
    release = tmp_path / folder
    release.mkdir()
    (release / file).touch()
    assert detect_dir_type(release) == expected

"""Tests for personalscraper.maintenance.disk_cleaner — library cleanup."""

from pathlib import Path
from typing import Any

import pytest

from personalscraper.conf.environment import Environment
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.maintenance.disk_cleaner import CleanResult
from personalscraper.maintenance.disk_cleaner import clean_library as _clean_library
from tests._destruction_journal import RecordingJournal
from tests._media_files import write_placeholder_media
from tests.fixtures.config import CANONICAL_STAGING_DIRS


def clean_library(config: Config, **kwargs: Any) -> CleanResult:
    """Run the cleaner with a recording journal, as its composition root hands it one.

    Args:
        config: The configuration.
        **kwargs: The cleaner's own arguments; ``journal`` overrides the recorder.

    Returns:
        The cleaner's result.
    """
    kwargs.setdefault("journal", RecordingJournal())
    return _clean_library(config, **kwargs)


def _make_v15_config(
    disk_path: Path,
    disk_id: str,
    folder_name: str,
    category_id: str,
    tmp_path: Path,
) -> Config:
    """Create a minimal V15 Config for a single disk/category."""
    disk_cfg = DiskConfig(id=disk_id, path=disk_path, categories=[category_id])
    return Config(
        paths=PathConfig(
            torrent_complete_dir=tmp_path / "torrents",
            staging_dir=tmp_path / "staging",
            data_dir=tmp_path / ".data",
        ),
        disks=[disk_cfg],
        categories={category_id: CategoryConfig(folder_name=folder_name)},
        staging_dirs=CANONICAL_STAGING_DIRS,
    )


class TestCleanActors:
    """Tests for .actors/ directory removal."""

    def test_actors_removed_on_apply(self, tmp_path: Path) -> None:
        """--apply should delete .actors/ directories."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        actors = movie / ".actors"
        actors.mkdir(parents=True)
        (actors / "Actor.jpg").write_bytes(b"\x00" * 100)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="actors")

        assert not actors.exists()
        assert result.deleted_count > 0

    def test_actors_kept_on_dry_run(self, tmp_path: Path) -> None:
        """Dry-run should NOT delete .actors/ directories."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        actors = movie / ".actors"
        actors.mkdir(parents=True)
        (actors / "Actor.jpg").write_bytes(b"\x00" * 100)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=False, only="actors")

        assert actors.exists()
        assert result.deleted_count > 0  # counted but not deleted
        assert result.dry_run is True

    def test_dry_run_answers_without_a_journal(self, tmp_path: Path) -> None:
        """A preview destroys nothing, so it needs no journal: a folder and a file are counted, none refused."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        (movie / ".actors").mkdir(parents=True)
        (movie / ".DS_Store").write_bytes(b"x")
        journal = RecordingJournal(reachable=False)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=False, journal=journal)

        assert (result.deleted_count, result.error_count, journal.rows) == (2, 0, [])

    def test_ntfs_error_continues(self, tmp_path: Path, monkeypatch) -> None:
        """NTFS deletion failure should log error and continue.

        Hooks the project's custom recursive remover (``_scandir_rmtree``)
        because the cleaner switched away from ``shutil.rmtree`` to handle
        NFC/NFD ghost dirents — see fix(library-clean) commit history.
        """
        from personalscraper.indexer import deletion as _dc

        disk = tmp_path / "medias"
        movie1 = disk / "films" / "Movie1 (2024)" / ".actors"
        movie2 = disk / "films" / "Movie2 (2024)" / ".actors"
        movie1.mkdir(parents=True)
        movie2.mkdir(parents=True)
        (movie1 / "a.jpg").write_bytes(b"\x00")
        (movie2 / "b.jpg").write_bytes(b"\x00")

        call_count = 0
        original = _dc._scandir_rmtree

        def flaky(path, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise OSError("NTFS permission denied")
            original(path, *args, **kwargs)

        monkeypatch.setattr(_dc, "_scandir_rmtree", flaky)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="actors")

        # First deletion failed, second succeeded.
        assert result.error_count == 1
        assert result.deleted_count == 1


class TestCleanEmpty:
    """Tests for empty directory removal."""

    def test_empty_dirs_removed(self, tmp_path: Path) -> None:
        """Empty directories should be removed on apply."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        movie.mkdir(parents=True)
        (movie / "movie.mkv").write_bytes(b"\x00" * 1000)
        empty = movie / "Subs"
        empty.mkdir()

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        clean_library(config, apply=True, only="empty")

        assert not empty.exists()
        assert movie.exists()  # parent not deleted

    def test_release_group_empty_dirs_removed(self, tmp_path: Path) -> None:
        """Empty release-group artifact directories should be removed."""
        disk = tmp_path / "medias"
        show = disk / "series" / "Show (2024)"
        show.mkdir(parents=True)
        (show / "tvshow.nfo").write_text("<tvshow/>")
        artifact = show / "Show.S01E01.1080p.WEB-DL.H264-GROUP"
        artifact.mkdir()  # empty

        config = _make_v15_config(disk, "disk1", "series", "tv_shows", tmp_path)
        clean_library(config, apply=True, only="release")

        assert not artifact.exists()


class TestCleanJunk:
    """Tests for junk file removal."""

    def test_ds_store_removed(self, tmp_path: Path) -> None:
        """.DS_Store should be removed on apply."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        movie.mkdir(parents=True)
        (movie / "movie.mkv").write_bytes(b"\x00" * 1000)
        ds = movie / ".DS_Store"
        ds.write_bytes(b"\x00")

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="junk")

        assert not ds.exists()
        assert result.deleted_count == 1

    def test_thumbs_db_and_desktop_ini(self, tmp_path: Path) -> None:
        """Thumbs.db and desktop.ini should be removed."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        movie.mkdir(parents=True)
        (movie / "movie.mkv").write_bytes(b"\x00")
        (movie / "Thumbs.db").write_bytes(b"\x00")
        (movie / "desktop.ini").write_text("[ViewState]")

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="junk")

        assert not (movie / "Thumbs.db").exists()
        assert not (movie / "desktop.ini").exists()
        assert result.deleted_count == 2


class TestCleanAll:
    """Tests for full cleanup (no --only filter)."""

    def test_all_targets_cleaned(self, tmp_path: Path) -> None:
        """Without --only, all cleanup targets should be processed."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        movie.mkdir(parents=True)
        (movie / "movie.mkv").write_bytes(b"\x00" * 1000)
        (movie / ".actors").mkdir()
        (movie / ".actors" / "a.jpg").write_bytes(b"\x00")
        (movie / ".DS_Store").write_bytes(b"\x00")
        (movie / "empty_dir").mkdir()

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only=None)

        assert not (movie / ".actors").exists()
        assert not (movie / ".DS_Store").exists()
        assert not (movie / "empty_dir").exists()
        assert result.deleted_count == 3

    def test_disk_filter(self, tmp_path: Path) -> None:
        """Disk filter should limit cleanup to one disk."""
        disk1 = tmp_path / "d1" / "medias"
        disk2 = tmp_path / "d2" / "medias"
        m1 = disk1 / "films" / "M1 (2024)"
        m2 = disk2 / "films" / "M2 (2024)"
        m1.mkdir(parents=True)
        m2.mkdir(parents=True)
        (m1 / ".actors").mkdir()
        (m2 / ".actors").mkdir()

        config = Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "torrents",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[
                DiskConfig(id="disk1", path=disk1, categories=["movies"]),
                DiskConfig(id="disk2", path=disk2, categories=["movies"]),
            ],
            categories={"movies": CategoryConfig(folder_name="films")},
            staging_dirs=CANONICAL_STAGING_DIRS,
        )
        clean_library(config, apply=True, only="actors", disk_filter="disk1")

        assert not (m1 / ".actors").exists()
        assert (m2 / ".actors").exists()  # untouched


class TestCleanFilters:
    """Tests for filter handling and edge cases in ``clean_library``."""

    def test_disk_not_mounted_skipped(self, tmp_path: Path) -> None:
        """Non-existent disk path should be skipped with a warning, not raise."""
        missing_disk = tmp_path / "nonexistent_disk"
        config = _make_v15_config(missing_disk, "diskx", "films", "movies", tmp_path)

        result = clean_library(config, apply=False, only="actors")

        # No work to do but no failure either.
        assert result.deleted_count == 0
        assert result.error_count == 0

    def test_category_filter_skips_other_categories(self, tmp_path: Path) -> None:
        """``category_filter`` should restrict cleanup to the named category."""
        disk_path = tmp_path / "medias"
        # Two categories on the same disk: only ``movies`` should be cleaned.
        movies_actors = disk_path / "films" / "Movie (2024)" / ".actors"
        shows_actors = disk_path / "series" / "Show (2024)" / ".actors"
        movies_actors.mkdir(parents=True)
        shows_actors.mkdir(parents=True)
        (movies_actors / "a.jpg").write_bytes(b"\x00")
        (shows_actors / "b.jpg").write_bytes(b"\x00")

        disk_cfg = DiskConfig(id="disk1", path=disk_path, categories=["movies", "tv_shows"])
        config = Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "torrents",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[disk_cfg],
            categories={
                "movies": CategoryConfig(folder_name="films"),
                "tv_shows": CategoryConfig(folder_name="series"),
            },
            staging_dirs=CANONICAL_STAGING_DIRS,
        )
        clean_library(config, apply=True, only="actors", category_filter="movies")

        assert not movies_actors.exists()
        assert shows_actors.exists()

    def test_category_dir_missing_skipped(self, tmp_path: Path) -> None:
        """If the category directory doesn't exist, cleanup skips it silently."""
        disk_path = tmp_path / "medias"
        disk_path.mkdir(parents=True)  # disk exists, but no ``films/`` inside.

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=False, only="actors")

        assert result.deleted_count == 0
        assert result.error_count == 0

    def test_hidden_dir_in_category_skipped(self, tmp_path: Path) -> None:
        """Media directories starting with '.' should be skipped (e.g. ``.Trash``)."""
        disk_path = tmp_path / "medias"
        category = disk_path / "films"
        category.mkdir(parents=True)
        # A hidden subdirectory like ``.Trash``: would otherwise look "empty"
        # but the loop skips anything starting with '.'.
        hidden = category / ".Trash"
        hidden.mkdir()

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        clean_library(config, apply=True, only="empty")

        assert hidden.exists()  # still there

    def test_unlistable_media_dir_records_error(self, tmp_path: Path, monkeypatch) -> None:
        """OSError when listing a media directory should be recorded as an error."""
        from personalscraper.maintenance import disk_cleaner as _dc

        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Movie (2024)"
        movie.mkdir(parents=True)

        original_iterdir = Path.iterdir

        def flaky_iterdir(self):
            # Raise only for the media_dir itself, not the category listing.
            if self == movie:
                raise OSError("permission denied")
            return original_iterdir(self)

        monkeypatch.setattr(_dc.Path, "iterdir", flaky_iterdir)

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="actors")

        assert result.error_count == 1
        assert any("Cannot list directory" in e for e in result.errors)


class TestCleanOrphans:
    """Tests for ``--only orphans`` mode."""

    def test_orphan_dir_deleted(self, tmp_path: Path) -> None:
        """A non-empty release dir without any main video should be deleted."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Ghost Movie (2024)"
        movie.mkdir(parents=True)
        # Residue: NFO + actors but no main video file.
        (movie / "movie.nfo").write_text("<movie/>")
        (movie / ".actors").mkdir()
        (movie / ".actors" / "Actor.jpg").write_bytes(b"\x00")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert not movie.exists()
        assert result.deleted_count == 1

    def test_orphan_dry_run_keeps_dir(self, tmp_path: Path) -> None:
        """Dry-run on orphans must not delete anything."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Ghost Movie (2024)"
        movie.mkdir(parents=True)
        (movie / "movie.nfo").write_text("<movie/>")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=False, only="orphans")

        assert movie.exists()
        assert result.deleted_count == 1  # would-delete count
        assert result.dry_run is True

    def test_orphan_with_main_video_kept(self, tmp_path: Path) -> None:
        """A release dir that contains a substantial video must be preserved."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Real Movie (2024)"
        movie.mkdir(parents=True)
        write_placeholder_media(movie / "movie.mkv", 51 * 1024 * 1024)  # >50 MB
        (movie / "movie.nfo").write_text("<movie/>")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert movie.exists()
        assert result.deleted_count == 0

    def test_orphan_empty_dir_skipped(self, tmp_path: Path) -> None:
        """Truly empty dirs are out of scope for orphans (handled by ``empty`` mode)."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Empty (2024)"
        movie.mkdir(parents=True)  # nothing inside

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        # Empty dir not counted as orphan; orphan mode leaves it alone.
        assert movie.exists()
        assert result.deleted_count == 0

    def test_orphan_with_only_trailer_is_deleted(self, tmp_path: Path) -> None:
        """A release dir with just a trailer/sample video is still an orphan."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Trailer Only (2024)"
        movie.mkdir(parents=True)
        # Trailer marker in stem demotes it from "main video".
        write_placeholder_media(movie / "Trailer Only-trailer.mp4", 60 * 1024 * 1024)
        (movie / "movie.nfo").write_text("<movie/>")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert not movie.exists()
        assert result.deleted_count == 1

    def test_orphan_main_video_in_season_dir(self, tmp_path: Path) -> None:
        """TV shows with episodes inside ``Saison 01/`` count as having a main video."""
        disk_path = tmp_path / "medias"
        show = disk_path / "series" / "Show (2024)"
        season = show / "Saison 01"
        season.mkdir(parents=True)
        write_placeholder_media(season / "S01E01.mkv", 60 * 1024 * 1024)
        (show / "tvshow.nfo").write_text("<tvshow/>")

        config = _make_v15_config(disk_path, "disk1", "series", "tv_shows", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert show.exists()
        assert result.deleted_count == 0

    def test_orphan_small_video_is_kept(self, tmp_path: Path) -> None:
        """A small video is still the folder's film: size decides nothing, the folder stays.

        Reversed by row 662 (auditor ruling Q2): this pinned a 1 KB video as « no main video »,
        so a short film, or a low-bitrate episode, made its folder an orphan to delete.
        """
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Tiny (2024)"
        movie.mkdir(parents=True)
        (movie / "tiny.mkv").write_bytes(b"\x00" * 1024)  # 1 KB
        (movie / "movie.nfo").write_text("<movie/>")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert (movie / "tiny.mkv").is_file()
        assert result.deleted_count == 0

    @pytest.mark.parametrize(
        ("folder", "video"),
        [("Extraction (2020)", "Extraction.mkv"), ("Extra Ordinary (2019)", "Extra Ordinary (2019).mkv")],
    )
    def test_a_film_whose_name_holds_a_marker_inside_a_word_is_kept(
        self, tmp_path: Path, folder: str, video: str
    ) -> None:
        """A marker counts only as the whole stem or its final token: « Extraction » holds its film."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / folder
        movie.mkdir(parents=True)
        (movie / video).write_bytes(b"\x00" * 1024)
        (movie / "movie.nfo").write_text("<movie/>")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert (movie / video).is_file()
        assert result.deleted_count == 0

    def test_a_folder_holding_only_a_sample_is_an_orphan(self, tmp_path: Path) -> None:
        """A video whose whole stem is a marker (« sample.mkv ») is no main video: the folder is an orphan."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Sample Only (2024)"
        movie.mkdir(parents=True)
        (movie / "sample.mkv").write_bytes(b"\x00" * 1024)
        (movie / "movie.nfo").write_text("<movie/>")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert not movie.exists()
        assert result.deleted_count == 1

    @pytest.mark.parametrize(
        ("folder", "video"),
        [
            ("Extra (2019)", "Extra.mkv"),
            ("The Sample (2012)", "The Sample.mkv"),
            ("Show (2020)", "Show.S01E03.The.Trailer.mkv"),
            ("Teaser (2021)", "Teaser (2021)-teaser.mkv"),
        ],
    )
    def test_a_full_size_video_named_as_residue_keeps_its_folder(self, tmp_path: Path, folder: str, video: str) -> None:
        """A name ending in extra, sample, trailer or teaser is residue only under the sample size.

        Before: the name alone decided, and the folder went with the only copy of its film.
        """
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / folder
        movie.mkdir(parents=True)
        write_placeholder_media(movie / video, 700 * 1024 * 1024)
        (movie / "movie.nfo").write_text("<movie/>")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert (movie / video).is_file()
        assert result.deleted_count == 0

    def test_the_sample_size_itself_keeps_the_folder(self, tmp_path: Path) -> None:
        """The bound: a video named « sample » weighing exactly the threshold is no residue."""
        from personalscraper.core.media_types import SAMPLE_MAX_BYTES
        from personalscraper.maintenance import disk_cleaner as _dc

        at, under = tmp_path / "At (2020)", tmp_path / "Under (2020)"
        for folder, name, size in (
            (at, "At-sample.mkv", SAMPLE_MAX_BYTES),
            (under, "Under-sample.mkv", SAMPLE_MAX_BYTES - 1),
        ):
            folder.mkdir()
            write_placeholder_media(folder / name, size)

        assert _dc._has_main_video(at) is True
        assert _dc._has_main_video(under) is False

    def test_a_video_named_as_residue_whose_size_cannot_be_read_keeps_its_folder(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """An unknown size is kept: the folder of a « …-trailer.mp4 » that cannot be stat'ed is no orphan."""
        from personalscraper.maintenance import disk_cleaner as _dc

        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Unread (2024)"
        movie.mkdir(parents=True)
        trailer = movie / "Unread (2024)-trailer.mp4"
        trailer.write_bytes(b"\x00" * 1024)
        (movie / "movie.nfo").write_text("<movie/>")
        real_stat = Path.stat
        calls = {"n": 0}

        def flaky(self, *args, **kwargs):
            # The entry's type is read first (kept working); its size, the second read, fails.
            if self == trailer:
                calls["n"] += 1
                if calls["n"] > 1:
                    raise OSError("ghost size")
            return real_stat(self, *args, **kwargs)

        monkeypatch.setattr(_dc.Path, "stat", flaky)
        assert _dc._has_main_video(movie) is True
        assert calls["n"] == 2

    def test_a_small_trailer_beside_its_nfo_alone_is_still_an_orphan(self, tmp_path: Path) -> None:
        """« …-trailer.mp4 » ends on its marker and weighs a clip: beside an NFO alone it is still no film."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Trailer Only (2024)"
        movie.mkdir(parents=True)
        (movie / "Trailer Only (2024)-trailer.mp4").write_bytes(b"\x00" * 1024)
        (movie / "movie.nfo").write_text("<movie/>")

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert not movie.exists()
        assert result.deleted_count == 1

    @pytest.mark.parametrize(
        ("category", "folder", "content"),
        [
            ("films", "Movie (2010)", "CD1/movie.avi"),
            ("films", "Disc (2012)", "BDMV/STREAM/00001.m2ts"),
            ("films", "Dvd (2005)", "VIDEO_TS/VTS_01_1.VOB"),
            ("films", "Image (2008)", "Image (2008).iso"),
            ("series", "Game Of Thrones (2011)", "Game Of Thrones S01 MULTi [1080p] BluRay x264-PopHD/S01E01.mkv"),
        ],
    )
    def test_a_folder_holding_anything_but_known_residue_is_kept(
        self, tmp_path: Path, category: str, folder: str, content: str
    ) -> None:
        """An orphan only when the whole subtree is read as residue: any other kind, at any depth, keeps it.

        A film split in ``CD1/``, a Blu-ray or DVD structure, a disc image, a show whose episodes sit in a
        release-named folder: each holds the medium, beside its NFO (row 697).
        """
        disk_path = tmp_path / "medias"
        media = disk_path / category / folder
        kept = media / content
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b"\x00" * 1024)
        (media / "movie.nfo").write_text("<movie/>")

        kind = "movies" if category == "films" else "tv_shows"
        config = _make_v15_config(disk_path, "disk1", category, kind, tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert kept.is_file()
        assert result.deleted_count == 0

    def test_a_folder_holding_a_subfolder_that_cannot_be_listed_is_kept(self, tmp_path: Path) -> None:
        """A subfolder that cannot be listed may hold the medium: unknown is never orphan (row 697)."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Locked (2020)"
        locked = movie / "extras"
        locked.mkdir(parents=True)
        (movie / "movie.nfo").write_text("<movie/>")
        locked.chmod(0)
        try:
            config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
            result = clean_library(config, apply=True, only="orphans")
        finally:
            locked.chmod(0o755)

        assert (movie / "movie.nfo").is_file()
        assert result.deleted_count == 0

    def test_a_folder_of_residue_at_every_depth_is_an_orphan(self, tmp_path: Path) -> None:
        """NFO, artwork, subtitles, text and a trailer, at the root and in subfolders: what a lost film leaves."""
        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Gone (2019)"
        (movie / ".actors").mkdir(parents=True)
        (movie / "Subs").mkdir()
        (movie / "movie.nfo").write_text("<movie/>")
        (movie / "poster.jpg").write_bytes(b"\xff\xd8")
        (movie / ".actors" / "Some_Actor.jpg").write_bytes(b"\xff\xd8")
        (movie / "Subs" / "Gone.fr.srt").write_text("1")
        (movie / "readme.txt").write_text("x")
        (movie / "Gone (2019)-trailer.mp4").write_bytes(b"\x00" * 1024)

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="orphans")

        assert not movie.exists()
        assert result.deleted_count == 1

    @pytest.mark.parametrize("where", ["root", "season"])
    def test_a_video_whose_type_cannot_be_read_keeps_its_folder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
    ) -> None:
        """A listed video whose stat fails (a macFUSE ghost dirent) is unknown, and unknown is never orphan (T-4)."""
        from personalscraper.maintenance import disk_cleaner as _dc

        disk_path = tmp_path / "medias"
        show = disk_path / "series" / "Show (2024)"
        folder = show / "Saison 01" if where == "season" else show
        folder.mkdir(parents=True)
        video = folder / "S01E01.mkv"
        video.write_bytes(b"\x00" * 1024)
        (show / "tvshow.nfo").write_text("<tvshow/>")
        original_stat = Path.stat

        def ghost_stat(self: Path, *args: Any, **kwargs: Any) -> Any:
            if self == video:
                raise FileNotFoundError(2, "No such file or directory", str(self))
            return original_stat(self, *args, **kwargs)

        monkeypatch.setattr(_dc.Path, "stat", ghost_stat)
        config = _make_v15_config(disk_path, "disk1", "series", "tv_shows", tmp_path)
        result = clean_library(config, apply=True, only="orphans")
        monkeypatch.undo()

        assert video.is_file()
        assert result.deleted_count == 0

    def test_orphan_skip_audiobook_category(self, tmp_path: Path) -> None:
        """Audiobook category is skipped by orphan mode (no video = expected)."""
        disk_path = tmp_path / "medias"
        book = disk_path / "audiobooks" / "Book"
        book.mkdir(parents=True)
        (book / "book.m4b").write_bytes(b"\x00" * 1024)

        disk_cfg = DiskConfig(id="disk1", path=disk_path, categories=["audiobooks"])
        config = Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "torrents",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[disk_cfg],
            categories={"audiobooks": CategoryConfig(folder_name="audiobooks")},
            staging_dirs=CANONICAL_STAGING_DIRS,
        )
        result = clean_library(config, apply=True, only="orphans")

        assert book.exists()
        assert result.deleted_count == 0

    def test_orphan_dry_run_names_an_unreadable_folder(self, tmp_path: Path, monkeypatch) -> None:
        """A dry run narrowed to orphans names a release folder it could not list, not silence.

        The un-narrowed dry run names it; the narrowed one must too, or a person reads « 0 items »
        for a folder nobody looked at.
        """
        from personalscraper.core.unread import Unread, UnreadReason
        from personalscraper.maintenance import disk_cleaner as _dc

        disk_path = tmp_path / "medias"
        movie = disk_path / "films" / "Locked Movie (2024)"
        movie.mkdir(parents=True)
        (movie / "movie.nfo").write_text("<movie/>")

        original_iterdir = Path.iterdir

        def flaky_iterdir(self):
            # Only the release folder itself cannot be listed.
            if self == movie:
                raise OSError("permission denied")
            return original_iterdir(self)

        monkeypatch.setattr(_dc.Path, "iterdir", flaky_iterdir)

        config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=False, only="orphans")

        assert result.deleted_count == 0
        assert Unread(str(movie), UnreadReason.FOLDER) in result.unread


class TestInternalHelpers:
    """Direct tests of internal helpers — fault paths not reachable via clean_library."""

    def test_dir_size_oserror_returns_zero(self, tmp_path: Path, monkeypatch) -> None:
        """``_dir_size`` should swallow OSError from rglob and return what was counted."""
        from personalscraper.indexer import deletion as _dc

        d = tmp_path / "d"
        d.mkdir()

        def boom(self, _pattern):
            raise OSError("rglob failed")

        monkeypatch.setattr(_dc.Path, "rglob", boom)
        # Should not raise; total stays at 0.
        assert _dc._dir_size(d) == 0

    def test_dir_size_skips_unstattable_files(self, tmp_path: Path, monkeypatch) -> None:
        """``_dir_size`` should skip files whose ``stat()`` raises OSError."""
        from personalscraper.indexer import deletion as _dc

        d = tmp_path / "d"
        d.mkdir()
        (d / "ok.txt").write_bytes(b"hi")

        original_stat = Path.stat

        def flaky_stat(self, *args, **kwargs):
            if self.name == "ok.txt":
                raise OSError("permission")
            return original_stat(self, *args, **kwargs)

        monkeypatch.setattr(_dc.Path, "stat", flaky_stat)
        assert _dc._dir_size(d) == 0

    def test_scandir_rmtree_unlinks_symlink(self, tmp_path: Path) -> None:
        """``_scandir_rmtree`` should ``unlink`` a symlink rather than recurse."""
        from personalscraper.indexer import deletion as _dc

        target = tmp_path / "target"
        target.mkdir()
        link = tmp_path / "link"
        link.symlink_to(target)

        _dc._scandir_rmtree(link)
        assert not link.exists()
        assert target.exists()  # target untouched

    def test_scandir_rmtree_unlinks_non_directory(self, tmp_path: Path) -> None:
        """``_scandir_rmtree`` should ``unlink`` a path that is not a directory."""
        from personalscraper.indexer import deletion as _dc

        f = tmp_path / "f.txt"
        f.write_bytes(b"hi")
        _dc._scandir_rmtree(f)
        assert not f.exists()

    def test_scandir_rmtree_records_ghost_filenotfound(self, tmp_path: Path, monkeypatch) -> None:
        """FileNotFoundError on unlink should be recorded as a ghost dirent."""
        import os as _os

        from personalscraper.indexer import deletion as _dc

        d = tmp_path / "d"
        d.mkdir()
        (d / "real.txt").write_bytes(b"x")

        original_unlink = _os.unlink

        def flaky_unlink(p):
            if str(p).endswith("real.txt"):
                raise FileNotFoundError("ghost")
            return original_unlink(p)

        monkeypatch.setattr(_dc.os, "unlink", flaky_unlink)

        ghosts: list[str] = []
        # Parent rmdir will then raise OSError (ENOTEMPTY) — bubble it up.
        try:
            _dc._scandir_rmtree(d, ghosts=ghosts)
        except OSError:
            pass

        assert any("real.txt" in g for g in ghosts)

    def test_scandir_rmtree_records_ghost_on_is_dir_oserror(self, tmp_path: Path, monkeypatch) -> None:
        """If ``DirEntry.is_dir`` raises OSError the entry is logged as ghost."""
        from personalscraper.indexer import deletion as _dc

        d = tmp_path / "d"
        d.mkdir()
        (d / "x").write_bytes(b"hi")

        class FlakyEntry:
            def __init__(self, real):
                self._real = real
                self.path = real.path

            def is_dir(self, follow_symlinks=False):
                raise OSError("ghost is_dir")

        original_scandir = _dc.os.scandir

        class FlakyScandir:
            def __init__(self, path):
                self._inner = original_scandir(path)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self._inner.__exit__(*_)

            def __iter__(self):
                for e in self._inner:
                    yield FlakyEntry(e)

        monkeypatch.setattr(_dc.os, "scandir", lambda p: FlakyScandir(p))

        ghosts: list[str] = []
        try:
            _dc._scandir_rmtree(d, ghosts=ghosts)
        except OSError:
            pass
        assert ghosts, "expected at least one ghost recorded"

    def test_delete_file_stat_oserror_size_zero(self, tmp_path: Path, monkeypatch) -> None:
        """File whose ``stat()`` fails is reported with size 0 but still deleted."""
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / "f.txt"
        f.write_bytes(b"hi")

        original_stat = Path.stat

        def boom(self, *args, **kwargs):
            # Only the file under test: a ``stat`` failing for every path also fails the first
            # read of the translation catalogue, which then stays empty for the whole process.
            if self == f:
                raise OSError("no stat")
            return original_stat(self, *args, **kwargs)

        monkeypatch.setattr(_dc.Path, "stat", boom)

        result = _dc.CleanResult(dry_run=False)
        # Disable outbox publish to keep this hermetic.
        monkeypatch.setattr(_dc, "_publish_deleted", lambda *a, **k: None)
        _dc._delete_file(
            f, result, dry_run=False, label="x", db_path=tmp_path / "db.sqlite", journal=RecordingJournal()
        )
        # Restore stat so the existence check below works normally.
        monkeypatch.undo()
        assert result.deleted_count == 1
        assert result.freed_bytes == 0
        assert not f.exists()

    def test_delete_file_unlink_oserror_recorded(self, tmp_path: Path, monkeypatch) -> None:
        """``unlink`` failure is recorded as a CleanResult error."""
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / "f.txt"
        f.write_bytes(b"hi")

        def boom(self):
            raise OSError("locked")

        monkeypatch.setattr(_dc.Path, "unlink", boom)

        result = _dc.CleanResult(dry_run=False)
        _dc._delete_file(
            f, result, dry_run=False, label="x", db_path=tmp_path / "db.sqlite", journal=RecordingJournal()
        )
        assert result.error_count == 1
        assert result.deleted_count == 0

    def test_delete_file_journals_its_intent_before_and_its_failure_after(self, tmp_path: Path, monkeypatch) -> None:
        """An unlink that fails leaves the intent row written before it, then a failed row."""
        from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / ".DS_Store"
        f.write_bytes(b"hi")
        journal = RecordingJournal()

        def boom(self):
            raise OSError("locked")

        monkeypatch.setattr(_dc.Path, "unlink", boom)

        _dc._delete_file(f, _dc.CleanResult(dry_run=False), False, "junk file", tmp_path / "db.sqlite", journal)

        details = [str(row["detail"]) for row in journal.rows]
        assert [d.startswith(prefix) for d, prefix in zip(details, (INTENT_PREFIX, FAILED_PREFIX))] == [True, True]
        assert len(details) == 2

    def test_delete_file_journals_its_intent_before_the_unlink_runs(self, tmp_path: Path, monkeypatch) -> None:
        """At the unlink the journal already holds the intent row: a process killed there leaves it traced."""
        from personalscraper.indexer.destructive_journal import INTENT_PREFIX
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / ".DS_Store"
        f.write_bytes(b"hi")
        journal = RecordingJournal()
        real_unlink = _dc.Path.unlink
        at_unlink: list[list[str]] = []

        def watched(self, *args, **kwargs):
            at_unlink.append([str(row["detail"]) for row in journal.rows])
            return real_unlink(self, *args, **kwargs)

        monkeypatch.setattr(_dc.Path, "unlink", watched)
        monkeypatch.setattr(_dc, "_publish_deleted", lambda *a, **k: None)

        _dc._delete_file(f, _dc.CleanResult(dry_run=False), False, "junk file", tmp_path / "db.sqlite", journal)

        assert len(at_unlink) == 1
        assert len(at_unlink[0]) == 1 and at_unlink[0][0].startswith(INTENT_PREFIX)
        assert not f.exists()

    def test_delete_file_refuses_while_the_journal_does_not_answer(self, tmp_path: Path) -> None:
        """A journal that does not answer: the file stays, an error is counted, nothing journaled."""
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / ".DS_Store"
        f.write_bytes(b"hi")
        journal = RecordingJournal(reachable=False)
        result = _dc.CleanResult(dry_run=False)

        _dc._delete_file(f, result, False, "junk file", tmp_path / "db.sqlite", journal)

        assert f.exists()
        assert (result.error_count, result.deleted_count, journal.rows) == (1, 0, [])

    def test_delete_dir_records_ghost_summary(self, tmp_path: Path, monkeypatch) -> None:
        """When ``_scandir_rmtree`` reports ghosts, ``_delete_dir`` summarises them."""
        from personalscraper.indexer import deletion as _deletion
        from personalscraper.maintenance import disk_cleaner as _dc

        d = tmp_path / "ghosted"
        d.mkdir()

        # Simulate the ghost path: rmtree appends to ``ghosts`` and raises.
        def fake_rmtree(path, ghosts=None):
            if ghosts is not None:
                ghosts.extend(["g1.jpg", "g2.jpg", "g3.jpg", "g4.jpg"])
            raise OSError("ENOTEMPTY")

        monkeypatch.setattr(_deletion, "_scandir_rmtree", fake_rmtree)

        result = _dc.CleanResult(dry_run=False)
        _dc._delete_dir(
            d,
            result,
            dry_run=False,
            label=".actors",
            db_path=tmp_path / "db.sqlite",
            journal=RecordingJournal(),
        )

        assert result.error_count == 1
        assert any("ghost dirent" in e for e in result.errors)

    def test_is_effectively_empty_oserror_returns_false(self, tmp_path: Path, monkeypatch) -> None:
        """If the dir cannot be listed it is conservatively considered non-empty."""
        from personalscraper.maintenance import disk_cleaner as _dc

        d = tmp_path / "d"
        d.mkdir()

        def boom(self):
            raise OSError("nope")

        monkeypatch.setattr(_dc.Path, "iterdir", boom)
        assert _dc._is_effectively_empty(d) is False

    def test_has_main_video_oserror_returns_true(self, tmp_path: Path, monkeypatch) -> None:
        """If the dir cannot be listed, ``_has_main_video`` returns True."""
        from personalscraper.maintenance import disk_cleaner as _dc

        d = tmp_path / "d"
        d.mkdir()

        def boom(self):
            raise OSError("nope")

        monkeypatch.setattr(_dc.Path, "iterdir", boom)
        assert _dc._has_main_video(d) is True

    def test_has_main_video_season_iterdir_oserror_returns_true(self, tmp_path: Path, monkeypatch) -> None:
        """OSError listing a Saison sub-dir is conservatively a 'video present'."""
        from personalscraper.maintenance import disk_cleaner as _dc

        show = tmp_path / "Show"
        season = show / "Saison 01"
        season.mkdir(parents=True)
        (season / "ep.mkv").write_bytes(b"\x00")

        original = Path.iterdir

        def flaky(self):
            if self == season:
                raise OSError("ghost season listing")
            return original(self)

        monkeypatch.setattr(_dc.Path, "iterdir", flaky)
        assert _dc._has_main_video(show) is True

    def test_looks_like_main_video_non_video_extension(self, tmp_path: Path) -> None:
        """Non-video extensions are rejected outright."""
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / "doc.txt"
        f.write_bytes(b"\x00")
        assert _dc._looks_like_main_video(f) is False

    def test_looks_like_main_video_trailer_marker_rejected(self, tmp_path: Path) -> None:
        """Filenames containing trailer markers are not 'main' videos."""
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / "movie-trailer.mp4"
        write_placeholder_media(f, 60 * 1024 * 1024)
        assert _dc._looks_like_main_video(f) is False

    def test_looks_like_main_video_reads_no_size(self, tmp_path: Path, monkeypatch) -> None:
        """A video's name alone says it is main: no size is read, so a failing ``stat()`` changes nothing.

        Reversed by row 662 (T-4, auditor ruling Q2): this pinned a failed stat as « not main », so the
        orphan clean deleted the folder of a video it could not stat.
        """
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / "movie.mkv"
        f.write_bytes(b"\x00")

        original_stat = Path.stat

        def boom(self, *args, **kwargs):
            # Only the file under test, as above: no other reader of the process is failed.
            if self == f:
                raise OSError("stat failed")
            return original_stat(self, *args, **kwargs)

        monkeypatch.setattr(_dc.Path, "stat", boom)
        assert _dc._looks_like_main_video(f) is True

    def test_publish_deleted_no_disk_match_silent(self, tmp_path: Path, monkeypatch) -> None:
        """When ``disk_id_for_path`` returns None, publish is skipped without error."""
        from personalscraper.maintenance import disk_cleaner as _dc

        called: dict[str, bool] = {"publish": False}

        def fake_disk_id_for_path(_path, _db_path):
            return None

        def fake_publish_event(*args, **kwargs):  # pragma: no cover - should not run
            called["publish"] = True

        # Patch the deferred imports inside _publish_deleted via sys.modules.
        import personalscraper.indexer.outbox._disk as _disk_mod
        import personalscraper.indexer.outbox._publish as _pub_mod

        monkeypatch.setattr(_disk_mod, "disk_id_for_path", fake_disk_id_for_path)
        monkeypatch.setattr(_pub_mod, "publish_event", fake_publish_event)

        # Should not raise.
        _dc._publish_deleted(tmp_path / "x.jpg", ".actors", tmp_path / "db.sqlite")
        assert called["publish"] is False

    def test_publish_deleted_calls_publish_event(self, tmp_path: Path, monkeypatch) -> None:
        """When disk match succeeds, publish_event is called with op='move'."""
        from personalscraper.maintenance import disk_cleaner as _dc

        captured: dict[str, object] = {}

        def fake_disk_id_for_path(_path, _db_path):
            return (42, "rel/path/x.jpg")

        def fake_publish_event(disk_id, op, payload, db_path, source):
            captured["disk_id"] = disk_id
            captured["op"] = op
            captured["payload"] = payload
            captured["source"] = source

        import personalscraper.indexer.outbox._disk as _disk_mod
        import personalscraper.indexer.outbox._publish as _pub_mod

        monkeypatch.setattr(_disk_mod, "disk_id_for_path", fake_disk_id_for_path)
        monkeypatch.setattr(_pub_mod, "publish_event", fake_publish_event)

        _dc._publish_deleted(tmp_path / "x.jpg", ".actors", tmp_path / "db.sqlite")
        assert captured["disk_id"] == 42
        assert captured["op"] == "move"
        assert captured["payload"]["src_rel_path"] == "rel/path/x.jpg"
        assert captured["payload"]["dst_rel_path"] == ""
        assert captured["payload"]["_clean_label"] == ".actors"

    def test_publish_deleted_swallows_exceptions(self, tmp_path: Path, monkeypatch) -> None:
        """Any exception inside publish must be swallowed (best-effort)."""
        from personalscraper.maintenance import disk_cleaner as _dc

        def fake_disk_id_for_path(_path, _db_path):
            raise RuntimeError("DB exploded")

        import personalscraper.indexer.outbox._disk as _disk_mod

        monkeypatch.setattr(_disk_mod, "disk_id_for_path", fake_disk_id_for_path)

        # Must not raise.
        _dc._publish_deleted(tmp_path / "x.jpg", ".actors", tmp_path / "db.sqlite")


class TestDeletePermitHardSkip:
    """Tests for the VETO hard-skip behaviour (DESIGN §7.3)."""

    @staticmethod
    def _veto_actors_permit():
        """A DeletePermit that vetoes .actors/ directories."""
        from personalscraper.core.delete_permit import ALLOW, veto

        class VetoActorsPermit:
            def may_delete(self, path: Path):
                if ".actors" in str(path):
                    return veto("still-seeding-actors")
                return ALLOW

        return VetoActorsPermit()

    @staticmethod
    def _veto_everything_permit():
        """A DeletePermit that vetoes everything."""
        from personalscraper.core.delete_permit import veto

        class VetoAllPermit:
            def may_delete(self, path: Path):
                return veto("still-seeding-all")

        return VetoAllPermit()

    def test_veto_hard_skip_actors_dir(self, tmp_path: Path) -> None:
        """VETO on .actors/ dir → hard-skip, count, NOT deleted."""
        from personalscraper.core.delete_permit import ALLOW, veto

        veto_count = 0

        class CountingVetoPermit:
            def may_delete(self, path: Path):
                nonlocal veto_count
                if ".actors" in str(path):
                    veto_count += 1
                    return veto("still-seeding-actors")
                return ALLOW

        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        actors = movie / ".actors"
        actors.mkdir(parents=True)
        (actors / "thumb.jpg").write_bytes(b"\x00" * 100)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="actors", permit=CountingVetoPermit())

        # Must be skipped, not deleted.
        assert actors.exists(), "VETOed .actors/ directory MUST NOT be deleted"
        assert result.deleted_count == 0, "VETOed items should NOT count as deleted"
        assert result.skipped_by_obligation == 1, f"Expected 1 skip, got {result.skipped_by_obligation}"
        assert veto_count == 1

    def test_veto_dry_run_still_counts_skip(self, tmp_path: Path) -> None:
        """Dry-run with VETO → skip counted, item untouched."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        actors = movie / ".actors"
        actors.mkdir(parents=True)
        (actors / "thumb.jpg").write_bytes(b"\x00" * 100)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=False, only="actors", permit=self._veto_actors_permit())

        # Dry-run must still show the veto (before the dry-run branch).
        assert actors.exists(), "DRY-RUN VETOed .actors/ MUST still exist"
        assert result.skipped_by_obligation == 1, f"DRY-RUN should count skip, got {result.skipped_by_obligation}"

    def test_allow_permit_deletes_actors(self, tmp_path: Path) -> None:
        """ALLOW permit → normal deletion proceeds."""
        from personalscraper.core.delete_permit import AllowAllPermit

        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        actors = movie / ".actors"
        actors.mkdir(parents=True)
        (actors / "thumb.jpg").write_bytes(b"\x00" * 100)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="actors", permit=AllowAllPermit())

        assert not actors.exists(), "ALLOWed .actors/ directory MUST be deleted"
        assert result.deleted_count == 1
        assert result.skipped_by_obligation == 0

    def test_fail_open_default_still_deletes(self, tmp_path: Path) -> None:
        """AllowAllPermit (default) → deletion proceeds (unchanged behavior)."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        actors = movie / ".actors"
        actors.mkdir(parents=True)
        (actors / "thumb.jpg").write_bytes(b"\x00" * 100)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        # No permit arg → default AllowAllPermit().
        result = clean_library(config, apply=True, only="actors")

        assert not actors.exists(), "Default permit MUST allow deletion"
        assert result.deleted_count == 1
        assert result.skipped_by_obligation == 0

    def test_veto_hard_skip_junk_file(self, tmp_path: Path) -> None:
        """VETO on a junk file → hard-skip, count, NOT deleted."""
        from personalscraper.core.delete_permit import ALLOW, veto

        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        movie.mkdir(parents=True)
        junk = movie / ".DS_Store"
        junk.write_text("junk")

        class VetoJunkPermit:
            def may_delete(self, path: Path):
                if ".DS_Store" in str(path):
                    return veto("still-seeding-junk")
                return ALLOW

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        result = clean_library(config, apply=True, only="junk", permit=VetoJunkPermit())

        assert junk.exists(), "VETOed junk file MUST NOT be deleted"
        assert result.deleted_count == 0
        assert result.skipped_by_obligation == 1


class _RaisingPermit:
    """A DeletePermit whose may_delete always raises: the seed obligations cannot be read."""

    def may_delete(self, path: Path):
        raise RuntimeError("permit boom")


class TestDeletePermitConsultRefuses:
    """A raising permit consult refuses the deletion, counted as an error; the run goes on.

    Reversed by row 662 (auditor ruling Q1): these pinned the consult as fail-open (DESIGN §7.3 / §9),
    a raised ``may_delete`` read as ALLOW, so a folder whose seeding owed was unknown was deleted.
    Unknown is refused: an error naming the path and the cause, never ``skipped_by_obligation``.
    """

    def test_delete_dir_raising_permit_refuses_and_logs(self, tmp_path: Path, monkeypatch, caplog) -> None:
        """``_delete_dir`` with a raising permit deletes nothing and counts an error naming path and cause."""
        from personalscraper.maintenance import disk_cleaner as _dc

        d = tmp_path / "medias" / ".actors"
        d.mkdir(parents=True)
        (d / "thumb.jpg").write_bytes(b"\x00" * 100)

        result = _dc.CleanResult(dry_run=False)
        # ``_delete_dir`` publishes through the primitive, which resolves it in ``deletion``.
        monkeypatch.setattr("personalscraper.indexer.deletion._publish_deleted", lambda *a, **k: None)
        with caplog.at_level("WARNING"):
            _dc._delete_dir(
                d,
                result,
                dry_run=False,
                label=".actors",
                db_path=tmp_path / "db.sqlite",
                journal=RecordingJournal(),
                permit=_RaisingPermit(),
            )

        assert (d / "thumb.jpg").is_file(), "a permit that cannot answer refuses the deletion"
        assert (result.deleted_count, result.skipped_by_obligation, result.error_count) == (0, 0, 1)
        [error] = result.errors
        assert str(d) in error and "permit boom" in error
        assert error.startswith("Refused to delete")
        assert "disk_cleaner.permit_error" in caplog.text
        assert "permit boom" in caplog.text

    def test_delete_file_raising_permit_refuses_and_logs(self, tmp_path: Path, monkeypatch, caplog) -> None:
        """``_delete_file`` with a raising permit deletes nothing and counts an error naming path and cause."""
        from personalscraper.maintenance import disk_cleaner as _dc

        f = tmp_path / ".DS_Store"
        f.write_text("junk")

        result = _dc.CleanResult(dry_run=False)
        monkeypatch.setattr(_dc, "_publish_deleted", lambda *a, **k: None)
        with caplog.at_level("WARNING"):
            _dc._delete_file(
                f,
                result,
                dry_run=False,
                label="junk",
                db_path=tmp_path / "db.sqlite",
                journal=RecordingJournal(),
                permit=_RaisingPermit(),
            )

        assert f.is_file(), "a permit that cannot answer refuses the deletion"
        assert (result.deleted_count, result.skipped_by_obligation, result.error_count) == (0, 0, 1)
        [error] = result.errors
        assert str(f) in error and "permit boom" in error
        assert error.startswith("Refused to delete")
        assert "disk_cleaner.permit_error" in caplog.text
        assert "permit boom" in caplog.text

    def test_clean_library_raising_permit_does_not_abort(self, tmp_path: Path) -> None:
        """End-to-end: ``clean_library`` with a raising permit completes, deleting nothing the permit guards."""
        disk = tmp_path / "medias"
        movie = disk / "films" / "Movie (2024)"
        actors = movie / ".actors"
        actors.mkdir(parents=True)
        (actors / "thumb.jpg").write_bytes(b"\x00" * 100)
        other = disk / "films" / "Other (2024)" / ".actors"
        other.mkdir(parents=True)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        # No raise propagates out of clean_library → the run completes, each folder refused.
        result = clean_library(config, apply=True, only="actors", permit=_RaisingPermit())

        assert (actors / "thumb.jpg").is_file() and other.is_dir()
        assert (result.deleted_count, result.skipped_by_obligation, result.error_count) == (0, 0, 2)


class TestCleanFrozenDisk:
    """library-clean reaches a disk's existing media whatever its ``categories``."""

    def test_the_frozen_disks_media_folders_are_cleaned(self, tmp_path: Path) -> None:
        """The defect: junk in the film and series of a disk frozen to audiobooks was never seen."""
        from tests._frozen_disk import frozen_disk_config, seed_frozen_library  # noqa: PLC0415

        library = seed_frozen_library(tmp_path)
        result = clean_library(frozen_disk_config(tmp_path), apply=False, only="junk")

        assert any(str(library.movie_dir / ".DS_Store") in detail for detail in result.details)
        assert any(str(library.show_dir / ".DS_Store") in detail for detail in result.details)
        assert (library.movie_dir / ".DS_Store").exists()  # dry-run deletes nothing

    def test_apply_cleans_the_frozen_disk(self, tmp_path: Path) -> None:
        """``--apply`` removes the junk on the frozen disk."""
        from tests._frozen_disk import frozen_disk_config, seed_frozen_library  # noqa: PLC0415

        library = seed_frozen_library(tmp_path)
        clean_library(frozen_disk_config(tmp_path), apply=True, only="junk")

        assert not (library.movie_dir / ".DS_Store").exists()
        assert not (library.show_dir / ".DS_Store").exists()


class TestPreprodGuard:
    """In a sandbox (staging or dev) the cleaner deletes only inside its own marked, mounted roots."""

    @pytest.mark.parametrize("env", [Environment.STAGING, Environment.DEV], ids=str)
    def test_deletion_outside_the_roots_is_refused_and_counted(
        self, tmp_path: Path, monkeypatch, env: Environment
    ) -> None:
        """A marked root is cleaned; a folder reached through a symlink out of it is refused.

        The refusal is an error entry, never an exception, and the refused folder is
        neither deleted nor journaled.
        """
        from personalscraper.conf import sandbox_guard
        from personalscraper.conf.sandbox_guard import root_marker
        from personalscraper.indexer.destructive_journal import list_recent
        from personalscraper.maintenance import disk_cleaner

        disk = tmp_path / "medias"
        inside_actors = disk / "films" / "Inside (2024)" / ".actors"
        inside_actors.mkdir(parents=True)
        (inside_actors / "Actor.jpg").write_bytes(b"\x00" * 100)
        (disk / root_marker(env)).write_text("", encoding="utf-8")
        outside = tmp_path / "prod-media" / "Outside (2024)"
        outside_actors = outside / ".actors"
        outside_actors.mkdir(parents=True)
        (outside_actors / "Actor.jpg").write_bytes(b"\x00" * 100)
        (disk / "films" / "Outside (2024)").symlink_to(outside, target_is_directory=True)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
        monkeypatch.setattr(disk_cleaner, "is_mounted", lambda path: True)
        monkeypatch.setenv("PERSONALSCRAPER_ENV", env.value)

        result = clean_library(config, apply=True, only="actors")

        assert not inside_actors.exists()
        assert outside_actors.exists()
        assert (outside_actors / "Actor.jpg").exists()
        assert result.deleted_count == 1
        assert result.error_count == 1
        assert len(result.errors) == 1
        assert "Refused to delete" in result.errors[0]
        assert str(outside_actors) in result.errors[0] or "Outside (2024)" in result.errors[0]
        assert config.indexer.db_path is not None
        journaled = [str(row["path"]) for row in list_recent(config.indexer.db_path)]
        assert not any("Outside (2024)" in path or "prod-media" in path for path in journaled)

    def test_prod_unchanged_cleans_an_unmarked_root(self, tmp_path: Path, monkeypatch) -> None:
        """``PERSONALSCRAPER_ENV`` unset: an unmarked, unmounted-for-the-guard root is cleaned with no refusal."""
        from personalscraper.conf import sandbox_guard

        disk = tmp_path / "medias"
        actors = disk / "films" / "Movie (2024)" / ".actors"
        actors.mkdir(parents=True)
        (actors / "Actor.jpg").write_bytes(b"\x00" * 100)
        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: False)
        monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")

        result = clean_library(config, apply=True, only="actors")

        assert not actors.exists()
        assert result.deleted_count == 1
        assert result.error_count == 0

    @pytest.mark.parametrize("env", [Environment.STAGING, Environment.DEV], ids=str)
    def test_junk_file_outside_the_roots_is_refused_and_counted(
        self, tmp_path: Path, monkeypatch, env: Environment
    ) -> None:
        """A junk file inside a root is unlinked; one reached through a symlink out of it is refused.

        The refusal is an error entry, never an exception, and the refused file is
        neither unlinked, journaled nor published.
        """
        from personalscraper.conf import sandbox_guard
        from personalscraper.conf.sandbox_guard import root_marker
        from personalscraper.indexer.destructive_journal import list_recent
        from personalscraper.maintenance import disk_cleaner

        disk = tmp_path / "medias"
        inside = disk / "films" / "Inside (2024)"
        inside.mkdir(parents=True)
        (inside / ".DS_Store").write_bytes(b"\x00")
        (disk / root_marker(env)).write_text("", encoding="utf-8")
        outside = tmp_path / "prod-media" / "Outside (2024)"
        outside.mkdir(parents=True)
        (outside / ".DS_Store").write_bytes(b"\x00")
        (disk / "films" / "Outside (2024)").symlink_to(outside, target_is_directory=True)

        config = _make_v15_config(disk, "disk1", "films", "movies", tmp_path)
        published: list[Path] = []
        monkeypatch.setattr(disk_cleaner, "_publish_deleted", lambda path, label, db_path: published.append(path))
        monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
        monkeypatch.setattr(disk_cleaner, "is_mounted", lambda path: True)
        monkeypatch.setenv("PERSONALSCRAPER_ENV", env.value)

        result = clean_library(config, apply=True, only="junk")

        assert not (inside / ".DS_Store").exists()
        assert (outside / ".DS_Store").exists()
        assert result.deleted_count == 1
        assert result.error_count == 1
        assert len(result.errors) == 1
        assert "Refused to delete" in result.errors[0]
        assert [path.parent.name for path in published] == ["Inside (2024)"]
        assert config.indexer.db_path is not None
        journaled = [str(row["path"]) for row in list_recent(config.indexer.db_path)]
        assert not any("Outside (2024)" in path or "prod-media" in path for path in journaled)

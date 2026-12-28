"""Every step that renames or merges a staged folder says it, at once; a library folder's rename does not."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from threading import Thread
from unittest.mock import MagicMock

import pytest

from personalscraper.app.tunnels.renames import Following
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.folder_renames import follow_every_rename, following_renames, merging_folder, rename_folder
from personalscraper.enforce.file_sanitizer import sanitize_files
from personalscraper.process.dedup import dedup_folders
from personalscraper.process.reclean import reclean_folder
from personalscraper.process.run import _revert_unmatched_recleans
from personalscraper.scraper.rename_service import apply_canonical_dir_rename
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.sorter.cleaner import NameCleaner
from tests._destruction_journal import RecordingJournal

_SHEET = '<movie><title>Drift</title><uniqueid type="tmdb" default="true">5</uniqueid></movie>'
_RAW = "Drift.2020.1080p.WEB.x264-GRP"


def _told(said: list[tuple[Path, Path]], parted: list[tuple[Path, Path]] | None = None) -> Following:
    """Keep what a listener hears.

    Args:
        said: Where the renames go.
        parted: Where the merges that left something behind go.

    Returns:
        The listener.
    """
    left = [] if parted is None else parted
    return Following(lambda old, new: said.append((old, new)), lambda old, new: left.append((old, new)))


def _film(folder: Path, video: str = "drift.mkv") -> Path:
    """Stage a film with its sheet.

    Args:
        folder: Its folder.
        video: Its video.

    Returns:
        The folder.
    """
    folder.mkdir(parents=True)
    (folder / video).write_bytes(b"video")
    (folder / "movie.nfo").write_text(_SHEET)
    return folder


def _scrape(folder: Path, staging: Path) -> None:
    """Give a folder its canonical name, as the scrape does.

    Args:
        folder: The folder.
        staging: The staging.
    """
    apply_canonical_dir_rename(
        folder,
        "Drift (2020)",
        dry_run=False,
        result=ScrapeResult(media_path=folder, media_type="movie", action="scraped"),
        media_type="movie",
        journal=RecordingJournal(),
        staging_dir=staging,
    )


def _reclean(folder: Path, _staging: Path) -> None:
    """Clean a folder's name.

    Args:
        folder: The folder.
        _staging: The staging.
    """
    reclean_folder(folder, NameCleaner(), journal=RecordingJournal(), media_type="movie")


@pytest.mark.parametrize("step", [_scrape, _reclean])
@pytest.mark.parametrize("merged", [False, True], ids=["renamed", "merged"])
def test_a_staged_folder_that_changes_its_name_is_said(
    tmp_path: Path, step: Callable[[Path, Path], None], merged: bool
) -> None:
    """Renamed, or merged into the folder that bears the name: its medium is there now."""
    folder, named = _film(tmp_path / _RAW), tmp_path / "Drift (2020)"
    if merged:
        _film(named, "other.mkv")
    said: list[tuple[Path, Path]] = []

    with following_renames(_told(said)):
        step(folder, tmp_path)

    assert not folder.exists()
    assert said == [(folder, named)]


def test_two_folders_of_one_medium_put_together_are_said(tmp_path: Path) -> None:
    """The dedup keeps the fuller one: the other's records go there."""
    fuller, other = _film(tmp_path / "Drift Away (2020)"), _film(tmp_path / "Drift Awaya (2020)", "b.mkv")
    (fuller / "poster.jpg").write_bytes(b"image")
    said: list[tuple[Path, Path]] = []

    with following_renames(_told(said)):
        assert dedup_folders(tmp_path, journal=RecordingJournal(), media_type="movie") == (1, 0)

    assert said == [(other, fuller)]


def test_a_clean_name_given_back_is_said(tmp_path: Path) -> None:
    """The scrape matched nothing: the folder takes its release's name again."""
    _film(tmp_path / "Drift (2020)")
    said: list[tuple[Path, Path]] = []

    with following_renames(_told(said)):
        _revert_unmatched_recleans([tmp_path], {"Drift (2020)"}, {"Drift (2020)": _RAW})

    assert said == [(tmp_path / "Drift (2020)", tmp_path / _RAW)]


def test_a_library_folder_is_not_said(tmp_path: Path) -> None:
    """Its rename takes its own records along, or does not happen: no staged record is meant."""
    folder = _film(tmp_path / "library" / _RAW)
    said: list[tuple[Path, Path]] = []

    with following_renames(_told(said)):
        _scrape(folder, tmp_path / "staging")

    assert said == []


def test_a_forbidden_character_taken_out_of_a_folder_s_name_is_said(test_config: Config, tmp_path: Path) -> None:
    """The enforcement renames a medium's folder as the others do."""
    movies = test_config.paths.staging_dir / "001-MOVIES"
    folder = _film(movies / "Drift? (2020)")
    said: list[tuple[Path, Path]] = []

    with following_renames(_told(said)):
        sanitize_files(MagicMock(), test_config, dry_run=False, bus=EventBus())

    assert [old for old, _new in said] == [folder]
    assert said[0][1].is_dir() and "?" not in said[0][1].name


def test_a_merge_that_leaves_something_behind_is_no_rename(tmp_path: Path) -> None:
    """The folder is still there with the rest: its records stay on it, and the other is told of beside."""
    folder, named = _film(tmp_path / _RAW), _film(tmp_path / "Drift (2020)", "other.mkv")
    (folder / "extras").write_bytes(b"a file where the other has a folder")
    (named / "extras").mkdir()
    said: list[tuple[Path, Path]] = []
    parted: list[tuple[Path, Path]] = []

    with following_renames(_told(said, parted)):
        _reclean(folder, tmp_path)

    assert (folder / "extras").is_file() and (named / "drift.mkv").is_file()
    assert (said, parted) == ([], [(folder, named)])


def test_a_merge_that_breaks_off_is_said_too(tmp_path: Path) -> None:
    """What had moved before the error is in the other folder."""
    folder, named = _film(tmp_path / _RAW), _film(tmp_path / "Drift (2020)", "other.mkv")
    parted: list[tuple[Path, Path]] = []

    with pytest.raises(OSError, match="gone"), following_renames(_told([], parted)), merging_folder(folder, named):
        raise OSError("gone")

    assert parted == [(folder, named)]


def test_the_process_hears_what_no_block_listens_to_on_any_thread(tmp_path: Path) -> None:
    """A block's own listener stands in its place; a folder that kept its name is not said, nor a failed rename."""
    for name in "abcd":
        (tmp_path / name).mkdir()
    process: list[tuple[Path, Path]] = []
    block: list[tuple[Path, Path]] = []
    rename_folder(tmp_path / "d", tmp_path / "d1")
    follow_every_rename(_told(process))

    other = Thread(target=rename_folder, args=(tmp_path / "a", tmp_path / "a1"))
    other.start()
    other.join()
    with following_renames(_told(block)):
        rename_folder(tmp_path / "b", tmp_path / "b1")
    rename_folder(tmp_path / "c", tmp_path / "c")
    with pytest.raises(OSError):
        rename_folder(tmp_path / "gone", tmp_path / "e")

    assert process == [(tmp_path / "a", tmp_path / "a1")]
    assert block == [(tmp_path / "b", tmp_path / "b1")]

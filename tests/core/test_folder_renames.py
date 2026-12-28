"""Every step that renames or merges a staged folder says it, at once; a library folder's rename does not."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.core.folder_renames import announce_renamed, following_renames
from personalscraper.process.dedup import dedup_folders
from personalscraper.process.reclean import reclean_folder
from personalscraper.process.run import _revert_unmatched_recleans
from personalscraper.scraper.rename_service import apply_canonical_dir_rename
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.sorter.cleaner import NameCleaner
from tests._destruction_journal import RecordingJournal

_SHEET = '<movie><title>Drift</title><uniqueid type="tmdb" default="true">5</uniqueid></movie>'
_RAW = "Drift.2020.1080p.WEB.x264-GRP"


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

    with following_renames(lambda old, new: said.append((old, new))):
        step(folder, tmp_path)

    assert not folder.exists()
    assert said == [(folder, named)]


def test_two_folders_of_one_medium_put_together_are_said(tmp_path: Path) -> None:
    """The dedup keeps the fuller one: the other's records go there."""
    fuller, other = _film(tmp_path / "Drift Away (2020)"), _film(tmp_path / "Drift Awaya (2020)", "b.mkv")
    (fuller / "poster.jpg").write_bytes(b"image")
    said: list[tuple[Path, Path]] = []

    with following_renames(lambda old, new: said.append((old, new))):
        assert dedup_folders(tmp_path, journal=RecordingJournal(), media_type="movie") == (1, 0)

    assert said == [(other, fuller)]


def test_a_clean_name_given_back_is_said(tmp_path: Path) -> None:
    """The scrape matched nothing: the folder takes its release's name again."""
    _film(tmp_path / "Drift (2020)")
    said: list[tuple[Path, Path]] = []

    with following_renames(lambda old, new: said.append((old, new))):
        _revert_unmatched_recleans([tmp_path], {"Drift (2020)"}, {"Drift (2020)": _RAW})

    assert said == [(tmp_path / "Drift (2020)", tmp_path / _RAW)]


def test_a_library_folder_is_not_said(tmp_path: Path) -> None:
    """Its rename takes its own records along, or does not happen: no staged record is meant."""
    folder = _film(tmp_path / "library" / _RAW)
    said: list[tuple[Path, Path]] = []

    with following_renames(lambda old, new: said.append((old, new))):
        _scrape(folder, tmp_path / "staging")

    assert said == []


def test_nothing_is_said_without_a_listener_nor_of_a_folder_that_kept_its_name(tmp_path: Path) -> None:
    """A step run on no records has nobody to tell."""
    said: list[tuple[Path, Path]] = []

    announce_renamed(tmp_path / "a", tmp_path / "b")
    with following_renames(lambda old, new: said.append((old, new))):
        announce_renamed(tmp_path / "a", tmp_path / "a")

    assert said == []

"""A video whose name ends in « -trailer » may be the film itself: no act deletes or moves it on its name.

« The Long-trailer » (1954) is the case. Each act that takes a video away meets it three ways: under its own folder's
name, in a folder of another name, and full size. A real trailer, named after its medium's folder, still goes.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from personalscraper.app.library.copies import read_folder
from personalscraper.cli import app
from personalscraper.core.media_types import SAMPLE_MAX_BYTES, may_be_the_medium
from personalscraper.dispatch._movie import replace
from personalscraper.ingest.ingest import _uncovered_by
from personalscraper.maintenance.disk_cleaner import _is_orphan_release_dir
from personalscraper.process.extract import strip_sample_artifacts
from personalscraper.scraper._root_videos import settle_root_videos
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs
from personalscraper.sorter.file_type import may_hold_a_film
from personalscraper.trailers.cli import _discover_fs_orphan_trailers
from personalscraper.trailers.purge_fs import _media_dir_has_content
from personalscraper.trailers.state import TrailerState, TrailerStatus
from personalscraper.written_files import WrittenFiles
from tests._destruction_journal import RecordingJournal
from tests._media_files import write_placeholder_media
from tests.trailers.test_cli_extra import (
    _PATCH_LOAD_CONFIG,
    _PATCH_OPEN_DB,
    _PATCH_SCANNER,
    _PATCH_STATE_STORE,
    _fake_config,
)

_SHORT = 60 * 1024 * 1024
#: The film where its name alone reads as a trailer's: (its folder, its file, its size).
_MISNAMED = ("Lune de miel (1954)", "The Long-trailer.mkv", _SHORT)
_FULL_SIZE = ("The Long (1954)", "The Long-trailer.mkv", SAMPLE_MAX_BYTES)
_ITS_OWN = ("The Long-trailer (1954)", "The Long-trailer.mkv", _SHORT)


def _put(folder: Path, name: str, size: int = _SHORT) -> Path:
    """Write a video that reports *size* bytes, its folder made."""
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    return write_placeholder_media(folder / name, size)


def _library(tmp_path: Path) -> tuple[MagicMock, Path]:
    """A configuration of one disk with one films folder, an index that knows nothing, an empty staging."""
    films = tmp_path / "Disk1" / "films"
    films.mkdir(parents=True)
    cfg = _fake_config(tmp_path)
    cfg.indexer.db_path = tmp_path / "library.db"
    cfg.indexer.db_path.write_bytes(b"")
    disk = MagicMock(path=films.parent, categories=["movies"])
    disk.id = "Disk1"
    cfg.disks = [disk]
    cfg.category.side_effect = lambda _category: SimpleNamespace(folder_name="films")
    cfg.paths.staging_dir = tmp_path / "staging"
    cfg.paths.staging_dir.mkdir()
    return cfg, films


def _purge(cfg: MagicMock, *options: str, ledger: dict[str, Any] | None = None) -> str:
    """Run the purge on an index that knows no medium, and return what it says."""
    with (
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch(_PATCH_SCANNER) as scanner,
        patch(_PATCH_OPEN_DB),
        patch(_PATCH_STATE_STORE) as store,
    ):
        scanner.return_value.scan_library_all.return_value = []
        store.return_value.all_entries.return_value = ledger or {}
        result = CliRunner().invoke(app, ["trailers", "purge", *options])
    assert result.exit_code == 0, result.output
    return result.output


@pytest.mark.parametrize(
    ("folder", "below", "size", "expected"),
    [
        ("Heat (1995)", "Heat-trailer.mp4", _SHORT, False),
        ("Heat (1995)", "Heat (1995)-trailer.mp4", _SHORT, False),
        ("Heat (1995)", "Heat (1995) - trailer #1 -trailer.mp4", SAMPLE_MAX_BYTES, False),
        ("Heat (1995)", "Ronin (1998) - trailer #1 -trailer.mp4", _SHORT, True),
        ("L'Âge de glace 4 La dérive (2012)", "L'Âge de glace 4  La dérive-trailer.mp4", _SHORT, False),
        ("Ahsoka (2023)", "trailers/Ahsoka - Saison 1 - trailer.mp4", SAMPLE_MAX_BYTES, False),
        ("Heat (1995)", "heat-sample.mkv", _SHORT, False),
        (*_ITS_OWN[:2], _SHORT, True),
        (*_MISNAMED[:2], _SHORT, True),
        ("The Long (1954)", "The Long-trailer.mkv", SAMPLE_MAX_BYTES - 1, False),
        (*_FULL_SIZE, True),
        ("Free-sample (2012)", "Free-sample.mkv", _SHORT, True),
        ("The Long-trailer (1954)", "The Long-trailer (1954)-trailer.mp4", _SHORT, False),
        ("★ (1999)", "…-trailer.mkv", _SHORT, True),
    ],
)
def test_what_may_be_the_medium(folder: str, below: str, size: int, expected: bool) -> None:
    """A trailer named after its folder is one, in either version's words; any other may be the film."""
    assert may_be_the_medium(Path(below), folder, size) is expected


@pytest.mark.parametrize("trial", [True, False], ids=["trial", "real"])
@pytest.mark.parametrize(("folder", "name", "size"), [_MISNAMED, _FULL_SIZE], ids=["misnamed", "full-size"])
def test_the_purge_leaves_what_may_be_the_film_and_says_it(
    tmp_path: Path, folder: str, name: str, size: int, trial: bool
) -> None:
    """Alone in a folder the index does not know, it stays with what lies beside it, and is listed; trailers go.

    Design: docs/reference/trailers.md#trailers-purge
    Contract: The purge deletes only what is certainly a trailer; a video that may be the film stays and is listed.
    """
    cfg, films = _library(tmp_path)
    film = _put(films / folder, name, size)
    beside = _put(films / folder, f"{folder}-trailer.mp4")
    orphan = _put(films / "Ghost (1990)", "Ghost (1990)-trailer.mp4")

    said = _purge(cfg, *(["--dry-run"] if trial else []))

    assert (film.exists(), beside.exists(), orphan.exists()) == (True, True, trial)
    assert "1 video(s) left: may be the film." in said
    assert f"? {film}" in said.replace("\n", "")
    assert ("Would purge 1 orphan" if trial else "Purged 1 orphan") in said


def test_the_purge_leaves_it_in_the_staging_too(tmp_path: Path) -> None:
    """A film folder of the staging holding it alone is judged as one of the library."""
    cfg, _ = _library(tmp_path)
    film = _put(cfg.paths.staging_dir / "001-MOVIES" / _MISNAMED[0], _MISNAMED[1])

    with (
        patch("personalscraper.trailers.cli._live_item_dirs", return_value=set()),
        patch("personalscraper.trailers.cli.media_folder_names", return_value={"001-MOVIES"}),
    ):
        found = _discover_fs_orphan_trailers(cfg, MagicMock(), disk=None, seasons_enabled=False, min_size=0)

    assert found == ([], [], [film])


def test_the_purge_reads_the_film_bearing_its_folders_name_as_the_medium(tmp_path: Path) -> None:
    """The film titled « …-trailer » under its own folder is no lost medium: re-indexed, its trailer kept."""
    cfg, films = _library(tmp_path)
    film = _put(films / _ITS_OWN[0], _ITS_OWN[1])
    trailer = _put(films / _ITS_OWN[0], f"{_ITS_OWN[0]}-trailer.mp4")

    said = _purge(cfg, "--dry-run")

    assert "0 orphan" in said and "re-index 1" in said and "may be the film" not in said
    assert film.exists() and trailer.exists()


def test_a_row_of_the_former_ledger_deletes_no_film(tmp_path: Path) -> None:
    """The row says a trailer was written there once; what stands there now bears another name, and stays."""
    cfg, _ = _library(tmp_path)
    film = _put(tmp_path / "elsewhere", "The Long-trailer.mkv")
    row = TrailerState(
        last_attempt="2026-01-01T00:00:00+00:00",
        attempts=1,
        status=TrailerStatus.DOWNLOADED,
        media_path=str(tmp_path / "Gone (1990)"),
        trailer_path=str(film),
    )

    said = _purge(cfg, ledger={"one": row})

    assert film.exists()
    assert "Purged 0" in said and "1 video(s) left: may be the film." in said


def test_a_folder_that_cannot_be_read_is_no_proof_the_media_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A season nothing can list hides its episodes: the show is not lost, and its trailer stays."""
    show = tmp_path / "Show (2020)"
    season = show / "Saison 01"
    season.mkdir(parents=True)
    listed = Path.iterdir

    def refuse(folder: Path) -> Any:
        """Fail on the season alone."""
        if folder == season:
            raise PermissionError(folder)
        return listed(folder)

    monkeypatch.setattr(Path, "iterdir", refuse)
    assert _media_dir_has_content(show) is True


@pytest.mark.parametrize(("folder", "name", "size"), [_ITS_OWN, _MISNAMED, _FULL_SIZE])
def test_the_library_cleaning_keeps_its_folder(tmp_path: Path, folder: str, name: str, size: int) -> None:
    """« Orphans » removes the folders holding residue alone: the film is none, short or not."""
    media = tmp_path / folder
    _put(media, name, size)
    (media / "movie.nfo").write_text("<movie/>")

    assert _is_orphan_release_dir(media, []) is False


@pytest.mark.parametrize(("folder", "name", "size"), [_ITS_OWN, _MISNAMED, _FULL_SIZE])
def test_a_lesser_copy_holding_it_is_never_disposable(tmp_path: Path, folder: str, name: str, size: int) -> None:
    """The best copy alone is kept: what the others hold and may be the film is listed, and keeps the group whole."""
    media = tmp_path / folder
    _put(media, name, size)
    _put(media, f"{folder}-trailer.mp4")

    content = read_folder(media)

    assert content is not None and content.others == (name,)


def test_the_sort_reads_a_short_film_bearing_its_releases_name(tmp_path: Path) -> None:
    """« The Long-trailer », short, is no clip of its release: its journey does not end as « no film here »."""
    _put(tmp_path / _ITS_OWN[0], _ITS_OWN[1])
    assert may_hold_a_film(tmp_path / _ITS_OWN[0]) is True


def test_the_staging_cleaning_keeps_it(tmp_path: Path) -> None:
    """Neither the samples' strip nor the removal of the emptied release folders takes it."""
    films, journal = tmp_path / "001-MOVIES", RecordingJournal()
    film = _put(films / "Lune de miel (1954)", "The Long-trailer.mkv")
    inside = _put(films / "Lune de miel (1954)" / "Release.1080p-GRP", "The Long-trailer.mkv")

    strip_sample_artifacts(films, journal=journal)
    _cleanup_empty_release_dirs(
        films / "Lune de miel (1954)", staging_dir=tmp_path, journal=journal, written=WrittenFiles(None)
    )

    assert film.exists() and inside.exists() and journal.rows == []


def test_the_settling_of_two_root_videos_never_takes_it(tmp_path: Path) -> None:
    """Merged onto a folder holding another video, it is neither the older nor the newer: both stay."""
    media, journal = tmp_path / "Lune de miel (1954)", RecordingJournal()
    film, other = _put(media, "The Long-trailer.mkv"), _put(media, "Lune.mkv")
    result = ScrapeResult(media_path=media, media_type="movie")
    result.merged_one_onto_one = True

    settle_root_videos(media, result, staged=True, journal=journal, dry_run=False)

    assert film.exists() and other.exists() and journal.rows == []


def test_a_replacement_carries_it_beside_the_new_copy(tmp_path: Path) -> None:
    """The parked folder goes; what bears a trailer's name in it is moved to the new copy, never lost."""
    films = tmp_path / "films"
    _put(films / "Lune (1954)", "The Long-trailer.mkv", 4096)
    _put(films / "Lune (1954)", "Lune (1954).mkv", 4096)
    _put(tmp_path / "staging" / "Lune (1954)", "Lune (1954).mkv", 8192)

    assert replace(tmp_path / "staging" / "Lune (1954)", films / "Lune (1954)")

    assert (films / "Lune (1954)" / "The Long-trailer.mkv").stat().st_size == 4096


def test_the_seeds_own_file_goes_only_with_its_filed_copy(tmp_path: Path) -> None:
    """The download is judged by content, not by name: unfiled, « …-trailer » keeps the seed's files."""
    source, filed = tmp_path / "source", tmp_path / "filed"
    _put(source, "The Long-trailer.mkv", 4096)
    _put(filed, "Lune (1954).mkv", 8192)
    brought = MagicMock(held_by=lambda _source: lambda _path: False)
    assert _uncovered_by(source, filed, brought) == "The Long-trailer.mkv"

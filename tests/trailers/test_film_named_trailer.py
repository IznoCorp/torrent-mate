"""A video whose name ends in « -trailer » may be the film itself: no act deletes or moves it on its name.

« The Long-trailer » (1954) is the case. Each act that takes a video away meets it three ways: under its own folder's
name, in a folder of another name, and full size. A real trailer, named after its medium's folder, still goes.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePath
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from personalscraper.app.library.copies import read_folder
from personalscraper.cli import app
from personalscraper.core.clips import TRAILER_MAX_BYTES, Kind, judge_videos, read_videos
from personalscraper.core.media_types import SAMPLE_MAX_BYTES
from personalscraper.dispatch._movie import replace
from personalscraper.former_files import unproven_files
from personalscraper.ingest.ingest import _uncovered_by
from personalscraper.maintenance.disk_cleaner import _is_orphan_release_dir
from personalscraper.process.extract import strip_sample_artifacts
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._root_videos import settle_root_videos
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs
from personalscraper.sorter.file_type import may_hold_a_film
from personalscraper.trailers.cli import _discover_fs_orphan_trailers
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


_FILM = {"Heat.mkv": 900 * 1024 * 1024}
_BIG = SAMPLE_MAX_BYTES


@pytest.mark.parametrize(
    ("folder", "beside", "below", "size", "expected"),
    [
        # Alone: only what is named after the folder is certain.
        ("Heat (1995)", {}, "Heat-trailer.mp4", _SHORT, Kind.CLIP),
        ("Heat (1995)", {}, "Heat (1995)-trailer.mp4", _SHORT, Kind.CLIP),
        ("Heat (1995)", {}, "Heat (1995) - trailer #1 -trailer.mp4", _BIG, Kind.CLIP),
        ("Heat (1995)", {}, "Ronin (1998) - trailer #1 -trailer.mp4", _SHORT, Kind.DOUBTFUL),
        ("L'Âge de glace 4 La dérive (2012)", {}, "L'Âge de glace 4  La dérive-trailer.mp4", _SHORT, Kind.CLIP),
        ("Ahsoka (2023)", {}, "trailers/Ahsoka - Saison 1 - trailer.mp4", _BIG, Kind.CLIP),
        ("Heat (1995)", {}, "Sample/heat.mkv", _SHORT, Kind.CLIP),
        ("Heat (1995)", {}, "Sample/heat.mkv", _BIG, Kind.MEDIUM),
        ("Heat (1995)", {}, "Heat-sample.mkv", _SHORT, Kind.CLIP),
        ("Lune de miel (1954)", {}, "Free-sample.mkv", _SHORT, Kind.DOUBTFUL),
        ("Lune de miel (1954)", {}, "The Long-trailer.mkv", _SHORT, Kind.DOUBTFUL),
        ("The Long (1954)", {}, "The Long-trailer.mkv", _BIG, Kind.DOUBTFUL),
        ("The Long-trailer (1954)", {}, "The Long-trailer.mkv", _SHORT, Kind.MEDIUM),
        ("Free-sample (2012)", {}, "Free-sample.mkv", _SHORT, Kind.DOUBTFUL),
        ("Free-sample (2012)", {}, "Free-sample.mkv", _BIG, Kind.MEDIUM),
        ("Free-sample (2012)", _FILM, "Free-sample.mkv", _SHORT, Kind.DOUBTFUL),
        # « sample.mkv » is any release's sample: the folder's other videos say whether it is the film « Sample ».
        ("Sample (2019)", {}, "sample.mkv", _SHORT, Kind.DOUBTFUL),
        ("Sample (2019)", {}, "sample.mkv", _BIG, Kind.MEDIUM),
        ("Sample (2019)", _FILM, "sample.mkv", _SHORT, Kind.CLIP),
        ("Sample (2019)", {}, "Sample (2019).mkv", _SHORT, Kind.MEDIUM),
        ("The Long-trailer (1954)", {}, "The Long-trailer (1954)-trailer.mp4", _SHORT, Kind.CLIP),
        ("★ (1999)", {}, "…-trailer.mkv", _SHORT, Kind.DOUBTFUL),
        ("Heat (1995)", {}, "Heat-trailer.mp4", None, Kind.DOUBTFUL),
        # Beside its film.
        ("Heat (1995)", _FILM, "any words at all-trailer.mp4", _SHORT, Kind.CLIP),
        ("Heat (1995)", _FILM, "any words at all-trailer.mp4", TRAILER_MAX_BYTES, Kind.CLIP),
        ("Heat (1995)", _FILM, "The Long-trailer.mkv", TRAILER_MAX_BYTES + 1, Kind.DOUBTFUL),
        ("Another (1995)", _FILM, "Heat-trailer.mp4", TRAILER_MAX_BYTES + 1, Kind.CLIP),
        ("Heat (1995)", _FILM, "grp-heat-sample.mkv", _SHORT, Kind.CLIP),
        ("Heat (1995)", _FILM, "grp-heat-sample.mkv", _BIG, Kind.MEDIUM),
        # An episode number makes an episode, unless another video holds it.
        ("Show (2020)", {"Show.S02E02.mkv": _BIG}, "Show.S02E03.The.Sample.mkv", _SHORT, Kind.MEDIUM),
        ("Show (2020)", {"S02E03 - The Sample.mkv": _BIG}, "show.s02e03-sample.mkv", _SHORT, Kind.CLIP),
        ("Show (2020)", {"S02E01-E04 - Pack.mkv": _BIG}, "show.s02e03-sample.mkv", _SHORT, Kind.CLIP),
        ("Show (2020)", {"S02E01-04.mkv": _BIG}, "show.s02e03-sample.mkv", _SHORT, Kind.CLIP),
        ("Show (2020)", {"S02E02.mkv": _BIG}, "S02E03 - The Long-trailer.mkv", _SHORT, Kind.MEDIUM),
        ("Show (2020)", {"S02E02.mkv": _BIG}, "Sample/show.s02e03.mkv", _SHORT, Kind.CLIP),
    ],
)
def test_what_a_video_named_as_a_clip_is(
    folder: str, beside: dict[str, int], below: str, size: int | None, expected: Kind
) -> None:
    """The folder says it, never the name alone."""
    videos: dict[PurePath, int | None] = {PurePath(name): weight for name, weight in beside.items()}
    assert judge_videos(folder, {**videos, PurePath(below): size})[PurePath(below)] is expected


def test_an_archive_or_a_disc_image_may_hold_the_film(tmp_path: Path) -> None:
    """A sample beside the archive still to extract is one; a trailer beside a disc image has its film."""
    sample = _put(tmp_path / "packed", "grp-show.s01e01-sample.mkv")
    (tmp_path / "packed" / "show.rar").write_bytes(b"x")
    trailer = _put(tmp_path / "disc", "any-trailer.mp4")
    _put(tmp_path / "disc", "film.iso", _BIG)

    assert read_videos(tmp_path / "packed").clips == {sample}
    assert read_videos(tmp_path / "disc").clips == {trailer}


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

    assert found == ([], [], [film], [])


def test_the_purge_reads_the_film_bearing_its_folders_name_as_the_medium(tmp_path: Path) -> None:
    """The film titled « …-trailer » under its own folder is no lost medium: re-indexed, its trailer kept."""
    cfg, films = _library(tmp_path)
    film = _put(films / _ITS_OWN[0], _ITS_OWN[1])
    trailer = _put(films / _ITS_OWN[0], f"{_ITS_OWN[0]}-trailer.mp4")

    said = _purge(cfg, "--dry-run")

    assert "0 orphan" in said and "re-index 1" in said and "may be the film" not in said
    assert film.exists() and trailer.exists()


def test_the_purge_reads_a_full_size_film_named_as_a_sample(tmp_path: Path) -> None:
    """« …-sample » from 100 MB up is no extract: its folder is indexed again, and its trailer stays."""
    cfg, films = _library(tmp_path)
    _put(films / "Lune de miel (1954)", "Free-sample.mkv", _BIG)
    _put(films / "Lune de miel (1954)", "Lune de miel (1954)-trailer.mp4")

    said = _purge(cfg, "--dry-run")

    assert "Would purge 0 orphan" in said and "re-index 1" in said


def _row(tmp_path: Path, trailer: Path) -> TrailerState:
    """A row of the former ledger: a trailer written for a folder that is gone."""
    return TrailerState(
        last_attempt="2026-01-01T00:00:00+00:00",
        attempts=1,
        status=TrailerStatus.DOWNLOADED,
        media_path=str(tmp_path / "Gone (1990)"),
        trailer_path=str(trailer),
    )


def test_a_row_of_the_former_ledger_deletes_no_film(tmp_path: Path) -> None:
    """A row says where a trailer was written once: the folder it lies in today is judged, and said once."""
    cfg, films = _library(tmp_path)
    alone = _put(films / _MISNAMED[0], _MISNAMED[1])
    trailer = _put(tmp_path / "Heat (1995)", "Heat (1995)-trailer.mp4")
    _put(tmp_path / "Heat (1995)", "Heat.mkv")
    left = _put(tmp_path / "Ghost (1990)" / "Saison 01" / "Trailers", "Ghost.mp4")
    rows = {str(n): _row(tmp_path, one) for n, one in enumerate((alone, trailer, left))}

    said = _purge(cfg, ledger=rows)

    assert (alone.exists(), trailer.exists(), left.exists()) == (True, True, False)
    assert "Purged 1 " in said and "1 video(s) left: may be the film." in said


@pytest.mark.parametrize("below", ["Trailers", "Saison 01/Trailers"], ids=["show", "season"])
def test_a_row_of_the_former_ledger_deletes_no_trailer_of_a_show_filed_since(tmp_path: Path, below: str) -> None:
    """A show filed after its trailer was written: the row names the folder it left, its episodes are there."""
    cfg, _ = _library(tmp_path)
    show = tmp_path / "Invented Show (2001)"
    _put(show / "Saison 01", "S01E01 - Pilot.mkv", _BIG)
    trailer = _put(show / below, "Invented Show (2001).mp4")

    said = _purge(cfg, ledger={"row": _row(tmp_path, trailer)})

    assert trailer.exists() and "Purged 0 " in said


@pytest.mark.parametrize("hidden", ["root", "season", "film"])
def test_what_cannot_be_read_is_never_gone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hidden: str) -> None:
    """A folder, a season or a film nothing can read: its trailer stays, and a folder is said."""
    cfg, films = _library(tmp_path)
    media = films / "Show (2020)"
    trailer = _put(media, "Show (2020)-trailer.mp4")
    film = _put(media / "Saison 01", "S01E01.mkv")
    refused = {"root": media, "season": media / "Saison 01", "film": film}[hidden]
    listed, read, kind = os.scandir, Path.lstat, Path.is_file

    def scandir(folder: Any) -> Any:
        """Fail on the refused folder alone."""
        if Path(folder) == refused:
            raise PermissionError(str(folder))
        return listed(folder)

    def lstat(path: Path) -> Any:
        """Fail on the refused file alone."""
        if path == refused:
            raise PermissionError(str(path))
        return read(path)

    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(os, "listdir", lambda folder: [one.name for one in scandir(folder)])
    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(Path, "is_file", lambda path: path != refused and kind(path))
    said = _purge(cfg, "--dry-run")

    assert trailer.exists() and "Would purge 0 orphan" in said
    if hidden != "film":
        assert "1 folder(s) not read: nothing of them goes." in said


@pytest.mark.parametrize(
    ("folder", "name", "size"),
    [
        _ITS_OWN,
        _MISNAMED,
        _FULL_SIZE,
        ("Lune de miel (1954)", "The Long Trailer.mkv", _SHORT),
        ("Lune de miel (1954)", "The Extra.mkv", _SHORT),
        ("Lune de miel (1954)", "Free-sample.mkv", _SHORT),
    ],
)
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


@pytest.mark.parametrize("trailer", ["Heat-trailer.mp4", "Heat (1995)-trailer.mp4", "In other words-trailer.mp4"])
def test_a_heavy_trailer_beside_its_film_goes_with_the_lesser_copy(tmp_path: Path, trailer: str) -> None:
    """The application downloads trailers up to 500 MB: such a one blocks no lesser copy."""
    _put(tmp_path / "Heat (1995)", "Heat.mkv", 900 * 1024 * 1024)
    _put(tmp_path / "Heat (1995)", trailer, 400 * 1024 * 1024)

    content = read_folder(tmp_path / "Heat (1995)")

    assert content is not None and (content.others, list(content.videos)) == ((), ["Heat.mkv"])


@pytest.mark.parametrize(("name", "size"), [("The Long-trailer.mkv", _BIG), ("Other-trailer.mkv", _SHORT)])
def test_a_correction_never_moves_it_out(tmp_path: Path, name: str, size: int) -> None:
    """Alone in the folder corrected, it is the film the correction is about."""
    folder = tmp_path / "The Long (1954)"
    _put(folder, name, size)
    assert unproven_files(folder, "movie", WrittenFiles(None)) == ()


def test_the_sort_reads_a_short_film_bearing_its_releases_name(tmp_path: Path) -> None:
    """« The Long-trailer », short, is no clip of its release: its journey does not end as « no film here »."""
    _put(tmp_path / _ITS_OWN[0], _ITS_OWN[1])
    assert may_hold_a_film(tmp_path / _ITS_OWN[0]) is True


def test_the_samples_strip_takes_only_a_sample(tmp_path: Path) -> None:
    """Named as a sample, a short film alone in its folder, or bearing its name, stays and is said; a sample goes."""
    films, journal = tmp_path / "001-MOVIES", RecordingJournal()
    kept = [
        _put(films / "Free-sample (2012)", "Free-sample.mkv"),
        _put(films / "Lune de miel (1954)", "Free-sample.mkv"),
        _put(films / "Show (2020)", "Show.S02E03.The.Sample.mkv"),
        _put(films, "Lone-sample.mkv"),
        _put(films / "Lune (1954)", "The Long-trailer.mkv"),
    ]
    _put(films / "Heat (1995)", "Heat.mkv", _BIG)
    gone = [_put(films / "Heat (1995)", "grp-heat-sample.mkv"), _put(films / "Packed", "grp-packed-sample.mkv")]
    (films / "Packed" / "packed.rar").write_bytes(b"x")

    report = strip_sample_artifacts(films, journal=journal)

    assert all(one.exists() for one in kept) and not any(one.exists() for one in gone)
    said = {one.params["path"] for one in report.reasons if one.code is StepReasonCode.CLEAN_SAMPLE_KEPT}
    assert said == {one.relative_to(tmp_path).as_posix() for one in kept[:4]}


@pytest.mark.parametrize(
    ("show", "video", "size"),
    [
        ("Show (2020)", "Show.S02E03.The.Sample.mkv", 900 * 1024 * 1024),
        ("Show (2020)", "Show.S02E03.The.Sample.mkv", _SHORT),
        ("Show (2020)", "The Long-trailer.mkv", _SHORT),
        ("Proof", "Proof.S01E02.mkv", 900 * 1024 * 1024),
    ],
)
def test_a_release_folder_is_not_emptied_of_an_episode(tmp_path: Path, show: str, video: str, size: int) -> None:
    """An episode titled « The Sample », and every episode of the show « Proof », is no sample: its folder stays."""
    folder, journal = tmp_path / show, RecordingJournal()
    _put(folder / "Saison 01", "S01E01 - Pilot.mkv", _BIG)
    episode = _put(folder / "Release.1080p-GRP", video, size)

    _cleanup_empty_release_dirs(folder, staging_dir=tmp_path, journal=journal, written=WrittenFiles(None))

    assert episode.exists() and journal.rows == []


def test_the_settling_of_two_root_videos_never_takes_it(tmp_path: Path) -> None:
    """Merged onto a folder holding another video, it is neither the older nor the newer: both stay."""
    media, journal = tmp_path / "Lune de miel (1954)", RecordingJournal()
    film, other = _put(media, "The Long-trailer.mkv"), _put(media, "Lune.mkv")
    result = ScrapeResult(media_path=media, media_type="movie")
    result.merged_one_onto_one = True

    settle_root_videos(media, result, staged=True, journal=journal, dry_run=False)

    assert film.exists() and other.exists() and journal.rows == []


@pytest.mark.parametrize("brings", [False, True])
def test_a_replacement_carries_it_only_when_the_new_copy_has_no_trailer(tmp_path: Path, brings: bool) -> None:
    """A film's folder is REPLACED, by the move rule: what it holds goes, save a « …-trailer » the new copy lacks."""
    films, staged = tmp_path / "films", tmp_path / "staging" / "Lune (1954)"
    _put(films / "Lune (1954)", "The Long-trailer.mkv", 4096)
    _put(films / "Lune (1954)", "Lune (1954).mkv", 4096)
    _put(staged, "Lune (1954).mkv", 8192)
    if brings:
        _put(staged, "Lune (1954)-trailer.mp4", 4096)

    assert replace(staged, films / "Lune (1954)")

    assert (films / "Lune (1954)" / "The Long-trailer.mkv").exists() is not brings


def test_the_seeds_own_file_goes_only_with_its_filed_copy(tmp_path: Path) -> None:
    """The download is judged by content, not by name: unfiled, « …-trailer » keeps the seed's files."""
    source, filed = tmp_path / "source", tmp_path / "filed"
    _put(source, "The Long-trailer.mkv", 4096)
    _put(filed, "Lune (1954).mkv", 8192)
    brought = MagicMock(held_by=lambda _source: lambda _path: False)
    assert _uncovered_by(source, filed, brought) == "The Long-trailer.mkv"

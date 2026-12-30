"""The scraper never loses a file: its merges, renames and removals on real trees.

Each test builds a real folder under ``tmp_path`` and runs the scraper's own write over it; only the
provider (``get_movie``), the stream probe and the artwork download are stubbed, never the filesystem
call the rule is about.

- R-1: a root video is removed only after a merge, in this same pass, of two staged folders whose NFO
  ids were read and equal, and never a part file; otherwise every root video stays, with a reason. The
  video rename refuses a taken destination.
- R-2: two folders are merged only when both NFOs' ids are read and equal (the dispatch guard's
  readers); a file never replaces a directory, nor a directory a file. R-10: a ``samefile`` that cannot
  answer is no merge.
- K-1: the scraper journals each destroying act before it, and a journal that does not answer lets
  none start.
"""

from __future__ import annotations

import errno
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.delete_authority import StrictDeletePermit
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import FiledRecords, NoFiledRecords
from personalscraper.indexer.destructive_journal import INTENT_PREFIX
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.rename_service import _merge_dirs
from personalscraper.scraper.scraper import Scraper
from tests._destruction_journal import RecordingJournal
from tests._fake_lengths import video
from tests._written_files import AllOurs

_TMDB_ID = 438631


@pytest.fixture(autouse=True)
def _patch_transport() -> Iterator[None]:
    """Keep the Scraper's init offline (its TVDB client bootstraps through the transport)."""
    mock_instance = MagicMock()
    mock_instance.__enter__.return_value = mock_instance
    mock_instance.post.return_value = {"data": {"token": "mock-jwt"}}
    mock_instance.get.return_value = {}
    with (
        patch("personalscraper.api.transport._http.HttpTransport", return_value=mock_instance),
        patch("personalscraper.api.metadata.tvdb.HttpTransport", return_value=mock_instance),
    ):
        yield


def _scraper(registry: MagicMock, config: Config, journal: RecordingJournal) -> Scraper:
    """A scraper over *config*, its provider registry mocked, journaling into *journal*.

    Args:
        registry: The mocked provider registry.
        config: The test config (its staging is ``tmp_path / "staging"``).
        journal: The destructive journal.

    Returns:
        The scraper.
    """
    settings = MagicMock()
    settings.tmdb_api_key = "fake"
    settings.tvdb_api_key = "fake"
    with patch("personalscraper.api.metadata.tmdb.TMDBClient"):
        return Scraper(
            settings,
            NamingPatterns(),
            config=config,
            event_bus=EventBus(),
            registry=registry,
            journal=journal,
        )


def _movie_data(title: str, year: int, tmdb_id: int = _TMDB_ID) -> dict[str, Any]:
    """TMDB-shaped details of one film.

    Args:
        title: Its title.
        year: Its release year.
        tmdb_id: Its TMDB id.

    Returns:
        The details dict ``get_movie`` answers.
    """
    return {
        "id": tmdb_id,
        "title": title,
        "original_title": title,
        "name": title,
        "original_name": title,
        "overview": "...",
        "vote_average": 7.0,
        "vote_count": 0,
        "genres": [],
        "release_date": f"{year}-01-01",
        "credits": {"cast": [], "crew": []},
        "images": {"posters": [], "backdrops": [], "logos": []},
        "external_ids": {},
        "release_dates": {"results": []},
        "production_countries": [],
        "production_companies": [],
        "origin_country": [],
    }


def _nfo(folder: Path, name: str, tmdb_id: int) -> Path:
    """Write a complete movie NFO carrying *tmdb_id*.

    Args:
        folder: The film's folder.
        name: The NFO's file name.
        tmdb_id: The TMDB id it names.

    Returns:
        The NFO.
    """
    path = folder / name
    path.write_text(f'<movie><title>X</title><uniqueid type="tmdb">{tmdb_id}</uniqueid></movie>', encoding="utf-8")
    return path


def _video(path: Path, payload: bytes, mtime: int) -> Path:
    """Write a video with its content and modification time.

    Args:
        path: The video; its folder is created.
        payload: Its bytes (they tell which file survived).
        mtime: Its modification time.

    Returns:
        The video.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    os.utime(path, (mtime, mtime))
    return path


def _forced(scraper: Scraper, folder: Path, title: str, year: int) -> ScrapeResult:
    """Run the forced movie scrape (« Corriger », and the resolve) on *folder*.

    Args:
        scraper: The scraper.
        folder: The film's folder.
        title: The provider's title.
        year: The provider's year.

    Returns:
        The scrape's result.
    """
    with (
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=_movie_data(title, year)),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
    ):
        return scraper.scrape_movie_forced(folder, _TMDB_ID)


def _root_payloads(folder: Path) -> set[bytes]:
    """The contents of every video at the root of *folder*.

    Args:
        folder: The film's folder.

    Returns:
        Their bytes.
    """
    return {p.read_bytes() for p in folder.iterdir() if p.is_file() and p.suffix in {".mkv", ".avi"}}


def _codes(result: ScrapeResult) -> set[StepReasonCode]:
    """The codes of a result's reasons and of its error.

    Args:
        result: The scrape's result.

    Returns:
        Every code it carries.
    """
    codes = {reason.code for reason in result.reasons}
    if result.code is not None:
        codes.add(result.code)
    return codes


# --- R-1: a root video goes only after a proven merge, never a part --------------------------------------------


@pytest.mark.parametrize(
    ("older", "newer", "code"),
    [
        ("Kill.Bill.CD1.avi", "Kill.Bill.CD3.avi", StepReasonCode.SCRAPE_PIECE_HELD),
        ("Kill.Bill.CD1.avi", "Kill.Bill.avi", StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT),
        ("Kill.Bill.1080p.mkv", "Kill.Bill.720p.mkv", StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT),
    ],
    ids=["a-part-missing", "a-part-and-another", "two-releases-no-merge"],
)
def test_two_root_videos_with_no_merge_both_stay_with_a_reason(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config, older: str, newer: str, code: StepReasonCode
) -> None:
    """R-1: with no merge in this pass every root video stays, unrenamed, and the scrape says why.

    Before: the newest-mtime video was kept and every other root video unlinked (CD1 of a two-part film).
    """
    folder = test_config.paths.staging_dir / "001-MOVIES" / "Kill Bill (2003)"
    _video(folder / older, b"OLDER", 1_000_000)
    _video(folder / newer, b"NEWER", 2_000_000)
    journal = RecordingJournal()

    result = _forced(_scraper(mock_registry, test_config, journal), folder, "Kill Bill", 2003)

    assert {p.name for p in folder.iterdir() if p.suffix in {".mkv", ".avi"}} == {older, newer}
    assert _root_payloads(folder) == {b"OLDER", b"NEWER"}
    assert code in ({result.refusal.code} if result.refusal is not None else _codes(result))
    assert [row for row in journal.rows if row["op"] == "delete"] == []


@pytest.mark.parametrize(("beside", "read"), [(True, "Film"), (False, None)], ids=["beside-its-film", "alone"])
def test_the_sample_of_the_film_sample_never_takes_its_place(
    mock_registry: MagicMock, test_config: Config, beside: bool, read: str | None
) -> None:
    """In « Sample (2019) », a small and more recent ``sample.mkv`` is not renamed, read into the sheet nor removed."""
    folder = test_config.paths.staging_dir / "001-MOVIES" / "Sample (2019)"
    if beside:
        _video(folder / "Film.2019.1080p.mkv", b"Film", 1_000_000)
    clip = _video(folder / "sample.mkv", b"CLIP", 2_000_000)
    journal = RecordingJournal()
    scraper = _scraper(mock_registry, test_config, journal)
    streams: list[bytes] = []

    def read_streams(video: Path) -> None:
        """Remember which video the sheet describes."""
        streams.append(video.read_bytes())

    with (
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=_movie_data("Sample", 2019)),
        patch("personalscraper.scraper.scraper.extract_stream_info", side_effect=read_streams),
        patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
    ):
        scraper.scrape_movie_forced(folder, _TMDB_ID)

    assert streams == ([read.encode()] if read else [])
    assert _root_payloads(folder) == ({b"Film", b"CLIP"} if beside else {b"CLIP"})
    assert clip.exists() and [row for row in journal.rows if row["op"] == "delete"] == []


def test_the_video_rename_refuses_a_taken_destination(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-1 (movie_service.py:465): the canonical video name already taken is not written over.

    The newest video sits in a sub-folder; the root holds ``Dune.mkv``, the canonical name. Before: the
    rename replaced ``Dune.mkv`` with the sub-folder's file.
    """
    folder = test_config.paths.staging_dir / "001-MOVIES" / "Dune (2021)"
    _video(folder / "Dune.mkv", b"ROOT", 1_000_000)
    _video(folder / "Remux" / "Dune.2021.2160p.mkv", b"EXTRA", 2_000_000)

    result = _forced(_scraper(mock_registry, test_config, RecordingJournal()), folder, "Dune", 2021)

    assert (folder / "Dune.mkv").read_bytes() == b"ROOT"
    assert (folder / "Remux" / "Dune.2021.2160p.mkv").read_bytes() == b"EXTRA"
    assert StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED in _codes(result)


def test_a_proven_merge_keeps_the_newest_video_and_journals_the_removal_first(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-1 + R-2 + K-1: two staged folders whose NFO ids are equal merge; the older root video goes, journaled.

    The operator's « the latest download stays » holds for the same film, proven by its ids.
    """
    movies = test_config.paths.staging_dir / "001-MOVIES"
    source = movies / "Gourou (2025)"
    target = movies / "Gourou (2026)"
    _video(source / "A.mkv", b"OLD", 1_000_000)
    _nfo(source, "movie.nfo", _TMDB_ID)
    _video(target / "B.mkv", b"NEW", 2_000_000)
    _nfo(target, "Gourou.nfo", _TMDB_ID)
    journal = RecordingJournal()

    result = _forced(_scraper(mock_registry, test_config, journal), source, "Gourou", 2026)

    assert result.error is None
    assert not source.exists()
    assert _root_payloads(target) == {b"NEW"}
    removed = [row for row in journal.rows if row["op"] == "delete"]
    assert [str(row["detail"]).startswith(INTENT_PREFIX) for row in removed] == [True, False]
    assert removed[0]["path"] == str(target / "A.mkv")
    merged = [row for row in journal.rows if row["op"] == "overwrite"]
    assert merged and str(merged[0]["detail"]).startswith(INTENT_PREFIX)


def _merged(
    registry: MagicMock, config: Config, older: tuple[str, bytes], newer: tuple[str, bytes]
) -> tuple[ScrapeResult, Path, RecordingJournal]:
    """Scrape a staged film into the folder of the same film, their ids equal, each holding one video.

    Args:
        registry: The mocked providers.
        config: The test's config.
        older: The first video's name and bytes.
        newer: The later one's.

    Returns:
        The result, the folder both are in, and the journal.
    """
    movies = config.paths.staging_dir / "001-MOVIES"
    source, target = movies / "Origines (2017)", movies / "Origines (2018)"
    _video(source / older[0], older[1], 1_000_000)
    _nfo(source, "movie.nfo", _TMDB_ID)
    _video(target / newer[0], newer[1], 2_000_000)
    _nfo(target, "Origines.nfo", _TMDB_ID)
    journal = RecordingJournal()
    return _forced(_scraper(registry, config, journal), source, "Origines", 2018), target, journal


@pytest.mark.parametrize("newer", ["Origines.1080p.mkv", "Origines-part3.mkv"], ids=["another-copy", "another-part"])
def test_a_proven_merge_never_removes_a_part_file(mock_registry: MagicMock, test_config: Config, newer: str) -> None:
    """R-1: even after a proven merge, a part file (``cdN``, ``partN``, ``discN``) is never removed."""
    _, target, journal = _merged(mock_registry, test_config, ("Origines-part1.mkv", b"PART1"), (newer, b"NEWER"))

    assert _root_payloads(target) == {b"PART1", b"NEWER"}
    assert (target / "Origines-part1.mkv").is_file()
    assert [row for row in journal.rows if row["op"] == "delete"] == []


def test_a_proven_merge_keeps_a_part_told_by_a_word_or_a_roman_number(
    mock_registry: MagicMock, test_config: Config
) -> None:
    """« Part II » is a part as « part2 » is. Before, it was read as another copy of the film, and removed."""
    _, target, journal = _merged(
        mock_registry, test_config, ("Origines.Part.II.mkv", b"PART2"), ("Origines.1080p.mkv", b"NEWER")
    )

    assert _root_payloads(target) == {b"PART2", b"NEWER"}
    assert [row for row in journal.rows if row["op"] == "delete"] == []


def test_a_proven_merge_of_both_parts_names_them_as_one_film(mock_registry: MagicMock, test_config: Config) -> None:
    """All its parts are there: Plex joins them."""
    parts = [(f"Origines-part{n}.mkv", f"PART{n}".encode()) for n in (1, 2)]
    result, target, _ = _merged(mock_registry, test_config, parts[0], parts[1])

    assert {(target / f"Origines - cd{n}.mkv").read_bytes() for n in (1, 2)} == {b"PART1", b"PART2"}
    assert result.error is None


@pytest.mark.parametrize("later", [video(12, "short"), video(119, "its sound goes on", stops_at=117)])
def test_a_proven_merge_never_removes_the_whole_film_for_a_short_one(
    mock_registry: MagicMock, test_config: Config, later: bytes
) -> None:
    """The later video is 12 minutes of a film of 119, or its pictures stop two minutes before the other's."""
    whole, short = ("Origines.1080p.mkv", video(119, "whole")), ("Origines.720p.mkv", later)
    result, target, journal = _merged(mock_registry, test_config, whole, short)

    assert _root_payloads(target) == {whole[1], short[1]}
    assert [row for row in journal.rows if row["op"] == "delete"] == []
    assert StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT in _codes(result)


# --- R-2 / R-10: a merge needs both ids read and equal ---------------------------------------------------------


@pytest.mark.parametrize("source_id", [None, 999], ids=["source-without-nfo", "source-other-id"])
def test_a_folder_is_never_merged_into_another_on_its_name_alone(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config, source_id: int | None
) -> None:
    """R-2: the canonical name taken by a folder not proven the same film is no merge; the medium asks.

    Before: the merge ran on the name alone, the target's same-named files were replaced and R-1 then
    removed one of the two videos.
    """
    movies = test_config.paths.staging_dir / "001-MOVIES"
    source = movies / "Aladdin 1992 GoodTimes"
    target = movies / "Aladdin (1992)"
    _video(source / "Aladdin.mkv", b"GOODTIMES", 2_000_000)
    if source_id is not None:
        _nfo(source, "movie.nfo", source_id)
    _video(target / "Aladdin.mkv", b"DISNEY", 1_000_000)
    target_nfo = _nfo(target, "Aladdin.nfo", _TMDB_ID)

    result = _forced(_scraper(mock_registry, test_config, RecordingJournal()), source, "Aladdin", 1992)

    assert result.error is not None
    assert result.code is StepReasonCode.SCRAPE_MERGE_IDENTITY_UNVERIFIED
    assert (source / "Aladdin.mkv").read_bytes() == b"GOODTIMES"
    assert (target / "Aladdin.mkv").read_bytes() == b"DISNEY"
    assert f'type="tmdb">{_TMDB_ID}<' in target_nfo.read_text(encoding="utf-8")


def test_a_samefile_that_cannot_answer_is_no_merge(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-10: ``samefile`` raising on the canonical folder is « unknown », never « distinct »: no merge.

    ``samefile`` is the filesystem's answer, stubbed to fail as an EIO would; the function under test is
    the rename. Before: the unknown was read as two distinct folders and merged.
    """
    movies = test_config.paths.staging_dir / "001-MOVIES"
    source = movies / "Wargames 1983"
    target = movies / "WarGames (1983)"
    _video(source / "Wargames.mkv", b"SOURCE", 2_000_000)
    _nfo(source, "movie.nfo", _TMDB_ID)
    _video(target / "WarGames.mkv", b"TARGET", 1_000_000)
    _nfo(target, "WarGames.nfo", _TMDB_ID)

    def _eio(self: Path, other: object) -> bool:
        raise OSError(errno.EIO, "Input/output error")

    with patch.object(Path, "samefile", _eio):
        result = _forced(_scraper(mock_registry, test_config, RecordingJournal()), source, "WarGames", 1983)

    assert result.error is not None
    assert (source / "Wargames.mkv").read_bytes() == b"SOURCE"
    assert (target / "WarGames.mkv").read_bytes() == b"TARGET"


def test_a_file_never_replaces_a_directory_in_a_merge(tmp_path: Path) -> None:
    """R-2: a source FILE named like a target DIRECTORY leaves the directory whole; the item counts failed.

    Before: ``_merge_dirs`` moved the file beside it and then ``rmtree``'d the target directory.
    """
    source = tmp_path / "source"
    target = tmp_path / "target"
    (source).mkdir()
    (source / "Extras").write_bytes(b"a file")
    kept = target / "Extras" / "Making.Of.mkv"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"MAKING OF")

    moved, failed = _merge_dirs(source, target)

    assert kept.read_bytes() == b"MAKING OF"
    assert (source / "Extras").read_bytes() == b"a file"
    assert (moved, failed) == (0, 1)


def test_a_merge_collision_sets_the_target_aside_until_the_move_succeeded(tmp_path: Path) -> None:
    """R-2 / K-4b: on a name collision the source's copy replaces the target's, and nothing hidden is left.

    The target's file is moved aside, the source's moved in, and only then is the aside removed.
    """
    source = tmp_path / "source"
    target = tmp_path / "target"
    (source / "Saison 01").mkdir(parents=True)
    (target / "Saison 01").mkdir(parents=True)
    (source / "Saison 01" / "S01E01 - Pilot.mkv").write_bytes(b"NEW")
    (target / "Saison 01" / "S01E01 - Pilot.mkv").write_bytes(b"OLD")

    moved, failed = _merge_dirs(source, target)

    assert (moved, failed) == (1, 0)
    assert (target / "Saison 01" / "S01E01 - Pilot.mkv").read_bytes() == b"NEW"
    assert sorted(p.name for p in (target / "Saison 01").iterdir()) == ["S01E01 - Pilot.mkv"]
    assert not source.exists()


# --- K-1: the journal is asked before any act ------------------------------------------------------------------


def test_a_journal_that_does_not_answer_lets_no_merge_start(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """K-1 / R-5: with the journal unreachable the proven merge is not done and the scrape fails, told."""
    movies = test_config.paths.staging_dir / "001-MOVIES"
    source = movies / "Gourou (2025)"
    target = movies / "Gourou (2026)"
    _video(source / "A.mkv", b"OLD", 1_000_000)
    _nfo(source, "movie.nfo", _TMDB_ID)
    _video(target / "B.mkv", b"NEW", 2_000_000)
    _nfo(target, "Gourou.nfo", _TMDB_ID)
    journal = RecordingJournal(reachable=False)

    result = _forced(_scraper(mock_registry, test_config, journal), source, "Gourou", 2026)

    assert result.error is not None
    assert (source / "A.mkv").read_bytes() == b"OLD"
    assert _root_payloads(target) == {b"NEW"}
    assert journal.rows == []


# --- R-3: an organised episode goes only for a file covering every episode it covers, once that file is in place --


def _show(tmp_path: Path) -> Path:
    """A staged show folder with its ``Saison 01``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The show's folder.
    """
    show = tmp_path / "staging" / "002-TVSHOWS" / "Show (2020)"
    (show / "Saison 01").mkdir(parents=True)
    return show


def test_a_single_episode_never_replaces_an_organised_double_episode(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-3: ``S01E01-E02`` organised and a root ``S01E01``: the double stays, the root file is not moved over it.

    Before: the organised file was unlinked because the root file's name carried S01E01: E02 lost.
    """
    show = _show(tmp_path)
    double = _video(show / "Saison 01" / "S01E01-E02 - Pilot.mkv", b"DOUBLE", 1_000_000)
    single = _video(show / "Show.S01E01.1080p.mkv", b"SINGLE", 2_000_000)
    journal = RecordingJournal()

    organised, repaired = _scraper(mock_registry, test_config, journal)._repair_season_dir(show)

    assert double.read_bytes() == b"DOUBLE"
    assert single.read_bytes() == b"SINGLE"
    assert (1, 1) in organised
    assert repaired is False
    assert journal.rows == []


def test_the_same_episode_replaces_the_organised_one_only_once_in_place(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-3: the operator's « latest download supersedes » for the same episode: the new file takes its place.

    The organised file is set aside, the root file moved in under its name, and only then is the aside
    removed, journaled first. Before: the organised file was unlinked before the root file had moved.
    """
    show = _show(tmp_path)
    organised_file = _video(show / "Saison 01" / "S01E01 - Pilot.mkv", b"OLD", 1_000_000)
    root = _video(show / "Show.S01E01.1080p.mkv", b"NEW", 2_000_000)
    journal = RecordingJournal()

    organised, repaired = _scraper(mock_registry, test_config, journal)._repair_season_dir(show)

    assert organised_file.read_bytes() == b"NEW"
    assert not root.exists()
    assert sorted(p.name for p in (show / "Saison 01").iterdir()) == ["S01E01 - Pilot.mkv"]
    assert (1, 1) in organised
    assert repaired is True
    removed = [row for row in journal.rows if row["op"] == "delete"]
    assert [str(row["detail"]).startswith(INTENT_PREFIX) for row in removed] == [True, False]


# --- R-7: the root duplicates of one key -------------------------------------------------------------------------


def test_a_newer_single_never_removes_an_older_double_at_the_root(tmp_path: Path) -> None:
    """R-7: ``S01E01E02`` and a newer ``S01E01`` at the root: the double stays, the single is filed.

    Before: every candidate but the newest was unlinked on its mtime: E02 lost.
    """
    from personalscraper.scraper.existing_validator_repair import _dedup_and_move_root_episode

    show = _show(tmp_path)
    double = _video(show / "Show.S01E01E02.MULTi.1080p.mkv", b"DOUBLE", 1_000_000)
    single = _video(show / "Show.S01E01.FRENCH.720p.mkv", b"SINGLE", 2_000_000)

    _dedup_and_move_root_episode(
        show,
        1,
        1,
        [double, single],
        {(1, 1): {"title": "Pilot"}},
        NamingPatterns(),
        False,
        journal=RecordingJournal(),
    )

    assert double.read_bytes() == b"DOUBLE"
    assert (show / "Saison 01" / "S01E01 - Pilot.mkv").read_bytes() == b"SINGLE"


def test_the_root_episode_move_refuses_a_taken_destination(tmp_path: Path) -> None:
    """R-7 (existing_validator_repair.py:205): the episode's canonical name taken in its season is not written over."""
    from personalscraper.scraper.existing_validator_repair import _dedup_and_move_root_episode

    show = _show(tmp_path)
    filed = _video(show / "Saison 01" / "S01E02 - Second.mkv", b"FILED", 1_000_000)
    root = _video(show / "Show.S01E02.mkv", b"ROOT", 2_000_000)

    _dedup_and_move_root_episode(
        show, 1, 2, [root], {(1, 2): {"title": "Second"}}, NamingPatterns(), False, journal=RecordingJournal()
    )

    assert filed.read_bytes() == b"FILED"
    assert root.read_bytes() == b"ROOT"


def test_a_root_duplicate_goes_only_once_the_keeper_is_in_place(tmp_path: Path) -> None:
    """R-7: two copies of the same episode: the newest is filed first, then the older removed, journaled."""
    from personalscraper.scraper.existing_validator_repair import _dedup_and_move_root_episode

    show = _show(tmp_path)
    older = _video(show / "Show.S01E03.720p.mkv", b"OLDER", 1_000_000)
    newer = _video(show / "Show.S01E03.1080p.mkv", b"NEWER", 2_000_000)
    journal = RecordingJournal()

    _dedup_and_move_root_episode(
        show, 1, 3, [older, newer], {(1, 3): {"title": "Third"}}, NamingPatterns(), False, journal=journal
    )

    assert (show / "Saison 01" / "S01E03 - Third.mkv").read_bytes() == b"NEWER"
    assert not older.exists()
    removed = [row for row in journal.rows if row["op"] == "delete"]
    assert removed[0]["path"] == str(older) and str(removed[0]["detail"]).startswith(INTENT_PREFIX)


# --- R-6: release folders --------------------------------------------------------------------------------------


def test_a_staged_release_folder_holding_subtitles_stays(tmp_path: Path) -> None:
    """R-6: a release folder whose video left but whose ``Subs/`` remain is kept, in staging.

    Before: any non-season folder without a video was ``rmtree``'d with its subtitles.
    """
    from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs

    show = _show(tmp_path)
    srt = show / "The.Bear.S03E01.1080p.WEB.h264-ETHEL" / "Subs" / "French.srt"
    srt.parent.mkdir(parents=True)
    srt.write_bytes(b"1\n00:00:01,000 --> 00:00:02,000\nBonjour\n")

    removed = _cleanup_empty_release_dirs(
        show, staging_dir=tmp_path / "staging", journal=RecordingJournal(), written=AllOurs()
    )

    assert srt.is_file()
    assert removed == 0


def test_a_filed_show_folder_is_never_cleaned(tmp_path: Path) -> None:
    """R-6: never on a library folder (« Corriger » on a filed show): ``Bonus/livret.pdf`` stays.

    Before: the cleanup ran on whatever folder the scrape wrote, the library's included.
    """
    from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs

    show = tmp_path / "Disk1" / "Series" / "Kaamelott (2005)"
    booklet = show / "Bonus" / "livret.pdf"
    booklet.parent.mkdir(parents=True)
    booklet.write_bytes(b"%PDF")

    removed = _cleanup_empty_release_dirs(
        show, staging_dir=tmp_path / "staging", journal=RecordingJournal(), written=AllOurs()
    )

    assert booklet.is_file()
    assert removed == 0


def test_a_release_folder_with_a_subfolder_that_cannot_be_listed_stays(tmp_path: Path) -> None:
    """R-6: a listing that fails is no proof of « no video »: the release folder stays whole.

    ``rglob`` skips the unlistable folder without a word (Python 3.12), so the folder read as video-less.
    """
    from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs

    show = _show(tmp_path)
    release = show / "Show.S01.1080p-GRP"
    residual = release / "release.nfo"
    locked = release / "locked"
    locked.mkdir(parents=True)
    residual.write_bytes(b"nfo")
    _video(locked / "Show.S01E05.mkv", b"EP5", 1_000_000)
    locked.chmod(0)
    try:
        removed = _cleanup_empty_release_dirs(
            show, staging_dir=tmp_path / "staging", journal=RecordingJournal(), written=AllOurs()
        )
    finally:
        locked.chmod(0o755)

    assert residual.is_file()
    assert (locked / "Show.S01E05.mkv").read_bytes() == b"EP5"
    assert removed == 0


def test_a_staged_residual_release_folder_goes_journaled(tmp_path: Path) -> None:
    """R-6 / K-1: a staged release folder holding only a residual NFO is removed, its intent row first."""
    from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs

    show = _show(tmp_path)
    release = show / "Show.S01E01.1080p-GRP"
    release.mkdir()
    (release / "release.nfo").write_bytes(b"nfo")
    journal = RecordingJournal()

    removed = _cleanup_empty_release_dirs(show, staging_dir=tmp_path / "staging", journal=journal, written=AllOurs())

    assert removed == 1
    assert not release.exists()
    assert [str(row["detail"]).startswith(INTENT_PREFIX) for row in journal.rows] == [True, False]
    assert journal.rows[0]["path"] == str(release)


# --- R-8: a season the provider does not list ------------------------------------------------------------------


def test_a_phantom_season_file_is_not_renamed_unless_invented_names_are_allowed(tmp_path: Path) -> None:
    """R-8: with ``allow_synthetic_rename`` off, ``S05E02`` against a catalogue S01..S04 stays unrenamed.

    Before: the remap to ``(S04, E02)`` ran before the setting's gate and gave the file S04E02's ids.
    """
    from personalscraper.scraper.episode_manager import match_episode_files

    video = tmp_path / "Show.S05E02.1080p.mkv"
    video.touch()
    api_episodes = {
        (s, e): {"title": f"S{s}E{e}", "tvdb_episode_id": f"{s}{e}"} for s in range(1, 5) for e in range(1, 9)
    }

    kept = match_episode_files([video], api_episodes, allow_synthetic_rename=False)
    invented = match_episode_files([video], api_episodes, allow_synthetic_rename=True)

    assert video not in kept
    assert invented[video]["season"] == 4


# --- K-7 / K-10: an episode NFO that cannot be read or written ---------------------------------------------------


_MEDIAELCH = (
    '<?xml version="1.0"?><episodedetails><title>Titre</title><season>1</season><episode>3</episode>'
    "<plot>Written by hand in MediaElch.</plot></episodedetails>"
)


def test_an_episode_nfo_that_cannot_be_read_is_left_and_reported(tmp_path: Path) -> None:
    """K-7: unreadable is not unusable: an NFO denied to read keeps its content, and the scrape says it.

    Before: the read error made it « unusable » and the generator's skeleton replaced it.
    """
    from personalscraper.naming_patterns import PATTERNS
    from personalscraper.scraper.nfo_generator import NFOGenerator
    from tests.scraper.test_regression_dev2_episode_ids import _make_mixin

    show = _show(tmp_path)
    video = show / "Show.S01E03.mkv"
    video.write_bytes(b"x")
    stem = PATTERNS.format("episode_video", Season=1, Episode=3, EpisodeTitle="Titre")
    nfo = show / "Saison 01" / f"{stem}.nfo"
    nfo.write_text(_MEDIAELCH, encoding="utf-8")
    mixin = _make_mixin()
    mixin._nfo = NFOGenerator()
    mixin.dry_run = False
    matched = {video: {"season": 1, "episode": 3, "api_title": "Titre", "still_path": "", "fallback": False}}
    reasons: list[StepReason] = []

    nfo.chmod(0)
    try:
        mixin._generate_episode_nfos(matched, show, {"name": "Show", "networks": []}, reasons=reasons)
    finally:
        nfo.chmod(0o644)

    assert nfo.read_text(encoding="utf-8") == _MEDIAELCH
    assert [r.code for r in reasons] == [StepReasonCode.SCRAPE_EPISODE_NFO_UNREADABLE]


_AUGMENT_SCRIPT = """
import resource, signal, sys
from pathlib import Path
from personalscraper.scraper._xref import augment_episode_nfo_with_xref
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (64, 64))
augment_episode_nfo_with_xref(Path(sys.argv[1]), {"tvdb_episode_id": "9001", "tmdb_episode_id": "5555"})
"""


def test_an_xref_upgrade_that_fails_mid_write_leaves_the_nfo_whole(tmp_path: Path) -> None:
    """K-10: the xref upgrade writes through a temporary file: a write cut short leaves the NFO as it was.

    A real cut: the child process may write 64 bytes per file (``RLIMIT_FSIZE``), so the write fails
    with EFBIG part-way, as ENOSPC would. Before: the in-place write truncated the NFO first.
    """
    import subprocess
    import sys

    nfo = tmp_path / "S01E03 - Titre.nfo"
    nfo.write_text(_MEDIAELCH, encoding="utf-8")

    # Its output goes to pipes, which the file-size limit does not bound.
    subprocess.run(  # noqa: S603
        [sys.executable, "-c", _AUGMENT_SCRIPT, str(nfo)], check=True, timeout=60, capture_output=True
    )

    assert nfo.read_text(encoding="utf-8") == _MEDIAELCH


def test_a_landing_left_by_an_earlier_merge_is_never_overwritten(tmp_path: Path) -> None:
    """A ``.merging-`` landing an interrupted merge left may hold the only copy: nothing moves onto it."""
    source = tmp_path / "src"
    target = tmp_path / "dst"
    source.mkdir()
    target.mkdir()
    (source / "ep.mkv").write_bytes(b"incoming")
    (target / "ep.mkv").write_bytes(b"in place")
    left = target / ".merging-ep.mkv"
    left.write_bytes(b"only copy")

    assert _merge_dirs(source, target) == (0, 1)
    assert left.read_bytes() == b"only copy"
    assert (source / "ep.mkv").read_bytes() == b"incoming"
    assert (target / "ep.mkv").read_bytes() == b"in place"


# --- Tests added for the mutations the first set let survive ------------------------------------------------------


def test_merge_dirs_reads_a_samefile_that_cannot_answer_as_no_merge(tmp_path: Path) -> None:
    """R-10, at ``_merge_dirs`` itself (its other callers reach it with no rename guard before it).

    ``samefile`` is the filesystem's answer, stubbed to fail as an EIO would. Before: ``pass`` ⇒ the merge
    ran on folders that may be one, unlinking each item against itself.
    """
    source = tmp_path / "src"
    target = tmp_path / "dst"
    source.mkdir()
    target.mkdir()
    (source / "ep.mkv").write_bytes(b"SOURCE")
    (target / "ep.mkv").write_bytes(b"TARGET")

    def _eio(self: Path, other: object) -> bool:
        raise OSError(errno.EIO, "Input/output error")

    with patch.object(Path, "samefile", _eio):
        counts = _merge_dirs(source, target)

    assert counts == (0, 1)
    assert (source / "ep.mkv").read_bytes() == b"SOURCE"
    assert (target / "ep.mkv").read_bytes() == b"TARGET"


def test_a_proven_merge_outside_the_staging_removes_no_root_video(tmp_path: Path) -> None:
    """R-1: a library folder (not staged) keeps every root video, even after a proven merge."""
    from personalscraper.scraper._root_videos import settle_root_videos

    movie = tmp_path / "library" / "Gourou (2026)"
    _video(movie / "A.mkv", b"OLD", 1_000_000)
    _video(movie / "B.mkv", b"NEW", 2_000_000)
    result = ScrapeResult(media_path=movie, media_type="movie", action="scraped", merged=True)
    journal = RecordingJournal()

    single = settle_root_videos(movie, result, staged=False, journal=journal, dry_run=False)

    assert single is False
    assert _root_payloads(movie) == {b"OLD", b"NEW"}
    assert journal.rows == []
    assert StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT in _codes(result)


def test_a_root_video_whose_time_cannot_be_read_removes_none(tmp_path: Path) -> None:
    """R-1: an unread modification time proves no order: after a proven merge, both videos stay.

    The listing reads the folder for real; the filesystem's ``stat`` then fails (EIO) for one video, as a
    failing disk would. The function under test, ``settle_root_videos``, is not stubbed.
    """
    from personalscraper.scraper import _root_videos

    movie = tmp_path / "staging" / "001-MOVIES" / "Gourou (2026)"
    _video(movie / "A.mkv", b"OLD", 1_000_000)
    _video(movie / "B.mkv", b"NEW", 2_000_000)
    result = ScrapeResult(media_path=movie, media_type="movie", action="scraped", merged=True)
    listed = _root_videos.root_feature_videos
    real_stat = Path.stat
    failing = {"on": False}

    def _list_then_fail(folder: Path) -> list[Path]:
        videos = listed(folder)
        failing["on"] = True
        return videos

    def _stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        if failing["on"] and self.name == "A.mkv":
            raise OSError(errno.EIO, "Input/output error")
        return real_stat(self, *args, **kwargs)  # type: ignore[arg-type]

    with patch.object(_root_videos, "root_feature_videos", _list_then_fail), patch.object(Path, "stat", _stat):
        single = _root_videos.settle_root_videos(movie, result, staged=True, journal=RecordingJournal(), dry_run=False)

    assert single is False
    assert _root_payloads(movie) == {b"OLD", b"NEW"}


def test_a_season_pack_nfo_that_cannot_be_read_is_left_and_reported(tmp_path: Path) -> None:
    """K-7, the season pack's writer: an NFO denied to read is no « unusable » one: it is left, the scrape says it."""
    from personalscraper.naming_patterns import PATTERNS
    from personalscraper.scraper.nfo_generator import NFOGenerator
    from tests.scraper.test_regression_dev2_episode_ids import _make_mixin

    show = _show(tmp_path)
    video = show / "Show.S01.COMPLETE.mkv"
    video.write_bytes(b"x")
    stem = PATTERNS.format("episode_video_range", Season=1, EpisodeStart=1, EpisodeEnd=2, EpisodeTitle="Pilot")
    nfo = show / "Saison 01" / f"{stem}.nfo"
    nfo.write_text(_MEDIAELCH, encoding="utf-8")
    mixin = _make_mixin()
    mixin._nfo = NFOGenerator()
    mixin.dry_run = False
    info = {"season": 1, "episode": 1, "episode_end": 2, "api_title": "Pilot", "still_path": "", "is_season_pack": True}
    reasons: list[StepReason] = []

    nfo.chmod(0)
    try:
        mixin._generate_season_pack_nfo(video, info, show, "Show", "", "", reasons=reasons)
    finally:
        nfo.chmod(0o644)

    assert nfo.read_text(encoding="utf-8") == _MEDIAELCH
    assert [r.code for r in reasons] == [StepReasonCode.SCRAPE_EPISODE_NFO_UNREADABLE]


def test_an_aside_left_by_an_earlier_replace_is_never_overwritten(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-3: a ``.replacing-`` aside already there may hold the only copy: nothing moves, both stay."""
    show = _show(tmp_path)
    organised_file = _video(show / "Saison 01" / "S01E01 - Pilot.mkv", b"OLD", 1_000_000)
    left = show / "Saison 01" / ".replacing-S01E01 - Pilot.mkv"
    left.write_bytes(b"ONLY COPY")
    root = _video(show / "Show.S01E01.1080p.mkv", b"NEW", 2_000_000)

    _scraper(mock_registry, test_config, RecordingJournal())._repair_season_dir(show)

    assert left.read_bytes() == b"ONLY COPY"
    assert organised_file.read_bytes() == b"OLD"
    assert root.read_bytes() == b"NEW"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_a_replace_whose_move_is_refused_puts_the_organised_file_back(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-3: the root file cannot leave the show folder (real ``chmod 555``): the organised file is put back."""
    show = _show(tmp_path)
    organised_file = _video(show / "Saison 01" / "S01E01 - Pilot.mkv", b"OLD", 1_000_000)
    root = _video(show / "Show.S01E01.1080p.mkv", b"NEW", 2_000_000)

    show.chmod(0o555)
    try:
        organised, _ = _scraper(mock_registry, test_config, RecordingJournal())._repair_season_dir(show)
    finally:
        show.chmod(0o755)

    assert organised_file.read_bytes() == b"OLD"
    assert root.read_bytes() == b"NEW"
    assert sorted(p.name for p in (show / "Saison 01").iterdir()) == ["S01E01 - Pilot.mkv"]
    assert (1, 1) in organised


# --- A library folder scraped in place: never merged, and what it owes follows its name ------------------------


def _in_library(tmp_path: Path, name: str, payload: bytes, tmdb_id: int = _TMDB_ID) -> Path:
    """A film's folder on a library disk, outside the staging.

    Args:
        tmp_path: The test's folder.
        name: The folder's name.
        payload: Its video's content.
        tmdb_id: The id its NFO names.

    Returns:
        The folder.
    """
    folder = tmp_path / "disk" / "films" / name
    _video(folder / "Film.mkv", payload, 1_000_000)
    _nfo(folder, "Film.nfo", tmdb_id)
    return folder


def _filing(scraper: Scraper, filings: FiledRecords | None) -> Scraper:
    """Give a scraper what is recorded of the library's folders.

    Args:
        scraper: The scraper.
        filings: The records; ``None`` when they could not be opened.

    Returns:
        The scraper.
    """
    scraper._filings = filings
    return scraper


def test_a_library_folder_is_never_merged_into_another_of_its_own_id(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """Two library folders under one id: the one scraped in place would take the other's name, and neither loses a file.

    Killed by: merging on equal NFO ids outside the staging (the other folder's video was unlinked, no permit asked).
    """
    uncut = _in_library(tmp_path, "Film [UNCUT] (1994)", b"UNCUT")
    good = _in_library(tmp_path, "Film (1994)", b"GOOD")
    journal = RecordingJournal()

    result = _forced(_filing(_scraper(mock_registry, test_config, journal), NoFiledRecords()), uncut, "Film", 1994)

    assert (good / "Film.mkv").read_bytes() == b"GOOD"
    assert (uncut / "Film.mkv").read_bytes() == b"UNCUT"
    assert (result.action, result.folder_taken, result.merged) == ("error", "Film (1994)", False)
    assert journal.rows == []


@pytest.mark.parametrize("pathless", [False, True], ids=["obligation-with-its-path", "obligation-found-by-its-filing"])
def test_a_library_folder_renamed_by_its_scrape_still_owes_its_seeding(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config, pathless: bool
) -> None:
    """The deletion permit vetoes the folder before its rename and after it, whichever record names it.

    Killed by: renaming the folder alone (the permit then answered ALLOW under the new name).
    """
    folder = _in_library(tmp_path, "Film A (2001)", b"OWED")
    db_path = tmp_path / "owed" / "acquire.db"
    db_path.parent.mkdir()
    economies = {"invented": TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=10**9)}
    permit = StrictDeletePermit(db_path, economies=economies)
    info_hash = "a" * 40
    with closing(build_acquire_store(AcquireConfig(db_path=db_path))) as store:
        store.seed.add(
            SeedObligation(
                info_hash=info_hash,
                source_tracker="invented",
                min_seed_time_s=10**9,
                min_ratio=1.0,
                added_at=1_700_000_000,
                dispatched_path=None if pathless else str(folder),
            )
        )
        store._conn.execute(
            "INSERT INTO staging_provenance (info_hash, dispatch_path, status) VALUES (?, ?, 'dispatched')",
            (info_hash, str(folder / "Film.mkv")),
        )
        assert permit.may_delete(folder) != ALLOW

        result = _forced(
            _filing(_scraper(mock_registry, test_config, RecordingJournal()), store.seed), folder, "Film B", 2002
        )

    renamed = folder.with_name("Film B (2002)")
    assert (result.error, result.media_path, folder.exists()) == (None, renamed, False)
    assert permit.may_delete(renamed) != ALLOW
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT dispatch_path FROM staging_provenance").fetchall() == [(str(renamed / "Film.mkv"),)]


class _LockedRecords:
    """Records that cannot be written: before the rename, or once it is made."""

    def __init__(self, *, late: bool) -> None:
        """Choose when the write fails.

        Args:
            late: At the commit, the folder renamed already.
        """
        self._late = late

    def moving_filed(self, old: Path, new: Path) -> _LockedRecords:
        """Open the move.

        Args:
            old: The folder.
            new: Its new name.

        Returns:
            The context.
        """
        return self

    def __enter__(self) -> None:
        """Fail before the rename, unless told to fail late."""
        if not self._late:
            raise sqlite3.OperationalError("database is locked")

    def __exit__(self, *_exc: object) -> None:
        """Fail at the commit."""
        raise sqlite3.OperationalError("disk I/O error")


@pytest.mark.parametrize(
    "filings", [None, _LockedRecords(late=False), _LockedRecords(late=True)], ids=["unread", "locked", "not-committed"]
)
def test_a_library_folder_whose_records_cannot_follow_keeps_its_name(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config, filings: FiledRecords | None
) -> None:
    """What the folder owes could not take its new path: it keeps its name, and the scrape says it failed.

    Killed by: an advisory move of the records, logged and forgotten.
    """
    folder = _in_library(tmp_path, "Film A (2001)", b"OWED")

    result = _forced(_filing(_scraper(mock_registry, test_config, RecordingJournal()), filings), folder, "Film B", 2002)

    assert (result.action, result.code) == ("error", StepReasonCode.SCRAPE_RENAME_FAILED)
    assert (folder / "Film.mkv").read_bytes() == b"OWED"
    assert not folder.with_name("Film B (2002)").exists()

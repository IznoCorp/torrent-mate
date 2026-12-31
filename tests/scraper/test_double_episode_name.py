"""A file holding more than one episode keeps every one of them in the name the scraper writes.

Before, the scraper named ``Show.S01E01E02``, ``S01E01-E02`` and ``S01E01-02`` « S01E01 - <title> »: no
reader could see E02 any more, and a later single E01 replaced the file in the library, E02 lost. The
scraper now writes the range (``episode_video_range``, ``S01E01-E02 - <title>``) through one function,
:func:`personalscraper.scraper.episode_manager.episode_file_stem`, and leaves a name whose coverage is
unknown as it is, said with its own reason. Every tree is real, under ``tmp_path``; titles and ids are
invented.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.episode_names import covered_episodes, episode_span
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper import existing_validator_repair as repair
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.episode_manager import episode_file_stem, match_episode_files, rename_episodes
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.run import _build_scrape_report
from tests._destruction_journal import RecordingJournal
from tests.dispatch.test_filing_precedence import (  # noqa: F401 — fixtures
    _dispatch,
    _folder,
    _on_disk,
    _rsync_available,
    config,
    disk,
)

_TVDB_ID = 990001
_SHOW_DATA: dict[str, Any] = {
    "id": 990002,
    "name": "Invented Show",
    "original_name": "Invented Show",
    "overview": "",
    "genres": [],
    "first_air_date": "2020-01-01",
    "external_ids": {"tvdb_id": _TVDB_ID},
    "images": {"posters": [], "backdrops": [], "logos": []},
    "seasons": [{"season_number": 1, "episode_count": 3}, {"season_number": 1946, "episode_count": 20}],
}

#: Season 1 has three episodes; the year-numbered season 1946 has twenty.
_EPISODES: dict[tuple[int, int], dict[str, Any]] = {
    (1, 1): {"title": "Invented Pilot", "still_path": ""},
    (1, 2): {"title": "Invented Second", "still_path": ""},
    (1, 3): {"title": "Invented Third", "still_path": ""},
    **{(1946, number): {"title": f"Invented Year Part {number}", "still_path": ""} for number in range(1, 21)},
}


@pytest.fixture
def scraper(mock_registry: Any) -> Scraper:
    """A registry-backed Scraper with no config, offline.

    Args:
        mock_registry: The fake-provider registry of the scraper conftest.

    Returns:
        The scraper.
    """
    settings = MagicMock()
    settings.tmdb_api_key = "fake-key"
    settings.tvdb_api_key = "fake-key"
    with patch("personalscraper.api.metadata.tmdb.TMDBClient"):
        return Scraper(
            settings, NamingPatterns(), event_bus=EventBus(), registry=mock_registry, journal=RecordingJournal()
        )


def _scrape(scraper: Scraper, show_dir: Path) -> ScrapeResult:
    """Run the scraper's own TV write (the forced scrape) on *show_dir*, offline.

    Args:
        scraper: The scraper.
        show_dir: The show folder.

    Returns:
        The scrape result.
    """
    with (
        patch("personalscraper.scraper.tv_service_write.fetch_show_data", return_value=(_SHOW_DATA, 990002)),
        patch.object(scraper, "_build_episode_map", return_value=dict(_EPISODES)),
        patch.object(scraper, "_xref_enrichment", return_value=None),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch.object(scraper._artwork, "download_tvshow_artwork", return_value=[]),
    ):
        return scraper.scrape_tvshow_forced(show_dir, "tvdb", _TVDB_ID)


def _show(parent: Path, files: dict[str, bytes]) -> Path:
    """A staged show folder holding *files* (relative path → bytes).

    Args:
        parent: Where the show folder is made.
        files: Its files.

    Returns:
        The show folder.
    """
    show = parent / "Invented Show (2020)"
    show.mkdir(parents=True)
    for rel, data in files.items():
        (show / rel).parent.mkdir(parents=True, exist_ok=True)
        (show / rel).write_bytes(data)
    return show


def _videos(show: Path) -> dict[str, bytes]:
    """Every video under *show*, by relative path.

    Args:
        show: The show folder.

    Returns:
        Relative path → bytes.
    """
    return {path.relative_to(show).as_posix(): path.read_bytes() for path in sorted(show.rglob("*.mkv"))}


# ---------------------------------------------------------------------------
# a. The scraper's own write keeps both episodes (and the year season's three shapes)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "filed"),
    [
        ("Show.S01E01E02.1080p.mkv", "Saison 01/S01E01-E02 - Invented Pilot"),
        ("Show.S01E01-E02.1080p.mkv", "Saison 01/S01E01-E02 - Invented Pilot"),
        ("Show.S01E01-02.1080p.mkv", "Saison 01/S01E01-E02 - Invented Pilot"),
        ("Show.S1946E14E15.1080p.mkv", "Saison 1946/S1946E14-E15 - Invented Year Part 14"),
        ("Show.S1946E14-15.1080p.mkv", "Saison 1946/S1946E14-E15 - Invented Year Part 14"),
        ("Show.S1946E01-E20.1080p.mkv", "Saison 1946/S1946E01-E20 - Invented Year Part 1"),
    ],
    ids=["chained", "e-span", "bare-span", "year-chained", "year-bare-span", "year-e-span"],
)
def test_the_scrape_names_a_double_episode_with_its_range(
    scraper: Scraper, tmp_path: Path, raw: str, filed: str
) -> None:
    """The video, and its episode NFO, carry the range. Before: « S01E01 - Invented Pilot », E02 unseen."""
    show = _show(tmp_path, {raw: b"DOUBLE"})

    _scrape(scraper, show)

    assert _videos(show) == {f"{filed}.mkv": b"DOUBLE"}
    assert (show / f"{filed}.nfo").is_file()


def test_a_single_episode_whose_title_starts_with_a_number_stays_single(scraper: Scraper, tmp_path: Path) -> None:
    """``S1946E14 - 15 …``: the spaced separator starts the title, never a span; one episode, its single name."""
    show = _show(tmp_path, {"S1946E14 - 15 Invented Words.mkv": b"SINGLE"})

    _scrape(scraper, show)

    assert _videos(show) == {"Saison 1946/S1946E14 - Invented Year Part 14.mkv": b"SINGLE"}
    assert covered_episodes("S1946E14 - 15 Invented Words.mkv") == ((1946, 14),)


@pytest.mark.parametrize("raw", ["Show.S01E03.1920x1080.mkv", "Show.S01E03.1280x720.mkv"])
def test_a_single_episode_with_a_resolution_is_renamed(scraper: Scraper, tmp_path: Path, raw: str) -> None:
    """A frame size after the marker is no further episode: the single episode is renamed as before."""
    show = _show(tmp_path, {raw: b"SINGLE"})

    _scrape(scraper, show)

    assert _videos(show) == {"Saison 01/S01E03 - Invented Third.mkv": b"SINGLE"}


def test_a_year_season_range_the_scraper_named_is_kept_on_a_rescrape(scraper: Scraper, tmp_path: Path) -> None:
    """``S1946E01-E20 - <title>`` already filed keeps its name. Before: collapsed to « S1946E01 - … »."""
    name = "Saison 1946/S1946E01-E20 - Invented Pack Title.mkv"
    show = _show(tmp_path, {name: b"PACK"})

    _scrape(scraper, show)

    assert _videos(show) == {name: b"PACK"}


# ---------------------------------------------------------------------------
# b. The loss itself: a later single E01 dispatched over the scraped double
# ---------------------------------------------------------------------------


def test_a_later_single_episode_never_takes_the_double_episodes_place(
    scraper: Scraper, config: Config, disk: Path, tmp_path: Path
) -> None:
    """A double scraped and filed, then a single E01 scraped and dispatched: E02's file is still there.

    Before: both were named « S01E01 - Invented Pilot »; the merge wrote the single over the double, E02 gone.
    """
    first = _show(tmp_path / "first", {"Show.S01E01E02.1080p.mkv": b"DOUBLE"})
    _scrape(scraper, first)
    library = _on_disk(config, disk, CID.TV_SHOWS, first.name, _videos(first))
    second = _show(tmp_path / "second", {"Show.S01E01.2160p.mkv": b"SINGLE"})
    _scrape(scraper, second)
    source = _folder(tmp_path / "staging", second.name, _videos(second))

    _dispatch(config, source, CID.TV_SHOWS, None)

    filed = _videos(library)
    assert b"DOUBLE" in filed.values()
    assert filed["Saison 01/S01E01-E02 - Invented Pilot.mkv"] == b"DOUBLE"
    assert filed["Saison 01/S01E01 - Invented Pilot.mkv"] == b"SINGLE"


# ---------------------------------------------------------------------------
# c. The repair path (root duplicates, R-7)
# ---------------------------------------------------------------------------


def _root_video(path: Path, payload: bytes, mtime: int) -> Path:
    """Write a root video with its content and modification time.

    Args:
        path: The video.
        payload: Its bytes.
        mtime: Its modification time.

    Returns:
        The video.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    os.utime(path, (mtime, mtime))
    return path


@pytest.mark.parametrize("raw", ["Show.S01E01E02.mkv", "Show.S01E01-E02.mkv"])
def test_the_repair_files_a_root_double_with_its_range(tmp_path: Path, raw: str) -> None:
    """The newest root copy is a double: filed « S01E01-E02 - … »; the older single E01 it covers goes.

    Before: filed « S01E01 - Invented Pilot », E02 unseen by every later reader.
    """
    show = _show(tmp_path, {})
    double = _root_video(show / raw, b"DOUBLE", 2_000_000)
    single = _root_video(show / "Show.S01E01.720p.mkv", b"SINGLE", 1_000_000)
    journal = RecordingJournal()

    repaired = repair._dedup_and_move_root_episode(
        show, 1, 1, [single, double], _EPISODES, NamingPatterns(), False, journal=journal
    )

    assert repaired is True
    assert _videos(show) == {"Saison 01/S01E01-E02 - Invented Pilot.mkv": b"DOUBLE"}
    assert {row["path"] for row in journal.rows} == {str(single)}


@pytest.mark.parametrize("raw", ["Show.S01E01E02.mkv", "Show.S01E01-E02.mkv"])
def test_the_repairs_episode_sheet_carries_the_range(tmp_path: Path, raw: str) -> None:
    """The NFO map of the repair names the filed double with its range, the name the video gets."""
    show = _show(tmp_path, {})
    double = _root_video(show / raw, b"DOUBLE", 1_000_000)

    moved = repair._build_root_moved_map({(1, 1): [double]}, _EPISODES, show, NamingPatterns())

    assert list(moved) == [show / "Saison 01" / "S01E01-E02 - Invented Pilot.mkv"]
    assert moved[show / "Saison 01" / "S01E01-E02 - Invented Pilot.mkv"]["episode_end"] == 2


def test_the_repairs_episode_sheet_is_named_after_the_copy_it_files(tmp_path: Path) -> None:
    """Two root copies of one episode, an older ``.avi`` listed first: the NFO map names the ``.mkv`` filed.

    Before: the first candidate's extension, so the sheet was written for a « ….avi » the move never makes.
    """
    show = _show(tmp_path, {})
    older = _root_video(show / "Show.S01E01.DVDRip.avi", b"OLDER", 1_000_000)
    keeper = _root_video(show / "Show.S01E01.1080p.mkv", b"KEEPER", 2_000_000)

    moved = repair._build_root_moved_map({(1, 1): [older, keeper]}, _EPISODES, show, NamingPatterns())
    repair._dedup_and_move_root_episode(
        show, 1, 1, [older, keeper], _EPISODES, NamingPatterns(), False, journal=RecordingJournal()
    )

    assert list(moved) == [show / "Saison 01" / "S01E01 - Invented Pilot.mkv"]
    assert all(dest.is_file() for dest in moved)


def test_the_repair_removes_no_older_copy_its_filed_name_does_not_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The removal reads the name the keeper was filed under: a name dropping E02 removes no copy holding it.

    The writer is made to drop the range; the older double then stays, though the keeper's raw name covers it.
    """
    show = _show(tmp_path, {})
    keeper = _root_video(show / "Show.S01E01E02.2160p.mkv", b"KEEPER", 2_000_000)
    older = _root_video(show / "Show.S01E01E02.720p.mkv", b"OLDER", 1_000_000)
    monkeypatch.setattr(
        repair,
        "episode_file_stem",
        lambda patterns, season, episode, title, episode_end=None: f"S{season:02d}E{episode:02d} - {title}",
    )
    journal = RecordingJournal()

    repair._dedup_and_move_root_episode(
        show, 1, 1, [keeper, older], _EPISODES, NamingPatterns(), False, journal=journal
    )

    assert older.read_bytes() == b"OLDER"
    assert journal.rows == []


# ---------------------------------------------------------------------------
# d. Unknown coverage: not renamed, said, nothing moved
# ---------------------------------------------------------------------------


def _warning_reasons(result: ScrapeResult) -> list[StepReason]:
    """The reasons the scrape report gives beyond the result's own action.

    Args:
        result: The scrape result.

    Returns:
        Those reasons.
    """
    # The images have their own tests (``test_reliable_images.py``): none is served here.
    said = _build_scrape_report([result]).reasons[1:]
    return [one for one in said if one.code is not StepReasonCode.SCRAPE_IMAGE_MISSING]


@pytest.mark.parametrize("raw", ["Show.S01E01.E02.mkv", "Show.S01E01 & E02.mkv", "Show.1x01-1x02.mkv"])
def test_a_name_of_unknown_coverage_is_left_as_it_is_and_said(scraper: Scraper, tmp_path: Path, raw: str) -> None:
    """Beside a single renamed: the unknown name stays where it was, under its own reason, nothing moved."""
    show = _show(tmp_path, {raw: b"UNKNOWN", "Show.S01E03.mkv": b"THIRD"})

    result = _scrape(scraper, show)

    assert _videos(show) == {raw: b"UNKNOWN", "Saison 01/S01E03 - Invented Third.mkv": b"THIRD"}
    assert _warning_reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_EPISODE_COVERAGE_UNKNOWN, {"name": show.name, "files": [raw]})
    ]


def test_an_unknown_name_alone_is_said_under_its_own_reason(scraper: Scraper, tmp_path: Path) -> None:
    """The only video's coverage is unknown: nothing renamed, the file named under its own reason alone."""
    show = _show(tmp_path, {"Show.S01E01.E02.mkv": b"UNKNOWN"})

    result = _scrape(scraper, show)

    assert _videos(show) == {"Show.S01E01.E02.mkv": b"UNKNOWN"}
    assert "Episodes kept under their name, coverage unknown: Show.S01E01.E02.mkv" in result.warnings
    assert _warning_reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_EPISODE_COVERAGE_UNKNOWN, {"name": show.name, "files": ["Show.S01E01.E02.mkv"]}
        )
    ]


@pytest.mark.parametrize(
    ("raw", "filed"),
    [
        ("Show.S01E02E01.mkv", "S01E01-E02 - Invented Pilot.mkv"),
        ("Show.S01E03E02.mkv", "S01E02-E03 - Invented Second.mkv"),
    ],
)
def test_a_double_written_in_reverse_is_filed_under_both_its_episodes(
    scraper: Scraper, tmp_path: Path, raw: str, filed: str
) -> None:
    """Every reader says the same two episodes, whatever their order in the name.

    Before, the first one read was the second episode for one reader and the first for another, so it was never filed.
    """
    show = _show(tmp_path, {raw: b"REVERSED"})

    result = _scrape(scraper, show)

    assert _videos(show) == {f"Saison 01/{filed}": b"REVERSED"}
    assert StepReasonCode.SCRAPE_EPISODE_COVERAGE_UNKNOWN not in {one.code for one in _warning_reasons(result)}


def test_the_repair_leaves_a_root_file_of_unknown_coverage(tmp_path: Path) -> None:
    """The newest root copy's coverage is unknown: nothing filed, nothing removed."""
    show = _show(tmp_path, {})
    unknown = _root_video(show / "Show.S01E01.E02.mkv", b"UNKNOWN", 2_000_000)
    single = _root_video(show / "Show.S01E01.mkv", b"SINGLE", 1_000_000)
    journal = RecordingJournal()

    repaired = repair._dedup_and_move_root_episode(
        show, 1, 1, [single, unknown], _EPISODES, NamingPatterns(), False, journal=journal
    )

    assert repaired is False
    assert _videos(show) == {"Show.S01E01.E02.mkv": b"UNKNOWN", "Show.S01E01.mkv": b"SINGLE"}
    assert journal.rows == []
    assert repair._build_root_moved_map({(1, 1): [single, unknown]}, _EPISODES, show, NamingPatterns()) == {}


# ---------------------------------------------------------------------------
# e. The round trip: what the scraper writes, dispatch reads whole
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("season", "start", "end"),
    [(1, 1, 2), (1946, 14, 15), (1946, 1, 20), (1, 101, 102)],
)
def test_the_range_the_scraper_writes_reads_back_whole(season: int, start: int, end: int) -> None:
    """``episode_file_stem`` with a range, read by ``covered_episodes``: every episode of it."""
    stem = episode_file_stem(NamingPatterns(), season, start, "Invented Title", episode_end=end)

    assert covered_episodes(f"{stem}.mkv") == tuple((season, number) for number in range(start, end + 1))


def test_a_single_episode_name_is_written_byte_for_byte_as_before() -> None:
    """No range, or a range of one: ``episode_video``, unchanged."""
    patterns = NamingPatterns()
    expected = patterns.format("episode_video", Season=1, Episode=4, EpisodeTitle="Invented Title")

    assert episode_file_stem(patterns, 1, 4, "Invented Title") == expected == "S01E04 - Invented Title"
    assert episode_file_stem(patterns, 1, 4, "Invented Title", episode_end=4) == expected


# ---------------------------------------------------------------------------
# The span reader, the other matching passes, the repair's own guards
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "span"),
    [
        ("Show.S01E01E02.mkv", (1, 1, 2)),
        ("Show.S01E04.mkv", (1, 4, 4)),
        ("Invented Title part five.mkv", None),
        ("Show.S01E01.E02.mkv", None),
        ("Show.S01E01E03.mkv", None),
    ],
    ids=["double", "single", "no-episode", "unknown", "not-consecutive"],
)
def test_the_span_a_name_covers(name: str, span: tuple[int, int, int] | None) -> None:
    """One span, or ``None``: no episode, an unknown coverage, episodes no range spells (E01 and E03)."""
    assert episode_span(name) == span


def _renamed(tmp_path: Path, raw: str, **match_args: Any) -> dict[str, bytes]:
    """Match and rename one raw file of a show holding season 1 only, as the scrape does.

    Args:
        tmp_path: Where the show is made.
        raw: The raw file's name.
        **match_args: More arguments to ``match_episode_files``.

    Returns:
        The show's videos after the rename.
    """
    show = _show(tmp_path, {raw: b"DOUBLE"})
    season_one = {key: info for key, info in _EPISODES.items() if key[0] == 1}
    matched = match_episode_files([show / raw], season_one, **match_args)
    rename_episodes(matched, show, NamingPatterns())
    return _videos(show)


def test_a_phantom_season_double_is_remapped_with_its_range(tmp_path: Path) -> None:
    """A double labelled with a season the provider lacks keeps its range once remapped."""
    assert _renamed(tmp_path, "Show.S17E01E02.mkv", allow_synthetic_rename=True) == {
        "Saison 01/S01E01-E02 - Invented Pilot.mkv": b"DOUBLE"
    }


def test_a_synthetic_double_keeps_its_range(tmp_path: Path) -> None:
    """A double the provider does not list, renamed under the synthetic title, keeps its range."""
    assert _renamed(tmp_path, "Show.S01E05E06.mkv", allow_synthetic_rename=True) == {
        "Saison 01/S01E05-E06 - Episode 5.mkv": b"DOUBLE"
    }


def test_the_repair_leaves_a_name_whose_episode_reads_otherwise(tmp_path: Path) -> None:
    """``S01E12345``: the repair's key reads E12345, dispatch no episode; the file is neither filed nor mapped."""
    show = _show(tmp_path, {})
    odd = _root_video(show / "Show.S01E12345.mkv", b"ODD", 1_000_000)
    episodes = {(1, 12345): {"title": "Invented Title"}}

    assert repair._build_root_moved_map({(1, 12345): [odd]}, episodes, show, NamingPatterns()) == {}
    assert (
        repair._dedup_and_move_root_episode(
            show, 1, 12345, [odd], episodes, NamingPatterns(), False, journal=RecordingJournal()
        )
        is False
    )
    assert _videos(show) == {"Show.S01E12345.mkv": b"ODD"}


def test_the_root_repair_writes_the_double_episodes_sheet_under_its_range(tmp_path: Path) -> None:
    """``_repair_episode_files`` hands the NFO writer the range name of the double it files.

    The NFO map is built before the moves: after them the root copy's time can no longer be read.
    """
    from tests.scraper.test_existing_validator_extra import _make_validator  # noqa: PLC0415 — its helper

    show = _show(tmp_path, {})
    _root_video(show / "Show.S01E01E02.mkv", b"DOUBLE", 1_000_000)
    validator = _make_validator()
    with (
        patch.object(validator, "_extract_tvdb_id_from_nfo", return_value=None),
        patch.object(validator, "_extract_tmdb_id_from_nfo", return_value=990002),
        patch("personalscraper.scraper._movie_convert._coerce_to_show_data", return_value=dict(_SHOW_DATA)),
        patch("personalscraper.scraper.existing_validator._fetch_season_episodes", return_value=dict(_EPISODES)),
    ):
        assert validator._repair_episode_files(show, set()) is True

    assert _videos(show) == {"Saison 01/S01E01-E02 - Invented Pilot.mkv": b"DOUBLE"}
    moved = validator._generate_episode_nfos.call_args.args[0]
    assert list(moved) == [show / "Saison 01" / "S01E01-E02 - Invented Pilot.mkv"]


def test_the_repair_files_nothing_when_a_copys_time_cannot_be_read(tmp_path: Path) -> None:
    """A root copy gone before its time is read: no order is proven, nothing is filed or removed."""
    show = _show(tmp_path, {})
    present = _root_video(show / "Show.S01E01E02.mkv", b"DOUBLE", 1_000_000)
    journal = RecordingJournal()

    repaired = repair._dedup_and_move_root_episode(
        show, 1, 1, [present, show / "Show.S01E01.gone.mkv"], _EPISODES, NamingPatterns(), False, journal=journal
    )

    assert repaired is False
    assert _videos(show) == {"Show.S01E01E02.mkv": b"DOUBLE"}
    assert journal.rows == []


# ---------------------------------------------------------------------------
# e. What prod's hotfix torrent-mate#1485 held that v1 did not
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["move-refused", "name-taken"])
def test_the_root_repair_writes_no_sheet_for_an_episode_it_did_not_file(tmp_path: Path, why: str) -> None:
    """A root copy the repair could not file gets no NFO in its season; the one filed beside it does.

    Before: the NFO map, built before the moves, was handed whole to the writer, so an episode still at
    the show's root had its sheet and thumb written in ``Saison 01/``, beside no video.
    """
    from tests.scraper.test_existing_validator_extra import _make_validator  # noqa: PLC0415 — its helper

    show = _show(tmp_path, {})
    stuck = _root_video(show / "Show.S01E01.mkv", b"STUCK", 1_000_000)
    _root_video(show / "Show.S01E02.mkv", b"FILED", 1_000_000)
    if why == "name-taken":
        # A dangling link holds the name: no organised episode is there, and none may be replaced.
        (show / "Saison 01").mkdir()
        (show / "Saison 01" / "S01E01 - Invented Pilot.mkv").symlink_to(tmp_path / "gone.mkv")
    real_rename = Path.rename

    def _rename(self: Path, target: Path) -> Path:
        if why == "move-refused" and self == stuck:
            raise OSError("EACCES")
        return real_rename(self, target)

    validator = _make_validator()
    with (
        patch.object(validator, "_extract_tvdb_id_from_nfo", return_value=None),
        patch.object(validator, "_extract_tmdb_id_from_nfo", return_value=990002),
        patch("personalscraper.scraper._movie_convert._coerce_to_show_data", return_value=dict(_SHOW_DATA)),
        patch("personalscraper.scraper.existing_validator._fetch_season_episodes", return_value=dict(_EPISODES)),
        patch.object(Path, "rename", _rename),
    ):
        assert validator._repair_episode_files(show, set()) is True

    assert stuck.read_bytes() == b"STUCK"
    moved = validator._generate_episode_nfos.call_args.args[0]
    assert list(moved) == [show / "Saison 01" / "S01E02 - Invented Second.mkv"]


def test_the_repairs_dry_run_announces_no_removal_the_real_run_refuses(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An older double beside a newer single: the dry run says it is kept, as the real run keeps it.

    Before: the dry run said every older copy « would be deleted », its coverage unread.
    """
    show = _show(tmp_path, {})
    _root_video(show / "Show.S01E01E02.mkv", b"DOUBLE", 1_000_000)
    _root_video(show / "Show.S01E01.720p.mkv", b"OLDER", 1_500_000)
    _root_video(show / "Show.S01E01.1080p.mkv", b"KEEPER", 2_000_000)
    before = _videos(show)
    journal = RecordingJournal()

    with caplog.at_level("INFO"):
        repaired = repair._dedup_and_move_root_episode(
            show, 1, 1, sorted(show.glob("*.mkv")), _EPISODES, NamingPatterns(), True, journal=journal
        )

    said = [record.msg for record in caplog.records if isinstance(record.msg, dict)]
    assert repaired is True
    assert [e["deleted"] for e in said if e["event"] == "repair_duplicate_would_delete"] == ["Show.S01E01.720p.mkv"]
    assert [e["kept"] for e in said if e["event"] == "repair_duplicate_kept_coverage"] == ["Show.S01E01E02.mkv"]
    assert _videos(show) == before
    assert journal.rows == []


@pytest.mark.parametrize("dry_run", [False, True])
def test_the_repair_files_nothing_onto_a_taken_name_dry_or_not(tmp_path: Path, dry_run: bool) -> None:
    """The episode's name is taken in its season: nothing repaired, and the dry run answers the same."""
    show = _show(tmp_path, {"Saison 01/S01E01 - Invented Pilot.mkv": b"THERE"})
    root = _root_video(show / "Show.S01E01.mkv", b"ROOT", 1_000_000)

    repaired = repair._dedup_and_move_root_episode(
        show, 1, 1, [root], _EPISODES, NamingPatterns(), dry_run, journal=RecordingJournal()
    )

    assert repaired is False
    assert _videos(show) == {"Saison 01/S01E01 - Invented Pilot.mkv": b"THERE", "Show.S01E01.mkv": b"ROOT"}

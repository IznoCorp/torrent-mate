"""A piece of a work is never named as the work: a bonus, a trailer, one disc of two stay under their own name, said.

The scrape is the last to read a release's name: once « 1917.2019.BONUS » is « 1917.mkv », the filing replaces the
library's film with it. Each folder here is the one the sort made on 2026-12-30, its videos of their real lengths.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.conf.models.config import Config
from personalscraper.core.completeness import media_completeness
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.rename_service import _merge_dirs
from tests._destruction_journal import RecordingJournal
from tests._fake_lengths import UNKNOWN, video
from tests.scraper.test_existing_validator_extra import _make_validator, _write_show_nfo
from tests.scraper.test_scraper_never_lose import _movie_data, _patch_transport, _scraper
from tests.scraper.test_tv_service_write_collisions import _SHOW_DATA, _SHOW_TVDB_ID, scraper

__all__ = ["_patch_transport", "scraper"]


def _put(folder: Path, files: dict[str, bytes]) -> Path:
    """Write a staged folder.

    Args:
        folder: It.
        files: What it holds, by path below it.

    Returns:
        It.
    """
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    return folder


def _media(folder: Path) -> dict[str, bytes]:
    """Read the videos and the subtitles of a folder.

    Args:
        folder: It.

    Returns:
        Their bytes, by path below it.
    """
    kinds = {".mkv", ".avi", ".srt"}
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.suffix in kinds}


def _film(
    registry: MagicMock, config: Config, title: str, year: int, runtime: int, files: dict[str, bytes]
) -> tuple[ScrapeResult, Path]:
    """Scrape a staged film.

    Args:
        registry: The mocked providers.
        config: The test's config.
        title: The film's title.
        year: Its year.
        runtime: Its length by its provider.
        files: What the folder holds.

    Returns:
        The scrape's result, and the folder.
    """
    folder = _put(config.paths.staging_dir / "001-MOVIES" / f"{title} ({year})", files)
    one = _scraper(registry, config, RecordingJournal())
    with (
        patch.object(registry.get("tmdb"), "get_movie", return_value={**_movie_data(title, year), "runtime": runtime}),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch.object(one._artwork, "download_movie_artwork", return_value=[]),
    ):
        return one.scrape_movie_forced(folder, 438631), folder


@pytest.mark.parametrize(
    ("title", "year", "runtime", "files", "cause"),
    [
        ("1917", 2019, 119, {"1917.2019.BONUS.MULTi.1080p.BluRay.x264-LOST.mkv": video(24, "bonus")}, "bonus"),
        (
            "Parasite",
            2019,
            133,
            {"Parasite.2019.Making.Of.VOSTFR.1080p.mkv": video(31, "making of"), "Parasite.2019.srt": b"fr"},
            "bonus",
        ),
        ("Toy Story", 1995, 81, {"Toy.Story.1995.TRAILER.1080p.WEB.mkv": video(2, "trailer")}, "bonus"),
        ("Amadeus", 1984, 160, {"Amadeus.1984.FRENCH.DVDRip.XviD-UTT.CD1.avi": video(82, "disc 1")}, "part"),
        ("1917", 2019, 119, {"1917.CD1.2019.avi": video(60, "disc 1")}, "part"),
        ("Dune", 2021, 155, {"Dune.2021.mkv": video(12, "cut off")}, "short"),
    ],
    ids=["bonus", "making-of", "trailer", "one-disc", "a-disc-before-the-year", "cut-off"],
)
def test_a_piece_of_a_film_keeps_its_name_and_says_so(
    mock_registry: MagicMock,
    test_config: Config,
    title: str,
    year: int,
    runtime: int,
    files: dict[str, bytes],
    cause: str,
) -> None:
    """Nothing is renamed, nothing completes, and the card gives the file, what it is and both lengths."""
    result, folder = _film(mock_registry, test_config, title, year, runtime, files)

    assert _media(folder) == files
    assert media_completeness(folder, "movie").has_renamed_video is False
    assert result.action == "error"
    assert result.refusal is not None and result.refusal.code is StepReasonCode.SCRAPE_PIECE_HELD
    params = result.refusal.params
    assert (params["name"], params["file"], params["cause"]) == (folder.name, next(iter(files)), cause)
    assert params["expected"] == runtime


@pytest.mark.parametrize(
    ("title", "year", "runtime", "name", "minutes"),
    [
        ("1917", 2019, 119, "1917.2019.MULTi.1080p.mkv", 114),
        ("Your Name", 2016, 106, "Your.Name.2016.BONUS.MULTI.mkv", 106),
        ("Dune", 2021, 155, "Dune.2021.Extended.Cut.mkv", 240),
        ("Dune", 2021, 0, "Dune.2021.mkv", 155),
        ("Kill Bill Vol. 1", 2003, 111, "Kill.Bill.Vol.1.2003.mkv", 111),
        ("The Making Of Se7en", 1995, 25, "The.Making.Of.Se7en.1995.mkv", 25),
    ],
    ids=["pal", "with-its-bonus", "extended", "no-runtime", "volume", "a-documentary"],
)
def test_a_whole_film_is_named(
    mock_registry: MagicMock, test_config: Config, title: str, year: int, runtime: int, name: str, minutes: int
) -> None:
    """None of these is stopped."""
    result, folder = _film(mock_registry, test_config, title, year, runtime, {name: video(minutes, "film")})

    assert result.refusal is None
    assert _media(folder) == {f"{title}.mkv": video(minutes, "film")}


def test_a_bonus_left_there_does_not_hold_back_the_film(mock_registry: MagicMock, test_config: Config) -> None:
    """The film is named; the bonus of the day before goes to the folder Plex reads bonuses in."""
    bonus = "1917.2019.BONUS.MULTi.1080p.mkv"
    its_subtitles = f"{Path(bonus).stem}.fr.srt"
    files = {
        **{bonus: video(24, "bonus"), its_subtitles: b"of the bonus"},
        **{"1917.2019.FRENCH.480p.mkv": video(114, "film"), "1917.2019.FRENCH.480p.fr.srt": b"of the film"},
    }

    result, folder = _film(mock_registry, test_config, "1917", 2019, 119, files)

    assert result.refusal is None
    assert _media(folder) == {
        **{"1917.mkv": video(114, "film"), "1917.fr.srt": b"of the film"},
        **{f"Featurettes/{bonus}": video(24, "bonus"), f"Featurettes/{its_subtitles}": b"of the bonus"},
    }


def test_the_two_discs_of_a_film_are_named_as_plex_joins_them(mock_registry: MagicMock, test_config: Config) -> None:
    """Both are there: one film in two files, each with its subtitles, and its scrape is complete."""
    raw = "Amadeus.1984.FRENCH.DVDRip.XviD-UTT.CD"
    files = {f"{raw}{n}.avi": video(80, str(n)) for n in (1, 2)}

    result, folder = _film(mock_registry, test_config, "Amadeus", 1984, 160, {**files, f"{raw}2.fr.srt": b"of disc 2"})

    assert result.refusal is None
    assert _media(folder) == {
        "Amadeus - cd1.avi": video(80, "1"),
        "Amadeus - cd2.avi": video(80, "2"),
        "Amadeus - cd2.fr.srt": b"of disc 2",
    }
    assert media_completeness(folder, "movie").has_renamed_video


@pytest.fixture
def show(scraper: Scraper, tmp_path: Path) -> Iterator[Any]:
    """Scrape a staged show of two 50-minute episodes, « The Beginning » and « The Interview ».

    Args:
        scraper: The scraper.
        tmp_path: The test's directory.

    Yields:
        What scrapes a folder of given files, and gives the result and the folder.
    """
    episodes = {
        (1, 1): {"title": "The Beginning", "still_path": "", "runtime_minutes": 50},
        (1, 2): {"title": "The Interview", "still_path": "", "runtime_minutes": 50},
        (1, 3): {"title": "L'aube", "original_title": "Part 1", "still_path": ""},  # french-ok: provider's title
        (1, 4): {"title": "L'entretien", "still_path": "", "runtime_minutes": 60},  # french-ok: provider's title
    }

    def scrape(files: dict[str, bytes]) -> tuple[ScrapeResult, Path]:
        """Run it.

        Args:
            files: What the folder holds.

        Returns:
            The result, and the folder after it.
        """
        folder = _put(tmp_path / "Fallout (2024)", files)
        with (
            patch("personalscraper.scraper.tv_service_write.fetch_show_data", return_value=(_SHOW_DATA, 66732)),
            patch.object(scraper, "_build_episode_map", return_value=episodes),
            patch.object(scraper, "_xref_enrichment", return_value=None),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_tvshow_artwork", return_value=[]),
        ):
            result = scraper.scrape_tvshow_forced(folder, "tvdb", _SHOW_TVDB_ID)
        assert result.media_path is not None
        return result, result.media_path

    yield scrape


@pytest.mark.parametrize(
    ("name", "minutes", "cause"),
    [
        ("Fallout.S01E01.Making.Of.1080p.mkv", 20, "bonus"),
        ("Fallout.S01E01.BONUS.MULTi.mkv", 8, "bonus"),
        ("Fallout.S01E01.Part.1.1080p.mkv", 26, "part"),
        ("Fallout.S01E01.Part.2.1080p.mkv", 26, "part"),
    ],
)
def test_a_piece_of_an_episode_keeps_its_name_and_says_so(show: Any, name: str, minutes: int, cause: str) -> None:
    """Nothing of the show is placed, and the card says what the file is."""
    files = {name: video(minutes, "piece"), f"{Path(name).stem}.fr.srt": b"subtitles"}
    result, folder = show(files)

    assert _media(folder) == files
    assert result.action == "error"
    assert result.refusal is not None and result.refusal.code is StepReasonCode.SCRAPE_PIECE_HELD
    assert (result.refusal.params["file"], result.refusal.params["cause"]) == (name, cause)


def test_a_bonus_beside_its_episode_is_left_alone(show: Any) -> None:
    """The episode is placed, the bonus stays under its own name with its reason."""
    result, folder = show({"Fallout.S01E01.mkv": video(50, "episode"), "Fallout.S01E01.BONUS.mkv": video(8, "bonus")})

    assert _media(folder) == {
        "Saison 01/S01E01 - The Beginning.mkv": video(50, "episode"),
        "Fallout.S01E01.BONUS.mkv": video(8, "bonus"),
    }
    assert result.action == "scraped"
    assert StepReasonCode.SCRAPE_PIECE_HELD in {one.code for one in result.reasons}


def test_the_two_parts_of_an_episode_are_named_as_plex_joins_them(show: Any) -> None:
    """Both are there: one episode in two files."""
    _, folder = show({f"Fallout.S01E01.Part.{n}.mkv": video(25, str(n)) for n in (1, 2)})

    assert _media(folder) == {f"Saison 01/S01E01 - The Beginning - pt{n}.mkv": video(25, str(n)) for n in (1, 2)}


def test_an_episode_whole_and_in_parts_is_filed_once(show: Any) -> None:
    """A whole copy that arrives beside the parts already placed waits, and says so: the pair is not broken."""
    placed = {f"Saison 01/S01E01 - The Beginning - pt{n}.mkv": video(25, str(n)) for n in (1, 2)}
    whole = {"Fallout.S01E01.1080p.mkv": video(50, "whole")}

    result, folder = show({**placed, **whole})

    assert _media(folder) == {**placed, **whole}
    assert [one.params["cause"] for one in result.reasons if one.code is StepReasonCode.SCRAPE_PIECE_HELD] == ["beside"]


def test_an_episode_is_known_by_its_first_title_and_its_slot(show: Any) -> None:
    """« Part 1 » is its title in its own language; 42 minutes fill a slot of 60."""
    _, folder = show(
        {"Fallout.S01E03.Part.1.mkv": video(42, "three"), "Fallout.S01E04.The.Interview.mkv": video(42, "four")}
    )

    assert set(_media(folder)) == {
        "Saison 01/S01E03 - L'aube.mkv",  # french-ok: provider's title
        "Saison 01/S01E04 - L'entretien.mkv",  # french-ok: provider's title
    }


def test_an_episode_titled_as_a_bonus_is_placed(show: Any) -> None:
    """« The Interview » is its title; one with no word of its own is never measured."""
    _, folder = show({"Fallout.S01E02.The.Interview.mkv": video(50, "two"), "Fallout.S01E01.mkv": video(9, "one")})

    assert set(_media(folder)) == {
        "Saison 01/S01E02 - The Interview.mkv",
        "Saison 01/S01E01 - The Beginning.mkv",
    }


def test_a_clip_of_a_bonus_folder_never_takes_the_episodes_place(show: Any) -> None:
    """« Featurettes/Fallout.S01E01.Behind.the.Scenes.mkv » is no copy of the episode, alone with its number or not."""
    clip = "Fallout.S01.WEB-GRP/Featurettes/Fallout.S01E01.Behind.the.Scenes.mkv"
    _, folder = show({"Fallout.S01.WEB-GRP/Fallout.S01E01.mkv": video(50, "episode"), clip: video(7, "clip")})

    assert _media(folder) == {"Saison 01/S01E01 - The Beginning.mkv": video(50, "episode"), clip: video(7, "clip")}


@pytest.mark.parametrize(
    ("name", "minutes", "replaced"),
    [
        ("Show.S01E01.BONUS.mkv", 8, False),
        ("Show.S01E01.Part.1.mkv", 26, False),
        ("Show.S01E01.1080p.mkv", 20, False),
        ("Show.S01E01.1080p.mkv", UNKNOWN, False),
        ("Show.S01E01.1080p.mkv", 50, True),
        ("Show.S01E01.The.Interview.mkv", 51, True),
    ],
    ids=["bonus", "one-part", "much-shorter", "no-ffprobe", "whole", "whole-with-a-title"],
)
def test_a_repair_replaces_a_placed_episode_by_a_whole_one_alone(
    tmp_path: Path, name: str, minutes: int, replaced: bool
) -> None:
    """The copy at the show's root took the placed episode's place, whatever it was; one that does not says why."""
    show = _put(tmp_path / "Show (2020)", {"Saison 01/S01E01 - Pilot.mkv": video(52, "placed")})
    _put(show, {name: video(minutes, "root")})

    reasons: list[StepReason] = []

    _make_validator()._repair_season_dir(show, reasons)

    assert [one.code for one in reasons] == ([] if replaced else [StepReasonCode.SCRAPE_PIECE_HELD])
    kept = {"Saison 01/S01E01 - Pilot.mkv": video(minutes, "root")}
    if not replaced:
        kept = {"Saison 01/S01E01 - Pilot.mkv": video(52, "placed"), name: video(minutes, "root")}
    assert _media(show) == kept


@pytest.mark.parametrize(("placed", "replaced"), [(52, False), (51, True)])
def test_a_repair_keeps_the_placed_episode_whose_pictures_go_further(
    tmp_path: Path, placed: int, replaced: bool
) -> None:
    """The one at the root is as long, by its sound alone."""
    show = _put(tmp_path / "Show (2020)", {"Saison 01/S01E01 - Pilot.mkv": video(placed, "placed")})
    _put(show, {"Show.S01E01.1080p.mkv": video(53, "root", stops_at=51)})

    _make_validator()._repair_season_dir(show, [])

    kept = video(53, "root", stops_at=51) if replaced else video(placed, "placed")
    assert _media(show)["Saison 01/S01E01 - Pilot.mkv"] == kept


def test_a_repair_never_puts_a_whole_episode_in_the_place_of_one_part(tmp_path: Path) -> None:
    """The whole one took the name of part 1, and made a pair with part 2 that then replaced the library's copy."""
    files = {f"Saison 01/S01E01 - Pilot - pt{n}.mkv": video(26, str(n)) for n in (1, 2)}
    files["Show.S01E01.1080p.mkv"] = video(52, "whole")
    show = _put(tmp_path / "Show (2020)", files)
    reasons: list[StepReason] = []

    _make_validator()._repair_season_dir(show, reasons)

    assert _media(show) == files
    assert [one.params["cause"] for one in reasons] == ["beside"]


def test_a_repack_is_not_measured_against_a_double_beside_it(tmp_path: Path) -> None:
    """The whole single takes the place of the filed one; the double of the root is another file, and stays."""
    double = {"Show.S01E01E02.mkv": video(104, "double")}
    show = _put(tmp_path / "Show (2020)", {"Saison 01/S01E01 - Pilot.mkv": video(52, "placed"), **double})
    _put(show, {"Show.S01E01.REPACK.mkv": video(51, "repack")})

    _make_validator()._repair_season_dir(show)

    assert _media(show) == {"Saison 01/S01E01 - Pilot.mkv": video(51, "repack"), **double}


def test_a_repair_never_removes_the_whole_copy_for_a_later_short_one(tmp_path: Path) -> None:
    """Two copies of one episode at the root: the later one, cut, is set aside and said; the whole one is filed."""
    show = _put(tmp_path / "Show (2020)", {"Show.S01E01.1080p.mkv": video(52, "whole")})
    _put(show, {"Show.S01E01.720p.mkv": video(20, "short")})
    os.utime(show / "Show.S01E01.1080p.mkv", (1_000_000, 1_000_000))
    _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
    validator = _make_validator()
    validator._tmdb.get_tv.return_value = {"id": 42, "name": "Show"}
    validator._tmdb.get_tv_season.return_value = SeasonDetails(
        season_number=1,
        tv_id="42",
        episodes=[EpisodeInfo(season_number=1, episode_number=1, title="Pilot")],
        provider="t",
    )
    reasons: list[StepReason] = []

    assert validator._repair_episode_files(show, organized=set(), reasons=reasons)

    assert _media(show) == {
        "Saison 01/S01E01 - Pilot.mkv": video(52, "whole"),
        "Show.S01E01.720p.mkv": video(20, "short"),
    }
    assert [one.params["cause"] for one in reasons] == ["short"]


def test_a_repair_places_the_parts_and_leaves_the_bonus(tmp_path: Path) -> None:
    """At the root of a show already scraped: both parts of one episode are placed, a bonus of the other stays, said."""
    parts = {f"Show.S01E01.Part.{n}.mkv": video(26, str(n)) for n in (1, 2)}
    show = _put(tmp_path / "Show (2020)", {**parts, "Show.S01E02.BONUS.mkv": video(8, "bonus")})
    _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
    validator = _make_validator()
    validator._tmdb.get_tv.return_value = {"id": 42, "name": "Show"}
    told = [
        EpisodeInfo(season_number=1, episode_number=n, title=title, runtime_minutes=52)
        for n, title in ((1, "Pilot"), (2, "Next"))
    ]
    validator._tmdb.get_tv_season.return_value = SeasonDetails(
        season_number=1, tv_id="42", episodes=told, provider="tmdb"
    )
    reasons: list[StepReason] = []

    assert validator._repair_episode_files(show, organized=set(), reasons=reasons)

    assert _media(show) == {
        "Saison 01/S01E01 - Pilot - pt1.mkv": video(26, "1"),
        "Saison 01/S01E01 - Pilot - pt2.mkv": video(26, "2"),
        "Show.S01E02.BONUS.mkv": video(8, "bonus"),
    }
    assert [one.code for one in reasons] == [StepReasonCode.SCRAPE_PIECE_HELD]


@pytest.mark.parametrize("stops_at", [12, 117])
def test_two_staged_folders_joined_never_replace_a_whole_video_by_a_cut_one(tmp_path: Path, stops_at: int) -> None:
    """The same release arrived twice, the second one cut off, or showing less: the first one stays."""
    source, target = tmp_path / "source", tmp_path / "target"
    _put(source, {"Film.2019.mkv": video(119, "cut", stops_at=stops_at), "Other.mkv": video(90, "other")})
    _put(target, {"Film.2019.mkv": video(119, "whole")})

    assert _merge_dirs(source, target) == (1, 1)

    assert _media(target) == {"Film.2019.mkv": video(119, "whole"), "Other.mkv": video(90, "other")}
    assert (source / "Film.2019.mkv").is_file()

"""Matching an episode by its name when no number says it, and saying when name and number disagree (#149)."""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.api.metadata._contracts import EpisodeFetcher
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.episode_manager import match_episode_files
from personalscraper.scraper.orchestrator import Scraper
from tests.scraper.test_double_episode_name import (  # noqa: F401 — fixtures
    _SHOW_DATA,
    _TVDB_ID,
    _scrape,
    _show,
    _videos,
    _warning_reasons,
    scraper,
)

_EPISODES: dict[tuple[int, int], dict[str, Any]] = {
    (1, 1): {"title": "The Long Night"},
    (1, 2): {"title": "A Quiet Harbour"},
    (2, 1): {"title": "Second Wind"},
}
_SHOW = ("Invented Show",)


def _match(names: list[str], tmp_path: Path, **kwargs: Any) -> dict[str, tuple[int, int]]:
    """Match files of a show folder and give each one's season and episode.

    Args:
        names: The files' names, under the show folder.
        tmp_path: Where the show folder is.
        **kwargs: Passed to the matcher.

    Returns:
        File name to ``(season, episode)``.
    """
    videos = [tmp_path / name for name in names]
    kwargs.setdefault("show_titles", _SHOW)
    kwargs.setdefault("provider_seasons", {1, 2})
    matched = match_episode_files(videos, _EPISODES, **kwargs)
    return {video.name: (info["season"], info["episode"]) for video, info in matched.items()}


@pytest.mark.parametrize(
    "name",
    [
        "A Quiet Harbour.mkv",
        "Invented Show - A Quiet Harbour.mkv",
        "Invented.Show.A.Quiet.Harbour.1080p.WEB.x264-GRP.mkv",
        "invented show - a quiet harbour.mkv",
        "Saison 01/Invented Show - A Quiet Harbour.mkv",
    ],
)
def test_a_file_with_no_number_takes_the_episode_its_name_says(name: str, tmp_path: Path) -> None:
    """The title alone, or after the show's, names the episode."""
    assert _match([name], tmp_path) == {Path(name).name: (1, 2)}


@pytest.mark.parametrize(
    "name",
    [
        "Invented Show - A Quiet.mkv",
        "Invented Show - A Quiet Harbour Returns.mkv",
        "Invented Show - A Quiet Harbour Part 2.mkv",
        "Invented Show - 05 - A Quiet Harbour.mkv",
        "Other Show - A Quiet Harbour.mkv",
        "Saison 02/Invented Show - A Quiet Harbour.mkv",
        "Invented Show.mkv",
    ],
)
def test_a_name_that_is_not_exactly_one_title_is_left(name: str, tmp_path: Path) -> None:
    """A part of a title, another show, another season or a number: nothing is guessed."""
    assert _match([name], tmp_path) == {}


def test_a_title_two_episodes_bear_is_left(tmp_path: Path) -> None:
    """Two episodes under one title: the name says neither."""
    videos = [tmp_path / "Invented Show - Again.mkv"]
    episodes = {(1, 1): {"title": "Again"}, (1, 2): {"title": "Again"}}
    assert match_episode_files(videos, episodes, show_titles=_SHOW, provider_seasons={1}) == {}


def test_a_numberless_file_never_takes_the_episode_another_file_numbers(tmp_path: Path) -> None:
    """The numbered file holds the episode; the other stays."""
    names = ["Invented Show - A Quiet Harbour.mkv", "Invented.Show.S01E02.mkv"]
    assert _match(names, tmp_path) == {"Invented.Show.S01E02.mkv": (1, 2)}


def test_two_numberless_files_of_one_episode_are_left(tmp_path: Path) -> None:
    """Neither is chosen over the other."""
    names = ["A Quiet Harbour.mkv", "Invented Show - A Quiet Harbour.mkv"]
    assert _match(names, tmp_path) == {}


def test_a_numbered_title_is_not_a_title(tmp_path: Path) -> None:
    """« Episode 3 » says a number, not a name."""
    videos = [tmp_path / "Invented Show - Episode.mkv"]
    assert match_episode_files(videos, {(1, 3): {"title": "Episode 3"}}, show_titles=_SHOW, provider_seasons={1}) == {}


def test_matching_by_name_is_off_without_the_show_titles(tmp_path: Path) -> None:
    """The library's repair never renames by name."""
    assert _match(["Invented Show - A Quiet Harbour.mkv"], tmp_path, show_titles=None) == {}


def test_a_name_saying_another_episodes_title_is_flagged_and_keeps_its_number(tmp_path: Path) -> None:
    """The number stays the key; the file is reported."""
    diverging: list[Path] = []
    matched = _match(["Invented.Show.S01E01.A.Quiet.Harbour.1080p.mkv"], tmp_path, diverging=diverging)
    assert matched == {"Invented.Show.S01E01.A.Quiet.Harbour.1080p.mkv": (1, 1)}
    assert [video.name for video in diverging] == ["Invented.Show.S01E01.A.Quiet.Harbour.1080p.mkv"]


@pytest.mark.parametrize(
    "name",
    [
        "Invented.Show.S01E01.The.Long.Night.1080p.mkv",
        "Invented.Show.S01E01.La.Longue.Nuit.1080p.mkv",
        "Invented.Show.S01E01.1080p.WEB.mkv",
        "S01E01 - The Long Night.mkv",
    ],
)
def test_a_name_saying_its_own_title_or_none_known_is_not_flagged(name: str, tmp_path: Path) -> None:
    """Its own title, another language or no title: nothing to say."""
    diverging: list[Path] = []
    _match([name], tmp_path, diverging=diverging)
    assert diverging == []


def test_the_scrape_places_a_numberless_file_and_reports_a_diverging_one(scraper: Scraper, tmp_path: Path) -> None:
    """The staging scrape files the episode named by title and says the one whose name disagrees."""
    show = _show(
        tmp_path,
        {
            "Invented Show - Invented Third.mkv": b"BYNAME",
            "Invented.Show.S01E01.Invented.Second.1080p.mkv": b"DIVERGING",
        },
    )

    result = _scrape(scraper, show)

    assert _videos(show) == {
        "Saison 01/S01E01 - Invented Pilot.mkv": b"DIVERGING",
        "Saison 01/S01E03 - Invented Third.mkv": b"BYNAME",
    }
    assert _warning_reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_EPISODE_TITLE_DIFFERS,
            {"name": show.name, "files": ["Invented.Show.S01E01.Invented.Second.1080p.mkv"]},
        )
    ]


@pytest.mark.parametrize(
    "name",
    [
        "Invented Show - Invented Third - Bonus.mkv",
        "Invented.Show.Invented.Third.EXTRAS.1080p.mkv",
        "Invented Show - Invented Third - Trailer.mkv",
        "Invented.Show.Invented.Third.1080p-Trailer.mkv",
    ],
)
def test_a_numberless_extra_is_held_not_filed_as_the_episode(name: str, scraper: Scraper, tmp_path: Path) -> None:
    """A bonus or a trailer named after an episode stays where it is, and is said."""
    show = _show(tmp_path, {name: b"EXTRA", "Show.S01E01.mkv": b"FIRST"})

    result = _scrape(scraper, show)

    assert _videos(show) == {name: b"EXTRA", "Saison 01/S01E01 - Invented Pilot.mkv": b"FIRST"}
    held = [one for one in _warning_reasons(result) if one.code is StepReasonCode.SCRAPE_PIECE_HELD]
    assert [(one.params["file"], one.params["cause"]) for one in held] == [(name, "bonus")]


@pytest.mark.parametrize(
    "name",
    [
        "Invented Show Season Two - A Quiet Harbour.mkv",
        "Invented Show - A Quiet Harbour (2).mkv",
        "Invented Show - A Quiet Harbour 2.mkv",
        "Invented.Show.A.Quiet.Harbour.v2.mkv",
        "Invented Show - A Quiet Harbour - Making Of.mkv",
    ],
)
def test_a_name_with_words_or_numbers_left_over_is_left(name: str, tmp_path: Path) -> None:
    """Whatever is neither the show, the title nor a technical tag leaves the file where it is."""
    assert _match([name], tmp_path) == {}


@pytest.mark.parametrize(
    "name",
    [
        "Invented.Show.A.Quiet.Harbour.MULTI.1080p.WEB-DL.DDP5.1.H.264-GRP.mkv",
        "Invented Show S01 - A Quiet Harbour [2160p HDR x265].mkv",
    ],
)
def test_technical_tags_after_the_title_are_read_as_none(name: str, tmp_path: Path) -> None:
    """A release's tags do not hide the title."""
    assert _match([name], tmp_path) == {name: (1, 2)}


def test_a_title_is_not_judged_unique_while_a_listed_season_is_unread(tmp_path: Path) -> None:
    """A file stating no season waits for every season the provider lists."""
    name = "Invented Show - A Quiet Harbour.mkv"
    assert _match([name], tmp_path, provider_seasons={1, 2, 3}) == {}
    assert _match([name], tmp_path, provider_seasons=None) == {}
    assert _match([f"Saison 01/{name}"], tmp_path, provider_seasons={1, 2, 3}) == {name: (1, 2)}


_SEASONS: dict[int, list[str]] = {1: ["Opening", "Invented Two", "Invented Three", "Homecoming"], 2: ["Middle"]}


def _scrape_through_the_map(
    scraper: Scraper, mock_registry: Any, show: Path, seasons: dict[int, list[str]], failing: int | None = None
) -> None:
    """Run the forced scrape through the real episode map, only the provider's season reads made up.

    Args:
        scraper: The scraper.
        mock_registry: Its registry.
        show: The show folder.
        seasons: Season number to its episodes' titles.
        failing: A season whose read fails.
    """

    def _season(_series: int, season: int) -> SeasonDetails:
        """Answer one season."""
        if season == failing:
            raise RuntimeError("down")
        titles = enumerate(seasons.get(season, []), start=1)
        return SeasonDetails(
            provider="tvdb",
            tv_id="1",
            season_number=season,
            episodes=[EpisodeInfo(episode_number=number, title=title) for number, title in titles],
        )

    tvdb = mock_registry.get("tvdb")
    tvdb.get_series_episodes.side_effect = _season
    chain = mock_registry.chain.side_effect
    mock_registry.chain.side_effect = lambda capability: [tvdb] if capability is EpisodeFetcher else chain(capability)
    data = {**_SHOW_DATA, "seasons": [{"season_number": number} for number in seasons]}
    with (
        patch("personalscraper.scraper.tv_service_write.fetch_show_data", return_value=(data, None)),
        patch.object(scraper, "_xref_enrichment", return_value=None),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch.object(scraper._artwork, "download_tvshow_artwork", return_value=[]),
    ):
        scraper.scrape_tvshow_forced(show, "tvdb", _TVDB_ID)


def test_a_lone_numberless_file_has_every_listed_season_read(
    scraper: Scraper, mock_registry: Any, tmp_path: Path
) -> None:
    """Nothing says a season: the provider's are all read, and the title found."""
    show = _show(tmp_path, {"Invented Show - Middle.mkv": b"LONE"})

    _scrape_through_the_map(scraper, mock_registry, show, _SEASONS)

    assert _videos(show) == {"Saison 02/S02E01 - Middle.mkv": b"LONE"}


@pytest.mark.parametrize("failing", [None, 2])
def test_a_title_borne_twice_or_by_an_unread_season_moves_nothing(
    failing: int | None, scraper: Scraper, mock_registry: Any, tmp_path: Path
) -> None:
    """Beside a season 1 episode, a title season 2 bears too, or may bear, names no episode."""
    show = _show(tmp_path, {"Invented Show - Homecoming.mkv": b"TWICE", "Show.S01E01.mkv": b"FIRST"})
    seasons = {**_SEASONS, 2: ["Middle", "Homecoming"]}

    _scrape_through_the_map(scraper, mock_registry, show, seasons, failing)

    assert _videos(show) == {"Invented Show - Homecoming.mkv": b"TWICE", "Saison 01/S01E01 - Opening.mkv": b"FIRST"}

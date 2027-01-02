"""Matching an episode by its name when no number says it, and saying when name and number disagree (#149)."""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.episode_manager import match_episode_files
from personalscraper.scraper.orchestrator import Scraper
from tests.scraper.test_double_episode_name import (  # noqa: F401 — fixtures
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
    assert match_episode_files(videos, episodes, show_titles=_SHOW) == {}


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
    assert match_episode_files(videos, {(1, 3): {"title": "Episode 3"}}, show_titles=_SHOW) == {}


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

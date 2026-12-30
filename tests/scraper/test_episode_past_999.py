"""An episode numbered 1000 or more is itself from the scrape to the filing, never its first three digits.

Before, ``Show.S01E1015`` was read E101: named and titled as episode 101, passed by verify under that right-looking
name, and filed over the episode 101 already held, which was lost. Real files under ``tmp_path``; the scrape, verify
and the dispatch are the application's own; titles and ids are invented.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.dispatch._item import _covered_episodes
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.episode_manager import match_episode_files
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.verify.verifier import Verifier
from tests.dispatch.test_filing_precedence import (  # noqa: F401 — fixtures
    _dispatch,
    _folder,
    _on_disk,
    _rsync_available,
    config,
    disk,
)
from tests.scraper.test_double_episode_name import _scrape, _show, _videos, scraper  # noqa: F401 — a fixture

#: A season long enough to hold both numbers.
_LONG: dict[tuple[int, int], dict[str, Any]] = {
    (1, number): {"title": f"Invented Part {number}", "still_path": ""} for number in (101, 1015, 1016)
}


def test_episode_1015_never_takes_the_place_of_episode_101(
    scraper: Scraper, config: Config, disk: Path, tmp_path: Path
) -> None:
    """Scraped, verified and filed beside the 101 held. Before: « S01E101 » held the 1015's video, the 101's gone."""
    staged = _show(tmp_path / "staged", {"Show.S01E1015.1080p.mkv": b"NEW 1015"})
    library = _on_disk(
        config, disk, CID.TV_SHOWS, staged.name, {"Saison 01/S01E101 - Invented Part 101.mkv": b"HELD 101"}
    )
    with patch.dict("tests.scraper.test_double_episode_name._EPISODES", _LONG, clear=True):
        _scrape(scraper, staged)
    checked = Verifier(MagicMock(), NamingPatterns(), config, fix=False, only=frozenset({"episode_renamed"}))
    named = [one for one in checked.verify_tvshow(staged).errors if "S01E1015" in one]

    _dispatch(config, _folder(tmp_path / "staging", staged.name, _videos(staged)), CID.TV_SHOWS, None)

    assert _videos(library) == {
        "Saison 01/S01E101 - Invented Part 101.mkv": b"HELD 101",
        "Saison 01/S01E1015 - Invented Part 1015.mkv": b"NEW 1015",
    }
    assert named == []


@pytest.mark.parametrize(
    ("name", "covered"),
    [
        ("Show.S01E1015.1080p.mkv", ((1, 1015),)),
        ("Show.S01E1015E1016.mkv", ((1, 1015), (1, 1016))),
        ("S01E1015-E1016 - Invented Part 1015.mkv", ((1, 1015), (1, 1016))),
        ("Show.S01E1015-1016.mkv", ((1, 1015), (1, 1016))),
        ("Show Saison 1 Episode 1015.mkv", None),  # french-ok: a release's own words
        # A resolution or a year after the number is no end of a span.
        ("Show.S01E1050-1080p.mkv", ((1, 1050),)),
        ("Show.S01E05-1080p.mkv", ((1, 5),)),
        ("Show.S01E05-2023.mkv", ((1, 5),)),
        ("Show.S01E101.mkv", ((1, 101),)),
        # Five digits are no episode: none, never the first of them.
        ("Show.S01E10158.mkv", ()),
    ],
)
def test_a_number_past_999_is_read_whole(name: str, covered: tuple[tuple[int, int], ...] | None) -> None:
    """Every form the dispatch reads up to 999 is read past it."""
    assert _covered_episodes(name) == covered


@pytest.mark.parametrize("name", ["Show.S01E1015.mkv", "S01E1015-E1016 - Invented Pack.mkv"])
def test_the_scrape_matches_1015_to_itself(tmp_path: Path, name: str) -> None:
    """Matched to 1015. Before: the first to 101 with its title, the second left where it was."""
    found = match_episode_files([tmp_path / name], _LONG)

    assert [one["episode"] for one in found.values()] == [1015]

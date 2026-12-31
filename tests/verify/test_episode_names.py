"""The one episode-name pattern verify reads (``personalscraper/verify/episode_names.py``).

The names keep the exact numbering shapes of the production library with invented titles: an
episode numbered 100 or more (``S01E148``), its bare range (``S01E101-102``), the zero-padded
three-digit episode (``S01E024``), and a year-numbered season (``S1946E14``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.episode_names import covered_episodes
from personalscraper.naming_patterns import MAX_BARE_SPAN
from personalscraper.verify.episode_names import episode_nfo_paths, is_episode_file_name


@pytest.mark.parametrize(
    "name",
    [
        "S01E05 - Invented Title.mkv",
        "S01E08.mkv",
        "S02E01-E151 - Invented Title.mkv",
        "S01E148 - Invented Title.mkv",
        "S00E154 - Invented Title.mkv",
        "S01E101-102 - Invented Title.avi",
        "S01E024.mkv",
        "S1946E14 - Invented Title.mkv",
        "S01E01-02 - Invented Title.mp4",
        "S01E1015 - Invented Title.mkv",
        "S01E1015-E1016 - Invented Title.mkv",
    ],
)
def test_the_shapes_dispatch_reads_are_accepted(name: str) -> None:
    """Every shape dispatch reads whole is a renamed episode for verify."""
    assert is_episode_file_name(name)


@pytest.mark.parametrize(
    "name",
    [
        # Dispatch reads four episode digits at most.
        "S01E10000 - Invented Title.mkv",
        "S194E14 - Invented Title.mkv",
        "S01E1 - Invented Title.mkv",
        "S01E05x.mkv",
        "S01E99- 101.mkv",
        # Dispatch reads a reversed or equal span as an unknown coverage.
        "S01E10-E05 - Invented Title.mkv",
        "S01E05-E05 - Invented Title.mkv",
        # Dispatch reads four end digits at most.
        "S01E01-E12345 - Invented Title.mkv",
    ],
)
def test_the_shapes_dispatch_cannot_read_are_refused(name: str) -> None:
    """A name dispatch would misread, or reads no episode in, is refused."""
    assert not is_episode_file_name(name)


def test_a_bare_range_within_dispatchs_bound_is_accepted() -> None:
    """A bare range whose span is exactly dispatch's bound is read whole by dispatch, and accepted."""
    end = 10 + MAX_BARE_SPAN
    name = f"S01E10-{end} - Invented Title.mkv"

    assert is_episode_file_name(name)
    assert covered_episodes(name) == tuple((1, episode) for episode in range(10, end + 1))


def test_a_bare_range_beyond_dispatchs_bound_is_refused() -> None:
    """One episode past dispatch's bound, what the name covers is in doubt: verify refuses it, no step takes it."""
    end = 10 + MAX_BARE_SPAN + 1
    name = f"S01E10-{end} - Invented Title.mkv"

    assert not is_episode_file_name(name)
    assert covered_episodes(name) is None


def test_a_bare_range_ending_below_its_start_is_refused() -> None:
    """``S01E20-10`` covers nothing past its start for dispatch: verify refuses it."""
    assert not is_episode_file_name("S01E20-10 - Invented Title.mkv")


def test_episode_nfo_paths_find_a_year_season_nfo(tmp_path: Path) -> None:
    """The former ``S??E??*.nfo`` glob missed ``S1946E14``; the NFOs of every accepted shape are found."""
    show = tmp_path / "Invented Show (1929)"
    (show / "Saison 1946").mkdir(parents=True)
    (show / "Saison 01").mkdir()
    year_nfo = show / "Saison 1946" / "S1946E14 - Invented Title.nfo"
    long_nfo = show / "Saison 01" / "S01E148 - Invented Title.nfo"
    for nfo in (year_nfo, long_nfo):
        nfo.write_text("<episodedetails/>")
    (show / "tvshow.nfo").write_text("<tvshow/>")
    (show / "Saison 01" / "Season.nfo").write_text("<season/>")

    assert episode_nfo_paths(show) == sorted([year_nfo, long_nfo])

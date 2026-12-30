"""One name, one answer: what the filing, the scrape, the index, the clips and the size of a release read in it."""

from __future__ import annotations

import pytest

from personalscraper.acquire.episode_names import episodes_listed
from personalscraper.episode_names import covered_episodes, episode_span, episodes_said, first_episode
from personalscraper.indexer.release_linker import parse_episode_span
from personalscraper.scraper._subtitle_episodes import episodes_of_name

#: A name, its season, the episodes it says, and whether they are all known for certain.
_NAMES = [
    ("S01E04 - Pilot.mkv", 1, (4,), True),
    ("s01e05e06.mkv", 1, (5, 6), True),
    ("S01E01-E03 - Pilot.mkv", 1, (1, 2, 3), True),
    ("S01E01E03 - Pilot.mkv", 1, (1, 3), True),
    ("S1946E14 - Invented.mkv", 1946, (14,), True),
    ("Show.S01E1015.1080p.mkv", 1, (1015,), True),
    # A season and its episode set apart by one mark: read by the acquisition alone before, held by no index.
    ("Show.S01.E05.1080p.mkv", 1, (5,), True),
    ("Show S01 E05-E07.mkv", 1, (5, 6, 7), True),
    ("Show.S01_E05E06.mkv", 1, (5, 6), True),
    # A number without its « E » ends a span, a resolution or a codec never does.
    ("S09E23-24.mkv", 9, (23, 24), True),
    ("S09E23 - 24 heures.mkv", 9, (23,), True),  # french-ok: a title
    ("S01E05-1080p.mkv", 1, (5,), True),
    ("S01E05-10bit.mkv", 1, (5,), True),
    ("S01E05-8bits.mkv", 1, (5,), True),
    ("S01E05-24fps.mkv", 1, (5,), True),
    ("S01E05-1920x1080.mkv", 1, (5,), True),
    ("S01E05-1080pWEB.mkv", 1, (5,), True),
    # What a release writes against its last number leaves the span whole.
    ("Show.S01E05-06v2.mkv", 1, (5, 6), True),
    ("Show.S01E05-06FRENCH.mkv", 1, (5, 6), True),  # french-ok: a release's own word
    ("Show.S01E05-06PROPER.mkv", 1, (5, 6), True),
    ("Show.S01E05-06x264.mkv", 1, (5, 6), True),
    ("Show.S01E05-10.1080p.mkv", 1, (5, 6, 7, 8, 9, 10), True),
    ("S01E150-2023 - Invented.mkv", 1, (150,), True),
    ("Show.1920x1080.1x04.mkv", 1, (4,), True),
    ("S01E04.1920x1080.mkv", 1, (4,), True),
    ("S01E04-FLEE2.mkv", 1, (4,), True),
    # What is read is the least the file holds: no step replaces or removes on it.
    ("S01E01-S01E02.mkv", 1, (1,), False),
    ("S01E01 & E02.mkv", 1, (1,), False),
    ("S01E10-05.mkv", 1, (10,), False),
    ("Show.S01E05-06a.mkv", 1, (5, 6), False),
    ("Show.S01E05-06th.Invented.mkv", 1, (5, 6), False),
    ("Show.S01E05-07-bit.mkv", 1, (5, 6, 7), True),
    ("Show.S01E05-08k.mkv", 1, (5, 6, 7, 8), False),
    ("Show.S01E09-10-bit.mkv", 1, (9, 10), False),
    ("Show.S01E09-10.Bitter.mkv", 1, (9, 10), True),
    ("Show.S01E100-101x264.mkv", 1, (100, 101), True),
    ("Show.S01E01-100.mkv", 1, (1,), False),
    ("Show.S01E05-720.mkv", 1, (5,), True),
    ("Show.S01E05-7.1.TrueHD.mkv", 1, (5, 6, 7), False),
    ("S01E01-E2023.mkv", 1, (1,), False),
    ("Show.1x01-1x02.mkv", 1, (1,), False),
    ("Show.Saison 1 Episode 4.mkv", 1, (4,), False),  # french-ok: a release's own words
    ("Saison 1 E\u0301pisode 4.mkv", 1, (4,), False),  # french-ok: idem, its accent decomposed
]


@pytest.mark.parametrize(("name", "season", "episodes", "certain"), _NAMES)
def test_every_step_reads_the_same_episodes(name: str, season: int, episodes: tuple[int, ...], certain: bool) -> None:
    """Six readers answered differently for these names before."""
    pairs = tuple((season, one) for one in episodes)
    followed = episodes[-1] - episodes[0] == len(episodes) - 1

    assert covered_episodes(name) == (pairs if certain else None)
    assert episodes_said(name) == frozenset(pairs)
    assert first_episode(name) == pairs[0]
    assert episode_span(name) == ((season, episodes[0], episodes[-1]) if certain and followed else None)
    assert parse_episode_span(name) == ((episodes[0], episodes[-1]) if followed else (episodes[0],) * 2)
    if certain:
        assert episodes_of_name(name) == frozenset(pairs)
    assert set(episodes_listed(name, bare_numbers=True)) >= set(episodes)


@pytest.mark.parametrize("name", ["Show.S01.mkv", "Show - 04 [1920x1080].mkv", "Show.S01E12345.mkv", "Movie.2020.mkv"])
def test_a_name_that_says_no_episode_says_none_to_anyone(name: str) -> None:
    """A pack, a frame size and a number too long to be one."""
    assert covered_episodes(name) == ()
    assert episodes_said(name) == frozenset()
    assert first_episode(name) == (None, None)
    assert parse_episode_span(name) is None
    assert episodes_listed(name, bare_numbers=True) == ()

"""The seasons read serves the « held of aired » tally the « Incomplets » row prints (row 801).

The list row measures a show by ``completeness()``: the aired ``(season, episode)`` pairs
intersected with the held ones. The seasons read used to serve only an aired COUNT per
season, and the client re-derived « held » as « held number <= aired count » — false as
soon as a season's aired episodes are not numbered 1..N. Each case below asserts the
seasons read's tally EQUAL to the list row's figure, on real stores.
"""

from __future__ import annotations

from datetime import date

import pytest

from personalscraper.acquire.catalogue import CatalogueEpisode
from personalscraper.app.library.catalogue import Completeness, completeness
from personalscraper.core.identity import MediaRef
from tests.unit.app.library.world import NOW, World

_AIRED = date(2026, 1, 1)
_AHEAD = date(2027, 3, 1)


def _catalogue(
    world: World, provider_id: str, episodes: list[tuple[int, int, date | None]], status: str | None = "Continuing"
) -> None:
    """Write a show's catalogue episode by episode, numbers as given (not 1..N).

    Args:
        world: The test world.
        provider_id: The show's TVDB id.
        episodes: ``(season, episode, air date or None)`` per catalogued episode.
        status: What its provider says of the show.
    """
    world.store.replace_show(
        "tvdb",
        provider_id,
        status,
        [CatalogueEpisode(season, number, aired, f"S{season}E{number}") for season, number, aired in episodes],
        NOW - 60,
    )


def _row_figure(world: World, title: str) -> tuple[int, int] | None:
    """The « Incomplets » row's ``(owned, aired)`` for one show, or ``None`` when it is not listed."""
    for entry in world.library.read_incomplete(world.actor):
        if entry.entry.title == title:
            return entry.owned, entry.aired
    return None


# Season 1 of an invented show: 27 aired episodes scattered between 1 and 98, of which 13 are
# numbered 41 or below; two undated entries inside the held range.
_SCATTERED_LOW = (1, 3, 5, 7, 9, 12, 15, 19, 22, 26, 30, 33, 40)
_SCATTERED_HIGH = (44, 47, 50, 53, 57, 60, 64, 68, 71, 75, 80, 86, 91, 98)


def test_scattered_aired_numbers_serve_the_list_rows_tally(world: World) -> None:
    """27 aired between 1 and 98, held 1..41: the seasons read serves 13, as the list row does, never 27."""
    show = world.index.item("Corridor Talk", kind="show", tvdb="5101")
    world.index.episodes(show, 1, range(1, 42))
    world.index.episodes(show, 0, [63, 64])
    aired = [(1, number, _AIRED) for number in _SCATTERED_LOW + _SCATTERED_HIGH]
    _catalogue(world, "5101", [*aired, (1, 2, None), (1, 4, None), (0, 63, _AIRED), (0, 64, _AIRED)])

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=5101))

    assert len(aired) == 27
    assert facts.tally == Completeness(aired=27, owned=13)
    assert dict(facts.held_aired) == {0: None, 1: 13}
    assert dict(facts.missing) == {0: (), 1: _SCATTERED_HIGH}
    assert _row_figure(world, "Corridor Talk") == (facts.tally.owned, facts.tally.aired)


def test_an_aired_episode_with_no_file_is_missing_whatever_is_held_undated(world: World) -> None:
    """Aired 1..5 and 9, held 1..6 with 6 undated: one missing (9), incomplete on the row and the read alike."""
    show = world.index.item("Quiz Night", kind="show", tvdb="5102")
    world.index.episodes(show, 1, range(1, 7))
    _catalogue(
        world,
        "5102",
        [*((1, number, _AIRED) for number in range(1, 6)), (1, 6, None), (1, 9, _AIRED), (1, 10, _AHEAD)],
    )

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=5102))

    assert dict(facts.aired) == {1: 6}
    assert facts.tally == Completeness(aired=6, owned=5)
    assert facts.tally.missing == 1
    assert dict(facts.held_aired) == {1: 5}
    assert dict(facts.missing) == {1: (9,)}
    assert _row_figure(world, "Quiz Night") == (facts.tally.owned, facts.tally.aired)


def test_the_plain_case_keeps_its_figures(world: World) -> None:
    """Aired 1..4 in season 1 and 1..2 in season 2, held 1, 2, 4 and 1, 2: 5 of 6, the third missing."""
    show = world.index.item("Little Fox", kind="show", tvdb="5103")
    world.index.episodes(show, 1, [1, 2, 4])
    world.index.episodes(show, 2, [1, 2])
    _catalogue(world, "5103", [*((1, n, _AIRED) for n in range(1, 5)), *((2, n, _AIRED) for n in (1, 2))])

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=5103))

    assert dict(facts.aired) == {1: 4, 2: 2}
    assert facts.tally == Completeness(aired=6, owned=5)
    assert dict(facts.held_aired) == {1: 3, 2: 2}
    assert dict(facts.missing) == {1: (3,), 2: ()}
    assert _row_figure(world, "Little Fox") == (facts.tally.owned, facts.tally.aired)


def test_a_show_never_catalogued_serves_no_tally(world: World) -> None:
    """Never catalogued: no tally (unknown, never « complete »), no per-season figure, nothing missing."""
    show = world.index.item("Unlisted", kind="show", tvdb="5104")
    world.index.episodes(show, 1, [1, 2])

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=5104))

    assert facts.tally is None
    assert dict(facts.held_aired) == {1: None}
    assert dict(facts.missing) == {1: ()}
    assert _row_figure(world, "Unlisted") is None


@pytest.mark.parametrize(
    ("status", "ahead", "counted"),
    [
        ("Ended", False, Completeness(aired=6, owned=3)),
        ("Canceled", False, Completeness(aired=6, owned=3)),
        ("Ended", True, Completeness(aired=1, owned=1)),
        ("Continuing", False, Completeness(aired=1, owned=1)),
        (None, False, Completeness(aired=1, owned=1)),
    ],
    ids=["ended", "canceled", "ended with one dated ahead", "running", "status unknown"],
)
def test_the_undated_episodes_of_a_show_that_is_over_have_aired(
    world: World, status: str | None, ahead: bool, counted: Completeness
) -> None:
    """Six listed, one dated, three held: « 1 aired, 1 held, 100 % » hid three missing (2026-12-30).

    The special stays out, and what is held beyond the catalogue fills no hole.
    """
    show = world.index.item("Little Owl", kind="show", tvdb="5108")
    world.index.episodes(show, 1, [1, 2, 9])
    world.index.episodes(show, 2, [1])
    world.index.episodes(show, 0, [1])
    listed: list[tuple[int, int, date | None]] = [(0, 1, None), (1, 1, _AIRED), (1, 2, None), (1, 3, None)]
    listed += [(2, number, None) for number in (1, 2, 3)]
    _catalogue(world, "5108", [*listed, *([(3, 1, _AHEAD)] if ahead else [])], status)

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=5108))

    assert facts.tally == counted
    over = counted.missing > 0
    assert _row_figure(world, "Little Owl") == ((3, 6) if over else None)
    assert facts.aired[2] == (3 if over else None)
    assert dict(facts.missing)[1] == ((3,) if over else ())
    assert facts.aired[0] is None
    assert next(one for one in facts.seasons if one.number == 1).off_catalogue == (9,)


def test_a_held_number_the_catalogue_skips_is_off_catalogue(world: World) -> None:
    """« Père Castor » lists some numbers of a season and not others: each held one it lacks is said."""
    show = world.index.item("Little Owl", kind="show", tvdb="5108")
    world.index.episodes(show, 1, [1, 2, 3, 9])
    _catalogue(world, "5108", [(1, 1, _AIRED), (1, 3, None), (1, 5, None)], "Ended")

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=5108))

    assert facts.tally == Completeness(aired=3, owned=2)
    assert facts.seasons[0].off_catalogue == (2, 9)


def test_a_show_says_the_seasons_out_and_the_ones_held_whole() -> None:
    """Of two seasons out, one lacks an episode; a season to come is not out."""
    episodes = [
        CatalogueEpisode(season, number, date(2020 if season < 3 else 2999, 1, 1), None)
        for season in (1, 2, 3)
        for number in (1, 2)
    ]
    counts = completeness(episodes, {(1, 1), (1, 2), (2, 1)}, date(2027, 1, 1))
    assert counts is not None
    assert (counts.seasons_out, counts.seasons_held) == (2, 1)

"""The identity rule: one medium by its ids, else by title, year and kind, alone to agree, else not known."""

from __future__ import annotations

import pytest

from personalscraper.core.same_medium import Medium, Sameness, compare, may_be_same, the_same


def _film(title: str, year: int | None, *ids: str) -> Medium:
    """A film record."""
    return Medium("movie", frozenset(ids), (title,), year)


@pytest.mark.parametrize(
    ("one", "other", "verdict"),
    [
        (_film("Amber Tide", 2001, "tmdb:1"), _film("La Marée d'ambre", 1980, "tmdb:1"), Sameness.SAME),
        (_film("Amber Tide", 2001, "tmdb:1"), _film("Amber Tide", 2001, "tmdb:2"), Sameness.OTHER),
        (
            _film("Amber Tide", 2001, "tmdb:1", "imdb:tt1"),
            _film("Amber Tide", 2001, "tmdb:1", "imdb:tt2"),
            Sameness.OTHER,
        ),
        (_film("Amber Tide", 2001), Medium("show", frozenset(), ("Amber Tide",), 2001), Sameness.OTHER),
        (_film("Amber Tide", 2001), _film("Amber Tide", 1975), Sameness.OTHER),
        (_film("Amber Tide", 2001, "tmdb:1"), _film("AMBER-TIDE", 2001, "tvdb:9"), Sameness.ALIKE),
        (_film("Amber Tide", 2001), _film("Amber Tide", 2002), Sameness.UNKNOWN),
        (_film("Amber Tide", 2001), _film("Amber Tide", None), Sameness.UNKNOWN),
        (_film("Amber Tide", 2001), _film("Cold Harbour", 2001), Sameness.UNKNOWN),
    ],
)
def test_compare(one: Medium, other: Medium, verdict: Sameness) -> None:
    """Ids decide alone; without a common provider, title, year and kind, a one-year gap never a yes."""
    assert compare(one, other) is verdict


def test_two_alike_candidates_are_not_known() -> None:
    """A title and a year two records bear says nothing; an id still does."""
    wanted = _film("Amber Tide", 2001, "tmdb:1")
    twins = [("a", _film("Amber Tide", 2001)), ("b", _film("Amber Tide", 2001))]

    assert the_same(wanted, twins) == []
    assert the_same(wanted, twins[:1]) == ["a"]
    assert the_same(wanted, [*twins, ("c", _film("Autre", 1990, "tmdb:1"))]) == ["c"]


def test_may_be_same_keeps_a_doubt() -> None:
    """A year unsaid or one apart leaves a doubt; another id or a far year does not."""
    held = _film("Amber Tide", 2001)

    assert may_be_same(held, _film("Amber Tide", 2002, "tmdb:1"))
    assert may_be_same(held, _film("Amber Tide", None))
    assert not may_be_same(held, _film("Amber Tide", 1975))
    assert not may_be_same(held, _film("Cold Harbour", None))

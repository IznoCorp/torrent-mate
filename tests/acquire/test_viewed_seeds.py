"""What a viewing weighs as a seed of suggestions: one rule, its table of cases (2027-01-02).

The operator: « il faut aussi faire la distinction entre ce que j'ai regardé tout complètement et trucs où j'ai à peine
lancé un épisode vite fait ».
"""

from __future__ import annotations

import pytest

from personalscraper.acquire.viewed_seeds import SeedWeight, Viewed, weigh

_DAY = 86400.0
_NOW = 2_000_000_000.0
#: Long ago: neither started lately nor going on.
_OLD = _NOW - 400 * _DAY


def _ep(*numbers: int, season: int = 1, at: float = _OLD, **extra: bool) -> list[Viewed]:
    """Episodes of one season watched once, a day apart."""
    return [Viewed(season, number, at + number * _DAY, **extra) for number in numbers]


def _aired(*seasons: int) -> frozenset[tuple[int, int]]:
    """A show's aired episodes: one count per season."""
    return frozenset((s, e) for s, count in enumerate(seasons, 1) for e in range(1, count + 1))


def _film(*at: float, **extra: bool) -> list[Viewed]:
    return [Viewed(0, 0, one, **extra) for one in at]


_CASES = {
    # Films.
    "a film watched": ("movie", _film(_OLD), None, SeedWeight.WHOLE),
    "a film watched again": ("movie", _film(_OLD, _OLD + 3 * _DAY), None, SeedWeight.AGAIN),
    "a film resumed the same evening": ("movie", _film(_OLD, _OLD + 3600), None, SeedWeight.WHOLE),
    "a film marked by hand": ("movie", _film(_OLD, marked=True), None, None),
    "a film given up while listened to": ("movie", _film(_OLD, finished=False), None, None),
    "a film given up then finished": (
        "movie",
        _film(_OLD, finished=False) + _film(_OLD + _DAY),
        None,
        SeedWeight.WHOLE,
    ),
    # Shows merely tried.
    "one episode of many, long ago": ("show", _ep(1), _aired(10), None),
    "two episodes of many, three months ago": ("show", _ep(1, 2, at=_NOW - 90 * _DAY), _aired(10), None),
    "one episode twice": ("show", _ep(1) + _ep(1, at=_OLD + 30 * _DAY), _aired(10), None),
    "two episodes, uncatalogued, long ago": ("show", _ep(1, 2), None, None),
    "two episodes started a month ago, gone quiet": ("show", _ep(1, 2, at=_NOW - 25 * _DAY), _aired(10), None),
    # Few episodes that are no try.
    "both aired episodes of two": ("show", _ep(1, 2), _aired(2), SeedWeight.WHOLE),
    "the only aired episode": ("show", _ep(1), _aired(1), SeedWeight.WHOLE),
    "one of two aired, long ago": ("show", _ep(1), _aired(2), None),
    "one episode started last week": ("show", _ep(1, at=_NOW - 8 * _DAY), _aired(10), SeedWeight.PART),
    "two episodes started lately, going on": ("show", _ep(1, 2, at=_NOW - 12 * _DAY), None, SeedWeight.PART),
    # Watched further.
    "three episodes of many": ("show", _ep(1, 2, 3), _aired(10), SeedWeight.PART),
    "three episodes, uncatalogued": ("show", _ep(1, 2, 3), None, SeedWeight.PART),
    "a whole season of several": ("show", _ep(1, 2, 3, 4), _aired(4, 10), SeedWeight.WHOLE),
    "the whole show": ("show", _ep(1, 2, 3) + _ep(1, 2, 3, season=2), _aired(3, 3), SeedWeight.WHOLE),
    "as many as aired, numbered otherwise": ("show", _ep(*range(101, 106)), _aired(5), SeedWeight.WHOLE),
    "three episodes seen again": (
        "show",
        _ep(1, 2, 3, 4) + _ep(1, 2, 3, at=_OLD + 60 * _DAY),
        _aired(20),
        SeedWeight.AGAIN,
    ),
    "one episode of four seen again": (
        "show",
        _ep(1, 2, 3, 4) + _ep(2, at=_OLD + 60 * _DAY),
        _aired(20),
        SeedWeight.PART,
    ),
    "a season marked by hand": ("show", _ep(1, 2, 3, 4, marked=True), _aired(4), None),
    "episodes given up do not count": ("show", _ep(1) + _ep(2, 3, finished=False), _aired(10), None),
    "specials alone": ("show", _ep(1, 2, 3, season=0), _aired(10), None),
}


@pytest.mark.parametrize(("kind", "viewings", "aired", "weight"), _CASES.values(), ids=_CASES.keys())
def test_what_a_title_weighs(
    kind: str, viewings: list[Viewed], aired: frozenset[tuple[int, int]] | None, weight: SeedWeight | None
) -> None:
    """Each case of the table."""
    found = weigh(kind, viewings, aired, now=_NOW)
    assert (None if found is None else found[0]) == weight


def test_the_date_is_the_latest_counted_viewing() -> None:
    """A title watched again is as recent as the last time; a mark by hand dates nothing."""
    viewings = [*_film(_OLD, _OLD + 9 * _DAY), *_film(_NOW, marked=True)]
    found = weigh("movie", viewings, None, now=_NOW)
    assert found is not None and found[1] == _OLD + 9 * _DAY


def test_the_weights_are_in_order() -> None:
    """Watched again before whole, whole before in part."""
    assert SeedWeight.AGAIN < SeedWeight.WHOLE < SeedWeight.PART

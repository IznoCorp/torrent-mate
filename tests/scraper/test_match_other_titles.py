"""A release names a film or a show by any of its titles: the others are read before a person is asked."""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import SearchResult
from personalscraper.scraper.confidence import match_movie_detailed, match_tvshow_detailed
from personalscraper.scraper.decision_triage import classify_decision_trigger


def _film(tmdb_id: int, title: str, original: str, year: int | None, votes: int) -> SearchResult:
    """Build a film as TMDB's search answers it."""
    return SearchResult("tmdb", str(tmdb_id), title, year, original_title=original, vote_count=votes)


class _Tmdb:
    """TMDB answering recorded searches and titles, and saying which films were read."""

    provider_name = "tmdb"

    def __init__(self, films: dict[str, list[SearchResult]], titles: dict[int, tuple[str, ...]] | None = None) -> None:
        self.films, self.titles, self.read = films, titles or {}, []  # type: ignore[var-annotated]

    def search_movie(self, title: str, year: int | None = None, language: str | None = None) -> list[SearchResult]:
        """Answer the films recorded for this very title."""
        return self.films.get(title, [])

    def search_tv(self, title: str, year: int | None = None) -> list[SearchResult]:
        """Answer the shows recorded for this very title."""
        return self.films.get(title, [])

    def titles_of(self, media_type: str, provider_id: int) -> tuple[str, ...]:
        """Answer every title, or fail as an outage does."""
        self.read.append(provider_id)
        if provider_id not in self.titles:
            raise ConnectionError("TMDB is out of reach")
        return self.titles[provider_id]


class _Tvdb:
    """TVDB answering recorded searches."""

    provider_name = "tvdb"

    def __init__(self, shows: dict[str, list[SearchResult]]) -> None:
        self.shows = shows

    def search_series(self, title: str, year: int | None = None) -> list[SearchResult]:
        """Answer the shows recorded for this very title."""
        return self.shows.get(title, [])


def _taken(client: Any, title: str, year: int | None) -> int | None:
    """Give the film taken without a person, ``None`` when one is asked."""
    match, candidates = match_movie_detailed(client, title, year)
    return match.api_id if match is not None and classify_decision_trigger(match, candidates) is None else None


_THE_FEATURE = _film(959604, "L'Amour ouf", "L'Amour ouf", 2024, 1098)  # french-ok: the film's title
_SHORT = _film(1641813, "Beating Hearts", "Beating Hearts", 2023, 0)
_CHIHIRO = _film(129, "Le Voyage de Chihiro", "千と千尋の神隠し", 2001, 19509)
_THE_ART = _film(2, "The Art of 'Spirited Away'", "The Art of 'Spirited Away'", 2003, 12)


def test_the_film_of_the_exact_year_under_another_title_wins_over_the_namesake_a_year_off() -> None:
    """« Beating Hearts » of 2024 is « L'Amour ouf », never the unknown short film of 2023."""
    client = _Tmdb({"Beating Hearts": [_SHORT, _THE_FEATURE]}, {959604: ("Beating Hearts", "L'Amour ouf")})
    assert _taken(client, "Beating Hearts", 2024) == 959604


@pytest.mark.parametrize("titles", [{959604: ("L'Amour ouf",)}, {}], ids=["not its title", "unread"])
def test_a_namesake_a_year_off_is_asked_when_the_other_title_is_not_proven(titles: dict[int, tuple[str, ...]]) -> None:
    """Nothing proves the film of the exact year, and the one a year off is doubtful: a person says."""
    assert _taken(_Tmdb({"Beating Hearts": [_SHORT, _THE_FEATURE]}, titles), "Beating Hearts", 2024) is None


@pytest.mark.parametrize(
    ("title", "year", "films", "right"),
    [
        # Lesser known than the film a year off.
        (
            "The Batman",
            2021,
            [
                _film(414906, "The Batman", "The Batman", 2022, 13185),
                _film(736073, "Batman : The Long Halloween", "Batman: The Long Halloween", 2021, 753),
            ],
            414906,
        ),
        # Found for its longer title, which says why it was.
        (
            "Mandibules",
            2020,
            [
                _film(638965, "Mandibules", "Mandibules", 2021, 651),
                _film(5, "Mandibules et compagnie", "Mandibules et compagnie", 2020, 900),
            ],
            638965,
        ),
    ],
)
def test_a_film_dated_a_year_off_is_still_taken_without_a_read(
    title: str, year: int, films: list[SearchResult], right: int
) -> None:
    """A year off is how a film is dated in another country: a lesser or a longer namesake changes nothing."""
    client = _Tmdb({title: films})
    assert _taken(client, title, year) == right
    assert client.read == []


def test_a_film_named_by_another_of_its_titles_is_recognised_with_one_read() -> None:
    """« Spirited Away » is « Le Voyage de Chihiro », not the documentary whose title holds the words."""
    client = _Tmdb({"Spirited Away": [_THE_ART, _CHIHIRO]}, {129: ("Spirited Away", "Le Voyage de Chihiro")})
    assert _taken(client, "Spirited Away", 2001) == 129
    assert client.read == [129]


def test_another_title_does_not_name_a_film_without_a_year() -> None:
    """« Kimi no Na wa » is the film of 2016 and one of 1953: without a year nothing is read, a person says."""
    client = _Tmdb({"Kimi no Na wa": [_film(372058, "Your Name.", "君の名は。", 2016, 13365)]})
    assert _taken(client, "Kimi no Na wa", None) is None
    assert client.read == []


def test_a_title_no_film_bears_is_asked_after_the_read() -> None:
    """A read that proves nothing leaves the question, under the threshold."""
    client = _Tmdb({"Drive": [_film(1, "Big Driver", "Big Driver", 2014, 243)]}, {1: ("Big Driver", "Détour mortel")})
    assert _taken(client, "Drive", 2015) is None


def test_each_side_of_an_aka_is_compared() -> None:
    """« X AKA Y » is no film's title: the side TMDB finds names the film."""
    name = _film(372058, "Your Name.", "君の名は。", 2016, 13365)
    assert _taken(_Tmdb({"Your Name": [name]}), "Your Name AKA Kimi no Na wa", 2016) == 372058
    assert _taken(_Tmdb({"Your Name": [name]}), "Kimi no na wa aka Your Name", 2016) == 372058


def test_two_sides_that_name_two_films_are_asked() -> None:
    """The two titles contradict one another: neither film is taken."""
    films = {"One": [_film(1, "One", "One", 2016, 50)], "Two": [_film(2, "Two", "Two", 2016, 50)]}
    assert _taken(_Tmdb(films), "One AKA Two", 2016) is None


def _show(provider: str, show_id: int, title: str, year: int, aliases: tuple[str, ...] = ()) -> SearchResult:
    """Build a show as a provider's search answers it."""
    return SearchResult(provider, str(show_id), title, year, MediaType.TV, aliases=aliases)


_FRIEREN = _show("tvdb", 424536, "Frieren", 2023, ("Frieren: Beyond Journey's End", "Sousou no Frieren"))


@pytest.mark.parametrize(
    ("title", "searched"),
    [
        ("Frieren Beyond Journeys End Sousou no Frieren", "Frieren Beyond Journeys End Sousou no Frieren"),
        ("Frieren Beyond Journey's End AKA Sousou no Frieren", "Sousou no Frieren"),
    ],
)
def test_a_show_named_twice_is_recognised(title: str, searched: str) -> None:
    """Its two titles side by side, or on each side of an AKA, name one show."""
    match, candidates = match_tvshow_detailed(_Tvdb({searched: [_FRIEREN]}), _Tmdb({}), title, None)  # type: ignore[arg-type]
    assert match is not None and match.api_id == 424536
    assert classify_decision_trigger(match, candidates) is None


def test_a_title_beside_other_words_is_not_two_titles() -> None:
    """« Frieren Mini Anime » bears one of the titles and words that are none: a person is asked."""
    name = "Sousou no Frieren Mini Anime"
    match, candidates = match_tvshow_detailed(_Tvdb({name: [_FRIEREN]}), _Tmdb({}), name, None)  # type: ignore[arg-type]
    assert classify_decision_trigger(match, candidates) is not None


def test_a_show_tmdb_knows_by_a_german_title_is_found_at_tvdb() -> None:
    """TMDB's other titles name the show, and TVDB gives its sheet."""
    name = "Frieren Nach dem Ende der Reise"
    tmdb = _Tmdb({name: [_show("tmdb", 209867, "Frieren", 2023)]}, {209867: ("Frieren", name)})
    match, _ = match_tvshow_detailed(_Tvdb({"Frieren": [_FRIEREN]}), tmdb, name, None)  # type: ignore[arg-type]
    assert match is not None and (match.source, match.api_id) == ("tvdb", 424536)

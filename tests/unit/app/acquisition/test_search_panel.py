"""What a person types on a phone finds the film or the show they mean: a panel of well-known titles.

``tests/fixtures/search/relevance-panel.json`` holds the answers TMDB and TVDB gave on 2026-12-30, cut to the fields
their parsers read and to the rows that rank near the top, and the panel: ``[typed, kind, provider, id, title, worst
rank accepted]``. The order itself is held here, not the calls: :class:`_Tmdb` answers a whole search in one page.

A new title goes in with its expected answer written before its rank is read. A rank that rises is no reason to
rewrite the panel: say which title moved, and why a person accepts it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire.domain import FollowedSeries, FollowKind
from personalscraper.api.metadata._base import SearchResult
from personalscraper.api.metadata._tmdb_parsers import parse_search_result as parse_tmdb
from personalscraper.api.metadata._tvdb_parsers import parse_search_result as parse_tvdb
from personalscraper.app.acquisition import search as search_module
from personalscraper.app.acquisition.search import ProviderSearch, SearchedMedium
from personalscraper.app.acquisition.search_cache import SearchResultCache
from personalscraper.core._contracts import ApiError
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.ownership import HeldShow
from tests.unit.app.acquisition.test_provider_search import _ACTOR

_RECORDED: dict[str, Any] = json.loads(
    (Path(__file__).parents[3] / "fixtures" / "search" / "relevance-panel.json").read_text(encoding="utf-8")
)


class _Recorded:
    """The two providers as they answered, every question kept."""

    def __init__(self) -> None:
        """Nothing was asked yet."""
        self.asked: list[str] = []

    def _answer(self, path: str, query: str, year: int | None) -> list[dict[str, Any]]:
        """The rows recorded for one question.

        Args:
            path: The provider and its endpoint.
            query: The text searched.
            year: The year asked, or ``None``.

        Returns:
            The rows; a question that was not recorded fails the test.
        """
        self.asked.append(f"{path}|{query}")
        rows: list[dict[str, Any]] = _RECORDED["answers"][f"{path}|{query}|{year or ''}"]
        return rows

    def search_movie(self, query: str, year: int | None = None, **_kw: object) -> list[SearchResult]:
        """TMDB's films."""
        return [parse_tmdb(row, "tmdb") for row in self._answer("tmdb/search/movie", query, year)]

    def search_tv(self, query: str, year: int | None = None, **_kw: object) -> list[SearchResult]:
        """TMDB's shows."""
        return [parse_tmdb(row, "tmdb") for row in self._answer("tmdb/search/tv", query, year)]

    def search_multi(self, query: str) -> list[SearchResult]:
        """TMDB's films and shows."""
        return [
            parse_tmdb(row, "tmdb")
            for row in self._answer("tmdb/search/multi", query, None)
            if row["media_type"] in ("movie", "tv")
        ]

    def search_series(self, query: str, year: int | None = None) -> list[SearchResult]:
        """TVDB's shows."""
        return [parse_tvdb(row, "tvdb", language="fra") for row in self._answer("tvdb/search", query, year)]


class _Library:
    """A library that holds shows under their TVDB ids, as most of the shows are."""

    def __init__(self, shows: dict[int, tuple[str, int]]) -> None:
        """Hold the shows.

        Args:
            shows: ``{TVDB id: (title, first-air year)}``.
        """
        self.shows = shows

    def owns(self, media_ref: MediaRef, *, kind: str, **_kw: object) -> bool:
        """No film is held."""
        return False

    def holds_show(self, media_ref: MediaRef) -> bool:
        """Each show, by its TVDB id."""
        return media_ref.tvdb_id in self.shows

    def shows_of(self, year: int) -> list[HeldShow]:
        """The shows of a year."""
        return [HeldShow((title,), frozenset({"tvdb"})) for title, first in self.shows.values() if first == year]

    def close(self) -> None:
        """Nothing is open."""


@pytest.fixture(autouse=True)
def _on_the_day_of_the_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """The recency is read from the year: the panel is judged in the year it was recorded."""

    class _Then(datetime):
        """The clock of that day."""

        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            """The day of the record."""
            return datetime(2026, 12, 30, tzinfo=tz)

    monkeypatch.setattr(search_module, "datetime", _Then)


def _found(query: str, client: object, library: _Library | None = None, kind: Any = None) -> tuple[SearchedMedium, ...]:
    """Search as the add screen does.

    Args:
        query: What is typed.
        client: The two providers.
        library: What the library holds, or ``None``.
        kind: The kind restriction.

    Returns:
        The first page.
    """
    service = ProviderSearch(
        clients=lambda: nullcontext((client, client)),  # type: ignore[arg-type]  # one fake for both
        indexer_db=Path("library.db") if library is not None else None,
        ownership=(lambda _path: library) if library is not None else None,
        cache=SearchResultCache(),
    )
    return service.search(_ACTOR, query, kind).results


@pytest.mark.parametrize(
    ("query", "kind", "provider", "provider_id", "title", "worst"),
    _RECORDED["panel"],
    ids=[row[0] for row in _RECORDED["panel"]],
)
def test_what_is_typed_finds_what_is_meant(
    query: str, kind: str, provider: str, provider_id: str, title: str, worst: int
) -> None:
    """Each title of the panel at its rank, or better."""
    client = _Recorded()
    found = [(one.kind, one.provider, str(one.provider_id)) for one in _found(query, client)]
    assert (kind, provider, provider_id) in found[:worst], f"{title} is not in the first {worst}: {found[:5]}"


@pytest.mark.parametrize(
    "query", ["la bande à picsou 2017", "la bande a picsou", "la casa de papel", "emilie in paris"]
)
def test_a_show_is_listed_once(query: str) -> None:
    """One show, whichever provider answers it, under whichever of its names."""
    shows = [
        (one.title.removesuffix(f" ({one.year})").lower(), one.year)
        for one in _found(query, _Recorded(), kind=None)
        if one.kind == "tv"
    ]
    assert len(shows) == len(set(shows)), shows


@pytest.mark.parametrize(
    ("query", "tvdb_id", "title", "year"),
    [
        ("demain a la une", 74295, "Demain à la Une", 1996),
        ("la bande a picsou", 75931, "La bande à Picsou", 1987),
        ("la bande a picsou", 330134, "La Bande à Picsou", 2017),
        ("orelsan montre jamais ça a personne", 410658, "ORELSAN Montre jamais ça à personne", 2021),
    ],
)
def test_a_show_held_is_said_held_however_it_is_typed(query: str, tvdb_id: int, title: str, year: int) -> None:
    """TVDB finds nothing under a small word without its accent: the show was offered as one not held."""
    held = [one for one in _found(query, _Recorded(), _Library({tvdb_id: (title, year)})) if one.owned]
    assert [(one.provider, one.provider_id) for one in held] == [("tvdb", tvdb_id)]


class _Alone:
    """TMDB answers one show, TVDB nothing whatever it is asked."""

    def __init__(self, *shows: SearchResult, fail_again: Exception | None = None) -> None:
        """Hold what is answered.

        Args:
            shows: The shows TMDB answers.
            fail_again: What TVDB raises when it is asked a second time.
        """
        self.shows = list(shows)
        self.fail_again = fail_again
        self.asked: list[str] = []

    def search_movie(self, query: str, year: int | None = None, **_kw: object) -> list[SearchResult]:
        """No film."""
        self.asked.append(f"movie {query}")
        return []

    def search_tv(self, query: str, year: int | None = None, **_kw: object) -> list[SearchResult]:
        """The shows."""
        self.asked.append(f"tv {query}")
        return self.shows

    def search_multi(self, query: str) -> list[SearchResult]:
        """Nothing more."""
        self.asked.append(f"multi {query}")
        return []

    def search_series(self, query: str, year: int | None = None) -> list[SearchResult]:
        """Nothing at TVDB."""
        again = any(one.startswith("tvdb") for one in self.asked)
        self.asked.append(f"tvdb {query}")
        if again and self.fail_again is not None:
            raise self.fail_again
        return []


def _on_tmdb(provider_id: str, title: str, year: int, votes: int = 400) -> SearchResult:
    """A show as TMDB answers it.

    Args:
        provider_id: Its TMDB id.
        title: Its title.
        year: Its first-air year.
        votes: Its votes.

    Returns:
        The row.
    """
    return SearchResult(
        provider="tmdb",
        provider_id=provider_id,
        title=title,
        year=year,
        media_type="tv",
        popularity=9.0,
        vote_count=votes,
        overview="x",
    )


class TestAShowTmdbAloneAnswers:
    """TVDB never answers it: its name and its year tell it, when nothing else is called so."""

    def test_the_one_show_of_that_name_and_year_is_held(self) -> None:
        """Held under its TVDB id, answered under its TMDB id."""
        found = _found(
            "les heritiers", _Alone(_on_tmdb("9", "Les Héritiers", 1996)), _Library({5: ("Les Héritiers", 1996)})
        )
        assert [one.owned for one in found] == [True]

    @pytest.mark.parametrize(
        ("rows", "held"),
        [
            pytest.param([("9", "Les Héritiers", 1997)], {5: ("Les Héritiers", 1996)}, id="another year"),
            pytest.param(
                [("9", "Les Héritiers", 1996), ("10", "Les Héritiers", 1996)],
                {5: ("Les Héritiers", 1996)},
                id="two shows of that name that year",
            ),
            pytest.param(
                [("9", "Les Héritiers", 1996)],
                {5: ("Les Héritiers", 1996), 6: ("Les héritiers", 1996)},
                id="two held of that name that year",
            ),
        ],
    )
    def test_a_doubt_says_nothing(self, rows: list[tuple[str, str, int]], held: dict[int, tuple[str, int]]) -> None:
        """Said held, a show that is not would never be followed."""
        found = _found("les heritiers", _Alone(*(_on_tmdb(*row) for row in rows)), _Library(held))
        assert not any(one.owned for one in found)

    def test_tvdb_is_asked_once_more_with_the_title_tmdb_gives(self) -> None:
        """One question, and none when it was typed as TMDB writes it."""
        client = _Alone(_on_tmdb("9", "Les Héritiers", 1996))
        _found("les heritiers", client)
        assert client.asked == [
            "movie les heritiers",
            "tvdb les heritiers",
            "tv les heritiers",
            "tvdb Les Héritiers",
        ]
        as_written = _Alone(_on_tmdb("9", "Les Héritiers", 1996))
        _found("les Héritiers", as_written)
        assert sum(one.startswith("tvdb") for one in as_written.asked) == 1

    def test_a_tvdb_that_fails_the_second_time_leaves_the_lot_said_partial(self) -> None:
        """The show stays, and the page says TVDB is missing: it is asked again at the next search."""
        client = _Alone(_on_tmdb("9", "Les Héritiers", 1996), fail_again=ApiError("tvdb", 503, "down"))
        cache = SearchResultCache()
        service = ProviderSearch(clients=lambda: nullcontext((client, client)), indexer_db=None, cache=cache)  # type: ignore[arg-type]
        page = service.search(_ACTOR, "les heritiers", None)
        assert [one.title for one in page.results] == ["Les Héritiers"]
        assert [one.provider for one in page.degraded] == ["tvdb"]
        assert cache.get("les heritiers", None) is None


class TestASecondAttempt:
    """A shorter text is searched when nothing answers, and only then."""

    @pytest.mark.parametrize("query", ["toy story", "joker", "kaamelott", "the matrix", "stranger thing"])
    def test_a_title_that_is_answered_costs_no_call_more(self, query: str) -> None:
        """The three questions of a search, no more."""
        client = _Recorded()
        _found(query, client)
        assert len(client.asked) == 3

    def test_nothing_found_costs_two_calls_at_most(self) -> None:
        """As many again would be a second search."""
        client = _Alone()
        assert _found("zzz qqq xxx www", client) == ()
        assert [one for one in client.asked if one.startswith("multi")] == ["multi xxx www", "multi zzz qqq"]

    def test_what_a_shorter_text_finds_is_kept_when_it_is_near(self) -> None:
        """« truc en plus » finds other titles: none but the one typed almost so is shown."""

        class _Shorter(_Alone):
            """The shorter text finds two shows."""

            def search_multi(self, query: str) -> list[SearchResult]:
                """One near, one far."""
                return [_on_tmdb("1", "Un p'tit truc en plus", 2024), _on_tmdb("2", "Un amour en plus", 2020)]

        assert [one.title for one in _found("un petit truc en plus", _Shorter())] == ["Un p'tit truc en plus"]

    def test_a_shorter_text_that_fails_leaves_the_answer(self) -> None:
        """The search itself was answered: it found nothing."""

        class _Failing(_Alone):
            """TMDB stops answering."""

            def search_multi(self, query: str) -> list[SearchResult]:
                """Down."""
                raise ApiError("tmdb", 503, "down")

        assert _found("zzz qqq", _Failing()) == ()


@pytest.mark.parametrize(
    ("query", "shows"),
    [("zzz qqq", ()), ("les heritiers", (_on_tmdb("9", "Les Héritiers", 1996, votes=40),))],
    ids=["a shorter text", "another writing"],
)
def test_a_text_tmdb_did_not_answer_leaves_the_lot_said_partial(query: str, shows: tuple[SearchResult, ...]) -> None:
    """Kept as whole, a title typed with a mistake was « no result » until the cache let go, TMDB being back."""

    class _Failing(_Alone):
        """TMDB stops answering after the search itself."""

        def search_multi(self, query: str) -> list[SearchResult]:
            """Down."""
            raise ApiError("tmdb", 503, "down")

    client, cache = _Failing(*shows), SearchResultCache()
    service = ProviderSearch(clients=lambda: nullcontext((client, client)), indexer_db=None, cache=cache)  # type: ignore[arg-type]

    page = service.search(_ACTOR, query, None)

    assert [(one.provider, one.cause) for one in page.degraded] == [("tmdb", "unavailable")]
    assert cache.get(query, None) is None


class TestAnotherWriting:
    """A title only a namesake answers is searched once more, written another way, and only then."""

    @pytest.mark.parametrize(
        ("query", "again"),
        [
            ("les intouchables", ["intouchables"]),
            ("le problème à trois corps", ["le problème à 3 corps"]),
            ("jurasic park", ["jurassic park"]),
            ("les evades", []),
            ("spirited away", []),
            ("12 hommes en colere", []),
        ],
    )
    def test_one_call_more_at_most(self, query: str, again: list[str]) -> None:
        """The article left out, the number in figures, or the word as the titles answered write it."""
        client = _Recorded()
        _found(query, client)
        assert [one.partition("|")[2] for one in client.asked if one.startswith("tmdb/search/multi")] == again
        assert len(client.asked) == 3 + len(again)

    def test_a_second_call_that_fails_leaves_the_answer(self) -> None:
        """The namesake stays: the search itself was answered."""

        class _Failing(_Alone):
            """TMDB stops answering."""

            def search_multi(self, query: str) -> list[SearchResult]:
                """Down."""
                raise ApiError("tmdb", 503, "down")

        found = _found("les heritiers", _Failing(_on_tmdb("9", "Les Héritiers", 1996, votes=40)))
        assert [one.title for one in found] == ["Les Héritiers"]

    def test_a_second_call_brings_only_what_is_called_so(self) -> None:
        """« heritiers » finds other titles: they are not what was asked."""

        class _More(_Alone):
            """The other text finds two shows."""

            def search_multi(self, query: str) -> list[SearchResult]:
                """One of that name, one not."""
                return [_on_tmdb("1", "Héritiers", 2024), _on_tmdb("2", "Une fortune disputée", 2020)]

        found = _found("les heritiers", _More(_on_tmdb("9", "Les Héritiers", 1996, votes=40)))
        assert [one.title for one in found] == ["Héritiers", "Les Héritiers"]


class _ById:
    """TMDB, that knows one film and one show under two IMDb ids."""

    def find_ids_by_imdb(self, imdb_id: str) -> dict[str, int]:
        """The TMDB id of each."""
        return {"tt0133093": {"movie": 603}, "tt0944947": {"tv": 1399}}.get(imdb_id, {})

    def _of(self, title: str, **ids: str) -> object:
        """The details of one."""
        return type("Details", (), {"title": title, "year": 1999, "overview": "x", "images": [], "external_ids": ids})()

    def get_movie(self, provider_id: int) -> object:
        """The film."""
        return self._of("Matrix")

    def get_tv(self, provider_id: int) -> object:
        """The show, whose TVDB id TMDB knows."""
        return self._of("Game of Thrones", tvdb="121361")


class TestAnImdbIdTyped:
    """An IMDb id typed in the title field finds its medium: searched as a title, it found nothing."""

    @pytest.mark.parametrize(
        ("typed", "kind", "titles"),
        [
            ("tt0133093", None, ["Matrix"]),
            (" tt0133093 ", None, ["Matrix"]),
            ("tt0133093", "tv", []),
            ("tt0000001", None, []),
        ],
    )
    def test_the_medium_of_that_id(self, typed: str, kind: Any, titles: list[str]) -> None:
        """Of the kind asked, or none."""
        assert [one.title for one in _found(typed, _ById(), kind=kind)] == titles

    def test_a_show_held_under_its_tvdb_id_is_said_held(self) -> None:
        """TMDB says its TVDB id, by which the library holds it."""
        found = _found("tt0944947", _ById(), _Library({121361: ("Game of Thrones", 2011)}))
        assert [one.owned for one in found] == [True]


class _Follows:
    """A store that holds one follow, by its TVDB id."""

    def find_all_by_refs(self, lookups: Sequence[tuple[MediaRef, FollowKind | None]]) -> list[list[FollowedSeries]]:
        """The follow, for a ref that names TVDB 121361."""
        row = FollowedSeries(media_ref=MediaRef(tvdb_id=121361), title="x", added_at=1, kind="show")
        return [[row] if ref.tvdb_id == 121361 else [] for ref, _kind in lookups]


def test_a_show_followed_under_the_other_id_is_said_followed() -> None:
    """A lookup by its TMDB id offered to follow it a second time."""
    clients: Callable[[], Any] = lambda: nullcontext((_ById(), _ById()))  # noqa: E731 — the seam is a callable
    service = ProviderSearch(clients=clients, indexer_db=None, cache=SearchResultCache(), follows=_Follows())
    assert service.by_id(_ACTOR, "tmdb", 1399, "tv").followed is True

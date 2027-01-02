"""``ProviderSearch`` as v1 serves it: failures said as failures, one follow batch, an IMDb id resolved.

P11a copied v0's search faithfully, v0's slips included (carried from review row 41): a provider
exception read as « not found », two dead TV providers answered as an empty page, a follow lookup
per result, an IMDb number handed to TMDB as if it were a TMDB id. These cases hold what v1 says
instead. The copy's own cases stay in ``test_provider_search.py``.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import nullcontext

import pytest

from personalscraper.acquire.domain import FollowedSeries, FollowKind
from personalscraper.api.metadata._base import MediaDetails, SearchResult
from personalscraper.app.acquisition.search import ProviderSearch
from personalscraper.app.acquisition.search_cache import SearchResultCache
from personalscraper.app.errors import AppBadRequest, AppUnavailable, RefusalCode
from personalscraper.core._contracts import ApiError
from personalscraper.core.identity import MediaRef
from tests.unit.app.acquisition.test_provider_search import _ACTOR, _movie, _show, _Tmdb, _Tvdb


def _service(tmdb: object, tvdb: object, follows: object = None) -> ProviderSearch:
    """Build the service over fake clients, a fresh cache and the follow lookup given.

    Args:
        tmdb: The TMDB client fake.
        tvdb: The TVDB client fake.
        follows: The follow lookup, or ``None``.

    Returns:
        The service; no indexer is configured, so nothing is flagged owned.
    """
    return ProviderSearch(
        clients=lambda: nullcontext((tmdb, tvdb)),
        indexer_db=None,
        cache=SearchResultCache(),
        follows=follows,  # type: ignore[arg-type]  # a fake lookup
    )


class _BatchLookup:
    """A follow lookup that counts how it is asked and answers a configured set of ids."""

    def __init__(self, followed: set[int] = frozenset()) -> None:  # type: ignore[assignment]
        self.followed = followed
        self.batches: list[int] = []

    def find_all_by_refs(self, lookups: Sequence[tuple[MediaRef, FollowKind | None]]) -> list[list[FollowedSeries]]:
        """Answer every lookup at once, noting how many were asked together.

        Args:
            lookups: The ``(ref, kind)`` pairs.

        Returns:
            A standing follow for each ref whose TMDB id is configured, else nothing.
        """
        self.batches.append(len(lookups))
        return [
            [FollowedSeries(media_ref=ref, title="x", added_at=1, kind=kind or "movie")]
            if ref.tmdb_id in self.followed
            else []
            for ref, kind in lookups
        ]


class _ExplodingLookup:
    """A follow store that cannot be read."""

    def find_all_by_refs(self, lookups: Sequence[tuple[MediaRef, FollowKind | None]]) -> list[list[FollowedSeries]]:
        """Fail as a locked or corrupt ``acquire.db`` does.

        Args:
            lookups: The pairs asked.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("acquire.db is locked")


class TestFollowedFlag:
    """``followed`` is read in one batch; a store that cannot be read is an error, never ``False``."""

    def test_a_page_is_flagged_by_one_batch_not_one_lookup_per_result(self) -> None:
        """Five results, one store call carrying five lookups."""
        lookup = _BatchLookup(followed={2})
        movies = [_movie(str(i), f"Dune {i}", 2000 + i, popularity=10.0 - i) for i in range(1, 6)]

        page = _service(_Tmdb(movies, []), _Tvdb(), lookup).search(_ACTOR, "dune", "movie")

        assert lookup.batches == [5]
        assert {r.provider_id: r.followed for r in page.results} == {1: False, 2: True, 3: False, 4: False, 5: False}

    def test_a_raising_follow_store_lets_the_error_rise(self) -> None:
        """A store that cannot be read is no « not followed »: the search fails as it did before v1."""
        with pytest.raises(RuntimeError, match="locked"):
            _service(_Tmdb([_movie("1", "Dune", 2021)], []), _Tvdb(), _ExplodingLookup()).search(
                _ACTOR, "dune", "movie"
            )

    def test_a_raising_follow_store_fails_a_lookup_too(self) -> None:
        """The lookup by id is flagged by the same pass, and fails the same way."""
        with pytest.raises(RuntimeError, match="locked"):
            _service(object(), _ById(shows={255968: "Kaamelott"}), _ExplodingLookup()).lookup(_ACTOR, "tvdb", "255968")

    def test_an_absent_follow_store_still_serves_the_search(self) -> None:
        """No store wired is another thing: nothing to read, the flag is simply not probed."""
        page = _service(_Tmdb([_movie("1", "Dune", 2021)], []), _Tvdb(), None).search(_ACTOR, "dune", "movie")

        assert [r.title for r in page.results] == ["Dune"]


class _FailingTvdb:
    """A TVDB that cannot be reached."""

    def search_series(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        raise ApiError(provider="tvdb", http_status=503, message="down")


class _FailingTmdbTv(_Tmdb):
    """A TMDB whose television search fails, its film search answering."""

    def search_tv(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        raise ApiError(provider="tmdb", http_status=503, message="down")


class TestTelevisionFailures:
    """Two television providers down is a failure, never an empty page."""

    def test_both_television_providers_failing_is_provider_unavailable(self) -> None:
        """A search for shows that nobody could answer says so."""
        with pytest.raises(AppUnavailable) as refused:
            _service(_FailingTmdbTv([], []), _FailingTvdb()).search(_ACTOR, "silo", "tv")

        assert refused.value.code is RefusalCode.PROVIDER_UNAVAILABLE

    def test_both_television_providers_refusing_their_key_is_a_refused_key(self) -> None:
        """Nobody answered for shows because the keys are refused: said so, never as an outage."""

        class _RefusingTvdb:
            """A TVDB that refuses the key."""

            def search_series(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
                raise ApiError(provider="tvdb", http_status=401, message="Unauthorized")

        class _RefusingTmdbTv(_Tmdb):
            """A TMDB that refuses the key on its television search."""

            def search_tv(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
                raise ApiError(provider="tmdb", http_status=401, message="Invalid API key")

        with pytest.raises(AppUnavailable) as refused:
            _service(_RefusingTmdbTv([], []), _RefusingTvdb()).search(_ACTOR, "silo", "tv")

        assert refused.value.code is RefusalCode.PROVIDER_KEY_REFUSED

    def test_a_film_search_refused_for_its_key_is_a_refused_key(self) -> None:
        """The film search says the refused key too."""

        class _RefusingTmdb(_Tmdb):
            """A TMDB that refuses the key on its film search."""

            def search_movie(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
                raise ApiError(provider="tmdb", http_status=401, message="Invalid API key")

        with pytest.raises(AppUnavailable) as refused:
            _service(_RefusingTmdb([], []), _Tvdb()).search(_ACTOR, "dune", "movie")

        assert refused.value.code is RefusalCode.PROVIDER_KEY_REFUSED

    def test_a_failed_search_is_not_cached_as_an_empty_answer(self) -> None:
        """The next try asks the providers again."""
        cache = SearchResultCache()
        service = ProviderSearch(
            clients=lambda: nullcontext((_FailingTmdbTv([], []), _FailingTvdb())), indexer_db=None, cache=cache
        )
        with pytest.raises(AppUnavailable):
            service.search(_ACTOR, "silo", "tv")

        assert cache.get("silo", "tv") is None

    def test_one_television_provider_failing_still_serves_the_other(self) -> None:
        """The degraded half is served (v0's rule, logged)."""
        shows = [_show("9", "Silo", 2023, popularity=5.0)]
        service = _service(_Tmdb([], shows), _FailingTvdb())

        assert [r.title for r in service.search(_ACTOR, "silo", "tv").results] == ["Silo"]

    def test_films_answering_beside_two_dead_television_providers_are_served(self) -> None:
        """A search of both kinds keeps the films that came: the lot is partial, not failed."""
        service = _service(_FailingTmdbTv([_movie("1", "Silo", 2020)], []), _FailingTvdb())

        assert [r.title for r in service.search(_ACTOR, "silo", None).results] == ["Silo"]


class _Details:
    """A provider's details of one medium."""

    def __init__(self, title: str = "Dune", year: int = 2021) -> None:
        self.title = title
        self.year = year
        self.overview = "Spice."
        self.images: list[object] = []


class _ById:
    """A provider client holding movies and shows by id, recording what it is asked."""

    def __init__(
        self,
        movies: dict[int, str] | None = None,
        shows: dict[int, str] | None = None,
        *,
        fail: Exception | None = None,
        imdb: dict[str, dict[str, int]] | None = None,
    ) -> None:
        self.movies = movies or {}
        self.shows = shows or {}
        self.fail = fail
        self.imdb = imdb or {}
        self.asked: list[tuple[str, object]] = []

    def _get(self, kind: str, held: dict[int, str], provider_id: object) -> object:
        self.asked.append((kind, provider_id))
        if self.fail is not None:
            raise self.fail
        if provider_id not in held:
            raise ApiError(provider="x", http_status=404, message="not found")
        return _Details(held[provider_id])  # type: ignore[index]

    def get_movie(self, provider_id: int) -> object:
        return self._get("movie", self.movies, provider_id)

    def get_tv(self, provider_id: int) -> object:
        return self._get("tv", self.shows, provider_id)

    def get_series(self, provider_id: int) -> object:
        return self._get("tv", self.shows, provider_id)

    def find_ids_by_imdb(self, imdb_id: str) -> dict[str, int]:
        self.asked.append(("find", imdb_id))
        if self.fail is not None:
            raise self.fail
        return self.imdb.get(imdb_id, {})


class TestLookup:
    """``lookup``: the medium or media a source knows under an identifier."""

    def test_a_tmdb_id_held_as_a_film_and_as_a_show_answers_both(self) -> None:
        """TMDB numbers films and shows apart: the same number can be two media."""
        client = _ById(movies={603: "The Matrix"}, shows={603: "A Show"})

        found = _service(client, object()).lookup(_ACTOR, "tmdb", "603")

        assert sorted((m.kind, m.title) for m in found) == [("movie", "The Matrix"), ("tv", "A Show")]

    def test_an_id_the_source_does_not_know_answers_nothing(self) -> None:
        """A 404 on both kinds is no result, not a failure."""
        assert _service(_ById(), object()).lookup(_ACTOR, "tmdb", "999") == ()

    def test_a_provider_failure_is_said_as_unavailable_not_as_not_found(self) -> None:
        """A 503 from the provider is the provider's: ``provider.unavailable`` naming it."""
        client = _ById(fail=ApiError(provider="tmdb", http_status=503, message="down"))

        with pytest.raises(AppUnavailable) as refused:
            _service(client, object()).lookup(_ACTOR, "tmdb", "603")

        assert refused.value.code is RefusalCode.PROVIDER_UNAVAILABLE
        assert refused.value.params == {"provider": "tmdb"}

    @pytest.mark.parametrize("status", [401, 403])
    def test_a_provider_that_refuses_its_key_is_said_as_a_refused_key_not_as_an_outage(self, status: int) -> None:
        """A 401 or a 403 is the provider refusing the key: trying again in a moment changes nothing.

        The refusal was ``provider.unavailable``, worded « ne répond pas : réessayez dans un instant »
        (BUGS.md, old row 947).
        """
        client = _ById(fail=ApiError(provider="tmdb", http_status=status, message="Invalid API key"))

        with pytest.raises(AppUnavailable) as refused:
            _service(client, object()).lookup(_ACTOR, "tmdb", "603")

        assert refused.value.code is RefusalCode.PROVIDER_KEY_REFUSED
        assert refused.value.params == {"provider": "tmdb"}

    def test_a_transport_exception_is_unavailable_too(self) -> None:
        """A timeout is not an id the provider does not know."""
        with pytest.raises(AppUnavailable):
            _service(_ById(fail=TimeoutError("slow")), object()).lookup(_ACTOR, "tmdb", "603")

    def test_a_provider_that_is_not_configured_is_unavailable(self) -> None:
        """No client for the provider asked: a failure to answer, not an empty answer."""
        with pytest.raises(AppUnavailable) as refused:
            _service(None, None).lookup(_ACTOR, "tvdb", "81189")

        assert refused.value.params == {"provider": "tvdb"}

    @pytest.mark.parametrize(("provider", "provider_id"), [("tmdb", "tt0133093"), ("tvdb", "12a"), ("imdb", "603")])
    def test_an_identifier_not_in_its_sources_format_is_refused_before_any_call(
        self, provider: str, provider_id: str
    ) -> None:
        """Digits for TMDB and TVDB, ``tt`` and digits for IMDb; anything else is ``request.invalid`` on ``id``."""
        client = _ById(movies={603: "x"})

        with pytest.raises(AppBadRequest) as refused:
            _service(client, client).lookup(_ACTOR, provider, provider_id)

        assert refused.value.params == {"fields": ["id"]}
        assert client.asked == []

    def test_an_imdb_id_is_resolved_at_tmdb_and_never_handed_to_it_as_a_tmdb_id(self) -> None:
        """TMDB's find endpoint maps the IMDb id to TMDB ids; ``get_movie`` is asked with the TMDB id."""
        client = _ById(movies={1234: "The Clone Wars"}, imdb={"tt1185834": {"movie": 1234}})

        found = _service(client, object()).lookup(_ACTOR, "imdb", "tt1185834")

        assert [(m.provider, m.provider_id, m.kind, m.title) for m in found] == [
            ("tmdb", 1234, "movie", "The Clone Wars")
        ]
        assert client.asked == [("find", "tt1185834"), ("movie", 1234)]

    def test_an_imdb_id_tmdb_does_not_know_answers_nothing(self) -> None:
        """The find endpoint matching nothing is no result."""
        client = _ById()

        assert _service(client, object()).lookup(_ACTOR, "imdb", "tt0000001") == ()
        assert client.asked == [("find", "tt0000001")]

    def test_an_imdb_lookup_failing_at_tmdb_is_unavailable(self) -> None:
        """The provider that could not resolve the id is named, not blamed on the id."""
        client = _ById(fail=ApiError(provider="tmdb", http_status=500, message="boom"))

        with pytest.raises(AppUnavailable):
            _service(client, object()).lookup(_ACTOR, "imdb", "tt1185834")


class TestByIdKeepsItsFailures:
    """``by_id`` (one kind asked) says a failure as a failure too; only an unknown id is a 404."""

    def test_a_provider_failure_is_unavailable(self) -> None:
        """A 503 is no longer read as « not found »."""
        client = _ById(fail=ApiError(provider="tmdb", http_status=503, message="down"))

        with pytest.raises(AppUnavailable):
            _service(client, object()).by_id(_ACTOR, "tmdb", 603, "movie")


class _ByTitle(_Tmdb):
    """A TMDB that finds a film only by a title it bears, as the real one: a year typed with it is not one."""

    def search_movie(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        """Answer the films whose title holds every word asked, of the year asked when one is.

        Args:
            query: The title searched.
            year: The year searched, or ``None``.
            _kw: Ignored.

        Returns:
            The films found.
        """
        return [
            one
            for one in self.movies
            if set(query.lower().split()) <= set(one.title.lower().split()) and year in (None, one.year)
        ]


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("nosferatu 1922", "653"),
        ("dune (1984)", "841"),
        ("blade runner 2049", "335984"),
        ("wonder woman 1984", "464052"),
        ("1917", "530915"),
        ("dune", "438631"),
    ],
)
def test_a_year_typed_after_the_title_finds_the_film_of_that_year(query: str, first: str) -> None:
    """« nosferatu 1922 » found nothing: the year was searched as a word of the title. A title's own number stays."""
    films = [
        _movie("426063", "Nosferatu", 2024),
        _movie("653", "Nosferatu", 1922),
        _movie("438631", "Dune", 2021, 90.0),
        _movie("841", "Dune", 1984, 10.0),
        _movie("335984", "Blade Runner 2049", 2017),
        _movie("78", "Blade Runner", 1982),
        _movie("464052", "Wonder Woman 1984", 2020),
        _movie("297762", "Wonder Woman", 2017),
        _movie("530915", "1917", 2019),
    ]
    page = _service(_ByTitle(films, []), _Tvdb()).search(_ACTOR, query, kind="movie")
    assert str(page.results[0].provider_id) == first
    assert len({one.provider_id for one in page.results}) == len(page.results), "each film once"


class _WithDetails(_Tmdb):
    """A TMDB that knows the IMDb id of some films, and counts how often it is asked for one."""

    def __init__(self, movies: list[SearchResult], imdb: dict[str, str], *, silent: bool = False) -> None:
        """Hold the films.

        Args:
            movies: What a search answers.
            imdb: The IMDb id of each film that has one.
            silent: Whether a film's details are refused.
        """
        super().__init__(movies, [])
        self._imdb = imdb
        self._silent = silent
        self.read: list[str] = []

    def get_movie(self, movie_id: str | int) -> MediaDetails:
        """Answer a film's details.

        Args:
            movie_id: The film.

        Returns:
            Its details, with its IMDb id when it has one.

        Raises:
            ApiError: When the details are refused.
        """
        self.read.append(str(movie_id))
        if self._silent:
            raise ApiError("tmdb", 503, "unavailable")
        known = {"imdb": self._imdb[str(movie_id)]} if str(movie_id) in self._imdb else {}
        return MediaDetails(
            provider="tmdb", provider_id=str(movie_id), title="Paper Lanterns", year=1992, external_ids=known
        )


_TWICE = [_movie("41", "Paper Lanterns", 1992, 30.0), _movie("42", "Paper Lanterns", 1992, 1.0)]


@pytest.mark.parametrize(
    ("imdb", "silent", "shown"),
    [
        pytest.param({"41": "tt0000041", "42": "tt0000041"}, False, [41], id="one id of another source: one film"),
        pytest.param({"41": "tt0000041", "42": "tt0000042"}, False, [41, 42], id="two ids: two films"),
        pytest.param({"41": "tt0000041"}, False, [41, 42], id="one says none: nothing proves it"),
        pytest.param({}, False, [41, 42], id="none says any: nothing proves it"),
        pytest.param({"41": "tt0000041", "42": "tt0000041"}, True, [41, 42], id="not read: nothing proves it"),
    ],
)
def test_a_film_the_provider_lists_twice_is_shown_once_only_when_an_identifier_proves_it(
    imdb: dict[str, str], silent: bool, shown: list[int]
) -> None:
    """« Les Misérables » (1992) stood twice in the search: a same title and year is no proof, a shared id is."""
    page = _service(_WithDetails(_TWICE, imdb, silent=silent), _Tvdb()).search(_ACTOR, "paper lanterns", kind="movie")

    assert [one.provider_id for one in page.results] == shown
    assert page.total == len(shown)


@pytest.mark.parametrize(("followed", "shown"), [(set(), 41), ({41}, 41), ({42}, 42)])
def test_a_film_listed_twice_keeps_the_number_it_is_followed_under(followed: set[int], shown: int) -> None:
    """Shown under its other number, a film already followed offered to be followed again."""
    lookup = _BatchLookup(followed=followed)
    tmdb = _WithDetails(_TWICE, {"41": "tt0000041", "42": "tt0000041"})

    page = _service(tmdb, _Tvdb(), follows=lookup).search(_ACTOR, "paper lanterns", kind="movie")

    assert [(one.provider_id, one.followed) for one in page.results] == [(shown, bool(followed))]
    assert page.total == 1


def test_films_of_other_names_or_years_are_never_read_one_by_one() -> None:
    """The proof costs a read a film: only two films of one name and one year are asked for it."""
    tmdb = _WithDetails(
        [_movie("41", "Paper Lanterns", 1992), _movie("43", "Paper Lanterns", 2012), _movie("44", "Paper Boats", 1992)],
        {},
    )

    _service(tmdb, _Tvdb()).search(_ACTOR, "paper lanterns", kind="movie")

    assert tmdb.read == []


def test_a_name_many_films_bear_is_not_read_without_end() -> None:
    """Ten films of one name and one year cost no more reads than the bound."""
    tmdb = _WithDetails([_movie(str(50 + at), "Paper Lanterns", 1992) for at in range(10)], {})

    _service(tmdb, _Tvdb()).search(_ACTOR, "paper lanterns", kind="movie")

    assert len(tmdb.read) == 4

"""``ProviderSearch``: v0's provider search and lookup, copied into v1's layer (K3 P11a).

Every case of v0's ``TestSearchEndpoint`` that belongs to the service rather than to the HTTP
boundary is replayed here with the same fake providers and the same expected results: the
lookup's two and the search's ten. The three answers owned by v0's route (the ``limit`` /
``offset`` bounds, the session, the empty query) replay in the route phase's tests.

The service is built by hand over fake provider clients, a fresh result cache and a fake
ownership checker: nothing here reaches a provider, a server or ``library.db``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Literal

import pytest

from personalscraper.acquire.catalogue import ProviderClients
from personalscraper.acquire.domain import FollowedSeries, FollowKind
from personalscraper.acquire.metadata_enrich import PosterChoice
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.metadata._base import SearchResult
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.owned_copy import OwnedCopy
from personalscraper.app.acquisition.search import ProviderSearch, scoped_provider_clients
from personalscraper.app.acquisition.search_cache import SEARCH_CACHE, SearchResultCache
from personalscraper.app.composition import LazyProviders
from personalscraper.app.errors import AppForbidden, AppNotFound, AppUnavailable, RefusalCode
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef

_ACTOR = Actor(
    account_id="account-requester",
    name="Requester",
    role_id="requester",
    role_kind=RoleKind.ORDINARY,
    role_rights=frozenset({Right.ACQUISITION_REQUEST}),
    ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
)


class _Tmdb:
    """A fake TMDB client serving canned rows."""

    def __init__(self, movies: list[SearchResult], shows: list[SearchResult]) -> None:
        self.movies = movies
        self.shows = shows
        self.movie_calls = 0

    def search_movie(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        self.movie_calls += 1
        return self.movies

    def search_tv(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        return self.shows

    def search_multi(self, query: str) -> list[SearchResult]:
        return []


class _Tvdb:
    """A fake TVDB client that finds nothing."""

    def search_series(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        return []


def _service(
    tmdb: object,
    tvdb: object,
    *,
    cache: SearchResultCache | None = None,
    indexer_db: Path | None = None,
    ownership: object = None,
    poster_of: PosterChoice | None = None,
) -> ProviderSearch:
    """Build the service over the fakes, with a fresh cache unless one is given."""
    return ProviderSearch(
        clients=lambda: nullcontext((tmdb, tvdb)),
        indexer_db=indexer_db,
        ownership=ownership,  # type: ignore[arg-type]  # a fake checker factory
        cache=cache if cache is not None else SearchResultCache(),
        poster_of=poster_of,
    )


def _movie(provider_id: str, title: str, year: int, popularity: float | None = None, **extra: str) -> SearchResult:
    """A TMDB movie row."""
    return SearchResult(
        provider="tmdb",
        provider_id=provider_id,
        title=title,
        year=year,
        media_type="movie",
        popularity=popularity,
        **extra,
    )


def _show(
    provider_id: str,
    title: str,
    year: int,
    popularity: float | None = None,
    provider: Literal["tmdb", "tvdb"] = "tmdb",
) -> SearchResult:
    """A show row."""
    return SearchResult(
        provider=provider, provider_id=provider_id, title=title, year=year, media_type="tv", popularity=popularity
    )


def _dunes(count: int, *, top: float) -> list[SearchResult]:
    """``count`` « Dune » films, the first the most popular."""
    return [_movie(str(i), f"Dune {i}", 2000 + i, popularity=top - i) for i in range(count)]


class TestSearch:
    """``ProviderSearch.search`` — v0's ``run_media_search`` and its search cases."""

    def test_search_both_kinds_sorted(self) -> None:
        """Both chains run; results are kind-tagged and ranked best-first."""
        movie = _movie("438631", "Dune", 2021, 120.0, poster_url="https://img/dune.jpg", overview="Sur Arrakis.")
        show = _show("1", "Prophecy", 2024, 1.0)

        page = _service(_Tmdb([movie], [show]), _Tvdb()).search(_ACTOR, "dune", None)

        assert len(page.results) == 2
        # 'dune' matches the film exactly and the show not at all → film first.
        assert page.results[0].kind == "movie"
        assert page.results[0].title == "Dune"
        assert page.results[0].poster_url == "https://img/dune.jpg"

    def test_search_shows_the_display_title_and_ranks_on_every_name(self) -> None:
        """The add screen shows ``display_title``; a query in the original name finds the row as well as one in it."""
        shown = SearchResult(
            provider="tvdb",
            provider_id="7",
            title="Quillon Reach",
            year=2020,
            media_type="tv",
            aliases=("Quillon Landing",),
            display_title="Quillon Landing",
        )
        tvdb = _Tvdb()
        tvdb.search_series = lambda *_a, **_k: [shown]  # type: ignore[method-assign]
        unrelated = _service(_Tmdb([], []), tvdb).search(_ACTOR, "zorvak plains", None)
        for query in ("quillon reach", "quillon landing"):
            tvdb = _Tvdb()
            tvdb.search_series = lambda *_a, **_k: [shown]  # type: ignore[method-assign]
            page = _service(_Tmdb([], []), tvdb).search(_ACTOR, query, None)
            assert [m.title for m in page.results] == ["Quillon Landing"]
            assert page.results[0].score > unrelated.results[0].score

    def test_search_keeps_the_title_when_the_row_has_no_display_title(self) -> None:
        """A row with no ``display_title`` (every TMDB row) shows its ``title`` as before."""
        page = _service(_Tmdb([_movie("1", "Quillon Reach", 2020)], []), _Tvdb()).search(_ACTOR, "quillon", None)
        assert [m.title for m in page.results] == ["Quillon Reach"]

    def test_series_owned_is_flagged_already_owned(self, tmp_path: Path) -> None:
        """An owned SERIES is flagged, not only an owned film.

        The ownership pass once only checked ``kind == "movie"`` results, so a series present
        in the library searched silent while films showed « already owned ». A series counts
        as owned as soon as its folder holds a live file.
        """
        movie = _movie("101", "Kaamelott — Premier volet", 2021)
        show = _show("202", "Kaamelott", 2005)
        calls: dict[str, object] = {}

        class _FakeChecker:
            def __init__(self, _path: object) -> None:
                pass

            def owns(self, ref: object, *, kind: str, **_kw: object) -> bool:
                calls["movie"] = (ref, kind)
                return True

            def holds_show(self, ref: object) -> bool:
                calls["show"] = ref
                return True

            def close(self) -> None:
                pass

        service = _service(_Tmdb([movie], [show]), _Tvdb(), indexer_db=tmp_path / "library.db", ownership=_FakeChecker)

        page = service.search(_ACTOR, "kaamelott", None)

        by_kind = {r.kind: r for r in page.results}
        assert by_kind["tv"].owned is True
        assert by_kind["movie"].owned is True
        # The series went through the show predicate with its id.
        assert getattr(calls["show"], "tmdb_id", None) == 202
        assert calls["movie"][1] == "movie"  # type: ignore[index]

    def test_search_kind_filter_movie_only(self) -> None:
        """kind=movie must not run the TV chain.

        The calls are recorded and counted: the TV gatherer swallows a provider's exception, so a
        fake that raises would pass even when the chain ran.
        """
        calls: list[str] = []
        movie = _movie("1", "Dune", 2021)

        class _MovieOnlyTmdb:
            def search_movie(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
                calls.append("search_movie")
                return [movie]

            def search_tv(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
                calls.append("search_tv")
                return []

        class _MovieOnlyTvdb:
            def search_series(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
                calls.append("search_series")
                return []

        page = _service(_MovieOnlyTmdb(), _MovieOnlyTvdb()).search(_ACTOR, "dune", "movie")

        assert len(page.results) == 1
        assert page.results[0].kind == "movie"
        assert calls == ["search_movie"]

    def test_total_counts_every_candidate_not_the_page(self) -> None:
        """Serving 5 of 30 says so: ``total`` is every ranked candidate."""
        page = _service(_Tmdb(_dunes(30, top=30.0), []), _Tvdb()).search(_ACTOR, "dune", "movie", limit=5)

        assert len(page.results) == 5
        assert page.total == 30
        assert page.limit == 5
        assert page.offset == 0

    def test_pages_do_not_overlap(self) -> None:
        """offset=0 and offset=10 share no candidate, and agree on the total."""
        service = _service(_Tmdb(_dunes(30, top=30.0), []), _Tvdb())

        first = service.search(_ACTOR, "dune", "movie", limit=10, offset=0)
        second = service.search(_ACTOR, "dune", "movie", limit=10, offset=10)

        ids_first = {r.provider_id for r in first.results}
        ids_second = {r.provider_id for r in second.results}
        assert ids_first & ids_second == set()
        assert first.total == second.total == 30
        assert second.offset == 10

    def test_offset_past_the_end_is_empty_not_an_error(self) -> None:
        """Paging past the last result is an empty page, still with the true total."""
        page = _service(_Tmdb([_movie("1", "Dune", 2021)], []), _Tvdb()).search(_ACTOR, "dune", "movie", offset=500)

        assert page.results == ()
        assert page.total == 1

    def test_all_kinds_share_one_popularity_scale(self) -> None:
        """« All » ranks films and shows on ONE scale, not two.

        Popularity is normalised against the most popular candidate in the lot. Ranking each
        kind in its own pass ran that normalisation twice, on two different maxima, producing
        two incomparable 1.000s. Measured in production 2026-08-05: 'monarch' put *Monarch City*
        (popularity 2.19) ahead of *Monarch: Legacy of Monsters* (popularity 34.45).
        """
        weak_film = _movie("1469143", "Monarch City", 2025, 2.19)
        popular_show = _show("202411", "Monarch: Legacy of Monsters", 2023, 34.45)

        page = _service(_Tmdb([weak_film], [popular_show]), _Tvdb()).search(_ACTOR, "monarch", None)

        assert page.results[0].title == "Monarch: Legacy of Monsters"
        assert page.results[0].kind == "tv"

    def test_kind_tag_follows_the_media_type_not_the_chain(self) -> None:
        """With one ranking pass, each row is tagged from its own media_type."""
        film = _movie("1", "Dune", 2021, 50.0)
        show = _show("2", "Dune Prophecy", 2024, 5.0, provider="tvdb")

        page = _service(_Tmdb([film], [show]), _Tvdb()).search(_ACTOR, "dune", None)

        by_id = {r.provider_id: r.kind for r in page.results}
        assert by_id[1] == "movie"
        assert by_id[2] == "tv"

    def test_second_page_does_not_re_query_the_providers(self) -> None:
        """Paging is free at the providers: the ranked lot is served from the cache.

        Before the cache, offset=30 replayed the full TMDB + TVDB fan-out and re-ranked ~130
        candidates just to hand back a window of a result set that had not changed.
        """
        tmdb = _Tmdb(_dunes(40, top=40.0), [])
        service = _service(tmdb, _Tvdb())

        first = service.search(_ACTOR, "dune-cache", "movie", limit=20, offset=0)
        asked = tmdb.movie_calls
        second = service.search(_ACTOR, "dune-cache", "movie", limit=20, offset=20)

        assert tmdb.movie_calls == asked, "the second page called the provider again"
        assert first.total == second.total == 40
        assert {r.provider_id for r in first.results} & {r.provider_id for r in second.results} == set()

    def test_a_cached_page_opens_no_provider_clients(self) -> None:
        """A page served from the cache builds no registry: v0's route built one per page.

        The accepted deviation from the copy: the answers are v0's, the wasted registry (and its
        502 on a page the cache could have served) is not carried over.
        """
        opened: list[str] = []

        def clients() -> object:
            opened.append("opened")
            return nullcontext((_Tmdb(_dunes(40, top=40.0), []), _Tvdb()))

        service = ProviderSearch(clients=clients, indexer_db=None, cache=SearchResultCache())  # type: ignore[arg-type]

        service.search(_ACTOR, "dune", "movie", limit=20, offset=0)
        service.search(_ACTOR, "dune", "movie", limit=20, offset=20)

        assert opened == ["opened"]

    def test_cache_key_separates_kinds(self) -> None:
        """« Movies » is never served the « All » lot from the cache."""
        film = _movie("1", "Dune", 2021, 9.0)
        show = _show("2", "Dune Show", 2024, 8.0)
        service = _service(_Tmdb([film], [show]), _Tvdb())

        both = service.search(_ACTOR, "dune-kinds", None)
        movies = service.search(_ACTOR, "dune-kinds", "movie")

        assert both.total == 2
        assert movies.total == 1


class TestLookup:
    """``ProviderSearch.by_id`` — v0's ``run_media_lookup`` and its two cases."""

    def test_lookup_by_id_resolves_a_result_without_following(self) -> None:
        """A by-id lookup RESOLVES and returns — it never follows.

        The add-by-ID form once followed on submit, sight unseen, which stored a nameless
        follow. Resolving first puts a real card on screen and leaves the add to a deliberate tap.
        """

        class _Details:
            title = "Kaamelott"
            year = 2005
            overview = "Les aventures du roi Arthur."
            images: list[object] = []

        class _LookupTvdb:
            def get_series(self, provider_id: int) -> object:
                assert provider_id == 255968
                return _Details()

        result = _service(object(), _LookupTvdb()).by_id(_ACTOR, "tvdb", 255968, "tv")

        assert result.title == "Kaamelott"
        assert result.provider_id == 255968
        assert result.kind == "tv"

    def test_lookup_serves_the_first_poster_artwork(self) -> None:
        """The card carries the first ``poster`` image the provider lists, never another type."""
        from types import SimpleNamespace

        details = SimpleNamespace(
            title="Dune",
            year=2021,
            overview="  ",
            images=[
                SimpleNamespace(type="fanart", url="https://img/fanart.jpg"),
                SimpleNamespace(type="poster", url="https://img/poster.jpg"),
            ],
        )

        class _LookupTmdb:
            def get_movie(self, provider_id: int) -> object:
                return details

        result = _service(_LookupTmdb(), object()).by_id(_ACTOR, "tmdb", 438631, "movie")

        assert result.poster_url == "https://img/poster.jpg"
        assert result.overview is None
        assert result.score == 1.0

    def test_lookup_serves_the_poster_the_scrape_will_file(self) -> None:
        """« Ajouter » draws what the follow will keep and the folder hold: the choice it is given names it."""

        class _Details:
            title = "Spirited Away"
            year = 2001
            overview = ""
            images: list[object] = []

        class _LookupTmdb:
            def get_movie(self, provider_id: int) -> object:
                return _Details()

        tmdb = _LookupTmdb()
        service = _service(tmdb, object(), poster_of=lambda client, _, kind: f"https://{client is tmdb}/{kind}.jpg")

        assert service.by_id(_ACTOR, "tmdb", 129, "movie").poster_url == "https://True/movie.jpg"

    def test_lookup_unknown_id_is_a_404_not_a_nameless_row(self) -> None:
        """An id the provider does not know FAILS as ``media.not_found``, never resolves blank."""

        class _LookupTvdb:
            def get_series(self, provider_id: int) -> object:
                raise ValueError("no such series")

        with pytest.raises(AppNotFound) as refused:
            _service(object(), _LookupTvdb()).by_id(_ACTOR, "tvdb", 999999999, "tv")

        assert refused.value.status == 404
        assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND

    def test_lookup_nameless_details_is_a_404(self) -> None:
        """A provider answering a row with no title is a 404 too (v0's second 404)."""

        class _Nameless:
            title = ""

        class _LookupTvdb:
            def get_series(self, provider_id: int) -> object:
                return _Nameless()

        with pytest.raises(AppNotFound):
            _service(object(), _LookupTvdb()).by_id(_ACTOR, "tvdb", 1, "tv")


class TestPerimeterAndSeams:
    """What the layer adds around the copy: authorisation, the failure mapping, the real seams."""

    def test_an_actor_without_the_request_right_is_refused_before_any_provider_call(self) -> None:
        """``@requires`` refuses first: ``right.missing``, no provider asked."""
        tmdb = _Tmdb([_movie("1", "Dune", 2021)], [])
        reader = Actor(
            account_id="account-reader",
            name="Reader",
            role_id="reader",
            role_kind=RoleKind.ORDINARY,
            role_rights=frozenset({Right.LIBRARY_READ}),
            ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
        )

        with pytest.raises(AppForbidden) as refused:
            _service(tmdb, _Tvdb()).search(reader, "dune", None)

        assert refused.value.code is RefusalCode.RIGHT_MISSING
        assert tmdb.movie_calls == 0

    def test_a_failing_movie_search_is_provider_unavailable(self) -> None:
        """v0's 502 on a movie-chain failure is the layer's ``provider.unavailable``."""

        class _Failing:
            def search_movie(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
                raise RuntimeError("tmdb down")

        with pytest.raises(AppUnavailable) as refused:
            _service(_Failing(), _Tvdb()).search(_ACTOR, "dune", "movie")

        assert refused.value.code is RefusalCode.PROVIDER_UNAVAILABLE
        assert refused.value.params == {"provider": "tmdb"}
        assert "tmdb down" not in refused.value.detail

    def test_the_default_cache_is_the_process_wide_one(self) -> None:
        """Left unset, the service pages through ``SEARCH_CACHE`` — the cache v0 already fills."""
        service = ProviderSearch(clients=lambda: nullcontext((object(), object())), indexer_db=None)

        assert service._cache is SEARCH_CACHE

    def test_scoped_provider_clients_maps_a_registry_failure_to_provider_unavailable(self) -> None:
        """A registry that cannot be built is v0's 502, here ``provider.unavailable``."""

        def _broken() -> Any:
            raise RuntimeError("no api key sk-secret")

        with pytest.raises(AppUnavailable) as refused:
            with scoped_provider_clients(LazyProviders(_broken)):
                pass

        assert refused.value.code is RefusalCode.PROVIDER_UNAVAILABLE
        assert "sk-secret" not in refused.value.detail

    def test_a_missing_provider_is_refused(self) -> None:
        """A lookup that cannot hand one of the two clients over is ``provider.unavailable``."""
        with pytest.raises(AppUnavailable) as refused:
            with scoped_provider_clients(ProviderClients(tvdb=None, tmdb=object())):  # type: ignore[arg-type]
                pass

        assert refused.value.code is RefusalCode.PROVIDER_UNAVAILABLE


def test_the_ownership_probe_gets_the_provider_id_as_a_media_ref(tmp_path: Path) -> None:
    """A TVDB row is probed by ``MediaRef(tvdb_id=…)``, a TMDB row by ``MediaRef(tmdb_id=…)``."""
    seen: list[MediaRef] = []

    class _Probe:
        def __init__(self, _path: object) -> None:
            pass

        def owns(self, ref: MediaRef, *, kind: str, **_kw: object) -> bool:
            seen.append(ref)
            return False

        def holds_show(self, ref: MediaRef) -> bool:
            seen.append(ref)
            return False

        def close(self) -> None:
            pass

    film = _movie("7", "Dune", 2021)
    show = _show("9", "Dune Show", 2024, provider="tvdb")

    class _ShowTvdb:
        def search_series(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
            return [show]

    _service(_Tmdb([film], []), _ShowTvdb(), indexer_db=tmp_path / "library.db", ownership=_Probe).search(
        _ACTOR, "dune", None
    )

    assert MediaRef(tmdb_id=7) in seen
    assert MediaRef(tvdb_id=9) in seen


def test_a_lookup_is_flagged_owned_like_a_search(tmp_path: Path) -> None:
    """The by-id lookup runs the same ownership pass: a held film says so on its card."""

    class _Held:
        def __init__(self, _path: object) -> None:
            pass

        def owns(self, media_ref: MediaRef, *, kind: str, **_kw: object) -> bool:
            return media_ref == MediaRef(tmdb_id=438631) and kind == "movie"

        def holds_show(self, media_ref: MediaRef) -> bool:
            return False

        def close(self) -> None:
            pass

    class _Details:
        title = "Dune"
        year = 2021
        overview = None
        images: list[object] = []

    class _LookupTmdb:
        def get_movie(self, provider_id: int) -> object:
            return _Details()

    service = _service(_LookupTmdb(), object(), indexer_db=tmp_path / "library.db", ownership=_Held)

    assert service.by_id(_ACTOR, "tmdb", 438631, "movie").owned is True
    assert service.by_id(_ACTOR, "tmdb", 1, "movie").owned is False


class _Held:
    """A fake ownership checker holding the films and shows it is built with."""

    def __init__(self, movies: set[int] = frozenset(), shows: set[int] = frozenset()) -> None:  # type: ignore[assignment]
        self.movies = movies
        self.shows = shows

    def __call__(self, _path: object) -> _Held:
        """Act as the factory the service takes: the same instance answers."""
        return self

    def owns(self, media_ref: MediaRef, *, kind: str, **_kw: object) -> bool:
        return kind == "movie" and media_ref.tmdb_id in self.movies

    def holds_show(self, media_ref: MediaRef) -> bool:
        return media_ref.tmdb_id in self.shows or media_ref.tvdb_id in self.shows

    def shows_of(self, year: int) -> list[object]:
        """Every show is known by its ids here."""
        return []

    def close(self) -> None:
        pass


@pytest.fixture
def follows(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a migrated acquire store on a temp file and close it afterwards."""
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield store
    finally:
        store.close()


def _follow(store: ConcreteAcquireStore, ref: MediaRef, title: str, *, kind: FollowKind = "show") -> int:
    """Store a follow of the medium and return its rowid."""
    return store.follow.add(FollowedSeries(media_ref=ref, title=title, added_at=1, kind=kind))


def _facts_service(
    tmdb: object, tvdb: object, store: ConcreteAcquireStore | None, tmp_path: Path, held: _Held | None = None
) -> ProviderSearch:
    """Build the service over the fakes, the follow lookup over the real store."""
    return ProviderSearch(
        clients=lambda: nullcontext((tmdb, tvdb)),
        indexer_db=tmp_path / "library.db",
        ownership=held or _Held(),
        cache=SearchResultCache(),
        follows=store.follow if store is not None else None,
    )


class TestFollowedAndOwned:
    """``followed`` (a standing follow holds the id) and ``owned`` (a live file holds it), by id."""

    def test_a_followed_film_is_flagged_by_its_tmdb_id(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The follow holding the TMDB id flags that result, and only that result."""
        _follow(follows, MediaRef(tmdb_id=1), "Dune", kind="movie")
        page = _facts_service(
            _Tmdb([_movie("1", "Dune", 2021, 9.0), _movie("2", "Dune Two", 2024, 8.0)], []), _Tvdb(), follows, tmp_path
        ).search(_ACTOR, "dune", "movie")

        assert {r.provider_id: r.followed for r in page.results} == {1: True, 2: False}

    def test_a_follow_of_another_account_is_not_told(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The flag says « the reader follows it »: another account's follow is not told by it, in either read."""
        _follow(follows, MediaRef(tvdb_id=255968), "Kaamelott")
        asked: list[str] = []

        def asks(actor: Actor, row: FollowedSeries) -> bool:
            """Hold no follow, and note who is asked about."""
            asked.append(actor.account_id)
            return False

        service = ProviderSearch(
            clients=lambda: nullcontext(
                (_Tmdb([], []), type("_T", (), {"get_series": lambda self, i: _Named("Kaamelott")})())
            ),
            indexer_db=None,
            cache=SearchResultCache(),
            follows=follows.follow,
            asks=asks,
        )

        assert service.by_id(_ACTOR, "tvdb", 255968, "tv").followed is False
        assert asked == [_ACTOR.account_id]

    def test_a_followed_show_is_flagged_by_its_tvdb_id(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A TVDB-keyed show follow flags the TVDB result."""
        _follow(follows, MediaRef(tvdb_id=255968), "Kaamelott")
        service = _facts_service(
            object(), type("_T", (), {"get_series": lambda self, i: _Named("Kaamelott")})(), follows, tmp_path
        )

        assert service.by_id(_ACTOR, "tvdb", 255968, "tv").followed is True
        assert service.by_id(_ACTOR, "tvdb", 1, "tv").followed is False

    def test_a_follow_is_matched_by_id_never_by_title(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A follow of another id with the very same title does not flag the result."""
        _follow(follows, MediaRef(tmdb_id=99), "Dune", kind="movie")
        page = _facts_service(_Tmdb([_movie("1", "Dune", 2021)], []), _Tvdb(), follows, tmp_path).search(
            _ACTOR, "dune", "movie"
        )

        assert page.results[0].followed is False

    def test_a_follow_found_by_a_learned_id_flags_the_result(
        self, follows: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """A show followed as ``{tvdb, tmdb}`` is flagged from its TMDB card too (P1's lookup)."""
        _follow(follows, MediaRef(tvdb_id=5, tmdb_id=202), "Kaamelott")
        page = _facts_service(_Tmdb([], [_show("202", "Kaamelott", 2005)]), _Tvdb(), follows, tmp_path).search(
            _ACTOR, "kaamelott", "tv"
        )

        assert page.results[0].followed is True

    def test_a_film_follow_does_not_flag_the_show_numbered_alike(
        self, follows: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """TMDB numbers films and shows apart: the film 7's follow is not the show 7's."""
        _follow(follows, MediaRef(tmdb_id=7), "Seven", kind="movie")
        page = _facts_service(_Tmdb([], [_show("7", "Seven Show", 2020)]), _Tvdb(), follows, tmp_path).search(
            _ACTOR, "seven", "tv"
        )

        assert page.results[0].followed is False

    def test_a_removed_follow_is_not_followed(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A follow whose last requester left (``removed_at``) no longer counts."""
        rowid = _follow(follows, MediaRef(tmdb_id=1), "Dune", kind="movie")
        follows._ensure_open().execute("UPDATE followed_series SET removed_at = 777 WHERE id = ?", (rowid,))
        page = _facts_service(_Tmdb([_movie("1", "Dune", 2021)], []), _Tvdb(), follows, tmp_path).search(
            _ACTOR, "dune", "movie"
        )

        assert page.results[0].followed is False

    def test_a_request_row_is_not_followed(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A one-off request (scope ``request``) is not a follow, though it holds the id."""
        rowid = _follow(follows, MediaRef(tmdb_id=1), "Dune", kind="movie")
        follows._ensure_open().execute("UPDATE followed_series SET scope = 'request' WHERE id = ?", (rowid,))
        page = _facts_service(_Tmdb([_movie("1", "Dune", 2021)], []), _Tvdb(), follows, tmp_path).search(
            _ACTOR, "dune", "movie"
        )

        assert page.results[0].followed is False

    def test_a_paused_follow_is_still_followed(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Pausing (``active`` off) is not removing: the follow stands."""
        rowid = _follow(follows, MediaRef(tmdb_id=1), "Dune", kind="movie")
        follows.follow.set_active(rowid, False)
        page = _facts_service(_Tmdb([_movie("1", "Dune", 2021)], []), _Tvdb(), follows, tmp_path).search(
            _ACTOR, "dune", "movie"
        )

        assert page.results[0].followed is True

    def test_a_removed_row_does_not_hide_a_standing_one(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Two rows holding the id (a legacy duplicate): one standing follow is enough."""
        conn = follows._ensure_open()
        removed = _follow(follows, MediaRef(tvdb_id=5), "Old")
        conn.execute("UPDATE followed_series SET removed_at = 777 WHERE id = ?", (removed,))
        conn.execute(
            "INSERT INTO followed_series (media_ref_json, title, active, added_at, kind) "
            "VALUES ('{\"tvdb_id\": 5, \"tmdb_id\": 1}', 'New', 1, 2, 'show')"
        )
        service = _facts_service(
            object(), type("_T", (), {"get_series": lambda self, i: _Named("New")})(), follows, tmp_path
        )

        assert service.by_id(_ACTOR, "tvdb", 5, "tv").followed is True

    def test_no_store_means_nothing_is_followed(self, tmp_path: Path) -> None:
        """Without a follow lookup the flag degrades to ``False``; the search does not fail."""
        page = _facts_service(_Tmdb([_movie("1", "Dune", 2021)], []), _Tvdb(), None, tmp_path).search(
            _ACTOR, "dune", "movie"
        )

        assert page.results[0].followed is False

    def test_owned_and_followed_are_independent(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A film can be owned and not followed, followed and not owned, both, or neither."""
        _follow(follows, MediaRef(tmdb_id=2), "Two", kind="movie")
        _follow(follows, MediaRef(tmdb_id=3), "Three", kind="movie")
        held = _Held(movies={1, 3})
        movies = [_movie(str(i), f"Dune {i}", 2020 + i, 10.0 - i) for i in range(1, 5)]
        page = _facts_service(_Tmdb(movies, []), _Tvdb(), follows, tmp_path, held).search(_ACTOR, "dune", "movie")

        facts = {r.provider_id: (r.followed, r.owned) for r in page.results}
        assert facts == {1: (False, True), 2: (True, False), 3: (True, True), 4: (False, False)}

    def test_an_owned_film_alone_carries_its_held_copy(self, tmp_path: Path) -> None:
        """Row 1012: ``owned_copy`` is read for an owned film only, never for a film the library lacks."""
        asked: list[MediaRef] = []

        def owned_copy(_reader: Actor, ref: MediaRef) -> OwnedCopy:
            asked.append(ref)
            return OwnedCopy(seed_duty="none", seed_owed_until=None, disk_readable=True, replacing=False)

        service = ProviderSearch(
            clients=lambda: nullcontext(
                (_Tmdb([_movie("1", "Dune", 2021), _movie("2", "Dune Two", 2024)], []), _Tvdb())
            ),
            indexer_db=tmp_path / "library.db",
            ownership=_Held(movies={1}),
            cache=SearchResultCache(),
            owned_copy=owned_copy,
        )

        page = service.search(_ACTOR, "dune", "movie")

        copies = {r.provider_id: r.owned_copy for r in page.results}
        assert copies[1] is not None and copies[1].seed_duty == "none"
        assert copies[2] is None
        assert [ref.tmdb_id for ref in asked] == [1]

    def test_followed_is_recomputed_on_a_cached_page(self, follows: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The ranked lot is cached, the flag is not: a follow added between two pages shows."""
        service = _facts_service(_Tmdb(_dunes(3, top=3.0), []), _Tvdb(), follows, tmp_path)
        before = service.search(_ACTOR, "dune-facts", "movie")
        _follow(follows, MediaRef(tmdb_id=0), "Dune 0", kind="movie")
        after = service.search(_ACTOR, "dune-facts", "movie")

        assert [r.followed for r in before.results] == [False, False, False]
        assert [r.followed for r in after.results if r.provider_id == 0] == [True]


class _Named:
    """A provider details object carrying only a title."""

    def __init__(self, title: str) -> None:
        self.title = title
        self.year = None
        self.overview = None
        self.images: list[object] = []


class _RefusingTvdb:
    """A TVDB client whose key is refused."""

    def __init__(self, status: int = 401) -> None:
        self.status = status
        self.calls = 0

    def search_series(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        from personalscraper.core._contracts import ApiError

        self.calls += 1
        raise ApiError(provider="tvdb", http_status=self.status, message="Unauthorized")


class TestDegradedLot:
    """A lot one provider did not contribute to says which, and why ([947])."""

    def test_tvdb_alone_refusing_its_key_is_said_on_the_page(self) -> None:
        """TMDB's shows are served, and the page names TVDB with its refused key: it was silent."""
        service = _service(_Tmdb([], [_show("7", "Dune: Prophecy", 2024, 9.0)]), _RefusingTvdb())

        page = service.search(_ACTOR, "dune-degraded", "tv")

        assert [r.title for r in page.results] == ["Dune: Prophecy"]
        assert [(d.provider, d.cause) for d in page.degraded] == [("tvdb", "key_refused")]

    def test_a_provider_that_fails_otherwise_is_said_unavailable(self) -> None:
        """An outage of TVDB alone is named as one, never as a refused key."""
        service = _service(_Tmdb([], [_show("7", "Dune: Prophecy", 2024, 9.0)]), _RefusingTvdb(status=503))

        page = service.search(_ACTOR, "dune-degraded-503", "tv")

        assert [(d.provider, d.cause) for d in page.degraded] == [("tvdb", "unavailable")]

    def test_a_whole_lot_says_nothing(self) -> None:
        """Every provider answered: nothing is degraded."""
        service = _service(_Tmdb(_dunes(1, top=1.0), []), _Tvdb())

        assert service.search(_ACTOR, "dune-whole", None).degraded == ()

    def test_a_degraded_lot_is_asked_again_and_a_whole_one_heals_it(self) -> None:
        """A lot a provider did not contribute to is never kept: the next page asks, and says what holds then."""
        tvdb = _RefusingTvdb()
        service = _service(_Tmdb([], [_show("7", "Dune: Prophecy", 2024, 9.0)]), tvdb)

        first = service.search(_ACTOR, "dune-degraded-again", "tv")
        second = service.search(_ACTOR, "dune-degraded-again", "tv")

        assert tvdb.calls == 2
        assert [(d.provider, d.cause) for d in first.degraded] == [("tvdb", "key_refused")]
        assert [(d.provider, d.cause) for d in second.degraded] == [("tvdb", "key_refused")]

    def test_the_body_names_the_provider_and_the_cause(self) -> None:
        """The wire names the provider and the cause; a whole lot carries an empty list."""
        from personalscraper.http_v1.models.acquisition_reads import SearchResults

        degraded = _service(_Tmdb([], [_show("7", "Dune: Prophecy", 2024, 9.0)]), _RefusingTvdb())
        whole = _service(_Tmdb(_dunes(1, top=1.0), []), _Tvdb())

        said = SearchResults.from_page(degraded.search(_ACTOR, "dune-body", "tv"))
        unsaid = SearchResults.from_page(whole.search(_ACTOR, "dune-body-whole", None))

        assert said.model_dump(by_alias=True)["degraded"] == [{"provider": "tvdb", "cause": "key_refused"}]
        assert unsaid.model_dump(by_alias=True)["degraded"] == []

"""The acquisition's reads on v1: the release picker, the provider search, the deck and the ranking preview.

Each route makes one service call and maps its facts to the contract's bodies; these tests hold the wire:
the bodies' shapes, the statuses and ``Problem`` codes the contract declares, the rights each operation asks
and the own-scoping of the follows' reads. The services' own rules are proved in
``tests/unit/app/acquisition``; here the provider clients are fakes (no network), and the stores are real, on
the synthetic configuration's temporary ``acquire.db``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import nullcontext
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import (
    FollowedSeries,
    FollowRequester,
    SourceOutcomeRow,
    SuggestionRow,
    WantedCandidate,
    WantedItem,
)
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.metadata._base import SearchResult
from personalscraper.api.metadata.tvdb import ProviderTitleUnreadableError
from personalscraper.app import composition
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition import search as search_module
from personalscraper.conf.models.api_config import TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core import ApiError
from personalscraper.core.identity import MediaRef
from tests._tvdb_titles import REPAIRED_OVERVIEW, UNREADABLE_ID, UNREADABLE_TITLE, scripted_tvdb_client

_PILOT = frozenset({Right.ACQUISITION_PILOT_OWN})
_PILOT_ALL = frozenset({Right.ACQUISITION_PILOT_OWN, Right.ACQUISITION_SEE_OTHERS})
_REQUEST = frozenset({Right.ACQUISITION_REQUEST})
_CONFIGURE = frozenset({Right.CONFIGURATION_WRITE})
_LIBRARY = frozenset({Right.LIBRARY_READ})


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts on a production instance: no ceiling from the environment.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


@pytest.fixture
def acquire(test_config: Config) -> Iterator[ConcreteAcquireStore]:
    """Open the ``acquire.db`` the services read, to seed it.

    Args:
        test_config: The synthetic configuration.

    Yields:
        The store.
    """
    store = build_acquire_store(test_config.acquire)
    try:
        yield store
    finally:
        store.close()


def _candidate(
    rank: int, title: str, *, season: int | None = None, episode: int | None = None, freeleech: bool | None = None
) -> WantedCandidate:
    """Build one ranked candidate.

    Args:
        rank: Its rank.
        title: Its release title.
        season: The season it numbers.
        episode: The episode it numbers.
        freeleech: What its tracker said of it: free, counted, or ``None`` when it did not say.

    Returns:
        The candidate.
    """
    return WantedCandidate(
        rank=rank,
        provider="c411",
        title=title,
        info_hash=f"hash{rank}",
        size_bytes=3 * 2**29 * rank,
        seeders=50 - rank,
        resolution="1080p" if rank == 1 else None,
        source="WEB" if rank == 1 else None,
        language="MULTI" if rank == 1 else None,
        score=100 - rank,
        season=season,
        episode=episode,
        searched_at=400,
        freeleech=freeleech,
    )


def _seed_episode_candidates(
    store: ConcreteAcquireStore, ref: MediaRef, *, title: str = "Silo", asked_by: str | None = None
) -> int:
    """Store a follow with one open episode row and two candidates for it.

    Args:
        store: The store.
        ref: The followed medium.
        title: The follow's title.
        asked_by: The account whose ask it is, or ``None`` for a follow with no requester (the owner's).

    Returns:
        The wanted row's id.
    """
    follow = store.follow.add(FollowedSeries(media_ref=ref, title=title, added_at=100))
    if asked_by is not None:
        store.requesters.upsert(
            FollowRequester(followed_id=follow, account_id=asked_by, via="follow", floor=None, paused=False, since=200)
        )
    wanted = store.wanted.add(
        WantedItem(
            media_ref=ref, kind="episode", status="available", enqueued_at=300, followed_id=follow, season=2, episode=5
        )
    )
    store.candidates.replace(
        wanted,
        [
            _candidate(1, "Silo.S02E05.1080p", season=2, episode=5),
            _candidate(2, "Silo.S02E05.720p", season=2, episode=5),
        ],
    )
    return wanted


class TestReadReleases:
    """``GET /acquisition/releases``."""

    def test_an_item_is_read_by_its_key_season_and_episode(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """The candidates come best first, each with its handle, its sizes in gigabytes, and its numbering."""
        wanted = _seed_episode_candidates(acquire, MediaRef(tvdb_id=81189), asked_by="account-1")

        response = v1_client(rights=_PILOT).get(
            "/acquisition/releases", params={"followedId": "tvdb:81189", "season": 2, "episode": 5}
        )

        assert response.status_code == 200
        first, second = response.json()
        assert first["id"].startswith(f"{wanted}:")
        assert {key: first[key] for key in first if key != "id"} == {
            "name": "Silo.S02E05.1080p",
            "resolution": "1080p",
            "source": "WEB",
            "language": "MULTI",
            "seeders": 49,
            "sizeGigabytes": 1.5,
            "score": 99,
            # The tracker that offers it: a criterion of the score the picker shows, and the account a grab
            # spends. It was held on the candidate and served nowhere (journeys of 2026-12-25).
            "tracker": "c411",
            # What the tracker said of it: never said here, so null, which is not « counted ».
            "freeleech": None,
            # What the ratio pays for it: its tracker stated no share, so the cost is unknown, never free.
            "ratioCost": {"sizeBytes": 3 * 2**29, "downloadFactor": None, "costBytes": None},
            "season": 2,
            "episode": 5,
            # An episode is told by its number: only a film's name owes a year.
            "yearUnsaid": False,
            # Cost decided nothing here: the setting is off by default.
            "firstForCost": None,
        }
        assert (second["name"], second["resolution"], second["source"], second["language"]) == (
            "Silo.S02E05.720p",
            "",
            "",
            "",
        )
        assert first["id"] != second["id"]

    def test_a_release_says_whether_its_tracker_states_it_freeleech(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """Free, counted, or null when the tracker did not say: the picker reads the fact, it guesses none."""
        ref = MediaRef(tmdb_id=603)
        follow = acquire.follow.add(FollowedSeries(media_ref=ref, title="Heat", added_at=100, kind="movie"))
        acquire.requesters.upsert(
            FollowRequester(
                followed_id=follow, account_id="account-1", via="follow", floor=None, paused=False, since=200
            )
        )
        wanted = acquire.wanted.add(
            WantedItem(media_ref=ref, kind="movie", status="available", enqueued_at=300, followed_id=follow)
        )
        acquire.candidates.replace(
            wanted,
            [
                _candidate(1, "Heat.1995.free", freeleech=True),
                _candidate(2, "Heat.1995.counted", freeleech=False),
                _candidate(3, "Heat.1995.unsaid"),
            ],
        )

        response = v1_client(rights=_PILOT).get("/acquisition/releases", params={"followedId": "tmdb:603"})

        assert response.status_code == 200
        assert [one["freeleech"] for one in response.json()] == [True, False, None]

    def test_a_release_says_why_cost_put_it_first(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """The stored reason is served with its release, and null with the others."""
        wanted = _seed_episode_candidates(acquire, MediaRef(tvdb_id=81189), asked_by="account-1")
        acquire.candidates.replace(
            wanted,
            [
                replace(_candidate(1, "Silo.S02E05.free", season=2, episode=5), first_for_cost="freeleech"),
                _candidate(2, "Silo.S02E05.other", season=2, episode=5),
            ],
        )

        response = v1_client(rights=_PILOT).get(
            "/acquisition/releases", params={"followedId": "tvdb:81189", "season": 2, "episode": 5}
        )

        assert [one["firstForCost"] for one in response.json()] == ["freeleech", None]

    def test_a_whole_season_and_a_film_carry_a_null_episode_and_season(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """A film numbers no season and no episode: both are ``null`` on the wire, never absent."""
        follow = acquire.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=603), title="Matrix", added_at=1))
        acquire.requesters.upsert(
            FollowRequester(followed_id=follow, account_id="account-1", via="follow", floor=None, paused=False, since=2)
        )
        wanted = acquire.wanted.add(
            WantedItem(
                media_ref=MediaRef(tmdb_id=603), kind="movie", status="available", enqueued_at=3, followed_id=follow
            )
        )
        acquire.candidates.replace(wanted, [_candidate(1, "The.Matrix.1999.1080p")])

        (release,) = v1_client(rights=_PILOT).get("/acquisition/releases", params={"followedId": "tmdb:603"}).json()

        assert (release["season"], release["episode"]) == (None, None)

    def test_without_a_key_every_item_the_reader_may_see_is_offered(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """No ``followedId``: what the quality profile counts against."""
        _seed_episode_candidates(acquire, MediaRef(tvdb_id=81189), asked_by="account-1")
        _seed_episode_candidates(acquire, MediaRef(tvdb_id=70000), title="Other", asked_by="account-1")

        body = v1_client(rights=_PILOT).get("/acquisition/releases").json()

        assert [release["name"] for release in body] == ["Silo.S02E05.1080p", "Silo.S02E05.720p"] * 2

    def test_a_follow_the_reader_did_not_ask_for_answers_an_empty_list(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """Own-scoped: someone else's follow is filtered out on a 200, never refused."""
        _seed_episode_candidates(acquire, MediaRef(tvdb_id=81189))

        response = v1_client(rights=_PILOT).get(
            "/acquisition/releases", params={"followedId": "tvdb:81189", "season": 2, "episode": 5}
        )

        assert (response.status_code, response.json()) == (200, [])

    def test_see_others_reads_a_follow_the_reader_did_not_ask_for(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """``acquisition.see.others`` lifts the filter."""
        _seed_episode_candidates(acquire, MediaRef(tvdb_id=81189))

        response = v1_client(rights=_PILOT_ALL).get(
            "/acquisition/releases", params={"followedId": "tvdb:81189", "season": 2, "episode": 5}
        )

        assert len(response.json()) == 2

    def test_a_key_no_follow_holds_answers_an_empty_list(self, v1_client: Callable[..., TestClient]) -> None:
        """An unknown medium has no releases."""
        response = v1_client(rights=_PILOT).get("/acquisition/releases", params={"followedId": "tvdb:1"})

        assert (response.status_code, response.json()) == (200, [])

    @pytest.mark.parametrize(
        ("params", "field"),
        [
            ({"followedId": "81189"}, "followedId"),
            ({"followedId": "title:Silo"}, "followedId"),
            ({"followedId": "tvdb:81189", "episode": 5}, "episode"),
            ({"followedId": "tvdb:81189", "season": 0}, "season"),
            ({"followedId": "tvdb:81189", "season": 1, "episode": -1}, "episode"),
        ],
    )
    def test_a_malformed_question_is_request_invalid_naming_its_field(
        self, v1_client: Callable[..., TestClient], params: dict[str, object], field: str
    ) -> None:
        """A key that is not a key, an episode with no season, a season below 1: 400 naming the field."""
        response = v1_client(rights=_PILOT).get("/acquisition/releases", params=params)

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert any(named.endswith(field) for named in response.json()["params"]["fields"])

    def test_the_door_asks_a_pilot_right_and_a_session(self, v1_client: Callable[..., TestClient]) -> None:
        """No session: 401; a right other than pilot own or any: 403 naming both."""
        assert v1_client(role=None).get("/acquisition/releases").status_code == 401
        refused = v1_client(rights=_LIBRARY).get("/acquisition/releases")

        assert refused.status_code == 403
        assert refused.json()["code"] == "right.missing"
        assert refused.json()["params"]["rights"] == ["acquisition.pilot.any", "acquisition.pilot.own"]


class _Tmdb:
    """A TMDB fake: one search page, and details by id."""

    def __init__(
        self,
        movies: list[SearchResult] | None = None,
        shows: list[SearchResult] | None = None,
        *,
        fail: Exception | None = None,
    ) -> None:
        self.movies = movies or []
        self.shows = shows or []
        self.fail = fail
        self.asked: list[tuple[str, object]] = []

    def search_movie(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        self.asked.append(("search_movie", query))
        if self.fail is not None:
            raise self.fail
        return self.movies

    def search_tv(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        self.asked.append(("search_tv", query))
        return self.shows

    def get_movie(self, provider_id: int) -> object:
        self.asked.append(("get_movie", provider_id))
        if self.fail is not None:
            raise self.fail
        if provider_id != 603:
            raise ApiError(provider="tmdb", http_status=404, message="not found")
        return _Details("The Matrix")

    def get_tv(self, provider_id: int) -> object:
        self.asked.append(("get_tv", provider_id))
        raise ApiError(provider="tmdb", http_status=404, message="not found")

    def find_ids_by_imdb(self, imdb_id: str) -> dict[str, int]:
        self.asked.append(("find_ids_by_imdb", imdb_id))
        return {"movie": 603} if imdb_id == "tt0133093" else {}


class _Tvdb:
    """A TVDB fake that finds nothing."""

    def search_series(self, query: str, year: object = None, **_kw: object) -> list[SearchResult]:
        return []


class _Details:
    """A provider's details of one medium."""

    provider = "tmdb"
    provider_id = "603"
    original_language = None

    def __init__(self, title: str) -> None:
        self.title = title
        self.year = 1999
        self.overview = "Neo."
        self.images: list[object] = []


@pytest.fixture
def tmdb(monkeypatch: pytest.MonkeyPatch) -> _Tmdb:
    """Serve the search from fake clients, a fresh result cache each test.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The TMDB fake, to configure and to read the calls off.
    """
    fake = _Tmdb(
        movies=[
            SearchResult(
                provider="tmdb",
                provider_id="603",
                title="The Matrix",
                year=1999,
                media_type="movie",
                popularity=50.0,
                poster_url="https://img/matrix.jpg",
                overview="Neo.",
            )
        ],
        shows=[
            SearchResult(
                provider="tmdb", provider_id="95396", title="Severance", year=2022, media_type="tv", popularity=40.0
            )
        ],
    )
    monkeypatch.setattr(search_module, "scoped_provider_clients", lambda providers: nullcontext((fake, _Tvdb())))
    search_module.SEARCH_CACHE.clear()
    yield fake
    search_module.SEARCH_CACHE.clear()


def _films(count: int) -> list[SearchResult]:
    """Films a search for « dune » finds, the most popular first.

    Args:
        count: How many.

    Returns:
        The films, titled ``Dune 0`` … ``Dune <count - 1>``.
    """
    return [
        SearchResult(
            provider="tmdb",
            provider_id=str(1000 + n),
            title=f"Dune {n}",
            year=2000 + n,
            media_type="movie",
            popularity=100.0 - n,
        )
        for n in range(count)
    ]


class TestSearchProviders:
    """``GET /acquisition/search``."""

    def test_a_search_answers_the_page_and_its_total(self, v1_client: Callable[..., TestClient], tmdb: _Tmdb) -> None:
        """Each result carries the contract's fields: ``show`` for a television title, its ids, owned and followed."""
        response = v1_client(rights=_REQUEST).get("/acquisition/search", params={"query": "matrix"})

        assert response.status_code == 200
        body = response.json()
        assert (body["total"], body["shown"]) == (2, 2)
        assert body["results"][0] == {
            "title": "The Matrix",
            "year": 1999,
            "kind": "movie",
            "overview": "Neo.",
            "owned": False,
            "followed": False,
            "ids": {"tmdb": 603},
            "poster": "https://img/matrix.jpg",
        }
        assert [(r["kind"], r["ids"]) for r in body["results"]] == [("movie", {"tmdb": 603}), ("show", {"tmdb": 95396})]
        assert body["results"][1]["poster"] is None
        assert body["results"][1]["overview"] == ""

    def test_a_followed_title_is_flagged(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, acquire: ConcreteAcquireStore
    ) -> None:
        """The reader's own, by id; the owner's too where nobody is written as its requester (from before them)."""
        follow = acquire.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=603), title="Matrix", added_at=1, kind="movie")
        )
        flags = {"The Matrix": True, "Severance": False}

        def told(reader: TestClient) -> dict[str, bool]:
            results = reader.get("/acquisition/search", params={"query": "matrix"}).json()["results"]
            return {one["title"]: one["followed"] for one in results}

        owner, reader = v1_client(role="admin", server_access="owner"), v1_client(rights=_REQUEST)
        assert (told(owner), told(reader)) == (flags, {**flags, "The Matrix": False})

        acquire.requesters.upsert(FollowRequester(follow, "account-2", "follow", None, False, 2))
        assert (told(owner), told(reader)) == ({**flags, "The Matrix": False}, flags)

    def test_a_title_another_follows_is_offered_to_who_reads_that_follow(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, acquire: ConcreteAcquireStore
    ) -> None:
        """Not flagged as the reader's (operator, 2026-12-30): the follow it reads names who does, and it may join."""
        acquire.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=603), title="Matrix", added_at=1, kind="movie"))
        reader = v1_client(rights=_REQUEST | {Right.ACQUISITION_SEE_OTHERS, Right.ACQUISITION_FOLLOW})

        results = reader.get("/acquisition/search", params={"query": "matrix"}).json()["results"]
        [follow] = reader.get("/acquisition/followed").json()

        assert {r["title"]: r["followed"] for r in results} == {"The Matrix": False, "Severance": False}
        assert follow["ids"] == {"tmdb": 603}
        assert follow["requesters"] and "account-1" not in {one["id"] for one in follow["requesters"]}

    def test_another_accounts_follow_is_not_told(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, acquire: ConcreteAcquireStore
    ) -> None:
        """An account that reads its own follows only may still add the title: its neighbour's follow is not named."""
        acquire.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=603), title="Matrix", added_at=1, kind="movie"))

        results = v1_client(rights=_REQUEST).get("/acquisition/search", params={"query": "matrix"}).json()["results"]

        assert {r["title"]: r["followed"] for r in results} == {"The Matrix": False, "Severance": False}

    def test_a_page_holds_twenty_results_and_the_total_says_how_many_there_are(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb
    ) -> None:
        """With no ``limit`` asked the first twenty are served, and ``total`` names how many there are."""
        tmdb.movies = [
            SearchResult(
                provider="tmdb",
                provider_id=str(1000 + n),
                title=f"Dune {n}",
                year=2000 + n,
                media_type="movie",
                popularity=100.0 - n,
            )
            for n in range(25)
        ]
        tmdb.shows = []

        body = v1_client(rights=_REQUEST).get("/acquisition/search", params={"query": "dune"}).json()

        assert (body["shown"], body["total"], len(body["results"])) == (20, 25, 20)

    def test_the_second_page_of_a_search_is_reached_by_offset(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb
    ) -> None:
        """K3-G14: ``offset`` reaches what the first page left, under the same total."""
        tmdb.movies = _films(25)
        tmdb.shows = []
        client = v1_client(rights=_REQUEST)

        first = client.get("/acquisition/search", params={"query": "dune"}).json()
        second = client.get("/acquisition/search", params={"query": "dune", "offset": 20}).json()

        assert (second["shown"], second["total"], len(second["results"])) == (5, 25, 5)
        assert not {r["title"] for r in first["results"]} & {r["title"] for r in second["results"]}

    def test_a_limit_bounds_the_page(self, v1_client: Callable[..., TestClient], tmdb: _Tmdb) -> None:
        """K3-G14: ``limit`` sets how many results the page carries, from the offset on."""
        tmdb.movies = _films(25)
        tmdb.shows = []
        client = v1_client(rights=_REQUEST)

        whole = client.get("/acquisition/search", params={"query": "dune", "limit": 100}).json()
        page = client.get("/acquisition/search", params={"query": "dune", "limit": 3, "offset": 3}).json()

        assert (whole["shown"], whole["total"]) == (25, 25)
        assert (page["shown"], page["results"]) == (3, whole["results"][3:6])

    @pytest.mark.parametrize(("name", "value"), [("limit", 0), ("limit", 101), ("offset", -1)])
    def test_a_page_out_of_bounds_is_request_invalid_naming_it(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, name: str, value: int
    ) -> None:
        """K3-G14: a page the contract's bounds refuse is 400 ``request.invalid``, and no provider is asked."""
        response = v1_client(rights=_REQUEST).get("/acquisition/search", params={"query": "dune", name: value})

        assert (response.status_code, response.json()["code"]) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == [f"query.{name}"]
        assert tmdb.asked == []

    def test_a_follow_store_that_cannot_be_read_fails_the_search_never_says_not_followed(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``followed=false`` on a followed title is a false fact: the answer is the 500 problem, no results."""

        def locked(self: object, lookups: object) -> list[list[FollowedSeries]]:
            raise RuntimeError("acquire.db is locked")

        monkeypatch.setattr(composition._PerCallFollowLookup, "find_all_by_refs", locked)

        response = v1_client(rights=_REQUEST).get("/acquisition/search", params={"query": "matrix"})

        assert response.status_code == 500
        assert response.json()["code"] == "internal"
        assert "results" not in response.json()

    def test_a_kind_restricts_the_search(self, v1_client: Callable[..., TestClient], tmdb: _Tmdb) -> None:
        """``show`` asks the television chain only; ``movie`` the film chain only."""
        shows = v1_client(rights=_REQUEST).get("/acquisition/search", params={"query": "x", "kind": "show"}).json()

        assert [r["kind"] for r in shows["results"]] == ["show"]
        assert ("search_movie", "x") not in tmdb.asked

    def test_a_kind_that_is_neither_is_request_invalid_naming_it(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb
    ) -> None:
        """Only films and shows can be asked for."""
        response = v1_client(rights=_REQUEST).get("/acquisition/search", params={"query": "x", "kind": "tv"})

        assert response.status_code == 400
        assert response.json()["params"] == {"fields": ["kind"]}
        assert tmdb.asked == []

    @pytest.mark.parametrize("params", [{}, {"query": ""}, {"query": "   "}])
    def test_nothing_typed_is_no_result_and_asks_no_provider(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, params: dict[str, str]
    ) -> None:
        """The add screen asks on opening, before a letter: an empty page on a 200, nothing asked."""
        response = v1_client(rights=_REQUEST).get("/acquisition/search", params=params)

        assert (response.status_code, response.json()) == (200, {"total": 0, "shown": 0, "results": [], "degraded": []})
        assert tmdb.asked == []

    def test_a_provider_that_cannot_answer_is_unavailable_not_an_empty_page(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb
    ) -> None:
        """The film chain failing: 503 ``provider.unavailable`` naming it."""
        tmdb.fail = ApiError(provider="tmdb", http_status=503, message="down")

        response = v1_client(rights=_REQUEST).get("/acquisition/search", params={"query": "matrix"})

        assert response.status_code == 503
        assert response.json()["code"] == "provider.unavailable"
        assert response.json()["params"] == {"provider": "tmdb"}

    def test_the_door_asks_a_session_and_the_request_right(self, v1_client: Callable[..., TestClient]) -> None:
        """No session: 401; without ``acquisition.request``: 403."""
        assert v1_client(role=None).get("/acquisition/search", params={"query": "x"}).status_code == 401
        refused = v1_client(rights=_LIBRARY).get("/acquisition/search", params={"query": "x"})

        assert refused.status_code == 403
        assert refused.json()["params"] == {"rights": ["acquisition.request"]}


class TestSearchProviderById:
    """``GET /acquisition/search/by-id``."""

    def test_an_identifier_a_source_knows_answers_that_medium(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb
    ) -> None:
        """One result, its ids the key its sheet is addressed by."""
        response = v1_client(rights=_REQUEST).get("/acquisition/search/by-id", params={"provider": "tmdb", "id": "603"})

        assert response.status_code == 200
        body = response.json()
        assert (body["total"], body["shown"]) == (1, 1)
        assert (body["results"][0]["title"], body["results"][0]["kind"], body["results"][0]["ids"]) == (
            "The Matrix",
            "movie",
            {"tmdb": 603},
        )

    def test_an_identifier_no_source_knows_answers_no_result(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb
    ) -> None:
        """« Or no result »: a 200 with an empty page, never a 404 the contract does not declare."""
        response = v1_client(rights=_REQUEST).get("/acquisition/search/by-id", params={"provider": "tmdb", "id": "999"})

        assert (response.status_code, response.json()) == (200, {"total": 0, "shown": 0, "results": [], "degraded": []})

    def test_an_imdb_identifier_is_resolved_at_tmdb_not_handed_to_it(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb
    ) -> None:
        """TMDB is asked what the IMDb id numbers, then for that TMDB id: never ``get_movie('tt…')``."""
        body = (
            v1_client(rights=_REQUEST)
            .get("/acquisition/search/by-id", params={"provider": "imdb", "id": "tt0133093"})
            .json()
        )

        assert [r["title"] for r in body["results"]] == ["The Matrix"]
        assert tmdb.asked[0] == ("find_ids_by_imdb", "tt0133093")
        assert ("get_movie", "tt0133093") not in tmdb.asked

    def test_a_title_served_corrupted_answers_200_with_the_title_as_served(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A search result is shown, never filed: TVDB is asked in the ``AS_SERVED`` mode, never answered as down.

        A real ``TVDBClient`` over a scripted transport serves the show's title corrupted with no clean
        translation (the strict getters refuse it); the overview, an overview, comes repaired by segment.

        # mutant: the ``AS_SERVED`` mode dropped around the call of ``_fetch`` (503 ``provider.unavailable``).
        """
        tvdb = scripted_tvdb_client()
        monkeypatch.setattr(search_module, "scoped_provider_clients", lambda providers: nullcontext((tmdb, tvdb)))

        response = v1_client(rights=_REQUEST).get(
            "/acquisition/search/by-id", params={"provider": "tvdb", "id": str(UNREADABLE_ID)}
        )

        assert response.status_code == 200
        (result,) = response.json()["results"]
        assert (result["title"], result["kind"], result["overview"]) == (UNREADABLE_TITLE, "show", REPAIRED_OVERVIEW)
        with pytest.raises(ProviderTitleUnreadableError):
            tvdb.get_tv(UNREADABLE_ID)

    def test_a_provider_failure_is_unavailable_not_no_result(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb
    ) -> None:
        """A source that cannot answer is not a source that does not know."""
        tmdb.fail = ApiError(provider="tmdb", http_status=500, message="boom")

        response = v1_client(rights=_REQUEST).get("/acquisition/search/by-id", params={"provider": "tmdb", "id": "603"})

        assert response.status_code == 503
        assert response.json()["code"] == "provider.unavailable"

    @pytest.mark.parametrize(
        ("params", "field"),
        [
            ({"provider": "tmdb", "id": "tt0133093"}, "id"),
            ({"provider": "imdb", "id": "603"}, "id"),
            ({"provider": "tvdb", "id": "abc"}, "id"),
            ({"provider": "trakt", "id": "603"}, "provider"),
        ],
    )
    def test_an_identifier_out_of_its_sources_format_is_request_invalid(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, params: dict[str, str], field: str
    ) -> None:
        """Digits for TMDB and TVDB, « tt » and digits for IMDb; a source the contract does not list: 400."""
        response = v1_client(rights=_REQUEST).get("/acquisition/search/by-id", params=params)

        assert response.status_code == 400
        assert any(named.endswith(field) for named in response.json()["params"]["fields"])
        assert tmdb.asked == []

    def test_the_door_asks_a_session_and_the_request_right(self, v1_client: Callable[..., TestClient]) -> None:
        """No session: 401; without ``acquisition.request``: 403 naming it."""
        params = {"provider": "tmdb", "id": "603"}
        assert v1_client(role=None).get("/acquisition/search/by-id", params=params).status_code == 401
        refused = v1_client(rights=_LIBRARY).get("/acquisition/search/by-id", params=params)

        assert refused.status_code == 403
        assert refused.json()["code"] == "right.missing"
        assert refused.json()["params"] == {"rights": ["acquisition.request"]}

    def test_a_follow_store_that_cannot_be_read_fails_the_lookup(
        self, v1_client: Callable[..., TestClient], tmdb: _Tmdb, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The same pass flags a lookup: a locked store is a 500 problem, never ``followed=false``."""

        def locked(self: object, lookups: object) -> list[list[FollowedSeries]]:
            raise RuntimeError("acquire.db is locked")

        monkeypatch.setattr(composition._PerCallFollowLookup, "find_all_by_refs", locked)

        response = v1_client(rights=_REQUEST).get("/acquisition/search/by-id", params={"provider": "tmdb", "id": "603"})

        assert (response.status_code, response.json()["code"]) == (500, "internal")

    def test_the_question_needs_its_two_parameters(self, v1_client: Callable[..., TestClient]) -> None:
        """Neither the source nor the identifier may be left out."""
        client = v1_client(rights=_REQUEST)

        assert client.get("/acquisition/search/by-id", params={"provider": "tmdb"}).status_code == 400
        assert client.get("/acquisition/search/by-id", params={"id": "603"}).status_code == 400


def _deck(store: ConcreteAcquireStore, count: int) -> None:
    """Fill the deck with ``count`` titles, ``Title 1`` … , each a TMDB show.

    Args:
        store: The store.
        count: How many.
    """
    store.suggestions.replace_deck(
        [
            SuggestionRow(
                provider="tmdb",
                provider_id=str(n),
                kind="show" if n % 2 else "movie",
                title=f"Title {n}",
                year=2020 + n if n != 2 else None,
                rating=7.5 if n != 3 else None,
                poster="https://img/p.jpg" if n == 1 else None,
                reason="similar_to_owned",
                seed_key="tmdb:603",
                refreshed_at=1_800_000_000,
            )
            for n in range(1, count + 1)
        ]
    )


class TestReadSuggestions:
    """``GET /acquisition/suggestions``."""

    def test_every_page_says_the_source_that_fed_the_deck(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """Row 924: the deck's source on each page, ``null`` over an empty deck."""
        client = v1_client(rights=_REQUEST)
        assert client.get("/acquisition/suggestions").json()["source"] is None
        _deck(acquire, 25)

        first = client.get("/acquisition/suggestions").json()
        second = client.get("/acquisition/suggestions", params={"cursor": first["nextCursor"]}).json()

        assert (first["source"], second["source"]) == ("tmdb", "tmdb")

    def test_serving_a_page_makes_no_provider_call(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Rows 941, 942: titles and posters are read at refresh time and stored; a page read asks no provider."""
        calls: list[str] = []
        guarded = (
            "personalscraper.api.metadata.tmdb.TMDBClient.get_title_card",
            "personalscraper.api.metadata.tmdb.TMDBClient.get_recommendations",
            "personalscraper.api.metadata.tmdb.TMDBClient.get_external_ids",
            "personalscraper.api.metadata.trakt.TraktClient.get_recommendations",
            "requests.Session.send",
        )
        for path in guarded:

            def _refuse(*_args: object, _path: str = path, **_kwargs: object) -> object:
                calls.append(_path)
                raise AssertionError(f"a page read called {_path}")

            monkeypatch.setattr(path, _refuse)
        _deck(acquire, 25)
        client = v1_client(rights=_REQUEST)

        first = client.get("/acquisition/suggestions")
        second = client.get("/acquisition/suggestions", params={"cursor": first.json()["nextCursor"]})

        assert (first.status_code, second.status_code) == (200, 200)
        assert calls == []

    def test_a_card_carries_the_contracts_fields(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """A show of the deck: its handle, its year, the reason's code and values, its ids, no full-screen poster."""
        _deck(acquire, 3)

        cards = v1_client(rights=_REQUEST).get("/acquisition/suggestions").json()["suggestions"]

        assert cards[0] == {
            "id": "show:tmdb:1",
            "title": "Title 1",
            "year": 2021,
            "kind": "show",
            "rating": 7.5,
            "why": {"code": "similar_to_owned", "titles": [], "count": None, "season": None, "airsOn": None},
            "ids": {"tmdb": 1},
            "poster": "https://img/p.jpg",
            "posterHighDefinition": None,
            "standing": None,
        }

    def test_a_year_and_a_rating_the_deck_lacks_are_null(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """K3-G7 types ``year`` as an integer or ``null``; an unknown ``rating`` is ``null``, never ``0`` (row 940)."""
        _deck(acquire, 3)

        cards = v1_client(rights=_REQUEST).get("/acquisition/suggestions").json()["suggestions"]

        assert (cards[1]["year"], cards[2]["rating"]) == (None, None)

    def test_the_first_page_carries_the_totals_by_kind_and_a_later_one_none(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """Row 939: what there is to discover, by kind, counted over the deck, not over the page."""
        _deck(acquire, 25)
        client = v1_client(rights=_REQUEST)

        first = client.get("/acquisition/suggestions").json()
        second = client.get("/acquisition/suggestions", params={"cursor": first["nextCursor"]}).json()

        assert first["totals"] == {"movies": 12, "shows": 13, "plex": 0, "seasons": 0}
        assert "totals" not in second
        # The scheduler of the test's configuration is off: nothing rebuilds the deck by itself, and it is told.
        assert first["refresh"] == {"cron": None}
        assert "refresh" not in second

    def test_the_next_cursor_continues_the_deck_to_its_end(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """K3-G13: each page carries the ``nextCursor`` the next one is asked with; the last carries ``null``."""
        _deck(acquire, 25)
        client = v1_client(rights=_REQUEST)

        first = client.get("/acquisition/suggestions").json()
        second = client.get("/acquisition/suggestions", params={"cursor": first["nextCursor"]}).json()

        assert [c["title"] for c in first["suggestions"]] == [f"Title {n}" for n in range(1, 21)]
        assert [c["title"] for c in second["suggestions"]] == [f"Title {n}" for n in range(21, 26)]
        assert second["nextCursor"] is None

    def test_two_cards_bearing_one_title_do_not_restart_the_deck(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """K3-G13: a page ending on the second card of a title continues past THAT card, not the first."""
        titles = [f"Title {n}" for n in range(1, 23)]
        titles[4] = titles[19] = "Dune"
        acquire.suggestions.replace_deck(
            [
                SuggestionRow(
                    provider="tmdb",
                    provider_id=str(n),
                    kind="movie" if n % 2 else "show",
                    title=title,
                    year=2021,
                    rating=7.0,
                    poster=None,
                    reason="similar_to_owned",
                    seed_key="tmdb:603",
                    refreshed_at=1_800_000_000,
                )
                for n, title in enumerate(titles, start=1)
            ]
        )
        client = v1_client(rights=_REQUEST)

        first = client.get("/acquisition/suggestions").json()
        second = client.get("/acquisition/suggestions", params={"cursor": first["nextCursor"]}).json()

        assert first["suggestions"][-1]["title"] == "Dune"
        assert [(c["title"], c["kind"]) for c in second["suggestions"]] == [("Title 21", "movie"), ("Title 22", "show")]

    def test_the_cursor_past_the_last_card_answers_an_empty_page_that_ends_the_deck(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """K3-G13: a deck that ends on a full page gives one cursor more, which reads no card and no cursor."""
        _deck(acquire, 20)
        client = v1_client(rights=_REQUEST)

        first = client.get("/acquisition/suggestions").json()
        past = client.get("/acquisition/suggestions", params={"cursor": first["nextCursor"]})

        assert first["nextCursor"] is not None
        assert (past.status_code, past.json()) == (200, {"suggestions": [], "nextCursor": None, "source": "tmdb"})

    def test_a_deck_with_no_source_to_be_refilled_from_says_so_and_why(
        self,
        v1_client: Callable[..., TestClient],
        acquire: ConcreteAcquireStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """D25: no provider lists under ``RecommendationProvider``; the first page names what the recommender lacks.

        Trakt's id is in the environment and Trakt is not listed: « not configured ». The OMDb key is there too
        and OMDb is never named: it answers no recommendation (dev audit r874). The text is the interface's:
        only codes come out. A page that continues the deck says nothing of it.
        """
        monkeypatch.setenv("OMDB_API_KEY", "present")
        monkeypatch.setenv("TRAKT_CLIENT_ID", "present")
        monkeypatch.setenv("TMDB_API_KEY", "present")
        _deck(acquire, 25)
        client = v1_client(rights=_REQUEST)

        first = client.get("/acquisition/suggestions").json()
        second = client.get("/acquisition/suggestions", params={"cursor": first["nextCursor"]}).json()

        assert first["unavailable"] == {
            "reason": "no_source",
            "sources": [
                {"provider": "trakt", "secret": "TRAKT_CLIENT_ID", "cause": "not_configured"},
                {"provider": "tmdb", "secret": "TMDB_API_KEY", "cause": "not_configured"},
            ],
        }
        assert "unavailable" not in second
        assert "present" not in str(first)

    def test_an_empty_deck_with_nothing_held_nor_followed_says_so(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``no_seed``, with no source named: what lacks is a title to resemble."""
        monkeypatch.setattr(
            "personalscraper.app.acquisition.recommendation_sources.recommendation_sources_missing", lambda config: ()
        )
        monkeypatch.setattr("personalscraper.app.acquisition.held_titles.held_titles", lambda index: [])

        body = v1_client(rights=_REQUEST).get("/acquisition/suggestions").json()

        assert body["unavailable"] == {"reason": "no_seed", "sources": []}

    def test_a_well_formed_cursor_the_server_never_issued_is_request_invalid(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """K3-G13: the form is not enough: bare card numbers and an issued cursor moved to another card are refused."""
        _deck(acquire, 25)
        client = v1_client(rights=_REQUEST)
        issued = client.get("/acquisition/suggestions").json()["nextCursor"]

        for forged in ("7", "999999999", f"1{issued}"):
            response = client.get("/acquisition/suggestions", params={"cursor": forged})

            assert (response.status_code, response.json().get("code")) == (400, "request.invalid"), forged
            assert response.json()["params"]["fields"] == ["cursor"]

    @pytest.mark.parametrize("cursor", ["Dune", "-1", "1.5"])
    def test_a_cursor_the_deck_never_gave_is_request_invalid_naming_it(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore, cursor: str
    ) -> None:
        """K3-G13: a cursor is the server's own; anything else is refused, never guessed."""
        _deck(acquire, 3)

        response = v1_client(rights=_REQUEST).get("/acquisition/suggestions", params={"cursor": cursor})

        assert (response.status_code, response.json()["code"]) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["cursor"]

    def test_a_followed_title_is_left_out(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """The deck is minus what the reader follows, the owner's follow of before requesters among them.

        Another's stays, to be followed too (operator, 2026-12-30), whether or not the reader reads that follow.
        """
        _deck(acquire, 3)
        acquire.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=1), title="Title 1", added_at=1, kind="show"))

        def titles(reader: TestClient) -> list[str]:
            return [one["title"] for one in reader.get("/acquisition/suggestions").json()["suggestions"]]

        assert titles(v1_client(role="admin", server_access="owner")) == ["Title 2", "Title 3"]
        reader = v1_client(rights=_REQUEST | {Right.ACQUISITION_SEE_OTHERS})
        assert titles(reader) == ["Title 1", "Title 2", "Title 3"]

    def test_the_door_asks_a_session_and_the_request_right(self, v1_client: Callable[..., TestClient]) -> None:
        """No session: 401; without ``acquisition.request``: 403."""
        assert v1_client(role=None).get("/acquisition/suggestions").status_code == 401
        assert v1_client(rights=_LIBRARY).get("/acquisition/suggestions").status_code == 403


def _ranking(**overrides: object) -> dict[str, object]:
    """Build a ranking body the way the interface asks for a preview.

    Args:
        **overrides: Keys to replace.

    Returns:
        The body.
    """
    body: dict[str, object] = {
        "criteria": [
            {"field": "resolution", "weight": 3, "values": {"2160p": 20, "1080p": 10}},
            {"field": "seeders", "weight": 1, "thresholds": [{"at": 10, "score": 5}], "prefer": "higher"},
        ],
        "minSeeders": 10,
        "bonuses": {"freeleech": 10, "silverleech": 5},
    }
    body.update(overrides)
    return body


class TestReadRecommendationSources:
    """``GET /acquisition/recommendation-sources``: each source's last refresh outcome (row 916)."""

    @pytest.fixture
    def trakt_listed(self, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
        """Trakt listed under ``RecommendationProvider`` and keyed: the source the refresh asks.

        Args:
            test_config: The synthetic configuration.
            monkeypatch: Pytest's monkeypatch fixture.
        """
        monkeypatch.setenv("TRAKT_CLIENT_ID", "present")
        monkeypatch.setattr(test_config.providers, "RecommendationProvider", {"trakt": 1})

    @pytest.mark.usefixtures("trakt_listed")
    @pytest.mark.parametrize(
        "rights", [_REQUEST, frozenset({Right.SYSTEM_VIEW}), frozenset({Right.CONFIGURATION_VIEW})]
    )
    def test_a_refused_refresh_is_served_refused_with_its_status_and_hour(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore, rights: frozenset[Right]
    ) -> None:
        """The discover, system and settings screens' readers each read it; the key's value never leaves."""
        acquire.suggestions.record_outcomes([SourceOutcomeRow("trakt", "refused", 403, 1_800_000_000)])

        response = v1_client(rights=rights).get("/acquisition/recommendation-sources")

        assert (response.status_code, response.json()) == (
            200,
            [{"provider": "trakt", "outcome": "refused", "httpStatus": 403, "at": 1_800_000_000}],
        )
        assert "present" not in response.text

    @pytest.mark.usefixtures("trakt_listed")
    def test_a_source_no_refresh_asked_is_never_asked(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """No row stored: the source is served, never asked, with no hour."""
        response = v1_client(rights=_REQUEST).get("/acquisition/recommendation-sources")

        assert response.json() == [{"provider": "trakt", "outcome": "never_asked", "httpStatus": None, "at": None}]

    def test_a_source_no_longer_listed_is_not_served_whatever_was_stored(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A stale refusal of a provider taken off the list says nothing: the deck's ``no_source`` says what lacks."""
        monkeypatch.setenv("TRAKT_CLIENT_ID", "present")
        acquire.suggestions.record_outcomes([SourceOutcomeRow("trakt", "refused", 403, 1_800_000_000)])

        response = v1_client(rights=_REQUEST).get("/acquisition/recommendation-sources")

        assert (response.status_code, response.json()) == (200, [])

    def test_a_reader_without_any_of_the_three_rights_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """The perimeter asks one of the three screens' rights."""
        response = v1_client(rights=_LIBRARY).get("/acquisition/recommendation-sources")

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")


class TestPreviewRanking:
    """``POST /acquisition/ranking/preview``."""

    def test_every_sample_is_scored_and_the_ones_under_the_floor_sink_last(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Twelve samples, none dropped; an excluded one is flagged and after every kept one."""
        response = v1_client(rights=_CONFIGURE).post("/acquisition/ranking/preview", json=_ranking())

        assert response.status_code == 200
        body = response.json()
        assert len(body["ranked"]) == 12
        flags = [row["excluded"] for row in body["ranked"]]
        assert flags == sorted(flags)
        assert any(flags)
        assert body["knownTrackers"] == sorted(test_config.tracker.providers)
        assert {row["trackerRatioState"] for row in body["ranked"]} == {None}

    def test_a_criterion_naming_the_ratio_state_scores_the_standing_of_the_trackers_economy(
        self, v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``trackerRatioState`` is ``tracker_ratio_state`` in the engine; the standing is the resolver's."""
        monkeypatch.setattr(
            composition,
            "ratio_standing_of",
            lambda open_store, economies: lambda tracker: "under_floor" if tracker == "draupnirr" else None,
        )
        # The samples stand for the enabled trackers.
        for name in ("c411", "draupnirr"):
            test_config.tracker.providers[name] = TrackerProviderConfig(enabled=True)
        ranking = _ranking(
            criteria=[{"field": "trackerRatioState", "weight": 1, "values": {"under_floor": -1000}}], minSeeders=0
        )

        rows = v1_client(rights=_CONFIGURE).post("/acquisition/ranking/preview", json=ranking).json()["ranked"]

        by_tracker = {row["provider"]: (row["trackerRatioState"], row["score"]) for row in rows if not row["freeleech"]}
        assert by_tracker["draupnirr"] == ("under_floor", -1000)
        assert by_tracker["c411"] == (None, 0)

    @pytest.mark.parametrize("field", ["size", "sizeBytes"])
    def test_the_size_gives_no_point(self, v1_client: Callable[..., TestClient], field: str) -> None:
        """An older ``ranking.json5`` still holds the criterion, ``"1GB"`` for ``at``: previewed, it scores nothing."""
        ranking = _ranking(
            criteria=[{"field": field, "weight": 1, "thresholds": [{"at": "1GB", "score": 4}], "prefer": "higher"}],
            minSeeders=0,
        )

        response = v1_client(rights=_CONFIGURE).post("/acquisition/ranking/preview", json=ranking)

        assert response.status_code == 200
        assert {row["score"] for row in response.json()["ranked"] if not row["freeleech"]} == {0}

    def test_a_size_threshold_that_is_no_size_is_request_invalid(self, v1_client: Callable[..., TestClient]) -> None:
        """A string that does not read as a size is the caller's error: 400, not a 500."""
        ranking = _ranking(
            criteria=[{"field": "seeders", "weight": 1, "thresholds": [{"at": "a lot", "score": 1}]}], minSeeders=0
        )

        response = v1_client(rights=_CONFIGURE).post("/acquisition/ranking/preview", json=ranking)

        assert response.status_code == 400

    def test_a_malformed_ranking_is_request_invalid(self, v1_client: Callable[..., TestClient]) -> None:
        """A body missing a required property, or carrying an unknown one: 400."""
        client = v1_client(rights=_CONFIGURE)

        assert client.post("/acquisition/ranking/preview", json={"criteria": []}).status_code == 400
        assert client.post("/acquisition/ranking/preview", json=_ranking(unknown=1)).status_code == 400

    def test_the_door_asks_a_session_and_the_configuration_right(self, v1_client: Callable[..., TestClient]) -> None:
        """No session: 401; ``acquisition.request`` alone does not configure: 403."""
        assert v1_client(role=None).post("/acquisition/ranking/preview", json=_ranking()).status_code == 401
        refused = v1_client(rights=_REQUEST).post("/acquisition/ranking/preview", json=_ranking())

        assert refused.status_code == 403
        assert refused.json()["params"] == {"rights": ["configuration.write"]}


class TestReadSuggestionsOfOneKind:
    """``?kind=`` reads films or shows alone, page after page."""

    def test_the_films_alone_are_served_over_every_page(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """The deck's 25 films of 50 titles: two pages of films, and no show among them."""
        _deck(acquire, 50)
        client = v1_client(rights=_REQUEST)

        first = client.get("/acquisition/suggestions", params={"kind": "movie"}).json()
        second = client.get("/acquisition/suggestions", params={"kind": "movie", "cursor": first["nextCursor"]}).json()

        cards = first["suggestions"] + second["suggestions"]
        assert (len(cards), {card["kind"] for card in cards}, second["nextCursor"]) == (25, {"movie"}, None)
        assert first["totals"] == {"movies": 25, "shows": 25, "plex": 0, "seasons": 0}

    def test_a_kind_that_is_none_is_a_bad_request(self, v1_client: Callable[..., TestClient]) -> None:
        """Only ``movie`` and ``show`` are kinds."""
        answer = v1_client(rights=_REQUEST).get("/acquisition/suggestions", params={"kind": "anime"})

        assert answer.status_code == 400


class TestShowOtherSuggestions:
    """``POST /acquisition/suggestions/others``."""

    def test_the_cards_shown_go_behind(
        self, v1_client: Callable[..., TestClient], acquire: ConcreteAcquireStore
    ) -> None:
        """The next first page opens on titles not shown."""
        _deck(acquire, 50)
        client = v1_client(rights=_REQUEST)
        shown = [card["id"] for card in client.get("/acquisition/suggestions").json()["suggestions"]]

        answer = client.post("/acquisition/suggestions/others", json={"shown": shown})
        after = [card["id"] for card in client.get("/acquisition/suggestions").json()["suggestions"]]

        assert (answer.status_code, answer.json()) == (200, {"restarted": False})
        assert set(after).isdisjoint(shown) and len(after) == len(shown)

"""The exploration routes: what is held, followed and missing, who is served what, and a silent provider."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._tmdb_catalogue import CatalogueTitle, Credit
from personalscraper.api.metadata._tmdb_explore import CompanyPage, CompanyRecord, PersonRecord
from personalscraper.app import composition
from personalscraper.app.accounts.rights import Right
from personalscraper.conf.models.config import Config
from tests.unit.app.library.world import FixtureIndex

_ASKS = frozenset({Right.LIBRARY_READ, Right.ACQUISITION_REQUEST})
_READS = frozenset({Right.LIBRARY_READ})


def _title(tmdb_id: int, released: str | None, media_type: MediaType = MediaType.MOVIE) -> CatalogueTitle:
    """One title of the provider."""
    return CatalogueTitle(tmdb_id, media_type, f"Invented {tmdb_id}", "", released, None, 1.0)


#: Held, missing, upcoming, undated, and one held under its name alone.
_FILMS = (
    _title(1, "2001-01-01"),
    _title(2, "2010-01-01"),
    _title(3, "2099-01-01"),
    _title(4, None),
    _title(5, "2005-01-01"),
)


class _Posed:
    """A provider that answers one person and one studio, or nothing once it is silent."""

    def __init__(self) -> None:
        """Start answering."""
        self.silent: int | None = None
        self.calls: list[str] = []

    def get(self, _name: str) -> _Posed:
        """The client."""
        return self

    def close(self) -> None:
        """Hold nothing to close."""

    def _answered(self, call: str) -> None:
        """Record a call, or fail it."""
        if self.silent is not None:
            raise ApiError(provider="tmdb", http_status=self.silent, message="no")
        self.calls.append(call)

    def person_record(self, person_id: int) -> PersonRecord:
        """One actor in five films."""
        self._answered(f"person:{person_id}")
        credits = tuple(Credit(one, ("A part",), "main") for one in _FILMS)
        return PersonRecord("Ann Invented", None, None, None, "Acting", {"acting": credits})

    def saga_films(self, saga_id: int) -> tuple[CatalogueTitle, ...]:
        """One saga, in the provider's own order."""
        self._answered(f"saga:{saga_id}")
        return _FILMS

    def company_record(self, of: str, company_id: int) -> CompanyRecord:
        """One studio."""
        self._answered(f"company:{company_id}")
        return CompanyRecord("Invented Studio", None, "FR", "", None, "")

    def company_page(self, of: str, company_id: int, media_type: MediaType, **asked: Any) -> CompanyPage:
        """One page: the films, or no show."""
        self._answered(f"page:{media_type}:{asked.get('page', 1)}")
        if media_type == MediaType.TV:
            return CompanyPage((), 0, 0)
        return CompanyPage((_FILMS[1], _FILMS[4], _FILMS[0]), 1, 3)


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch, test_config: Config) -> _Posed:
    """Pose the provider, and a library holding films 1 and one named as film 5 with no TMDB id."""
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    posed = _Posed()
    monkeypatch.setattr(composition, "_build_library_registry", lambda *_a, **_k: posed)
    assert test_config.indexer.db_path is not None
    test_config.indexer.db_path.parent.mkdir(parents=True, exist_ok=True)
    index = FixtureIndex(test_config.indexer.db_path)
    index.movie_file(index.item("Held", tmdb="1", year=2001), "films/Held (2001)")
    index.movie_file(index.item("Invented 5", imdb="tt5", year=2005), "films/Invented 5 (2005)")
    # A full scan ran to its end: a title absent from the index is then known to be absent.
    index.conn.execute(
        "INSERT INTO scan_run (mode, status, started_at, finished_at, generation, stats_json)"
        " VALUES ('full', 'ok', 1, 2, 1, '{\"disks_unfinished\": []}')"
    )
    index.conn.close()
    return posed


def _body(client: TestClient, path: str, **params: object) -> dict[str, Any]:
    """Read one page."""
    answer = client.get(path, params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()  # type: ignore[no-any-return]


def test_a_person_s_titles_say_where_each_stands(v1_client: Callable[..., TestClient], provider: _Posed) -> None:
    """Newest first, upcoming and undated apart, a doubt said, and one call to the provider for the page."""
    client = v1_client(rights=_ASKS)
    head = _body(client, "/people/7")
    assert (head["name"], head["defaultJob"], head["jobs"]) == (
        "Ann Invented",
        "acting",
        [{"job": "acting", "movies": 5, "shows": 0}],
    )
    page = _body(client, "/people/7/titles")
    assert [(one["tmdbId"], one["state"]) for one in page["items"]] == [
        (2, "none"),
        (5, "unknown"),
        (1, "held"),
    ]
    assert page["sections"] == {"released": 3, "upcoming": 1, "undated": 1, "self": 0, "minor": 0}
    assert page["tally"] == {"held": 1, "followed": 0, "missing": 1}
    assert _body(client, "/people/7/titles", section="undated")["items"][0]["tmdbId"] == 4
    assert "keptFrom" not in page
    assert provider.calls == ["person:7"]


def test_a_followed_title_says_so(v1_client: Callable[..., TestClient], provider: _Posed) -> None:
    """A film asked for reads as followed by who asked."""
    client = v1_client(rights=_ASKS)
    asked = client.post(
        "/acquisition/followed", json={"kind": "movie", "provider": "tmdb", "providerId": 2, "title": "Invented 2"}
    )
    assert asked.status_code in (200, 201), asked.text
    items = _body(client, "/people/7/titles")["items"]
    assert [one["followed"] for one in items] == [True, False, False]


def test_a_reader_of_the_library_is_served_what_it_holds(
    v1_client: Callable[..., TestClient], provider: _Posed
) -> None:
    """No missing title, and no count of one."""
    client = v1_client(rights=_READS)
    assert _body(client, "/people/7")["jobs"] == [{"job": "acting", "movies": 1, "shows": 0}]
    page = _body(client, "/people/7/titles")
    assert ([one["tmdbId"] for one in page["items"]], page["total"]) == ([1], 1)
    assert "tally" not in page
    studio = _body(client, "/studios/3")
    assert "movies" not in studio and "shows" not in studio
    titles = _body(client, "/studios/3/titles")
    assert ([one["tmdbId"] for one in titles["items"]], titles["total"], titles["complete"]) == ([1], 1, True)


def test_a_studio_says_its_total_and_its_titles(v1_client: Callable[..., TestClient], provider: _Posed) -> None:
    """The header counts every title; a page is one call."""
    client = v1_client(rights=_ASKS)
    head = _body(client, "/studios/3")
    assert (head["name"], head["movies"], head["shows"], head["parent"]) == ("Invented Studio", 3, 0, None)
    page = _body(client, "/studios/3/titles")
    assert ([one["tmdbId"] for one in page["items"]], page["total"], page["all"]) == ([2, 5, 1], 3, False)
    assert _body(client, "/studios/3/titles", of="network")["items"] == []


def test_a_saga_says_where_each_of_its_films_stands(v1_client: Callable[..., TestClient], provider: _Posed) -> None:
    """Every film in one call, newest first and the undated last; a silent provider serves the kept list, dated."""
    client = v1_client(rights=_ASKS)
    page = _body(client, "/sagas/9/titles")
    assert [(one["tmdbId"], one["state"], one["upcoming"]) for one in page["items"]] == [
        (3, "none", True),
        (2, "none", False),
        (5, "unknown", False),
        (1, "held", False),
        (4, "none", False),
    ]
    assert (page["possessionUnknown"], "keptFrom" in page) == (False, False)
    assert provider.calls == ["saga:9"]


def test_a_saga_is_the_asking_accounts_alone(v1_client: Callable[..., TestClient], provider: _Posed) -> None:
    """It lists what the library lacks."""
    assert v1_client(rights=_READS).get("/sagas/9/titles").status_code == 403
    assert provider.calls == []


def test_a_silent_provider_serves_the_kept_list_with_its_date(
    v1_client: Callable[..., TestClient], provider: _Posed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without one it is a refusal; the list read before a restart is served with its date."""
    client = v1_client(rights=_ASKS)
    _body(client, "/people/7/titles")
    provider.silent = 500
    restarted = v1_client(role="household")
    kept = _body(restarted, "/people/7/titles")
    assert "keptFrom" in kept and kept["total"] == 3
    refused = restarted.get("/people/8")
    assert (refused.status_code, refused.json()["code"]) == (503, "provider.unavailable")
    provider.silent = 404
    unknown = restarted.get("/studios/9")
    assert (unknown.status_code, unknown.json()["code"]) == (404, "media.not_found")


def test_no_session_reads_nothing(v1_client: Callable[..., TestClient], provider: _Posed) -> None:
    """The pages are an account's."""
    assert v1_client(role=None).get("/people/7").status_code == 401

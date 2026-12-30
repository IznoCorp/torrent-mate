"""The media routes' optional ``kind``: a film and a show can share one provider number (row 533, D14).

``/media/tmdb/53565`` names a film AND a TV show, so the five ``/media/{provider}/{providerId}``
operations take ``?kind=movie|show``. These tests hold the wire: the kind reaches the one service call
each route makes, an absent kind reaches it as ``None`` (today's behaviour), and a value that is no kind
is a ``request.invalid`` before any service is asked. What each service does with the kind is proved
in ``tests/unit/app/library`` and ``tests/unit/app/trackers``.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import date

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.app.library.facts import MediaSheetFacts, MediaStatus
from personalscraper.app.library.identity import Provider
from personalscraper.app.library.reads import LibraryReads, SeasonsFacts
from personalscraper.app.library.rescrape import LibraryRescrape, RescrapeAccepted
from personalscraper.app.library.sheets import LocalPoster, MediaSheets
from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedSheet
from personalscraper.app.trackers.service import DownloadService
from personalscraper.core.identity import MediaRef

_FILM = MediaSheetFacts(
    title="Willie",
    kind="movie",
    year=1960,
    rating=None,
    genres=(),
    runtime=None,
    overview=None,
    directors=(),
    creators=(),
    cast=(),
    cast_portraits={},
    trailer_key=None,
    trailer_name=None,
    trailer_language=None,
    ids={"tmdb": 53565},
    status=MediaStatus.RELEASED,
    owned=False,
    episodes=None,
    seasons=None,
    tmdb_television_id=None,
    poster_url=None,
    local_poster=False,
    poster_high_definition_url=None,
    hero_url=None,
    metadata_refreshed_at=date(2026, 10, 1),
)

_READ = frozenset({Right.LIBRARY_READ})
_RESCRAPE = frozenset({Right.LIBRARY_RESCRAPE})
_TRACKERS = frozenset({Right.TRACKERS_VIEW})


@pytest.fixture
def kinds(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, MediaRef, str | None]]:
    """Answer the five services' calls with fixed facts, recording each call's kind.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The ``(method, ref, kind)`` of every call, in order.
    """
    calls: list[tuple[str, MediaRef, str | None]] = []

    def read_sheet(
        self: MediaSheets, actor: object, ref: MediaRef, kind: str | None = None, *, ahead: bool = False
    ) -> MediaSheetFacts:
        """Record, answer the film."""
        calls.append(("read_sheet", ref, kind))
        return _FILM

    def read_local_poster(self: MediaSheets, actor: object, ref: MediaRef, kind: str | None = None) -> LocalPoster:
        """Record, answer a PNG."""
        calls.append(("read_local_poster", ref, kind))
        return LocalPoster(content=b"\x89PNG\r\n\x1a\nposter", media_type="image/png")

    def read_seasons(self: LibraryReads, actor: object, ref: MediaRef, kind: str | None = None) -> SeasonsFacts:
        """Record, answer no season."""
        calls.append(("read_seasons", ref, kind))
        return SeasonsFacts(seasons=(), owned={}, aired={}, tally=None, held_aired={}, missing={})

    def request_rescrape(
        self: LibraryRescrape, actor: object, ref: MediaRef, kind: str | None = None
    ) -> RescrapeAccepted:
        """Record, accept."""
        calls.append(("request_rescrape", ref, kind))
        return RescrapeAccepted(provider=Provider.TMDB, provider_id="53565", queued=True, run_uid="run-1")

    def read_media_cross_seed(
        self: DownloadService, actor: object, ref: MediaRef, kind: str | None = None
    ) -> MediaCrossSeedSheet:
        """Record, answer no origin."""
        calls.append(("read_media_cross_seed", ref, kind))
        return MediaCrossSeedSheet(())

    monkeypatch.setattr(MediaSheets, "read_sheet", read_sheet)
    monkeypatch.setattr(MediaSheets, "read_local_poster", read_local_poster)
    monkeypatch.setattr(LibraryReads, "read_seasons", read_seasons)
    monkeypatch.setattr(LibraryRescrape, "request_rescrape", request_rescrape)
    monkeypatch.setattr(DownloadService, "read_media_cross_seed", read_media_cross_seed)
    return calls


#: Each operation: its method, its path under ``/media/tmdb/53565``, the rights it asks, the service call it makes.
_OPERATIONS = [
    pytest.param("GET", "", _READ, "read_sheet", id="readMediaSheet"),
    pytest.param("GET", "/poster", _READ, "read_local_poster", id="readMediaPoster"),
    pytest.param("GET", "/seasons", _READ, "read_seasons", id="readMediaSeasons"),
    pytest.param("GET", "/cross-seed", _TRACKERS, "read_media_cross_seed", id="readMediaCrossSeed"),
    pytest.param("POST", "/rescrape", _RESCRAPE, "request_rescrape", id="rescrapeMedia"),
]


@pytest.mark.parametrize(("method", "suffix", "rights", "service"), _OPERATIONS)
@pytest.mark.parametrize("kind", ["movie", "show"])
def test_the_kind_reaches_the_service(
    v1_client: Callable[..., TestClient],
    kinds: list[tuple[str, MediaRef, str | None]],
    method: str,
    suffix: str,
    rights: frozenset[Right],
    service: str,
    kind: str,
) -> None:
    """``?kind=`` is handed to the one service call the route makes, with the identity the path names."""
    response = v1_client(rights=rights).request(method, f"/media/tmdb/53565{suffix}", params={"kind": kind})

    assert response.status_code in (200, 202)
    assert kinds == [(service, MediaRef(tmdb_id=53565), kind)]


@pytest.mark.parametrize(("method", "suffix", "rights", "service"), _OPERATIONS)
def test_no_kind_reaches_the_service_as_none(
    v1_client: Callable[..., TestClient],
    kinds: list[tuple[str, MediaRef, str | None]],
    method: str,
    suffix: str,
    rights: frozenset[Right],
    service: str,
) -> None:
    """An address that carries no kind keeps today's behaviour: the service is told none."""
    response = v1_client(rights=rights).request(method, f"/media/tmdb/53565{suffix}")

    assert response.status_code in (200, 202)
    assert kinds == [(service, MediaRef(tmdb_id=53565), None)]


@pytest.mark.parametrize(("method", "suffix", "rights", "service"), _OPERATIONS)
@pytest.mark.parametrize("kind", ["episode", "film", ""])
def test_a_value_that_is_no_kind_is_a_bad_request(
    v1_client: Callable[..., TestClient],
    kinds: list[tuple[str, MediaRef, str | None]],
    method: str,
    suffix: str,
    rights: frozenset[Right],
    service: str,
    kind: str,
) -> None:
    """Only ``movie`` and ``show`` are kinds: anything else is ``request.invalid`` on ``query.kind``, nothing asked."""
    response = v1_client(rights=rights).request(method, f"/media/tmdb/53565{suffix}", params={"kind": kind})

    assert response.status_code == 400
    assert response.json()["code"] == "request.invalid"
    assert response.json()["params"] == {"fields": ["query.kind"]}
    assert kinds == []


@pytest.mark.parametrize("kind", ["movie", "show"])
def test_the_sheet_names_the_kind_in_its_folder_poster_address(
    v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """A film and a show can share a number: the poster address the sheet hands out carries the sheet's own kind."""
    local = dataclasses.replace(_FILM, kind=kind, local_poster=True)  # type: ignore[arg-type]
    monkeypatch.setattr(MediaSheets, "read_sheet", lambda self, actor, ref, kind=None, *, ahead=False: local)

    body = v1_client(rights=_READ).get("/media/tmdb/53565", params={"kind": kind}).json()

    assert body["poster"] == f"/api/v1/media/tmdb/53565/poster?kind={kind}"

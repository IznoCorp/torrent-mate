"""Tests for the digitalcore tracker client — api/tracker/digitalcore.py.

digitalcore does not speak Torznab: it answers a plain JSON array on ``GET /api/v1/torrents``,
so its client is a small one of its own over the shared ``HttpTransport`` (retry, circuit,
rate limit and auth stay the transport's). These tests pin what the client owns: the request
each search sends (the key in a HEADER, never in a URL), the mapping of one row onto a
``TrackerResult``, the RELATIVE download path, the auth classification and the activation gate.

Every fact comes from the recorded captures of ``docs/reference/_samples/digitalcore/``
(2026-10-04): no live call is ever made. The 401 body is the capture's own, replayed through a
real ``HttpTransport`` so the status handling is the transport's, not a mock's.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
import requests

from personalscraper.api._activation import (
    PROVIDER_CREDS,
    PROVIDER_OPTIONAL_SECRETS,
    resolve_active,
    resolve_optional_secret,
)
from personalscraper.api._contracts import ApiError, MediaType, ProviderName
from personalscraper.api.tracker._contracts import (
    AccountStatsReadable,
    CategoryListable,
    FreeleechAware,
    TorrentDetailsProvider,
    TorrentSearchable,
)
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker._fetch import resolve_source
from personalscraper.api.tracker._registry import KIND_API, TrackerRegistry, failure_kind
from personalscraper.api.tracker.digitalcore import (
    DIGITALCORE_BASE_URL,
    DIGITALCORE_CATEGORIES,
    DIGITALCORE_DOWNLOAD_PATH,
    DIGITALCORE_SEARCH_PATH,
    DigitalCoreClient,
    _read_answer,
)
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.core.circuit import CircuitState
from personalscraper.core.event_bus import EventBus

_SAMPLES = Path(__file__).resolve().parents[2] / "docs" / "reference" / "_samples" / "digitalcore"

#: The movie capture's first row, as ``search-movie.json`` records it.
_FIRST_MOVIE_ID = 2579440
_FIRST_MOVIE_NAME = "Inception.2010.1080p.AMZN.WEB-DL.DDP5.1.H.264.DUAL-alfaHD"

#: A planted key: it must appear in a header and nowhere else.
_PLANTED_KEY = "PLANTEDDIGITALCOREKEY"


def _read(name: str) -> str:
    """Return the raw text of one capture."""
    return (_SAMPLES / name).read_text(encoding="utf-8")


def _load(name: str) -> list[dict[str, Any]]:
    """Load one JSON capture (what ``HttpTransport`` hands the client for ``response_format='json'``)."""
    return cast("list[dict[str, Any]]", json.loads(_read(name)))


def _client() -> DigitalCoreClient:
    """Build a DigitalCoreClient over a mocked HttpTransport."""
    return DigitalCoreClient(MagicMock())


def _client_returning(doc: Any) -> DigitalCoreClient:
    """Build a client whose mocked transport answers *doc* to every call."""
    client = _client()
    client._transport.get.return_value = doc  # type: ignore[attr-defined]
    return client


def _row(**overrides: Any) -> dict[str, Any]:
    """Return the captured first movie row, with *overrides* applied (a mutation helper for the edge cases)."""
    row = dict(_load("search-movie.json")[0])
    row.update(overrides)
    return row


def _real_client(key: str = _PLANTED_KEY) -> DigitalCoreClient:
    """Build a client over a REAL transport (nothing is sent: tests replace its session's ``request``)."""
    return DigitalCoreClient.from_env(
        env={"DIGITALCORE_API_KEY": key},
        event_bus=EventBus(),
        required=["DIGITALCORE_API_KEY"],
        provider_cfg=MagicMock(),
    )


class TestDigitalCoreConstants:
    """The endpoint and the category table are the whole of the tracker's configuration."""

    def test_identity_and_endpoint(self) -> None:
        """Digitalcore is served by digitalcore.club on /api/v1/torrents, under its own provider name."""
        assert DIGITALCORE_BASE_URL == "https://digitalcore.club"
        assert DIGITALCORE_SEARCH_PATH == "/api/v1/torrents"
        assert DIGITALCORE_DOWNLOAD_PATH == "/api/v1/torrents/download/{id}"
        assert DigitalCoreClient.provider_name == ProviderName.DIGITALCORE.value == "digitalcore"

    def test_every_media_type_is_mapped(self) -> None:
        """No kind is left without a class: each ``MediaType`` member has its category ids."""
        assert set(DIGITALCORE_CATEGORIES) == set(MediaType)

    def test_films_and_series_ids(self) -> None:
        """The FAQ's ids: 1-7 and 38 for films, 8-15 for series (no anime nor documentary class)."""
        assert DIGITALCORE_CATEGORIES[MediaType.MOVIE] == (1, 2, 3, 4, 5, 6, 7, 38)
        assert DIGITALCORE_CATEGORIES[MediaType.TV] == (8, 9, 10, 11, 12, 13, 14, 15)

    def test_the_capture_rows_fall_inside_the_table(self) -> None:
        """Every captured row's category is one the table searches: the capture and the table agree."""
        movies = {r["category"] for r in _load("search-movie.json")}
        series = {r["category"] for r in _load("search-tv.json")}

        assert movies <= set(DIGITALCORE_CATEGORIES[MediaType.MOVIE])
        assert series <= set(DIGITALCORE_CATEGORIES[MediaType.TV])


class TestDigitalCorePolicy:
    """``policy()`` builds the defensive JSON transport that carries the key in a header."""

    def test_policy_targets_digitalcore_over_json(self) -> None:
        """Provider name, base URL and JSON response format."""
        policy = DigitalCoreClient.policy("k")

        assert policy.provider_name == "digitalcore"
        assert policy.base_url == "https://digitalcore.club"
        assert policy.response_format == "json"

    def test_policy_sends_the_key_as_a_header_never_a_query_param(self) -> None:
        """The capture authenticated with the ``X-API-KEY`` header: the key stays out of every URL."""
        policy = DigitalCoreClient.policy("secret")
        session = requests.Session()

        assert isinstance(policy.auth, ApiKeyAuth)
        policy.auth.apply(session)

        assert policy.auth.auth_params() == {}
        assert session.headers["X-API-KEY"] == "secret"

    def test_policy_is_defensive(self) -> None:
        """15 s timeout, 3 attempts, 5-fail/300 s circuit, 0.5 rps: the rate is unpublished."""
        policy = DigitalCoreClient.policy("k")

        assert policy.timeout_seconds == 15
        assert policy.retry.max_attempts == 3
        assert policy.circuit.failure_threshold == 5
        assert policy.circuit.cooldown_seconds == 300.0
        assert policy.rate_limit.requests_per_second == 0.5

    def test_from_env_builds_a_client_without_network(self) -> None:
        """``from_env`` builds a ready client from DIGITALCORE_API_KEY, sent as a header."""
        client = _real_client("secret")

        assert isinstance(client, DigitalCoreClient)
        assert client._open_transport._session.headers["X-API-KEY"] == "secret"


class TestDigitalCoreRequests:
    """The request each search sends: path, query, one ``categories[]`` per id."""

    @pytest.mark.parametrize("media_type", [MediaType.MOVIE, MediaType.TV])
    def test_search_hits_the_torrents_path_with_the_captured_query(self, media_type: MediaType) -> None:
        """One GET on /api/v1/torrents carrying the capture's constants and the kind's category ids."""
        client = _client_returning([])

        client.search("Inception", media_type)

        client._transport.get.assert_called_once_with(  # type: ignore[attr-defined]
            path="/api/v1/torrents",
            params={
                "searchText": "Inception",
                "categories[]": list(DIGITALCORE_CATEGORIES[media_type]),
                "limit": 100,
                "index": 0,
                "page": "search",
                "section": "all",
                "sort": "d",
                "order": "desc",
                "dead": "false",
            },
            reader=_read_answer,
        )

    def test_the_capture_requests_the_same_constants(self) -> None:
        """The recorded request line carries the very constants the client sends."""
        request = json.loads(_read("index.json"))["search-movie.json"]["request"]

        for fragment in ("limit=100", "index=0", "page=search", "section=all", "sort=d", "order=desc", "dead=false"):
            assert fragment in request

    def test_each_category_id_is_its_own_query_parameter(self) -> None:
        """On the wire: ``categories[]=1&categories[]=2…``, one pair per id, never one bracketed list."""
        client = _real_client()
        response = MagicMock(status_code=200, ok=True, url="https://digitalcore.club/api/v1/torrents")
        response.text = "[]"
        response.json.return_value = []
        response.headers = {"content-type": "application/json"}
        client._open_transport._session.request = MagicMock(return_value=response)  # type: ignore[method-assign]

        client.search("Inception", MediaType.MOVIE)

        sent = client._open_transport._session.request.call_args  # type: ignore[attr-defined]
        url = requests.Request("GET", sent.args[1], params=sent.kwargs["params"]).prepare().url or ""
        assert url.count("categories%5B%5D=") == 8
        for category_id in DIGITALCORE_CATEGORIES[MediaType.MOVIE]:
            assert f"categories%5B%5D={category_id}&" in url + "&"
        assert "%5B1%2C" not in url  # the capture's single bracketed value

    def test_the_key_is_in_a_header_and_in_no_url(self) -> None:
        """A search puts the planted key in the ``X-API-KEY`` header and nowhere in the request URL."""
        client = _real_client()
        response = MagicMock(status_code=200, ok=True, url="https://digitalcore.club/api/v1/torrents")
        response.text = "[]"
        response.json.return_value = []
        response.headers = {"content-type": "application/json"}
        session = client._open_transport._session
        session.request = MagicMock(return_value=response)  # type: ignore[method-assign]

        client.search("Inception", MediaType.MOVIE)

        sent = session.request.call_args  # type: ignore[attr-defined]
        url = requests.Request("GET", sent.args[1], params=sent.kwargs["params"]).prepare().url or ""
        assert _PLANTED_KEY not in url
        assert _PLANTED_KEY not in json.dumps(sent.kwargs["params"], default=str)
        assert session.headers["X-API-KEY"] == _PLANTED_KEY

    def test_a_movie_search_appends_its_year(self) -> None:
        """The year disambiguates a film title."""
        client = _client_returning([])

        client.search("Dune", MediaType.MOVIE, year=2021)

        assert client._transport.get.call_args.kwargs["params"]["searchText"] == "Dune 2021"  # type: ignore[attr-defined]

    def test_a_tv_search_never_carries_the_year(self) -> None:
        """On a series the year is poison: release names do not carry it."""
        client = _client_returning([])

        client.search("Silo S03E05", MediaType.TV, year=2023)

        assert client._transport.get.call_args.kwargs["params"]["searchText"] == "Silo S03E05"  # type: ignore[attr-defined]

    def test_a_year_already_in_the_query_is_not_doubled(self) -> None:
        """Callers pass ``"{title} {year}"`` AND the year: it must not become ``"… 2026 2026"``."""
        client = _client_returning([])

        client.search("Wicker 2026", MediaType.MOVIE, year=2026)

        assert client._transport.get.call_args.kwargs["params"]["searchText"] == "Wicker 2026"  # type: ignore[attr-defined]

    def test_a_kind_without_ids_sends_no_category_filter(self) -> None:
        """An unmapped kind searches every category rather than inventing ids (nothing is guessed)."""
        client = _client_returning([])

        client.search("Anything", cast("MediaType", "documentary"))

        assert "categories[]" not in client._transport.get.call_args.kwargs["params"]  # type: ignore[attr-defined]

    def test_get_categories_is_static_and_makes_no_call(self) -> None:
        """No caps document exists: the two searchable groups, from the table, with no request."""
        client = _client()

        assert client.get_categories() == {
            "Movies": "1,2,3,4,5,6,7,38",
            "TV": "8,9,10,11,12,13,14,15",
        }
        client._transport.get.assert_not_called()  # type: ignore[attr-defined]


class TestDigitalCoreParsing:
    """Each row of a capture becomes a ``TrackerResult``, every field read from the row."""

    def test_movie_capture_parses_into_twenty_results(self) -> None:
        """The recorded movie search yields its 20 rows, all as digitalcore results."""
        results = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)

        assert len(results) == 20
        assert {r.provider for r in results} == {"digitalcore"}

    def test_tv_capture_parses_into_one_hundred_results(self) -> None:
        """The recorded TV search yields its 100 rows (it was cut by the limit)."""
        assert len(_client_returning(_load("search-tv.json")).search("The Office", MediaType.TV)) == 100

    def test_first_movie_row_field_mapping(self) -> None:
        """Every field of the first captured row lands where DESIGN § 3.3 says."""
        first = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)[0]

        assert first.tracker_id == str(_FIRST_MOVIE_ID)
        assert first.title == _FIRST_MOVIE_NAME
        assert int(first.size) == 11399375854
        assert first.seeders == 11
        assert first.leechers == 0
        assert first.category == "6"
        assert first.info_hash is None
        assert first.source_url == f"https://digitalcore.club/torrent/{_FIRST_MOVIE_ID}/"
        assert first.download_url == f"/api/v1/torrents/download/{_FIRST_MOVIE_ID}"
        assert first.tmdb_id is None
        assert first.is_freeleech is False
        assert first.is_silverleech is False

    def test_added_is_read_in_the_assumed_site_zone(self) -> None:
        """``added`` has no zone: it is read at +02:00 (DESIGN § 3.3) and handed back as an aware datetime."""
        first = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)[0]

        assert first.upload_date == datetime(2026, 8, 3, 16, 43, 56, tzinfo=timezone(timedelta(hours=2)))
        assert first.upload_date is not None
        assert first.upload_date.astimezone(UTC) == datetime(2026, 8, 3, 14, 43, 56, tzinfo=UTC)

    def test_quality_comes_from_the_shared_title_parser(self) -> None:
        """Resolution, source and codec are read off the release name, as every tracker's are."""
        first = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)[0]

        assert (first.resolution, first.codec) == ("1080p", "H.264")
        assert first.source == "WEB-DL"

    def test_french_audio_is_never_assumed(self) -> None:
        """No row's language is invented: it is the release name's tag, ``None`` when the name has none."""
        results = _client_returning(_load("search-tv.json")).search("The Office", MediaType.TV)

        for result in results:
            assert result.language in (
                None,
                "MULTI",
                "VOSTFR",
                "SUBFRENCH",
                "VO",
                "FRENCH",
                "TRUEFRENCH",
                "VFF",
                "VFQ",
                "VFI",
                "VOF",
            )
        plain = next(
            r
            for r in results
            if r.title == "Fan.Level.Midnight.Devoted.to.The.Office.S01E01.1080p.WEB.H264-DOCUMENTARY"
        )
        assert plain.language is None

    def test_freeleech_comes_from_frileech(self) -> None:
        """``frileech == 1`` is freeleech: 9 of the 20 movie rows and 34 of the 100 TV rows."""
        movies = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)
        series = _client_returning(_load("search-tv.json")).search("The Office", MediaType.TV)

        assert sum(r.is_freeleech for r in movies) == 9
        assert sum(r.is_freeleech for r in series) == 34
        assert not any(r.is_silverleech for r in movies + series)

    @pytest.mark.parametrize(
        ("frileech", "fact"), [(1, True), (0, False), (None, None)], ids=["free", "counted", "absent"]
    )
    def test_the_freeleech_fact_is_unknown_when_the_row_states_no_frileech(
        self, frileech: int | None, fact: bool | None
    ) -> None:
        """A row with no ``frileech`` did not say: the fact is ``None``, not « counted »."""
        row = _row()
        row.pop("frileech", None)
        if frileech is not None:
            row["frileech"] = frileech

        result = _client_returning([row]).search("Inception", MediaType.MOVIE)[0]

        assert result.freeleech is fact
        # A flag, no partial factor: counted is the whole size, absent is unknown.
        assert result.download_factor == {True: 0.0, False: 1.0, None: None}[fact]

    def test_the_info_hash_is_never_invented(self) -> None:
        """Digitalcore publishes no hash: every result has ``None`` (the grab reads it from the file)."""
        results = _client_returning(_load("search-tv.json")).search("The Office", MediaType.TV)

        assert {r.info_hash for r in results} == {None}

    @pytest.mark.parametrize("added", [None, "", "not a date", "0000-00-00 00:00:00", 12])
    def test_an_unreadable_added_is_a_missing_date(self, added: Any) -> None:
        """An unreadable ``added`` is a missing date, not a lost result."""
        result = _client_returning([_row(added=added)]).search("Inception", MediaType.MOVIE)[0]

        assert result.upload_date is None

    def test_an_empty_answer_is_an_empty_list(self) -> None:
        """``[]`` is a search that found nothing."""
        assert _client_returning([]).search("Nothing", MediaType.MOVIE) == []

    def test_a_mutated_payload_surfaces_as_drift_not_a_crash(self) -> None:
        """A renamed field raises the operational ``ApiError`` the registry logs, never a bare ``KeyError``."""
        row = _row()
        del row["name"]

        with pytest.raises(ApiError) as exc_info:
            _client_returning([row]).search("Inception", MediaType.MOVIE)

        assert exc_info.value.provider == "digitalcore"
        assert "drift" in exc_info.value.message

    def test_a_document_that_is_not_an_array_is_drift(self) -> None:
        """An answer that is not the plain JSON array of rows is drift too."""
        with pytest.raises(ApiError) as exc_info:
            _client_returning({"unexpected": []}).search("Inception", MediaType.MOVIE)

        assert "drift" in exc_info.value.message


class TestDigitalCoreRelativeDownload:
    """A header-auth client never carries an absolute download URL (DESIGN § 3.3)."""

    @pytest.mark.parametrize("name", ["search-movie.json", "search-tv.json"])
    def test_every_download_url_is_relative(self, name: str) -> None:
        """Every captured result downloads from ``/api/v1/torrents/download/<id>``, never from a host."""
        results = _client_returning(_load(name)).search("x", MediaType.MOVIE)

        assert results
        for result in results:
            assert result.download_url == f"/api/v1/torrents/download/{result.tracker_id}"
            assert result.download_url.startswith("/")
            assert "://" not in result.download_url

    def test_a_hostile_row_cannot_make_the_url_absolute(self) -> None:
        """Nothing in the response body steers the URL: even a row naming a host gets the relative path."""
        row = _row(download="https://evil.example/steal", id=7)

        result = _client_returning([row]).search("Inception", MediaType.MOVIE)[0]

        assert result.download_url == "/api/v1/torrents/download/7"

    def test_the_key_never_appears_in_a_result(self) -> None:
        """No field of any result carries a key or an ``apikey`` parameter."""
        for result in _client_returning(_load("search-tv.json")).search("x", MediaType.TV):
            assert "apikey" not in repr(result).lower()


class TestDigitalCoreAuthError:
    """A bad key answers HTTP 401 with a bare JSON string: it must be an auth failure, not an outage."""

    def test_the_capture_is_a_401(self) -> None:
        """The capture index records that answer as status 401 — the premise of this class."""
        index = json.loads(_read("index.json"))

        assert index["error-auth.json"]["status"] == 401

    def test_the_captured_401_through_a_real_transport_raises_the_auth_error(self) -> None:
        """End to end over a real ``HttpTransport``: status 401 + the captured body → ``TrackerAuthError``."""
        client = _real_client("bad")
        response = MagicMock()
        response.status_code = 401
        response.ok = False
        response.url = "https://digitalcore.club/api/v1/torrents"
        response.text = _read("error-auth.json")
        response.headers = {"content-type": "application/json; charset=utf-8"}
        client._open_transport._session.request = MagicMock(return_value=response)  # type: ignore[method-assign]

        with pytest.raises(TrackerAuthError) as exc_info:
            client.search("The Office", MediaType.TV)

        assert exc_info.value.provider == "digitalcore"
        assert exc_info.value.http_status == 401

    @pytest.mark.parametrize("status", [401, 403])
    def test_http_auth_status_is_an_auth_error(self, status: int) -> None:
        """A 401 and a 403 are both the credential's fault."""
        client = _client()
        client._transport.get.side_effect = ApiError(  # type: ignore[attr-defined]
            provider="digitalcore", http_status=status, message="Authentication Required"
        )

        with pytest.raises(TrackerAuthError):
            client.search("Inception", MediaType.MOVIE)

    @pytest.mark.parametrize("status", [429, 500])
    def test_a_quota_or_server_error_stays_generic(self, status: int) -> None:
        """A 429 or a 500 must NOT be promoted to auth — that would abandon the tracker on a transient error."""
        client = _client()
        client._transport.get.side_effect = ApiError(  # type: ignore[attr-defined]
            provider="digitalcore", http_status=status, message="Boom"
        )

        with pytest.raises(ApiError) as exc_info:
            client.search("Inception", MediaType.MOVIE)

        assert not isinstance(exc_info.value, TrackerAuthError)


def _answer(body: bytes, status: int = 200) -> requests.Response:
    """Build a real ``requests.Response`` carrying *body*, so the decoding is ``requests``' own."""
    response = requests.Response()
    response.status_code = status
    response._content = body
    response.url = f"{DIGITALCORE_BASE_URL}{DIGITALCORE_SEARCH_PATH}"
    response.headers["content-type"] = "application/json; charset=utf-8"
    return response


def _real_client_answering(body: bytes) -> tuple[DigitalCoreClient, MagicMock]:
    """Build a client over a REAL transport whose session answers *body* with a 200, and never waits.

    Returns:
        The client and the mock standing for the session's ``request``.
    """
    client = _real_client()
    transport = client._open_transport
    request = MagicMock(side_effect=lambda *args, **kwargs: _answer(body))
    transport._session.request = request  # type: ignore[method-assign]
    transport._rate_limiter.acquire = MagicMock()  # type: ignore[method-assign]
    return client, request


class TestDigitalCoreBodilessAnswer:
    """A 2xx with no body is a search that found nothing; one with an unreadable body is a typed error.

    Seen on the preprod on 2026-12-25: digitalcore answered a search with a 200 and no body, the
    transport's ``resp.json()`` raised ``JSONDecodeError`` and the tracker was booked as failing.
    """

    @pytest.mark.parametrize("body", [b"", b"  \r\n", b"\xef\xbb\xbf"])
    def test_a_200_without_a_body_is_a_search_with_no_result(self, body: bytes) -> None:
        """An empty body (or one of whitespace, or a lone byte-order mark) answers the empty list."""
        client, _ = _real_client_answering(body)

        assert client.search("Nothing At All", MediaType.MOVIE) == []

    def test_empty_answers_never_open_the_circuit(self) -> None:
        """More empty answers than the breaker's threshold leave it closed: each search is still sent."""
        client, request = _real_client_answering(b"")
        threshold = DigitalCoreClient.policy("k").circuit.failure_threshold

        for _ in range(threshold + 2):
            assert client.search("Nothing At All", MediaType.MOVIE) == []

        assert request.call_count == threshold + 2
        assert client._open_transport._circuit.state is CircuitState.CLOSED

    def test_the_registry_counts_an_empty_answer_as_answered(self) -> None:
        """Through the registry an empty answer is no failure: nothing errored, the tracker is reported up."""
        client, _ = _real_client_answering(b"")
        reported: list[tuple[str, str | None]] = []
        registry = TrackerRegistry(
            {"digitalcore": client},
            ["digitalcore"],
            RankingConfig(),
            on_outcome=lambda name, kind: reported.append((name, kind)),
        )

        outcome = registry.search_candidates("Nothing At All", MediaType.MOVIE)

        assert outcome.results == []
        assert outcome.trackers_errored == 0
        assert outcome.errors == {}
        assert reported == [("digitalcore", None)]

    def test_a_200_whose_body_is_not_json_is_a_typed_api_error(self) -> None:
        """A page of HTML under a 200 raises ``ApiError`` of the ``api`` kind, and quotes no body."""
        client, request = _real_client_answering(b"<html><body>Maintenance SECRETWORD</body></html>")

        with pytest.raises(ApiError) as exc_info:
            client.search("Inception", MediaType.MOVIE)

        error = exc_info.value
        assert not isinstance(error, TrackerAuthError)
        assert error.provider == "digitalcore"
        assert error.http_status == 200
        assert "SECRETWORD" not in error.message
        assert failure_kind(error) == KIND_API
        # An answer the tracker gave is not retried: the same body would come back.
        assert request.call_count == 1

    def test_the_captured_answer_still_parses_through_the_real_transport(self) -> None:
        """The capture's own bytes, decoded by the client's reader over a real transport: twenty results."""
        client, _ = _real_client_answering(_read("search-movie.json").encode("utf-8"))

        assert len(client.search("Inception", MediaType.MOVIE)) == 20

    def test_the_generic_transport_still_refuses_an_empty_json_body(self) -> None:
        """``HttpTransport.get`` with no reader of its own keeps raising on a body that is not JSON."""
        client, _ = _real_client_answering(b"")

        with pytest.raises(ValueError):
            client._open_transport.get(path=DIGITALCORE_SEARCH_PATH, params={})


class TestDigitalCoreCapabilities:
    """Capability composition: search and categories, nothing the tracker does not publish."""

    def test_is_torrent_searchable(self) -> None:
        """``DigitalCoreClient`` satisfies the ``TorrentSearchable`` capability."""
        assert isinstance(_client(), TorrentSearchable)

    def test_is_category_listable(self) -> None:
        """``DigitalCoreClient`` satisfies the ``CategoryListable`` capability."""
        assert isinstance(_client(), CategoryListable)

    def test_is_not_freeleech_aware(self) -> None:
        """No freeleech re-check endpoint is wired: the state is the search row's."""
        assert not isinstance(_client(), FreeleechAware)

    def test_is_not_details_provider(self) -> None:
        """A normal key is blocked from torrent detail (FAQ): no detail endpoint is wired."""
        assert not isinstance(_client(), TorrentDetailsProvider)

    def test_never_claims_account_stats(self) -> None:
        """A normal key is blocked from profile data (T-1 = A): the ratio stays UNKNOWN, never computed."""
        assert not isinstance(_client(), AccountStatsReadable)


class TestDigitalCoreActivation:
    """Activation gating: the API key gates, and only it; the passkey is optional and non-gating."""

    def test_api_key_is_the_gating_credential(self) -> None:
        """``PROVIDER_CREDS`` requires exactly DIGITALCORE_API_KEY."""
        assert PROVIDER_CREDS["digitalcore"] == ["DIGITALCORE_API_KEY"]
        assert DigitalCoreClient.REQUIRED_CREDS == ["DIGITALCORE_API_KEY"]

    def test_the_passkey_is_optional_and_non_gating(self) -> None:
        """The announce passkey authenticates nothing here: it lives in the optional secrets."""
        assert PROVIDER_OPTIONAL_SECRETS["digitalcore"] == ["DIGITALCORE_PASSKEY"]
        assert "DIGITALCORE_PASSKEY" not in PROVIDER_CREDS["digitalcore"]
        assert resolve_optional_secret("digitalcore", env={}) == {"DIGITALCORE_PASSKEY": None}

    def test_key_present_activates_the_tracker(self) -> None:
        """With its key and ``enabled`` set, digitalcore is active (the passkey is not needed)."""
        active = resolve_active({"digitalcore": MagicMock(enabled=True)}, "tracker", env={"DIGITALCORE_API_KEY": "k"})

        assert active == ["digitalcore"]

    def test_no_key_never_activates_it(self, caplog: pytest.LogCaptureFixture) -> None:
        """Shipped inert: enabled without its key, the tracker is skipped and the reason is logged."""
        with caplog.at_level("WARNING"):
            active = resolve_active({"digitalcore": MagicMock(enabled=True)}, "tracker", env={})

        assert active == []
        assert "DIGITALCORE_API_KEY" in caplog.text

    def test_the_passkey_alone_does_not_activate_it(self) -> None:
        """The passkey authenticates nothing: without the API key the tracker stays inactive."""
        active = resolve_active({"digitalcore": MagicMock(enabled=True)}, "tracker", env={"DIGITALCORE_PASSKEY": "p"})

        assert active == []

    def test_key_without_the_enabled_switch_does_not_activate_it(self) -> None:
        """The key alone is not enough: the operator's switch gates too."""
        active = resolve_active({"digitalcore": MagicMock(enabled=False)}, "tracker", env={"DIGITALCORE_API_KEY": "k"})

        assert active == []


def _bencode(obj: object) -> bytes:
    """Encode bytes, ints, lists and dicts as bencode (a test helper, as in ``test_tracker_fetch``)."""
    if isinstance(obj, bytes):
        return str(len(obj)).encode() + b":" + obj
    if isinstance(obj, int):
        return b"i" + str(obj).encode() + b"e"
    if isinstance(obj, list):
        return b"l" + b"".join(_bencode(x) for x in obj) + b"e"
    if isinstance(obj, dict):
        return b"d" + b"".join(_bencode(k) + _bencode(obj[k]) for k in sorted(obj)) + b"e"
    raise TypeError(f"unsupported bencode type: {type(obj)!r}")


def _torrent_bytes() -> tuple[bytes, str]:
    """Return a minimal valid ``.torrent`` and its info hash."""
    info = {b"length": 12345, b"name": b"inception.mkv", b"piece length": 16384, b"pieces": b"\x00" * 20}
    raw = _bencode({b"announce": b"https://announce.example/x", b"info": info})
    return raw, hashlib.sha1(_bencode(info)).hexdigest()  # noqa: S324 — the torrent info hash, not a secret


class TestDigitalCoreResolveSource:
    """A digitalcore result downloads through the existing path, from its RELATIVE path."""

    def test_the_result_downloads_from_the_relative_path(self) -> None:
        """``resolve_source`` hands the relative path to the digitalcore transport; no hash to cross-check."""
        raw, info_hash = _torrent_bytes()
        transport = MagicMock()
        transport.get_bytes.return_value = raw
        result = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)[0]

        source = resolve_source(result, {"digitalcore": transport})

        transport.get_bytes.assert_called_once_with(f"/api/v1/torrents/download/{_FIRST_MOVIE_ID}")
        assert source.info_hash == info_hash

    def test_a_real_transport_joins_the_path_onto_the_base_url_with_the_header_key(self) -> None:
        """Over a real transport: the request goes to the base URL, the key in the session header, none in the URL."""
        raw, _ = _torrent_bytes()
        client = _real_client()
        transport = client._open_transport
        response = MagicMock(status_code=200, ok=True)
        response.iter_content.return_value = [raw]
        transport._session.request = MagicMock(return_value=response)  # type: ignore[method-assign]
        result = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)[0]

        resolve_source(result, {"digitalcore": transport})

        sent = transport._session.request.call_args  # type: ignore[attr-defined]
        assert sent.args[1] == f"https://digitalcore.club/api/v1/torrents/download/{_FIRST_MOVIE_ID}"
        assert sent.kwargs["params"] is None
        assert _PLANTED_KEY not in sent.args[1]
        assert transport._session.headers["X-API-KEY"] == _PLANTED_KEY

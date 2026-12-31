"""Tests for the v3x tracker client — api/tracker/v3x.py.

v3x does not speak Torznab: it answers a JSON ``/indexer/search`` document, so its
client is a small one of its own over the shared ``HttpTransport`` (retry, circuit,
rate limit and auth stay the transport's). These tests pin what the client owns:
the request each search sends, the mapping of one result row onto a
``TrackerResult``, the auth classification and the activation gate.

Every fact comes from the recorded captures of ``docs/reference/_samples/v3x/``
(2026-10-04, keys redacted): no live call is ever made. The 401 body is the
capture's own, replayed through a real ``HttpTransport`` so the status handling is
the transport's, not a mock's.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from personalscraper.api._activation import PROVIDER_CREDS, resolve_active
from personalscraper.api._contracts import ApiError, MediaType, ProviderName
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._contracts import (
    AccountStatsReadable,
    CategoryListable,
    TorrentSearchable,
)
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker._fetch import resolve_source
from personalscraper.api.tracker.v3x import (
    V3X_BASE_URL,
    V3X_CATEGORIES,
    V3X_SEARCH_PATH,
    V3xClient,
)
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize
from personalscraper.logger import redact_secrets
from tests.unit._account_captures import fill_dropped

_SAMPLES = Path(__file__).resolve().parents[2] / "docs" / "reference" / "_samples" / "v3x"

#: The movie capture's first item, as ``search-movie.json`` records it (id and hash included).
_FIRST_MOVIE_ID = "c6974a06-449a-4803-b11d-b2197eb232b3"
_FIRST_MOVIE_HASH = "1ed5a30905249034dcb47d03efe92c78fa25013e"


def _read(name: str) -> str:
    """Return the raw text of one capture."""
    return (_SAMPLES / name).read_text(encoding="utf-8")


def _load(name: str) -> dict[str, Any]:
    """Load one JSON capture (what ``HttpTransport`` hands the client for ``response_format='json'``)."""
    return cast("dict[str, Any]", json.loads(_read(name)))


def _client() -> V3xClient:
    """Build a V3xClient over a mocked HttpTransport."""
    return V3xClient(MagicMock())


def _client_returning(doc: dict[str, Any]) -> V3xClient:
    """Build a client whose mocked transport answers *doc* to every call."""
    client = _client()
    client._transport.get.return_value = doc  # type: ignore[attr-defined]
    return client


def _row(**overrides: Any) -> dict[str, Any]:
    """Return the captured first movie row, with *overrides* applied (a mutation helper for the edge cases)."""
    row = dict(_load("search-movie.json")["results"][0])
    row.update(overrides)
    return row


class TestV3xConstants:
    """The endpoint and the category table are the whole of the tracker's configuration."""

    def test_identity_and_endpoint(self) -> None:
        """v3x is served by api.v3x.club on /indexer/search, under its own provider name."""
        assert V3X_BASE_URL == "https://api.v3x.club"
        assert V3X_SEARCH_PATH == "/indexer/search"
        assert V3xClient.provider_name == ProviderName.V3X.value == "v3x"

    def test_every_media_type_is_mapped(self) -> None:
        """No kind is left without a class: each ``MediaType`` member has its Newznab family."""
        assert set(V3X_CATEGORIES) == set(MediaType)

    def test_films_are_2000_and_series_5000(self) -> None:
        """The capture's families: 2000 for films, 5000 for series (no anime nor documentary class)."""
        assert V3X_CATEGORIES[MediaType.MOVIE] == "2000"
        assert V3X_CATEGORIES[MediaType.TV] == "5000"

    def test_the_capture_agrees_with_the_table(self) -> None:
        """The movie capture is a ``cat=2000`` search and the TV one a ``cat=5000`` one."""
        index = json.loads(_read("index.json"))

        assert "cat=2000" in index["search-movie.json"]["request"]
        assert "cat=5000" in index["search-tv.json"]["request"]
        assert {r["category"] for r in _load("search-movie.json")["results"]} == {2000}
        assert {r["category"] for r in _load("search-tv.json")["results"]} == {5000}


class TestV3xPolicy:
    """``policy()`` builds the defensive JSON transport that carries the key."""

    def test_policy_targets_v3x_over_json(self) -> None:
        """Provider name, base URL and JSON response format."""
        policy = V3xClient.policy("k")

        assert policy.provider_name == "v3x"
        assert policy.base_url == "https://api.v3x.club"
        assert policy.response_format == "json"

    def test_policy_sends_the_key_as_apikey_query_param(self) -> None:
        """The capture authenticated with ``?apikey=`` (the ``torznab`` scope's form)."""
        policy = V3xClient.policy("secret")

        assert isinstance(policy.auth, ApiKeyAuth)
        assert policy.auth.auth_params() == {"apikey": "secret"}

    def test_policy_is_defensive(self) -> None:
        """15 s timeout, 3 attempts, 5-fail/300 s circuit, 0.5 rps: far under the 200 requests per 10 s quota."""
        policy = V3xClient.policy("k")

        assert policy.timeout_seconds == 15
        assert policy.retry.max_attempts == 3
        assert policy.circuit.failure_threshold == 5
        assert policy.circuit.cooldown_seconds == 300.0
        assert policy.rate_limit.requests_per_second == 0.5

    def test_from_env_builds_a_client_without_network(self) -> None:
        """``from_env`` builds a ready client from V3X_API_KEY, sent as ``apikey=``."""
        client = V3xClient.from_env(
            env={"V3X_API_KEY": "secret"},
            event_bus=EventBus(),
            required=["V3X_API_KEY"],
            provider_cfg=MagicMock(),
        )

        assert isinstance(client, V3xClient)
        assert client._open_transport._policy.auth.auth_params() == {"apikey": "secret"}


class TestV3xRequests:
    """The request each search sends: path, query, limit."""

    @pytest.mark.parametrize(
        ("media_type", "expected_cat"),
        [(MediaType.MOVIE, "2000"), (MediaType.TV, "5000")],
    )
    def test_search_hits_the_indexer_path_with_its_family(self, media_type: MediaType, expected_cat: str) -> None:
        """One GET on /indexer/search, ``cat`` the family and ``limit`` 100, as the capture's request."""
        client = _client_returning({"results": []})

        client.search("Inception", media_type)

        client._transport.get.assert_called_once_with(  # type: ignore[attr-defined]
            path="/indexer/search",
            params={"q": "Inception", "cat": expected_cat, "limit": 100},
        )

    def test_a_movie_search_appends_its_year(self) -> None:
        """The year disambiguates a film title."""
        client = _client_returning({"results": []})

        client.search("Dune", MediaType.MOVIE, year=2021)

        assert client._transport.get.call_args.kwargs["params"]["q"] == "Dune 2021"  # type: ignore[attr-defined]

    def test_a_tv_search_never_carries_the_year(self) -> None:
        """On a series the year is poison: release names do not carry it."""
        client = _client_returning({"results": []})

        client.search("Silo S03E05", MediaType.TV, year=2023)

        assert client._transport.get.call_args.kwargs["params"]["q"] == "Silo S03E05"  # type: ignore[attr-defined]

    def test_a_year_already_in_the_query_is_not_doubled(self) -> None:
        """Callers pass ``"{title} {year}"`` AND the year: it must not become ``"… 2026 2026"``."""
        client = _client_returning({"results": []})

        client.search("Wicker 2026", MediaType.MOVIE, year=2026)

        assert client._transport.get.call_args.kwargs["params"]["q"] == "Wicker 2026"  # type: ignore[attr-defined]

    def test_a_kind_without_a_family_sends_no_cat(self) -> None:
        """An unmapped kind searches every family rather than inventing a ``cat`` (nothing is guessed)."""
        client = _client_returning({"results": []})

        client.search("Anything", cast("MediaType", "documentary"))

        assert "cat" not in client._transport.get.call_args.kwargs["params"]  # type: ignore[attr-defined]

    def test_no_key_appears_in_the_request(self) -> None:
        """The client puts no credential in the params: the transport's auth adds it, and only there."""
        client = _client_returning({"results": []})

        client.search("Inception", MediaType.MOVIE)

        assert "apikey" not in client._transport.get.call_args.kwargs["params"]  # type: ignore[attr-defined]

    def test_get_categories_is_static_and_makes_no_call(self) -> None:
        """No caps document is public: the two searchable families, from the table, with no request."""
        client = _client()

        assert client.get_categories() == {"Movies": "2000", "TV": "5000"}
        client._transport.get.assert_not_called()  # type: ignore[attr-defined]


class TestV3xParsing:
    """Each row of a capture becomes a ``TrackerResult``, every field read from the row."""

    def test_movie_capture_parses_into_twelve_results(self) -> None:
        """The recorded movie search yields its 12 rows, all as v3x results."""
        results = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)

        assert len(results) == 12
        assert {r.provider for r in results} == {"v3x"}

    def test_tv_capture_parses_into_seventeen_results(self) -> None:
        """The recorded TV search yields its 17 rows."""
        assert len(_client_returning(_load("search-tv.json")).search("The Office", MediaType.TV)) == 17

    def test_first_movie_row_field_mapping(self) -> None:
        """Every field of the first captured row lands where DESIGN § 3.2 says."""
        first = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)[0]

        assert first.tracker_id == _FIRST_MOVIE_ID
        assert first.title == "Inception (2010) Blu-ray UHD 2160p 4KLightHi-Res 10bits HDR Multi DTS HD-MA-baron"
        assert int(first.size) == 10610350106
        assert first.seeders == 3
        assert first.leechers == 0
        assert first.category == "2000"
        assert first.info_hash == _FIRST_MOVIE_HASH
        assert first.source_url == f"https://v3x.club/torrents/{_FIRST_MOVIE_ID}"
        assert first.download_url == (f"https://api.v3x.club/torznab/download?id={_FIRST_MOVIE_ID}&apikey=REDACTED")
        assert first.upload_date == datetime(2026, 10, 3, 8, 18, 36, 751000, tzinfo=UTC)
        assert first.tmdb_id == 27205
        assert first.is_freeleech is False
        assert first.is_silverleech is False

    def test_quality_comes_from_the_shared_title_parser(self) -> None:
        """Resolution, source and codec are read off the title, as every tracker's are."""
        results = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)
        hevc = next(r for r in results if r.title == "Inception.2010.Multi.Bluray.1080p.HEVC.x265-SN2P")

        assert (hevc.resolution, hevc.codec, hevc.source) == ("1080p", "HEVC", "Bluray")

    def test_the_language_is_the_titles_token_not_the_labels_prose(self) -> None:
        """The row's ``language`` is prose (``Multi (FR inclus)``); the result keeps the canonical title token."""
        results = _client_returning(_load("search-movie.json")).search("Inception", MediaType.MOVIE)
        multi = next(r for r in results if ".MULTi." in r.title)

        assert multi.language == "MULTI"

    def test_freeleech_comes_from_the_download_volume_factor(self) -> None:
        """The two full-series packs of the TV capture carry ``downloadvolumefactor: 0``."""
        results = _client_returning(_load("search-tv.json")).search("The Office", MediaType.TV)

        assert sum(r.is_freeleech for r in results) == 2
        assert not any(r.is_silverleech for r in results)

    def test_half_price_is_silverleech(self) -> None:
        """A 0.5 factor is the partial freeleech, and is not a freeleech."""
        row = _row(downloadvolumefactor=0.5)

        result = _client_returning({"results": [row]}).search("Inception", MediaType.MOVIE)[0]

        assert result.is_silverleech is True
        assert result.is_freeleech is False
        assert result.download_factor == 0.5

    @pytest.mark.parametrize(
        ("factor", "fact"), [(0, True), (1, False), (None, None)], ids=["free", "counted", "absent"]
    )
    def test_the_freeleech_fact_is_unknown_when_the_row_states_no_factor(
        self, factor: int | None, fact: bool | None
    ) -> None:
        """A row with no ``downloadvolumefactor`` did not say: the fact is ``None``, not « counted »."""
        row = _row()
        row.pop("downloadvolumefactor", None)
        if factor is not None:
            row["downloadvolumefactor"] = factor

        result = _client_returning({"results": [row]}).search("Inception", MediaType.MOVIE)[0]

        assert result.freeleech is fact
        assert result.download_factor == factor

    def test_the_hash_is_lowercased(self) -> None:
        """An upper-case hash from the tracker is normalised, so the grab's cross-check compares like with like."""
        row = _row(infohash=_FIRST_MOVIE_HASH.upper())

        result = _client_returning({"results": [row]}).search("Inception", MediaType.MOVIE)[0]

        assert result.info_hash == _FIRST_MOVIE_HASH

    def test_a_row_without_a_tvdb_id_is_kept(self) -> None:
        """One TV row carries ``tvdbid: null`` in the capture: it is a result, not a failure."""
        results = _client_returning(_load("search-tv.json")).search("The Office", MediaType.TV)

        assert len(results) == 17

    @pytest.mark.parametrize("tmdbid", [None, "", "tt0000001", True])
    def test_an_absent_or_odd_tmdb_id_is_none(self, tmdbid: Any) -> None:
        """No TMDB id (or a non-integer one) makes the identity filter a no-op rather than a wrong drop."""
        result = _client_returning({"results": [_row(tmdbid=tmdbid)]}).search("Inception", MediaType.MOVIE)[0]

        assert result.tmdb_id is None

    def test_a_row_without_a_publication_date_is_kept(self) -> None:
        """An unreadable ``pubdate`` is a missing date, not a lost result."""
        result = _client_returning({"results": [_row(pubdate="not a date")]}).search("Inception", MediaType.MOVIE)[0]

        assert result.upload_date is None

    def test_an_empty_answer_is_an_empty_list(self) -> None:
        """``{"results": []}`` is a search that found nothing."""
        assert _client_returning({"results": []}).search("Nothing", MediaType.MOVIE) == []

    def test_a_mutated_payload_surfaces_as_drift_not_a_crash(self) -> None:
        """A renamed field raises the operational ``ApiError`` the registry logs, never a bare ``KeyError``."""
        row = _row()
        del row["details"]

        with pytest.raises(ApiError) as exc_info:
            _client_returning({"results": [row]}).search("Inception", MediaType.MOVIE)

        assert exc_info.value.provider == "v3x"
        assert "drift" in exc_info.value.message

    def test_a_document_without_results_is_drift(self) -> None:
        """An answer that is not the ``{"results": [...]}`` shape is drift too."""
        with pytest.raises(ApiError) as exc_info:
            _client_returning({"unexpected": []}).search("Inception", MediaType.MOVIE)

        assert "drift" in exc_info.value.message


class TestV3xAuthError:
    """A bad key answers HTTP 401 with a JSON body: it must be an auth failure, not an outage."""

    def test_the_capture_is_a_401(self) -> None:
        """The capture index records that answer as status 401 — the premise of this class."""
        index = json.loads(_read("index.json"))

        assert index["error-auth.json"]["status"] == 401

    def test_the_captured_401_through_a_real_transport_raises_the_auth_error(self) -> None:
        """End to end over a real ``HttpTransport``: status 401 + the captured body → ``TrackerAuthError``."""
        client = V3xClient.from_env(
            env={"V3X_API_KEY": "bad"},
            event_bus=EventBus(),
            required=["V3X_API_KEY"],
            provider_cfg=MagicMock(),
        )
        response = MagicMock()
        response.status_code = 401
        response.ok = False
        response.url = "https://api.v3x.club/indexer/search"
        response.text = _read("error-auth.json")
        response.headers = {"content-type": "application/json; charset=utf-8"}
        client._open_transport._session.request = MagicMock(return_value=response)  # type: ignore[method-assign]

        with pytest.raises(TrackerAuthError) as exc_info:
            client.search("The Office", MediaType.TV)

        assert exc_info.value.provider == "v3x"
        assert exc_info.value.http_status == 401

    @pytest.mark.parametrize("status", [401, 403])
    def test_http_auth_status_is_an_auth_error(self, status: int) -> None:
        """A 401 (key unknown or scope missing) and a 403 are both the credential's fault."""
        client = _client()
        client._transport.get.side_effect = ApiError(  # type: ignore[attr-defined]
            provider="v3x", http_status=status, message="Invalid API Key or missing 'torznab' scope"
        )

        with pytest.raises(TrackerAuthError):
            client.search("Inception", MediaType.MOVIE)

    @pytest.mark.parametrize("status", [429, 500])
    def test_a_quota_or_server_error_stays_generic(self, status: int) -> None:
        """A 429 or a 500 must NOT be promoted to auth — that would abandon the tracker on a transient error."""
        client = _client()
        client._transport.get.side_effect = ApiError(  # type: ignore[attr-defined]
            provider="v3x", http_status=status, message="Boom"
        )

        with pytest.raises(ApiError) as exc_info:
            client.search("Inception", MediaType.MOVIE)

        assert not isinstance(exc_info.value, TrackerAuthError)


class TestV3xCapabilities:
    """Capability composition: search and categories, nothing the tracker does not publish."""

    def test_is_torrent_searchable(self) -> None:
        """``V3xClient`` satisfies the ``TorrentSearchable`` capability."""
        assert isinstance(_client(), TorrentSearchable)

    def test_is_category_listable(self) -> None:
        """``V3xClient`` satisfies the ``CategoryListable`` capability."""
        assert isinstance(_client(), CategoryListable)

    def test_claims_account_stats(self) -> None:
        """``/api/me`` is captured: the client reads the figures the tracker publishes (NE-DOIT-PAS-1)."""
        assert isinstance(_client(), AccountStatsReadable)


def _account(**overrides: Any) -> dict[str, Any]:
    """Return the captured ``/api/me`` answer, its ``DROPPED`` leaves filled, with *overrides* applied."""
    answer = fill_dropped(_load("account-stats.json"))
    answer.update(overrides)
    return cast("dict[str, Any]", answer)


def _account_client(answer: Any) -> V3xClient:
    """Build a client whose mocked transport answers *answer* to the account call."""
    client = _client()
    client._transport.get_json_with_header_key.return_value = answer  # type: ignore[attr-defined]
    return client


class TestV3xAccountStats:
    """``account_stats()`` reads ``GET /api/me`` and derives nothing."""

    def test_account_stats_are_the_captured_figures_in_bytes(self) -> None:
        """Volumes in bytes, the published ratio, ``bonusPoints`` as the bonus."""
        before = time.time()

        stats = _account_client(_account()).account_stats()

        assert stats.provider == "v3x"
        assert stats.uploaded == ByteSize(161567723079)
        assert stats.downloaded == ByteSize(6607195732)
        assert stats.ratio == 24.453
        assert stats.infinite is False
        assert stats.bonus == 1422.0
        assert before <= stats.observed_at <= time.time()

    def test_account_stats_carry_the_published_points_per_hour(self) -> None:
        """``pointsPerHour`` is reported as published."""
        stats = _account_client(_account(pointsPerHour=4.25)).account_stats()

        assert stats.bonus_per_hour == 4.25
        assert stats.bonus_earned is None

    @pytest.mark.parametrize("rate", [None, "?", True])
    def test_account_stats_without_a_readable_rate_leaves_it_absent(self, rate: object) -> None:
        """The capture holds no value for the rate: one that is no number is absent, and never costs the ratio."""
        stats = _account_client(_account(pointsPerHour=rate)).account_stats()

        assert stats.bonus_per_hour is None
        assert stats.ratio == 24.453

    def test_account_stats_ratio_is_the_published_one_never_recomputed(self) -> None:
        """A ratio the volumes do not give is still the one reported."""
        assert _account_client(_account(ratio=3.5)).account_stats().ratio == 3.5

    def test_account_stats_null_ratio_stays_absent_and_is_not_infinite(self) -> None:
        """v3x says nothing of a ``null`` ratio: it stays absent."""
        stats = _account_client(_account(ratio=None)).account_stats()

        assert stats.ratio is None
        assert stats.infinite is False

    def test_account_stats_carry_the_published_hit_and_run_count(self) -> None:
        """The capture's ``hitAndRun`` is 0; another count is reported as published."""
        assert _account_client(_account()).account_stats().hnr_count == 0
        assert _account_client(_account(hitAndRun=2)).account_stats().hnr_count == 2

    def test_account_stats_without_a_hit_and_run_count_leaves_it_absent(self) -> None:
        """A count the tracker does not publish is absent, never zero."""
        answer = _account()
        del answer["hitAndRun"]

        assert _account_client(answer).account_stats().hnr_count is None

    @pytest.mark.parametrize("field", ["uploaded", "downloaded", "ratio"])
    def test_account_stats_missing_field_is_shape_drift(self, field: str) -> None:
        """A renamed figure is an operational error, never a zero."""
        answer = _account()
        del answer[field]

        with pytest.raises(ApiError) as exc_info:
            _account_client(answer).account_stats()

        assert not isinstance(exc_info.value, TrackerAuthError)
        assert "search" not in exc_info.value.message

    def test_account_stats_sends_the_key_as_a_bearer_header_only(self) -> None:
        """The capture's own request: ``GET /api/me`` with ``Authorization: Bearer``, no key in the URL."""
        client = V3xClient.from_env(
            env={"V3X_API_KEY": "secret"}, event_bus=EventBus(), required=["V3X_API_KEY"], provider_cfg=MagicMock()
        )
        request = MagicMock(return_value=MagicMock(ok=True, status_code=200, json=lambda: _account()))
        client._open_transport._session.request = request  # type: ignore[method-assign]

        client.account_stats()

        assert request.call_args.args == ("GET", "https://api.v3x.club/api/me")
        assert request.call_args.kwargs["headers"] == {"Authorization": "Bearer secret"}
        assert not request.call_args.kwargs["params"]

    @pytest.mark.parametrize("status", [401, 403])
    def test_account_stats_auth_status_is_an_auth_error(self, status: int) -> None:
        """A refused key is an auth failure."""
        client = _client()
        client._transport.get_json_with_header_key.side_effect = ApiError(  # type: ignore[attr-defined]
            provider="v3x", http_status=status, message="refused"
        )

        with pytest.raises(TrackerAuthError):
            client.account_stats()

    @pytest.mark.parametrize(
        "failure",
        [ApiError(provider="v3x", http_status=500, message="Boom"), ValueError("not JSON")],
        ids=["server-error", "not-json"],
    )
    def test_account_stats_other_failures_are_api_errors(self, failure: Exception) -> None:
        """A server error or an unreadable body is the family's ``ApiError``, not an auth failure."""
        client = _client()
        client._transport.get_json_with_header_key.side_effect = failure  # type: ignore[attr-defined]

        with pytest.raises(ApiError) as exc_info:
            client.account_stats()

        assert not isinstance(exc_info.value, TrackerAuthError)


class TestV3xActivation:
    """Activation gating: the API key gates, and only it."""

    def test_api_key_is_the_gating_credential(self) -> None:
        """``PROVIDER_CREDS`` requires exactly V3X_API_KEY."""
        assert PROVIDER_CREDS["v3x"] == ["V3X_API_KEY"]
        assert V3xClient.REQUIRED_CREDS == ["V3X_API_KEY"]

    def test_key_present_activates_the_tracker(self) -> None:
        """With its key and ``enabled`` set, v3x is active."""
        active = resolve_active({"v3x": MagicMock(enabled=True)}, "tracker", env={"V3X_API_KEY": "k"})

        assert active == ["v3x"]

    def test_no_key_never_activates_it(self, caplog: pytest.LogCaptureFixture) -> None:
        """Shipped inert: enabled without its key, the tracker is skipped and the reason is logged."""
        with caplog.at_level("WARNING"):
            active = resolve_active({"v3x": MagicMock(enabled=True)}, "tracker", env={})

        assert active == []
        assert "V3X_API_KEY" in caplog.text

    def test_key_without_the_enabled_switch_does_not_activate_it(self) -> None:
        """The key alone is not enough: the operator's switch gates too."""
        active = resolve_active({"v3x": MagicMock(enabled=False)}, "tracker", env={"V3X_API_KEY": "k"})

        assert active == []


class TestV3xDownloadUrlRedaction:
    """The ``download`` URL embeds the API key: the structured logger must scrub it."""

    def test_a_download_url_never_reaches_a_log_with_its_key(self) -> None:
        """The captured URL shape, with a planted key, comes out of ``redact_secrets`` without it."""
        url = f"https://api.v3x.club/torznab/download?id={_FIRST_MOVIE_ID}&apikey=PLANTEDV3XAPIKEY"

        out = dict(redact_secrets(None, "info", {"event": "grab", "url": url}))

        assert "PLANTEDV3XAPIKEY" not in str(out)
        assert str(out["url"]).startswith(f"https://api.v3x.club/torznab/download?id={_FIRST_MOVIE_ID}&apikey=")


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


class TestV3xResolveSource:
    """A v3x result downloads through the existing path, from the URL the tracker returned."""

    def test_the_result_downloads_from_its_returned_url(self) -> None:
        """``resolve_source`` hands the search row's own ``download`` URL to the v3x transport, hash checked."""
        info = {b"length": 12345, b"name": b"inception.mkv", b"piece length": 16384, b"pieces": b"\x00" * 20}
        raw = _bencode({b"announce": b"https://announce.example/x", b"info": info})
        info_hash = hashlib.sha1(_bencode(info)).hexdigest()  # noqa: S324 — the torrent info hash, not a secret
        transport = MagicMock()
        transport.get_bytes.return_value = raw
        result: TrackerResult = _client_returning({"results": [_row(infohash=info_hash)]}).search(
            "Inception", MediaType.MOVIE
        )[0]

        source = resolve_source(result, {"v3x": transport})

        transport.get_bytes.assert_called_once_with(result.download_url)
        assert result.download_url is not None
        assert result.download_url.startswith("https://api.v3x.club/torznab/download?id=")
        assert source.info_hash == info_hash

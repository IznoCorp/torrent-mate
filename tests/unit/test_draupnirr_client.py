"""Tests for the Draupnirr tracker client — api/tracker/draupnirr.py.

Draupnirr carries no logic (the generic Torznab client does), so these tests pin
what a named config owns: its **descriptor** (base URL, API path, auth parameter,
transport tuning, dialect quirks) and its **activation** (``DRAUPNIRR_API_KEY``
gates and is sent as the Torznab ``apikey=`` query param).

Every fact comes from the recorded captures of ``docs/reference/_samples/draupnirr/``
(2026-10-04, keys redacted): no live call is ever made. The captures also settle
the two dialect quirks, which are asserted *against the captures* so a descriptor
cannot drift from them. The headline protocol fact — a wrong key answers HTTP 200
with ``<error code="100"/>`` — is proved through a real ``HttpTransport``.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
import xmltodict  # type: ignore[import-untyped]

from personalscraper.api._activation import PROVIDER_CREDS, resolve_active
from personalscraper.api._contracts import ApiError, MediaType, ProviderName
from personalscraper.api.tracker._contracts import (
    AccountStatsReadable,
    CategoryListable,
    FreeleechAware,
    TorrentDetailsProvider,
    TorrentSearchable,
)
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker.c411 import C411_DESCRIPTOR
from personalscraper.api.tracker.draupnirr import DRAUPNIRR_DESCRIPTOR, DraupnirrClient
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize
from personalscraper.logger import redact_secrets
from tests.unit._account_captures import fill_dropped

_SAMPLES = Path(__file__).resolve().parents[2] / "docs" / "reference" / "_samples" / "draupnirr"


def _read(name: str) -> str:
    """Return the raw text of one capture."""
    return (_SAMPLES / name).read_text(encoding="utf-8")


def _load(name: str) -> dict[str, Any]:
    """Load one capture and decode it through xmltodict (as ``HttpTransport`` does)."""
    return cast("dict[str, Any]", xmltodict.parse(_read(name)))


def _client() -> DraupnirrClient:
    """Build a DraupnirrClient over a mocked HttpTransport."""
    return DraupnirrClient(MagicMock())


def _client_returning(doc: dict[str, Any]) -> DraupnirrClient:
    """Build a client whose mocked transport answers *doc* to every call."""
    client = _client()
    client._transport.get.return_value = doc  # type: ignore[attr-defined]
    return client


class TestDraupnirrDescriptor:
    """The descriptor is the whole tracker — pin every field that reaches the wire."""

    def test_identity_and_endpoint(self) -> None:
        """Draupnirr is https://draupnirr.xyz with the /torznab/api Torznab path."""
        assert DRAUPNIRR_DESCRIPTOR.provider is ProviderName.DRAUPNIRR
        assert DRAUPNIRR_DESCRIPTOR.provider_name == "draupnirr"
        assert DRAUPNIRR_DESCRIPTOR.base_url == "https://draupnirr.xyz"
        assert DRAUPNIRR_DESCRIPTOR.api_path == "/torznab/api"

    def test_auth_is_the_api_key_query_param(self) -> None:
        """Torznab takes ``apikey=`` in the query (the header form is documented for ``/api/*`` only)."""
        assert DRAUPNIRR_DESCRIPTOR.apikey_param == "apikey"
        assert DRAUPNIRR_DESCRIPTOR.apikey_location == "query"

    def test_item_category_element_matches_the_capture(self) -> None:
        """No captured item carries a ``<category>`` element: the category rides on a ``torznab:attr``."""
        items = []
        for name in ("search-movie.xml", "search-tv.xml"):
            items += _load(name)["rss"]["channel"]["item"]

        assert items, "the captures must hold items"
        assert all("category" not in item for item in items)
        assert DRAUPNIRR_DESCRIPTOR.item_category_element is False

    def test_guid_is_not_the_infohash_in_the_capture(self) -> None:
        """The ``<guid>`` is ``ygrasil-<infohash>``, never the raw hash — the infohash comes from its attr."""
        items = []
        for name in ("search-movie.xml", "search-tv.xml"):
            items += _load(name)["rss"]["channel"]["item"]

        for item in items:
            guid = item["guid"]["#text"]
            infohash = next(a["@value"] for a in item["torznab:attr"] if a["@name"] == "infohash")
            assert guid != infohash
            assert guid == f"ygrasil-{infohash}"
        assert DRAUPNIRR_DESCRIPTOR.guid_is_infohash is False
        assert C411_DESCRIPTOR.guid_is_infohash is True, "the two dialects must stay distinguishable"

    def test_no_invented_category_ids(self) -> None:
        """The caps document advertises ``cat`` for ``t=search`` only: movie / tv narrow by ``t=`` alone.

        Inventing a ``cat=`` on ``t=movie`` / ``t=tvsearch`` would send a parameter the tracker
        does not list as supported, so the descriptor keeps its map empty.
        """
        caps = _load("caps.xml")["caps"]["searching"]

        assert "cat" in caps["search"]["@supportedParams"].split(",")
        assert "cat" not in caps["movie-search"]["@supportedParams"].split(",")
        assert "cat" not in caps["tv-search"]["@supportedParams"].split(",")
        assert dict(DRAUPNIRR_DESCRIPTOR.search_categories) == {}

    def test_transport_tuning_stays_under_the_published_rate(self) -> None:
        """30 requests a minute against the published 120 / min / key; the rest is C411's defensive profile."""
        assert DRAUPNIRR_DESCRIPTOR.rate_limit.requests_per_second == 0.5
        assert DRAUPNIRR_DESCRIPTOR.rate_limit.requests_per_second * 60 <= 120
        assert DRAUPNIRR_DESCRIPTOR.timeout_seconds == C411_DESCRIPTOR.timeout_seconds
        assert DRAUPNIRR_DESCRIPTOR.retry == C411_DESCRIPTOR.retry
        assert DRAUPNIRR_DESCRIPTOR.circuit == C411_DESCRIPTOR.circuit

    def test_class_is_pure_configuration(self) -> None:
        """The named class adds no search behaviour: its one own method is the account statistics."""
        own_callables = [
            name
            for name, value in vars(DraupnirrClient).items()
            if not name.startswith("__") and callable(getattr(value, "__func__", value))
        ]
        assert own_callables == ["account_stats"], f"DraupnirrClient must add no search logic, found {own_callables}"


class TestDraupnirrPolicy:
    """``policy()`` is the generic's, driven by the Draupnirr descriptor."""

    def test_policy_targets_draupnirr_over_xml(self) -> None:
        """Provider name, base URL and XML response format come from the descriptor."""
        policy = DraupnirrClient.policy("k")

        assert policy.provider_name == "draupnirr"
        assert policy.base_url == "https://draupnirr.xyz"
        assert policy.response_format == "xml"

    def test_policy_sends_the_key_as_apikey_query_param(self) -> None:
        """The API key (the announce key) travels as ``apikey=`` in the query string."""
        policy = DraupnirrClient.policy("secret")

        assert isinstance(policy.auth, ApiKeyAuth)
        assert policy.auth.auth_params() == {"apikey": "secret"}

    def test_policy_is_defensive(self) -> None:
        """15 s timeout, 3 attempts, 5-fail/300 s circuit, 0.5 rps (NE-DOIT-PAS-8)."""
        policy = DraupnirrClient.policy("k")

        assert policy.timeout_seconds == 15
        assert policy.retry.max_attempts == 3
        assert policy.circuit.failure_threshold == 5
        assert policy.circuit.cooldown_seconds == 300.0
        assert policy.rate_limit.requests_per_second == 0.5

    def test_from_env_builds_a_client_without_network(self) -> None:
        """``from_env`` builds a ready client from DRAUPNIRR_API_KEY, sent as ``apikey=``."""
        client = DraupnirrClient.from_env(
            env={"DRAUPNIRR_API_KEY": "secret"},
            event_bus=EventBus(),
            required=["DRAUPNIRR_API_KEY"],
            provider_cfg=MagicMock(),
        )

        assert isinstance(client, DraupnirrClient)
        assert client._open_transport._policy.auth.auth_params() == {"apikey": "secret"}


class TestDraupnirrRequests:
    """URL + params construction, through the real generic engine."""

    @pytest.mark.parametrize(
        ("media_type", "expected_t"),
        [("movie", "movie"), ("tv", "tvsearch"), ("other", "search")],
    )
    def test_search_hits_the_torznab_path(self, media_type: str, expected_t: str) -> None:
        """Every search goes to /torznab/api with the Torznab ``t=`` operation."""
        client = _client_returning({"rss": {"channel": {}}})

        client.search("Inception", media_type=media_type)  # type: ignore[arg-type]

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["path"] == "/torznab/api"
        assert kwargs["params"]["t"] == expected_t

    def test_search_sends_no_cat_filter(self) -> None:
        """No ``cat=`` is sent: the caps document lists it for ``t=search`` only."""
        client = _client_returning({"rss": {"channel": {}}})

        client.search("Inception", media_type="movie")

        assert "cat" not in client._transport.get.call_args.kwargs["params"]  # type: ignore[attr-defined]

    def test_get_categories_hits_the_caps_endpoint(self) -> None:
        """``get_categories()`` asks /torznab/api?t=caps."""
        client = _client_returning(_load("caps.xml"))

        client.get_categories()

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["path"] == "/torznab/api"
        assert kwargs["params"] == {"t": "caps"}

    def test_get_categories_reads_the_two_roots_the_pipeline_cares_about(self) -> None:
        """The caps tree names the film root 2000 and the series root 5000 (the label is ``@name``)."""
        caps = _load("caps.xml")
        labels: dict[str, str] = {}
        for root in caps["caps"]["categories"]["category"]:
            labels[root["@id"]] = root["@name"]
            for sub in root.get("subcat", []):
                labels[sub["@id"]] = sub["@name"]

        categories = _client_returning(caps).get_categories()

        # The labels are the tracker's own, read from the capture; these four ids have unique labels.
        for category_id in ("2000", "5000", "100002", "100007"):
            assert categories[labels[category_id]] == category_id


class TestDraupnirrParsing:
    """The recorded captures parse into typed results, field by field."""

    def test_movie_capture_parses_into_three_results(self) -> None:
        """``t=movie&q=Inception`` — three items, all tagged ``draupnirr``."""
        results = _client_returning(_load("search-movie.xml")).search("Inception", MediaType.MOVIE)

        assert len(results) == 3
        assert {r.provider for r in results} == {"draupnirr"}

    def test_first_movie_item_field_mapping(self) -> None:
        """Every ``TrackerResult`` field of the first captured item."""
        first = _client_returning(_load("search-movie.xml")).search("Inception", MediaType.MOVIE)[0]

        assert first.title == "Inception.2010.HYBRID.VOSTFR.1080p.Bluray.10bits.DV.HDR10.EAC3.5.1.x265-HiDt"
        assert first.tracker_id == "ygrasil-b9e291bf94e4e76572cb99a938b0ab7dc45cd76a"
        assert first.size.bytes == 17_048_151_843
        assert first.seeders == 1
        assert first.leechers == 0
        assert first.info_hash == "b9e291bf94e4e76572cb99a938b0ab7dc45cd76a"
        assert first.tmdb_id == 27205
        assert first.upload_date == datetime(2026, 9, 19, 18, 32, 5, tzinfo=UTC)
        assert first.source_url == "https://draupnirr.xyz/torrents/afFcAL5twO"
        assert first.download_url == "https://draupnirr.xyz/torznab/download/afFcAL5twO?apikey=REDACTED"
        assert first.resolution == "1080p"
        assert first.codec == "x265"

    def test_freeleech_comes_from_the_download_volume_factor(self) -> None:
        """``downloadvolumefactor`` 0 on every captured item → freeleech, never silver."""
        results = _client_returning(_load("search-movie.xml")).search("Inception", MediaType.MOVIE)

        assert all(r.is_freeleech for r in results)
        assert not any(r.is_silverleech for r in results)

    def test_category_is_read_from_the_attrs(self) -> None:
        """The category is one of the item's own ``torznab:attr`` values, not assumed from the search function."""
        first = _client_returning(_load("search-movie.xml")).search("Inception", MediaType.MOVIE)[0]

        assert first.category in {"2040", "2000", "100002"}

    def test_a_film_item_in_a_tv_search_keeps_its_own_category(self) -> None:
        """``t=tvsearch&q=The Office`` returned a film-category item (2040): the result reports it as such."""
        results = _client_returning(_load("search-tv.xml")).search("The Office", MediaType.TV)

        first = results[0]
        assert first.title == "The.Office.MULTi.1080p.WEB.DL.EAC3.2.0.H265-FTMVHD"
        assert first.category in {"2040", "2000", "100002"}
        assert results[1].category in {"5040", "5000", "100006"}

    def test_infohash_comes_from_the_attr_not_the_guid(self) -> None:
        """The guid is ``ygrasil-<hash>``: the infohash MUST come from the ``infohash`` attr, on every item."""
        results = _client_returning(_load("search-tv.xml")).search("The Office", MediaType.TV)

        assert len(results) == 4
        for result in results:
            assert result.info_hash is not None
            assert len(result.info_hash) == 40
            assert result.tracker_id == f"ygrasil-{result.info_hash}"

    def test_tracker_id_is_the_guid_text_not_a_dict_repr(self) -> None:
        """``<guid isPermaLink="false">`` decodes to a dict — only its text may surface."""
        first = _client_returning(_load("search-tv.xml")).search("The Office", MediaType.TV)[0]

        assert "@isPermaLink" not in first.tracker_id
        assert "#text" not in first.tracker_id

    def test_an_item_without_tmdbid_is_kept(self) -> None:
        """The last TV item carries no ``tmdbid``: it is kept, with ``tmdb_id`` None (title parser fallback)."""
        results = _client_returning(_load("search-tv.xml")).search("The Office", MediaType.TV)

        last = results[-1]
        assert last.title == "The Office US"
        assert last.tmdb_id is None
        assert [r.tmdb_id for r in results[:3]] == [2316, 2316, 2316]

    def test_an_empty_answer_is_an_empty_list(self) -> None:
        """A channel with no item parses into no result, not an error."""
        empty = {"rss": {"channel": {"title": "Draupnirr", "newznab:response": {"@offset": "0", "@total": "0"}}}}

        assert _client_returning(empty).search("Nothing", MediaType.MOVIE) == []


class TestDraupnirrAuthError:
    """A wrong key answers HTTP 200 + ``<error code="100"/>``: it must be an auth failure, not an empty list."""

    def test_the_captured_error_document_raises_the_auth_error(self) -> None:
        """The recorded ``error-auth.xml`` → ``TrackerAuthError`` carrying the tracker's own message."""
        client = _client_returning(_load("error-auth.xml"))

        with pytest.raises(TrackerAuthError) as exc_info:
            client.search("The Office", MediaType.TV)

        assert exc_info.value.provider == "draupnirr"
        assert "Invalid API key" in exc_info.value.message

    def test_the_capture_is_a_http_200(self) -> None:
        """The capture index records that very answer as status 200 — the premise of this class."""
        index = json.loads(_read("index.json"))

        assert index["error-auth.xml"]["status"] == 200

    def test_http_200_through_a_real_transport_raises_the_auth_error(self) -> None:
        """End to end over a real ``HttpTransport``: status 200 + the captured body → ``TrackerAuthError``.

        The transport sees a 2xx and decodes the XML; nothing in it looks at the status, so the
        classification must come from the document's root ``<error code="100"/>``.
        """
        client = DraupnirrClient.from_env(
            env={"DRAUPNIRR_API_KEY": "bad"},
            event_bus=EventBus(),
            required=["DRAUPNIRR_API_KEY"],
            provider_cfg=MagicMock(),
        )
        response = MagicMock()
        response.status_code = 200
        response.ok = True
        response.url = "https://draupnirr.xyz/torznab/api"
        response.text = _read("error-auth.xml")
        client._open_transport._session.request = MagicMock(return_value=response)  # type: ignore[method-assign]

        with pytest.raises(TrackerAuthError):
            client.search("The Office", MediaType.TV)

    @pytest.mark.parametrize("status", [401, 403])
    def test_http_auth_status_is_an_auth_error(self, status: int) -> None:
        """A transport-level 401 / 403 (the JSON surface's shape) is an auth failure too."""
        client = _client()
        client._transport.get.side_effect = ApiError(  # type: ignore[attr-defined]
            provider="draupnirr", http_status=status, message="invalid api key"
        )

        with pytest.raises(TrackerAuthError):
            client.search("Inception", MediaType.MOVIE)

    def test_a_server_error_stays_generic(self) -> None:
        """A 500 must NOT be promoted to auth — that would abandon the tracker on an outage."""
        client = _client()
        client._transport.get.side_effect = ApiError(  # type: ignore[attr-defined]
            provider="draupnirr", http_status=500, message="Boom"
        )

        with pytest.raises(ApiError) as exc_info:
            client.search("Inception", MediaType.MOVIE)

        assert not isinstance(exc_info.value, TrackerAuthError)


class TestDraupnirrCapabilities:
    """Capability composition — the same accurate shape as C411 / Tr4ker."""

    def test_is_torrent_searchable(self) -> None:
        """``DraupnirrClient`` satisfies the ``TorrentSearchable`` capability."""
        assert isinstance(_client(), TorrentSearchable)

    def test_is_category_listable(self) -> None:
        """``DraupnirrClient`` satisfies the ``CategoryListable`` capability."""
        assert isinstance(_client(), CategoryListable)

    def test_is_not_freeleech_aware(self) -> None:
        """Torznab has no freeleech re-check endpoint — the capability is not advertised."""
        assert not isinstance(_client(), FreeleechAware)

    def test_is_not_details_provider(self) -> None:
        """Torznab has no per-torrent detail endpoint."""
        assert not isinstance(_client(), TorrentDetailsProvider)

    def test_claims_account_stats(self) -> None:
        """``/api/me`` is captured: the client reads the figures the tracker publishes (NE-DOIT-PAS-1)."""
        assert isinstance(_client(), AccountStatsReadable)


class TestDraupnirrActivation:
    """Activation gating — the API key (the announce key) gates, and only it."""

    def test_api_key_is_the_gating_credential(self) -> None:
        """``PROVIDER_CREDS`` requires exactly DRAUPNIRR_API_KEY."""
        assert PROVIDER_CREDS["draupnirr"] == ["DRAUPNIRR_API_KEY"]
        assert DraupnirrClient.REQUIRED_CREDS == ["DRAUPNIRR_API_KEY"]

    def test_key_present_activates_the_tracker(self) -> None:
        """With its key and ``enabled`` set, draupnirr is active."""
        active = resolve_active({"draupnirr": MagicMock(enabled=True)}, "tracker", env={"DRAUPNIRR_API_KEY": "k"})

        assert active == ["draupnirr"]

    def test_no_key_never_activates_it(self, caplog: pytest.LogCaptureFixture) -> None:
        """Shipped inert: enabled without its key, the tracker is skipped and the reason is logged."""
        with caplog.at_level("WARNING"):
            active = resolve_active({"draupnirr": MagicMock(enabled=True)}, "tracker", env={})

        assert active == []
        assert "DRAUPNIRR_API_KEY" in caplog.text

    def test_key_without_the_enabled_switch_does_not_activate_it(self) -> None:
        """The key alone is not enough: the operator's switch gates too."""
        active = resolve_active({"draupnirr": MagicMock(enabled=False)}, "tracker", env={"DRAUPNIRR_API_KEY": "k"})

        assert active == []


class TestDraupnirrDownloadUrlRedaction:
    """The enclosure URL embeds the announce key: the structured logger must scrub it."""

    def test_a_download_url_never_reaches_a_log_with_its_key(self) -> None:
        """The captured URL shape, with a planted key, comes out of ``redact_secrets`` without it."""
        url = "https://draupnirr.xyz/torznab/download/afFcAL5twO?apikey=PLANTEDANNOUNCEKEY"

        out = dict(redact_secrets(None, "info", {"event": "grab", "url": url}))

        assert "PLANTEDANNOUNCEKEY" not in str(out)
        assert str(out["url"]).startswith("https://draupnirr.xyz/torznab/download/afFcAL5twO?apikey=")


def _account(**overrides: Any) -> dict[str, Any]:
    """Return the captured ``/api/me`` answer, its ``DROPPED`` leaves filled, with *overrides* applied."""
    answer = fill_dropped(json.loads(_read("account-stats.json")))
    answer.update(overrides)
    return cast("dict[str, Any]", answer)


def _account_client(answer: Any) -> DraupnirrClient:
    """Build a client whose mocked transport answers *answer* to the account call."""
    client = _client()
    client._transport.get_json_with_header_key.return_value = answer  # type: ignore[attr-defined]
    return client


class TestDraupnirrAccountStats:
    """``account_stats()`` reads ``GET /api/me`` and derives nothing."""

    def test_account_stats_are_the_captured_figures_with_an_infinite_ratio(self) -> None:
        """The capture: nothing downloaded, ``ratio: null`` — infinite, not unknown; ``credits`` is the bonus."""
        before = time.time()

        stats = _account_client(_account()).account_stats()

        assert stats.provider == "draupnirr"
        assert stats.uploaded == ByteSize(6361921339)
        assert stats.downloaded == ByteSize(0)
        assert stats.ratio is None
        assert stats.infinite is True
        assert stats.bonus == 5510.12
        assert before <= stats.observed_at <= time.time()

    def test_account_stats_ratio_is_the_published_one_with_its_bonus_upload(self) -> None:
        """The tracker's ratio counts ``bonus_upload``: it is reported as is, never ``uploaded / downloaded``."""
        stats = _account_client(
            _account(uploaded=2_000, downloaded=1_000, bonus_upload=3_000, ratio=5.0)
        ).account_stats()

        assert stats.ratio == 5.0
        assert stats.infinite is False
        assert stats.uploaded == ByteSize(2_000)

    def test_account_stats_carry_the_published_hit_and_run_count(self) -> None:
        """The capture's ``hnr_count`` is 0; another count is reported as published."""
        assert _account_client(_account()).account_stats().hnr_count == 0
        assert _account_client(_account(hnr_count=2)).account_stats().hnr_count == 2

    def test_account_stats_without_a_hit_and_run_count_leaves_it_absent(self) -> None:
        """A count the tracker does not publish is absent, never zero."""
        answer = _account()
        del answer["hnr_count"]

        assert _account_client(answer).account_stats().hnr_count is None

    @pytest.mark.parametrize("field", ["uploaded", "downloaded", "ratio"])
    def test_account_stats_missing_field_is_shape_drift(self, field: str) -> None:
        """A missing figure is an operational error: an absent ``ratio`` never reads as infinite."""
        answer = _account()
        del answer[field]

        with pytest.raises(ApiError) as exc_info:
            _account_client(answer).account_stats()

        assert not isinstance(exc_info.value, TrackerAuthError)

    def test_account_stats_sends_the_key_as_the_x_api_key_header_only(self) -> None:
        """The capture's own request on the XML client: JSON ``/api/me``, ``X-Api-Key``, no key in the URL."""
        client = DraupnirrClient.from_env(
            env={"DRAUPNIRR_API_KEY": "secret"},
            event_bus=EventBus(),
            required=["DRAUPNIRR_API_KEY"],
            provider_cfg=MagicMock(),
        )
        request = MagicMock(return_value=MagicMock(ok=True, status_code=200, json=lambda: _account()))
        client._open_transport._session.request = request  # type: ignore[method-assign]

        client.account_stats()

        assert request.call_args.args == ("GET", "https://draupnirr.xyz/api/me")
        assert request.call_args.kwargs["headers"] == {"X-Api-Key": "secret"}
        assert not request.call_args.kwargs["params"]

    @pytest.mark.parametrize("status", [401, 403])
    def test_account_stats_auth_status_is_an_auth_error(self, status: int) -> None:
        """The JSON surface refuses a wrong key with 401."""
        client = _client()
        client._transport.get_json_with_header_key.side_effect = ApiError(  # type: ignore[attr-defined]
            provider="draupnirr", http_status=status, message="refused"
        )

        with pytest.raises(TrackerAuthError):
            client.account_stats()

    @pytest.mark.parametrize(
        "failure",
        [ApiError(provider="draupnirr", http_status=500, message="Boom"), ValueError("not JSON")],
        ids=["server-error", "not-json"],
    )
    def test_account_stats_other_failures_are_api_errors(self, failure: Exception) -> None:
        """A server error or an unreadable body is the family's ``ApiError``, not an auth failure."""
        client = _client()
        client._transport.get_json_with_header_key.side_effect = failure  # type: ignore[attr-defined]

        with pytest.raises(ApiError) as exc_info:
            client.account_stats()

        assert not isinstance(exc_info.value, TrackerAuthError)

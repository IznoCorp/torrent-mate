"""Tests for the generic Torznab client — api/tracker/torznab.py.

Where ``test_c411_client.py`` pins the C411 *named config* (and must never
change), this file exercises the *generic*: the same engine driven by two
different :class:`TorznabDescriptor` instances must produce different URLs,
endpoint names and category sources — and must keep the fail-soft contract the
registry relies on (parser drift and network failures never abort a
multi-tracker search).

The XML fixtures are the very same live C411 captures the C411 tests use: the
``_load_xml`` loader is imported from ``test_c411_client`` rather than copied,
so both suites always feed the parser identical bytes.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock
from xml.parsers.expat import ExpatError

import pytest
import requests
import xmltodict

from personalscraper.api._contracts import ApiError, MediaType, ProviderName
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.api.tracker.c411 import C411_DESCRIPTOR
from personalscraper.api.tracker.torznab import TorznabClient, TorznabDescriptor
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize
from tests.unit.test_c411_client import _load_xml  # shared live XML fixtures — never copied

# A second, deliberately different dialect: another host, another endpoint
# path, other ``t=`` operation names, a ``cat=`` narrowing map, and the two
# quirks flipped relative to C411. ``ProviderName`` carries no test-only
# member, so an existing one stands in as the identity — only the descriptor
# under test matters here, not the real tracker it names.
OTHER_DESCRIPTOR = TorznabDescriptor(
    provider=ProviderName.DRAUPNIRR,
    display_name="Other",
    base_url="https://other.example",
    api_path="/api/torznab",
    apikey_param="api_key",
    movie_endpoint="movies",
    tv_endpoint="tv-search",
    default_endpoint="all",
    caps_endpoint="capabilities",
    search_categories={"movie": "2000", "tv": "5000"},
    item_category_element=True,
    guid_is_infohash=False,
    timeout_seconds=42,
)


class _OtherClient(TorznabClient):
    """A second named config, used to prove ``policy()`` reads the descriptor."""

    DESCRIPTOR = OTHER_DESCRIPTOR


def _client(descriptor: TorznabDescriptor) -> TorznabClient:
    """Build a generic client on the given descriptor with a mocked transport."""
    return TorznabClient(MagicMock(), descriptor)


def _item(**overrides: Any) -> dict[str, Any]:
    """One minimal Torznab ``<item>`` as xmltodict decodes it."""
    item: dict[str, Any] = {
        "title": "Some.Movie.2010.1080p.BluRay.x264-GRP",
        "guid": "f" * 40,
        "pubDate": "Tue, 13 Jan 2026 13:35:54 +0000",
        "size": "1000",
        "torznab:attr": [
            {"@name": "category", "@value": "2030"},
            {"@name": "seeders", "@value": "10"},
            {"@name": "peers", "@value": "13"},
        ],
    }
    item.update(overrides)
    return item


def _rss(*items: dict[str, Any]) -> dict[str, Any]:
    """Wrap items in the RSS envelope xmltodict produces."""
    return {"rss": {"channel": {"item": list(items)}}}


class _OkTracker:
    """Stub tracker returning a single result, to verify survival semantics."""

    def __init__(self, provider: str) -> None:
        self.provider = provider

    def search(self, query: str, media_type: str = "movie", year: int | None = None) -> list[TrackerResult]:
        """Return one canned result for any query."""
        return [
            TrackerResult(
                provider=self.provider,
                tracker_id=f"{self.provider}-1",
                title="Inception",
                size=ByteSize(bytes=1_000_000_000),
                seeders=10,
                leechers=1,
            )
        ]

    def get_categories(self) -> dict[str, str]:
        """No categories — unused by these tests."""
        return {}


class TestQueryYearHandling:
    """The ``year`` must never poison a TV query, nor land twice on a movie.

    Regression suite for the production incident of 2026-08-03: the client
    appended the year to EVERY query. Measured live that day,
    ``"L'Attentat du vol Pan Am 103 S01 2025"`` returned 0 result while the same
    query without the year returned 5 (incl. a conforming season pack) — the
    follow sat « En cours d'acquisition » for 31 h with nothing downloading. The
    same bug halved unrelated TV searches and produced ``q=Wicker+2026+2026``
    for movies (the caller already embeds the year for a movie query).
    """

    def _q_sent(self, client: TorznabClient) -> str:
        """Return the ``q`` parameter of the last request the client issued."""
        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        return str(kwargs["params"]["q"])

    def test_tv_search_never_appends_the_year(self) -> None:
        """A TV query keeps its SxxEyy discriminator and NOTHING else."""
        client = _client(C411_DESCRIPTOR)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("L'Attentat du vol Pan Am 103 S01", media_type="tv", year=2025)

        # The exact string that returned 0 result in production.
        assert self._q_sent(client) == "L'Attentat du vol Pan Am 103 S01"
        assert "2025" not in self._q_sent(client)

    def test_tv_episode_search_never_appends_the_year(self) -> None:
        """Same guarantee for a single-episode query."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("Silo S03E05", media_type="tv", year=2023)

        assert self._q_sent(client) == "Silo S03E05"

    def test_movie_search_appends_the_year_once(self) -> None:
        """A movie query DOES get the year — that is what disambiguates it."""
        client = _client(C411_DESCRIPTOR)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("Dune", media_type="movie", year=2021)

        assert self._q_sent(client) == "Dune 2021"

    def test_movie_search_never_doubles_an_embedded_year(self) -> None:
        """The caller already embeds the year for a movie — never append twice.

        ``build_search_query`` returns ``"{title} {year}"`` for a movie and the
        callers pass ``year`` on top; production logged ``q=Wicker+2026+2026``.
        """
        client = _client(C411_DESCRIPTOR)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("Wicker 2026", media_type="movie", year=2026)

        assert self._q_sent(client) == "Wicker 2026"

    def test_default_endpoint_search_ignores_the_year(self) -> None:
        """Neither movie nor tv (cross-seed by release name) → query untouched."""
        client = _client(C411_DESCRIPTOR)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("Some.Release.Name-GRP", media_type="other", year=2024)  # type: ignore[arg-type]

        assert self._q_sent(client) == "Some.Release.Name-GRP"

    def test_no_year_leaves_the_query_untouched(self) -> None:
        """The common case: no year given, query passes through verbatim."""
        client = _client(C411_DESCRIPTOR)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("Inception", media_type="movie")

        assert self._q_sent(client) == "Inception"


class TestDescriptorDrivesTheRequest:
    """Two descriptors, one engine — the request must follow the descriptor."""

    @pytest.mark.parametrize(
        ("descriptor", "path", "expected_t"),
        [
            (C411_DESCRIPTOR, "/api", "movie"),
            (OTHER_DESCRIPTOR, "/api/torznab", "movies"),
        ],
    )
    def test_movie_search_path_and_endpoint(self, descriptor: TorznabDescriptor, path: str, expected_t: str) -> None:
        """The movie search hits the descriptor's api_path with its movie endpoint."""
        client = _client(descriptor)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("Inception", media_type="movie")

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["path"] == path
        assert kwargs["params"]["t"] == expected_t

    @pytest.mark.parametrize(
        ("descriptor", "expected_tv", "expected_default"),
        [
            (C411_DESCRIPTOR, "tvsearch", "search"),
            (OTHER_DESCRIPTOR, "tv-search", "all"),
        ],
    )
    def test_tv_and_fallback_endpoints(
        self, descriptor: TorznabDescriptor, expected_tv: str, expected_default: str
    ) -> None:
        """``tv`` uses the tv endpoint; any other media type falls back to the default one."""
        client = _client(descriptor)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("Breaking Bad", media_type="tv")
        assert client._transport.get.call_args.kwargs["params"]["t"] == expected_tv  # type: ignore[attr-defined]

        client.search("whatever", media_type="other")
        assert client._transport.get.call_args.kwargs["params"]["t"] == expected_default  # type: ignore[attr-defined]

    def test_year_appended_to_query_for_every_dialect(self) -> None:
        """The year coalesces into ``q`` regardless of the descriptor."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss()  # type: ignore[attr-defined]

        client.search("Inception", year=2010)

        assert client._transport.get.call_args.kwargs["params"]["q"] == "Inception 2010"  # type: ignore[attr-defined]

    def test_cat_param_sent_only_when_descriptor_declares_one(self) -> None:
        """``cat=`` is descriptor-driven: sent by the dialect that maps it, absent otherwise."""
        with_cat = _client(OTHER_DESCRIPTOR)
        with_cat._transport.get.return_value = _rss()  # type: ignore[attr-defined]
        with_cat.search("Inception", media_type=MediaType.MOVIE)
        assert with_cat._transport.get.call_args.kwargs["params"]["cat"] == "2000"  # type: ignore[attr-defined]

        without_cat = _client(C411_DESCRIPTOR)
        without_cat._transport.get.return_value = _rss()  # type: ignore[attr-defined]
        without_cat.search("Inception", media_type=MediaType.MOVIE)
        assert "cat" not in without_cat._transport.get.call_args.kwargs["params"]  # type: ignore[attr-defined]

    def test_caps_endpoint_is_descriptor_driven(self) -> None:
        """``get_categories()`` hits the descriptor's api_path + caps endpoint."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _load_xml("caps.xml")  # type: ignore[attr-defined]

        cats = client.get_categories()

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["path"] == "/api/torznab"
        assert kwargs["params"]["t"] == "capabilities"
        # Same caps tree, same flattening as the C411 named config.
        assert cats["Films & Vidéos"] == "2000"

    def test_provider_name_comes_from_the_descriptor(self) -> None:
        """Parsed results are tagged with the descriptor's provider, not a hardcoded name."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(_item())  # type: ignore[attr-defined]

        assert client.provider_name == "draupnirr"
        assert client.search("Inception")[0].provider == "draupnirr"


class TestPolicyFromDescriptor:
    """``policy()`` is generic — every knob comes from the class descriptor."""

    def test_policy_reads_base_url_timeout_and_auth(self) -> None:
        """Base URL, timeout and api-key parameter follow the descriptor."""
        policy = _OtherClient.policy("k")

        assert policy.provider_name == "draupnirr"
        assert policy.base_url == "https://other.example"
        assert policy.timeout_seconds == 42
        assert isinstance(policy.auth, ApiKeyAuth)
        assert policy.auth._param == "api_key"
        assert policy.auth._location == "query"

    def test_policy_response_format_is_always_xml(self) -> None:
        """Torznab is an XML protocol — not a per-tracker knob."""
        assert _OtherClient.policy("k").response_format == "xml"

    def test_from_env_builds_a_client_of_the_named_subclass(self) -> None:
        """``from_env`` returns the concrete subclass, keyed on the first required cred."""
        client = _OtherClient.from_env(
            env={"OTHER_API_KEY": "secret"},
            event_bus=EventBus(),
            required=["OTHER_API_KEY"],
            provider_cfg=MagicMock(),
        )

        assert isinstance(client, _OtherClient)
        assert client._open_transport is client._transport
        assert client._transport._policy.auth.auth_params() == {"api_key": "secret"}


class TestAttrFlattening:
    """``torznab:attr`` elements are flattened into ``{name: value}``."""

    def test_single_attr_dict_is_accepted(self) -> None:
        """Xmltodict returns a bare dict when a single attr is present."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(  # type: ignore[attr-defined]
            _item(**{"torznab:attr": {"@name": "seeders", "@value": "7"}})
        )

        assert client.search("x")[0].seeders == 7

    def test_attrs_feed_seeders_peers_and_leechers(self) -> None:
        """Leechers are derived from peers − seeders, clamped at 0."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(_item())  # type: ignore[attr-defined]

        result = client.search("x")[0]

        assert (result.seeders, result.leechers) == (10, 3)

    def test_malformed_attrs_are_ignored_not_fatal(self) -> None:
        """Attrs missing ``@name``/``@value`` are skipped; the item still parses."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(  # type: ignore[attr-defined]
            _item(**{"torznab:attr": [{"@name": "seeders"}, {"@value": "9"}, {"@name": "peers", "@value": "4"}]})
        )

        result = client.search("x")[0]

        assert result.seeders == 0
        assert result.leechers == 4

    @pytest.mark.parametrize(
        ("factor", "freeleech", "silverleech"),
        [("0", True, False), ("0.5", False, True), ("1", False, False)],
    )
    def test_downloadvolumefactor_maps_to_leech_flags(self, factor: str, freeleech: bool, silverleech: bool) -> None:
        """``downloadvolumefactor`` is the generic freeleech / silver-leech source."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(  # type: ignore[attr-defined]
            _item(**{"torznab:attr": [{"@name": "downloadvolumefactor", "@value": factor}]})
        )

        result = client.search("x")[0]

        assert (result.is_freeleech, result.is_silverleech) == (freeleech, silverleech)

    @pytest.mark.parametrize(
        ("attrs", "fact", "factor"),
        [
            ([{"@name": "downloadvolumefactor", "@value": "0"}], True, 0.0),
            ([{"@name": "downloadvolumefactor", "@value": "1"}], False, 1.0),
            ([{"@name": "downloadvolumefactor", "@value": "0.5"}], False, 0.5),
            ([], None, None),
        ],
        ids=["free", "counted", "half", "not_said"],
    )
    def test_the_freeleech_fact_is_unknown_when_the_attribute_is_absent(
        self, attrs: list[dict[str, str]], fact: bool | None, factor: float | None
    ) -> None:
        """A feed that carries no ``downloadvolumefactor`` did not say: the fact is ``None``, not « counted »."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(_item(**{"torznab:attr": attrs}))  # type: ignore[attr-defined]

        result = client.search("x")[0]
        assert result.freeleech is fact
        assert result.download_factor == factor


class TestTmdbIdMapping:
    """The ``tmdbid`` attr feeds ``TrackerResult.tmdb_id`` — the anti-remake guard's input."""

    def test_numeric_attr_is_mapped(self) -> None:
        """A numeric ``tmdbid`` attr lands on the result as an int."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(  # type: ignore[attr-defined]
            _item(**{"torznab:attr": [{"@name": "tmdbid", "@value": "27205"}]})
        )

        assert client.search("x")[0].tmdb_id == 27205

    def test_absent_attr_yields_none(self) -> None:
        """No ``tmdbid`` attr → None, so the identity filter stays a no-op."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(_item())  # type: ignore[attr-defined]

        assert client.search("x")[0].tmdb_id is None

    @pytest.mark.parametrize("garbage", ["", "tt1375666", "27205.0", "not-a-number"])
    def test_non_integer_attr_yields_none_not_a_crash(self, garbage: str) -> None:
        """A non-numeric id (e.g. an imdb id in the wrong attr) degrades to None."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(  # type: ignore[attr-defined]
            _item(**{"torznab:attr": [{"@name": "tmdbid", "@value": garbage}]})
        )

        assert client.search("x")[0].tmdb_id is None

    def test_live_capture_carries_the_real_id(self) -> None:
        """The captured Inception search publishes TMDB 27205 — on 16 of its 18 items.

        The two id-less items are real: the indexer does not always fill
        ``tmdbid``. They must map to ``None`` (filter no-op), never to a guess.
        """
        client = _client(C411_DESCRIPTOR)
        client._transport.get.return_value = _load_xml("search-inception.xml")  # type: ignore[attr-defined]

        ids = [r.tmdb_id for r in client.search("Inception")]

        assert ids.count(27205) == 16
        assert ids.count(None) == 2

    def test_live_tv_capture_carries_the_show_id(self) -> None:
        """The captured tvsearch publishes the show's TMDB id (Breaking Bad = 1396)."""
        client = _client(C411_DESCRIPTOR)
        client._transport.get.return_value = _load_xml("tvsearch.xml")  # type: ignore[attr-defined]

        assert {r.tmdb_id for r in client.search("Breaking Bad", media_type="tv")} == {1396}


class TestDialectQuirks:
    """The two quirk flags select the field source — exclusively."""

    def test_category_source_follows_item_category_element(self) -> None:
        """attr-only dialect reads the attr; element dialect reads ``<category>``."""
        item = _item(category="7000")

        attr_dialect = _client(C411_DESCRIPTOR)
        attr_dialect._transport.get.return_value = _rss(item)  # type: ignore[attr-defined]
        assert attr_dialect.search("x")[0].category == "2030"

        element_dialect = _client(OTHER_DESCRIPTOR)
        element_dialect._transport.get.return_value = _rss(item)  # type: ignore[attr-defined]
        assert element_dialect.search("x")[0].category == "7000"

    def test_repeated_category_elements_take_the_first(self) -> None:
        """Newznab may repeat ``<category>``; the first usable value wins."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(_item(category=["5030", "5040"]))  # type: ignore[attr-defined]

        assert client.search("x")[0].category == "5030"

    def test_guid_with_xml_attributes_yields_its_text_only(self) -> None:
        """``<guid isPermaLink="true">`` decodes to a dict — only ``#text`` may surface.

        Live-observed on a since-removed tracker (2026-07-28): stringifying the node put
        ``"{'@isPermaLink': 'true', '#text': 'https://…'}"`` into ``tracker_id``.
        """
        permalink = "https://indexer.example/torrent/abc"
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _rss(  # type: ignore[attr-defined]
            _item(guid={"@isPermaLink": "true", "#text": permalink})
        )

        result = client.search("x")[0]

        assert result.tracker_id == permalink

    def test_attributed_guid_can_still_back_the_infohash(self) -> None:
        """A guid-as-infohash dialect that also sets XML attributes still resolves."""
        descriptor = replace(OTHER_DESCRIPTOR, guid_is_infohash=True)
        client = _client(descriptor)
        client._transport.get.return_value = _rss(  # type: ignore[attr-defined]
            _item(
                guid={"@isPermaLink": "false", "#text": "c" * 40},
                **{"torznab:attr": [{"@name": "seeders", "@value": "1"}]},
            )
        )

        assert client.search("x")[0].info_hash == "c" * 40

    def test_guid_backs_infohash_only_when_the_descriptor_says_so(self) -> None:
        """``guid_is_infohash`` decides whether ``<guid>`` may stand in for the attr."""
        item = _item(**{"torznab:attr": [{"@name": "seeders", "@value": "1"}]})

        guid_dialect = _client(C411_DESCRIPTOR)
        guid_dialect._transport.get.return_value = _rss(item)  # type: ignore[attr-defined]
        assert guid_dialect.search("x")[0].info_hash == "f" * 40

        opaque_guid_dialect = _client(OTHER_DESCRIPTOR)
        opaque_guid_dialect._transport.get.return_value = _rss(item)  # type: ignore[attr-defined]
        assert opaque_guid_dialect.search("x")[0].info_hash is None

    def test_infohash_attr_always_wins_over_guid(self) -> None:
        """When the indexer publishes an ``infohash`` attr, the quirk is irrelevant."""
        item = _item(**{"torznab:attr": [{"@name": "infohash", "@value": "a" * 40}]})

        for descriptor in (C411_DESCRIPTOR, OTHER_DESCRIPTOR):
            client = _client(descriptor)
            client._transport.get.return_value = _rss(item)  # type: ignore[attr-defined]
            assert client.search("x")[0].info_hash == "a" * 40

    def test_error_document_uses_the_descriptor_display_name(self) -> None:
        """A root ``<error/>`` with no description falls back to ``"<display_name> error"``."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = {"error": {"@code": "100"}}  # type: ignore[attr-defined]

        with pytest.raises(ApiError) as exc_info:
            client.search("x")

        assert exc_info.value.provider == "draupnirr"
        assert exc_info.value.http_status == 100
        assert exc_info.value.message == "Other error"

    def test_error_document_description_is_surfaced(self) -> None:
        """The live C411 auth-error capture parses the same way through the generic."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = _load_xml("error-auth.xml")  # type: ignore[attr-defined]

        with pytest.raises(ApiError) as exc_info:
            client.search("x")

        assert "Invalid API Key" in exc_info.value.message


class TestFailSoftContract:
    """Drift and network failures must stay swallowable by the registry."""

    @pytest.mark.parametrize(
        "drifted_response",
        [
            {"rss": "not-a-dict"},
            {"rss": {"channel": "not-a-dict"}},
            {"rss": {"channel": {"item": 42}}},
        ],
    )
    def test_malformed_payload_becomes_apierror(self, drifted_response: dict[str, Any]) -> None:
        """Parser drift surfaces as ApiError (the registry's swallow tuple), never raw."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.return_value = drifted_response  # type: ignore[attr-defined]

        with pytest.raises(ApiError) as exc_info:
            client.search("Inception")

        assert exc_info.value.provider == "draupnirr"
        assert exc_info.value.http_status == 0
        assert "shape drift" in exc_info.value.message

    def test_transport_timeout_propagates_as_requestexception(self) -> None:
        """A timeout is left as-is: the registry catches ``requests.RequestException``."""
        client = _client(OTHER_DESCRIPTOR)
        client._transport.get.side_effect = requests.Timeout("timed out")  # type: ignore[attr-defined]

        with pytest.raises(requests.Timeout):
            client.search("Inception")

    @pytest.mark.parametrize(
        "failure",
        [{"rss": "not-a-dict"}, requests.Timeout("timed out")],
        ids=["schema-drift", "timeout"],
    )
    def test_registry_survives_a_failing_torznab_tracker(self, failure: object) -> None:
        """End-to-end: a broken Torznab tracker never aborts the other trackers' results."""
        broken = _client(OTHER_DESCRIPTOR)
        if isinstance(failure, Exception):
            broken._transport.get.side_effect = failure  # type: ignore[attr-defined]
        else:
            broken._transport.get.return_value = failure  # type: ignore[attr-defined]

        registry = TrackerRegistry(
            trackers={"draupnirr": broken, "c411": _OkTracker("c411")},  # type: ignore[dict-item]
            priority=["draupnirr", "c411"],
            ranking=RankingConfig(min_seeders=0),
        )

        results = registry.search_candidates("Inception").results

        assert [r.provider for r in results] == ["c411"]


class TestAWebPageInPlaceOfTheFeed:
    """A maintenance or a login page served with HTTP 200 is an outage, never « nothing found »."""

    @staticmethod
    def _outcome(raw: Any) -> tuple[Any, list[tuple[str, str | None]]]:
        """Search through the registry an indexer whose transport answers *raw*, or raises it."""
        client = _client(C411_DESCRIPTOR)
        get = client._transport.get  # type: ignore[attr-defined]
        if isinstance(raw, Exception):
            get.side_effect = raw  # type: ignore[attr-defined]
        else:
            get.return_value = raw  # type: ignore[attr-defined]
        told: list[tuple[str, str | None]] = []
        registry = TrackerRegistry(
            {"c411": client}, ["c411"], RankingConfig(), on_outcome=lambda name, kind: told.append((name, kind))
        )
        return registry.search_candidates("Some Movie", MediaType.MOVIE), told

    @pytest.mark.parametrize(
        "page",
        [
            xmltodict.parse("<html><head><title>Maintenance</title></head><body><p>Back soon</p></body></html>"),
            {"maintenance": None},
            ExpatError("mismatched tag: line 1, column 60"),
        ],
        ids=["a well formed page", "another document", "a page that is no XML"],
    )
    def test_it_does_not_answer(self, page: Any) -> None:
        """The search is booked as failed, and the tracker as giving no answer, like a 503."""
        outcome, told = self._outcome(page)
        assert (outcome.results, outcome.errored_names) == ([], ["c411"])
        assert told == [("c411", "timeout")]

    @pytest.mark.parametrize("feed", ["<rss><channel/></rss>", "<rss><channel><title>x</title></channel></rss>"])
    def test_a_real_empty_feed_found_nothing(self, feed: str) -> None:
        """A feed with no item is an answer: nothing found, nothing failed."""
        outcome, told = self._outcome(xmltodict.parse(feed))
        assert (outcome.results, outcome.errored_names, told) == ([], [], [("c411", None)])

    def test_an_error_the_indexer_says_keeps_its_own_handling(self) -> None:
        """A torznab ``<error>`` is the tracker's answer: up, and refusing."""
        _, told = self._outcome(xmltodict.parse('<error code="201" description="Incorrect parameter"/>'))
        assert told == [("c411", "api")]

    @pytest.mark.parametrize("page", [{"html": {"body": "Back soon"}}, ExpatError("syntax error")])
    def test_the_probe_that_reads_the_categories_is_not_answered_either(self, page: Any) -> None:
        """What lifts a tracker's outage asks for its categories: a page does not lift it."""
        client = _client(C411_DESCRIPTOR)
        if isinstance(page, Exception):
            client._transport.get.side_effect = page  # type: ignore[attr-defined]
        else:
            client._transport.get.return_value = page  # type: ignore[attr-defined]
        with pytest.raises(ApiError) as caught:
            client.get_categories()
        assert caught.value.http_status == 503

"""Tests for C411 tracker client — api/tracker/c411.py.

Fixtures load real captures from docs/reference/_samples/c411/. Live samples
were taken 2026-05-07 against https://c411.org via Torznab/Newznab; api keys
are redacted.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
import xmltodict  # type: ignore[import-untyped]

from personalscraper.api._contracts import ApiError
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._contracts import AccountStatsReadable
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker.c411 import C411Client
from personalscraper.api.transport import _rate
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._rate import RateLimiter
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize

_SAMPLES = Path(__file__).resolve().parents[2] / "docs" / "reference" / "_samples" / "c411"


def _load_xml(name: str) -> dict[str, object]:
    """Load a captured XML sample and decode through xmltodict (matches HttpTransport)."""
    with (_SAMPLES / name).open() as f:
        return cast("dict[str, object]", xmltodict.parse(f.read()))


def _make_client() -> C411Client:
    """Build a C411Client with a mocked HttpTransport."""
    transport = MagicMock()
    return C411Client(transport)


class TestC411Policy:
    """C411Client.policy() builds a sensible TransportPolicy."""

    def test_policy_uses_query_apikey(self) -> None:
        """Torznab convention requires apikey in query (not header)."""
        policy = C411Client.policy("k")
        assert policy.provider_name == "c411"
        assert policy.base_url == "https://c411.org"
        assert isinstance(policy.auth, ApiKeyAuth)
        assert policy.auth._param == "apikey"
        assert policy.auth._location == "query"

    def test_policy_xml_response(self) -> None:
        """C411 returns XML — TransportPolicy must declare response_format='xml'."""
        policy = C411Client.policy("k")
        assert policy.response_format == "xml"

    def test_policy_paces_under_fifteen_queries_per_thirty_seconds(self) -> None:
        """Necessary, not sufficient: the window is 60 s (see the 60 s test below).

        Measured on prod 2026-12-14 03:10 Paris: at one query every 2 s, the 16th query gets
        « Rate limit exceeded. Retry in 29 seconds. », twice in one pass.
        """
        assert C411Client.policy("k").rate_limit.requests_per_second * 30 < 15

    def test_policy_admits_at_most_fifteen_calls_in_any_sixty_seconds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """C411 refuses the 16th call inside 60 s, so the pacing must never admit one.

        Measured on prod 2026-12-15: 15 calls 2.5 s apart, then « Retry in 22 seconds » on the
        16th at 37.6 s — the window closes 60 s after its first call, not 30 s. The real limiter
        runs on a fake clock fed the policy's own rate; every closed 60 s window is counted.
        """
        now = 1000.0
        stamps: list[float] = []

        def _sleep(seconds: float) -> None:
            nonlocal now
            now += seconds

        monkeypatch.setattr(_rate, "time", SimpleNamespace(monotonic=lambda: now, sleep=_sleep))
        limiter = RateLimiter(C411Client.policy("k").rate_limit.requests_per_second)
        for _ in range(120):
            limiter.acquire()
            stamps.append(now)

        busiest = max(sum(1 for later in stamps if first <= later <= first + 60.0) for first in stamps)
        assert busiest <= 15, f"{busiest} calls inside one 60 s window; C411 refuses the 16th"

    def test_required_creds(self) -> None:
        """REQUIRED_CREDS lists exactly C411_API_KEY."""
        assert C411Client.REQUIRED_CREDS == ["C411_API_KEY"]


class TestC411SearchAgainstLiveSamples:
    """C411Client.search() — fed with the captured live XML."""

    def test_search_parses_18_items(self) -> None:
        """Real Inception search returns 18 typed TrackerResult."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("search-inception.xml")  # type: ignore[attr-defined]

        results = client.search("Inception")

        assert len(results) == 18
        assert all(isinstance(r, TrackerResult) for r in results)
        assert all(r.provider == "c411" for r in results)

    def test_first_item_field_mapping(self) -> None:
        """First captured Inception item maps to expected TrackerResult fields.

        UNPINNED 2026-07-28, one field only: ``tmdb_id`` was ``None`` for c411
        until the generic Torznab client started mapping the ``tmdbid`` attr.
        The change restores the TMDB identity hard-filter (the anti-remake
        guard), which lost its only producer when a legacy tracker client was
        decommissioned.
        Every other assertion below is the untouched phase-1 pin.
        """
        client = _make_client()
        client._transport.get.return_value = _load_xml("search-inception.xml")  # type: ignore[attr-defined]

        first = client.search("Inception")[0]

        assert first.title.startswith("Inception.2010")
        assert first.tracker_id == "b08b70d0855318efa71aeccce0ae42b3e4493113"
        assert first.info_hash == "b08b70d0855318efa71aeccce0ae42b3e4493113"
        assert isinstance(first.size, ByteSize)
        assert first.size.bytes == 7_396_633_907
        assert first.seeders == 141
        assert first.leechers == 0  # peers == seeders → leechers clamped to 0
        assert first.category == "2030"
        assert first.is_freeleech is False
        assert first.is_silverleech is False
        assert first.tmdb_id == 27205  # unpinned field — real value from the capture
        assert isinstance(first.upload_date, datetime)
        assert first.upload_date.tzinfo == UTC
        assert first.upload_date.year == 2026

    def test_quality_fields_extracted_from_title(self) -> None:
        """The shared ``_quality`` parser extracts resolution/codec/audio from the title."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("search-inception.xml")  # type: ignore[attr-defined]

        first = client.search("Inception")[0]
        # Title: ...2160p.BluRay.4KLight.HDR.10bit.DTS.5.1.x265-QTZ
        assert first.resolution == "2160p"
        assert first.codec == "x265"
        assert first.audio == "DTS"
        assert first.source is not None and "bluray" in first.source.lower()

    def test_search_routes_movie_mediatype_to_t_movie(self) -> None:
        """media_type='movie' selects t=movie endpoint."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("movie-imdbid.xml")  # type: ignore[attr-defined]

        client.search("Inception", media_type="movie")

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["path"] == "/api"
        assert kwargs["params"]["t"] == "movie"

    def test_search_routes_tv_mediatype_to_tvsearch(self) -> None:
        """media_type='tv' selects t=tvsearch endpoint."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("tvsearch.xml")  # type: ignore[attr-defined]

        client.search("Breaking Bad", media_type="tv")

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["params"]["t"] == "tvsearch"

    def test_search_default_falls_back_to_t_search(self) -> None:
        """Unknown media_type falls back to general t=search."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("search-inception.xml")  # type: ignore[attr-defined]

        client.search("anything", media_type="other")

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["params"]["t"] == "search"

    def test_search_year_appended_to_query(self) -> None:
        """Year coalesces into the q parameter."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("search-empty.xml")  # type: ignore[attr-defined]

        client.search("Inception", year=2010)

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["params"]["q"] == "Inception 2010"

    def test_search_asks_for_the_most_the_indexer_serves(self) -> None:
        """C411 serves 25 rows unless asked for more: the season packs past them were never seen."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("search-empty.xml")  # type: ignore[attr-defined]

        client.search("Breaking Bad S05", media_type="tv")

        assert client._transport.get.call_args.kwargs["params"]["limit"] == 100  # type: ignore[attr-defined]

    def test_empty_response_returns_empty_list(self) -> None:
        """Channel with no <item> children returns []."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("search-empty.xml")  # type: ignore[attr-defined]

        assert client.search("zzzz_no_match_xyz") == []

    def test_auth_error_raises_tracker_auth_error(self) -> None:
        """The live ``<error code="100"/>`` capture raises the AUTH subclass (D4).

        UNPINNED from ``ApiError`` deliberately. ``pytest.raises(ApiError)``
        would still pass — :exc:`TrackerAuthError` is a subclass — and that is
        exactly the problem: the base assertion cannot tell whether a broken
        passkey is classified as permanent or as a generic outage, which is the
        single input that decides between the terminal ``tracker_auth`` verdict
        and retrying an unfixable failure forever. The EXACT type is the
        contract here, so the test names it.
        """
        client = _make_client()
        client._transport.get.return_value = _load_xml("error-auth.xml")  # type: ignore[attr-defined]

        with pytest.raises(TrackerAuthError) as exc_info:
            client.search("anything")

        err = exc_info.value
        assert err.provider == "c411"
        assert err.http_status == 100  # @code from <error/>
        assert "Invalid API Key" in err.message


class TestC411Categories:
    """C411Client.get_categories() — fed with the captured caps XML."""

    def test_categories_indexed_by_description(self) -> None:
        """Categories key by description (canonical), value is Newznab id.

        Note: descriptions are unique only **within a parent**, not globally.
        E.g. "Applications" appears as both a top-level category (id=4000)
        and a subcat under "GPS" (id=4060), which is keyed with its parent.
        """
        client = _make_client()
        client._transport.get.return_value = _load_xml("caps.xml")  # type: ignore[attr-defined]

        cats = client.get_categories()

        # Globally-unique top-level descriptions
        assert cats["Films & Vidéos"] == "2000"
        assert cats["Audio"] == "3000"
        # Globally-unique subcat descriptions
        assert cats["Animation"] == "2060"  # Movies/Anime
        assert cats["Film"] == "2030"  # Movies/Foreign
        assert cats["Série TV"] == "5000"  # TV
        assert cats["Documentaire"] == "2070"
        # Many descriptions exist (~50+ entries in real caps tree)
        assert len(cats) > 30

    def test_categories_endpoint_invocation(self) -> None:
        """get_categories() hits /api?t=caps."""
        client = _make_client()
        client._transport.get.return_value = _load_xml("caps.xml")  # type: ignore[attr-defined]

        client.get_categories()

        kwargs = client._transport.get.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["path"] == "/api"
        assert kwargs["params"]["t"] == "caps"


class TestC411InternalShape:
    """Edge cases that don't need a full sample to verify."""

    def test_torznab_attr_single_dict_handled(self) -> None:
        """Xmltodict returns a single dict (not a list) when only one attr present."""
        client = _make_client()
        client._transport.get.return_value = {  # type: ignore[attr-defined]
            "rss": {
                "channel": {
                    "item": {
                        "title": "Solo.attr.test.1080p.x264-FOO",
                        "guid": "abc123",
                        "pubDate": "Tue, 13 Jan 2026 13:35:54 +0000",
                        "size": "1000",
                        "torznab:attr": {"@name": "seeders", "@value": "5"},
                    },
                },
            },
        }
        results = client.search("anything")
        assert len(results) == 1
        assert results[0].seeders == 5

    def test_freeleech_factor_zero(self) -> None:
        """downloadvolumefactor=0 marks the result as freeleech."""
        client = _make_client()
        client._transport.get.return_value = {  # type: ignore[attr-defined]
            "rss": {
                "channel": {
                    "item": {
                        "title": "Free.movie.1080p.x264-FREE",
                        "guid": "h1",
                        "pubDate": "Tue, 13 Jan 2026 13:35:54 +0000",
                        "size": "1000",
                        "torznab:attr": [
                            {"@name": "seeders", "@value": "10"},
                            {"@name": "peers", "@value": "10"},
                            {"@name": "downloadvolumefactor", "@value": "0"},
                        ],
                    },
                },
            },
        }
        r = client.search("anything")[0]
        assert r.is_freeleech is True
        assert r.is_silverleech is False

    def test_silver_leech_factor_half(self) -> None:
        """downloadvolumefactor=0.5 marks the result as silver-leech."""
        client = _make_client()
        client._transport.get.return_value = {  # type: ignore[attr-defined]
            "rss": {
                "channel": {
                    "item": {
                        "title": "Silver.movie.720p.x264-HALF",
                        "guid": "h2",
                        "pubDate": "Tue, 13 Jan 2026 13:35:54 +0000",
                        "size": "1000",
                        "torznab:attr": [
                            {"@name": "seeders", "@value": "5"},
                            {"@name": "peers", "@value": "8"},
                            {"@name": "downloadvolumefactor", "@value": "0.5"},
                        ],
                    },
                },
            },
        }
        r = client.search("anything")[0]
        assert r.is_silverleech is True
        assert r.is_freeleech is False
        assert r.leechers == 3  # peers - seeders = 8 - 5


def _profile(uploaded: int = 5604932321280, downloaded: int = 3244847792128) -> dict[str, Any]:
    """Return the example answer of C411's profile guide (``docs/reference/c411-api.md``), *totals* as given.

    Args:
        uploaded: ``transfer.uploaded.total``, in bytes.
        downloaded: ``transfer.downloaded.total``, in bytes.

    Returns:
        A fresh copy of the answer.
    """
    return {
        "id": 48213,
        "username": "membre",
        "avatarUrl": "/avatars/48213.webp",
        "memberSince": "2025-03-14T09:12:44.000Z",
        "level": {"level": 37, "xp": 18420, "xpIntoLevel": 310, "xpToNextLevel": 239},
        "class": None,
        "team": {"name": "Example Team", "slug": "example-team", "tag": "EXT", "role": "member"},
        "zen": {"balance": 1840, "totalEarned": 12650, "totalSpent": 10810},
        "transfer": {
            "uploaded": {"actual": 5497558138880, "credit": 107374182400, "total": uploaded},
            "downloaded": {"actual": 3298534883328, "credit": 53687091200, "total": downloaded},
        },
        "download": {"allowed": True, "blockedReason": None},
        "freeleech": {"active": True, "sources": ["campaign"]},
        "silverLeech": False,
        "leechBonuses": [],
    }


def _account_client(answer: Any) -> C411Client:
    """Build a client whose mocked transport answers *answer* to the account call, or raises it.

    Args:
        answer: The decoded body, or the exception the transport raises.

    Returns:
        The client.
    """
    client = _make_client()
    call = client._transport.get_json_with_header_key  # type: ignore[attr-defined]
    if isinstance(answer, Exception):
        call.side_effect = answer
    else:
        call.return_value = answer
    return client


class TestC411AccountStats:
    """``account_stats()`` reads ``GET /api/user/profile``; the ratio is the site's own formula."""

    def test_claims_account_stats(self) -> None:
        """The profile endpoint is documented: the client reads the account's figures."""
        assert isinstance(_make_client(), AccountStatsReadable)

    def test_account_stats_are_the_published_totals_in_bytes(self) -> None:
        """The volumes are the two ``total`` fields, credit included, never the ``actual`` ones."""
        stats = _account_client(_profile()).account_stats()

        assert stats.provider == "c411"
        assert stats.uploaded == ByteSize.parse(5604932321280)
        assert stats.downloaded == ByteSize.parse(3244847792128)
        assert stats.hnr_count is None
        assert stats.observed_at > 0

    def test_account_stats_carry_the_zen_balance_and_the_zen_ever_earned(self) -> None:
        """The balance falls when Zen is spent; the total earned does not, so both are kept."""
        stats = _account_client(_profile()).account_stats()

        assert stats.bonus == 1840.0
        assert stats.bonus_earned == 12650.0
        assert stats.bonus_per_hour is None

    @pytest.mark.parametrize("zen", [None, {}, {"balance": None}, "?", {"balance": "?"}, {"balance": True}])
    def test_account_stats_without_a_zen_balance_leaves_it_absent(self, zen: object) -> None:
        """An unread balance is absent, never 0, and never costs the ratio."""
        stats = _account_client({**_profile(), "zen": zen}).account_stats()

        assert stats.bonus is None
        assert stats.bonus_earned is None
        assert stats.ratio is not None

    def test_account_stats_ratio_is_the_total_uploaded_over_the_total_downloaded(self) -> None:
        """C411 publishes no ratio field: its site divides the two totals, and so does the client."""
        stats = _account_client(_profile()).account_stats()

        assert stats.ratio == 5604932321280 / 3244847792128
        assert stats.infinite is False

    @pytest.mark.parametrize("uploaded", [5604932321280, 0], ids=["uploaded", "nothing-yet"])
    def test_account_stats_nothing_downloaded_is_infinite(self, uploaded: int) -> None:
        """A total download of 0 has no quotient: infinite, and no figure."""
        stats = _account_client(_profile(uploaded=uploaded, downloaded=0)).account_stats()

        assert stats.ratio is None
        assert stats.infinite is True

    @pytest.mark.parametrize("direction", ["uploaded", "downloaded"])
    def test_account_stats_missing_total_is_shape_drift(self, direction: str) -> None:
        """A missing total is an operational error, never read as 0."""
        answer = _profile()
        del answer["transfer"][direction]["total"]

        with pytest.raises(ApiError) as exc_info:
            _account_client(answer).account_stats()

        assert not isinstance(exc_info.value, TrackerAuthError)

    def test_account_stats_sends_the_key_as_a_bearer_header_only(self) -> None:
        """The XML client asks the JSON profile with the key in ``Authorization``, and in no URL."""
        client = C411Client.from_env(
            env={"C411_API_KEY": "secret"},
            event_bus=EventBus(),
            required=["C411_API_KEY"],
            provider_cfg=MagicMock(),
        )
        request = MagicMock(return_value=MagicMock(ok=True, status_code=200, json=lambda: _profile()))
        client._open_transport._session.request = request  # type: ignore[method-assign]

        client.account_stats()

        assert request.call_args.args == ("GET", "https://c411.org/api/user/profile")
        assert request.call_args.kwargs["headers"] == {"Authorization": "Bearer secret"}
        assert not request.call_args.kwargs["params"]

    def test_account_stats_401_is_an_auth_error(self) -> None:
        """401 is a key absent or invalid."""
        client = _account_client(ApiError(provider="c411", http_status=401, message="refused"))

        with pytest.raises(TrackerAuthError):
            client.account_stats()

    def test_account_stats_403_is_a_missing_scope_not_a_refused_identifier(self) -> None:
        """403 is a working key without the profile scope: it still searches, so no auth error is raised."""
        client = _account_client(ApiError(provider="c411", http_status=403, message="refused"))

        with pytest.raises(ApiError) as exc_info:
            client.account_stats()

        assert not isinstance(exc_info.value, TrackerAuthError)
        assert exc_info.value.http_status == 403
        assert exc_info.value.message == "the key lacks the profile scope"

    @pytest.mark.parametrize(
        "failure",
        [ApiError(provider="c411", http_status=429, message="slow down"), ValueError("not JSON")],
        ids=["rate-limited", "not-json"],
    )
    def test_account_stats_other_failures_are_api_errors(self, failure: Exception) -> None:
        """A limit reached or an unreadable body is the family's ``ApiError``, not an auth failure."""
        with pytest.raises(ApiError) as exc_info:
            _account_client(failure).account_stats()

        assert not isinstance(exc_info.value, TrackerAuthError)


def test_get_categories_keeps_every_label_that_repeats_under_two_parents() -> None:
    """Nothing of the captured tree is lost: a repeated sub-category label carries its parent's."""
    client = _make_client()
    caps = _load_xml("caps.xml")
    client._transport.get.return_value = caps  # type: ignore[attr-defined]
    tree = cast("dict[str, Any]", caps)["caps"]["categories"]["category"]
    entries = len(tree) + sum(len(category["subcat"]) for category in tree)

    cats = client.get_categories()

    assert len(cats) == entries
    # Two sub-categories under two parents, two ids.
    assert cats["Applications > Linux"] == "4030"
    assert cats["Jeux Vidéo > Linux"] == "4050"
    # A top-level category keeps its bare label; the sub-category repeating it is qualified.
    assert cats["Audio"] == "3000"
    assert cats["Ebook > Audio"] == "3030"
    assert cats["Applications"] == "4000"
    assert cats["GPS > Applications"] == "4060"
    # A label of one parent only stays bare.
    assert cats["Film"] == "2030"

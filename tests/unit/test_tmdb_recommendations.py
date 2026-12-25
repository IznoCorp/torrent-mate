"""Unit tests for TMDB's suggestion reads: recommendations (row 924), a show's ids, a title's card (rows 941, 942).

TMDB is the suggestions deck's second source, and gives each card its localized title and poster. The transport is
a fake (no HTTP); the titles are invented.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._base import Recommendation, TitleCard
from personalscraper.api.metadata._contracts import RecommendationProvider
from personalscraper.api.metadata._tmdb_parsers import parse_recommendations, parse_title_card
from personalscraper.api.metadata.tmdb import TMDBClient

_MOVIE_PAGE: dict[str, Any] = {
    "page": 1,
    "total_pages": 2,
    "results": [
        {
            "id": 101,
            "title": "Harbor of Quiet Lamps",
            "release_date": "2019-03-14",
            "media_type": "movie",
            "poster_path": "/harbor.jpg",
        },
        {"id": 102, "title": "Slow Orbit Ninety", "release_date": "", "media_type": "movie", "poster_path": None},
    ],
}

_TV_PAGE: dict[str, Any] = {
    "page": 1,
    "results": [{"id": 201, "name": "Canal Watchkeepers Unit", "first_air_date": "2021-09-01"}],
}


def _client(answer: object, language: str = "fr-FR") -> tuple[TMDBClient, MagicMock]:
    """Build a client over a fake transport answering ``answer``.

    Args:
        answer: What the transport's ``get`` returns, or the exception it raises.
        language: The metadata language the client is configured with.

    Returns:
        The client and its transport.
    """
    transport = MagicMock()
    if isinstance(answer, Exception):
        transport.get.side_effect = answer
    else:
        transport.get.return_value = answer
    return TMDBClient(transport=transport, language=language), transport


class TestGetRecommendations:
    """``TMDBClient.get_recommendations``: one call, typed results, failures raised."""

    def test_satisfies_the_recommendation_port(self) -> None:
        """The client is a ``RecommendationProvider`` (the refresh asks it through the registry)."""
        client, _ = _client({})
        assert isinstance(client, RecommendationProvider)

    def test_asks_the_recommendations_of_a_movie_page_one_in_the_client_language(self) -> None:
        """One call: ``/movie/{id}/recommendations``, page 1, the client's language."""
        client, transport = _client(_MOVIE_PAGE)
        client.get_recommendations("603", MediaType.MOVIE)
        transport.get.assert_called_once_with("/movie/603/recommendations", params={"language": "fr-FR", "page": 1})

    def test_asks_the_recommendations_of_a_show(self) -> None:
        """A show's recommendations are asked under ``/tv``."""
        client, transport = _client(_TV_PAGE)
        client.get_recommendations("1399", MediaType.TV)
        assert transport.get.call_args.args[0] == "/tv/1399/recommendations"

    def test_maps_a_movie_page(self) -> None:
        """Each result becomes a TMDB recommendation numbered by its TMDB id; a missing date gives no year."""
        client, _ = _client(_MOVIE_PAGE)
        assert client.get_recommendations("603", MediaType.MOVIE) == [
            Recommendation(
                provider="tmdb",
                provider_id="101",
                title="Harbor of Quiet Lamps",
                year=2019,
                poster="https://image.tmdb.org/t/p/w500/harbor.jpg",
            ),
            Recommendation(provider="tmdb", provider_id="102", title="Slow Orbit Ninety", year=None),
        ]

    def test_maps_a_show_page_by_its_name_and_first_air_date(self) -> None:
        """A show's title is its ``name``, its year its first air date's."""
        client, _ = _client(_TV_PAGE)
        assert client.get_recommendations("1399", MediaType.TV) == [
            Recommendation(
                provider="tmdb",
                provider_id="201",
                title="Canal Watchkeepers Unit",
                year=2021,
                media_type=MediaType.TV,
            )
        ]

    def test_a_refusal_is_raised_not_swallowed(self) -> None:
        """A refused call reaches the refresh, which tells it from an answer with nothing in it."""
        client, _ = _client(ApiError(provider="tmdb", http_status=401, message="Invalid API key"))
        with pytest.raises(ApiError) as caught:
            client.get_recommendations("603", MediaType.MOVIE)
        assert caught.value.http_status == 401

    def test_an_outage_is_raised_not_swallowed(self) -> None:
        """A failure without a status (a lost connection) is raised as well."""
        client, _ = _client(ConnectionError("reset"))
        with pytest.raises(ConnectionError):
            client.get_recommendations("603", MediaType.MOVIE)

    @pytest.mark.parametrize("answer", ["<html>maintenance</html>", [{"id": 1}]])
    def test_a_body_that_is_no_object_is_a_failure(self, answer: object) -> None:
        """TMDB answering something else than a JSON object is a failure, never an empty answer."""
        client, _ = _client(answer)
        with pytest.raises(ApiError) as caught:
            client.get_recommendations("603", MediaType.MOVIE)
        assert caught.value.provider == "tmdb"
        assert caught.value.http_status == 0


class TestParseRecommendations:
    """``parse_recommendations``: the page's shapes."""

    def test_an_empty_page_gives_none(self) -> None:
        """A seed TMDB recommends nothing beside answers an empty list."""
        assert parse_recommendations({"page": 1, "results": []}, "tmdb", MediaType.MOVIE) == []

    def test_a_page_without_results_gives_none(self) -> None:
        """A body without ``results`` (or a null one) answers an empty list."""
        assert parse_recommendations({"page": 1, "results": None}, "tmdb", MediaType.MOVIE) == []
        assert parse_recommendations({}, "tmdb", MediaType.MOVIE) == []

    def test_an_item_without_id_is_left_out(self) -> None:
        """The deck addresses a card by its id: an item without one (or no object) is skipped."""
        raw = {
            "results": [{"title": "No Number"}, {"id": None, "title": "Null One"}, "junk", {"id": 7, "title": "Seven"}]
        }
        assert [r.provider_id for r in parse_recommendations(raw, "tmdb", MediaType.MOVIE)] == ["7"]

    def test_no_external_id_comes_beside_the_tmdb_one(self) -> None:
        """TMDB's recommendations carry its own id alone: ``external_ids`` stays empty."""
        (rec,) = parse_recommendations({"results": [{"id": 9, "title": "Nine"}]}, "tmdb", MediaType.MOVIE)
        assert rec.external_ids == {}

    def test_a_malformed_date_gives_no_year(self) -> None:
        """A date TMDB filled with something else than a year gives no year, never an error."""
        raw = {"results": [{"id": 3, "title": "Three", "release_date": "soon"}, {"id": 4, "title": "Four"}]}
        assert [r.year for r in parse_recommendations(raw, "tmdb", MediaType.MOVIE)] == [None, None]

    def test_a_null_title_gives_an_empty_one(self) -> None:
        """A null title is an empty one: the refresh leaves such a card out of the deck."""
        (rec,) = parse_recommendations({"results": [{"id": 5, "title": None}]}, "tmdb", MediaType.MOVIE)
        assert rec.title == ""


class TestGetExternalIds:
    """``TMDBClient.get_external_ids``: the ids a show card is completed with before the owned check."""

    def test_asks_the_show_external_ids_once(self) -> None:
        """One call: ``/tv/{id}/external_ids``."""
        client, transport = _client({"id": 201, "tvdb_id": 70001, "imdb_id": "tt7000001"})
        client.get_external_ids(201)
        transport.get.assert_called_once_with("/tv/201/external_ids")

    def test_maps_tvdb_as_text_and_imdb(self) -> None:
        """TMDB's integer ``tvdb_id`` becomes text, as the deck's ``external_ids`` hold it."""
        client, _ = _client({"id": 201, "tvdb_id": 70001, "imdb_id": "tt7000001", "wikidata_id": "Q1"})
        assert client.get_external_ids("201") == {"tvdb": "70001", "imdb": "tt7000001"}

    @pytest.mark.parametrize(
        "body",
        [
            {"id": 201},
            {"id": 201, "tvdb_id": None, "imdb_id": None},
            {"id": 201, "tvdb_id": 0, "imdb_id": ""},
            {"id": 201, "tvdb_id": "70001", "imdb_id": "7000001"},
            {"id": 201, "tvdb_id": True},
        ],
    )
    def test_an_id_tmdb_does_not_know_is_absent(self, body: dict[str, Any]) -> None:
        """An absent, null, zero or malformed id is left out: an answer, not a failure."""
        client, _ = _client(body)
        assert client.get_external_ids(201) == {}

    def test_a_failure_is_raised(self) -> None:
        """A failed call reaches the refresh, which then leaves the card out of the deck."""
        client, _ = _client(ApiError(provider="tmdb", http_status=503, message="unavailable"))
        with pytest.raises(ApiError):
            client.get_external_ids(201)

    def test_a_body_that_is_no_object_is_a_failure(self) -> None:
        """A body that is no JSON object is a failure, never « TMDB knows no id »."""
        client, _ = _client("<html>maintenance</html>")
        with pytest.raises(ApiError):
            client.get_external_ids(201)


_TV_CARD: dict[str, Any] = {
    "id": 201,
    "name": "Wardens of the Canal",
    "poster_path": "/canal.jpg",
    "external_ids": {"tvdb_id": 70001, "imdb_id": "tt7000001"},
}


class TestGetTitleCard:
    """``TMDBClient.get_title_card``: one call per card, in the configured language; failures raised."""

    def test_asks_a_movie_in_the_client_language(self) -> None:
        """A film: ``/movie/{id}`` in the client's language, nothing appended."""
        client, transport = _client({"id": 101, "title": "Lamps of the Harbor"})
        client.get_title_card("101", MediaType.MOVIE)
        transport.get.assert_called_once_with("/movie/101", params={"language": "fr-FR"})

    def test_asks_a_show_with_its_external_ids_in_the_same_call(self) -> None:
        """A show: ``/tv/{id}`` with ``external_ids`` appended — its TVDB id comes in the same call."""
        client, transport = _client(_TV_CARD)
        client.get_title_card("201", MediaType.TV)
        transport.get.assert_called_once_with(
            "/tv/201", params={"language": "fr-FR", "append_to_response": "external_ids"}
        )

    def test_maps_a_show_card(self) -> None:
        """The localized name, the poster at the deck's size, the appended ids."""
        client, _ = _client(_TV_CARD)
        assert client.get_title_card("201", MediaType.TV) == TitleCard(
            title="Wardens of the Canal",
            poster="https://image.tmdb.org/t/p/w500/canal.jpg",
            external_ids={"tvdb": "70001", "imdb": "tt7000001"},
        )

    @pytest.mark.parametrize("status", [404, 429, 503])
    def test_a_failure_is_raised_404_included(self, status: int) -> None:
        """The refresh tells « TMDB knows no such id » (404) from an outage by the status this raises."""
        client, _ = _client(ApiError(provider="tmdb", http_status=status, message="x"))
        with pytest.raises(ApiError) as caught:
            client.get_title_card("201", MediaType.TV)
        assert caught.value.http_status == status

    def test_a_body_that_is_no_object_is_a_failure(self) -> None:
        """A body that is no JSON object is a failure (status 0), never an empty card."""
        client, _ = _client("<html>maintenance</html>")
        with pytest.raises(ApiError) as caught:
            client.get_title_card("101", MediaType.MOVIE)
        assert caught.value.http_status == 0


class TestParseTitleCard:
    """``parse_title_card``: the details body's shapes."""

    def test_a_film_title_is_its_title_and_carries_no_ids(self) -> None:
        """A film's title is ``title``; with nothing appended, no ids."""
        card = parse_title_card({"title": "Lamps of the Harbor", "name": "ignored"}, MediaType.MOVIE)
        assert card == TitleCard(title="Lamps of the Harbor")

    def test_no_title_and_no_poster_give_empty_ones(self) -> None:
        """A null title is empty (the refresh then keeps the provider's), a missing poster is None."""
        assert parse_title_card({"name": None, "poster_path": None}, MediaType.TV) == TitleCard(title="")

    def test_a_malformed_appended_block_gives_no_ids(self) -> None:
        """An ``external_ids`` that is no object gives no id, never an error."""
        assert parse_title_card({"name": "N", "external_ids": "junk"}, MediaType.TV).external_ids == {}


class TestConfiguredLanguage:
    """The language asked is the configured metadata language, never a constant (rows 924, 942)."""

    #: A configured language that is not the client's default, so a constant « fr-FR » cannot pass for it.
    _LANGUAGE = "de-DE"

    def test_recommendations_are_asked_in_the_configured_language(self) -> None:
        """A client configured in German asks TMDB's recommendations in German."""
        client, transport = _client(_MOVIE_PAGE, language=self._LANGUAGE)
        client.get_recommendations("603", MediaType.MOVIE)
        assert transport.get.call_args.kwargs["params"]["language"] == self._LANGUAGE

    @pytest.mark.parametrize("media_type", [MediaType.MOVIE, MediaType.TV])
    def test_a_title_card_is_asked_in_the_configured_language(self, media_type: MediaType) -> None:
        """A client configured in German asks a film's and a show's card in German."""
        client, transport = _client(_TV_CARD, language=self._LANGUAGE)
        client.get_title_card("201", media_type)
        assert transport.get.call_args.kwargs["params"]["language"] == self._LANGUAGE

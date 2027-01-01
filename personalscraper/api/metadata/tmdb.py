"""TMDB metadata provider.

Implements MetadataClient + MetadataProvider Protocol. All HTTP calls go
through HttpTransport consuming a TransportPolicy. Returns typed models
from _base.py via _tmdb_parsers.py. Zero untyped dicts in public signatures.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, ClassVar, Literal

import requests
from rapidfuzz import fuzz

from personalscraper.api._contracts import ApiError, CircuitOpenError, MediaType, ProviderName
from personalscraper.api.metadata._base import (
    ArtworkItem,
    EpisodeInfo,
    MediaDetails,
    MetadataClient,
    Recommendation,
    SearchResult,
    SeasonDetails,
    TitleCard,
    Video,
)
from personalscraper.api.metadata._contracts import (
    ArtworkProvider,
    EpisodeFetcher,
    KeywordProvider,
    MovieDetailsProvider,
    RecommendationProvider,
    Searchable,
    TvDetailsProvider,
    VideoProvider,
)
from personalscraper.api.metadata._tmdb_explore import TmdbExploreReads
from personalscraper.api.metadata._tmdb_parsers import (
    lacks_latin_names,
    parse_artwork,
    parse_external_ids,
    parse_keywords,
    parse_media_details,
    parse_recommendations,
    parse_search_result,
    parse_season_details,
    parse_title_card,
    parse_titles,
    parse_video,
    spell_in_latin,
)
from personalscraper.api.transport._auth import BearerAuth
from personalscraper.api.transport._policy import (
    CircuitPolicy,
    RateLimitPolicy,
    RetryPolicy,
    TransportPolicy,
)
from personalscraper.core.trailer_title import french_of
from personalscraper.logger import get_logger
from personalscraper.text_utils import media_processor

if TYPE_CHECKING:
    from personalscraper.api.transport._http import HttpTransport

log = get_logger("api.tmdb")

# TMDB-specific defaults
_DEFAULT_CIRCUIT = CircuitPolicy(failure_threshold=5, cooldown_seconds=300.0)
_DEFAULT_RATE = RateLimitPolicy(requests_per_second=40.0)
_DEFAULT_RETRY = RetryPolicy(max_attempts=4)

#: How many seasons TMDB appends to one show's answer, and how many such calls are made of one show.
_APPENDED_SEASONS = 20
_WHOLE_SHOW_CALLS = 5

#: The language a person's name is asked in when the client's own answer gives it in another script than Latin.
_LATIN_NAMES_LANGUAGE = "en-US"

# Minimum rapidfuzz WRatio (0-100) between the expected title and a title TMDB holds for the series
# for ``TMDBClient.validate_id`` to confirm a cross-referenced id: the scraper's auto-accept bar
# (``HIGH_CONFIDENCE`` 0.8 in ``scraper/_match_score.py``, not imported: the API layer never imports the scraper),
# the same bar ``TVDBClient.validate_id`` applies.
_TITLE_CONFIRM_SCORE = 80.0


class TMDBClient(
    MetadataClient,
    TmdbExploreReads,
    Searchable,
    MovieDetailsProvider,
    TvDetailsProvider,
    EpisodeFetcher,
    ArtworkProvider,
    KeywordProvider,
    VideoProvider,
    RecommendationProvider,
):
    """TMDB API v3 metadata provider.

    Authentication via Bearer token (API Read Access Token).
    All HTTP calls go through HttpTransport, which enforces retry,
    circuit breaker, and rate limiting uniformly.

    Composes the atomic capability protocols from
    :mod:`personalscraper.api.metadata._contracts`: :class:`Searchable`,
    :class:`MovieDetailsProvider`, :class:`TvDetailsProvider`,
    :class:`EpisodeFetcher`, :class:`ArtworkProvider`,
    :class:`KeywordProvider`, :class:`VideoProvider`,
    :class:`RecommendationProvider` (the suggestions deck's second source,
    row 924). Does *not* compose :class:`IDValidator` (cross-provider ID
    validation flows through :mod:`personalscraper.scraper._xref`, not
    through Protocol methods on the TMDB facade).
    """

    REQUIRED_CREDS: ClassVar[list[str]] = ["TMDB_API_KEY"]
    provider_name: ClassVar[str] = "tmdb"

    def __init__(
        self,
        transport: HttpTransport,
        *,
        language: str = "fr-FR",
        fallback_language: str = "en-US",
        prefer_local_title: bool = True,
    ) -> None:
        """Initialize the TMDB client.

        Args:
            transport: HttpTransport pre-configured with TMDB policy.
            language: Default language for API queries.
            fallback_language: Fallback when primary language returns empty results.
            prefer_local_title: Use localized titles when available.
        """
        super().__init__(transport, language=language)
        self._fallback_language = fallback_language
        self._prefer_local_title = prefer_local_title

    @property
    def circuit(self) -> Any:  # CircuitBreaker, but avoid circular import
        """Expose the underlying circuit breaker for external consumers."""
        return self._transport._circuit

    @classmethod
    def policy(
        cls,
        api_key: str,
        *,
        circuit: CircuitPolicy | None = None,
        retry: RetryPolicy | None = None,
    ) -> TransportPolicy:
        """Build the TransportPolicy for TMDB.

        Args:
            api_key: TMDB API Read Access Token (Bearer token).
            circuit: Optional custom CircuitPolicy override.
            retry: Optional custom RetryPolicy override. The default retries a
                dead host up to ``max_attempts`` times with backoff, which is
                right for a background pipeline step and wrong inside a web
                request — a caller that must answer a user bounds it here (D1)
                instead of mutating the built client's private policy.

        Returns:
            A TransportPolicy configured for TMDB.
        """
        return TransportPolicy(
            provider_name=ProviderName.TMDB,
            base_url="https://api.themoviedb.org/3",
            auth=BearerAuth(api_key),
            timeout_seconds=10.0,
            retry=retry if retry is not None else _DEFAULT_RETRY,
            circuit=circuit if circuit is not None else _DEFAULT_CIRCUIT,
            rate_limit=_DEFAULT_RATE,
            visible_text=True,
        )

    # -- Protocol: search ---------------------------------------------------

    def search(
        self,
        title: str,
        year: int | None = None,
        media_type: MediaType = MediaType.MOVIE,
    ) -> list[SearchResult]:
        """Search for a movie or TV show by title.

        Args:
            title: Search query.
            year: Optional release/first-air year filter.
            media_type: "movie" or "tv".

        Returns:
            List of SearchResult, sorted by TMDB relevance.
        """
        if media_type == "tv":
            return self.search_tv(title, year=year)
        return self.search_movie(title, year=year)

    # -- TMDB-specific: movie search ----------------------------------------

    def search_movie(
        self,
        title: str,
        year: int | None = None,
        *,
        language: str | None = None,
        max_pages: int = 5,
    ) -> list[SearchResult]:
        """Search TMDB for movies.

        Args:
            title: Movie title to search for.
            year: Optional release year filter.
            language: Override default language.
            max_pages: Max pages to fetch (20 results/page).

        Returns:
            List of SearchResult, sorted by TMDB relevance.
        """
        params: dict[str, object] = {
            "query": title,
            "language": language or self._language,
        }
        if year is not None:
            params["year"] = year
        return self._search_paginated("/search/movie", params, max_pages)

    def search_tv(
        self,
        title: str,
        year: int | None = None,
        *,
        language: str | None = None,
        max_pages: int = 5,
    ) -> list[SearchResult]:
        """Search TMDB for TV shows.

        Args:
            title: Show title to search for.
            year: Optional first-air year filter.
            language: Override default language.
            max_pages: Max pages to fetch (20 results/page).

        Returns:
            List of SearchResult, sorted by TMDB relevance.
        """
        params: dict[str, object] = {
            "query": title,
            "language": language or self._language,
        }
        if year is not None:
            params["first_air_date_year"] = year
        return self._search_paginated("/search/tv", params, max_pages)

    def search_multi(self, title: str) -> list[SearchResult]:
        """Search TMDB's films and shows in ONE call, the first page only.

        Args:
            title: Title to search for.

        Returns:
            List of SearchResult, films and shows mixed, sorted by TMDB relevance; the people it answers are left out.
        """
        params: dict[str, object] = {
            "query": unicodedata.normalize("NFC", title),
            "language": self._language,
            "page": 1,
        }
        raw = self._transport.get("/search/multi", params=params)
        rows = raw.get("results") or [] if isinstance(raw, dict) else []
        return [parse_search_result(row, "tmdb") for row in rows if row.get("media_type") in ("movie", "tv")]

    # -- TMDB-specific: details ---------------------------------------------

    def get_movie(self, movie_id: str | int) -> MediaDetails:
        """Fetch full movie details with artwork, videos, keywords.

        Args:
            movie_id: TMDB movie ID (``int`` for direct TMDB calls,
                ``str`` to satisfy the :class:`MovieDetailsProvider`
                Protocol signature).

        Returns:
            Populated MediaDetails.
        """
        params: dict[str, object] = {
            "language": self._language,
            "append_to_response": "videos,images,keywords,external_ids,credits",
            "include_image_language": f"{self._language},{self._fallback_language},en,null",
            "include_video_language": ",".join(self._video_languages()),
        }
        raw = self._transport.get(f"/movie/{movie_id}", params=params)
        if not isinstance(raw, dict):
            raise TypeError(f"Expected dict response, got {type(raw).__name__}")
        self._name_in_latin(raw, f"/movie/{movie_id}", "credits")
        self._own_language_first(raw)
        return parse_media_details(raw, "tmdb")

    def get_tv(self, tv_id: str | int) -> MediaDetails:
        """Fetch full TV show details with artwork, videos, keywords.

        Args:
            tv_id: TMDB TV show ID (``int`` for direct TMDB calls,
                ``str`` to satisfy the :class:`TvDetailsProvider`
                Protocol signature).

        Returns:
            Populated MediaDetails.
        """
        params: dict[str, object] = {
            "language": self._language,
            "append_to_response": "videos,images,keywords,external_ids,aggregate_credits",
            "include_image_language": f"{self._language},{self._fallback_language},en,null",
            "include_video_language": ",".join(self._video_languages()),
        }
        raw = self._transport.get(f"/tv/{tv_id}", params=params)
        if not isinstance(raw, dict):
            raise TypeError(f"Expected dict response, got {type(raw).__name__}")
        self._name_in_latin(raw, f"/tv/{tv_id}", "aggregate_credits")
        self._own_language_first(raw)
        return parse_media_details(raw, "tmdb")

    def _video_languages(self) -> list[str]:
        """The languages a medium's videos are asked in, the first one preferred.

        Asked in the sheet's language alone, TMDB gives no trailer for a show whose trailer it holds in English.

        Returns:
            Their two-letter codes, each once, then ``null``: the videos with no language.
        """
        codes = (self._language.split("-")[0], self._fallback_language.split("-")[0], "en")
        return [*dict.fromkeys(codes), "null"]

    def _own_language_first(self, raw: dict[str, Any]) -> None:
        """Order an answer's videos: the sheet's language, then those subtitled in French, then the other languages.

        Each group keeps TMDB's order.

        Args:
            raw: The details response, changed in place.
        """
        videos = raw.get("videos")
        listed = videos.get("results") if isinstance(videos, dict) else None
        if not isinstance(listed, list):
            return
        places = {code: place for place, code in enumerate(self._video_languages())}

        def rank(one: object) -> float:
            if not isinstance(one, dict):
                return len(places)
            if french_of(str(one.get("name") or "")) == "subtitled":
                return 0.5
            return places.get(str(one.get("iso_639_1")), len(places))

        listed.sort(key=rank)

    def _name_in_latin(self, raw: dict[str, Any], path: str, credits: str) -> None:
        """Spell in Latin letters the people an answer names in another script (« 于仁泰 »: Ronny Yu).

        TMDB answers a person's native name when it holds none in the language asked. The English answer is asked
        once, only for a medium that has such a name; when it fails, the native names stand.

        Args:
            raw: The details response, changed in place.
            path: The medium's path.
            credits: What its credits are appended by.
        """
        if not lacks_latin_names(raw):
            return
        params: dict[str, object] = {"language": _LATIN_NAMES_LANGUAGE, "append_to_response": credits}
        try:
            english = self._transport.get(path, params=params)
        except (ApiError, CircuitOpenError, requests.RequestException) as exc:
            log.warning("tmdb_latin_names_unread", path=path, error=str(exc))
            return
        if isinstance(english, dict):
            spell_in_latin(raw, english)

    def validate_id(
        self,
        provider_id: str,
        expected_title: str,
        expected_year: int | None,
    ) -> bool:
        """Confirm that TMDB serves ``provider_id`` as the TV series the scraper expects (Q5=B).

        Called by the external-ids pass (:func:`personalscraper.scraper._xref.resolve_external_ids`)
        for a TMDB id that another provider supplied (TVDB's remote ids, for a TVDB-canonical show),
        so a retired or wrong id never reaches the NFO. The pass only asks about TV series: a movie's
        canonical provider is TMDB itself, whose id is never re-validated. The id is confirmed only
        when all of these hold:

        - TMDB answers the series (a 404 means « this id does not exist »: ``False``);
        - the record TMDB returns carries the requested id (a redirect to another record is not
          the requested series);
        - one title of the series (its name in the client's language, its original name, its
          alternative titles) matches ``expected_title`` with a rapidfuzz WRatio of at least
          ``_TITLE_CONFIRM_SCORE`` (the scraper's auto-accept bar, 0.8), accents and case ignored;
        - when TMDB and the caller both know a year, they are at most one year apart. An unknown
          year on either side does not refuse the id: the title decides.

        A non-numeric id is ``False``. Any other failure (outage, open breaker, bad key, 5xx) is
        NOT an answer about the id: the exception propagates, so the caller logs its
        ``xref_validate_id_failed`` warning and keeps its previous behaviour for that case.

        The class does not inherit :class:`IDValidator` (the capability registry never dispatches
        on it): the method is the structural contract the pass relies on, as on ``TVDBClient``.

        Args:
            provider_id: TMDB TV series id as supplied by the other provider.
            expected_title: Title the scraper believes the id points at.
            expected_year: Release year to compare within one year, or ``None`` to skip.

        Returns:
            ``True`` iff TMDB serves that very series under a matching title (and year when known).

        Raises:
            ApiError: TMDB failed for a reason other than 404 (the id is neither confirmed nor refused).
        """
        try:
            series_id = int(provider_id)
        except (TypeError, ValueError):
            return False
        params: dict[str, object] = {"language": self._language, "append_to_response": "alternative_titles"}
        try:
            raw = self._transport.get(f"/tv/{series_id}", params=params)
        except ApiError as exc:
            if exc.http_status != 404:
                raise
            log.info("tmdb_id_not_served", series_id=series_id)
            return False
        if not isinstance(raw, dict):
            raise TypeError(f"Expected dict response, got {type(raw).__name__}")
        served_id = raw.get("id")
        if served_id is not None and str(served_id) != str(series_id):
            log.info("tmdb_id_served_other_record", series_id=series_id, served_id=served_id)
            return False
        details = parse_media_details(raw, "tmdb")
        if expected_year is not None and details.year is not None and abs(details.year - expected_year) > 1:
            log.info("tmdb_id_year_mismatch", series_id=series_id, tmdb_year=details.year, expected_year=expected_year)
            return False
        titles: list[object] = [details.title, details.original_title]
        aliases = raw.get("alternative_titles")
        results = aliases.get("results") if isinstance(aliases, dict) else None
        titles.extend(a.get("title") for a in results or [] if isinstance(a, dict))
        best = max(
            (
                fuzz.WRatio(expected_title, title, processor=media_processor)
                for title in titles
                if isinstance(title, str) and title.strip()
            ),
            default=0.0,
        )
        if best < _TITLE_CONFIRM_SCORE:
            log.info(
                "tmdb_id_title_mismatch",
                series_id=series_id,
                expected_title=expected_title,
                best_score=round(best, 1),
            )
            return False
        return True

    def titles_of(self, media_type: Literal["movie", "tv"], provider_id: int) -> tuple[str, ...]:
        """Read every title TMDB knows a medium by, in one call.

        Args:
            media_type: ``"movie"`` or ``"tv"``.
            provider_id: Its TMDB id.

        Returns:
            Its English title first when a translation gives one, then its titles, its translations' and its
            alternative ones, each once.

        Raises:
            ApiError: TMDB failed or does not know the id.
        """
        params: dict[str, object] = {
            "language": self._language,
            "append_to_response": "translations,alternative_titles",
        }
        raw = self._transport.get(f"/{media_type}/{provider_id}", params=params)
        if not isinstance(raw, dict):
            raise TypeError(f"Expected dict response, got {type(raw).__name__}")
        return parse_titles(raw)

    def find_ids_by_imdb(self, imdb_id: str) -> dict[str, int]:
        """Resolve an IMDb id to the TMDB ids it numbers, one per kind.

        Uses ``GET /find/{imdb_id}?external_source=imdb_id``. Both result
        lists are read: an IMDb id names one title, and that title is a film or a show.

        Args:
            imdb_id: The IMDb id (e.g. ``"tt0137523"``).

        Returns:
            ``{"movie": <TMDB id>}`` and/or ``{"tv": <TMDB id>}`` for each kind the id resolves
            to (the first result of each); empty when it resolves to neither (a person, an
            episode, nothing).

        Raises:
            TypeError: The provider answered something that is not an object.
        """
        return self._find_ids(imdb_id, "imdb_id")

    def find_ids_by_tvdb(self, tvdb_id: str) -> dict[str, int]:
        """Resolve a TVDB id to the TMDB ids it numbers, one per kind, as :meth:`find_ids_by_imdb` does.

        Args:
            tvdb_id: The TVDB id (e.g. ``"121361"``).

        Returns:
            The TMDB id of each kind it resolves to; empty when it resolves to none.

        Raises:
            TypeError: The provider answered something that is not an object.
        """
        return self._find_ids(tvdb_id, "tvdb_id")

    def _find_ids(self, external_id: str, source: str) -> dict[str, int]:
        """Read ``GET /find/{external_id}`` for one source of ids.

        Args:
            external_id: The id.
            source: TMDB's name of the ids' source.

        Returns:
            The TMDB id of each kind, the first result of each.

        Raises:
            TypeError: The provider answered something that is not an object.
        """
        raw = self._transport.get(f"/find/{external_id}", params={"external_source": source})
        if not isinstance(raw, dict):
            raise TypeError(f"Expected dict response, got {type(raw).__name__}")
        found: dict[str, int] = {}
        for kind, key in (("movie", "movie_results"), ("tv", "tv_results")):
            results = raw.get(key)
            first = results[0] if isinstance(results, list) and results else None
            tmdb_id = first.get("id") if isinstance(first, dict) else None
            if isinstance(tmdb_id, int):
                found[kind] = tmdb_id
        return found

    def get_external_ids(self, tv_id: str | int) -> dict[str, str]:
        """Return the ids a TMDB TV show is known by elsewhere: TVDB's and IMDb's (row 924).

        Reads ``GET /tv/{id}/external_ids`` once. The suggestions refresh completes a TMDB show card with
        these before the library is asked whether it owns the show: a show the library knows by its TVDB id
        alone would otherwise be suggested though owned. NOT fail-soft: a card whose ids could not be read is
        left out of the deck by the refresh, never shown as « not owned » by guess.

        Args:
            tv_id: The TMDB TV show id.

        Returns:
            ``"tvdb"`` → the TVDB id as text (TMDB serves an integer), ``"imdb"`` → the IMDb id (``tt…``), for
            those TMDB knows; empty when it knows neither.

        Raises:
            ApiError: The call failed (from the transport), or TMDB answered something else than a JSON object.
        """
        raw = self._transport.get(f"/tv/{tv_id}/external_ids")
        if not isinstance(raw, dict):
            snippet = raw if isinstance(raw, str) else type(raw).__name__
            raise ApiError(provider="tmdb", http_status=0, message=f"Expected JSON object, got: {snippet!s:.200}")
        return parse_external_ids(raw)

    def get_title_card(self, tmdb_id: str, media_type: MediaType) -> TitleCard:
        """Read what a suggestion card shows of a title by its TMDB id: title, poster, a show's ids (rows 941, 942).

        One call, in the client's language (the configured metadata language): ``/movie/{id}``, or ``/tv/{id}``
        with ``external_ids`` appended, so a show card's TVDB id comes in the same call. NOT fail-soft: the
        suggestions refresh tells « TMDB knows no such id » (a 404, an answer) from an outage (the card is taken
        again by the next refresh) by what this raises.

        Args:
            tmdb_id: The title's TMDB id.
            media_type: "movie" or "tv".

        Returns:
            The card's title, poster and, for a show, its ids.

        Raises:
            ApiError: The call failed (from the transport, 404 included), or TMDB answered something else than
                a JSON object.
        """
        params: dict[str, object] = {"language": self._language}
        if media_type == MediaType.TV:
            params["append_to_response"] = "external_ids"
        raw = self._transport.get(f"/{media_type}/{tmdb_id}", params=params)
        if not isinstance(raw, dict):
            snippet = raw if isinstance(raw, str) else type(raw).__name__
            raise ApiError(provider="tmdb", http_status=0, message=f"Expected JSON object, got: {snippet!s:.200}")
        return parse_title_card(raw, media_type)

    def get_synopsis(self, provider_id: str, media_type: MediaType) -> str | None:
        """Read a title's synopsis in the client's language, in one call.

        TMDB answers an empty text, never another language's, when it holds none in the one asked. NOT fail-soft:
        the library's fill tells « no such id » (a 404) from an outage by what this raises.

        Args:
            provider_id: The title's TMDB id.
            media_type: "movie" or "tv".

        Returns:
            The synopsis, or ``None`` when TMDB holds none in that language.

        Raises:
            ApiError: The call failed (404 included), or TMDB answered something else than a JSON object.
        """
        raw = self._transport.get(f"/{media_type}/{provider_id}", params={"language": self._language})
        if not isinstance(raw, dict):
            raise ApiError(provider="tmdb", http_status=0, message=f"Expected JSON object, got {type(raw).__name__}")
        overview = raw.get("overview")
        return overview.strip() or None if isinstance(overview, str) else None

    def get_tv_season(self, tv_id: int, season: int) -> SeasonDetails:
        """Fetch season details with episodes and artwork.

        Args:
            tv_id: TMDB TV show ID.
            season: Season number (1-indexed; 0 = specials).

        Returns:
            SeasonDetails with episodes parsed.
        """
        params: dict[str, object] = {
            "language": self._language,
            "append_to_response": "images",
            "include_image_language": f"{self._language},{self._fallback_language},en,null",
        }
        raw = self._transport.get(f"/tv/{tv_id}/season/{season}", params=params)
        if not isinstance(raw, dict):
            raise TypeError(f"Expected dict response, got {type(raw).__name__}")
        raw["_tv_id"] = str(tv_id)
        return parse_season_details(raw, "tmdb")

    # -- Protocol: get_artwork_urls -----------------------------------------

    def get_artwork_urls(
        self,
        media_id: str,
        media_type: MediaType = MediaType.MOVIE,
    ) -> list[ArtworkItem]:
        """Fetch every artwork image of a movie or TV show, in every language.

        A details read lists only the images in the configured languages: this one finds the poster of a film that
        has one in its own language alone. Which language is preferred is the caller's to say.

        Args:
            media_id: TMDB media ID.
            media_type: "movie" or "tv".

        Returns:
            List of ArtworkItem (posters, backdrops, logos).
        """
        raw = self._transport.get(f"/{media_type}/{media_id}/images")
        if not isinstance(raw, dict):
            return []
        return parse_artwork(raw)

    def get_season_posters(self, tv_id: str, season: int) -> list[ArtworkItem]:
        """Fetch every poster of a season, in every language.

        A details read names one poster a season, in the client's language when TMDB has one.

        Args:
            tv_id: TMDB TV show ID.
            season: The season's number; 0 for the specials.

        Returns:
            Its posters.
        """
        raw = self._transport.get(f"/tv/{tv_id}/season/{season}/images")
        return parse_artwork(raw, season=season) if isinstance(raw, dict) else []

    # -- Protocol: get_videos -----------------------------------------------

    def get_videos(
        self,
        media_id: str,
        media_type: MediaType,
        language: str,
    ) -> list[Video]:
        """Fetch videos for a movie or TV show.

        Args:
            media_id: TMDB media ID.
            media_type: "movie" or "tv".
            language: ISO 639-1 language filter.

        Returns:
            List of Video objects; none for a medium TMDB does not know.

        Raises:
            ApiError: On any other TMDB HTTP error: an outage is not « no video », which a caller keeps.
            CircuitOpenError: If the TMDB circuit breaker is OPEN.
            TypeError: On unexpected response shape.
        """
        try:
            return self._fetch_videos_strict(f"/{media_type}/{media_id}/videos", language)
        except ApiError as exc:
            if exc.http_status == 404:
                return []
            raise

    def _fetch_videos_strict(self, endpoint: str, language: str) -> list[Video]:
        """Fetch videos with full error propagation.

        Transport errors, circuit-open, and API errors propagate to the caller.

        Args:
            endpoint: Videos API path.
            language: ISO 639-1 language filter.

        Returns:
            List of Video objects.

        Raises:
            ApiError: On TMDB HTTP errors.
            CircuitOpenError: If the TMDB circuit breaker is OPEN.
            TypeError: On unexpected response shape.
        """
        params: dict[str, object] = {"language": language}
        raw = self._transport.get(endpoint, params=params)
        if not isinstance(raw, dict):
            raise TypeError(f"TMDB videos: expected dict, got {type(raw).__name__}")
        results = raw.get("results", []) or []
        return [video for raw_video in results if (video := parse_video(raw_video)) is not None]

    # -- Protocol: get_keywords ---------------------------------------------

    def get_keywords(self, media_id: str, media_type: MediaType) -> list[str]:
        """Fetch keywords for a movie or TV show.

        Handles TMDB's envelope inconsistency: movies use ``keywords``,
        TV shows use ``results``.

        Args:
            media_id: TMDB media ID.
            media_type: "movie" or "tv".

        Returns:
            List of keyword name strings.
        """
        endpoint = f"/{media_type}/{media_id}/keywords"
        raw = self._transport.get(endpoint)
        if not isinstance(raw, dict):
            return []
        return parse_keywords(raw, media_type)

    # -- Protocol: get_recommendations --------------------------------------

    def get_recommendations(self, media_id: str, media_type: MediaType) -> list[Recommendation]:
        """Fetch the titles TMDB recommends beside one — satisfies :class:`RecommendationProvider`.

        One call, the first page (TMDB's twenty best). NOT fail-soft, unlike :meth:`get_videos`: the
        suggestions refresh tells a source that answered from one that failed by what it raises, and a
        swallowed outage would read as « answered, nothing to recommend ».

        Args:
            media_id: TMDB media ID.
            media_type: "movie" or "tv".

        Returns:
            The recommendations, possibly none.

        Raises:
            ApiError: The call failed (from the transport), or TMDB answered something else than a JSON object.
        """
        raw = self._transport.get(
            f"/{media_type}/{media_id}/recommendations",
            params={"language": self._language, "page": 1},
        )
        if not isinstance(raw, dict):
            snippet = raw if isinstance(raw, str) else type(raw).__name__
            raise ApiError(provider="tmdb", http_status=0, message=f"Expected JSON object, got: {snippet!s:.200}")
        return parse_recommendations(raw, self.provider_name, media_type)

    # -- Protocol: get_episodes ---------------------------------------------

    def get_episodes(self, series_id: str | int, season: int) -> list[EpisodeInfo]:
        """Fetch the episode list for a season — satisfies :class:`EpisodeFetcher`.

        Delegates to :meth:`get_tv_season` and unwraps the episodes
        array so consumers iterating capabilities don't need to know
        about the nominal :class:`SeasonDetails` container.

        Args:
            series_id: TMDB TV show ID (accepts ``int`` for direct
                callers and ``str`` for Protocol compatibility).
            season: Season number (1-indexed; 0 = specials).

        Returns:
            ``list[EpisodeInfo]`` for the requested season.
        """
        return self.get_tv_season(int(series_id), season).episodes

    def get_every_episode(self, series_id: str | int, seasons: Sequence[int]) -> list[EpisodeInfo]:
        """Fetch the episodes of several seasons at once.

        TMDB appends up to :data:`_APPENDED_SEASONS` seasons to one show's answer: most shows are read in one call,
        the longest-running in three (:data:`_WHOLE_SHOW_CALLS` at most).

        Args:
            series_id: TMDB TV show ID.
            seasons: The seasons to read; TMDB appends none it is not asked for.

        Returns:
            The episodes, each carrying its season, ordered by season.

        Raises:
            ApiError: Propagated from the transport; or a show of more seasons than the calls allowed read.
        """
        wanted = sorted(set(seasons))
        if len(wanted) > _APPENDED_SEASONS * _WHOLE_SHOW_CALLS:
            # The seasons past the last call would be said undated and unlisted: the whole show stays unread.
            raise ApiError(provider="tmdb", http_status=0, message="the show has too many seasons to read at once")
        episodes: list[EpisodeInfo] = []
        for start in range(0, len(wanted), _APPENDED_SEASONS):
            lot = wanted[start : start + _APPENDED_SEASONS]
            params: dict[str, object] = {
                "language": self._language,
                "append_to_response": ",".join(f"season/{number}" for number in lot),
            }
            raw = self._transport.get(f"/tv/{series_id}", params=params)
            if not isinstance(raw, dict):
                raise TypeError(f"Expected dict response, got {type(raw).__name__}")
            for number in lot:
                season = raw.get(f"season/{number}")
                if isinstance(season, dict):
                    season = {**season, "season_number": number, "_tv_id": str(series_id)}
                    episodes.extend(parse_season_details(season, "tmdb").episodes)
        return episodes

    # -- Helpers ------------------------------------------------------------

    def _search_paginated(
        self,
        endpoint: str,
        params: dict[str, object],
        max_pages: int = 5,
    ) -> list[SearchResult]:
        """Paginated search helper.

        TMDB returns 20 results per page, with total_pages capped at 500.
        Empty results on first page = no matches.

        Args:
            endpoint: Search endpoint path.
            params: Query parameters (query, language, year, etc.).
            max_pages: Maximum pages to fetch (default 5 = 100 results).

        Returns:
            List of SearchResult across all fetched pages.
        """
        # TMDB indexes titles in NFC; folder names from the macOS / NTFS-via-
        # macFUSE filesystem arrive NFD-decomposed (e.g. ``a`` + U+0302 instead
        # of ``â``), which TMDB search cannot match — yielding zero results for
        # accented titles like ``L'âge de glace``. Normalise the query to NFC
        # (idempotent for ASCII / already-NFC queries, so no regression).
        query = params.get("query")
        if isinstance(query, str):
            params = {**params, "query": unicodedata.normalize("NFC", query)}

        all_results: list[SearchResult] = []
        for page in range(1, max_pages + 1):
            page_params = {**params, "page": page}
            raw = self._transport.get(endpoint, params=page_params)
            if not isinstance(raw, dict):
                break
            results = raw.get("results", []) or []
            if not results:
                break
            for item in results:
                all_results.append(parse_search_result(item, "tmdb"))
            total_pages = raw.get("total_pages", 0)
            if page >= total_pages:
                break
        return all_results

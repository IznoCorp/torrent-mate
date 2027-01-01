"""Where a medium's trailer may be: every address worth trying, best first.

1. The trailers, then the teasers, TMDB holds for the medium, in each language of the settings in turn,
   then in the medium's original language. TMDB says neither what a video is called nor how long it is: each
   is judged when it is read, before anything of it is downloaded (:meth:`TrailerFinder.refusal`).
   FRENCH FIRST (operator, 2027-01-01): a French trailer, else one subtitled in French, an English one only when
   there is neither. So where TMDB lists none in French, the search below is asked before the other languages are
   tried, for the uploads whose title says one of the two.
2. The uploads a YouTube search answers, only those that are the medium's trailer
   (:mod:`personalscraper.trailers.discovery.upload_judge`): asked with its title, then with its original
   title when the first gave none.

An address is asked for only once those before it failed (:meth:`TrailerFinder.candidates` is a
generator): a trailer that comes at the first try costs one TMDB read. Nothing is downloaded here.

What the providers answered is kept a week (``TrailersCache``). An outage is never kept as « nothing »:
a failed TMDB read is left out of the cache, and so is a failed search.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, cast

import requests
import yt_dlp.utils

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata._base import original_language_of
from personalscraper.core.trailer_title import french_of
from personalscraper.logger import get_logger
from personalscraper.trailers.discovery.trailers_cache import TrailersCache
from personalscraper.trailers.discovery.upload_judge import (
    Upload,
    bears_a_title,
    medium_named,
    other_than_the_trailer,
    same_title,
    trailers_among,
)

if TYPE_CHECKING:
    from personalscraper.api.metadata._base import Video
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.trailers.discovery.youtube_search import YoutubeSearch

logger = get_logger(__name__)

#: The address of a video, by the site TMDB names.
_ADDRESSES = {"youtube": "https://www.youtube.com/watch?v={key}", "vimeo": "https://vimeo.com/{key}"}


def _watched(upload: Upload) -> str:
    """The address an upload is watched at."""
    return _ADDRESSES["youtube"].format(key=upload.id)


def _trailers_first(videos: list[Video]) -> list[Video]:
    """The videos worth trying: the trailers then the teasers; in each the subtitled ones last, the official ones first.

    A clip, a featurette or a making-of is no trailer, and is left out.

    Args:
        videos: What TMDB holds, in its order.

    Returns:
        Them, best first.
    """
    kinds = {"trailer": 0, "teaser": 1}
    return sorted(
        (v for v in videos if v.type in kinds and v.key),
        key=lambda v: (kinds[v.type], french_of(v.name) == "subtitled", not v.official),
    )


class TrailerFinder:
    """Names the addresses a medium's trailer may be fetched from.

    With a season, TMDB's own list for that season is read, and the search names it.

    Attributes:
        _registry: Resolves the provider holding a medium's videos.
        _youtube_search: The YouTube search.
        _cache: What both answered, for a week.
        _languages: The languages of the settings, in order.
        _listed: The addresses TMDB gave, each with the medium's TMDB id, type and title.
        _titles: Every title of the media whose videos were in doubt.
    """

    def __init__(
        self,
        registry: ProviderRegistry,
        youtube_search: YoutubeSearch,
        cache: TrailersCache,
        languages: list[str],
    ) -> None:
        """Initialize TrailerFinder with its dependencies.

        Args:
            registry: ProviderRegistry for resolving the VideoProvider
                      capability per match via ``registry.locked()``.
            youtube_search: YouTube search layer (primary API + yt-dlp fallback).
            cache: File-backed cache for video lists and search results.
            languages: Ordered list of BCP-47 language tags to query the
                       provider with.  Queried in order; the first language
                       that returns a usable video wins.
        """
        self._registry = registry
        self._youtube_search = youtube_search
        self._cache = cache
        self._languages = languages
        self._listed: dict[str, tuple[int, str, str]] = {}
        self._titles: dict[tuple[int, str], tuple[str, ...]] = {}

    def candidates(
        self,
        tmdb_id: int | None,
        media_type: str,
        *,
        title: str,
        year: int | None,
        season_number: int | None = None,
        imdb_id: str | None = None,
        tvdb_id: str | None = None,
        search_after_providers: bool = True,
    ) -> Iterator[str]:
        """Yield the addresses of the medium's trailer, best first, each once.

        Args:
            tmdb_id: The medium's TMDB id, or ``None``: it is then asked of TMDB by the other ids.
            media_type: ``"movie"`` or ``"tv"``.
            title: The medium's title.
            year: Its year, or ``None``.
            season_number: The season asked, or ``None`` for a film or a whole show.
            imdb_id: Its IMDb id, if known.
            tvdb_id: Its TVDB id, if known.
            search_after_providers: Search YouTube once TMDB's own videos were all tried; the search
                always runs when TMDB holds none.

        Yields:
            Addresses to try.

        Raises:
            CircuitOpenError: TMDB, or the YouTube search, is not asked for now.
            Exception: What failed, once every address that could be read was yielded: a medium whose
                sources could not all be read is not a medium without a trailer.
        """
        unread: list[Exception] = []
        if tmdb_id is None:
            tmdb_id = self._tmdb_id_by(imdb_id, tvdb_id, media_type)
        seen: set[str] = set()
        failed: list[Exception] = []
        original_language: str | None = None
        original_title: str | None = None
        if tmdb_id is not None:
            for place, language in enumerate(self._languages):
                for url in self._provider_urls(tmdb_id, media_type, season_number, language, seen, unread):
                    self._listed[url] = (tmdb_id, media_type, title)
                    yield url
                if place == 0 and language.startswith("fr") and (search_after_providers or not seen):
                    for url in self._searched_in_french(title, year, season_number, tmdb_id, failed):
                        if url not in seen:
                            seen.add(url)
                            yield url
            original_language, original_title = self._original(tmdb_id, media_type)
            if original_language and original_language not in {tag.split("-")[0].lower() for tag in self._languages}:
                for url in self._provider_urls(tmdb_id, media_type, season_number, original_language, seen, unread):
                    self._listed[url] = (tmdb_id, media_type, title)
                    yield url
        if seen and not search_after_providers:
            return
        titles = [title]
        if original_title and original_title.casefold() != title.casefold():
            titles.append(original_title)
        unread.extend(failed)
        for asked in titles[1:] if failed else titles:  # a search that just failed is not asked again at once
            found = self._searched(asked, titles, year, season_number, tmdb_id, unread)
            yield from (url for url in map(_watched, found) if url not in seen)
            if found:
                return
        if unread:
            raise unread[-1]
        if not seen:
            logger.info("trailer_not_found", title=title, year=year)

    def refusal(self, url: str, title: str, duration_s: float | None) -> str | None:
        """Say why a video TMDB lists is not the medium's trailer, once its title and length are read.

        TMDB files under « trailer » critics' reviews, prize speeches, whole films and memes: 13 of the 96 media
        measured on 2026-12-30 had one first, that would have been filed. One the search answered was judged by
        its own, stricter rule. One the medium's title alone would refuse, or that does not bear it, is judged again
        with every title TMDB knows the medium by. One that bears none of them is refused when it names another film
        or show (« Blue Planet II » listed under « Planet Earth II »).

        Args:
            url: The address, as :meth:`candidates` yielded it.
            title: The video's title.
            duration_s: Its length in seconds, or ``None``.

        Returns:
            The reason, or ``None`` when it is taken.

        Raises:
            Exception: TMDB did not say what else the medium is called: an outage is not an answer.
        """
        if (listed := self._listed.get(url)) is None:
            return None
        tmdb_id, media_type, own = listed
        if other_than_the_trailer(title, duration_s, [own]) is None and bears_a_title(title, [own]):
            return None
        titles = [own, *self._titles_of(tmdb_id, media_type)]
        why = other_than_the_trailer(title, duration_s, titles)
        if why is not None or bears_a_title(title, titles):
            return why
        return self._names_another(title, tmdb_id)

    def _names_another(self, title: str, tmdb_id: int) -> str | None:
        """Say which other film or show a video names, when TMDB knows one by exactly that name.

        Args:
            title: The video's title, which bears none of the medium's.
            tmdb_id: The medium's TMDB id.

        Returns:
            The reason, or ``None`` when no other medium bears that name.

        Raises:
            Exception: TMDB did not answer.
        """
        if (named := medium_named(title)) is None:
            return None
        client = cast("TMDBClient", self._registry.get("tmdb"))
        for search in (client.search_tv, client.search_movie):
            for found in search(named, max_pages=1):
                if found.provider_id != str(tmdb_id) and any(
                    same_title(named, name) for name in (found.title, found.original_title) if name
                ):
                    return f"it is the trailer of « {found.title} »"
        return None

    def _titles_of(self, tmdb_id: int, media_type: str) -> tuple[str, ...]:
        """Every title TMDB knows a medium by, asked once by this finder.

        Args:
            tmdb_id: Its TMDB id.
            media_type: ``"movie"`` or ``"tv"``.

        Returns:
            Them; none when TMDB does not know the medium.

        Raises:
            Exception: TMDB did not answer: what the medium is called is not known, and nothing may be refused.
        """
        key = (tmdb_id, media_type)
        if key not in self._titles:
            client = cast("TMDBClient", self._registry.get("tmdb"))
            try:
                self._titles[key] = client.titles_of("movie" if media_type == "movie" else "tv", tmdb_id)
            except ApiError as exc:
                if exc.http_status != 404:
                    raise
                self._titles[key] = ()
        return self._titles[key]

    def _provider_urls(
        self,
        tmdb_id: int,
        media_type: str,
        season_number: int | None,
        language: str,
        seen: set[str],
        unread: list[Exception],
    ) -> Iterator[str]:
        """Yield the addresses of the trailers TMDB holds in one language, those not yielded yet.

        Args:
            tmdb_id: The medium's TMDB id.
            media_type: ``"movie"`` or ``"tv"``.
            season_number: The season asked, or ``None``.
            language: The language.
            seen: The addresses already yielded; those of this call are added.
            unread: What failed; a read of TMDB that did is added.

        Yields:
            Addresses, best first; none when TMDB could not be read.
        """
        cache_media_type = self._cache_media_type(media_type, season_number)
        videos = self._cache.get_tmdb_videos(tmdb_id, cache_media_type, language)
        if videos is None:
            try:
                videos = self._fetch_videos_via_registry(
                    media_type=media_type, tmdb_id=tmdb_id, season_number=season_number, language=language
                )
            except CircuitOpenError:
                raise
            except (ApiError, requests.RequestException, json.JSONDecodeError, TypeError) as exc:
                if isinstance(exc, ApiError) and exc.http_status == 404:
                    return  # TMDB does not know this season, or this medium
                logger.warning(
                    "trailer_provider_fetch_error_skip_cache",
                    tmdb_id=tmdb_id,
                    media_type=cache_media_type,
                    language=language,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
                unread.append(exc)
                return
            self._cache.set_tmdb_videos(tmdb_id, cache_media_type, language, videos)
        for video in _trailers_first(videos):
            url = _ADDRESSES[video.site].format(key=video.key)
            if url not in seen:
                seen.add(url)
                logger.info("trailer_found_tmdb", tmdb_id=tmdb_id, language=language, video_type=video.type, url=url)
                yield url

    def _original(self, tmdb_id: int, media_type: str) -> tuple[str | None, str | None]:
        """The medium's original language and title, as TMDB names them.

        Args:
            tmdb_id: Its TMDB id.
            media_type: ``"movie"`` or ``"tv"``.

        Returns:
            Both, each ``None`` when unknown or when TMDB could not be read.
        """
        kept = self._cache.get_original(tmdb_id, media_type)
        if kept is not None:
            return kept
        try:
            client = cast("TMDBClient", self._registry.get("tmdb"))
            details = client.get_movie(str(tmdb_id)) if media_type == "movie" else client.get_tv(str(tmdb_id))
            language, title = details.original_language, details.original_title
        except Exception as exc:  # noqa: BLE001 — it only widens the search: the trailers go on without it
            logger.warning("trailer_original_unread", tmdb_id=tmdb_id, error=str(exc), error_type=type(exc).__name__)
            return None, None
        original = (original_language_of(language), title if isinstance(title, str) and title else None)
        self._cache.set_original(tmdb_id, media_type, *original)
        return original

    def _tmdb_id_by(self, imdb_id: str | None, tvdb_id: str | None, media_type: str) -> int | None:
        """Ask TMDB the id of a medium known by another provider alone.

        Args:
            imdb_id: Its IMDb id, if known.
            tvdb_id: Its TVDB id, if known.
            media_type: ``"movie"`` or ``"tv"``.

        Returns:
            Its TMDB id, or ``None``: the medium goes to the search.
        """
        for source, value in (("tvdb", tvdb_id), ("imdb", imdb_id)):
            if not value:
                continue
            try:
                client = cast("TMDBClient", self._registry.get("tmdb"))
                ids = client.find_ids_by_tvdb(value) if source == "tvdb" else client.find_ids_by_imdb(value)
                found = ids.get(media_type)
            except Exception as exc:  # noqa: BLE001 — the search remains
                logger.warning("trailer_tmdb_id_unread", source=source, error=str(exc), error_type=type(exc).__name__)
                continue
            if isinstance(found, int):
                return found
        return None

    def _searched_in_french(
        self, title: str, year: int | None, season_number: int | None, tmdb_id: int, failed: list[Exception]
    ) -> list[str]:
        """The uploads of the medium's trailer whose title says French: the spoken ones, then the subtitled ones.

        A search that fails or is not asked for now is no reason to go without the trailer TMDB lists in another
        language: its failure is said once those were tried.

        Args:
            title: The medium's title.
            year: Its year, or ``None``.
            season_number: The season asked, or ``None``.
            tmdb_id: The medium's TMDB id.
            failed: What failed; a search that did is added.

        Returns:
            Their addresses, best first.
        """
        try:
            found = self._searched(title, [title], year, season_number, tmdb_id, failed)
        except CircuitOpenError:
            return []
        return [_watched(one) for speech in ("spoken", "subtitled") for one in found if french_of(one.title) == speech]

    def _searched(
        self,
        asked: str,
        titles: list[str],
        year: int | None,
        season_number: int | None,
        tmdb_id: int | None,
        unread: list[Exception],
    ) -> list[Upload]:
        """Search YouTube with one title, and keep the uploads that are the medium's trailer.

        Args:
            asked: The title searched.
            titles: The titles an upload may carry.
            year: The medium's year, or ``None``.
            season_number: The season asked, or ``None``.
            tmdb_id: The medium's TMDB id, or ``None``.
            unread: What failed; a search that did is added.

        Returns:
            Them, best first; none when the search failed, which is not kept.

        Raises:
            CircuitOpenError: The search is not asked for now.
        """
        query_title = asked if season_number is None else f"{asked} saison {season_number}"  # french-ok: a query
        uploads = self._cache.get_search(query_title, year)
        if uploads is None:
            self._youtube_search.guard()
            try:
                uploads = self._youtube_search.search(query_title, year)
            except (
                yt_dlp.utils.DownloadError,
                requests.RequestException,
                OSError,
                KeyError,
                AttributeError,
                TypeError,
            ) as exc:
                logger.warning(
                    "trailer_youtube_search_failed",
                    title=asked,
                    year=year,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
                unread.append(exc)
                return []
            self._cache.set_search(query_title, year, uploads)
        kept = trailers_among(uploads, titles, year, season_number)
        if not kept and (likely := trailers_among(uploads, titles, year, season_number, sole=True)):
            kept = likely if self._borne_by_no_other(titles, tmdb_id) else []
        logger.info("trailer_searched", title=asked, year=year, answered=len(uploads), kept=[u.id for u in kept])
        return kept

    def _borne_by_no_other(self, titles: list[str], tmdb_id: int | None) -> bool:
        """Whether no other film nor show of TMDB bears one of the medium's titles.

        Asked only when an upload without a year is all there is: « Nathalie Granger » names one film,
        « Swan Song » a dozen.

        Args:
            titles: The medium's titles.
            tmdb_id: Its TMDB id; ``None`` cannot be told from another's.

        Returns:
            Whether they are its own; ``False`` when TMDB could not be read.
        """
        if tmdb_id is None:
            return False
        try:
            client = cast("TMDBClient", self._registry.get("tmdb"))
            bearers = {
                (found.media_type, str(found.provider_id))
                for title in titles
                for search in (client.search_movie, client.search_tv)
                for found in search(title, max_pages=1)
                if any(same_title(title, name) for name in (found.title, found.original_title) if name)
            }
        except Exception as exc:  # noqa: BLE001 — unknown is not alone: the upload is left
            logger.warning("trailer_namesakes_unread", tmdb_id=tmdb_id, error=str(exc), error_type=type(exc).__name__)
            return False
        return len(bearers) == 1 and {identity for _, identity in bearers} == {str(tmdb_id)}

    def _fetch_videos_via_registry(
        self,
        *,
        media_type: str,
        tmdb_id: int,
        season_number: int | None,
        language: str,
    ) -> list[Video]:
        """Fetch videos via ``registry.locked(VideoProvider, match)``.

        The Protocol method ``get_videos(media_id, media_type, language)`` is
        provider-agnostic. For TV seasons the season_number is encoded in the
        endpoint by duck-typing ``_fetch_videos_strict`` on the locked provider
        (the VideoProvider Protocol does not expose season-level lookups).

        Args:
            media_type: ``"movie"`` or ``"tv"``.
            tmdb_id: TMDB numeric identifier.
            season_number: Season number, or None for show-level.
            language: BCP-47 language tag.

        Returns:
            List of Video instances (may be empty for a genuine no-result).

        Raises:
            ApiError: On a provider HTTP error, or when the provider is not to be asked for now.
            CircuitOpenError: If the provider circuit breaker is OPEN.
        """
        from personalscraper.api._contracts import MediaType
        from personalscraper.api.metadata._contracts import VideoProvider
        from personalscraper.api.metadata.registry import ProviderMatch, RegistryProviderName

        mt = MediaType(media_type)
        match = ProviderMatch(
            provider=RegistryProviderName("tmdb"),
            id=str(tmdb_id),
            media_type=mt,
        )
        locked = self._registry.locked(VideoProvider, match)  # type: ignore[type-abstract, type-var]
        if locked is None:
            raise ApiError(provider="tmdb", http_status=0, message="TMDB is not asked for now")

        if season_number is not None:
            # TV season trailers — TMDB-specific endpoint not in Protocol.
            # Use duck-typing to call the private method on TMDB only.
            endpoint = f"/tv/{tmdb_id}/season/{season_number}/videos"
            fetch_strict = getattr(locked.provider, "_fetch_videos_strict", None)
            if fetch_strict is None:
                logger.info(
                    "trailer_season_videos_protocol_only",
                    tmdb_id=tmdb_id,
                    season=season_number,
                    provider=locked.bound_id,
                    note="provider lacks _fetch_videos_strict; falling back to root TV videos",
                )
                return locked.provider.get_videos(locked.bound_id, mt, language)
            return fetch_strict(endpoint, language)  # type: ignore[no-any-return]

        # Movies + main TV — provider-agnostic Protocol path
        return locked.provider.get_videos(locked.bound_id, mt, language)

    @staticmethod
    def _cache_media_type(media_type: str, season_number: int | None) -> str:
        """Build the cache media_type key, including season suffix when needed.

        Args:
            media_type: ``"movie"`` or ``"tv"``.
            season_number: Season number, or None.

        Returns:
            ``"movie"``, ``"tv"``, or ``"tv-season-{n}"``.
        """
        if season_number is not None and media_type == "tv":
            return f"tv-season-{season_number}"
        return media_type

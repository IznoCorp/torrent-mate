"""Cache for TMDB video responses and YouTube search results.

Uses ``JsonTTLCache`` for storage. TMDB video lists are cached for 7 days
(trailers don't change often). YouTube search results are cached for 7 days.

Key scheme:
    TMDB videos:    ``tmdb_videos_v2:{media_type}:{tmdb_id}:{language}`` (the first scheme's lists named a
                    featurette « trailer »: they are not read again)
    TMDB original:  ``tmdb_original:{media_type}:{tmdb_id}``, its original language and title
    YouTube search: ``yt_uploads:{title_hash}:{year}``, every upload answered
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from pathlib import Path
from typing import Any

from personalscraper.api.metadata._base import Video
from personalscraper.core.json_ttl_cache import JsonTTLCache
from personalscraper.logger import get_logger
from personalscraper.trailers.discovery.upload_judge import Upload

logger = get_logger(__name__)

_TMDB_TTL_SECONDS = 7 * 24 * 3600  # 7 days
_YOUTUBE_TTL_SECONDS = 7 * 24 * 3600  # 7 days


def _tmdb_key(tmdb_id: int, media_type: str, language: str) -> str:
    """Build the cache key for a TMDB video list entry.

    Args:
        tmdb_id: TMDB numeric ID.
        media_type: "movie" or "tv".
        language: BCP-47 language tag.

    Returns:
        Cache key string.
    """
    return f"tmdb_videos_v2:{media_type}:{tmdb_id}:{language}"


def _yt_key(title: str, year: int | None) -> str:
    """Build the cache key for a YouTube search result.

    Uses a short SHA-1 digest of the title to avoid key length issues with
    long or unicode titles.

    Args:
        title: Media title.
        year: Release year, or None.

    Returns:
        Cache key string.
    """
    digest = hashlib.sha1(title.encode(), usedforsecurity=False).hexdigest()[:12]
    return f"yt_uploads:{digest}:{year or 0}"


class TrailersCache:
    """File-backed cache for TMDB video lists and YouTube search results.

    Thin typed wrapper over ``JsonTTLCache``.

    Attributes:
        _cache: Underlying ``JsonTTLCache`` instance.
    """

    def __init__(self, path: Path) -> None:
        """Initialize the cache backed by ``path``.

        Args:
            path: Absolute path to the backing JSON file.
        """
        self._cache = JsonTTLCache(path)

    # ------------------------------------------------------------------
    # TMDB video lists
    # ------------------------------------------------------------------

    def get_tmdb_videos(self, tmdb_id: int, media_type: str, language: str) -> list[Video] | None:
        """Return cached TMDB video list or None on miss.

        Args:
            tmdb_id: TMDB numeric ID.
            media_type: "movie" or "tv".
            language: BCP-47 language tag.

        Returns:
            List of Video instances, or None on cache miss / expiry.
        """
        key = _tmdb_key(tmdb_id, media_type, language)
        raw = self._cache.get(key)
        if raw is None:
            return None
        try:
            return [Video(**v) for v in raw]
        except (TypeError, KeyError) as exc:
            logger.warning("trailers_cache_deserialize_failed", key=key, error=str(exc), exc_info=True)
            return None

    def set_tmdb_videos(self, tmdb_id: int, media_type: str, language: str, videos: list[Video]) -> None:
        """Cache a TMDB video list for 7 days.

        Args:
            tmdb_id: TMDB numeric ID.
            media_type: "movie" or "tv".
            language: BCP-47 language tag.
            videos: List of Video instances to cache.
        """
        key = _tmdb_key(tmdb_id, media_type, language)
        serialized: list[dict[str, Any]] = [
            {
                "id": v.id,
                "site": v.site,
                "key": v.key,
                "type": v.type,
                "official": v.official,
                "size": v.size,
                "iso_639_1": v.iso_639_1,
                "name": v.name,
            }
            for v in videos
        ]
        self._cache.set(key, serialized, ttl_seconds=_TMDB_TTL_SECONDS)

    # ------------------------------------------------------------------
    # The original language and title
    # ------------------------------------------------------------------

    def get_original(self, tmdb_id: int, media_type: str) -> tuple[str | None, str | None] | None:
        """Return a medium's original language and title, or ``None`` when not kept.

        Args:
            tmdb_id: TMDB numeric ID.
            media_type: "movie" or "tv".

        Returns:
            Both as TMDB named them (each ``None`` when it named none), or ``None`` on a miss.
        """
        raw = self._cache.get(f"tmdb_original:{media_type}:{tmdb_id}")
        return (raw[0], raw[1]) if isinstance(raw, list) and len(raw) == 2 else None

    def set_original(self, tmdb_id: int, media_type: str, language: str | None, title: str | None) -> None:
        """Keep a medium's original language and title for 7 days.

        Args:
            tmdb_id: TMDB numeric ID.
            media_type: "movie" or "tv".
            language: The language, or ``None``.
            title: The title, or ``None``.
        """
        self._cache.set(f"tmdb_original:{media_type}:{tmdb_id}", [language, title], ttl_seconds=_TMDB_TTL_SECONDS)

    # ------------------------------------------------------------------
    # YouTube search results
    # ------------------------------------------------------------------

    def get_search(self, title: str, year: int | None) -> list[Upload] | None:
        """Return the uploads a search answered, or ``None`` when it is to be asked.

        Args:
            title: The title searched.
            year: Release year, or None.

        Returns:
            Them, possibly none at all; ``None`` on a miss, an expiry or an unreadable entry.
        """
        key = _yt_key(title, year)
        raw = self._cache.get(key)
        if raw is None:
            return None
        try:
            return [Upload(**entry) for entry in raw]
        except TypeError as exc:
            logger.warning("trailers_cache_deserialize_failed", key=key, error=str(exc))
            return None

    def set_search(self, title: str, year: int | None, uploads: list[Upload]) -> None:
        """Keep what a search answered for 7 days.

        Args:
            title: The title searched.
            year: Release year, or None.
            uploads: The uploads, possibly none.
        """
        self._cache.set(_yt_key(title, year), [asdict(upload) for upload in uploads], ttl_seconds=_YOUTUBE_TTL_SECONDS)

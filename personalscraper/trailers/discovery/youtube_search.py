"""The YouTube search of a trailer: every upload answered, with its title and its length.

Primary: YouTube Data API v3 ``search.list`` (requires ``YOUTUBE_API_KEY``), then ``videos.list`` for the
lengths. Fallback: yt-dlp's own search (no key, no quota, slower), asked when the primary is unavailable
(no key, quota exceeded, HTTP error) or found nothing. The caller judges the uploads
(:mod:`personalscraper.trailers.discovery.upload_judge`).
"""

from __future__ import annotations

import os
import re
import urllib.parse
from datetime import UTC, datetime
from html import unescape
from typing import Any, cast

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry as Urllib3Retry

from personalscraper.core.circuit import CircuitBreaker
from personalscraper.core.json_ttl_cache import JsonTTLCache
from personalscraper.logger import get_logger
from personalscraper.trailers.discovery.upload_judge import Upload

log = get_logger(__name__)

_YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
_YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"

#: How many uploads one search reads: the right one is often not the first.
_SEARCH_SIZE = 6

#: An ISO 8601 length, as ``videos.list`` writes it (``PT2M13S``).
_ISO_LENGTH = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")

# Timeout for the primary HTTP call (seconds).
_SEARCH_TIMEOUT_SEC = 10

# Default quota accounting. Caller (orchestrator) overrides these from config.
_DEFAULT_DAILY_QUOTA_UNITS = 10_000
_DEFAULT_SEARCH_LIST_COST = 100

# Retry configuration for primary transport errors (mirrors TMDB client strategy).
# 3 attempts total (1 original + 2 retries), exponential backoff 0.5–2 s.
_PRIMARY_MAX_ATTEMPTS = 3


def _redact_url_key(url: str) -> str:
    """Strip the key= param from a URL for logging.

    Args:
        url: Original URL string that may contain ``key=<value>``.

    Returns:
        URL with the ``key`` query parameter value replaced by
        ``***REDACTED***``.
    """
    return re.sub(r"([?&])key=[^&]*", r"\1key=***REDACTED***", url)


def _build_youtube_session() -> requests.Session:
    """Build a requests.Session with a retry-capable HTTPAdapter.

    Mirrors the TMDB client's ``Retry`` strategy: retries on connection errors,
    429 rate-limit responses, and 5xx responses (up to 2 retries) with
    exponential backoff.

    Returns:
        Configured ``requests.Session`` instance.
    """
    session = requests.Session()
    urllib3_retry = Urllib3Retry(
        total=_PRIMARY_MAX_ATTEMPTS - 1,
        backoff_factor=0.5,
        # 429 = YouTube quota / rate-limit; 5xx = upstream server errors.
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=urllib3_retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class YoutubeSearch:
    """Two-tier YouTube searcher — v3 API primary + yt-dlp ytsearch fallback.

    Quota-related configuration (``daily_quota_units``, ``search_list_cost_units``)
    is public. Public API: ``guard()``, ``search()``.
    """

    def __init__(
        self,
        query_format: str,
        *,
        api_key: str,
        quota_cache: JsonTTLCache,
        breaker: CircuitBreaker,
        daily_quota_units: int = _DEFAULT_DAILY_QUOTA_UNITS,
        search_list_cost_units: int = _DEFAULT_SEARCH_LIST_COST,
    ) -> None:
        """Initialize with a query format string and auth material.

        Args:
            query_format: Template with ``{title}`` and ``{year}`` placeholders.
            api_key: YouTube Data API v3 key. Empty string forces fallback.
            quota_cache: Sidecar cache for today's quota units consumed.
            breaker: Circuit breaker dedicated to YouTube (NOT the TMDB one).
            daily_quota_units: Total units per day (default ``10_000``).
            search_list_cost_units: Units per ``search.list`` call (default ``100``).
        """
        self._query_format = query_format
        self._api_key = api_key
        self._quota = quota_cache
        self._breaker = breaker
        self.daily_quota_units = daily_quota_units
        self.search_list_cost_units = search_list_cost_units
        # Shared session so the HTTPAdapter retry strategy is reused across calls.
        self._session = _build_youtube_session()

    def guard(self) -> None:
        """Refuse a search while YouTube's breaker is open.

        Raises:
            CircuitOpenError: It is.
        """
        self._breaker.guard()

    def search(self, title: str, year: int | None) -> list[Upload]:
        """Search YouTube for a trailer and return the uploads it answers.

        Two tiers. The primary tier (YouTube Data API v3) is fail-soft:
        transport, schema, and quota failures answer nothing and are recorded
        against the circuit breaker / quota counter. The fallback tier (yt-dlp
        search — used when there is no API key, the breaker is open, quota
        is exhausted, or the primary found nothing) can RAISE: ``_fallback_search``
        re-raises yt-dlp / transport / OS errors so the strict cache layer can
        keep a failure out of the cache. The breaker is consulted via
        ``can_proceed()`` (a bool), so ``CircuitOpenError`` never escapes here.

        Args:
            title: Media title to search for.
            year: Release year (substituted into the query format, may be None).

        Returns:
            The uploads, best first; none when YouTube holds nothing for it.

        Raises:
            yt_dlp.utils.DownloadError: yt-dlp download/network failure (fallback tier).
            KeyError: yt-dlp parser schema drift — missing field (fallback tier).
            AttributeError: yt-dlp parser schema drift — unexpected None (fallback tier).
            TypeError: yt-dlp parser schema drift — unexpected type (fallback tier).
            requests.RequestException: transport error (fallback tier).
            OSError: OS-level I/O error during the yt-dlp probe (fallback tier).
        """
        year_str = str(year) if year else ""
        query = self._query_format.format(title=title, year=year_str).strip()

        if self._api_key and self._breaker.can_proceed() and self._has_quota_left():
            uploads = self._primary_search(query)
            if uploads:
                return uploads
            # Primary returned nothing (transport, HTTP, schema, or quota error). Log the
            # transition so JSON logs link the primary failure to the fallback attempt.
            log.info("youtube_fallback_invoked", reason="primary_returned_nothing", query=query)
        elif not self._api_key:
            log.debug("youtube_fallback_invoked", reason="no_api_key", query=query)
        elif not self._breaker.can_proceed():
            log.info("youtube_fallback_invoked", reason="breaker_open", query=query)
        else:
            log.info("youtube_fallback_invoked", reason="quota_exhausted", query=query)

        return self._fallback_search(query)

    # ------------------------------------------------------------------
    # Primary: YouTube Data API v3
    # ------------------------------------------------------------------

    def _primary_search(self, query: str) -> list[Upload]:
        """Call YouTube Data API v3 ``search.list`` with transport-error retry.

        Transient network errors (connection refused, DNS hiccup, 5xx) are retried
        via the session's HTTPAdapter (up to ``_PRIMARY_MAX_ATTEMPTS - 1`` retries).
        On terminal failure the circuit breaker is notified so a sustained outage
        eventually opens the circuit rather than hammering the API on every run.

        Args:
            query: URL-encoded search query string.

        Returns:
            The uploads with their lengths; none on any failure.
        """
        encoded_query = urllib.parse.quote_plus(query)
        asked = f"part=snippet&type=video&maxResults={_SEARCH_SIZE}&q={encoded_query}"
        url = f"{_YOUTUBE_SEARCH_URL}?{asked}&key={self._api_key}"
        try:
            resp = self._session.get(url, timeout=_SEARCH_TIMEOUT_SEC)
        except requests.RequestException as exc:
            log.warning(
                "youtube_primary_transport_error",
                query=query,
                url=_redact_url_key(url),
                error=str(exc),
                exc_info=True,
            )
            self._breaker.record_failure(exc)
            return []

        # Charge quota once the call reaches the server, even on error paths
        # (Google bills quota even for 403/404 responses on some endpoints).
        self._consume_quota(self.search_list_cost_units)

        if resp.status_code == 403:
            log.info(
                "youtube_primary_quota_or_key_error",
                query=query,
                url=_redact_url_key(url),
            )
            # Freeze quota for the day to short-circuit future calls.
            self._mark_quota_exhausted()
            return []

        if not resp.ok:
            log.warning(
                "youtube_search_http_error",
                status_code=resp.status_code,
                query=query,
                url=_redact_url_key(url),
                exc_info=True,
            )
            # Build a real requests.HTTPError (which the breaker counts on
            # status >= 500) so a sustained outage trips the circuit.
            http_err = requests.exceptions.HTTPError(f"YouTube primary HTTP {resp.status_code}")
            http_err.response = resp
            self._breaker.record_failure(http_err)
            return []

        try:
            data = resp.json()
        except ValueError as exc:
            log.warning(
                "youtube_primary_non_json_response",
                query=query,
                error=str(exc),
                exc_info=True,
            )
            # Schema drift / HTML error page from a proxy: synthesize a
            # ConnectionError (which the breaker counts) so a sustained outage
            # eventually opens the circuit instead of being retried forever.
            self._breaker.record_failure(requests.exceptions.ConnectionError("YouTube primary returned non-JSON"))
            return []

        items = data.get("items") or []
        if not items:
            return []

        try:
            titles = {str(item["id"]["videoId"]): str(item["snippet"]["title"]) for item in items}
        except (KeyError, TypeError) as exc:
            log.warning("youtube_primary_missing_video_id", query=query, error=str(exc), exc_info=True)
            self._breaker.record_failure(requests.exceptions.ConnectionError("YouTube primary missing videoId"))
            return []

        self._breaker.record_success()
        lengths = self._lengths(list(titles))
        return [Upload(id=key, title=unescape(title), duration_s=lengths.get(key)) for key, title in titles.items()]

    def _lengths(self, video_ids: list[str]) -> dict[str, float]:
        """Read the lengths of the uploads: a search does not say them.

        Args:
            video_ids: The uploads.

        Returns:
            Their lengths in seconds; none when they could not be read.
        """
        url = f"{_YOUTUBE_VIDEOS_URL}?part=contentDetails&id={','.join(video_ids)}&key={self._api_key}"
        try:
            resp = self._session.get(url, timeout=_SEARCH_TIMEOUT_SEC)
            self._consume_quota(1)
            resp.raise_for_status()
            lengths: dict[str, float] = {}
            for item in resp.json()["items"]:
                if (iso := _ISO_LENGTH.fullmatch(item["contentDetails"]["duration"])) is not None:
                    hours, minutes, seconds = (int(part or 0) for part in iso.groups())
                    lengths[str(item["id"])] = hours * 3600 + minutes * 60 + seconds
            return lengths
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            log.warning(
                "youtube_primary_lengths_unread", error=_redact_url_key(str(exc)), error_type=type(exc).__name__
            )
            return {}

    # ------------------------------------------------------------------
    # Fallback: yt-dlp's search
    # ------------------------------------------------------------------

    def _fallback_search(self, query: str) -> list[Upload]:
        """Use yt-dlp's own search. No quota, no API key.

        Args:
            query: Plain-text search query.

        Returns:
            The uploads, best first; none when YouTube answered none, which may be kept.

        Raises:
            yt_dlp.utils.DownloadError: On yt-dlp download / network failure.
            KeyError: On yt-dlp parser schema drift (missing expected dict field).
            AttributeError: On yt-dlp parser schema drift (unexpected None value).
            TypeError: On yt-dlp parser schema drift (unexpected type in result).
            requests.RequestException: On network / transport errors.
            OSError: On OS-level I/O errors during the yt-dlp download probe.
        """
        # Import lazily so test environments without yt-dlp still import the module.
        try:
            import yt_dlp
            from yt_dlp.utils import DownloadError as _YtDlpDownloadError
        except ImportError:
            log.error(
                "youtube_fallback_missing_yt_dlp",
                query=query,
            )
            return []

        opts: dict[str, Any] = {
            "noplaylist": True,
            "quiet": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
        }
        try:
            with yt_dlp.YoutubeDL(cast("Any", opts)) as ydl:
                info: dict[str, Any] | None = cast(
                    "dict[str, Any]", ydl.extract_info(f"ytsearch{_SEARCH_SIZE}:{query}", download=False)
                )
        except _YtDlpDownloadError as exc:
            # Genuine transport / network failure reported by yt-dlp.  Push the
            # breaker so a sustained outage opens the circuit, then re-raise so
            # _youtube_fallback_strict can skip caching __no_result__.
            log.warning(
                "youtube_fallback_download_error",
                query=query,
                error=str(exc),
                exc_info=True,
            )
            self._breaker.record_failure(exc)
            raise
        except (KeyError, AttributeError, TypeError) as exc:
            # Parser drift / malformed yt-dlp response: do NOT push the breaker.
            # These are bugs in our code or in yt-dlp's output, not network failures.
            # Pushing the breaker on a KeyError would needlessly block all subsequent
            # fallback attempts for the cooldown period.
            # Re-raise so _youtube_fallback_strict can decide caching policy uniformly.
            log.error(
                "youtube_fallback_unexpected_error",
                query=query,
                error=str(exc),
                error_type=type(exc).__name__,
                exc_info=True,
            )
            raise
        except (requests.RequestException, OSError) as exc:
            # Genuine transport / OS errors: push the breaker so a sustained outage
            # opens the circuit rather than retrying forever.  Re-raise so the
            # strict layer skips caching __no_result__.
            log.warning(
                "youtube_fallback_unexpected_error",
                query=query,
                error=str(exc),
                error_type=type(exc).__name__,
                exc_info=True,
            )
            self._breaker.record_failure(
                requests.exceptions.ConnectionError(f"yt-dlp fallback failed: {type(exc).__name__}")
            )
            raise

        entries = (info or {}).get("entries") or []
        if entries:
            self._breaker.record_success()
        return [
            Upload(id=str(entry["id"]), title=str(entry.get("title") or ""), duration_s=entry.get("duration"))
            for entry in entries
            if entry.get("id") and "/shorts/" not in str(entry.get("url") or "")
        ]

    # ------------------------------------------------------------------
    # Quota accounting
    # ------------------------------------------------------------------

    def _quota_key(self) -> str:
        """Return today's quota cache key, anchored to the UTC calendar date.

        Anchoring to UTC (not local time) keeps the rollover boundary aligned
        with Google's quota reset and avoids DST transitions silently
        re-using yesterday's bucket on local-tz machines.

        Returns:
            Cache key string in the form ``quota:YYYY-MM-DD``.
        """
        return f"quota:{datetime.now(UTC).date().isoformat()}"

    def _has_quota_left(self) -> bool:
        """Return True when today's consumed units leave room for one more call.

        Returns:
            True if ``consumed + search_list_cost_units <= daily_quota_units``.
        """
        consumed = int(self._quota.get(self._quota_key()) or 0)
        return (consumed + self.search_list_cost_units) <= self.daily_quota_units

    def _consume_quota(self, units: int) -> None:
        """Record ``units`` consumed against today's budget.

        Args:
            units: Number of quota units to add to today's tally.
        """
        key = self._quota_key()
        consumed = int(self._quota.get(key) or 0)
        # TTL = 36 hours so yesterday's entry can be inspected if needed.
        self._quota.set(key, consumed + units, ttl_seconds=36 * 3600)

    def _mark_quota_exhausted(self) -> None:
        """Pin today's counter to the daily limit to force fallback immediately."""
        self._quota.set(
            self._quota_key(),
            self.daily_quota_units,
            ttl_seconds=36 * 3600,
        )


def youtube_api_key_from_env() -> str:
    """Read ``YOUTUBE_API_KEY`` from the environment.

    Returns an empty string when the key is unset — the caller treats that as
    "skip primary and go straight to fallback".

    Returns:
        API key string, or ``""`` if the environment variable is absent.
    """
    return os.environ.get("YOUTUBE_API_KEY", "").strip()

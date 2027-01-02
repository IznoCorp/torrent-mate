"""v3x tracker client — a small JSON client over the shared ``HttpTransport``.

v3x does not speak Torznab for its search: the indexer answers a JSON document on
``GET /indexer/search``. Bending the generic Torznab client to parse JSON would turn
its descriptor into a protocol switch, so v3x is a client of its own. Retry, circuit
breaker, rate limit and authentication are still the transport's — nothing is
re-implemented here. It is trackers-t1 DESIGN § 3.2 / phase 3.

See ``docs/reference/v3x-api.md`` for the endpoint reference.

Every fact below is read from the recorded captures of ``docs/reference/_samples/v3x/``
(2026-10-04, keys redacted) — never guessed, and no tracker is called to write or test
this client:

- ``GET /indexer/search?q=…&cat=…&limit=100`` on ``https://api.v3x.club``, the key
  sent as the ``apikey=`` query parameter. The query form is accepted for the
  ``torznab`` scope only; a bad key, or a key without that scope, answers **HTTP 401**
  with ``{"error": "Invalid API Key or missing 'torznab' scope"}``. The generic
  classification of 401 / 403 as :exc:`~personalscraper.api.tracker._errors.TrackerAuthError`
  therefore applies unchanged.
- The answer is ``{"results": [...]}``, one object per torrent, and every row carries
  the info hash, the TMDB id (``tvdbid`` may be ``null``), an ISO 8601 UTC
  ``pubdate`` and the ``downloadvolumefactor`` (``0`` is freeleech).
- Each row's ``download`` URL embeds the API key (``…/torznab/download?id=<uuid>&apikey=…``),
  so it is sensitive: the structured logger's URL redaction keeps it out of the logs,
  and the grab downloads from that very URL through ``resolve_source``
  (``HttpTransport.get_bytes`` uses an absolute URL verbatim and does not append the
  key a second time).
- The only families are the Newznab ``2000`` (films) and ``5000`` (series): there is
  no anime and no documentary class, so every kind maps by its nature.
- No caps document is public, so :meth:`V3xClient.get_categories` answers from the
  static table and makes no request.
- Published quota: 200 requests / 10 s on the Torznab surface, 200 / min on the general
  API, counted per key. The 0.5 rps of the defensive profile stays far under both
  (NE-DOIT-PAS-8).
- Account statistics: ``GET /api/me`` with ``Authorization: Bearer <key>``, volumes in
  bytes (capture of 2026-12-03). :meth:`V3xClient.account_stats` reports the tracker's
  own figures and derives none.
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self

from personalscraper.api._contracts import ApiError, MediaType, ProviderName
from personalscraper.api.tracker._base import (
    TrackerAccountStats,
    TrackerResult,
    parse_download_factor,
    points_figure,
    wrap_parser_drift,
)
from personalscraper.api.tracker._contracts import AccountStatsReadable, CategoryListable, TorrentSearchable
from personalscraper.api.tracker._errors import AUTH_HTTP_STATUSES, TrackerAuthError, raising_auth_error
from personalscraper.api.tracker._language import label_text
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker.torznab import _build_q
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import (
    CircuitPolicy,
    RateLimitPolicy,
    RetryPolicy,
    TransportPolicy,
)
from personalscraper.core.units import ByteSize

if TYPE_CHECKING:
    from collections.abc import Mapping

    from personalscraper.conf.models.api_config import TrackerProviderConfig
    from personalscraper.core.event_bus import EventBus

#: Host of the JSON API (the site itself lives on ``v3x.club``).
V3X_BASE_URL = "https://api.v3x.club"

#: The hosts its torrents announce to, the second one a reserve (``docs/reference/v3x-api.md`` « Hosts »).
V3X_ANNOUNCE_HOSTS = ("announce.v3x.club", "tk.v3x.tw")

#: Path of the search endpoint — known from the capture only, the wiki does not document it.
V3X_SEARCH_PATH = "/indexer/search"

#: Path of the account statistics endpoint.
V3X_ACCOUNT_PATH = "/api/me"

#: Rows requested per search: the capture's own ``limit``.
V3X_SEARCH_LIMIT = 100

#: The rows asked of the listing with no query: the most the tracker answers in one request.
V3X_RECENT_LIMIT: Final = 500

#: ``MediaType`` → the ``cat`` value sent. v3x has no anime and no documentary class, so a
#: kind is searched in the family of its nature; the capture proved a single family per call.
V3X_CATEGORIES: Mapping[MediaType, str] = {
    MediaType.MOVIE: "2000",
    MediaType.TV: "5000",
}

#: What :meth:`V3xClient.get_categories` answers: the two families the client searches.
_CATEGORY_NAMES: Mapping[str, str] = {
    "Movies": V3X_CATEGORIES[MediaType.MOVIE],
    "TV": V3X_CATEGORIES[MediaType.TV],
}


def _optional_int(value: Any) -> int | None:
    """Parse a row's optional integer id, tolerating absence and garbage.

    Args:
        value: The raw JSON value — an int, ``None``, or something unexpected.

    Returns:
        The integer, or ``None`` when absent, a boolean, or not an integer.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_pubdate(value: Any) -> datetime | None:
    """Parse the row's ISO 8601 UTC ``pubdate`` (``2026-10-03T08:18:36.751Z``).

    Args:
        value: The raw JSON value.

    Returns:
        A timezone-aware datetime (UTC when the stamp carries no offset), or ``None``
        when the value is absent or unreadable — an unreadable date never loses a result.
    """
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _parse_result(row: Mapping[str, Any]) -> TrackerResult:
    """Map one ``results[]`` row of the indexer to a :class:`TrackerResult`.

    A missing required field (``title``, ``details``, ``size``, ``seeders``,
    ``leechers``) raises ``KeyError`` — the caller wraps the whole parse in
    :func:`~personalscraper.api.tracker._base.wrap_parser_drift`, so a renamed field
    surfaces as an operational :exc:`~personalscraper.api._contracts.ApiError`.

    Args:
        row: One decoded row of ``{"results": [...]}``.

    Returns:
        The result. Quality tokens (resolution, codec, source, audio, language) come
        from the shared title parser, as for every tracker. The row's own ``language``,
        a prose label, is kept verbatim on ``tracker_language`` (row 857).
    """
    title = str(row["title"])
    details = str(row["details"])
    info_hash = row.get("infohash")
    category = row.get("category")
    download_url = row.get("download")
    # Absent factor = counted, and kept as not said. 0 is freeleech, 0.5 the partial one.
    factor = row.get("downloadvolumefactor", 1)
    quality = parse_title_quality(title)

    return TrackerResult(
        provider=ProviderName.V3X.value,
        # The torrent page is ``https://v3x.club/torrents/<uuid>``: the UUID is the id.
        tracker_id=details.rstrip("/").rsplit("/", 1)[-1],
        title=title,
        size=ByteSize.parse(int(row["size"])),
        seeders=int(row["seeders"]),
        leechers=int(row["leechers"]),
        category=str(category) if category is not None else None,
        download_url=download_url if isinstance(download_url, str) else None,
        info_hash=info_hash.lower() if isinstance(info_hash, str) and info_hash else None,
        source_url=details,
        is_freeleech=factor == 0,
        freeleech_stated="downloadvolumefactor" in row,
        is_silverleech=factor == 0.5,
        download_factor=parse_download_factor(row.get("downloadvolumefactor")),
        upload_date=_parse_pubdate(row.get("pubdate")),
        format=quality.get("format"),
        codec=quality.get("codec"),
        source=quality.get("source"),
        resolution=quality.get("resolution"),
        audio=quality.get("audio"),
        language=quality.get("language"),
        # The row's own label, kept verbatim: positive evidence of the language (row 857).
        tracker_language=label_text(row.get("language")),
        # Feeds the TMDB identity hard-filter (the anti-remake guard). The id is not always
        # the show's (one captured row carries another series' id), which is why the filter
        # matters on this tracker too. Absent or non-numeric → None, a no-op, never a drop.
        tmdb_id=_optional_int(row.get("tmdbid")),
    )


def _parse_account(body: Mapping[str, Any]) -> TrackerAccountStats:
    """Map the ``/api/me`` answer to :class:`TrackerAccountStats`.

    A missing figure raises ``KeyError`` — the caller wraps the call in
    :func:`~personalscraper.api.tracker._base.wrap_parser_drift`.

    Args:
        body: The decoded JSON object.

    Returns:
        The tracker's own volumes (bytes), ratio, points (balance and hourly rate) and hit-and-run count, stamped now.
    """
    ratio = body["ratio"]
    bonus = body.get("bonusPoints")
    hnr = body.get("hitAndRun")
    return TrackerAccountStats(
        provider=ProviderName.V3X.value,
        uploaded=ByteSize.parse(int(body["uploaded"])),
        downloaded=ByteSize.parse(int(body["downloaded"])),
        ratio=None if ratio is None else float(ratio),
        bonus=None if bonus is None else float(bonus),
        observed_at=time.time(),
        hnr_count=None if hnr is None else int(hnr),
        bonus_per_hour=points_figure(body.get("pointsPerHour")),
    )


class V3xClient(TorrentSearchable, CategoryListable, AccountStatsReadable):
    """v3x.club over its JSON indexer API.

    Composes
    :class:`~personalscraper.api.tracker._contracts.TorrentSearchable`,
    :class:`~personalscraper.api.tracker._contracts.CategoryListable` and
    :class:`~personalscraper.api.tracker._contracts.AccountStatsReadable`, and
    deliberately not
    :class:`~personalscraper.api.tracker._contracts.FreeleechAware` nor
    :class:`~personalscraper.api.tracker._contracts.TorrentDetailsProvider` (no freeleech
    re-check nor detail endpoint is wired).

    ``REQUIRED_CREDS`` lists ``V3X_API_KEY`` — the scoped API key the transport sends as
    the ``apikey=`` query param. The announce passkey is a different secret that
    authenticates no API call and is not used here.
    """

    # Mirrors ``ProviderName.V3X`` for class-level access (``Named`` protocol).
    provider_name: str = ProviderName.V3X.value
    REQUIRED_CREDS: ClassVar[list[str]] = ["V3X_API_KEY"]

    @classmethod
    def policy(cls, api_key: str) -> TransportPolicy:
        """Build the defensive JSON transport policy of v3x.

        Args:
            api_key: The scoped API key (resolved from the environment by the
                activation layer).

        Returns:
            A policy with query-based ``ApiKeyAuth`` (``apikey=``), JSON responses, a
            15 s timeout, 3 attempts, a 5-failure / 300 s circuit and 0.5 rps.
        """
        return TransportPolicy(
            provider_name=ProviderName.V3X,
            base_url=V3X_BASE_URL,
            auth=ApiKeyAuth(api_key, param="apikey", location="query"),
            timeout_seconds=15,
            retry=RetryPolicy(max_attempts=3),
            circuit=CircuitPolicy(failure_threshold=5, cooldown_seconds=300.0),
            rate_limit=RateLimitPolicy(requests_per_second=0.5),
            response_format="json",
        )

    @classmethod
    def from_env(
        cls,
        *,
        env: Mapping[str, str],
        event_bus: EventBus,
        required: list[str],
        provider_cfg: TrackerProviderConfig,
        retry: RetryPolicy | None = None,
    ) -> Self:
        """Build the client from its single API key (the uniform factory contract).

        Implements :class:`~personalscraper.api.tracker._contracts.TrackerConstructible`.

        Args:
            env: Resolved credential source.
            event_bus: Event bus propagated to the HTTP transport.
            required: Ordered credential env-var names (``[V3X_API_KEY]``).
            provider_cfg: Per-tracker config — unused, v3x has no construction option.
            retry: The attempts each call gets; ``None`` keeps the policy's own.

        Returns:
            A network-ready client wrapping the authed transport.
        """
        del provider_cfg  # api-key tracker: no extra construction options
        api_key = env.get(required[0], "") if required else ""
        policy = cls.policy(api_key)
        return cls(HttpTransport(policy if retry is None else replace(policy, retry=retry), event_bus=event_bus))

    def __init__(self, transport: HttpTransport) -> None:
        """Initialize the client.

        Args:
            transport: HttpTransport pre-configured with :meth:`policy`.
        """
        self._transport = transport

    @property
    def _open_transport(self) -> HttpTransport:
        """The HTTP transport (always materialized for an api-key client).

        Uniform peek for the registry seams: an api-key tracker builds its transport at
        construction, so this simply returns ``self._transport``.
        """
        return self._transport

    def search(
        self,
        query: str,
        media_type: MediaType = MediaType.MOVIE,
        year: int | None = None,
    ) -> list[TrackerResult]:
        """Search the indexer, narrowed to the media type's Newznab family.

        Args:
            query: Free-text search query.
            media_type: Selects the ``cat`` family; a kind with no entry in
                :data:`V3X_CATEGORIES` searches every family.
            year: Optional release year — appended to ``q`` for a movie search only, and
                never twice (the shared rule of :func:`~personalscraper.api.tracker.torznab._build_q`).

        Returns:
            The results in the order the indexer returned them.

        Raises:
            TrackerAuthError: The indexer answered 401 or 403 (a wrong, revoked or
                wrongly scoped key).
            ApiError: Any other transport failure, or a payload whose shape drifted.
        """
        params: dict[str, Any] = {"q": _build_q(query, media_type, year), "limit": V3X_SEARCH_LIMIT}
        category = V3X_CATEGORIES.get(media_type)
        if category:
            params["cat"] = category

        body = self._request(params)
        return wrap_parser_drift(
            ProviderName.V3X.value,
            lambda: [_parse_result(row) for row in body["results"]],
        )

    def get_categories(self) -> dict[str, str]:
        """Return the families this client searches — static, no request is made.

        No caps document is public for v3x, and an invented tree would be a guess.

        Returns:
            ``{"Movies": "2000", "TV": "5000"}``.
        """
        return dict(_CATEGORY_NAMES)

    def recent(self) -> list[TrackerResult]:
        """List the newest releases: the indexer's search with an empty query and no family, one page.

        Returns:
            The results as the indexer orders them.

        Raises:
            TrackerAuthError: The tracker answered 401 or 403.
            ApiError: Any other transport failure, or a payload whose shape drifted.
        """
        body = self._request({"q": "", "limit": V3X_RECENT_LIMIT})
        return wrap_parser_drift(ProviderName.V3X.value, lambda: [_parse_result(row) for row in body["results"]])

    def account_stats(self) -> TrackerAccountStats:
        """Read the account's standing from ``GET /api/me`` (Bearer).

        Returns:
            The volumes, ratio, bonus points and hit-and-run count as the tracker publishes them.

        Raises:
            TrackerAuthError: The tracker answered 401 or 403.
            ApiError: Any other HTTP failure, a body that is not JSON, or a shape that drifted.
            CircuitOpenError: The circuit is OPEN.
        """
        provider = ProviderName.V3X.value
        return wrap_parser_drift(
            provider,
            lambda: _parse_account(
                raising_auth_error(
                    provider,
                    lambda: self._transport.get_json_with_header_key(
                        V3X_ACCOUNT_PATH, header="Authorization", prefix="Bearer "
                    ),
                )
            ),
        )

    def _request(self, params: dict[str, Any]) -> Any:  # transport's own return type
        """Call the indexer, classifying an HTTP auth failure as such.

        The transport reports every non-2xx as a flat :exc:`ApiError`, which cannot tell
        a broken key from a bad afternoon. 401 / 403 is the one case where it can: the
        credential is wrong and no retry fixes it, so it is re-raised as
        :exc:`TrackerAuthError` — the registry's ``auth`` taxon. Every other status
        (including a 429 quota answer) propagates verbatim.

        Args:
            params: Query parameters for the search path.

        Returns:
            The decoded JSON body, as the transport returned it.

        Raises:
            TrackerAuthError: The indexer answered 401 or 403.
            ApiError: Any other transport failure, unchanged.
        """
        try:
            return self._transport.get(path=V3X_SEARCH_PATH, params=params)
        except ApiError as exc:
            if exc.http_status in AUTH_HTTP_STATUSES:
                raise TrackerAuthError(
                    provider=ProviderName.V3X.value,
                    http_status=exc.http_status,
                    message=exc.message,
                ) from exc
            raise


__all__ = [
    "V3X_ACCOUNT_PATH",
    "V3X_ANNOUNCE_HOSTS",
    "V3X_BASE_URL",
    "V3X_CATEGORIES",
    "V3X_SEARCH_LIMIT",
    "V3X_SEARCH_PATH",
    "V3xClient",
]

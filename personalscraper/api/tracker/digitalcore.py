"""digitalcore tracker client — a small JSON client over the shared ``HttpTransport``.

digitalcore.club does not speak Torznab: its « API v1 » answers a plain JSON array on
``GET /api/v1/torrents``. Bending the generic Torznab client to parse JSON would turn its
descriptor into a protocol switch, so digitalcore is a client of its own. Retry, circuit
breaker, rate limit and authentication are still the transport's — nothing is
re-implemented here. It is trackers-t1 DESIGN § 3.3 / phase 4.

See ``docs/reference/digitalcore-api.md`` for the endpoint reference.

Every fact below is read from the recorded captures of
``docs/reference/_samples/digitalcore/`` (2026-10-04) and the tracker's own rules and FAQ
(``digitalcore-api.md``) — never guessed, and no tracker is called to write or test this
client:

- The key travels in the ``X-API-KEY`` **header**, so it is in no URL, no query string and
  no ``source_url``. A wrong or missing key answers **HTTP 401** with a bare JSON string
  (``"Authentication Required: …"``); the generic classification of 401 / 403 as
  :exc:`~personalscraper.api.tracker._errors.TrackerAuthError` therefore applies unchanged.
- A row carries no info hash and no download URL. The client builds the **relative** path
  ``/api/v1/torrents/download/{id}`` itself: ``HttpTransport.get_bytes`` joins a relative
  path onto ``base_url`` and sends the session's header key with it, whereas an absolute
  URL read from a response body would send ``X-API-KEY`` to whatever host it names. No
  field of a response ever reaches the download URL except the numeric ``id``.
- With no hash in the answer, the grab's hash cross-check has nothing to compare and is a
  no-op; the hash comes from the downloaded file, which is also how the cross-seed engine
  verifies every candidate.
- Categories are the FAQ's ids: films ``1``-``7`` and ``38``, series ``8``-``15``. There is
  no anime and no documentary class, so every kind maps by its nature. The capture
  recorded the filter as one bracketed value; this client sends one ``categories[]`` per
  id (the DESIGN's request shape).
- No caps document exists, so :meth:`DigitalCoreClient.get_categories` answers from the
  static table and makes no request.
- The rate limit is unpublished: the defensive profile (0.5 rps) applies.
- A normal key is blocked from torrent detail and from profile data (FAQ): this client
  does not claim ``AccountStatsReadable``, and the account's
  ratio stays UNKNOWN (T-1 = A) — nothing is computed locally in its place.
- Some searches are answered **HTTP 2xx with no body at all** (seen on the preprod,
  2026-12-25). No capture records that answer (the 2026-10-04 ones are two searches that
  found rows and the 401), so its meaning is read, not captured: a 2xx is the tracker
  accepting the key and the request, and it holds no row. ``resp.json()`` on it raises, so
  the client reads its answers itself (:func:`_read_answer`): no body is the empty list —
  a search that found nothing — and a body that is not JSON is an :exc:`ApiError`, the
  ``api`` kind (the tracker answered), never a decoding exception. The shared transport is
  unchanged for every other caller.
- digitalcore is an English scene tracker: French audio is never assumed. The language is
  read from the release name's tags by the shared title parser, as for every tracker. The
  row's free-text ``language`` field is kept verbatim on ``tracker_language``: its value
  ``french`` is positive evidence of French audio, every other value states nothing
  (``api/tracker/_language.py``, row 857).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, ClassVar, Self

import requests

from personalscraper.api._contracts import ApiError, MediaType, ProviderName
from personalscraper.api.tracker._base import TrackerResult, wrap_parser_drift
from personalscraper.api.tracker._contracts import CategoryListable, TorrentSearchable
from personalscraper.api.tracker._errors import AUTH_HTTP_STATUSES, TrackerAuthError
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
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping

    from personalscraper.conf.models.api_config import TrackerProviderConfig
    from personalscraper.core.event_bus import EventBus

log = get_logger("api.tracker.digitalcore")

#: The UTF-8 byte-order mark: a body holding nothing else holds nothing.
_UTF8_BOM = b"\xef\xbb\xbf"

#: Host of the JSON API (the site itself lives there too).
DIGITALCORE_BASE_URL = "https://digitalcore.club"

#: The host its torrents announce to, distinct from the site's (``docs/reference/digitalcore-api.md``).
DIGITALCORE_ANNOUNCE_HOST = "tracker.digitalcore.club"

#: Path of the search endpoint.
DIGITALCORE_SEARCH_PATH = "/api/v1/torrents"

#: Path of the personalised ``.torrent``; ``{id}`` is the numeric id of a search row.
DIGITALCORE_DOWNLOAD_PATH = "/api/v1/torrents/download/{id}"

#: Rows requested per search: the capture's own ``limit``.
DIGITALCORE_SEARCH_LIMIT = 100

#: ``MediaType`` → the category ids searched (the FAQ's ids). There is no anime and no
#: documentary class, so a kind is searched in the group of its nature.
DIGITALCORE_CATEGORIES: Mapping[MediaType, tuple[int, ...]] = {
    MediaType.MOVIE: (1, 2, 3, 4, 5, 6, 7, 38),
    MediaType.TV: (8, 9, 10, 11, 12, 13, 14, 15),
}

#: The zone ``added`` is read in. The stamp (``2026-08-03 16:43:56``) carries none and the
#: capture cannot tell; +02:00 is the DESIGN's assumption (§ 1.1), unverified. A wrong zone
#: moves ``upload_date`` by a few hours, never the result.
DIGITALCORE_ADDED_TZ = timezone(timedelta(hours=2))

#: What :meth:`DigitalCoreClient.get_categories` answers: the two groups the client searches.
_CATEGORY_NAMES: Mapping[str, str] = {
    "Movies": ",".join(str(i) for i in DIGITALCORE_CATEGORIES[MediaType.MOVIE]),
    "TV": ",".join(str(i) for i in DIGITALCORE_CATEGORIES[MediaType.TV]),
}

#: The request constants the capture recorded (newest first, dead torrents hidden).
_SEARCH_CONSTANTS: Mapping[str, Any] = {
    "limit": DIGITALCORE_SEARCH_LIMIT,
    "index": 0,
    "page": "search",
    "section": "all",
    "sort": "d",
    "order": "desc",
    "dead": "false",
}

_ADDED_FORMAT = "%Y-%m-%d %H:%M:%S"


def _parse_added(value: Any) -> datetime | None:
    """Parse the row's zone-less ``added`` stamp (``2026-08-03 16:43:56``).

    Args:
        value: The raw JSON value.

    Returns:
        A timezone-aware datetime read in :data:`DIGITALCORE_ADDED_TZ`, or ``None`` when the
        value is absent or unreadable (including the all-zero stamp) — an unreadable date
        never loses a result.
    """
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, _ADDED_FORMAT).replace(tzinfo=DIGITALCORE_ADDED_TZ)
    except ValueError:
        return None


def _parse_result(row: Mapping[str, Any]) -> TrackerResult:
    """Map one row of the JSON array to a :class:`TrackerResult`.

    A missing required field (``id``, ``name``, ``size``, ``seeders``, ``leechers``) raises
    ``KeyError`` — the caller wraps the whole parse in
    :func:`~personalscraper.api.tracker._base.wrap_parser_drift`, so a renamed field
    surfaces as an operational :exc:`~personalscraper.api._contracts.ApiError`.

    Args:
        row: One decoded row of the answer.

    Returns:
        The result. ``info_hash`` is ``None`` (not published) and ``download_url`` is the
        RELATIVE download path built from the numeric ``id`` alone. Quality tokens
        (resolution, codec, source, audio, language) come from the shared title parser, as
        for every tracker; the row's own ``language``, free text declared at upload, is kept
        verbatim on ``tracker_language``.
    """
    # ``int()`` makes the id numeric (or raises): nothing else may reach the download path.
    torrent_id = int(row["id"])
    title = str(row["name"])
    category = row.get("category")
    quality = parse_title_quality(title)
    flag = row.get("frileech")

    return TrackerResult(
        provider=ProviderName.DIGITALCORE.value,
        tracker_id=str(torrent_id),
        title=title,
        size=ByteSize.parse(int(row["size"])),
        seeders=int(row["seeders"]),
        leechers=int(row["leechers"]),
        category=str(category) if category is not None else None,
        # RELATIVE on purpose (see the module docstring): header auth must never follow a URL
        # the response names.
        download_url=DIGITALCORE_DOWNLOAD_PATH.format(id=torrent_id),
        info_hash=None,
        source_url=f"{DIGITALCORE_BASE_URL}/torrent/{torrent_id}/",
        is_freeleech=flag == 1,
        freeleech_stated=flag is not None,
        # The API states a flag, no partial factor: free or counted whole, any other value unknown.
        download_factor=0.0 if flag == 1 else 1.0 if flag == 0 else None,
        upload_date=_parse_added(row.get("added")),
        format=quality.get("format"),
        codec=quality.get("codec"),
        source=quality.get("source"),
        resolution=quality.get("resolution"),
        audio=quality.get("audio"),
        language=quality.get("language"),
        # The row's own label, kept verbatim: positive evidence of the language (row 857).
        tracker_language=label_text(row.get("language")),
    )


class DigitalCoreClient(TorrentSearchable, CategoryListable):
    """digitalcore.club over its JSON API v1.

    Composes
    :class:`~personalscraper.api.tracker._contracts.TorrentSearchable`
    and
    :class:`~personalscraper.api.tracker._contracts.CategoryListable`, and
    deliberately not
    :class:`~personalscraper.api.tracker._contracts.AccountStatsReadable` (a normal key is
    blocked from torrent detail and profile data, so the ratio is UNKNOWN — nothing is
    computed locally in its place).

    ``REQUIRED_CREDS`` lists ``DIGITALCORE_API_KEY`` — the key the transport sends as the
    ``X-API-KEY`` header. The announce passkey (``DIGITALCORE_PASSKEY``) is a different,
    optional secret that authenticates nothing here.
    """

    # Mirrors ``ProviderName.DIGITALCORE`` for class-level access (``Named`` protocol).
    provider_name: str = ProviderName.DIGITALCORE.value
    REQUIRED_CREDS: ClassVar[list[str]] = ["DIGITALCORE_API_KEY"]

    @classmethod
    def policy(cls, api_key: str) -> TransportPolicy:
        """Build the defensive JSON transport policy of digitalcore.

        Args:
            api_key: The API key (resolved from the environment by the activation layer).

        Returns:
            A policy with header-based ``ApiKeyAuth`` (``X-API-KEY``), JSON responses, a
            15 s timeout, 3 attempts, a 5-failure / 300 s circuit and 0.5 rps (the rate is
            unpublished).
        """
        return TransportPolicy(
            provider_name=ProviderName.DIGITALCORE,
            base_url=DIGITALCORE_BASE_URL,
            auth=ApiKeyAuth(api_key, param="X-API-KEY", location="header"),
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
            required: Ordered credential env-var names (``[DIGITALCORE_API_KEY]``).
            provider_cfg: Per-tracker config — unused, digitalcore has no construction option.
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
        """Search the tracker, narrowed to the media type's category ids.

        Args:
            query: Free-text search query.
            media_type: Selects the ``categories[]`` ids; a kind with no entry in
                :data:`DIGITALCORE_CATEGORIES` searches every category.
            year: Optional release year — appended to ``searchText`` for a movie search
                only, and never twice (the shared rule of
                :func:`~personalscraper.api.tracker.torznab._build_q`).

        Returns:
            The results in the order the tracker returned them.

        Raises:
            TrackerAuthError: The tracker answered 401 or 403 (a wrong or revoked key).
            ApiError: Any other transport failure, or a payload whose shape drifted.
        """
        params: dict[str, Any] = {"searchText": _build_q(query, media_type, year), **_SEARCH_CONSTANTS}
        categories = DIGITALCORE_CATEGORIES.get(media_type)
        if categories:
            # A list: ``requests`` sends one ``categories[]=<id>`` pair per id.
            params["categories[]"] = list(categories)

        body = self._request(params)
        return wrap_parser_drift(
            ProviderName.DIGITALCORE.value,
            lambda: [_parse_result(row) for row in _rows(body)],
        )

    def get_categories(self) -> dict[str, str]:
        """Return the groups this client searches — static, no request is made.

        No caps document exists for digitalcore, and an invented tree would be a guess.

        Returns:
            ``{"Movies": "1,2,3,4,5,6,7,38", "TV": "8,9,10,11,12,13,14,15"}``.
        """
        return dict(_CATEGORY_NAMES)

    def _request(self, params: dict[str, Any]) -> Any:  # transport's own return type
        """Call the tracker, classifying an HTTP auth failure as such.

        The transport reports every non-2xx as a flat :exc:`ApiError`, which cannot tell
        a broken key from a bad afternoon. 401 / 403 is the one case where it can: the
        credential is wrong and no retry fixes it, so it is re-raised as
        :exc:`TrackerAuthError` — the registry's ``auth`` taxon. Every other status
        propagates verbatim.

        Args:
            params: Query parameters for the search path.

        Returns:
            The decoded JSON body, or the empty list when the answer has no body (:func:`_read_answer`).

        Raises:
            TrackerAuthError: The tracker answered 401 or 403.
            ApiError: Any other transport failure, unchanged, or a 2xx whose body is not JSON.
        """
        try:
            return self._transport.get(path=DIGITALCORE_SEARCH_PATH, params=params, reader=_read_answer)
        except ApiError as exc:
            if exc.http_status in AUTH_HTTP_STATUSES:
                raise TrackerAuthError(
                    provider=ProviderName.DIGITALCORE.value,
                    http_status=exc.http_status,
                    message=exc.message,
                ) from exc
            raise


def _read_answer(response: requests.Response) -> Any:  # a decoded JSON document
    """Read a 2xx answer of the search: no body is a search that found nothing.

    The transport runs it inside the call, so an answer with no body is a success for the circuit
    breaker too, and a body that is not JSON is one failure of the ``api`` kind (the tracker answered),
    which the transport does not retry: the same body would come back.

    Args:
        response: The 2xx answer.

    Returns:
        The decoded JSON document, or ``[]`` when the body is empty, blank or a lone byte-order mark.

    Raises:
        ApiError: The body is not empty and is not JSON. Its message quotes nothing of the body, which
            may be any page a proxy put there; the log keeps the first characters.
    """
    if not response.content.removeprefix(_UTF8_BOM).strip():
        return []
    try:
        return response.json()
    except ValueError as exc:
        log.warning(
            "tracker_answer_not_json",
            tracker=ProviderName.DIGITALCORE.value,
            status=response.status_code,
            content_type=response.headers.get("content-type"),
            body_preview=response.text[:200],
        )
        raise ApiError(
            provider=ProviderName.DIGITALCORE.value,
            http_status=response.status_code,
            message="the answer's body is not JSON",
        ) from exc


def _rows(body: Any) -> list[Mapping[str, Any]]:
    """Return the rows of an answer, which must be the plain JSON array.

    Args:
        body: The decoded JSON body.

    Returns:
        The rows.

    Raises:
        TypeError: *body* is not a list — a shape drift the caller wraps.
    """
    if not isinstance(body, list):
        raise TypeError(f"expected a JSON array of rows, got {type(body).__name__}")
    return body


__all__ = [
    "DIGITALCORE_ADDED_TZ",
    "DIGITALCORE_ANNOUNCE_HOST",
    "DIGITALCORE_BASE_URL",
    "DIGITALCORE_CATEGORIES",
    "DIGITALCORE_DOWNLOAD_PATH",
    "DIGITALCORE_SEARCH_LIMIT",
    "DIGITALCORE_SEARCH_PATH",
    "DigitalCoreClient",
]

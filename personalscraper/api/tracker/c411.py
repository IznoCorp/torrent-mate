"""C411 tracker client — the first named config of the generic Torznab client.

All the protocol logic (HTTP, XML parsing, ``torznab:attr`` flattening, error
taxonomy) lives in ``api/tracker/torznab.py``; this module only declares what
is C411-specific — its :class:`~personalscraper.api.tracker.torznab.TorznabDescriptor`,
its activation credentials and the one thing Torznab does not carry, the account
statistics.

See ``docs/reference/c411-api.md`` for endpoint and field reference.

Field shapes are validated against live samples captured 2026-05-07 in
``docs/reference/_samples/c411/``.

C411 particularities (live-confirmed):
- Torznab/Newznab XML protocol; HttpTransport handles parsing via
  ``response_format='xml'`` (xmltodict).
- API key sent as ``apikey=`` query param (Torznab convention).
- ``<guid>`` is the 40-char infohash (not a URL).
- No item-level ``<category>`` element — only ``torznab:attr name="category"``.
- ``<size>`` is duplicated across ``<size>`` element, ``enclosure[@length]``,
  and ``torznab:attr[size]`` — pick any (we use the dedicated element).
- ``peers`` and ``seeders`` may be equal when no leechers; clamp leechers
  to ``max(0, peers - seeders)``.
- ``downloadvolumefactor`` flags freeleech (=0) / silver-leech (=0.5).
- Caps does NOT advertise ``cat`` in supportedParams — narrowing is via
  ``t=movie`` / ``t=tvsearch`` only.
- Categories use Newznab class as ``@name`` and human label as ``@description``.
- ``enclosure[@url]`` embeds the apikey inline (sensitive — redact in logs).
- Auth failure: HTTP 401 + ``<error code="100" description="..."/>``.

Account statistics (C411's profile guide, not captured): ``GET /api/user/profile``
with ``Authorization: Bearer <key>``, answered in JSON, volumes in bytes. The key
needs the scope ``profile:read``, which C411 does not grant by default: a 403
there is a key without it, which still searches. C411 publishes no ratio field.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, ClassVar

from personalscraper.api._contracts import ApiError, ProviderName
from personalscraper.api.tracker._base import TrackerAccountStats, points_figure, wrap_parser_drift
from personalscraper.api.tracker._contracts import AccountStatsReadable
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker.torznab import TorznabClient, TorznabDescriptor
from personalscraper.api.transport._policy import RateLimitPolicy
from personalscraper.core.units import ByteSize

#: Path of the account statistics endpoint (the JSON surface, not the Torznab one).
C411_ACCOUNT_PATH = "/api/user/profile"

#: C411's second announce host, on a domain distinct from the site's (``docs/reference/c411-api.md`` « Hosts »).
C411_RESERVE_ANNOUNCE_HOST = "tk.c411.tw"

#: C411's dialect of Torznab — the quirks listed in the module docstring,
#: expressed as data. ``item_category_element=False`` (the category exists only
#: as a ``torznab:attr``), ``guid_is_infohash=True`` (``<guid>`` is the raw
#: infohash), no ``search_categories`` (caps advertises no ``cat`` support), ``search_limit=100`` (the caps'
#: maximum; 25 is served without it).
#: ``rate_limit``: C411 refuses the 16th query inside a 60 s window that opens at the first of
#: the 15 (« Retry in 22 seconds » on a 16th call made 37.6 s in, measured on prod). The limiter
#: spaces calls evenly, so 0.2 per second (one every 5 s) is 12 per window, under the 15 with
#: margin: a search pass never waits on a 429.
C411_DESCRIPTOR = TorznabDescriptor(
    provider=ProviderName.C411,
    display_name="C411",
    base_url="https://c411.org",
    item_category_element=False,
    guid_is_infohash=True,
    search_limit=100,
    rate_limit=RateLimitPolicy(requests_per_second=0.2),
)


def _parse_account(body: Mapping[str, Any]) -> TrackerAccountStats:
    """Map the ``/api/user/profile`` answer to :class:`TrackerAccountStats`.

    **The one computed ratio.** C411 publishes the two volumes and no ratio field, and its own site
    shows ``transfer.uploaded.total / transfer.downloaded.total``. The quotient taken here is that
    formula over the tracker's own totals: the one exception to « nothing divides the volumes ».
    A total download of 0 is infinite.

    A missing total raises ``KeyError`` — the caller wraps the call in
    :func:`~personalscraper.api.tracker._base.wrap_parser_drift`.

    Args:
        body: The decoded JSON object.

    Returns:
        The two totals (bytes, credit included) and the site's ratio over them, stamped now. The
        profile publishes no hit-and-run count. Its Zen balance and the Zen ever earned are the account's
        points, absent when the answer gives none; it publishes no hourly rate.
    """
    zen = body.get("zen")
    zen = zen if isinstance(zen, Mapping) else {}
    uploaded = int(body["transfer"]["uploaded"]["total"])
    downloaded = int(body["transfer"]["downloaded"]["total"])
    return TrackerAccountStats(
        provider=ProviderName.C411.value,
        uploaded=ByteSize.parse(uploaded),
        downloaded=ByteSize.parse(downloaded),
        ratio=uploaded / downloaded if downloaded else None,
        bonus=points_figure(zen.get("balance")),
        observed_at=time.time(),
        infinite=downloaded == 0,
        bonus_earned=points_figure(zen.get("totalEarned")),
    )


class C411Client(TorznabClient, AccountStatsReadable):
    """C411 tracker API client over Torznab XML.

    Its search carries no logic of its own: :class:`~personalscraper.api.tracker.torznab.TorznabClient`
    implements the protocol and :data:`C411_DESCRIPTOR` supplies the dialect.
    Composes
    :class:`~personalscraper.api.tracker._contracts.TorrentSearchable`,
    :class:`~personalscraper.api.tracker._contracts.CategoryListable`
    (sub-phase 11.3 — DESIGN §4) and
    :class:`~personalscraper.api.tracker._contracts.AccountStatsReadable`.
    """

    DESCRIPTOR: ClassVar[TorznabDescriptor] = C411_DESCRIPTOR
    # Mirrors ``DESCRIPTOR.provider`` for class-level access (``Named`` protocol);
    # instances get the same value from the descriptor at construction.
    provider_name: str = ProviderName.C411.value
    REQUIRED_CREDS: ClassVar[list[str]] = ["C411_API_KEY"]

    def account_stats(self) -> TrackerAccountStats:
        """Read the account's standing from ``GET /api/user/profile`` (Bearer).

        Returns:
            The two volumes the tracker publishes and the ratio its site shows over them.

        Raises:
            TrackerAuthError: The tracker answered 401: the key is absent or invalid.
            ApiError: 403, the key lacks the profile scope (deliberately no auth error: the key still
                searches, and two auth errors switch the tracker off); any other HTTP failure, a body
                that is not JSON, or a shape that drifted.
            CircuitOpenError: The circuit is OPEN.
        """
        return wrap_parser_drift(self.provider_name, lambda: _parse_account(self._read_profile()))

    def _read_profile(self) -> Any:  # transport's own return type
        """Ask the profile, naming what each refusal status says about the key.

        Returns:
            The decoded JSON body.

        Raises:
            TrackerAuthError: The tracker answered 401.
            ApiError: 403 with a message naming the missing scope, any other failure unchanged.
        """
        try:
            return self._transport.get_json_with_header_key(C411_ACCOUNT_PATH, header="Authorization", prefix="Bearer ")
        except ApiError as exc:
            if exc.http_status == 401:
                raise TrackerAuthError(provider=self.provider_name, http_status=401, message=exc.message) from exc
            if exc.http_status == 403:
                raise ApiError(
                    provider=self.provider_name, http_status=403, message="the key lacks the profile scope"
                ) from exc
            raise

"""Draupnirr tracker client — a named config of the generic Torznab client.

Like ``c411.py`` and ``tr4ker.py``, this module holds no search logic: that lives
in ``api/tracker/torznab.py`` and Draupnirr contributes its
:class:`~personalscraper.api.tracker.torznab.TorznabDescriptor`, its activation
credential and the one thing Torznab does not carry, the account statistics. It is
trackers-t1 DESIGN § 3.1 / phases 2 and 5.

See ``docs/reference/draupnirr-api.md`` for the endpoint reference.

Every fact below is read from the recorded captures of
``docs/reference/_samples/draupnirr/`` (2026-10-04, keys redacted) — never
guessed, and no tracker is called to write or test this client:

- Natively Torznab, ``GET /torznab/api?t=search|movie|tvsearch|caps``,
  authenticated by ``apikey=`` in the query string.
- ``DRAUPNIRR_API_KEY`` is the personal announce key: the site has one secret,
  not a profile key plus a passkey (unlike tr4ker). The same value is embedded in
  every ``.torrent`` URL the search returns (``enclosure[@url]`` carries
  ``?apikey=…``), so the structured logger's URL redaction is what keeps it out of
  the logs.
- A wrong key answers **HTTP 200** with a root ``<error code="100"/>`` document,
  where C411 answers 401. The generic engine classifies a root ``<error/>`` by its
  CODE (100-102 → :exc:`~personalscraper.api.tracker._errors.TrackerAuthError`),
  independently of the status, so no override is needed here — the test suite
  proves it on ``error-auth.xml`` through a real transport.
- Dialect quirks: ``item_category_element=False`` (no ``<category>`` element on any
  captured item; the category is a repeated ``torznab:attr``) and
  ``guid_is_infohash=False`` (``<guid>`` is ``ygrasil-<infohash>``, a legacy prefix
  followed by the hash; the raw hash is the ``infohash`` attr, present on every
  item).
- ``caps`` lists ``cat`` among the supported parameters of ``t=search`` only, and
  not of ``t=movie`` / ``t=tvsearch``: narrowing is by ``t=`` alone, so
  ``search_categories`` stays empty (an invented ``cat=`` is exactly the kind of
  guess that silently returns nothing, as tr4ker found).
- Published limit: 120 requests / minute / key, with a 300 / minute per-IP bucket
  shared with the JSON surface. The 0.5 rps of the defensive profile (30 / minute)
  stays far under it (NE-DOIT-PAS-8).
- The site's media bot rewrites published film / series names, so a cross-seed
  search by release name can miss an identical release; candidates are verified by
  file layout, which is never renamed. A lower hit rate than on c411 / tr4ker is
  expected, not an error.
- Account statistics: ``GET /api/me`` with the key in ``X-Api-Key``, answered in JSON,
  volumes in bytes (capture of 2026-12-03). The published ``ratio`` counts
  ``bonus_upload`` and is never recomputed; ``null`` means infinite.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, ClassVar

from personalscraper.api._contracts import ProviderName
from personalscraper.api.tracker._base import TrackerAccountStats, wrap_parser_drift
from personalscraper.api.tracker._contracts import AccountStatsReadable
from personalscraper.api.tracker._errors import raising_auth_error
from personalscraper.api.tracker.torznab import TorznabClient, TorznabDescriptor
from personalscraper.api.transport._policy import RateLimitPolicy
from personalscraper.core.units import ByteSize

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Path of the account statistics endpoint (the JSON surface, not the Torznab one).
DRAUPNIRR_ACCOUNT_PATH = "/api/me"

#: Draupnirr's dialect of Torznab. Both quirk flags are read from the captures
#: (``search-movie.xml`` / ``search-tv.xml``, 7 items): no ``<category>`` element,
#: and a ``<guid>`` that is ``ygrasil-<infohash>`` rather than the raw hash, whose
#: infohash is the dedicated ``infohash`` attr. ``search_categories`` is empty
#: because ``caps.xml`` lists ``cat`` for ``t=search`` only.
DRAUPNIRR_DESCRIPTOR = TorznabDescriptor(
    provider=ProviderName.DRAUPNIRR,
    display_name="Draupnirr",
    base_url="https://draupnirr.xyz",
    api_path="/torznab/api",
    item_category_element=False,
    guid_is_infohash=False,
    # 30 requests / minute, well under the published 120 / minute / key.
    rate_limit=RateLimitPolicy(requests_per_second=0.5),
)


def _parse_account(body: Mapping[str, Any]) -> TrackerAccountStats:
    """Map the ``/api/me`` answer to :class:`TrackerAccountStats`.

    A missing figure raises ``KeyError`` — the caller wraps the call in
    :func:`~personalscraper.api.tracker._base.wrap_parser_drift`. A ``ratio`` that is
    present and ``null`` is infinite.

    Args:
        body: The decoded JSON object.

    Returns:
        The tracker's own volumes (bytes), ratio, credit balance and hit-and-run count, stamped now.
    """
    ratio = body["ratio"]
    credit = body.get("credits")
    hnr = body.get("hnr_count")
    return TrackerAccountStats(
        provider=ProviderName.DRAUPNIRR.value,
        uploaded=ByteSize.parse(int(body["uploaded"])),
        downloaded=ByteSize.parse(int(body["downloaded"])),
        ratio=None if ratio is None else float(ratio),
        bonus=None if credit is None else float(credit),
        observed_at=time.time(),
        infinite=ratio is None,
        hnr_count=None if hnr is None else int(hnr),
    )


class DraupnirrClient(TorznabClient, AccountStatsReadable):
    """Draupnirr tracker API client over Torznab XML.

    Its search carries no logic of its own: :class:`~personalscraper.api.tracker.torznab.TorznabClient`
    implements the protocol and :data:`DRAUPNIRR_DESCRIPTOR` supplies the dialect.
    Composes
    :class:`~personalscraper.api.tracker._contracts.TorrentSearchable`,
    :class:`~personalscraper.api.tracker._contracts.CategoryListable` and
    :class:`~personalscraper.api.tracker._contracts.AccountStatsReadable`, and
    deliberately not
    :class:`~personalscraper.api.tracker._contracts.FreeleechAware` nor
    :class:`~personalscraper.api.tracker._contracts.TorrentDetailsProvider` (Torznab
    exposes no freeleech re-check nor detail endpoint).

    ``REQUIRED_CREDS`` lists ``DRAUPNIRR_API_KEY`` — the announce key the
    transport sends as the ``apikey=`` query param.
    """

    DESCRIPTOR: ClassVar[TorznabDescriptor] = DRAUPNIRR_DESCRIPTOR
    # Mirrors ``DESCRIPTOR.provider`` for class-level access (``Named`` protocol);
    # instances get the same value from the descriptor at construction.
    provider_name: str = ProviderName.DRAUPNIRR.value
    REQUIRED_CREDS: ClassVar[list[str]] = ["DRAUPNIRR_API_KEY"]

    def account_stats(self) -> TrackerAccountStats:
        """Read the account's standing from ``GET /api/me`` (``X-Api-Key``).

        Returns:
            The volumes, ratio, credit balance and hit-and-run count as the tracker publishes them.

        Raises:
            TrackerAuthError: The tracker answered 401 or 403.
            ApiError: Any other HTTP failure, a body that is not JSON, or a shape that drifted.
            CircuitOpenError: The circuit is OPEN.
        """
        provider = self.provider_name
        return wrap_parser_drift(
            provider,
            lambda: _parse_account(
                raising_auth_error(
                    provider,
                    lambda: self._transport.get_json_with_header_key(DRAUPNIRR_ACCOUNT_PATH, header="X-Api-Key"),
                )
            ),
        )

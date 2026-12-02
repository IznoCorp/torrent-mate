"""Draupnirr tracker client — a named config of the generic Torznab client.

Like ``c411.py`` and ``tr4ker.py``, this module holds no protocol logic:
everything lives in ``api/tracker/torznab.py`` and Draupnirr contributes only its
:class:`~personalscraper.api.tracker.torznab.TorznabDescriptor` plus its
activation credential. It is trackers-t1 DESIGN § 3.1 / phase 2.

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
  guess that silently returns nothing — the tr4ker precedent).
- Published limit: 120 requests / minute / key, with a 300 / minute per-IP bucket
  shared with the JSON surface. The 0.5 rps of the defensive profile (30 / minute)
  stays far under it (NE-DOIT-PAS-8).
- The site's media bot rewrites published film / series names, so a cross-seed
  search by release name can miss an identical release; candidates are verified by
  file layout, which is never renamed. A lower hit rate than on c411 / tr4ker is
  expected, not an error.
- Account statistics (``GET /api/me``) are documented but not captured yet: this
  client does NOT claim ``AccountStatsReadable`` until that phase lands.
"""

from __future__ import annotations

from typing import ClassVar

from personalscraper.api._contracts import ProviderName
from personalscraper.api.tracker.torznab import TorznabClient, TorznabDescriptor
from personalscraper.api.transport._policy import RateLimitPolicy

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


class DraupnirrClient(TorznabClient):
    """Draupnirr tracker API client over Torznab XML.

    Carries no logic of its own: :class:`~personalscraper.api.tracker.torznab.TorznabClient`
    implements the protocol and :data:`DRAUPNIRR_DESCRIPTOR` supplies the dialect.
    Composes
    :class:`~personalscraper.api.tracker._contracts.TorrentSearchable`
    and
    :class:`~personalscraper.api.tracker._contracts.CategoryListable`, and
    deliberately not
    :class:`~personalscraper.api.tracker._contracts.FreeleechAware`,
    :class:`~personalscraper.api.tracker._contracts.TorrentDetailsProvider` nor
    :class:`~personalscraper.api.tracker._contracts.AccountStatsReadable` (Torznab
    exposes no freeleech re-check nor detail endpoint, and the account endpoint has
    no capture yet — nothing is computed locally in its place).

    ``REQUIRED_CREDS`` lists ``DRAUPNIRR_API_KEY`` — the announce key the
    transport sends as the ``apikey=`` query param.
    """

    DESCRIPTOR: ClassVar[TorznabDescriptor] = DRAUPNIRR_DESCRIPTOR
    # Mirrors ``DESCRIPTOR.provider`` for class-level access (``Named`` protocol);
    # instances get the same value from the descriptor at construction.
    provider_name: str = ProviderName.DRAUPNIRR.value
    REQUIRED_CREDS: ClassVar[list[str]] = ["DRAUPNIRR_API_KEY"]

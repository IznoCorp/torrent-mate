"""Atomic capability protocols for the tracker family (DESIGN §4).

Decomposes the historical monolithic ``TrackerClient`` Protocol
(``api/tracker/_base.py``) into 4 single-purpose,
``@runtime_checkable`` protocols. Each concrete tracker composes only
the capabilities it actually implements (DESIGN §4 "Composition par
client") :

- ``C411Client(TorrentSearchable, CategoryListable, AccountStatsReadable)``
  — the first two being every Torznab config's, through ``TorznabClient``

Two of the four capabilities derive from the existing ``TrackerClient``
methods (``search`` → :class:`TorrentSearchable`, ``get_categories`` →
:class:`CategoryListable`). The remaining two —
:class:`FreeleechAware` and :class:`TorrentDetailsProvider` — are
contracts for tracker-side features that today live as fields on
:class:`TrackerResult` rather than as queries (``is_freeleech``) or
are not implemented at all (per-torrent detail page fetch). **No client
implements either one right now** (the only one that did was removed with
its tracker); they remain declared so a tracker that grows the capability
can advertise it explicitly without forcing the others to follow, and so
the "accurate composition" tests can keep asserting that today's clients
do NOT claim them. :class:`AccountStatsReadable` follows the same rule: a
client claims it only on a documented statistics endpoint.

The detail-provider returns the existing :class:`TrackerResult`
dataclass rather than introducing a sibling ``TorrentDetails`` type :
:class:`TrackerResult` already carries the rich fields a detail page
would surface (codec, source, resolution, audio, …), so a parallel
type would duplicate without value. If a future tracker needs to
distinguish a search result from a detail-page payload, the split can
happen at that point.

Phase 1.3 shipped only the contracts; the concrete clients kept their
then-current shape (extending the monolithic ``TrackerClient`` Protocol)
until phase 11 refactored them to compose the atomic capabilities
declared here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from personalscraper.api._contracts import MediaType
from personalscraper.api.tracker._base import TrackerAccountStats, TrackerResult

if TYPE_CHECKING:
    from collections.abc import Mapping

    from personalscraper.conf.models.api_config import TrackerProviderConfig
    from personalscraper.core.event_bus import EventBus


@runtime_checkable
class TorrentSearchable(Protocol):
    """Capability — search a tracker by free-form query + optional filters.

    Signature mirrors the legacy ``TrackerClient.search`` so any tracker
    that already implements the monolithic protocol satisfies this
    capability without code changes.
    """

    def search(
        self,
        query: str,
        media_type: MediaType = MediaType.MOVIE,
        year: int | None = None,
    ) -> list[TrackerResult]: ...


@runtime_checkable
class CategoryListable(Protocol):
    """Capability — enumerate the tracker's category catalog.

    Returns ``{category_label: category_id}`` — the keys are display
    labels (ids repeat across a tracker's tree), the values the
    tracker-side identifiers used in :class:`TrackerResult.category`.
    """

    def get_categories(self) -> dict[str, str]: ...


@runtime_checkable
class FreeleechAware(Protocol):
    """Capability — query whether a torrent is currently freeleech.

    Distinct from the ``is_freeleech`` field on :class:`TrackerResult`,
    which captures the state at search time. This method allows a
    pre-download re-check, surfacing trackers that flip the flag
    asynchronously.
    """

    def is_freeleech(self, torrent_id: str) -> bool: ...


@runtime_checkable
class TorrentDetailsProvider(Protocol):
    """Capability — fetch the per-torrent detail-page payload.

    Returns a :class:`TrackerResult` representing the detail page
    rather than a sibling ``TorrentDetails`` type — the existing
    dataclass already covers the rich detail fields.
    """

    def get_details(self, torrent_id: str) -> TrackerResult: ...


@runtime_checkable
class AccountStatsReadable(Protocol):
    """Capability — read the account's standing from the tracker itself.

    Composed by a client ONLY where the tracker documents a statistics
    endpoint: a capture of it exists (``DraupnirrClient``, ``V3xClient``), or the
    tracker publishes its example answer (``C411Client``). Raises the family's
    existing errors (``TrackerAuthError`` on 401/403, ``ApiError`` otherwise,
    ``CircuitOpenError``) — never a locally computed fallback. C411 differs twice:
    its 403 is a plain ``ApiError`` (a key without the profile scope still
    searches), and its ratio is its site's formula over its own totals.
    """

    def account_stats(self) -> TrackerAccountStats: ...


@runtime_checkable
class TrackerConstructible(Protocol):
    """Capability — construct a tracker client from resolved env credentials.

    The factory dispatches construction UNIFORMLY through ``from_env`` (no
    provider-name literal, no cred-style branch). api-key trackers — every
    tracker wired today — build an HttpTransport from
    ``policy(env[required[0]])``; the contract equally covers a login-style
    tracker that would self-build its authed transport lazily and read extra
    options off ``provider_cfg``.
    """

    @classmethod
    def from_env(
        cls,
        *,
        env: Mapping[str, str],
        event_bus: EventBus,
        required: list[str],
        provider_cfg: TrackerProviderConfig,
    ) -> TorrentSearchable: ...


__all__ = [
    "TorrentSearchable",
    "CategoryListable",
    "FreeleechAware",
    "TorrentDetailsProvider",
    "AccountStatsReadable",
    "TrackerAccountStats",
    "TrackerConstructible",
]

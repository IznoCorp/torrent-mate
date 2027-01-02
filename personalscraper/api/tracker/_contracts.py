"""Atomic capability protocols for the tracker family (DESIGN §4).

Decomposes the historical monolithic ``TrackerClient`` Protocol
(``api/tracker/_base.py``) into single-purpose,
``@runtime_checkable`` protocols. Each concrete tracker composes only
the capabilities it actually implements (DESIGN §4 "Composition par
client") :

- ``C411Client(TorrentSearchable, CategoryListable, AccountStatsReadable)``
  — the first two being every Torznab config's, through ``TorznabClient``

A client claims :class:`AccountStatsReadable` only on a documented
statistics endpoint.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from personalscraper.api._contracts import MediaType
from personalscraper.api.tracker._base import TrackerAccountStats, TrackerResult

if TYPE_CHECKING:
    from collections.abc import Mapping

    from personalscraper.api.transport._policy import RetryPolicy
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
class RecentListable(Protocol):
    """A tracker that lists its newest releases in one request, with no query."""

    def recent(self) -> list[TrackerResult]:
        """List the newest releases, as a search would answer them.

        Returns:
            At most one page, newest first.
        """
        ...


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
        retry: RetryPolicy | None = None,
    ) -> TorrentSearchable: ...


__all__ = [
    "TorrentSearchable",
    "CategoryListable",
    "AccountStatsReadable",
    "TrackerAccountStats",
    "TrackerConstructible",
]

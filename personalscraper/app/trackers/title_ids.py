"""A torrent's title keys for a caller that holds ``app.db`` (K6 DESIGN § 2.1).

A torrent added by hand has no acquisition: the tunnel it went through may still have identified it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.title_ids import title_keys
from personalscraper.app.trackers.media import ids_of

if TYPE_CHECKING:
    from personalscraper.acquire.domain import FollowKind
    from personalscraper.acquire.title_ids import TitleIds
    from personalscraper.app.tunnels.model import Tunnel

__all__ = ["TunnelTitleIds"]


class _TunnelsByHash(Protocol):
    """The slice of the tunnel repository the keys need."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...


class TunnelTitleIds:
    """What ``acquire.db`` knows of a torrent's title, and what its tunnel does."""

    def __init__(self, known: TitleIds, tunnels: _TunnelsByHash) -> None:
        """Add the tunnel's ids to *known*'s.

        Args:
            known: The keys ``acquire.db`` gives.
            tunnels: The tunnel repository of ``app.db``.
        """
        self._known = known
        self._tunnels = tunnels

    def keys_of(self, info_hash: str) -> tuple[str, ...]:
        """Return the title keys of one torrent.

        Args:
            info_hash: The torrent's info-hash, in any case.

        Returns:
            The keys ``acquire.db`` gives, then those of the tunnel's ids it did not name.
        """
        keys = self._known.keys_of(info_hash)
        tunnel = self._tunnels.by_hash(info_hash.lower())
        if tunnel is None or tunnel.kind is None:
            return keys
        # A season's or an episode's torrent is its show's.
        kind: FollowKind = "movie" if tunnel.kind.value == "movie" else "show"
        return tuple(dict.fromkeys((*keys, *title_keys(info_hash, kind, ids_of(tunnel.media_key)))))

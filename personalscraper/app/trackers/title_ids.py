"""A torrent's title keys for a caller that holds ``app.db`` (K6 DESIGN § 2.1).

A torrent added by hand has no acquisition: the tunnel it went through may still have identified it. One whose
filed folder was corrected since bears the title the library holds, no longer the former one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.title_ids import title_keys
from personalscraper.app.trackers.media import ids_of

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.acquire.domain import FollowKind
    from personalscraper.acquire.title_ids import TitleIds
    from personalscraper.app.trackers.corrected import CorrectedMedia
    from personalscraper.app.tunnels.model import Tunnel

__all__ = ["TunnelTitleIds"]


class _TunnelsByHash(Protocol):
    """The slice of the tunnel repository the keys need."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...


class TunnelTitleIds:
    """What ``acquire.db`` knows of a torrent's title, and what its tunnel does."""

    def __init__(self, known: TitleIds, tunnels: _TunnelsByHash, corrected: Callable[[str], CorrectedMedia]) -> None:
        """Add the tunnel's ids to *known*'s.

        Args:
            known: The keys ``acquire.db`` gives.
            tunnels: The tunnel repository of ``app.db``.
            corrected: Reads the torrents whose folder was corrected since, given the one asked about; a caller
                that names a whole list reads them once for it.
        """
        self._known = known
        self._tunnels = tunnels
        self._corrected = corrected

    def keys_of(self, info_hash: str) -> tuple[str, ...]:
        """Return the title keys of one torrent.

        Args:
            info_hash: The torrent's info-hash, in any case.

        Returns:
            The keys ``acquire.db`` gives, then those of the tunnel's ids it did not name; the hash and the
            medium the library holds alone, once its folder was corrected.
        """
        keys = self._known.keys_of(info_hash)
        tunnel = self._tunnels.by_hash(info_hash.lower())
        if tunnel is None or tunnel.kind is None:
            return keys
        since = self._corrected(info_hash).key_of(info_hash, tunnel)
        # A season's or an episode's torrent is its show's.
        kind: FollowKind = "movie" if tunnel.kind.value == "movie" else "show"
        if since is not None:
            return title_keys(info_hash, kind, ids_of(since))
        return tuple(dict.fromkeys((*keys, *title_keys(info_hash, kind, ids_of(tunnel.media_key)))))

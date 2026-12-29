"""``readMediaCrossSeed``'s read: a medium's origin torrents in the client, each with its pairs (K6 DESIGN § 2.7).

A torrent carries the medium when one of the ids known of it is the one asked: the acquisition's that
grabbed it, its follow's, or its tunnel's. The pairs are :class:`~personalscraper.app.trackers.pairs.PairsRead`'s,
those the downloads read carries on the same row.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from personalscraper.app.trackers.corrected import CorrectedMedia, CorrectedMediaRead
from personalscraper.app.trackers.entries import ClientSession, read_client
from personalscraper.app.trackers.entry_tracker import EntryTracker
from personalscraper.app.trackers.media import ids_of

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.app.library.identity import MediaKind
    from personalscraper.app.trackers.pairs import CrossSeedPairView, PairsRead
    from personalscraper.app.tunnels.model import Tunnel
    from personalscraper.conf.models.config import Config
    from personalscraper.core.identity import MediaRef

__all__ = ["MediaCrossSeedOrigin", "MediaCrossSeedRead", "MediaCrossSeedSheet"]


@dataclass(frozen=True)
class MediaCrossSeedOrigin:
    """One origin torrent of a medium (the contract's ``MediaCrossSeedOrigin``).

    Attributes:
        info_hash: The origin's hash, lower-case.
        name: The torrent's name.
        tracker: The tracker it was grabbed on, ``None`` for none of the configured ones.
        pairs: Its cross-seed, tracker by tracker.
        title_excluded: Whether the whole title is excluded.
    """

    info_hash: str
    name: str
    tracker: str | None
    pairs: tuple[CrossSeedPairView, ...]
    title_excluded: bool


@dataclass(frozen=True)
class MediaCrossSeedSheet:
    """What the sheet's cross-seed block reads (the contract's ``MediaCrossSeed``).

    Attributes:
        origins: The medium's origin torrents in the client, empty when none carries it or the client is off.
        client_off: Whether the active client is switched off or none is configured: no torrent is read then,
            which is a state of its own and not an outage.
    """

    origins: tuple[MediaCrossSeedOrigin, ...]
    client_off: bool = False


class _TunnelsByHash(Protocol):
    """The slice of the tunnel repository the read needs."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...


class MediaCrossSeedRead:
    """The cross-seed of one medium's torrents."""

    def __init__(
        self,
        config: Config,
        open_store: Callable[[], AcquireStore],
        tunnels: _TunnelsByHash,
        session: ClientSession,
        *,
        pairs: PairsRead,
        switches: Callable[[], Config],
        corrected: CorrectedMediaRead | None = None,
    ) -> None:
        """Wire the read.

        Args:
            config: The loaded configuration.
            open_store: Opens ``acquire.db`` for one read; the store is closed after it.
            tunnels: The tunnels, read by torrent hash.
            session: Borrows the download client for one listing.
            pairs: Reads the origins' pairs.
            switches: The configuration with its cross-seed switches as they are now.
            corrected: Reads which torrents' folders were corrected since; ``None`` reads nothing.
        """
        self._corrected = corrected
        self._config = config
        self._open_store = open_store
        self._tunnels = tunnels
        self._session = session
        self._pairs = pairs
        self._switches = switches

    def read(self, ref: MediaRef, kind: MediaKind | None = None) -> tuple[MediaCrossSeedOrigin, ...] | None:
        """Read the origins of a medium in the client.

        Args:
            ref: The medium, by the id it is asked with.
            kind: ``"movie"`` or ``"show"`` when the caller knows it. A film and a show can share one
                provider number: a torrent the acquisition knows to carry the other kind is not this
                medium's; one whose kind nothing says (a tunnel's key names none) still is.

        Returns:
            Its origins with their pairs, empty when no torrent carries it; ``None`` when no client
            answers.
        """
        client = read_client(self._config.torrent, self._session)
        if client is None:
            return None
        config = self._switches()
        entry_tracker = EntryTracker(config)
        with closing(self._open_store()) as store:
            carrying = self._carrying(store, client.entries, ref, kind)
            found = self._pairs.read(config, store, carrying)
        return tuple(
            MediaCrossSeedOrigin(
                info_hash=info_hash,
                name=item.name,
                tracker=entry_tracker.of(item),
                pairs=found[info_hash].pairs,
                title_excluded=found[info_hash].title_excluded,
            )
            for item in carrying
            if (info_hash := item.hash.lower()) in found
        )

    def _carrying(
        self, store: AcquireStore, entries: Sequence[TorrentItem], ref: MediaRef, kind: MediaKind | None
    ) -> list[TorrentItem]:
        """Keep the entries whose medium bears the id asked.

        Args:
            store: The open store.
            entries: This instance's entries.
            ref: The medium asked.
            kind: The kind asked, when the caller names one.

        Returns:
            Those entries, in the client's order.
        """
        known: dict[str, list[tuple[MediaRef, MediaKind | None]]] = {}
        for wanted in store.wanted.list_by_grabbed_hashes([item.hash for item in entries]):
            refs = known.setdefault((wanted.grabbed_hash or "").lower(), [])
            refs.append((wanted.media_ref, "movie" if wanted.kind == "movie" else "show"))
            follow = store.follow.get(wanted.followed_id)
            if follow is not None:
                refs.append((follow.media_ref, "movie" if follow.kind == "movie" else "show"))
        corrected = (
            CorrectedMedia()
            if self._corrected is None
            else self._corrected.read(store, [item.hash for item in entries])
        )
        carrying = []
        for item in entries:
            info_hash = item.hash.lower()
            tunnel = self._tunnels.by_hash(info_hash)
            tunnel_ref = None if tunnel is None else ids_of(corrected.key_of(tunnel) or tunnel.media_key)
            named = [*known.get(info_hash, []), *([] if tunnel_ref is None else [(tunnel_ref, None)])]
            if any(_shares_an_id(one, ref) and (kind is None or one_kind in (None, kind)) for one, one_kind in named):
                carrying.append(item)
        return carrying


def _shares_an_id(one: MediaRef, other: MediaRef) -> bool:
    """Say whether two references name one id of the same provider.

    Args:
        one: A reference.
        other: Another.

    Returns:
        ``True`` when a provider's id is set on both and equal.
    """
    return any(
        mine is not None and mine == theirs
        for mine, theirs in ((one.tvdb_id, other.tvdb_id), (one.tmdb_id, other.tmdb_id), (one.imdb_id, other.imdb_id))
    )

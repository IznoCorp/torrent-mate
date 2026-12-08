"""What names the medium of a publication's origin torrent (K7 DESIGN § 2.3).

The ids are those of the acquisition that grabbed the hash and of its follow, else of its tunnel,
as the downloads read names a torrent. The title, the year, the synopsis and the category are those
of the library's rows bearing one of these ids. The sheet the person reads and the one the worker
builds again are drawn through this reader, so that their digests are equal.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol

from personalscraper.acquire.publication_sheet import SheetMedium
from personalscraper.app.trackers.media import follow_title, ids_of, wanted_by_hash
from personalscraper.core.identity import MediaRef

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.app.tunnels.model import Tunnel
    from personalscraper.indexer.library_view import IndexItem, LibraryIndex

__all__ = ["LibrarySheetMedium"]

#: The kind of a library row.
_RowKind = Literal["movie", "show"]


class _TunnelsByHash(Protocol):
    """The slice of the tunnel repository the reader needs."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...


class LibrarySheetMedium:
    """Names a torrent's medium from the acquisition, the tunnels and the library (a ``SheetMediumReader``)."""

    def __init__(self, store: AcquireStore, tunnels: _TunnelsByHash, index: LibraryIndex | None) -> None:
        """Wire the reader.

        Args:
            store: The open acquire store.
            tunnels: The tunnels, read by torrent hash.
            index: ``library.db``; ``None`` when no index is configured.
        """
        self._store = store
        self._tunnels = tunnels
        self._index = index

    def medium_of(self, info_hash: str) -> SheetMedium | None:
        """Name the medium of one torrent.

        Args:
            info_hash: The torrent's info-hash, in any case.

        Returns:
            Its medium, with no category when the library holds none or holds two; ``None`` when no
            id is known of it, or nothing names what the ids point at.

        Raises:
            IndexUnavailable: The configured index cannot be read.
        """
        known = self._known(info_hash.lower())
        if known is None:
            return None
        ref, kind, followed_title = known
        rows = self._rows(ref, kind)
        title = rows[0].title if rows else followed_title
        if title is None:
            return None
        categories = {row.category_id for row in rows}
        return SheetMedium(
            media_ref=ref,
            title=title,
            category=categories.pop() if len(categories) == 1 else None,
            year=rows[0].year if rows else None,
            synopsis=rows[0].overview if rows else None,
        )

    def _known(self, info_hash: str) -> tuple[MediaRef, _RowKind, str | None] | None:
        """Read what ``acquire.db``, else the tunnel, knows of the torrent.

        Args:
            info_hash: The torrent's hash, lower-case.

        Returns:
            ``(ids, kind, follow's title)``, or ``None`` when no id is known.
        """
        wanted = wanted_by_hash(self._store, [info_hash]).get(info_hash)
        if wanted is not None:
            follow = None if wanted.followed_id is None else self._store.follow.get(wanted.followed_id)
            ref = wanted.media_ref
            if follow is not None:
                other = follow.media_ref
                ref = MediaRef(
                    tvdb_id=ref.tvdb_id or other.tvdb_id,
                    tmdb_id=ref.tmdb_id or other.tmdb_id,
                    imdb_id=ref.imdb_id or other.imdb_id,
                )
            # A season's or an episode's torrent is its show's.
            return ref, "movie" if wanted.kind == "movie" else "show", follow_title(self._store, wanted.followed_id)
        tunnel = self._tunnels.by_hash(info_hash)
        if tunnel is None or tunnel.kind is None:
            return None
        tunnel_ref = ids_of(tunnel.media_key)
        if tunnel_ref is None:
            return None
        kind: _RowKind = "movie" if tunnel.kind.value == "movie" else "show"
        return tunnel_ref, kind, follow_title(self._store, tunnel.followed_id)

    def _rows(self, ref: MediaRef, kind: _RowKind) -> list[IndexItem]:
        """Read the library's rows of the medium, by the first of its ids that any row bears.

        Args:
            ref: The medium's ids.
            kind: A film or a show; a number one shares with the other names nothing.

        Returns:
            The rows, empty when the library holds none.
        """
        if self._index is None:
            return []
        with self._index.reader() as reader:
            for provider, provider_id in (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id), ("imdb", ref.imdb_id)):
                if provider_id is None:
                    continue
                rows = [row for row in reader.holders(provider, str(provider_id)) if row.kind == kind]
                if rows:
                    return rows
        return []

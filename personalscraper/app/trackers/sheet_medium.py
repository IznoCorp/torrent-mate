"""What names the medium of a publication's origin torrent (K7 DESIGN § 2.3).

The ids are those of the acquisition that grabbed the hash and of its follow, else of its tunnel,
as the downloads read names a torrent. The title, the year, the synopsis and the category are those
of the library's rows bearing one of these ids. The sheet the person reads and the one the worker
builds again are drawn through this reader, so that their digests are equal.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Literal, Protocol, cast

from personalscraper.acquire.publication_sheet import SheetMedium, tmdb_poster
from personalscraper.app.trackers.media import follow_title, ids_of, taken_instead, wanted_by_hash
from personalscraper.core.identity import MediaRef
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.catalogue import ProviderLookup
    from personalscraper.api.metadata._base import MediaDetails
    from personalscraper.app.tunnels.model import Tunnel
    from personalscraper.indexer.library_view import IndexItem, LibraryIndex

__all__ = ["LibrarySheetMedium", "TmdbPosters", "library_medium_factory"]

log = get_logger("app.trackers.sheet_medium")

#: The kind of a library row.
_RowKind = Literal["movie", "show"]


class _TunnelsByHash(Protocol):
    """The slice of the tunnel repository the reader needs."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...


class _TmdbDetails(Protocol):
    """The two TMDB calls a poster is read by: the provider's own client answers both."""

    def get_tv(self, provider_id: int | str) -> MediaDetails:
        """Return a show's details."""
        ...

    def get_movie(self, provider_id: int | str) -> MediaDetails:
        """Return a film's details."""
        ...


class PosterSource(Protocol):
    """Port: the TMDB poster of a medium."""

    def poster_of(self, tmdb_id: int, kind: _RowKind) -> str | None:
        """Return the medium's TMDB poster link, ``None`` when TMDB gives none."""
        ...


class TmdbPosters:
    """Reads a medium's poster through the application's TMDB client (its key), memoizing the links it found."""

    def __init__(self, providers: ProviderLookup) -> None:
        """Keep where the TMDB client is found; nothing is built or asked yet.

        Args:
            providers: The application's provider lookup.
        """
        self._providers = providers
        self._found: dict[tuple[_RowKind, int], str] = {}
        self._lock = threading.Lock()

    def poster_of(self, tmdb_id: int, kind: _RowKind) -> str | None:
        """Return the first poster TMDB lists for the medium, at the size a presentation shows.

        A link found is kept for the process, so a sheet rendered again asks TMDB nothing. A client that is
        not available, a failed call or a medium with no poster gives ``None`` and is asked again at the next
        render: the sheet is read all the same, with no poster block.

        Args:
            tmdb_id: The medium's TMDB id.
            kind: A film or a show; their numbers are two spaces.

        Returns:
            The link, ``None`` for none.
        """
        key = (kind, tmdb_id)
        with self._lock:
            found = self._found.get(key)
        if found is not None:
            return found
        client = cast("_TmdbDetails | None", self._providers.get("tmdb"))
        if client is None:
            return None
        try:
            details = client.get_movie(tmdb_id) if kind == "movie" else client.get_tv(tmdb_id)
        except Exception as exc:  # noqa: BLE001 — a TMDB failure must not stop a sheet from being read
            log.warning("app.trackers.sheet_medium.poster_unread", tmdb_id=tmdb_id, error=type(exc).__name__)
            return None
        link = next((tmdb_poster(item.url, size="w500") for item in details.images if item.type == "poster"), None)
        if link is not None:
            with self._lock:
                self._found[key] = link
        return link


class LibrarySheetMedium:
    """Names a torrent's medium from the acquisition, the tunnels and the library (a ``SheetMediumReader``)."""

    def __init__(
        self,
        store: AcquireStore,
        tunnels: _TunnelsByHash,
        index: LibraryIndex | None,
        posters: PosterSource | None = None,
    ) -> None:
        """Wire the reader.

        Args:
            store: The open acquire store.
            tunnels: The tunnels, read by torrent hash.
            index: ``library.db``; ``None`` when no index is configured.
            posters: Where a TMDB poster is read when the library's NFO names none; ``None`` asks nobody.
        """
        self._store = store
        self._tunnels = tunnels
        self._index = index
        self._posters = posters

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
            poster_url=self._poster(ref, kind, rows[0].poster_url if rows else None),
        )

    def _poster(self, ref: MediaRef, kind: _RowKind, named: str | None) -> str | None:
        """Return the poster link of the medium: the NFO's when it is a TMDB one, else TMDB's own.

        Args:
            ref: The medium's ids.
            kind: A film or a show.
            named: The poster the library's NFO names, whatever its host.

        Returns:
            TMDB's poster when the NFO's is not a TMDB link (TVDB artwork, say) and the medium has a TMDB id
            and TMDB lists a poster; else the NFO's, which the sheet then shows or leaves out as it is.
        """
        if tmdb_poster(named) is not None or self._posters is None or ref.tmdb_id is None:
            return named
        return self._posters.poster_of(ref.tmdb_id, kind) or named

    def _known(self, info_hash: str) -> tuple[MediaRef, _RowKind, str | None] | None:
        """Read what ``acquire.db``, else the tunnel, knows of the torrent.

        Args:
            info_hash: The torrent's hash, lower-case.

        Returns:
            ``(ids, kind, follow's title)``, or ``None`` when no id is known or the torrent holds another film.
        """
        wanted = wanted_by_hash(self._store, [info_hash]).get(info_hash)
        if taken_instead(self._store, wanted) is not None:
            return None  # another film than the one asked for: its sheet would describe the wrong one
        if wanted is not None:
            follow = self._store.follow.get(wanted.followed_id)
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
                rows = reader.holders(provider, str(provider_id), kind=kind)
                if rows:
                    return rows
        return []


def library_medium_factory(
    tunnels: _TunnelsByHash,
    index_of: Callable[[], LibraryIndex | None],
    posters: PosterSource | None,
) -> Callable[[AcquireStore], LibrarySheetMedium]:
    """Return the factory a publication service names a sheet's medium with.

    Every medium the factory builds reads its poster through the same ``posters``, so the memo of a
    :class:`TmdbPosters` serves the whole process rather than one sheet build.

    Args:
        tunnels: The tunnels, read by torrent hash.
        index_of: Opens the library index for one build; ``None`` when no index is configured.
        posters: The poster source, built once by the caller.

    Returns:
        A factory taking the acquire store of one build.
    """
    return lambda store: LibrarySheetMedium(store, tunnels, index_of(), posters)

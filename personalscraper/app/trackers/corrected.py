"""Which medium a torrent holds, when it is not the one its request names: corrected since, or identified otherwise.

A correction is a journey of its own on the library folder: the torrent's keeps the key it was filed under. What
joins them is the folder, which a correction's rename moves in ``acquire.db`` with the seeding obligations. Before
any correction, the torrent's own journey says what it was identified as, as En cours reads it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Protocol

from personalscraper.app.trackers.media import (
    HeldMedium,
    follow_title,
    held_instead,
    ids_of,
    ids_of_keys,
    journey_medium,
    library_title,
    wanted_by_hash,
)
from personalscraper.core.path_forms import path_key

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.app.tunnels.model import FiledRelease, LibraryCorrection, Tunnel, TunnelId
    from personalscraper.app.tunnels.read_model import SheetMedium
    from personalscraper.core.identity import MediaRef

__all__ = ["CorrectedMedia", "CorrectedMediaRead"]


class _Corrections(Protocol):
    """The slice of the tunnel repository the read needs."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...

    def by_hashes(self, hashes: Iterable[str]) -> dict[str, Tunnel]:
        """Return the tunnel of each torrent of a list that has one."""
        ...

    def library_corrections(self) -> list[LibraryCorrection]:
        """Return the corrections of library folders, oldest first."""
        ...

    def filed_by(self, tunnel_id: TunnelId) -> list[FiledRelease]:
        """Return the records in place that carry a tunnel."""
        ...


class CorrectedMedia:
    """Which of a list's torrents had their filed folder corrected since."""

    def __init__(
        self,
        corrections: Iterable[LibraryCorrection] = (),
        folders: Mapping[str, LibraryCorrection] | None = None,
        held_key: Callable[[Path, str | None], str | None] | None = None,
    ) -> None:
        """Keep what was read.

        Args:
            corrections: The corrections, oldest first.
            folders: The latest correction of the folder each torrent was filed in, by lower-case hash.
            held_key: Reads the key a library folder's own sheet names, given the one its correction carries.
        """
        self._folders = folders or {}
        self._of_release = {(one.release_name, one.chosen_at): one for one in corrections if one.chosen_at is not None}
        self._held_key = held_key
        self._sheets: dict[str, str | None] = {}

    @property
    def empty(self) -> bool:
        """Whether no library folder was ever corrected."""
        return not self._folders and not self._of_release

    def key_of(self, info_hash: str, tunnel: Tunnel | None) -> str | None:
        """Return the medium a torrent's folder became after its journey filed it: what every screen names it by.

        Args:
            info_hash: The torrent, in any letter case.
            tunnel: Its journey, if any.

        Returns:
            Its key; ``None`` where the journey, or the acquisition that grabbed it, still says it.
        """
        correction = self.correction_of(info_hash, tunnel)
        key = None if correction is None else self.key_held(correction)
        return key if tunnel is None or key != tunnel.media_key else None

    def correction_of(self, info_hash: str, tunnel: Tunnel | None) -> LibraryCorrection | None:
        """Return the last correction of a torrent's folder made after its journey filed it, finished or not.

        Args:
            info_hash: The torrent, in any letter case.
            tunnel: Its journey, if any.

        Returns:
            It; ``None`` for a folder never corrected since.
        """
        # A TORRENT WHOSE FOLDER IS RECORDED NOWHERE (added by hand, its tracker unknown) is found by its release,
        # which the correction of its own journey carries.
        correction = self._folders.get(info_hash.lower())
        if correction is None and tunnel is not None and tunnel.chosen_at is not None:
            correction = self._of_release.get((tunnel.release_name, tunnel.chosen_at))
        if correction is not None and tunnel is not None and correction.opened_at < tunnel.created_at:
            return None
        return correction

    def key_held(self, correction: LibraryCorrection) -> str | None:
        """Return the medium a correction's folder holds, its sheet read once and only while the scrape has not passed.

        Args:
            correction: The correction.

        Returns:
            Its key, if any.
        """
        if not correction.unfinished or self._held_key is None:
            return correction.media_key
        if correction.folder not in self._sheets:
            self._sheets[correction.folder] = self._held_key(Path(correction.folder), correction.media_key)
        return self._sheets[correction.folder]


class CorrectedMediaRead:
    """Reads them for a whole list at once: a few hundred torrents cost what one does."""

    def __init__(
        self,
        tunnels: _Corrections,
        held_key: Callable[[Path, str | None], str | None],
        identified: Callable[[Tunnel, Sequence[MediaRef]], SheetMedium | None] | None = None,
    ) -> None:
        """Wire the read.

        Args:
            tunnels: The journeys, whose corrections are read in one query.
            held_key: Reads the key a library folder's own sheet names, given the one its correction carries.
            identified: Reads the medium a journey was identified as when it is none of those asked for
                (``app.tunnels.plex.identification_under``); ``None`` for a reader that only asks what was corrected.
        """
        self._identified = identified
        self._tunnels = tunnels
        self._held_key = held_key

    def read(self, store: AcquireStore, hashes: Iterable[str] | None = None) -> CorrectedMedia:
        """Read the corrections of some torrents' folders.

        Args:
            store: The open acquire store.
            hashes: The torrents, in any letter case; ``None`` for every one.

        Returns:
            Theirs; nothing is read of ``acquire.db`` where nothing was ever corrected.
        """
        corrections = self._tunnels.library_corrections()
        if not corrections:
            return CorrectedMedia()
        latest = {path_key(one.folder): one for one in corrections}
        listed = None if hashes is None else {info_hash.lower() for info_hash in hashes}
        folders: dict[str, LibraryCorrection] = {}
        for info_hash, filed in store.seed.filed_paths():
            if listed is None or info_hash in listed:
                place = PurePosixPath(path_key(filed))
                folder = next((str(one) for one in (place, *place.parents) if str(one) in latest), None)
                if folder is not None:
                    folders[info_hash] = latest[folder]
        return CorrectedMedia(corrections, folders, self._held_key)

    def keys(
        self, store: AcquireStore, hashes: Iterable[str], journeys: Mapping[str, Tunnel] | None = None
    ) -> dict[str, str]:
        """Read the medium each torrent of a list is since a correction, for a read that holds no journey.

        Args:
            store: The open acquire store.
            hashes: The torrents, in any letter case.
            journeys: Their journeys by lower-case hash, where the caller read them; ``None`` reads them.

        Returns:
            Lower-case hash → its key, for those a correction made another medium; no journey is read where nothing
            was ever corrected.
        """
        listed = {info_hash.lower() for info_hash in hashes}
        corrected = self.read(store, listed)
        if corrected.empty:
            return {}
        carried = self._tunnels.by_hashes(listed) if journeys is None else journeys
        found = {one: corrected.key_of(one, carried.get(one)) for one in listed}
        return {info_hash: key for info_hash, key in found.items() if key is not None}

    def identified(self, store: AcquireStore, wanted: WantedItem | None, tunnel: Tunnel | None) -> SheetMedium | None:
        """Read the medium a torrent's journey was identified as, when it is another than the one it was grabbed for.

        Args:
            store: The open acquire store.
            wanted: The acquisition that grabbed it, if any.
            tunnel: Its journey, if any.

        Returns:
            It; ``None`` when it is the one asked for, or when nothing tells them apart.
        """
        if self._identified is None or wanted is None or tunnel is None:
            return None
        follow = store.follow.get(wanted.followed_id)
        return self._identified(tunnel, [wanted.media_ref, *([] if follow is None else [follow.media_ref])])

    def identified_title(self, store: AcquireStore, info_hash: str) -> str | None:
        """Name the medium one torrent was identified as, for a notification.

        Args:
            store: The open acquire store.
            info_hash: The torrent, lower case.

        Returns:
            Its title; ``None`` when the request names it rightly.
        """
        wanted = wanted_by_hash(store, [info_hash]).get(info_hash)
        medium = self.identified(store, wanted, self._tunnels.by_hash(info_hash))
        return None if medium is None else medium.title

    def own(self, store: AcquireStore, info_hash: str) -> HeldMedium | None:
        """Read the medium of a torrent no acquisition grabbed, as its own journey says it.

        Args:
            store: The open acquire store.
            info_hash: The torrent, lower case.

        Returns:
            It (:func:`~personalscraper.app.trackers.media.journey_medium`).
        """
        return journey_medium(store, self._tunnels.by_hash(info_hash), self._tunnels.filed_by)

    def held(
        self, store: AcquireStore, wanted: Mapping[str, WantedItem], hashes: Iterable[str] = ()
    ) -> dict[str, HeldMedium]:
        """Read the medium each torrent of a list holds, where its request does not say it.

        A correction has the last word; before any, what its journey was identified as. A torrent nothing grabbed has
        no request: its own journey says it.

        Args:
            store: The open acquire store.
            wanted: The acquisitions, by the lower-case hash each grabbed.
            hashes: Every torrent of the list, in any letter case.

        Returns:
            Lower-case hash → the medium; a torrent its request names rightly is absent.
        """
        direct = {info_hash.lower() for info_hash in hashes} - set(wanted)
        # ONCE FOR THE WHOLE LIST: the obligations of a year are as many journeys.
        journeys = self._tunnels.by_hashes([*wanted, *direct])
        since = self.keys(store, wanted, journeys)
        found: dict[str, HeldMedium] = {}
        for info_hash, item in wanted.items():
            if (key := since.get(info_hash)) is not None:
                other = held_instead(store, item, key)
                title, ids = (
                    (follow_title(store, item.followed_id), item.media_ref)
                    if other is None
                    else (library_title(other, "movie" if item.kind == "movie" else "show"), ids_of(other))
                )
                found[info_hash] = HeldMedium(title, ids, item.season, item.episode)
            elif (medium := self.identified(store, item, journeys.get(info_hash))) is not None:
                found[info_hash] = HeldMedium(medium.title, ids_of_keys(medium.keys), item.season, item.episode)
        corrections = self.keys(store, direct, journeys) if direct else {}
        for info_hash in direct:
            own = journey_medium(store, journeys.get(info_hash), self._tunnels.filed_by)
            if (key := corrections.get(info_hash)) is not None:
                season, episode = (None, None) if own is None else (own.season, own.episode)
                found[info_hash] = HeldMedium(library_title(key, None), ids_of(key), season, episode)
            elif own is not None:
                found[info_hash] = own
        return found

"""Which medium the library holds of a torrent whose filed folder was corrected since (« Corriger »).

A correction is a journey of its own on the library folder: the torrent's keeps the key it was filed under. What
joins them is the folder, which a correction's rename moves in ``acquire.db`` with the seeding obligations.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Protocol

from personalscraper.core.path_forms import path_key

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.app.tunnels.model import LibraryCorrection, Tunnel

__all__ = ["CorrectedMedia", "CorrectedMediaRead"]


class _Corrections(Protocol):
    """The slice of the tunnel repository the read needs."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...

    def library_corrections(self) -> list[LibraryCorrection]:
        """Return the corrections of library folders, oldest first."""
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

    def __init__(self, tunnels: _Corrections, held_key: Callable[[Path, str | None], str | None]) -> None:
        """Wire the read.

        Args:
            tunnels: The journeys, whose corrections are read in one query.
            held_key: Reads the key a library folder's own sheet names, given the one its correction carries.
        """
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

    def keys(self, store: AcquireStore, hashes: Iterable[str]) -> dict[str, str]:
        """Read the medium each torrent of a list is since a correction, for a read that holds no journey.

        Args:
            store: The open acquire store.
            hashes: The torrents, in any letter case.

        Returns:
            Lower-case hash → its key, for those a correction made another medium; no journey is read where nothing
            was ever corrected.
        """
        listed = {info_hash.lower() for info_hash in hashes}
        corrected = self.read(store, listed)
        if corrected.empty:
            return {}
        found = {one: corrected.key_of(one, self._tunnels.by_hash(one)) for one in listed}
        return {info_hash: key for info_hash, key in found.items() if key is not None}

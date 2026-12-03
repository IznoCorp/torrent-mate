"""« Retirer de qBittorrent »: remove a client entry and its siblings (K5 DESIGN § 2.6, E6).

The operator's own gesture on a torrent's entry. A cross-seed is the same files under another entry, so
the entries sharing the asked entry's ``content_path`` leave together. No file under a configured
library disk is ever deleted (O-14 A): such an entry leaves with its files kept, and the answer says so.
In a shared client only this instance's entries are removed; files another instance's entry also
holds stay.
Each running seed obligation of the entries that left is released ``removedHere`` at the gesture, never
breached.
"""

from __future__ import annotations

import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.acquire.events import SeedObligationReleased, TorrentRemoved
from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.app.trackers.entries import own_entries
from personalscraper.app.trackers.entry_tracker import EntryTracker
from personalscraper.indexer.destructive_journal import OP_DELETE, record_destruction
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import TorrentController, TorrentLister
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

    class _RemovableTorrentClient(TorrentLister, TorrentController, Protocol):
        """The client capabilities the removal needs: list the entries, delete one."""


log = get_logger("app.trackers.removal")

#: The reason the released obligations and the emitted events carry.
_REMOVED_HERE: Final = "removedHere"


class DownloadNotFound(AppNotFound):
    """The hash is not an entry of the download client (``download.not_found``)."""

    def __init__(self, info_hash: str) -> None:
        """Name the hash asked.

        Args:
            info_hash: The hash that no entry of the client carries.
        """
        super().__init__(
            f"The download client holds no entry with the hash {info_hash}.", code=RefusalCode.DOWNLOAD_NOT_FOUND
        )


@dataclass(frozen=True)
class Removal:
    """What a removal did.

    Attributes:
        removed: The hashes of the entries that left the client, the asked entry's and its siblings'.
        released_on: The trackers whose running obligation the removal released, each once.
        files_kept: The hashes of the entries whose files were NOT deleted although deletion was asked,
            because they sit under a library disk (O-14 A), or another instance's entry holds them too.
            Empty when deletion was not asked.
    """

    removed: tuple[str, ...]
    released_on: tuple[str, ...]
    files_kept: tuple[str, ...]


def _folded(path: Path) -> str:
    """Return *path* made comparable to a library root: resolved, Unicode-composed and case-folded.

    The filesystem is case-insensitive, macOS and NTFS reach one accented folder under a composed (NFC)
    or a decomposed (NFD) name, and a guard errs towards keeping files: two paths that differ only by
    letter case or by Unicode form are the same path here.

    Args:
        path: A path, existing or not.

    Returns:
        Its resolved text, composed and case-folded.
    """
    composed = unicodedata.normalize("NFC", str(path.resolve()))
    return unicodedata.normalize("NFC", composed.casefold())


def _is_inside(inner: str, outer: str) -> bool:
    """Say whether the folded path *inner* is *outer* or sits below it.

    Args:
        inner: A folded path.
        outer: A folded path.

    Returns:
        ``True`` when *inner* is *outer* or a descendant of it.
    """
    return inner == outer or inner.startswith(outer.rstrip("/") + "/")


def _overlaps(path: Path, root: str) -> bool:
    """Say whether deleting *path* could touch the library disk *root*.

    It does when the path is the root or below it (library media), and when the root is below the path
    (a folder that holds a disk).

    Args:
        path: The path to place.
        root: A folded library root.

    Returns:
        ``True`` when either contains the other.
    """
    folded = _folded(path)
    return _is_inside(folded, root) or _is_inside(root, folded)


class DownloadRemoval:
    """Removes a client entry and its siblings, keeping every file under a library disk.

    Attributes:
        _client: The download client, listed and deleted from.
        _store: The acquire store whose running obligations are released.
        _event_bus: The bus ``TorrentRemoved`` is emitted on.
        _library_db: The library index, whose destructive journal records the files that went.
        _clock: The wall clock, in epoch seconds.
        _torrent: The ``torrent`` section: which entries of a shared client are this instance's.
        _library_roots: The configured disks' resolved, composed, case-folded paths.
        _guard_usable: ``False`` when the disk list is empty or holds a path that is not absolute: every
            entry's files are then kept.
        _entry_tracker: Resolves the tracker an entry runs on.
    """

    def __init__(
        self,
        config: Config,
        client: _RemovableTorrentClient,
        store: AcquireStore,
        event_bus: EventBus,
        *,
        library_db: Path,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Wire the removal.

        Args:
            config: The loaded configuration; its disks are the library guard, its trackers name the entries.
            client: The download client.
            store: The acquire store.
            event_bus: The bus ``TorrentRemoved`` is emitted on.
            library_db: Absolute path of ``library.db``, whose destructive journal records the deletions.
            clock: The wall clock, in epoch seconds.
        """
        self._client = client
        self._store = store
        self._event_bus = event_bus
        self._library_db = library_db
        self._clock = clock
        self._torrent = config.torrent
        self._library_roots = tuple(_folded(disk.path) for disk in config.disks)
        # A guard with no disk to compare to, or with a disk that is no absolute path (it would resolve
        # against the working directory), proves nothing: it fails CLOSED and keeps every file.
        self._guard_usable = bool(config.disks) and all(
            str(disk.path) not in ("", ".") and disk.path.is_absolute() for disk in config.disks
        )
        if not self._guard_usable:
            log.error("app.trackers.removal.guard_unusable", disks=len(config.disks))
        self._entry_tracker = EntryTracker(config)

    def remove(self, info_hash: str, delete_files: bool, actor: str) -> Removal:
        """Remove the entry and its siblings from the client.

        Steps (DESIGN § 2.6): the siblings are every entry of this instance with the same
        ``content_path``; the entries under a library disk, or sharing their files with another instance,
        keep their files; the client deletes each sibling, the shared files once and
        with the asked entry, last; the files that went are journaled; each running obligation of an entry
        that left is released ``removedHere``; ``TorrentRemoved`` is emitted for each entry.

        Args:
            info_hash: The asked entry's hash, in any letter case.
            delete_files: Whether the entries' files leave the disk with them.
            actor: Who asked, recorded in the destructive journal.

        Returns:
            The entries that left, the trackers released, the entries whose files were kept.

        Raises:
            DownloadNotFound: When the client holds no entry of this instance with that hash.
        """
        wanted = info_hash.lower()
        listed = self._client.get_by_hashes(self._client.get_all_hashes())
        entries = {item.hash.lower(): item for item in own_entries(listed, self._torrent)}
        asked = entries.get(wanted)
        if asked is None:
            raise DownloadNotFound(wanted)

        siblings = [
            item
            for hash_, item in entries.items()
            if hash_ != wanted and asked.content_path is not None and item.content_path == asked.content_path
        ]
        # The asked entry goes last: it carries the shared files, so a failure before it leaves every
        # entry still pointing at files that exist.
        ordered = [*siblings, asked]

        # Decided once for the shared path: the siblings are the same files, so if the files of ANY of
        # them are the library's, none of them deletes them, and the answer says so for all. The same
        # when an entry of another instance holds that path: it stays in the client, its files with it.
        shared_outside = asked.content_path is not None and any(
            item.content_path == asked.content_path and item.hash.lower() not in entries for item in listed
        )
        keep_files = delete_files and (shared_outside or any(self._under_library(item) for item in ordered))
        files_kept = [item.hash.lower() for item in ordered] if keep_files else []
        # The last entry (the asked one) carries the files, once.
        carrier = ordered[-1] if delete_files and not keep_files else None

        removed: list[str] = []
        released_on: list[str] = []
        for item in ordered:
            item_hash = item.hash.lower()
            self._client.delete(item.hash, delete_files=item is carrier)
            removed.append(item_hash)
            if item is carrier:
                record_destruction(
                    self._library_db,
                    op=OP_DELETE,
                    path=item.content_path or Path(item.save_path),
                    actor=actor,
                    detail=f"Removed from the download client with its files: {item.name}",
                )
            released_on.extend(self._release(item_hash))
            # The mark is claimed so the reconcile pass that later sees this hash gone does not announce
            # it a second time, as « goneFromClient », for a removal the application made.
            self._claim_gone(item_hash)
            self._event_bus.emit(
                TorrentRemoved(info_hash=item_hash, tracker=self._entry_tracker.of(item), by=_REMOVED_HERE)
            )

        log.info(
            "app.trackers.removal.removed",
            info_hash=wanted,
            removed=len(removed),
            files_kept=len(files_kept),
            released_on=sorted(set(released_on)),
        )
        return Removal(
            removed=tuple(removed),
            released_on=tuple(dict.fromkeys(released_on)),
            files_kept=tuple(files_kept),
        )

    def _under_library(self, item: TorrentItem) -> bool:
        """Say whether deleting *item*'s files could touch a library disk.

        The guard keeps the files whenever it cannot prove they sit outside the library: a content path or
        a save directory that is a library root, below one or above one, no location known, or no usable
        disk list.

        Args:
            item: A client entry.

        Returns:
            ``True`` when its files must be kept.
        """
        if not self._guard_usable:
            return True
        locations = [item.content_path] if item.content_path is not None else []
        if item.save_path:
            locations.append(Path(item.save_path))
        if not locations:
            return True
        return any(_overlaps(location, root) for location in locations for root in self._library_roots)

    def _claim_gone(self, info_hash: str) -> None:
        """Mark a removed hash as announced gone, fail-soft: the removal itself is done.

        Args:
            info_hash: The removed entry's lower-case hash.
        """
        try:
            self._store.download_marks.try_mark_gone(info_hash)
        except Exception as exc:  # noqa: BLE001 — fail-soft: an advisory mark never undoes a removal
            log.warning("app.trackers.removal.gone_mark_failed", info_hash=info_hash, error=str(exc))

    def _release(self, info_hash: str) -> list[str]:
        """Release the running obligations of one removed entry.

        Args:
            info_hash: The removed entry's lower-case hash.

        Returns:
            The tracker of each obligation this call released, each announced by ``SeedObligationReleased``
            once stored; an obligation already released stays so and is not announced.
        """
        now = int(self._clock())
        released: list[str] = []
        for obligation in self._store.seed.list_unreleased():
            if obligation.info_hash.lower() != info_hash or obligation.id is None:
                continue
            if self._store.seed.release(obligation.id, now, _REMOVED_HERE):
                released.append(obligation.source_tracker)
                # After the write: the push says « released » only of an obligation that is.
                self._event_bus.emit(
                    SeedObligationReleased(
                        info_hash=info_hash, source_tracker=obligation.source_tracker, released_by=_REMOVED_HERE
                    )
                )
        return released

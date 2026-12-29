"""The category folders of the disks: a location of a Plex section, which is there even when it holds nothing.

A section whose location is missing keeps its trash (:class:`~personalscraper.app.library.deletion.TrashKept`): a disk
that dropped off looks the same, and emptying the trash then would take the whole disk from Plex. So a deletion never
removes the category folder it empties, and one that lacks is made again here, but only where its absence is no sign of
a disk away: the disk is configured, really mounted (and, in a sandbox, marked as its own), its root answers a listing
that lacks the folder, and the index holds nothing in it. Anywhere else the location stays missing, and the trash kept.

A location that is there and empty is no better for Plex: it too looks like a disk away, and the scan takes nothing out
of it, so the last medium of a category was listed for ever. On the same proofs, an emptied category folder holds one
empty hidden file (:data:`~personalscraper.core.dispatch_marks.PLEX_SCAN_MARK`) while Plex scans it, and no longer: it
is taken back once the scan has ended. On a disk that goes away the file goes too, and Plex protects itself as it does.
One left behind means nothing to any reader, and :meth:`CategoryFolders.sweep` takes it out.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.errors import AppUnavailable
from personalscraper.app.library.listing import open_reader
from personalscraper.conf.resolver import folder_for
from personalscraper.core.dispatch_marks import PLEX_SCAN_MARK
from personalscraper.core.listed_absent import listed_absent
from personalscraper.core.path_forms import fold_text
from personalscraper.dispatch.disk_scanner import get_disk_status
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexSection
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig
    from personalscraper.indexer.library_view import LibraryIndex

__all__ = ["CategoryFolders"]

log = get_logger("app.library.category_folders")

#: How old a mark is before it is one left behind: well past the longest wait for a scan.
_LEFT_AFTER_S: Final = 10 * 60.0


@dataclass(frozen=True)
class CategoryFolders:
    """The category folders of the configured disks, as Plex's locations.

    Attributes:
        config: The configuration, naming the disks and their categories.
        index: The library: a folder it still holds media in is never made nor marked, its absence is an anomaly.
        clock: The epoch clock.
    """

    config: Config
    index: LibraryIndex
    clock: Callable[[], float] = time.time

    def restore(self, section: PlexSection) -> tuple[Path, ...]:
        """Make again the category folders a Plex section indexes and that lack from a disk that is there.

        Args:
            section: The section.

        Returns:
            The folders made.
        """
        wanted = {fold_text(location.rstrip("/")) for location in section.locations}
        made: list[Path] = []
        for disk in self.config.disks:
            lacking = [
                folder
                for folder in self._of(disk)
                if fold_text(str(folder)) in wanted and listed_absent(folder, disk.path)
            ]
            for folder in self._holding_nothing(disk, lacking):
                try:
                    folder.mkdir()
                except OSError as exc:
                    log.warning("app.library.category_folder_not_made", path=str(folder), error=type(exc).__name__)
                    continue
                log.info("app.library.category_folder_made", path=str(folder))
                made.append(folder)
        return tuple(made)

    def mark(self, scanned: Iterable[Path]) -> tuple[Path, ...]:
        """Put the mark in those of the folders Plex is about to scan that are category folders left empty.

        Args:
            scanned: The folders Plex is about to scan.

        Returns:
            The marks to take back once it has: those put, and those another pass left there.
        """
        wanted = {fold_text(str(folder)) for folder in scanned}
        marks: list[Path] = []
        for disk in self.config.disks:
            emptied = [folder for folder in self._of(disk) if fold_text(str(folder)) in wanted and _empty(folder)]
            for folder in self._holding_nothing(disk, emptied):
                mark = folder / PLEX_SCAN_MARK
                try:
                    mark.touch()
                except OSError as exc:
                    log.warning("app.library.plex_scan_mark_not_put", path=str(folder), error=type(exc).__name__)
                    continue
                log.info("app.library.plex_scan_mark_put", path=str(folder))
                marks.append(mark)
        return tuple(marks)

    def unmark(self, marks: Iterable[Path]) -> None:
        """Take marks back. One that cannot be is left to :meth:`sweep`.

        Args:
            marks: The marks.
        """
        for mark in marks:
            try:
                mark.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("app.library.plex_scan_mark_left", path=str(mark), error=type(exc).__name__)

    def sweep(self) -> None:
        """Take out the marks left behind: a process stopped, a scan that did not end, a disk that refused."""
        for disk in self.config.disks:
            if not get_disk_status(disk).is_mounted:
                continue
            for folder in self._of(disk):
                mark = folder / PLEX_SCAN_MARK
                try:
                    age = self.clock() - mark.stat().st_mtime
                except OSError:
                    continue  # none there, which is the rule
                if age > _LEFT_AFTER_S:
                    log.info("app.library.plex_scan_mark_swept", path=str(mark), age_s=round(age))
                    self.unmark([mark])

    def _of(self, disk: DiskConfig) -> list[Path]:
        """The category folders of a disk.

        Args:
            disk: The disk.

        Returns:
            Them, each once.
        """
        return list(dict.fromkeys(folder_for(self.config, disk, category) for category in disk.categories))

    def _holding_nothing(self, disk: DiskConfig, folders: list[Path]) -> list[Path]:
        """Those of a disk's category folders that may be believed empty: the disk is there, no medium expected in them.

        Args:
            disk: The disk.
            folders: Its category folders that lack, or are empty.

        Returns:
            Those that may be made, or marked.
        """
        if not folders:
            return []
        try:
            with open_reader(self.index) as reader:
                held = reader.categories_held(disk.path)
        except (sqlite3.Error, AppUnavailable) as exc:
            log.warning("app.library.category_folders_index_unread", error=type(exc).__name__)
            return []
        kept = [folder for folder in folders if held is None or fold_text(folder.name) in held]
        for folder in kept:
            log.warning("app.library.category_folder_not_empty_to_index", path=str(folder), indexed=held is not None)
        # Asked last: nothing is written on a disk but right after it was seen there.
        return [one for one in folders if one not in kept] if get_disk_status(disk).is_mounted else []


def _empty(folder: Path) -> bool:
    """Whether a folder is there and holds nothing a person sees.

    Args:
        folder: The folder.

    Returns:
        ``False`` too when it does not answer a listing.
    """
    try:
        return all(name.startswith(".") for name in os.listdir(folder))
    except OSError:
        return False

"""The category folders of the disks: a location of a Plex section, which is there even when it holds nothing.

A section whose location is missing keeps its trash (:class:`~personalscraper.app.library.deletion.TrashKept`): a disk
that dropped off looks the same, and emptying the trash then would take the whole disk from Plex. So a deletion never
removes the category folder it empties, and one that lacks is made again here, but only where its absence is no sign of
a disk away: the disk is configured, really mounted (and, in a sandbox, marked as its own), its root answers a listing
that lacks the folder, and the index holds nothing in it. Anywhere else the location stays missing, and the trash kept.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.errors import AppUnavailable
from personalscraper.app.library.listing import open_reader
from personalscraper.conf.resolver import folder_for
from personalscraper.core.listed_absent import listed_absent
from personalscraper.core.path_forms import fold_text
from personalscraper.dispatch.disk_scanner import get_disk_status
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexSection
    from personalscraper.conf.models.config import Config
    from personalscraper.indexer.library_view import LibraryIndex

__all__ = ["restore_category_folders"]

log = get_logger("app.library.category_folders")


def restore_category_folders(config: Config, index: LibraryIndex, section: PlexSection) -> tuple[Path, ...]:
    """Make again the category folders a Plex section indexes and that lack from a disk that is there.

    Args:
        config: The configuration, naming the disks and their categories.
        index: The library: a folder it still holds media in is never made, its absence is an anomaly.
        section: The section.

    Returns:
        The folders made.
    """
    wanted = {fold_text(location.rstrip("/")) for location in section.locations}
    made: list[Path] = []
    for disk in config.disks:
        folders = [folder_for(config, disk, category) for category in disk.categories]
        lacking = [
            folder
            for folder in dict.fromkeys(folders)
            if fold_text(str(folder)) in wanted and listed_absent(folder, disk.path)
        ]
        if not lacking or not get_disk_status(disk).is_mounted:
            continue
        try:
            with open_reader(index) as reader:
                held = reader.categories_held(disk.path)
        except (sqlite3.Error, AppUnavailable) as exc:
            log.warning("app.library.category_folders_index_unread", error=type(exc).__name__)
            return tuple(made)
        for folder in lacking:
            if held is None or fold_text(folder.name) in held:
                log.warning("app.library.category_folder_missing", path=str(folder), indexed=held is not None)
                continue
            try:
                folder.mkdir()
            except OSError as exc:
                log.warning("app.library.category_folder_not_made", path=str(folder), error=type(exc).__name__)
                continue
            log.info("app.library.category_folder_made", path=str(folder))
            made.append(folder)
    return tuple(made)

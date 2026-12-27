"""Which of two folders holding one provider id is the medium's own.

The index records one folder for a medium (``item_attribute(dispatch_path)``): the dispatch files the next episodes
there, and the deletions, the obligations and the trailers read it. Several folders of the library may name the same id
in their NFO. What decides between them is what is already recorded:

* the recorded folder stays the medium's own as long as it is there, or cannot be told gone (its disk is unplugged,
  its parent does not list). On a disk removed from the configuration it is no longer the library's, and does not
  hold the medium back from its copy;
* another folder naming the same id is recorded beside it, as a second folder
  (:func:`~personalscraper.indexer.repos.item_repo.record_second_folder`): its files belong to the medium, and the
  library lists the id as held twice;
* once the recorded folder is gone, the next folder scanned that names the id becomes the medium's own.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable
from pathlib import Path

from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.indexer.ghost_items import folder_gone
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.schema import MediaItemRow

__all__ = ["folder_stands", "forget_gone_second_folders", "own_folder_elsewhere", "own_folder_keys", "same_medium"]


def folder_stands(conn: sqlite3.Connection, folder: str) -> bool | None:
    """Say whether a recorded folder is there, or cannot be told gone.

    Args:
        conn: Open SQLite connection.
        folder: The folder as the index records it.

    Returns:
        ``False`` only when the filesystem shows it gone: its disk is mounted and the folder's parent lists without it.
        ``None`` when no disk the index holds a mount point of covers it (an unplugged disk has none).
    """
    mounts = [
        str(row[0]).rstrip("/")
        for row in conn.execute("SELECT mount_path FROM disk WHERE mount_path IS NOT NULL").fetchall()
        if folder.startswith(f"{str(row[0]).rstrip('/')}/")
    ]
    if not mounts:
        return None
    mount = max(mounts, key=len)
    try:
        return not is_mounted(Path(mount)) or not folder_gone(folder, mount)
    except OSError:
        return True


def _on_an_unplugged_disk(conn: sqlite3.Connection, item_id: int) -> bool:
    """Say whether the disk an item is recorded on is one the index says is not mounted.

    Args:
        conn: Open SQLite connection.
        item_id: The item.

    Returns:
        ``True`` when it is.
    """
    disk = item_repo.get_attr(conn, item_id, item_repo._ATTR_DISPATCH_DISK)
    if disk is None or not disk.value:
        return False
    row = conn.execute("SELECT is_mounted FROM disk WHERE label = ?", (disk.value,)).fetchone()
    return row is not None and not row[0]


def _on_a_configured_disk(folder: str, disks: Iterable[DiskConfig]) -> bool:
    """Say whether a recorded folder lies on a disk of the configuration.

    Args:
        folder: The folder as the index records it.
        disks: The configured disks, mounted or not.

    Returns:
        ``True`` when one of them holds it.
    """
    key = item_repo.dispatch_path_key(folder)
    return any(key.startswith(f"{item_repo.dispatch_path_key(str(disk.path)).rstrip('/')}/") for disk in disks)


def own_folder_elsewhere(
    conn: sqlite3.Connection, item_id: int, media_dir: Path, disks: Iterable[DiskConfig] | None = None
) -> bool:
    """Say whether an item has a folder of its own that is not *media_dir* and still stands.

    Args:
        conn: Open SQLite connection.
        item_id: The item.
        media_dir: The folder being scanned.
        disks: The configured disks: a folder recorded on none of them does not stand. ``None`` when the caller does
            not know them: such a folder is then kept, and the next full scan decides.

    Returns:
        ``True`` when *media_dir* must not take the place of the folder recorded.
    """
    recorded = item_repo.get_attr(conn, item_id, item_repo._ATTR_DISPATCH_PATH)
    if recorded is None or not recorded.value:
        return False
    if item_repo.dispatch_path_key(recorded.value) == item_repo.dispatch_path_key(str(media_dir)):
        return False
    try:
        # Two mounts or two spellings of one directory are one folder.
        if os.path.samefile(recorded.value, media_dir):
            return False
    except OSError:
        pass
    if disks is not None and not _on_a_configured_disk(recorded.value, disks):
        return False
    stands = folder_stands(conn, recorded.value)
    if stands is not None:
        return stands
    if _on_an_unplugged_disk(conn, item_id):
        return True
    try:
        os.stat(recorded.value)
    except FileNotFoundError:
        return False
    except OSError:
        pass
    return True


def same_medium(stored: MediaItemRow, incoming: MediaItemRow) -> bool:
    """Say whether two rows are one medium by an id, never by a title alone.

    Args:
        stored: The stored row.
        incoming: The row a second folder names.

    Returns:
        ``True`` when they hold a same provider id.
    """
    return item_repo.hold_one_id(stored.external_ids_json, incoming.external_ids_json)


def own_folder_keys(conn: sqlite3.Connection) -> frozenset[str]:
    """Return the key of every folder recorded as a medium's own: a scan reads them first.

    Args:
        conn: Open SQLite connection.

    Returns:
        The :func:`~personalscraper.indexer.repos.item_repo.dispatch_path_key` of each.
    """
    rows = conn.execute("SELECT value FROM item_attribute WHERE key = ?", (item_repo._ATTR_DISPATCH_PATH,))
    return frozenset(item_repo.dispatch_path_key(str(row[0])) for row in rows if row[0])


def forget_gone_second_folders(conn: sqlite3.Connection) -> int:
    """Drop the second folders a mounted disk shows gone.

    Args:
        conn: Open SQLite connection.

    Returns:
        How many were dropped.
    """
    gone = [folder for _item_id, folder in item_repo.second_folders(conn) if folder_stands(conn, folder) is False]
    for folder in gone:
        item_repo.forget_second_folder(conn, folder)
    return len(gone)

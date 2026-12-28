"""Retire the ``media_item`` rows whose media folder is gone from its disk.

A file the scan no longer finds is struck, then tombstoned; an item had no such
end. When its folder was deleted or moved off the disk, its files were
tombstoned one by one and the item itself stayed forever — a ghost listed by
every view of the library.

An item is a ghost of a disk when all of these hold:

- the disk is configured and its mount is verified
  (``MOUNTED_AND_VERIFIED``: its sentinel names it) — an unmounted disk makes
  every folder look gone. The strikes go on for a disk with no readable
  sentinel (:func:`~personalscraper.indexer.drift.should_apply_drift_for_disk`);
  a hard delete does not;
- its ``dispatch_path`` lies on that disk and no longer exists (``stat``
  answers ``FileNotFoundError``; any other error freezes the disk's pass);
- none of its files is live (every one tombstoned, or none at all) — its files
  being those of its releases and those linked to no release under its folder.
  An item whose folder just vanished therefore retires only once the file
  strikes have tombstoned its files — the same three full scans a file waits;
- no ``pending`` / ``running`` repair names it, one of its releases or one of
  their files (``repair_queue.scope_id`` is a soft reference the cascade would
  leave dangling).

Retiring hard-deletes the item (the ``ON DELETE CASCADE`` removes its
attributes, seasons, episodes, releases and their tombstoned files) and records
a ``deleted_item`` tombstone holding a snapshot of the row.

The full scan applies it with a safety cap: when more than
:data:`MAX_RETIRE_SHARE` of a disk's items would go at once, something is more
likely wrong with the disk than with the library, and nothing is retired there.
The ``library-retire-ghost-items`` command applies it with no cap, as an
explicit operator action.

An item whose folder is gone because it was MOVED does not wait for that:
:func:`retire_moved_items` retires it once the index holds its videos elsewhere.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.core.listed_absent import listed_absent
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.indexer.merkle import DiskMountStatus
from personalscraper.indexer.repos.item_repo import dispatch_path_key
from personalscraper.indexer.schema import DiskRow
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("indexer.ghost_items")

#: ``deleted_item.reason`` of an item retired because its folder is gone.
GHOST_REASON = "dispatch_path_gone"

#: ``deleted_item.reason`` of an item retired because its videos are another's now.
MOVED_REASON = "videos_moved"

#: Largest share of a disk's items one full scan may retire; above it, none go.
MAX_RETIRE_SHARE = 0.10

_LIVE_FILES_SQL = """
SELECT COUNT(*) FROM media_file mf
JOIN media_release mr ON mr.id = mf.release_id
LEFT JOIN episode e ON e.id = mr.episode_id
LEFT JOIN season s ON s.id = e.season_id
WHERE mf.deleted_at IS NULL AND (mr.item_id = ? OR s.item_id = ?)
"""

#: Live files linked to no release whose directory is the item's folder or
#: lies under it. Paths compare on ``dispatch_path_key`` (registered on the
#: connection as ``ghost_path_key``): the walk stores what HFS+ answers (NFD),
#: the dispatch wrote the folder NFC.
_UNLINKED_LIVE_FILES_SQL = """
SELECT COUNT(*) FROM media_file mf
JOIN path p ON p.id = mf.path_id
WHERE mf.deleted_at IS NULL AND mf.release_id IS NULL AND p.disk_id = ?
AND (ghost_path_key(p.rel_path) = ? OR substr(ghost_path_key(p.rel_path), 1, ?) = ?)
"""


@dataclass(frozen=True)
class GhostItem:
    """An item whose ``dispatch_path`` no longer exists.

    Attributes:
        item_id: ``media_item.id``.
        title: Its title, for the report.
        kind: ``movie`` or ``show``.
        dispatch_path: The folder that is gone.
        reason: :data:`GHOST_REASON` for a retirable item, else why it is kept.
    """

    item_id: int
    title: str
    kind: str
    dispatch_path: str
    reason: str


@dataclass
class GhostReport:
    """What one disk's pass found and did.

    Attributes:
        disk_label: The disk's label.
        disk_items: Items whose ``dispatch_path`` lies on the disk.
        ghosts: The items retired (or, on a dry run, that would be).
        kept: Ghost folders kept: a live file (``live_files``) or an open repair
            on the item, its releases or their files (``pending_repair``).
        frozen: The mount could not be verified (or a folder could not be
            read); nothing was retired.
        capped: More than the cap would have gone; nothing was retired.
        retired: Items actually deleted.
    """

    disk_label: str
    disk_items: int = 0
    ghosts: list[GhostItem] = field(default_factory=list)
    kept: list[GhostItem] = field(default_factory=list)
    frozen: bool = False
    capped: bool = False
    retired: int = 0


def configured_disks(disks: list[DiskRow], config: Config) -> list[DiskRow]:
    """Keep the disk rows whose scan root is a disk of the configuration.

    A row left behind by a disk since removed from the configuration names a
    root nobody mounts any more: every folder on it would look gone.

    Args:
        disks: Rows of the ``disk`` table.
        config: The loaded configuration.

    Returns:
        The rows of configured disks, in their given order.
    """
    roots = {str(disk_cfg.path).rstrip("/") for disk_cfg in config.disks}
    return [d for d in disks if d.mount_path is not None and d.mount_path.rstrip("/") in roots]


def _items_on_disk(conn: sqlite3.Connection, mount_path: str) -> list[tuple[int, str, str, str]]:
    """Return ``(id, title, kind, dispatch_path)`` of every item whose folder lies on the disk.

    Args:
        conn: Open SQLite connection.
        mount_path: The disk's scan root.

    Returns:
        The items, by id.
    """
    root = mount_path.rstrip("/") + "/"
    rows = conn.execute(
        "SELECT mi.id, mi.title, mi.kind, ia.value FROM media_item mi "
        "JOIN item_attribute ia ON ia.item_id = mi.id AND ia.key = 'dispatch_path' "
        "ORDER BY mi.id"
    ).fetchall()
    # A prefix test in Python, not ``LIKE``: a folder name may hold ``%`` or ``_``.
    return [(int(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in rows if str(r[3]).startswith(root)]


def _has_live_files(conn: sqlite3.Connection, item_id: int, disk: DiskRow, dispatch_path: str) -> bool:
    """Return whether a file of the item is still live.

    A file is the item's when one of its releases holds it, or — linked to no
    release yet — when it lies under the item's folder: retiring the item
    before such a file is tombstoned would break the order files-then-item.

    Args:
        conn: Open SQLite connection.
        item_id: The item.
        disk: The disk holding its folder (``mount_path`` set).
        dispatch_path: The item's folder, under the disk's root.

    Returns:
        ``True`` when at least one such file has no tombstone.
    """
    if conn.execute(_LIVE_FILES_SQL, (item_id, item_id)).fetchone()[0]:
        return True
    return unlinked_live_files_under(conn, disk.id, str(disk.mount_path), dispatch_path)


def unlinked_live_files_under(conn: sqlite3.Connection, disk_id: int, mount_path: str, dispatch_path: str) -> bool:
    """Return whether a live file linked to no release lies in the folder *dispatch_path* or under it.

    The release linker has not run on such a file yet, so no release names its item; the
    file is the item's all the same. The ghost pass and the phantom-row removal both ask
    it, so « does this item hold a live file » has one answer (IX-8).

    Args:
        conn: Open SQLite connection.
        disk_id: The disk holding the folder.
        mount_path: That disk's mount path.
        dispatch_path: The item's folder, under *mount_path*.

    Returns:
        ``True`` when at least one such file has no tombstone.
    """
    root = mount_path.rstrip("/") + "/"
    folder_key = dispatch_path_key(dispatch_path[len(root) :])
    conn.create_function("ghost_path_key", 1, dispatch_path_key, deterministic=True)
    row = conn.execute(
        _UNLINKED_LIVE_FILES_SQL, (disk_id, folder_key, len(folder_key) + 1, folder_key + "/")
    ).fetchone()
    return bool(row[0])


def folder_gone(path: str, mount: str) -> bool:
    """Return whether the folder at *path* is gone.

    ``os.path.exists`` answers ``False`` on any ``OSError`` — an I/O error or a
    permission refused on a live folder would read as gone. A stat answering « no such
    file » is not proof either: a ghost entry its parent still lists answers it too. The
    folder is gone only when its parent lists without it
    (:func:`~personalscraper.core.listed_absent.listed_absent`), the rule the scoped
    refresh, the reconcile and the rename detection read too (IX-6).

    Args:
        path: The item's ``dispatch_path``.
        mount: The disk's mount path, above which nothing is listed.

    Returns:
        ``True`` when the folder's parent lists without it.

    Raises:
        OSError: When the folder cannot be examined (anything but not found).
    """
    try:
        os.stat(path)
    except FileNotFoundError:
        return listed_absent(Path(path), Path(mount))
    return False


_OPEN_REPAIR_SQL = """
SELECT 1 FROM repair_queue rq
WHERE rq.status IN ('pending', 'running') AND (
  (rq.scope = 'item' AND rq.scope_id = :item)
  OR (rq.scope = 'release' AND rq.scope_id IN (
    SELECT mr.id FROM media_release mr
    LEFT JOIN episode e ON e.id = mr.episode_id
    LEFT JOIN season s ON s.id = e.season_id
    WHERE mr.item_id = :item OR s.item_id = :item))
  OR (rq.scope = 'file' AND rq.scope_id IN (
    SELECT mf.id FROM media_file mf
    JOIN media_release mr ON mr.id = mf.release_id
    LEFT JOIN episode e ON e.id = mr.episode_id
    LEFT JOIN season s ON s.id = e.season_id
    WHERE mr.item_id = :item OR s.item_id = :item))
)
LIMIT 1
"""


def _has_open_repair(conn: sqlite3.Connection, item_id: int) -> bool:
    """Return whether a ``pending`` or ``running`` repair names *item_id* or a row it cascades to.

    ``repair_queue.scope_id`` is a soft reference: the cascade that deletes the
    item's releases and files would leave a repair on them dangling, so such a
    repair keeps the item exactly as an item repair does.

    Args:
        conn: Open SQLite connection.
        item_id: The item.

    Returns:
        ``True`` when the repair queue still holds work on it, its releases or
        their files.
    """
    return conn.execute(_OPEN_REPAIR_SQL, {"item": item_id}).fetchone() is not None


def _retire(conn: sqlite3.Connection, ghost: GhostItem, now_s: int, reason: str = GHOST_REASON) -> None:
    """Tombstone *ghost* with a snapshot of its row, then delete it.

    Args:
        conn: Open SQLite connection, inside the caller's transaction.
        ghost: The item to retire.
        now_s: Epoch seconds stamped on the tombstone.
        reason: The tombstone's reason.
    """
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM media_item WHERE id = ?", (ghost.item_id,)).fetchone()
    snapshot = {key: row[key] for key in row.keys()}
    conn.row_factory = None
    snapshot["dispatch_path"] = ghost.dispatch_path
    conn.execute(
        "INSERT INTO deleted_item (kind, original_id, deleted_at, reason, payload_json) VALUES ('item', ?, ?, ?, ?)",
        (ghost.item_id, now_s, reason, json.dumps(snapshot, default=str)),
    )
    conn.execute("DELETE FROM media_item WHERE id = ?", (ghost.item_id,))


def _judge(conn: sqlite3.Connection, disk: DiskRow, dispatch_path: str, item_id: int) -> str | None:
    """Return what keeps the item, :data:`GHOST_REASON` when nothing does, or ``None`` if its folder is there.

    Args:
        conn: Open SQLite connection.
        disk: The disk holding the folder (``mount_path`` set).
        dispatch_path: The item's folder.
        item_id: The item.

    Returns:
        ``None`` (folder present), ``"live_files"``, ``"pending_repair"`` or
        :data:`GHOST_REASON`.

    Raises:
        OSError: When the folder cannot be examined.
    """
    if not folder_gone(dispatch_path, str(disk.mount_path)):
        return None
    if _has_live_files(conn, item_id, disk, dispatch_path):
        return "live_files"
    if _has_open_repair(conn, item_id):
        log.info("indexer.ghost_items.kept_for_repair", item_id=item_id, store="library.db", table="repair_queue")
        return "pending_repair"
    return GHOST_REASON


def _freeze_unreadable(report: GhostReport, disk: DiskRow, dispatch_path: str, exc: OSError) -> GhostReport:
    """Freeze *report* because a folder of the disk cannot be examined.

    The disk answers but cannot be read there: nothing it says about its
    folders can justify a hard delete.

    Args:
        report: The disk's report, emptied of its ghosts.
        disk: The disk.
        dispatch_path: The folder that could not be examined.
        exc: The error.

    Returns:
        *report*, frozen.
    """
    log.warning(
        "indexer.ghost_items.folder_unreadable",
        disk=disk.label,
        dispatch_path=dispatch_path,
        error=str(exc),
        error_type=type(exc).__name__,
    )
    report.frozen = True
    report.ghosts.clear()
    return report


def retire_ghost_items(
    conn: sqlite3.Connection,
    disk: DiskRow,
    mount_status: DiskMountStatus,
    *,
    dry_run: bool,
    max_share: float | None = MAX_RETIRE_SHARE,
    now_s: int | None = None,
) -> GhostReport:
    """Retire the ghost items of one configured disk.

    Args:
        conn: Open SQLite connection with no open transaction (autocommit or
            not; this function opens and commits its own when it writes).
        disk: The disk, already known to be configured.
        mount_status: A live :func:`~personalscraper.indexer.merkle.verify_disk_mounted`;
            anything but ``MOUNTED_AND_VERIFIED`` freezes the disk.
        dry_run: Report the ghosts and write nothing.
        max_share: Retire nothing when more than this share of the disk's items
            would go; ``None`` lifts the cap.
        now_s: Tombstone timestamp; defaults to now.

    Returns:
        The disk's :class:`GhostReport`.

    Raises:
        RuntimeError: When the connection has an open transaction and there are
            ghosts to retire.
        sqlite3.Error: When a write fails; the transaction is rolled back, as
            for any exception raised while retiring.
    """
    report = GhostReport(disk_label=disk.label)
    if disk.mount_path is None or mount_status is not DiskMountStatus.MOUNTED_AND_VERIFIED:
        # A hard delete needs the disk proven to be this one: ``NO_SENTINEL``
        # (absent or unreadable sentinel) lets the strikes run, not a retire.
        log.warning("indexer.ghost_items.frozen", disk=disk.label, mount_status=mount_status.value)
        report.frozen = True
        return report

    items = _items_on_disk(conn, disk.mount_path)
    report.disk_items = len(items)
    for item_id, title, kind, dispatch_path in items:
        try:
            reason = _judge(conn, disk, dispatch_path, item_id)
        except OSError as exc:
            return _freeze_unreadable(report, disk, dispatch_path, exc)
        if reason is None:
            continue
        target = report.ghosts if reason == GHOST_REASON else report.kept
        target.append(GhostItem(item_id, title, kind, dispatch_path, reason))

    if max_share is not None and report.ghosts and len(report.ghosts) > max_share * report.disk_items:
        report.capped = True
        log.warning(
            "indexer.ghost_items.capped",
            disk=disk.label,
            ghosts=len(report.ghosts),
            disk_items=report.disk_items,
            max_share=max_share,
        )
        return report
    if dry_run or not report.ghosts:
        return report

    stamp = int(time.time()) if now_s is None else now_s
    row_factory = conn.row_factory
    if conn.in_transaction:
        # Committing here would commit the caller's own pending writes along
        # with the deletes; rolling back would lose them. Neither is ours to do.
        raise RuntimeError("retire_ghost_items: the connection has an open transaction; commit it first")
    conn.execute("BEGIN IMMEDIATE")
    retired: list[GhostItem] = []
    try:
        for ghost in report.ghosts:
            # Asked again under the write lock: the reading above held none, and
            # a scan or a dispatch may have brought a file or the folder back.
            reason = _judge(conn, disk, ghost.dispatch_path, ghost.item_id)
            if reason != GHOST_REASON:
                log.info("indexer.ghost_items.no_longer_ghost", item_id=ghost.item_id, reason=reason)
                if reason is not None:
                    report.kept.append(GhostItem(ghost.item_id, ghost.title, ghost.kind, ghost.dispatch_path, reason))
                continue
            _retire(conn, ghost, stamp)
            retired.append(ghost)
        conn.commit()
    except OSError as exc:
        conn.rollback()
        return _freeze_unreadable(report, disk, ghost.dispatch_path, exc)
    except Exception:
        # Whatever failed (a write, or a row gone under ``_retire``), the
        # ``BEGIN IMMEDIATE`` must not stay open on the caller's connection.
        conn.rollback()
        raise
    finally:
        conn.row_factory = row_factory
    report.ghosts = retired
    report.retired = len(retired)
    log.info("indexer.ghost_items.retired", disk=disk.label, retired=report.retired)
    return report


#: The files an item holds, live or tombstoned: by its releases, or its seasons' episodes.
_HELD_FILES_SQL = """
SELECT mf.id, mf.filename, mf.size_bytes, mf.oshash FROM media_file mf
JOIN media_release mr ON mr.id = mf.release_id
LEFT JOIN episode e ON e.id = mr.episode_id
LEFT JOIN season s ON s.id = e.season_id
WHERE mr.item_id = :item OR s.item_id = :item
"""

#: The live files of another item with the same content.
_TWINS_SQL = """
SELECT d.mount_path || '/' || p.rel_path || '/' || mf.filename FROM media_file mf
JOIN media_release mr ON mr.id = mf.release_id
LEFT JOIN episode e ON e.id = mr.episode_id
LEFT JOIN season s ON s.id = e.season_id
JOIN path p ON p.id = mf.path_id JOIN disk d ON d.id = p.disk_id
WHERE mf.deleted_at IS NULL AND mf.oshash = :oshash AND mf.size_bytes = :size
AND COALESCE(mr.item_id, s.item_id) != :item
"""


def _videos_are_elsewhere(conn: sqlite3.Connection, item_id: int) -> bool:
    """Tell whether every video an item holds is another item's now, on the disk.

    Args:
        conn: Open SQLite connection.
        item_id: The item.

    Returns:
        ``True`` too for an item that holds no video at all: a move took their rows with it.
    """
    for _file_id, filename, size, oshash in conn.execute(_HELD_FILES_SQL, {"item": item_id}).fetchall():
        if Path(filename).suffix.lower().lstrip(".") not in VIDEO_EXTENSIONS:
            continue
        twins = conn.execute(_TWINS_SQL, {"oshash": oshash, "size": size, "item": item_id}).fetchall()
        if not any(os.path.isfile(path) for (path,) in twins):
            return False
    return True


def _is_moved(conn: sqlite3.Connection, disk: DiskRow, dispatch_path: str, item_id: int) -> bool:
    """Tell whether an item's folder is gone and its videos are elsewhere.

    Args:
        conn: Open SQLite connection.
        disk: The disk of its folder (``mount_path`` set).
        dispatch_path: Its folder.
        item_id: The item.

    Returns:
        ``False`` too for an item a repair waits on, or with a file under its folder no release holds yet.

    Raises:
        OSError: When the folder cannot be examined.
    """
    mount = str(disk.mount_path)
    return (
        folder_gone(dispatch_path, mount)
        and not unlinked_live_files_under(conn, disk.id, mount, dispatch_path)
        and _videos_are_elsewhere(conn, item_id)
        and not _has_open_repair(conn, item_id)
    )


def retire_moved_items(conn: sqlite3.Connection, disk: DiskRow, mount_status: DiskMountStatus) -> int | None:
    """Retire the items a folder's new identity left with nothing: the folder is gone, its videos another item's.

    A correction the index was not told of left them, the library offering a season of a medium it does not hold.
    No cap: a disk that goes wrong hides its files, it never gives them to another item.

    Args:
        conn: Open SQLite connection in autocommit, the indexer's lock held.
        disk: A configured disk.
        mount_status: A live :func:`~personalscraper.indexer.merkle.verify_disk_mounted`.

    Returns:
        How many went; ``None`` when the disk could not be judged, and nothing went.

    Raises:
        sqlite3.Error: When a write fails; the transaction is rolled back.
    """
    if disk.mount_path is None or mount_status is not DiskMountStatus.MOUNTED_AND_VERIFIED:
        return None
    try:
        # Every folder is asked of the disk before the write lock, which other writers wait for; then those found again.
        found = [one for one in _items_on_disk(conn, disk.mount_path) if _is_moved(conn, disk, one[3], one[0])]
    except OSError as exc:
        log.warning("indexer.ghost_items.moved_unread", disk=disk.label, error=str(exc))
        return None
    if not found:
        return 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        moved = [one for one in found if _is_moved(conn, disk, one[3], one[0])]
        for item_id, title, kind, dispatch_path in moved:
            _retire(conn, GhostItem(item_id, title, kind, dispatch_path, MOVED_REASON), int(time.time()), MOVED_REASON)
        conn.commit()
    except OSError as exc:
        conn.rollback()
        log.warning("indexer.ghost_items.moved_unread", disk=disk.label, error=str(exc))
        return None
    except Exception:
        conn.rollback()
        raise
    if moved:
        log.info("indexer.ghost_items.moved_retired", disk=disk.label, retired=[one[0] for one in moved])
    return len(moved)

"""Read the index for, and point it at, a media folder moved to another category of its disk.

A move cut before this step may be met by a scan, which indexes the folder where it then lies: the index holds the
same files twice, at the former place and at the new one. They are made one again here: the FORMER row is kept, with
its id and all that is attached to it, and takes what the scan read of the file; the scan's row goes. No row goes
unless its file is proved the one the former row describes, by the index (same name and size, and every hash both
hold equal) or by the disk (the name, inode and size written down when the move began). A row the index already
holds as gone is the exception: it gives up its name.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any, Final

from personalscraper.core.path_forms import fold_text, rebased
from personalscraper.core.sqlite import connect_read_only, refuse_newer_schema
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from personalscraper.indexer.repos.item_repo import ATTR_DISPATCH_PATH

#: What two rows of one file may be compared by.
_HASHES: Final = ("oshash", "xxh3_partial", "xxh3_full")
#: A row's file, its holder with it.
_FILES: Final = (
    "SELECT f.*, COALESCE(r.item_id, s.item_id) AS holder FROM media_file f"
    " LEFT JOIN media_release r ON r.id = f.release_id LEFT JOIN episode e ON e.id = r.episode_id"
    " LEFT JOIN season s ON s.id = e.season_id WHERE f.path_id = ?"
)


class Unproved(Exception):
    """The index describes a file twice and nothing proves it is one file: no row was changed.

    Attributes:
        files: The files, below the media folder.
    """

    def __init__(self, files: Sequence[str]) -> None:
        """Hold their names.

        Args:
            files: The files.
        """
        super().__init__(", ".join(files))
        self.files = tuple(files)


def rows_below(conn: sqlite3.Connection, disk_id: int, folder: str) -> list[tuple[int, str, list[str]]]:
    """The directory rows of a folder, in whatever spelling the index holds them.

    Args:
        conn: ``library.db``.
        disk_id: Its disk.
        folder: ``<category folder>/<media folder>``.

    Returns:
        Each row's id, its path, and its parts below the folder.
    """
    wanted = fold_text(folder).split("/")
    found = []
    for path_id, rel_path in conn.execute("SELECT id, rel_path FROM path WHERE disk_id = ?", (disk_id,)):
        parts = rel_path.strip("/").split("/")
        if fold_text("/".join(parts[: len(wanted)])).split("/") == wanted:
            found.append((int(path_id), rel_path, parts[len(wanted) :]))
    return found


def held_files(db_path: Path) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """Every medium, and every live file with its holder and where it lies.

    Args:
        db_path: ``library.db``, opened read-only.

    Returns:
        The media, as ``(id, kind, title, category_id, external_ids_json)``; the files, as ``(item_id, disk_id,
        label, mount_path, is_mounted, rel_path, size_bytes)``.

    Raises:
        sqlite3.Error: The index cannot be read.
    """
    with closing(connect_read_only(db_path)) as conn:
        items = conn.execute("SELECT id, kind, title, category_id, external_ids_json FROM media_item").fetchall()
        files = conn.execute(
            "SELECT COALESCE(r.item_id, s.item_id), d.id, d.label, d.mount_path, d.is_mounted, p.rel_path,"
            " f.size_bytes FROM media_file f JOIN media_release r ON r.id = f.release_id"
            " LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id"
            " JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id WHERE f.deleted_at IS NULL"
        ).fetchall()
    return [tuple(row) for row in items], [tuple(row) for row in files]


def live_holders_below(db_path: Path, disk_id: int, folder: str) -> set[int | None]:
    """Who holds the live files of a folder.

    Args:
        db_path: ``library.db``, opened read-only.
        disk_id: Its disk.
        folder: ``<category folder>/<media folder>``, in any spelling.

    Returns:
        The items; ``None`` among them for a file no item holds.

    Raises:
        sqlite3.Error: The index cannot be read.
    """
    with closing(connect_read_only(db_path)) as conn:
        return {
            row[0]
            for path_id, _rel_path, _below in rows_below(conn, disk_id, folder)
            for row in conn.execute(
                "SELECT COALESCE(r.item_id, s.item_id) FROM media_file f"
                " LEFT JOIN media_release r ON r.id = f.release_id"
                " LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id"
                " WHERE f.path_id = ? AND f.deleted_at IS NULL",
                (path_id,),
            )
        }


def owed_payloads(db_path: Path) -> list[str | None]:
    """What the index is still owed by its own queues: the payload of each entry not done.

    Args:
        db_path: ``library.db``, opened read-only.

    Returns:
        The payloads.

    Raises:
        sqlite3.Error: The index cannot be read.
    """
    with closing(connect_read_only(db_path)) as conn:
        return [
            row[0]
            for row in conn.execute(
                "SELECT payload_json FROM index_outbox WHERE status IN ('pending', 'deferred')"
                " UNION ALL SELECT payload_json FROM pending_op WHERE replayed_at IS NULL"
                " UNION ALL SELECT payload_json FROM repair_queue WHERE status IN ('pending', 'running')"
            )
        ]


def _same_file(former: sqlite3.Row, scanned: sqlite3.Row, on_disk: Path, recorded: Sequence[int] | None) -> bool:
    """Whether two rows of one name describe one file.

    Args:
        former: The row at the former place.
        scanned: The row at the new one.
        on_disk: The file at the new place.
        recorded: Its inode and size when the move began, when they were written down.

    Returns:
        Whether it is proved.
    """
    shared = [name for name in _HASHES if former[name] is not None and scanned[name] is not None]
    if former["size_bytes"] == scanned["size_bytes"] and shared:
        if all(former[name] == scanned[name] for name in shared):
            return True
    if recorded is None:
        return False
    try:
        found = on_disk.lstat()
    except OSError:
        return False
    return [found.st_ino, found.st_size] == list(recorded) and scanned["size_bytes"] == found.st_size


def _make_one(conn: sqlite3.Connection, former: sqlite3.Row, scanned: sqlite3.Row) -> None:
    """Keep the former row of a file, give it what the scan read, and drop the scan's.

    Args:
        conn: ``library.db``, in a transaction.
        former: The row kept.
        scanned: The row dropped, proved to be of the same file.
    """
    if scanned["deleted_at"] is None:
        # A changed content (the sheet the move rewrites) keeps no hash of what it was.
        unchanged = (former["size_bytes"], former["mtime_ns"]) == (scanned["size_bytes"], scanned["mtime_ns"])
        hashes = [scanned[name] or (former[name] if unchanged else None) for name in _HASHES]
        conn.execute(
            "UPDATE media_file SET size_bytes = ?, mtime_ns = ?, ctime_ns = ?, oshash = ?, xxh3_partial = ?,"
            " xxh3_full = ?, scan_generation = ?, last_verified_at = ?, enriched_at = ?, release_id = ?,"
            " miss_strikes = 0, deleted_at = NULL WHERE id = ?",
            (
                scanned["size_bytes"],
                scanned["mtime_ns"],
                scanned["ctime_ns"],
                *hashes,
                scanned["scan_generation"],
                scanned["last_verified_at"],
                former["enriched_at"] or scanned["enriched_at"],
                former["release_id"] or scanned["release_id"],
                former["id"],
            ),
        )
    ids = (former["id"], scanned["id"])
    # What the scan attached, where the former row has nothing of the kind.
    conn.execute(
        "UPDATE media_stream SET file_id = ?1 WHERE file_id = ?2"
        " AND NOT EXISTS (SELECT 1 FROM media_stream WHERE file_id = ?1)",
        ids,
    )
    conn.execute("UPDATE OR IGNORE unread_video SET file_id = ? WHERE file_id = ?", ids)
    conn.execute("UPDATE OR IGNORE repair_queue SET scope_id = ? WHERE scope = 'file' AND scope_id = ?", ids)
    conn.execute("DELETE FROM media_file WHERE id = ?", (scanned["id"],))
    # A release the scan made for it alone holds nothing now.
    if scanned["release_id"] != (former["release_id"] or scanned["release_id"]):
        conn.execute(
            "DELETE FROM media_release WHERE id = ?1 AND NOT EXISTS (SELECT 1 FROM media_file WHERE release_id = ?1)",
            (scanned["release_id"],),
        )


def _join(
    conn: sqlite3.Connection,
    item_id: int,
    keep: int,
    others: Sequence[int],
    scanned: Sequence[int],
    folder: Path,
    below: list[str],
    recorded: Mapping[str, Sequence[int]],
) -> list[str]:
    """Bring every file of one directory into one row, before that row takes the new path.

    Args:
        conn: ``library.db``, in a transaction.
        item_id: The medium.
        keep: The former directory row kept.
        others: The former rows of the same directory in another spelling.
        scanned: The rows of that directory at the new place.
        folder: The media folder, where it now lies.
        below: The directory's parts below it.
        recorded: Each file's inode and size when the move began, by its folded path below the folder.

    Returns:
        The files that cannot be made one; their rows are left.
    """
    held = {fold_text(row["filename"]): row for path_id in (keep, *others) for row in conn.execute(_FILES, (path_id,))}
    doubts = []
    for path_id in scanned:
        for row in conn.execute(_FILES, (path_id,)).fetchall():
            name = "/".join([*below, row["filename"]])
            former = held.get(fold_text(row["filename"]))
            if row["deleted_at"] is None and row["holder"] not in (None, item_id):
                doubts.append(name)
            elif former is None:
                continue
            elif _same_file(former, row, folder / name, recorded.get(fold_text(name))):
                _make_one(conn, former, row)
            elif row["deleted_at"] is not None:
                conn.execute("DELETE FROM media_file WHERE id = ?", (row["id"],))
            else:
                doubts.append(name)
    if not doubts:
        for path_id in (*others, *scanned):
            conn.execute("UPDATE media_file SET path_id = ? WHERE path_id = ?", (keep, path_id))
            conn.execute("DELETE FROM path WHERE id = ?", (path_id,))
    return doubts


def rebase_folder(
    db_path: Path,
    *,
    disk_id: int,
    item_id: int,
    old: Path,
    new: Path,
    root: Path,
    category: str,
    files: Mapping[str, Sequence[int]],
) -> None:
    """Name a moved folder, and the medium's category, in one transaction. Run again, it changes nothing more.

    Args:
        db_path: ``library.db``.
        disk_id: The disk.
        item_id: The medium.
        old: The folder before.
        new: The folder after, where it lies.
        root: The disk's root.
        category: The medium's category now.
        files: Each file's inode and size when the move began, by its path below the folder.

    Raises:
        Unproved: A file is described at both places and is not proved one; nothing is changed.
        sqlite3.Error: The index cannot be written; nothing is.
    """
    before, after = old.relative_to(root).as_posix(), new.relative_to(root).as_posix()
    recorded = {fold_text(name): found for name, found in files.items()}
    with closing(sqlite3.connect(str(db_path), isolation_level=None)) as conn:
        conn.row_factory = sqlite3.Row
        refuse_newer_schema(conn, MIGRATIONS_DIR)
        apply_pragmas(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            moving: dict[str, list[tuple[int, list[str]]]] = {}
            for path_id, _rel_path, below in rows_below(conn, disk_id, before):
                moving.setdefault(fold_text("/".join(below)), []).append((path_id, below))
            there: dict[str, list[int]] = {}
            for path_id, _rel_path, below in rows_below(conn, disk_id, after):
                there.setdefault(fold_text("/".join(below)), []).append(path_id)
            doubts: list[str] = []
            for key, rows in moving.items():
                (keep, below), others = rows[0], [path_id for path_id, _below in rows[1:]]
                doubts += _join(conn, item_id, keep, others, there.get(key, []), new, below, recorded)
            if doubts:
                raise Unproved(sorted(doubts))
            for rows in moving.values():
                path_id, below = rows[0]
                conn.execute(
                    "UPDATE path SET rel_path = ?, dir_mtime_ns = NULL, last_walked_at = NULL WHERE id = ?",
                    ("/".join([after, *below]), path_id),
                )
            conn.execute(
                "UPDATE media_item SET category_id = ?, date_modified = ? WHERE id = ?",
                (category, int(time.time()), item_id),
            )
            values = conn.execute(
                "SELECT item_id, value FROM item_attribute WHERE key = ? AND value IS NOT NULL", (ATTR_DISPATCH_PATH,)
            ).fetchall()
            conn.executemany(
                "UPDATE item_attribute SET value = ? WHERE item_id = ? AND key = ?",
                [
                    (renamed, owner, ATTR_DISPATCH_PATH)
                    for owner, value in values
                    if (renamed := rebased(value, old, new)) is not None
                ],
            )
            conn.execute("UPDATE disk SET merkle_root = NULL WHERE id = ?", (disk_id,))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise

"""Point the index at a media folder moved to another category of its disk."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

from personalscraper.core.path_forms import fold_text, rebased
from personalscraper.core.sqlite import refuse_newer_schema
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from personalscraper.indexer.repos.item_repo import ATTR_DISPATCH_PATH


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


def rebase_folder(
    db_path: Path, *, disk_id: int, item_id: int, old: Path, new: Path, root: Path, category: str
) -> None:
    """Name a moved folder, and the medium's category, in one transaction. Run again, it changes nothing more.

    Rows of files long gone may hold the new name: they leave first. The caller has refused a live one.

    Args:
        db_path: ``library.db``.
        disk_id: The disk.
        item_id: The medium.
        old: The folder before.
        new: The folder after.
        root: The disk's root.
        category: The medium's category now.

    Raises:
        sqlite3.Error: The index cannot be written; nothing is.
    """
    before, after = old.relative_to(root).as_posix(), new.relative_to(root).as_posix()
    with closing(sqlite3.connect(str(db_path), isolation_level=None)) as conn:
        refuse_newer_schema(conn, MIGRATIONS_DIR)
        apply_pragmas(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            moving = rows_below(conn, disk_id, before)
            if moving:
                for path_id, _rel_path, _below in rows_below(conn, disk_id, after):
                    conn.execute("DELETE FROM media_file WHERE path_id = ? AND deleted_at IS NOT NULL", (path_id,))
                    conn.execute("DELETE FROM path WHERE id = ?", (path_id,))
            for path_id, _rel_path, below in moving:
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
                    (there, owner, ATTR_DISPATCH_PATH)
                    for owner, value in values
                    if (there := rebased(value, old, new)) is not None
                ],
            )
            conn.execute("UPDATE disk SET merkle_root = NULL WHERE id = ?", (disk_id,))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise

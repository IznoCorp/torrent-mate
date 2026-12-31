"""What else is recorded of what leaves: a person's refusals and words on the files, and what the index owes.

The tables themselves, and what became of each, are in :mod:`personalscraper.app.handover.tables`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any, Final

from personalscraper.app.handover.selection import Row, Side, nfc, rows
from personalscraper.core.media_types import TV_TRAILER_SUBFOLDER, VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.core.sqlite import connect_read_only, open_db
from personalscraper.written_files import media_named_by

#: ``app.db``'s records keyed by a medium, with the column that names an account.
_OF_MEDIUM: Final = ("written_file", "owed", "off_catalogue_accepted")


def insert(conn: sqlite3.Connection, table: str, row: Row) -> int:
    """Insert a row of the preprod's store into the same table of production's, column for column.

    Args:
        conn: Production's store.
        table: The table, from the code.
        row: The row; a column production's table lacks is refused by SQLite.

    Returns:
        The new row id; ``0`` when production's table already held it.
    """
    columns = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    cursor = conn.execute(f"INSERT OR IGNORE INTO {table} ({columns}) VALUES ({marks})", tuple(row.values()))  # noqa: S608
    return int(cursor.lastrowid or 0) if cursor.rowcount else 0


def carry_exclusions(preprod: Side, prod: Side, cut: int) -> None:
    """Carry what a person excluded from cross-seed since the cut.

    Args:
        preprod: The preprod.
        prod: Production.
        cut: The operator's cut.
    """
    found = rows(preprod.stores.acquire_db, "SELECT * FROM cross_seed_exclusion WHERE excluded_at >= ?", cut)
    with closing(open_db(prod.stores.acquire_db)) as conn:
        for row in found:
            insert(conn, "cross_seed_exclusion", row)


def carry_media_records(preprod: Side, prod: Side, journal: Mapping[str, Any]) -> None:
    """Carry what ``app.db`` says of the media filed: what the app wrote in them, owes them and was accepted.

    Args:
        preprod: The preprod.
        prod: Production.
        journal: The journal, for the folders filed and the accounts.
    """
    media = {
        medium
        for entry in journal["titles"].values()
        if entry["state"] == "moved" and Path(entry["dest"]).is_dir()
        for medium in media_named_by(Path(entry["dest"]))
    }
    accounts = journal["accounts"]
    shows = {tuple(medium.split(":")[1:]) for medium in media if medium.startswith("tvshow:")}
    with closing(open_db(prod.stores.app_db)) as conn:
        for row in rows(preprod.stores.app_db, "SELECT * FROM written_file"):
            if row["medium"] in media:
                insert(conn, "written_file", row)
                if row["category_by_person"]:
                    conn.execute(
                        "UPDATE written_file SET category_by_person = 1 WHERE sha256 = ? AND medium = ?",
                        (row["sha256"], row["medium"]),
                    )
        for row in rows(preprod.stores.app_db, "SELECT * FROM owed"):
            if row["medium"] in media:
                insert(conn, "owed", row)
        for row in rows(preprod.stores.app_db, "SELECT * FROM off_catalogue_accepted"):
            if (row["provider"], row["provider_id"]) in shows:
                by = accounts.get(row["accepted_by"], row["accepted_by"])
                insert(conn, "off_catalogue_accepted", {**row, "accepted_by": by})


def unindexed(prod: Side, entry: Mapping[str, Any]) -> list[str]:
    """The videos of a filed folder that production's index does not hold.

    Args:
        prod: Production.
        entry: The folder's journal entry.

    Returns:
        Their paths below the folder.
    """
    dest = Path(entry["dest"])
    with closing(connect_read_only(prod.stores.library_db, isolation_level=None)) as conn:
        held = {
            nfc(Path(mount) / rel / name)
            for mount, rel, name in conn.execute(
                "SELECT d.mount_path, p.rel_path, f.filename FROM media_file f JOIN path p ON p.id = f.path_id"
                " JOIN disk d ON d.id = p.disk_id WHERE f.deleted_at IS NULL AND d.mount_path IS NOT NULL"
            )
        }
    return [
        name
        for name in entry["files"]
        if Path(name).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        and TV_TRAILER_SUBFOLDER not in Path(name).parts
        and not is_trailer_filename(Path(name).name)
        and nfc(dest / name) not in held
    ]

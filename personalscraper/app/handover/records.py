"""What else is recorded of what leaves: a person's refusals and words on the files, and what the index owes.

The tables themselves, and what became of each, are in :mod:`personalscraper.app.handover.tables`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Iterator, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any, Final

from personalscraper.app.handover.selection import Row, Side, nfc, rows
from personalscraper.core.media_types import TV_TRAILER_SUBFOLDER, VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.core.sqlite import connect_read_only, open_db
from personalscraper.written_files import media_named_by

#: The records of one torrent that :func:`missing_records` asks production for, with the column naming it.
_OF_TORRENT: Final = (
    ("grab_cost", "info_hash"),
    ("torrent_upload", "info_hash"),
    ("torrent_upload_day", "info_hash"),
    ("cross_seed_publication", "source_hash"),
)

_EXCLUSIONS: Final = "SELECT * FROM cross_seed_exclusion WHERE excluded_at >= ?"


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
    found = rows(preprod.stores.acquire_db, _EXCLUSIONS, cut)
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
    with closing(open_db(prod.stores.app_db)) as conn:
        for table, row in _media_rows(preprod, journal):
            if table == "off_catalogue_accepted":
                by = journal["accounts"].get(row["accepted_by"], row["accepted_by"])
                row = {**row, "accepted_by": by}
            insert(conn, table, row)
            if table == "written_file" and row["category_by_person"]:
                conn.execute(
                    "UPDATE written_file SET category_by_person = 1 WHERE sha256 = ? AND medium = ?",
                    (row["sha256"], row["medium"]),
                )


def rejections(preprod: Side, accounts: Mapping[str, str]) -> list[Row]:
    """The preprod's « not interested » marks of the people who have a production account, said as production's.

    Args:
        preprod: The preprod.
        accounts: Preprod account to production's, for those matched.

    Returns:
        The rows.
    """
    found = rows(preprod.stores.app_db, "SELECT * FROM suggestion_rejection")
    return [{**row, "account_id": accounts[row["account_id"]]} for row in found if row["account_id"] in accounts]


def carry_rejections(preprod: Side, prod: Side, accounts: Mapping[str, str]) -> None:
    """Add the preprod's « not interested » marks to production's: a title refused is not proposed again.

    A mark production already holds keeps its own date and ids.

    Args:
        preprod: The preprod.
        prod: Production.
        accounts: Preprod account to production's, for those matched.
    """
    with closing(open_db(prod.stores.app_db)) as conn:
        for row in rejections(preprod, accounts):
            insert(conn, "suggestion_rejection", row)


def _media_rows(preprod: Side, journal: Mapping[str, Any]) -> Iterator[tuple[str, Row]]:
    """The preprod's ``app.db`` records of the media filed.

    Args:
        preprod: The preprod.
        journal: The journal, for the folders filed.

    Yields:
        The table and the row.
    """
    media = {
        medium
        for entry in journal["titles"].values()
        if entry["state"] == "moved" and Path(entry["dest"]).is_dir()
        for medium in media_named_by(Path(entry["dest"]))
    }
    shows = {tuple(medium.split(":")[1:]) for medium in media if medium.startswith("tvshow:")}
    for table in ("written_file", "owed"):
        for row in rows(preprod.stores.app_db, f"SELECT * FROM {table}"):  # noqa: S608
            if row["medium"] in media:
                yield table, row
    for row in rows(preprod.stores.app_db, "SELECT * FROM off_catalogue_accepted"):
        if (row["provider"], row["provider_id"]) in shows:
            yield "off_catalogue_accepted", row


def missing_records(
    preprod: Side,
    prod: Side,
    journal: Mapping[str, Any],
    cut: int,
    hashes: Collection[str],
    accounts: Mapping[str, str],
) -> Iterator[str]:
    """Name the records of the preprod that production's stores do not hold, matched on each table's key.

    Args:
        preprod: The preprod.
        prod: Production.
        journal: The journal.
        cut: The operator's cut.
        hashes: The torrents handed over, lower case.
        accounts: Preprod account to production's, as matched now.

    Yields:
        One sentence per table and store.
    """
    acquire = [("cross_seed_exclusion", row) for row in rows(preprod.stores.acquire_db, _EXCLUSIONS, cut)]
    for table, column in _OF_TORRENT:
        sql = f"SELECT * FROM {table} WHERE lower({column}) = ?"  # noqa: S608
        acquire += [(table, row) for one in sorted(hashes) for row in rows(preprod.stores.acquire_db, sql, one)]
    app = list(_media_rows(preprod, journal))
    app += [("suggestion_rejection", row) for row in rejections(preprod, accounts)]
    for path, records in ((prod.stores.acquire_db, acquire), (prod.stores.app_db, app)):
        lacking: dict[str, int] = {}
        with closing(connect_read_only(path, isolation_level=None)) as conn:
            for table, row in records:
                key = [one[1] for one in conn.execute(f"PRAGMA table_info({table})") if one[5]]
                if table == "written_file" and row["category_by_person"]:
                    key.append("category_by_person")
                where = " AND ".join(f"{name} = ?" for name in key)
                sql = f"SELECT 1 FROM {table} WHERE {where}"  # noqa: S608
                if conn.execute(sql, [row[name] for name in key]).fetchone() is None:
                    lacking[table] = lacking.get(table, 0) + 1
        for table, count in lacking.items():
            yield f"{table}: {count} of the preprod's rows are not in production"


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

"""The index of a library folder scraped in place under another identity.

A correction rewrites a folder's NFO, and may rename the folder; the files' own rows follow in
:func:`~personalscraper.dispatch.post_maintenance.run_scoped_refresh`, which creates no ``media_item``. Without a
row of its own, the folder's files stayed under the medium it is no longer, or under no medium at all.

Two moves, around that refresh. :func:`stage_corrected_folder` gives the folder the row its new NFO names, once
the row it leaves points at another folder of its own, if it has one: a row in two folders is never renamed whole
by one of them. :func:`retire_emptied` removes the rows the folder left holding no file.

THE DATE IT ENTERED THE LIBRARY GOES WITH THE FOLDER: it is the same video, and « Ajout récent » follows that date.
A FOLDER IS NAMED BY :func:`~personalscraper.indexer.repos.item_repo.dispatch_path_key`: the index may spell an accent
as the disk lists it, and the correction as the scrape wrote it.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper._fs_utils import NTFS_QUESTION_MARK, name_key
from personalscraper.conf.ids import TV_CATEGORY_IDS
from personalscraper.core.identity import ItemId
from personalscraper.core.sqlite import apply_pragmas, refuse_newer_schema
from personalscraper.indexer.deletion import forget_copy_files, remove_items
from personalscraper.indexer.duplicates import item_copies
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR
from personalscraper.indexer.own_folder import folder_stands
from personalscraper.indexer.release_linker import relink_after_rename
from personalscraper.indexer.repos.item_repo import (
    _ATTR_DISPATCH_PATH,
    _ATTR_REIDENTIFIED_AT,
    _like_skeleton,
    _provider_ids,
    dispatch_path_key,
    find_id_by_dispatch_path,
    find_id_by_second_folder,
    get_attr,
    ids_by_dispatch_path,
    upsert_attr,
)
from personalscraper.indexer.repos.unidentified_repo import forget
from personalscraper.indexer.scanner._modes._item_stage import (
    REASON_NFO_UNREADABLE,
    _category_dirs_on_disk,
    _nfo_metadata_for_dir,
    build_item_row,
    scan_and_stage_dir,
)
from personalscraper.indexer.scanner._walker import videos_below
from personalscraper.indexer.schema import ItemAttributeRow
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import parse_title_year

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig
    from personalscraper.indexer.schema import MediaItemKind

log = get_logger("indexer.reidentify")

__all__ = [
    "missing_of",
    "owners_of",
    "retire_emptied",
    "stage_corrected_folder",
    "stage_kept_folder",
    "stage_unknown_folder",
]

#: ``deleted_item.reason`` of a row whose one folder was given to another medium.
RETIRED_REASON = "reidentified"


def _connected(db_path: Path) -> sqlite3.Connection:
    """Open the index for writing.

    Args:
        db_path: Path of ``library.db``.

    Returns:
        The connection, in autocommit.
    """
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
    apply_pragmas(conn)
    return conn


def _files_of(conn: sqlite3.Connection, folders: Sequence[Path]) -> list[tuple[int, int | None, str]]:
    """The live files the index holds below some folders.

    Args:
        conn: The index.
        folders: The folders.

    Returns:
        Each file's id, the row holding it (``None`` when none does) and its path.
    """
    found: list[tuple[int, int | None, str]] = []
    # THE FOLDED KEY DECIDES: the volume ignores letter case (macFUSE-NTFS records a folder in another case than it
    # lists) and the index may hold another Unicode form or U+F025 for « ? ». The pattern only narrows.
    for folder in folders:
        below = f"{folder}/"
        key = dispatch_path_key(name_key(below))
        rows = conn.execute(
            "SELECT f.id, COALESCE(r.item_id, s.item_id), d.mount_path || '/' || p.rel_path || '/', f.filename"
            " FROM media_file f"
            " LEFT JOIN media_release r ON r.id = f.release_id"
            " LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id"
            " JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id"
            " WHERE f.deleted_at IS NULL"
            " AND d.mount_path || '/' || p.rel_path || '/' LIKE ? ESCAPE '\\'",
            (_like_skeleton(below.replace("?", NTFS_QUESTION_MARK)) + "%",),
        ).fetchall()
        found.extend(
            (file_id, owner, directory + filename)
            for file_id, owner, directory, filename in rows
            if dispatch_path_key(name_key(directory)).startswith(key)
        )
    return list(dict.fromkeys(found))


def unlinked_videos(conn: sqlite3.Connection, folder: Path) -> list[str]:
    """The videos the disk has below a folder that the index gives to no medium.

    Args:
        conn: The index.
        folder: The folder.

    Returns:
        The names of those not indexed, or indexed and linked to nothing.

    Raises:
        OSError: The folder is there and cannot be listed.
    """
    if folder.is_dir():
        os.listdir(folder)  # the walk says nothing of a folder it cannot list: here it is no answer
    held = {
        dispatch_path_key(name_key(path)) for _file_id, owner, path in _files_of(conn, [folder]) if owner is not None
    }
    return [Path(video).name for video in videos_below(str(folder)) if dispatch_path_key(name_key(video)) not in held]


def _owners(conn: sqlite3.Connection, folders: Sequence[Path]) -> list[int]:
    """The rows that own some folders: by their dispatch folder, and by the files they hold there.

    Args:
        conn: The index.
        folders: The folder before its scrape, and after it.

    Returns:
        Their ids, each once.
    """
    found = [find_id_by_dispatch_path(conn, str(folder)) for folder in folders]
    found.extend(item_id for _file_id, item_id, _path in _files_of(conn, folders))
    return [one for one in dict.fromkeys(found) if one is not None]


def owners_of(config: Config, folder: Path, scraped: Path) -> list[int]:
    """The rows that own a corrected folder now: nothing says it any more once :func:`stage_corrected_folder` began.

    Args:
        config: The configuration, naming ``library.db``.
        folder: The folder before its scrape.
        scraped: The folder after it.

    Returns:
        Their ids, each once.

    Raises:
        sqlite3.Error: When the index cannot be read.
    """
    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    with closing(_connected(db_path)) as conn:
        return _owners(conn, list(dict.fromkeys((folder, scraped))))


def _other_copies(conn: sqlite3.Connection, owner: int, own_keys: set[str]) -> list[tuple[str, Path]]:
    """The folders a row has beside the one being corrected, that are still there.

    Args:
        conn: The index.
        owner: The row.
        own_keys: The keys of the folder corrected, under the name it had and the one it has.

    Returns:
        Each one's disk label and path. One an earlier rename left in the index until its next scan is not among them.
    """
    copies = [
        (copy.disk_label, Path(copy.mount_path) / copy.spellings[0])
        for copy in item_copies(conn, owner)
        if copy.mount_path is not None
    ]
    return [
        (label, path)
        for label, path in copies
        if dispatch_path_key(str(path)) not in own_keys and folder_stands(conn, str(path)) is not False
    ]


def _keep_entry_date(conn: sqlite3.Connection, staged: int, left: Sequence[int], own_keys: set[str]) -> None:
    """Give the row of a corrected folder the date its medium entered the library: the video is the same.

    Args:
        conn: The index.
        staged: The folder's row now.
        left: The rows that had the folder.
        own_keys: The keys of the folder, under the name it had and the one it has.
    """
    former = [one for one in left if one != staged]
    # A medium the library also holds elsewhere entered it by itself: its date is its own.
    if not former or _other_copies(conn, staged, own_keys):
        return
    entered = conn.execute(
        f"SELECT MIN(date_created) FROM media_item WHERE id IN ({', '.join('?' * len(former))})", former
    ).fetchone()[0]
    if entered is None:
        return
    conn.execute("UPDATE media_item SET date_created = ? WHERE id = ?", (entered, staged))
    upsert_attr(conn, ItemAttributeRow(item_id=staged, key=_ATTR_REIDENTIFIED_AT, value=str(int(time.time()))))


def _ids_of(conn: sqlite3.Connection, item_id: int) -> dict[str, str]:
    """The provider ids one row holds.

    Args:
        conn: The index.
        item_id: The row.

    Returns:
        ``"family.key" → id``, as :func:`~personalscraper.indexer.repos.item_repo.upsert` compares them.
    """
    row = conn.execute("SELECT external_ids_json FROM media_item WHERE id = ?", (item_id,)).fetchone()
    return {} if row is None else _provider_ids(row[0])


def _drop_former_identity(
    conn: sqlite3.Connection, item_id: int, former: dict[str, str], scraped: Path, kind: MediaItemKind
) -> None:
    """Give a row that was kept the new sheet's ids alone, when the sheet shares none with what the row held.

    An upsert lays the incoming ids over the stored ones, family by family. A sheet naming a TMDB id only would leave a
    former TVDB id on the row, and the former medium's catalogue would still be counted for it.

    Args:
        conn: The index.
        item_id: The corrected folder's row, which holds no other folder.
        former: The ids it held before the sheet was read.
        scraped: The corrected folder.
        kind: ``"movie"`` or ``"show"``.
    """
    title, year = parse_title_year(scraped.name)
    meta, status = _nfo_metadata_for_dir(scraped, title, kind == "show")
    sheet = build_item_row(
        title=title,
        kind=kind,
        year=year,
        category_id="",
        tvdb_id=meta["tvdb_id"],
        tmdb_id=meta["tmdb_id"],
        imdb_id=meta["imdb_id"],
        nfo_default=meta["canonical_provider"],
        nfo_status=status,
    )
    said = _provider_ids(sheet["external_ids_json"])
    if said and not said.items() & former.items():
        conn.execute(
            "UPDATE media_item SET external_ids_json = ?, canonical_provider = ? WHERE id = ?",
            (sheet["external_ids_json"], sheet["canonical_provider"], item_id),
        )


def stage_corrected_folder(
    config: Config, disk: DiskConfig, folder: Path, scraped: Path, kind: MediaItemKind, *, left: Sequence[int] = ()
) -> int | None:
    """Give a corrected folder the row its new NFO names, before its files are refreshed.

    The rows that owned it, for :func:`retire_emptied`, are to be read first (:func:`owners_of`).

    Args:
        config: The configuration, naming the categories and ``library.db``.
        disk: The disk holding the folder.
        folder: The folder before its scrape.
        scraped: The folder after it.
        kind: ``"movie"`` or ``"show"``.
        left: What :func:`owners_of` said: a scan since may have given the folder its new row already.

    Returns:
        Its row now; ``None`` when the folder lies in no category of the disk, or its sheet names nothing: it has
        none of its own.

    Raises:
        sqlite3.Error: When the index cannot be read or written.
    """
    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    category = next((one for one, root in _category_dirs_on_disk(config, disk) if scraped.parent == root), None)
    if category is None:
        log.warning("indexer.reidentify.no_category", folder=str(scraped))
        return None
    with closing(_connected(db_path)) as conn:
        owners = _owners(conn, list(dict.fromkeys((folder, scraped))))
        own_keys = {dispatch_path_key(str(one)) for one in (folder, scraped)}
        for owner in owners:
            others = _other_copies(conn, owner, own_keys)
            recorded = get_attr(conn, owner, _ATTR_DISPATCH_PATH)
            leaves = recorded is None or not recorded.value or dispatch_path_key(recorded.value) in own_keys
            # A ROW WHOSE OWN FOLDER IS ANOTHER ONE KEEPS IT: it only leaves the folder being corrected.
            if others and leaves:
                label, stays = others[0]
                # NO FILE IS FORGOTTEN: the row only stops naming the folder it is about to leave.
                forget_copy_files(db_path, ItemId(owner), [], kept_disk=label, kept_folder=stays)
                stage_kept_folder(config, stays)
        former = {owner: _ids_of(conn, owner) for owner in owners}
        staged = scan_and_stage_dir(conn, scraped, disk, category, kind, disks=config.disks)
        if staged is not None:
            if staged in former and not _other_copies(conn, staged, own_keys):
                _drop_former_identity(conn, staged, former[staged], scraped, kind)
            forget(conn, str(folder))  # the name it had: the scrape renames a folder nothing identified
            _keep_entry_date(conn, staged, list(dict.fromkeys((*left, *owners))), own_keys)
        # A folder that kept its name keeps its files' rows: the refresh sees nothing moved, so they follow here.
        for file_id, _item_id, path in _files_of(conn, [scraped]) if staged is not None else ():
            relink_after_rename(conn, file_id, path)
    log.info("indexer.reidentify.staged", folder=str(scraped), item_id=staged, owners=owners)
    return staged


def stage_kept_folder(config: Config, folder: Path) -> None:
    """Read into its medium's row the folder that just became its own: its NFO's title, its artwork, its category.

    The row was read from the folder it left.

    Args:
        config: The configuration, naming the disks, the categories and ``library.db``.
        folder: The folder kept, already recorded as the medium's own.

    Raises:
        OSError: When the folder cannot be read.
        sqlite3.Error: When the index cannot be read or written.
    """
    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    for disk in config.disks:
        for category, root in _category_dirs_on_disk(config, disk):
            if folder.parent != root:
                continue
            kind: MediaItemKind = "show" if category in TV_CATEGORY_IDS else "movie"
            with closing(_connected(db_path)) as conn:
                scan_and_stage_dir(conn, folder, disk, category, kind, disks=config.disks)
            return
    log.warning("indexer.reidentify.no_category", folder=str(folder))


def stage_unknown_folder(config: Config, disk: DiskConfig, folder: Path) -> None:
    """Give a filed folder the row its NFO names, when no medium of the index records it as its own.

    The dispatch writes that row as it files; an index locked at that moment left the folder without one.

    Args:
        config: The configuration, naming the categories and ``library.db``.
        disk: The disk holding the folder.
        folder: The media folder.

    Raises:
        sqlite3.Error: When the index cannot be read or written.
    """
    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    category = next((one for one, root in _category_dirs_on_disk(config, disk) if folder.parent == root), None)
    if category is None:
        return
    with closing(_connected(db_path)) as conn:
        if find_id_by_dispatch_path(conn, str(folder)) is None:
            kind: MediaItemKind = "show" if category in TV_CATEGORY_IDS else "movie"
            scan_and_stage_dir(conn, folder, disk, category, kind, disks=config.disks)


def missing_of(config: Config, folder: Path) -> str | None:
    """Say what the index still lacks of a media folder, once it was staged and refreshed.

    A FOLDER NO PROVIDER ID NAMES LACKS NOTHING A PASS CAN GIVE: it is listed among the unidentified ones, for a person
    to say what it is. One whose NFO could not be read is not: the next try may read it.

    Args:
        config: The configuration, naming ``library.db``.
        folder: The media folder.

    Returns:
        ``None`` when a medium records it, the index holds each video the disk has there, and that medium holds every
        file the index has there, or when it waits for a person; else ``"row"`` (no medium records it), ``"files"``
        (the index does not hold a video of it, by the scanner's own rules) or ``"links"`` (some are no one's, or
        another medium's).

    Raises:
        sqlite3.Error: When the index cannot be read.
    """
    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    key = dispatch_path_key(str(folder))
    with closing(_connected(db_path)) as conn:
        own = {*ids_by_dispatch_path(conn, str(folder)), find_id_by_second_folder(conn, str(folder))} - {None}
        if not own:
            refused = conn.execute("SELECT reason FROM unidentified_folder WHERE folder_key = ?", (key,)).fetchone()
            return "row" if refused is None or refused[0] == REASON_NFO_UNREADABLE else None
        files = _files_of(conn, [folder])
    held = {dispatch_path_key(name_key(path)) for _file_id, _item_id, path in files}
    if any(dispatch_path_key(name_key(video)) not in held for video in videos_below(str(folder))):
        return "files"
    return None if own.issuperset(item_id for _file_id, item_id, _path in files) else "links"


def retire_emptied(db_path: Path, owners: Sequence[int]) -> int:
    """Remove the rows a corrected folder left with no live file: they name a medium the library does not hold.

    Args:
        db_path: Path of ``library.db``.
        owners: What :func:`owners_of` said before the folder had its new row, that row left out, once the folder's
            files were refreshed.

    Returns:
        The rows removed.

    Raises:
        sqlite3.Error: When the index cannot be read or written.
    """
    with closing(_connected(db_path)) as conn:
        emptied = [ItemId(owner) for owner in owners if not item_copies(conn, owner)]
    return remove_items(db_path, emptied, journal=None, actor="tunnel", reason=RETIRED_REASON)

"""The episode files of the index: read by show, and followed when one of them is renamed by hand.

:func:`episode_files` answers every live video linked to an episode, with the numbers the index holds for it.
:func:`follow_moves` is the one write: the rows of files just renamed on the disk point at their new place, and each
is linked to the episode its new path names (:func:`~personalscraper.indexer.release_linker.relink_after_rename`), in
one transaction. A scan would find the same by content, hours later; until then every screen would say the old one.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final

from personalscraper.core.identity import ItemId
from personalscraper.core.media_types import (
    VIDEO_EXTENSIONS,
    is_extras_path,
    is_sample_path,
    is_trailer_path,
    media_folder_of,
)
from personalscraper.core.path_forms import fold_text
from personalscraper.core.sqlite import refuse_newer_schema, rows_at_once
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR
from personalscraper.indexer.outbox._disk import _ensure_path_id
from personalscraper.indexer.release_linker import parse_episode_span, relink_after_rename, settle_spans
from personalscraper.logger import get_logger

__all__ = ["EpisodeFile", "FileMove", "RowTaken", "UnplacedFile", "episode_files", "follow_moves", "unplaced_files"]

log = get_logger("indexer.episode_files")

_FILES_SQL: Final = """
SELECT f.id, s.item_id, f.filename, f.size_bytes, f.mtime_ns, p.rel_path, d.id, d.label, d.mount_path, d.is_mounted,
       s.number, e.number, last.number
FROM media_file f
JOIN media_release r ON r.id = f.release_id
JOIN episode e ON e.id = r.episode_id
JOIN season s ON s.id = e.season_id
LEFT JOIN episode last ON last.id = r.episode_end_id
JOIN path p ON p.id = f.path_id
JOIN disk d ON d.id = p.disk_id
WHERE f.deleted_at IS NULL
"""


_UNPLACED_SQL: Final = """
SELECT f.id, r.item_id, f.filename, f.size_bytes, p.rel_path, d.label
FROM media_file f
JOIN media_release r ON r.id = f.release_id
JOIN media_item i ON i.id = r.item_id
JOIN path p ON p.id = f.path_id
JOIN disk d ON d.id = p.disk_id
WHERE f.deleted_at IS NULL AND r.episode_id IS NULL AND i.kind = 'show'
ORDER BY r.item_id, p.rel_path, f.filename, f.id
"""


@dataclass(frozen=True, slots=True)
class UnplacedFile:
    """One live video of a show that is attached to no episode.

    Attributes:
        file_id: ``media_file.id``.
        item_id: The show's row.
        name: The file's name, as the index spells it.
        size_bytes: Its indexed size.
        directory: Its directory below the disk's root, as the index spells it.
        disk: ``disk.label``.
    """

    file_id: int
    item_id: ItemId
    name: str
    size_bytes: int
    directory: str
    disk: str


class RowTaken(Exception):
    """A live file of the index already sits where one is to be written: the index does not say what the disk does."""


@dataclass(frozen=True, slots=True)
class EpisodeFile:
    """One live video of an episode, or of consecutive ones.

    Attributes:
        file_id: ``media_file.id``.
        item_id: The show's row.
        name: The file's name, as the index spells it.
        size_bytes: Its indexed size.
        mtime_ns: Its indexed modification time.
        directory: Its directory below the disk's root, as the index spells it.
        disk_id: ``disk.id``.
        disk: ``disk.label``.
        mount_path: The disk's root, ``None`` when unknown.
        mounted: Whether the index says the disk is mounted.
        season: Its season.
        first: Its first episode.
        last: Its last one: *first* itself for a single episode.
    """

    file_id: int
    item_id: ItemId
    name: str
    size_bytes: int
    mtime_ns: int
    directory: str
    disk_id: int
    disk: str
    mount_path: str | None
    mounted: bool
    season: int
    first: int
    last: int

    @property
    def numbers(self) -> range:
        """The episodes it holds.

        Returns:
            Its numbers in its season.
        """
        return range(self.first, self.last + 1)

    @property
    def media_folder(self) -> str:
        """The show's folder it lies in.

        Returns:
            ``<category>/<media folder>``, as the index spells it.
        """
        return "/".join(self.directory.strip("/").split("/")[:2])


@dataclass(frozen=True, slots=True)
class FileMove:
    """A file renamed on one disk.

    Attributes:
        old: Where it was, below the disk's root.
        new: Where it is.
    """

    old: PurePosixPath
    new: PurePosixPath

    def reversed(self) -> FileMove:
        """The move that undoes it.

        Returns:
            From *new* to *old*.
        """
        return FileMove(self.new, self.old)


def _span_end(name: str, first: int, recorded: int | None) -> int:
    """The last episode of a file: what its own name says, else what the index recorded.

    THE SPAN BELONGS TO THE FILE: an index written before each had its own release gives several files the end of one.

    Args:
        name: The file's name.
        first: Its first episode.
        recorded: The index's last episode, ``None`` for a single one or a span never recorded.

    Returns:
        The last episode, never below the first.
    """
    span = parse_episode_span(name)
    if span is not None and span[0] == first:
        return span[1]
    return first if recorded is None else max(first, recorded)


def _by_show(row: list[Any]) -> tuple[int, int, int, str, int]:
    """Where a row of :data:`_FILES_SQL` stands: by show, season, episode then name.

    Args:
        row: It.

    Returns:
        Its place.
    """
    return row[1], row[10], row[11], row[2], row[0]


def episode_files(conn: sqlite3.Connection) -> list[EpisodeFile]:
    """Read the live episode videos of every show.

    Args:
        conn: An open connection to ``library.db``.

    Returns:
        The files, by show, season, episode then name. A subtitle, an image or a NFO is none.
    """
    found = []
    for row in sorted(rows_at_once(conn, _FILES_SQL, width=13), key=_by_show):
        file_id, item, name, size, mtime, directory, disk_id, disk, mount, mounted, season, first, last = row
        if PurePosixPath(name).suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
            continue
        found.append(
            EpisodeFile(
                file_id=file_id,
                item_id=ItemId(item),
                name=name,
                size_bytes=size,
                mtime_ns=mtime,
                directory=directory,
                disk_id=disk_id,
                disk=disk,
                mount_path=mount,
                mounted=bool(mounted),
                season=season,
                first=first,
                last=_span_end(name, first, last),
            )
        )
    return found


def unplaced_files(conn: sqlite3.Connection) -> list[UnplacedFile]:
    """Read the live videos of the shows that no episode holds: filed under their release's name, or misnamed.

    Args:
        conn: An open connection to ``library.db``.

    Returns:
        The files, by show, directory then name. A trailer, a sample or a bonus is none.
    """
    found = []
    for file_id, item, name, size, directory, disk in conn.execute(_UNPLACED_SQL):
        path = Path(directory) / name
        medium = media_folder_of(Path(directory))
        if (
            path.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
            and not is_trailer_path(medium, path)
            and not is_sample_path(medium, path)
            and not is_extras_path(medium, path)
        ):
            found.append(UnplacedFile(file_id, ItemId(item), name, size, directory, disk))
    return found


def _rows_at(conn: sqlite3.Connection, disk_id: int, place: PurePosixPath) -> list[tuple[int, bool]]:
    """The index rows of one place, whatever the spelling (NFC or NFD, any case) it was recorded in.

    Args:
        conn: The open connection.
        disk_id: The disk.
        place: The file, below the disk's root.

    Returns:
        Each row's id and whether it is live.
    """
    wanted = fold_text(str(place))
    category = place.parts[0]
    # Narrowed by the category, whose spelling is plain, before the names are compared folded.
    rows = conn.execute(
        "SELECT f.id, p.rel_path, f.filename, f.deleted_at IS NULL FROM media_file f JOIN path p ON p.id = f.path_id"
        " WHERE p.disk_id = ? AND p.rel_path LIKE ? ESCAPE '\\'",
        (disk_id, category.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"),
    )
    return [
        (int(file_id), bool(live))
        for file_id, rel_path, name, live in rows
        if fold_text(f"{rel_path.strip('/')}/{name}") == wanted
    ]


def _directory_id(conn: sqlite3.Connection, disk_id: int, directory: PurePosixPath) -> int:
    """The row of a directory, in the spelling the index already holds it in, else a new one.

    Args:
        conn: The open connection.
        disk_id: The disk.
        directory: The directory, below the disk's root.

    Returns:
        Its ``path.id``.
    """
    wanted = fold_text(str(directory))
    for path_id, rel_path in conn.execute("SELECT id, rel_path FROM path WHERE disk_id = ?", (disk_id,)):
        if fold_text(rel_path.strip("/")) == wanted:
            return int(path_id)
    return _ensure_path_id(conn, disk_id, str(directory))


def _as_listed(place: Path) -> str:
    """A file's name as its disk lists it, which is how a scan records it: HFS+ decomposes every name it is given.

    Args:
        place: The file.

    Returns:
        Its name in the disk's spelling; the one asked when the disk lists none.

    Raises:
        OSError: The directory cannot be read.
    """
    wanted = fold_text(place.name)
    return next((name for name in os.listdir(place.parent) if fold_text(name) == wanted), place.name)


def _drop_row(conn: sqlite3.Connection, file_id: int) -> None:
    """Take a row out, and its release when no other row is of it.

    Args:
        conn: The open connection.
        file_id: The row.
    """
    [release_id] = conn.execute("SELECT release_id FROM media_file WHERE id = ?", (file_id,)).fetchone()
    conn.execute("DELETE FROM media_file WHERE id = ?", (file_id,))
    conn.execute(
        "DELETE FROM media_release WHERE id = ? AND NOT EXISTS (SELECT 1 FROM media_file WHERE release_id = ?)",
        (release_id, release_id),
    )


def _is_of(conn: sqlite3.Connection, file_id: int, place: Path) -> bool:
    """Whether a row is of the very file now at a place, which a scan met under another name meanwhile.

    Args:
        conn: The open connection.
        file_id: The row.
        place: The file.

    Returns:
        Whether they have the same size and date. An NFO is always its own: its text was just written, and its name
        says whose it is.

    Raises:
        OSError: The file cannot be read.
    """
    if place.suffix.lower() == ".nfo":
        return True
    held = conn.execute("SELECT size_bytes, mtime_ns FROM media_file WHERE id = ?", (file_id,)).fetchone()
    stat = os.stat(place)
    return tuple(held) == (stat.st_size, stat.st_mtime_ns)


def follow_moves(
    db_path: Path,
    disk_id: int,
    root: Path,
    moves: Sequence[FileMove],
    *,
    to_disk_id: int | None = None,
    to_root: Path | None = None,
) -> int:
    """Point the rows of files renamed on the disk at their new place, each linked to the episode it now names.

    Args:
        db_path: ``library.db``.
        disk_id: The disk they lay on.
        root: Its root, as the index spells it.
        moves: The renames, done already.
        to_disk_id: The disk they lie on now; ``None`` for the same.
        to_root: Its root; ``None`` for the same.

    Returns:
        How many rows followed; a file the index never held has none.

    Raises:
        RowTaken: A live row of another file already names a destination; nothing is written.
        OSError: A file renamed cannot be read; nothing is written.
        sqlite3.Error: The transaction failed; it is rolled back.
    """
    to_disk_id = disk_id if to_disk_id is None else to_disk_id
    to_root = root if to_root is None else to_root
    followed = 0
    releases: set[int] = set()
    with closing(sqlite3.connect(str(db_path), isolation_level=None)) as conn:
        refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
        apply_pragmas(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            for move in moves:
                live = [file_id for file_id, is_live in _rows_at(conn, disk_id, move.old) if is_live]
                if not live:
                    continue
                kept = live[0]
                for file_id, is_live in _rows_at(conn, to_disk_id, move.new):
                    if file_id in live:
                        continue
                    if not is_live:
                        # A tombstone of a file long gone holds the name, which one live file alone may.
                        _drop_row(conn, file_id)
                    elif _is_of(conn, file_id, to_root / move.new):
                        # A scan met the file at its other name while an act was cut in the middle, and made a second
                        # row of it: the older one stays, which knows it since longer.
                        kept, second = min(kept, file_id), max(kept, file_id)
                        _drop_row(conn, second)
                    else:
                        raise RowTaken(str(move.new))
                path_id = _directory_id(conn, to_disk_id, move.new.parent)
                conn.execute(
                    "UPDATE media_file SET path_id = ?, filename = ?, miss_strikes = 0 WHERE id = ?",
                    (path_id, _as_listed(to_root / move.new), kept),
                )
                [left] = conn.execute("SELECT release_id FROM media_file WHERE id = ?", (kept,)).fetchone()
                releases.add(left)
                relink_after_rename(conn, kept, str(to_root / move.new))
                followed += 1
            # The files that shared the release of the one that left, in an index written before each had its own.
            settle_spans(conn, releases)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    log.info("indexer.episode_files.followed", rows=followed, moves=len(moves))
    return followed

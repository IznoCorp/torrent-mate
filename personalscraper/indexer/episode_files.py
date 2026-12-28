"""The episode files of the index, with the numbers it holds for each."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from personalscraper.core.identity import ItemId
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_extras_path, is_sample_path, is_trailer_filename
from personalscraper.indexer.release_linker import parse_episode_span

__all__ = ["EpisodeFile", "UnplacedFile", "episode_files", "unplaced_files"]

_FILES_SQL: Final = """
SELECT f.id, s.item_id, f.filename, f.size_bytes, p.rel_path, d.label, s.number, e.number, last.number
FROM media_file f
JOIN media_release r ON r.id = f.release_id
JOIN episode e ON e.id = r.episode_id
JOIN season s ON s.id = e.season_id
LEFT JOIN episode last ON last.id = r.episode_end_id
JOIN path p ON p.id = f.path_id
JOIN disk d ON d.id = p.disk_id
WHERE f.deleted_at IS NULL
ORDER BY s.item_id, s.number, e.number, f.filename, f.id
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


@dataclass(frozen=True, slots=True)
class EpisodeFile:
    """One live video of an episode, or of consecutive ones.

    Attributes:
        file_id: ``media_file.id``.
        item_id: The show's row.
        name: The file's name, as the index spells it.
        size_bytes: Its indexed size.
        directory: Its directory below the disk's root, as the index spells it.
        disk: ``disk.label``.
        season: Its season.
        first: Its first episode.
        last: Its last one: *first* itself for a single episode.
    """

    file_id: int
    item_id: ItemId
    name: str
    size_bytes: int
    directory: str
    disk: str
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


def _span_end(name: str, first: int, recorded: int | None) -> int:
    """The last episode of a file: what the index recorded, else what its name says.

    Args:
        name: The file's name.
        first: Its first episode.
        recorded: The index's last episode, ``None`` for a single one or a span never recorded.

    Returns:
        The last episode, never below the first.
    """
    if recorded is not None:
        return max(first, recorded)
    span = parse_episode_span(name)
    return span[1] if span is not None and span[0] == first else first


def episode_files(conn: sqlite3.Connection) -> list[EpisodeFile]:
    """Read the live episode videos of every show.

    Args:
        conn: An open connection to ``library.db``.

    Returns:
        The files, by show, season, episode then name. A subtitle, an image or a NFO is none.
    """
    found = []
    for row in conn.execute(_FILES_SQL):
        file_id, item, name, size, directory, disk, season, first, last = row
        if PurePosixPath(name).suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
            continue
        found.append(
            EpisodeFile(
                file_id=file_id,
                item_id=ItemId(item),
                name=name,
                size_bytes=size,
                directory=directory,
                disk=disk,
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
        if (
            path.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
            and not is_trailer_filename(name)
            and not is_sample_path(path)
            and not is_extras_path(path)
        ):
            found.append(UnplacedFile(file_id, ItemId(item), name, size, directory, disk))
    return found

"""The library's videos far shorter than their work: a bonus filed as the film, one disc of two, a cut-off copy.

What the filing refuses now (:mod:`personalscraper.dispatch._whole`) may be in the library already, and nothing said so:
the file bears the work's name. A film is compared to its sheet's runtime; an episode, whose sheet says none, to the
median of its season's.

A video may be as long and as heavy as it should and lack a part of itself all the same: :func:`with_empty_parts` reads
the files, which nothing in the index can tell.
"""

from __future__ import annotations

import sqlite3
import time
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Final

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_extras_path, is_sample_path, is_trailer_path
from personalscraper.core.video_length import LIBRARY_BLOCKS, empty_part
from personalscraper.core.whole_work import same_parts
from personalscraper.nfo_utils import film_runtime

__all__ = ["short_works", "with_empty_parts"]

#: Under these shares a video is said. No film of the operator's library is under 0.71 of its runtime; of its episodes,
#: six are under 0.4 of their season's median, four of them cut off or a bonus.
_FILM_SHARE: Final = 0.6
_EPISODE_SHARE: Final = 0.4
#: The episodes a season must hold for its median to say anything.
_SEASON_LEAST: Final = 3

_FILES: Final = """
SELECT d.mount_path, p.rel_path, f.filename,
       (SELECT MAX(s.duration_ms) FROM media_stream s WHERE s.file_id = f.id),
       r.item_id, e.season_id, e.number, r.episode_end_id
  FROM media_file f
  JOIN path p ON p.id = f.path_id
  JOIN disk d ON d.id = p.disk_id
  JOIN media_release r ON r.id = f.release_id
  LEFT JOIN episode e ON e.id = r.episode_id
  LEFT JOIN season n ON n.id = e.season_id
 WHERE f.deleted_at IS NULL AND d.mount_path IS NOT NULL AND (n.number IS NULL OR n.number > 0)
"""


#: What is left to the disk between two videos: they are read while somebody may be watching one.
_REST_SECONDS: Final = 0.05

_VIDEOS: Final = """
SELECT d.mount_path, p.rel_path, f.filename
  FROM media_file f
  JOIN path p ON p.id = f.path_id
  JOIN disk d ON d.id = p.disk_id
 WHERE f.deleted_at IS NULL AND d.mount_path IS NOT NULL
 ORDER BY d.mount_path, p.rel_path, f.filename
"""


def with_empty_parts(conn: sqlite3.Connection) -> tuple[list[Path], int]:
    """Read every video in place, one after the other, and find those a part of which is zeros.

    Args:
        conn: The library's database.

    Returns:
        Their paths, and how many videos could not be read.
    """
    found: list[Path] = []
    unread = 0
    for mount, below, name in conn.execute(_VIDEOS).fetchall():
        video = Path(mount) / below / name
        if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
            continue
        empty = empty_part(video, blocks=LIBRARY_BLOCKS)
        if empty:
            found.append(video)
        unread += empty is None
        time.sleep(_REST_SECONDS)
    return found, unread


def short_works(conn: sqlite3.Connection) -> list[Path]:
    """Find them, among the files whose length the library has read, on the disks that are there.

    Args:
        conn: The library's database.

    Returns:
        Their paths, sorted.
    """
    films: dict[Path, dict[str, float]] = defaultdict(dict)
    seasons: dict[int, dict[int, dict[Path, float]]] = defaultdict(lambda: defaultdict(dict))
    for mount, below, name, length, film, season, number, end in conn.execute(_FILES):
        folder = Path(mount) / below
        video = folder / name
        if not length or video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
            continue
        medium = folder.parent if film is None else folder
        if is_trailer_path(medium, video) or is_sample_path(medium, video) or is_extras_path(medium.parent, video):
            continue
        if film is not None:
            films[folder][name] = length / 60_000
        elif end is None:
            seasons[season][number][video] = length / 60_000
    found: list[Path] = []
    for folder, lengths in films.items():
        whole = same_parts([Path(name).stem for name in lengths]) is not None
        longest = sum(lengths.values()) if whole else max(lengths.values())
        runtime = film_runtime(folder)
        if runtime and longest < _FILM_SHARE * runtime:
            found.append(folder / max(lengths, key=lambda name: lengths[name]))
    for episodes in seasons.values():
        held = {
            number: sum(files.values()) if same_parts([one.stem for one in files]) else max(files.values())
            for number, files in episodes.items()
        }
        usual = median(held.values())
        if len(held) >= _SEASON_LEAST:
            found += [next(iter(episodes[number])) for number, one in held.items() if one < _EPISODE_SHARE * usual]
    return sorted(found)

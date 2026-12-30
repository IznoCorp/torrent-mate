"""The library's videos that are not whole: cut before their end, a part missing inside, or a bonus filed as the film.

What the filing refuses now (:mod:`personalscraper.dispatch._whole`) may be in the library already, and nothing said so:
the file bears the work's name, and often its weight. THE INDEX ONLY POINTS AT A FILE, THE FILE ALONE PROVES: a length
the index holds may be its reader's, stopped at the damage, and a season of sketches has episodes of any length. So an
episode is never said for being short, only for being damaged; a film is, against the runtime of its sheet.

Three things point at a file: a Matroska whose tracks have different lengths in the index, which its reader measured
by going through it, when few of its season have that length and the file announces more; an episode far lighter than
its season's; a film whose length or weight is far under its runtime. A reading of every video needs none of them.

The first fades: a Matroska read again for its track titles (migration 022) takes the length of its header. After that,
only the weight, and the reading of every video, find an old damage.
"""

from __future__ import annotations

import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from statistics import median
from typing import Final

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_extras_path, is_sample_path, is_trailer_path
from personalscraper.core.video_length import Damage, damage_of, each_length_read_once, video_minutes
from personalscraper.core.whole_work import same_parts
from personalscraper.nfo_utils import film_runtime

__all__ = ["Fault", "NotWhole", "videos_not_whole"]

#: Under this share of its sheet's runtime a film is no whole film: none of the operator's library is under 0.71.
_FILM_SHARE: Final = 0.6
#: Under this many bytes for a minute of its runtime, a film's own length is read.
_FILM_BYTES: Final = 3_000_000
#: Under this share of its season's median weight an episode is read, in a season of so many files.
_EPISODE_WEIGHT: Final = 0.3
_SEASON_LEAST: Final = 3
#: Under this share of what the file announces, the length of the index is that of a reader stopped on its way.
_STOPPED_SHARE: Final = 0.97
#: So many episodes of about its length, itself counted, and this share of its season, and an episode's own was
#: measured to its end: its file is not asked. Several of one download may break at the same place.
_AGREEING: Final = 3
_AGREEING_PART: Final = 1 / 3
_AGREEING_SHARE: Final = 0.9
#: What is left to the disk between two videos: they are read while somebody may be watching one.
_REST_SECONDS: Final = 0.05

_FILES: Final = """
SELECT d.mount_path, p.rel_path, f.filename, f.size_bytes,
       (SELECT MAX(s.duration_ms) FROM media_stream s WHERE s.file_id = f.id),
       (SELECT COUNT(DISTINCT s.duration_ms) FROM media_stream s WHERE s.file_id = f.id),
       r.item_id, e.season_id
  FROM media_file f
  JOIN path p ON p.id = f.path_id
  JOIN disk d ON d.id = p.disk_id
  LEFT JOIN media_release r ON r.id = f.release_id
  LEFT JOIN episode e ON e.id = r.episode_id
 WHERE f.deleted_at IS NULL AND d.mount_path IS NOT NULL
 ORDER BY d.mount_path, p.rel_path, f.filename
"""


class Fault(StrEnum):
    """What is wrong with a video of the library."""

    EMPTY_PART = "empty_part"
    CUT = "cut"
    BROKEN = "broken"
    NO_VIDEO = "no_video"
    SHORT_FILM = "short_film"


@dataclass(frozen=True)
class NotWhole:
    """What a reading of the library found.

    Attributes:
        faults: The videos that are not whole, each once, with what is wrong with it, in the order of the library.
        unread: How many of the videos to read could not be.
    """

    faults: dict[Path, Fault] = field(default_factory=dict)
    unread: int = 0


@dataclass(frozen=True)
class _Held:
    """A video as the index holds it.

    Attributes:
        path: The file.
        size: Its bytes.
        minutes: Its length, ``None`` when not known.
        measured: That length was measured by going through a Matroska, not read from its header.
        film: Its film, ``None`` for any other video.
        season: Its season, ``None`` for any other video.
    """

    path: Path
    size: int
    minutes: float | None
    measured: bool
    film: int | None
    season: int | None


def videos_not_whole(conn: sqlite3.Connection, *, every: bool = False) -> NotWhole:
    """Find them on the disks that are there; nothing is done to them.

    Args:
        conn: The library's database.
        every: Read every video, which takes hours, and not only those the index points at.

    Returns:
        Them.
    """
    held = _held(conn)
    pointed = _light_episodes(held)
    alone = _alone_in_length(held)
    films = _short_films(held)
    faults: dict[Path, Fault] = {}
    unread = 0
    for one in held:
        if not (every or one.path in alone or one.path in pointed or one.path in films):
            continue
        if not one.path.exists():  # its disk is away, or the index late: other checks say it
            continue
        with each_length_read_once():
            stopped = one.measured and _stopped(one)
            if not (every or stopped or one.path in pointed or one.path in films):
                continue
            damage = damage_of(one.path, thorough=stopped)
        if damage is Damage.UNREAD:
            unread += 1
        elif damage is not None:
            faults[one.path] = Fault(damage.value)
        elif one.path in films:
            faults[one.path] = Fault.SHORT_FILM
        if every:
            time.sleep(_REST_SECONDS)
    return NotWhole(faults, unread)


def _held(conn: sqlite3.Connection) -> list[_Held]:
    """List the works' videos, without the trailers, samples and bonuses kept as such.

    Args:
        conn: The library's database.

    Returns:
        Them, in the order of the disks.
    """
    held = []
    for mount, below, name, size, length, lengths, film, season in conn.execute(_FILES):
        folder = Path(mount) / below
        video = folder / name
        if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
            continue
        medium = folder if film is not None else folder.parent
        if is_trailer_path(medium, video) or is_sample_path(medium, video) or is_extras_path(medium.parent, video):
            continue
        # A header gives one length to every track.
        measured = bool(length) and lengths > 1 and video.suffix.lower() == ".mkv"
        held.append(_Held(video, size, length / 60_000 if length else None, measured, film, season))
    return held


def _stopped(one: _Held) -> bool:
    """Whether the index's reader stopped before the end a video announces.

    Args:
        one: The video, its length measured.

    Returns:
        Whether it did, or the file announces nothing that says otherwise.
    """
    announced = video_minutes(one.path)
    return not announced or (one.minutes or 0) < _STOPPED_SHARE * announced


def _alone_in_length(held: list[_Held]) -> set[Path]:
    """Find the videos whose length was measured, and that few others of their season have.

    Args:
        held: The library's videos.

    Returns:
        Them, a film's always among them.
    """
    seasons: dict[int | None, list[float]] = defaultdict(list)
    for one in held:
        if one.season is not None:
            seasons[one.season].append(one.minutes or 0)
    alone = set()
    for one in held:
        if one.measured and one.minutes:
            near = [other for other in seasons[one.season] if other * _AGREEING_SHARE <= one.minutes]
            near = [other for other in near if one.minutes * _AGREEING_SHARE <= other]
            if len(near) < max(_AGREEING, _AGREEING_PART * len(seasons[one.season])):
                alone.add(one.path)
    return alone


def _light_episodes(held: list[_Held]) -> set[Path]:
    """Find the episodes far lighter than their season's.

    Args:
        held: The library's videos.

    Returns:
        Them.
    """
    seasons: dict[int, list[_Held]] = defaultdict(list)
    for one in held:
        if one.season is not None:
            seasons[one.season].append(one)
    return {
        one.path
        for episodes in seasons.values()
        if len(episodes) >= _SEASON_LEAST
        for one in episodes
        if one.size < _EPISODE_WEIGHT * median(other.size for other in episodes)
    }


def _short_films(held: list[_Held]) -> set[Path]:
    """Find the films whose files, read, are far shorter than their sheet's runtime.

    Args:
        held: The library's videos.

    Returns:
        The longest file of each.
    """
    folders: dict[Path, list[_Held]] = defaultdict(list)
    for one in held:
        if one.film is not None:
            folders[one.path.parent].append(one)
    short = set()
    for folder, files in folders.items():
        runtime = film_runtime(folder)
        if not runtime:
            continue
        together = same_parts([one.path.stem for one in files]) is not None
        known = [one.minutes for one in files if one.minutes]
        light = sum(one.size for one in files) < _FILM_BYTES * runtime
        if not light and (len(known) < len(files) or (sum(known) if together else max(known)) >= _FILM_SHARE * runtime):
            continue
        read = {one.path: video_minutes(one.path) for one in files}
        lengths = {path: minutes for path, minutes in read.items() if minutes is not None}
        if len(lengths) < len(read):
            continue
        if (sum(lengths.values()) if together else max(lengths.values())) < _FILM_SHARE * runtime:
            short.add(max(lengths, key=lambda path: lengths[path]))
    return short

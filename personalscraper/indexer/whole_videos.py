"""The library's videos that are not whole: cut before their end, a part missing inside, or a bonus filed as the film.

What the filing refuses now (:mod:`personalscraper.dispatch._whole`) may be in the library already, and nothing said so:
the file bears the work's name, and often its weight. THE INDEX ONLY POINTS AT A FILE, THE FILE ALONE PROVES: a length
the index holds may be its reader's, stopped at the damage, and a season of sketches has episodes of any length. So an
episode is never said for being short, only for being damaged; a film is, against the runtime of its sheet.
ONE EXCEPTION, what is left of an episode: a file of a few seconds, good to its own end, that Plex shows and nothing
searches again (:data:`~personalscraper.core.video_length.NO_WORK_SECONDS`), a special apart.

Three things point at a file: a Matroska whose tracks have different lengths in the index, which its reader measured
by going through it, when few of its season have that length and the file announces more; an episode far lighter than
its season's; a film whose length, or the weight of one of its files, is far under its runtime. A video with no track
known is read too. A reading of every video needs none of them; it does not go through each from end to end, which would
take two days and not some hours, but only through those of the first kind: a small damage in the middle of another is
not seen.

The first fades: a Matroska read again for its track titles (migration 022) takes the length of its header. After that,
only the weight, and the reading of every video, find an old damage.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import groupby
from pathlib import Path
from statistics import median
from typing import Final

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_extras_path, is_sample_path, is_trailer_path
from personalscraper.core.video_length import NO_WORK_SECONDS, Damage, damage_of, each_length_read_once, video_minutes
from personalscraper.core.whole_work import same_parts
from personalscraper.nfo_utils import film_runtime

__all__ = ["Fault", "Left", "NotWhole", "videos_not_whole"]

#: Under this share of its sheet's runtime a film is no whole film: none of the operator's library is under 0.71.
_FILM_SHARE: Final = 0.6
#: Under this many bytes for a minute of its runtime, a film's own files are read.
_FILM_BYTES: Final = 3_000_000
#: Under this share of its season's median weight an episode is read, in a season of so many files; a film's files too,
#: when one weighs under this share of another.
_EPISODE_WEIGHT: Final = 0.3
_SEASON_LEAST: Final = 3
#: Under this weight an episode's length is read: twenty seconds of video weigh less.
_LEFT_BYTES: Final = 5_000_000
#: A season whose episodes last under so many times those few seconds is one of clips: none of it is a leftover.
_LEFT_TIMES: Final = 6
#: So many of its season's files are read for their length, the heaviest, where the index says none.
_LEFT_READ: Final = 5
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
       EXISTS (SELECT 1 FROM media_stream s WHERE s.file_id = f.id), i.id, e.season_id, d.label, e.id, n.number
  FROM media_file f
  JOIN path p ON p.id = f.path_id
  JOIN disk d ON d.id = p.disk_id
  LEFT JOIN media_release r ON r.id = f.release_id
  LEFT JOIN media_item i ON i.id = r.item_id AND i.kind = 'movie'
  LEFT JOIN episode e ON e.id = r.episode_id
  LEFT JOIN season n ON n.id = e.season_id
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
    OUTLASTED = "outlasted"
    #: A few seconds of an episode: :class:`Left` says of what.
    SECONDS = "seconds"


@dataclass(frozen=True)
class Left:
    """What is left of an episode.

    Attributes:
        seconds: How long it lasts.
        minutes: How long its season's episodes do, ``None`` when nothing says it.
        beside: Another video of the same episode, whole as far as read lightly; ``None`` when there is none.
    """

    seconds: float
    minutes: float | None = None
    beside: Path | None = None


@dataclass(frozen=True)
class NotWhole:
    """What a reading of the library found.

    Attributes:
        faults: The videos that are not whole, each once, with what is wrong with it, in the order of the library.
        unread: How many of the videos to read could not be.
        away: The disks that are not there, by name.
        left: What is known of each :attr:`Fault.SECONDS`.
    """

    faults: dict[Path, Fault] = field(default_factory=dict)
    unread: int = 0
    away: tuple[str, ...] = ()
    left: dict[Path, Left] = field(default_factory=dict)


@dataclass(frozen=True)
class _Held:
    """A video as the index holds it.

    Attributes:
        path: The file.
        size: Its bytes.
        minutes: Its length, ``None`` when not known.
        measured: That length was measured by going through a Matroska, not read from its header.
        tracks: Whether the index holds a track of it.
        film: Its film, ``None`` for any other video.
        season: Its season, ``None`` for any other video.
        disk: The name of its disk.
        mount: Where that disk is.
        episode: Its episode, ``None`` for any other video, and for one of the specials.
    """

    path: Path
    size: int
    minutes: float | None
    measured: bool
    tracks: bool
    film: int | None
    season: int | None
    disk: str
    mount: str
    episode: int | None


def videos_not_whole(conn: sqlite3.Connection, *, every: bool = False) -> NotWhole:
    """Find them; nothing is done to them. No file and no disk that fails stops the reading of the others.

    Args:
        conn: The library's database.
        every: Read every video, which takes hours, and not only those the index points at.

    Returns:
        Them.
    """
    held = _held(conn)
    pointed = _light_episodes(held) | {one.path for one in held if not one.tracks}
    pointed |= {one.path for one in held if one.episode is not None and one.size < _LEFT_BYTES}
    alone = _alone_in_length(held)
    films = _films_to_read(held, every)
    faults: dict[Path, Fault] = {}
    left: dict[Path, Left] = {}
    unread = 0
    for folder, group in groupby(held, key=lambda one: one.path.parent):
        files = list(group)
        with each_length_read_once():
            for one in files:
                asked = every or folder in films or one.path in pointed
                if not asked and one.path not in alone:
                    continue
                there = _is_there(one)
                stopped = bool(there) and one.measured and _stopped(one)
                if there is False or (there and not asked and not stopped):
                    continue
                damage = damage_of(one.path, thorough=stopped) if there else Damage.UNREAD
                if damage is Damage.UNREAD:
                    unread += 1
                elif damage is not None:
                    faults[one.path] = Fault(damage.value)
                elif (remains := _left_of(one, held)) is not None:
                    faults[one.path], left[one.path] = Fault.SECONDS, remains
                if every and there:
                    time.sleep(_REST_SECONDS)
            short = _short_film(files, films[folder]) if folder in films else None
        if short is not None:
            faults.setdefault(short, Fault.SHORT_FILM)
    away = sorted({one.disk for one in held if not os.path.isdir(one.mount)})
    return NotWhole(faults, unread, tuple(away), left)


def _left_of(one: _Held, held: list[_Held]) -> Left | None:
    """Tell whether a video that reads well is but a few seconds of its episode.

    Args:
        one: The video.
        held: The library's videos.

    Returns:
        What is known of it; ``None`` when it is none, a special and a season of clips included.
    """
    if one.episode is None or one.size >= _LEFT_BYTES:
        return None
    seconds = (video_minutes(one.path) or NO_WORK_SECONDS) * 60
    if seconds >= NO_WORK_SECONDS:
        return None
    others = [other for other in held if other.season == one.season and other.path != one.path]
    lengths = [other.minutes for other in others if other.minutes]
    if len(lengths) < _SEASON_LEAST:
        heaviest = sorted(others, key=lambda other: -other.size)[:_LEFT_READ]
        lengths = [length for other in heaviest if (length := video_minutes(other.path))]
    minutes = median(lengths) if lengths else None
    if minutes is not None and minutes * 60 < _LEFT_TIMES * NO_WORK_SECONDS:
        return None
    same = [other for other in others if other.episode == one.episode]
    beside = next((other.path for other in same if _is_whole(other, minutes)), None)
    return Left(seconds, minutes, beside)


def _is_whole(one: _Held, minutes: float | None) -> bool:
    """Whether another video of an episode is a whole one.

    Args:
        one: It.
        minutes: How long the season's episodes last, ``None`` when nothing says it.

    Returns:
        Whether nothing is wrong with it and it lasts at least half of that; ``False`` when it could not be read.
    """
    length = video_minutes(one.path)
    return bool(length) and (length or 0) >= (minutes or 0) / 2 and damage_of(one.path) is None


def _is_there(one: _Held) -> bool | None:
    """Whether a video is where the index says.

    Args:
        one: The video.

    Returns:
        ``False`` when it is gone from a disk that is there, which other checks say; ``None`` when nothing can tell:
        its disk is away, or fails.
    """
    try:
        one.path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False if os.path.isdir(one.mount) else None
    except OSError:
        return None
    return True


def _held(conn: sqlite3.Connection) -> list[_Held]:
    """List the works' videos, without the trailers, samples and bonuses kept as such.

    Args:
        conn: The library's database.

    Returns:
        Them, in the order of the disks.
    """
    held = []
    for mount, below, name, size, length, lengths, tracks, film, season, disk, episode, number in conn.execute(_FILES):
        folder = Path(mount) / below
        video = folder / name
        if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
            continue
        medium = folder if film is not None else folder.parent
        if is_trailer_path(medium, video) or is_sample_path(medium, video) or is_extras_path(medium.parent, video):
            continue
        # A header gives one length to every track.
        measured = bool(length) and lengths > 1 and video.suffix.lower() == ".mkv"
        minutes = length / 60_000 if length else None
        held.append(
            _Held(video, size, minutes, measured, bool(tracks), film, season, disk, mount, episode if number else None)
        )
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


def _films_to_read(held: list[_Held], every: bool) -> dict[Path, float]:
    """Find the films whose length, or the weight of one of their files, is far under the runtime of their sheet.

    Args:
        held: The library's videos.
        every: Take every film.

    Returns:
        Their folders, each with that runtime, 0 when the sheet says none.
    """
    folders: dict[Path, list[_Held]] = defaultdict(list)
    for one in held:
        if one.film is not None:
            folders[one.path.parent].append(one)
    found = {}
    for folder, files in folders.items():
        runtime = film_runtime(folder) or 0.0
        sizes = [one.size for one in files]
        known = [one.minutes for one in files if one.minutes]
        parts = _in_parts(files)
        light = min(sizes) < _FILM_BYTES * runtime / (len(files) if parts else 1)
        uneven = min(sizes) < _EPISODE_WEIGHT * max(sizes)
        short = len(known) == len(files) and (sum(known) if parts else max(known)) < _FILM_SHARE * runtime
        if every or light or uneven or short:
            found[folder] = runtime
    return found


def _in_parts(files: list[_Held]) -> bool:
    """Whether the files of a film are the parts of one work.

    Args:
        files: They.

    Returns:
        Whether they are.
    """
    return same_parts([one.path.stem for one in files]) is not None


def _short_film(files: list[_Held], runtime: float) -> Path | None:
    """Tell whether a film's files, read, are far shorter than its runtime.

    Args:
        files: They.
        runtime: That of its sheet, 0 when it says none.

    Returns:
        The longest, when they are; ``None`` too when the length of one could not be read, which is counted as unread.
    """
    lengths = {one.path: video_minutes(one.path) for one in files}
    read = {path: minutes for path, minutes in lengths.items() if minutes is not None}
    if not runtime or len(read) < len(lengths):
        return None
    length = sum(read.values()) if _in_parts(files) else max(read.values())
    return max(read, key=lambda path: read[path]) if length < _FILM_SHARE * runtime else None

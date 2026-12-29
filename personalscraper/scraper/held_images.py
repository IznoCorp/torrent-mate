"""The images a medium's folder holds, found by what they show and not by the one name the application writes.

A person, Plex or another tool names an episode's image, a season's poster or a film's in its own way, and an episode's
name follows its title: two files show the same episode when their numbers say so. Several may stand side by side, an
image of the video beside a real one: the best counts.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from personalscraper.core.artwork_naming import IMAGE_SUFFIXES, artwork_names
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.naming_patterns import SEASON_DIR_RE, season_number_from_dir
from personalscraper.reports.reasons import MissingPart
from personalscraper.scraper.episode_manager import episode_name_span

__all__ = [
    "best_of",
    "episode_file",
    "episode_images",
    "held_state",
    "images_showing",
    "season_folders",
    "season_of_poster",
    "season_posters",
]

_SEASON_POSTER_RE: Final = re.compile(r"^season[ ]?0*(\d+)(?:-poster)?\.(?:jpe?g|png)$", re.IGNORECASE)
_THUMB: Final = "-thumb"
#: Which image counts when several stand side by side.
_BEST_FIRST: Final = (ImageState.REAL, ImageState.UNREAD, ImageState.STAND_IN, ImageState.BROKEN)


def best_of(images: Iterable[Path], *, decode: bool = False) -> tuple[Path | None, ImageState]:
    """Choose the best of several images of the same thing.

    Args:
        images: Them.
        decode: Whether each is decoded, for a decision to replace.

    Returns:
        The first real one, else the first nothing could judge, else one of the video, else a broken one, with its
        state; ``None`` and ``ABSENT`` when there is none.
    """
    states: dict[ImageState, Path] = {}
    for image in images:
        states.setdefault(image_state(image, decode=decode), image)
        if ImageState.REAL in states:
            break
    return next(((states[state], state) for state in _BEST_FIRST if state in states), (None, ImageState.ABSENT))


def season_folders(folder: Path, season: int) -> list[Path]:
    """List the folders of a season.

    Args:
        folder: The show's folder.
        season: The season.

    Returns:
        Them.

    Raises:
        OSError: The show's folder could not be listed.
    """
    return [
        one
        for one in sorted(folder.iterdir())
        if SEASON_DIR_RE.match(one.name) and season_number_from_dir(one.name) == season and one.is_dir()
    ]


def season_posters(folder: Path, season: int) -> list[Path]:
    """List a season's posters, beside its show's or in its own folder.

    Args:
        folder: The show's folder.
        season: The season.

    Returns:
        Them.

    Raises:
        OSError: A folder could not be listed.
    """
    return [
        one
        for place in (folder, *season_folders(folder, season))
        for one in sorted(place.iterdir())
        if (named := _SEASON_POSTER_RE.match(one.name)) and int(named[1]) == season
    ]


def season_of_poster(name: str) -> int | None:
    """The season an image's name says it is the poster of.

    Args:
        name: The file's name.

    Returns:
        It; ``None`` when it says none.
    """
    named = _SEASON_POSTER_RE.match(name)
    return int(named[1]) if named else None


def episode_file(folder: Path, season: int, episode: int) -> Path | None:
    """Find an episode's file in its season's folder.

    Args:
        folder: The show's folder.
        season: The season.
        episode: The episode.

    Returns:
        It; ``None`` when no file of the season names it.

    Raises:
        OSError: A folder could not be listed.
    """
    for place in season_folders(folder, season):
        for video in sorted(place.iterdir()):
            if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS or is_trailer_filename(video.name):
                continue
            span = episode_name_span(video.name)
            if span is not None and span[0] == season and span[1] <= episode <= span[2]:
                return video
    return None


def episode_images(place: Path, span: tuple[int, int, int]) -> list[Path]:
    """List the images of an episode's file, whatever title their names bear.

    Args:
        place: The season's folder.
        span: What the file covers (:func:`~personalscraper.scraper.episode_manager.episode_name_span`).

    Returns:
        Them.

    Raises:
        OSError: The folder could not be listed.
    """
    entries = sorted(place.iterdir())
    videos = {one.stem for one in entries if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS}
    return [
        one
        for one in entries
        if one.suffix.lower() in IMAGE_SUFFIXES
        and (one.stem.endswith(_THUMB) or one.stem in videos)
        and episode_name_span(one.name) == span
    ]


def images_showing(
    folder: Path, part: MissingPart, season: int | None = None, episode: int | None = None
) -> list[Path] | None:
    """List the images a folder holds of one thing, or the sheet of an episode.

    Args:
        folder: The medium's folder.
        part: Which.
        season: Its season, if any.
        episode: Its episode, if any.

    Returns:
        Them; ``None`` when the folder does not hold what they would show: that season, that episode.

    Raises:
        OSError: A folder could not be listed.
    """
    if part in (MissingPart.POSTER, MissingPart.LANDSCAPE):
        return [folder / name for name in artwork_names([one.name for one in folder.iterdir()], part.value)]
    if season is None:
        return None
    if part is MissingPart.SEASON_POSTER:
        return season_posters(folder, season) if season_folders(folder, season) else None
    video = episode_file(folder, season, episode) if episode is not None else None
    if video is None:
        return None
    if part is MissingPart.EPISODE_NFO:
        return [sheet] if (sheet := video.with_suffix(".nfo")).is_file() else []
    span = episode_name_span(video.name)
    return episode_images(video.parent, span) if span is not None else []


def held_state(
    folder: Path, part: MissingPart, season: int | None = None, episode: int | None = None, *, decode: bool = False
) -> ImageState | None:
    """Judge what a folder holds of one part of a medium.

    Args:
        folder: The medium's folder.
        part: Which.
        season: Its season, if any.
        episode: Its episode, if any.
        decode: Whether each image is decoded.

    Returns:
        The state of the best one, a sheet being ``REAL`` or ``ABSENT``; ``None`` when the folder does not hold what it
        would be of.

    Raises:
        OSError: A folder could not be listed.
    """
    found = images_showing(folder, part, season, episode)
    if found is None:
        return None
    if part is MissingPart.EPISODE_NFO:
        return ImageState.REAL if found else ImageState.ABSENT
    return best_of(found, decode=decode)[1]

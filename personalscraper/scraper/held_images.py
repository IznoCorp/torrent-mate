"""The images a medium's folder holds, found by what they show and not by the one name the application writes.

A person, Plex or another tool names an episode's image, a season's poster or a film's in its own way, and an episode's
name follows its title: two files show the same episode when their numbers say so. Several may stand side by side, an
image of the video beside a real one: the best counts.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Final

from personalscraper.core.artwork_naming import IMAGE_SUFFIXES, artwork_names, background_names, season_of_poster
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.core.path_forms import fold_text
from personalscraper.naming_patterns import SEASON_DIR_RE, season_number_from_dir
from personalscraper.reports.reasons import MissingPart
from personalscraper.scraper.episode_manager import episode_name_span

__all__ = [
    "best_of",
    "episode_file",
    "episode_images",
    "episode_sheets",
    "held_state",
    "images_showing",
    "images_of_season",
    "season_folders",
    "season_posters",
    "without_part",
]

_THUMB: Final = "-thumb"
#: The part of an episode cut in several files, at the end of a file's name.
_PART: Final = re.compile(r"[\s._-]+(?:part|pt|cd)\s?\d{1,2}$", re.IGNORECASE)
#: Which image counts when several stand side by side.
_BEST_FIRST: Final = (ImageState.REAL, ImageState.UNREAD, ImageState.STAND_IN, ImageState.BROKEN)


def best_of(
    images: Iterable[Path], *, decode: bool = False, judge: Callable[[Path], ImageState] | None = None
) -> tuple[Path | None, ImageState]:
    """Choose the best of several images of the same thing.

    Args:
        images: Them.
        decode: Whether each is decoded, for a decision to replace.
        judge: Judges each in place of its content read here: a reader that remembers what it judged.

    Returns:
        The first real one, else the first nothing could judge, else one of the video, else a broken one, with its
        state; ``None`` and ``ABSENT`` when there is none.
    """
    states: dict[ImageState, Path] = {}
    for image in images:
        states.setdefault(judge(image) if judge else image_state(image, decode=decode), image)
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
        if season_of_poster(one.name) == season
    ]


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


def images_of_season(entries: Iterable[Path]) -> dict[tuple[int, int, int], list[Path]]:
    """Group the images of a season's episodes by what their file covers, whatever title their names bear.

    Args:
        entries: What the season's folder holds.

    Returns:
        Them, by season, first and last episode
        (:func:`~personalscraper.scraper.episode_manager.episode_name_span`).
    """
    listed = sorted(entries)
    videos = {fold_text(one.stem) for one in listed if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS}
    found: dict[tuple[int, int, int], list[Path]] = {}
    for one in listed:
        if one.suffix.lower() not in IMAGE_SUFFIXES or not (
            one.stem.lower().endswith(_THUMB) or fold_text(one.stem) in videos
        ):
            continue
        span = episode_name_span(one.name)
        if span is not None:
            found.setdefault(span, []).append(one)
    return found


def without_part(stem: str) -> str:
    """Take off a file's name the part of an episode cut in several files.

    Args:
        stem: The name, without its extension.

    Returns:
        The rest: the name whole when it says no part.
    """
    return _PART.sub("", stem)


def _episode_named(stem: str) -> str:
    """What the files of one episode share of their names.

    Args:
        stem: A file's name, without its extension.

    Returns:
        It in one spelling, without the part of an episode cut in several files.
    """
    return without_part(fold_text(stem))


def episode_sheets(entries: Iterable[Path], video: str) -> list[Path]:
    """List the sheets of an episode's file: under its name, whatever its case or its accents' form.

    An episode cut in several files is one episode: the sheet of one part, or of the whole, is each one's.

    Args:
        entries: What the season's folder holds.
        video: The episode's file name.

    Returns:
        Them.
    """
    named = _episode_named(Path(video).stem)
    return [one for one in sorted(entries) if one.suffix.lower() == ".nfo" and _episode_named(one.stem) == named]


def episode_images(place: Path, span: tuple[int, int, int]) -> list[Path]:
    """List the images of an episode's file (:func:`images_of_season`).

    Args:
        place: The season's folder.
        span: What the file covers.

    Returns:
        Them.

    Raises:
        OSError: The folder could not be listed.
    """
    return images_of_season(place.iterdir()).get(span, [])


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
    if part is MissingPart.POSTER:
        return [folder / name for name in artwork_names([one.name for one in folder.iterdir()], part.value)]
    if part is MissingPart.LANDSCAPE:
        return [folder / name for name in background_names(one.name for one in folder.iterdir())]
    if season is None:
        return None
    if part is MissingPart.SEASON_POSTER:
        return season_posters(folder, season) if season_folders(folder, season) else None
    video = episode_file(folder, season, episode) if episode is not None else None
    if video is None:
        return None
    if part is MissingPart.EPISODE_NFO:
        return [one for one in episode_sheets(video.parent.iterdir(), video.name) if one.is_file()]
    span = episode_name_span(video.name)
    return episode_images(video.parent, span) if span is not None else []


def held_state(
    folder: Path,
    part: MissingPart,
    season: int | None = None,
    episode: int | None = None,
    *,
    decode: bool = False,
    judge: Callable[[Path], ImageState] | None = None,
) -> ImageState | None:
    """Judge what a folder holds of one part of a medium.

    Args:
        folder: The medium's folder.
        part: Which.
        season: Its season, if any.
        episode: Its episode, if any.
        decode: Whether each image is decoded.
        judge: Judges each, as :func:`best_of` takes it.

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
    return best_of(found, decode=decode, judge=judge)[1]

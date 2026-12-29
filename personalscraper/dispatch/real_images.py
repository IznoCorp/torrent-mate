"""A real image of the library is never lost to one the application took from a video.

A scrape that found no poster at any provider leaves one taken from the video in the staged folder. The library may
hold a real one for the same medium, from another day or put there by a person: it stays, or follows the new copy.
Whatever it is named: every name Plex reads counts, and an episode's image is known by its episode's number.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from personalscraper.core.artwork_naming import artwork_names
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.io_utils import atomic_write_bytes
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, season_number_from_dir

__all__ = ["carry_real_images", "drop_needless_stand_ins"]

log = get_logger("dispatcher.images")

#: The images a scrape puts at the root of a medium's folder, by their kind in its inventory.
_KINDS: Final = ("poster", "landscape")


def carry_real_images(parked: Path, dest: Path) -> None:
    """Move the replaced film's real posters and landscapes into its new copy, when that one has no real one.

    An image the new copy holds for real is never written over, and one the application took from the video never
    replaces the library's, judged or not. A library image that could not be judged takes no other image's place. A
    move that fails changes nothing of the replacement, nor of the next image: the old one goes with the old copy, as
    it always did.

    Args:
        parked: The replaced copy, parked.
        dest: The new copy, in place.
    """
    for kind in _KINDS:
        try:
            if parked.is_dir():
                _carry(kind, parked, dest)
        except OSError as exc:
            log.warning("replace_image_not_carried", kind=kind, dest=str(dest), error=str(exc), exc_info=True)


def _carry(kind: str, parked: Path, dest: Path) -> None:
    """Move the replaced film's images of one kind.

    Args:
        kind: The kind.
        parked: The replaced copy.
        dest: The new copy.

    Raises:
        OSError: A folder could not be listed, or a file not moved.
    """
    there = {name: image_state(dest / name, decode=True) for name in _named(dest, kind)}
    if not all(state.replaceable for state in there.values()):
        return
    held = {name: image_state(parked / name, decode=True) for name in _named(parked, kind)}
    real = [name for name, state in held.items() if state is ImageState.REAL]
    kept = real or [name for name, state in held.items() if state is ImageState.UNREAD]
    if not kept:
        return
    # A bare name (``poster.jpg``) is a person's or another tool's: theirs is the one shown.
    kept.sort(key=lambda name: "-" in name)
    given_up = [name for name, state in there.items() if real or state is ImageState.STAND_IN]
    # The new copy's own name is kept when it has one: it goes by the title the folder now bears.
    place = next((name for name in given_up if Path(name).suffix == Path(kept[0]).suffix), kept[0])
    if place in given_up or not (dest / place).exists():
        os.replace(parked / kept[0], dest / place)
        log.info("replace_image_carried", image=str(dest / place), judged=bool(real))
        for name in given_up:
            if name != place:
                (dest / name).unlink()
    for name in kept[1:]:
        if not (dest / name).exists():
            os.replace(parked / name, dest / name)


def _named(folder: Path, kind: str) -> list[str]:
    """List a folder's images of one kind, under every name one is read by.

    Args:
        folder: The folder.
        kind: The kind.

    Returns:
        Their names.

    Raises:
        OSError: The folder could not be listed.
    """
    return artwork_names([one.name for one in folder.iterdir() if one.is_file()], kind)


def drop_needless_stand_ins(source: Path, dest: Path) -> None:
    """Remove from a staged show the images taken from its video that its library folder holds for real.

    Only a file carrying the application's own mark is touched, and only in the staging: the merge that follows would
    have written it over the library's. An episode's gives its place to the library's image instead: the merge moves
    the former episode away with all it goes with, whenever its file bears another name.

    Args:
        source: The staged show.
        dest: Its library folder.

    Raises:
        OSError: A folder could not be read, or a file not removed.
    """
    from personalscraper.scraper.held_images import best_of  # noqa: PLC0415 — the scraper imports the dispatch

    if not dest.is_dir():
        return
    for image in sorted(source.rglob("*.jpg")):
        if image.is_symlink() or image_state(image) is not ImageState.STAND_IN:
            continue
        real, state = best_of(_shown_alike(image, source, dest), decode=True)
        if real is None or state not in (ImageState.REAL, ImageState.UNREAD):
            continue
        if SEASON_DIR_RE.match(image.parent.name):
            place = image.with_suffix(real.suffix)
            try:
                content = real.read_bytes()
            except OSError as exc:
                # What cannot be read cannot be kept: the episode is filed all the same.
                log.warning("merge_image_not_kept", image=str(real), error=str(exc))
                continue
            atomic_write_bytes(place, content)
            if place == image:
                log.info("merge_real_image_kept", image=place.name, kept=str(real))
                continue
        image.unlink()
        log.info("merge_stand_in_dropped", image=image.name, kept=str(real))


def _shown_alike(image: Path, source: Path, dest: Path) -> list[Path]:
    """List the library's images of what a staged one shows.

    Args:
        image: The staged image.
        source: The staged show.
        dest: Its library folder.

    Returns:
        Them.

    Raises:
        OSError: A folder could not be listed.
    """
    from personalscraper.scraper.episode_manager import episode_name_span  # noqa: PLC0415
    from personalscraper.scraper.held_images import (  # noqa: PLC0415
        episode_images,
        season_folders,
        season_of_poster,
        season_posters,
    )

    if image.parent == source:
        season = season_of_poster(image.name)
        if season is not None:
            return season_posters(dest, season)
        kind = next((kind for kind in _KINDS if image.name in artwork_names([image.name], kind)), None)
        return [dest / name for name in _named(dest, kind)] if kind is not None else []
    season = season_number_from_dir(image.parent.name) if SEASON_DIR_RE.match(image.parent.name) else None
    span = episode_name_span(image.name)
    if season is None or span is None:
        return []
    return [one for place in season_folders(dest, season) for one in episode_images(place, span)]

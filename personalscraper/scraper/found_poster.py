"""A poster under a name Plex finds, when the one held is not: a film's with an accent, a season's named in French.

Plex keeps a file's path composed (NFC) and compares it, byte for byte, with what the disk lists. HFS+ lists every
name decomposed, whatever form was written, so the image « {video}-poster.jpg » of an accented film is never found and
no spelling of it would be. ``poster.jpg`` is compared with no other name: it always is.

NOTHING IS RENAMED NOR REMOVED: the poster is written a second time under the bare name, whole, and the first stays
where it is. A torrent may seed from the film's own folder, and a person may have put that image there.

A season's « Saison01-poster.jpg », as an earlier version named it, is read by nobody but the application: it is
written again as the scraper names it (``season01-poster.jpg``, ``season-specials-poster.jpg``), by the same rule.

A FILM'S COPY IS ALWAYS ``poster.jpg``, whatever the first one's ending, as every image a provider gives is: it is the
one name a correction moves out of the folder, and a reader judges an image by its content.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Final

from personalscraper.core.artwork_naming import posters_plex_misses, season_posters_plex_misses
from personalscraper.core.image_file import ImageState, place_image
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS, SEASON_DIR_RE, season_number_from_dir
from personalscraper.nfo_utils import parse_title_year
from personalscraper.scraper.held_images import best_of

__all__ = ["give_found_poster", "give_found_season_posters", "misses_poster"]

log = get_logger("scraper.found_poster")

#: What is worth being shown: an image of the video too, until a real one replaces it.
_SHOWN: Final = (ImageState.REAL, ImageState.STAND_IN)


def give_found_poster(
    folder: Path, *, holding: Callable[[], AbstractContextManager[None]] = nullcontext
) -> Path | None:
    """Write a film's poster again as ``poster.jpg``, when every one it holds has an accent in its name.

    What the application wrote stays known as its own: it is remembered by its content
    (:class:`~personalscraper.written_files.WrittenFiles`).

    Args:
        folder: The film's folder.
        holding: Takes the folder for the write.

    Returns:
        The poster written; ``None`` when Plex finds one already, or there is none that can be shown.

    Raises:
        FolderBusy: ``holding`` could not take the folder: nothing was written.
        PlaceKept: A ``poster.jpg`` came meanwhile: it stays.
        OSError: The folder could not be read, or the disk refused the image: nothing changed.
    """
    if not _missed(folder):
        return None
    with holding():
        # Read again: another work may have had the folder until now.
        return _written_again(_missed(folder), folder / PATTERNS.accented_movie_poster)


def give_found_season_posters(
    show: Path, *, holding: Callable[[], AbstractContextManager[None]] = nullcontext
) -> list[Path]:
    """Write a show's season posters again under the names Plex reads, those of the seasons that hold none it reads.

    Args:
        show: The show's folder.
        holding: Takes the folder for the writes.

    Returns:
        The posters written; empty when Plex reads one for every season that has any.

    Raises:
        FolderBusy: ``holding`` could not take the folder: nothing was written.
        PlaceKept: An image came meanwhile: it stays.
        OSError: The folder could not be read, or the disk refused an image: those written before it stay.
    """
    if not _missed_seasons(show):
        return []
    with holding():
        # Read again: another work may have had the folder until now.
        again = [
            _written_again(posters, show / PATTERNS.format("season_poster", Season=season))
            for season, posters in _missed_seasons(show).items()
        ]
    return [one for one in again if one is not None]


def _written_again(posters: list[Path], found: Path) -> Path | None:
    """Write the best of some posters under a name Plex finds, whole, over nothing.

    Args:
        posters: Them.
        found: Its place.

    Returns:
        ``found``; ``None`` when none can be shown.

    Raises:
        PlaceKept: An image came there meanwhile: it stays.
        OSError: The disk refused it.
    """
    poster, state = best_of(posters)
    if poster is None or state not in _SHOWN:
        return None
    place_image(found, poster.read_bytes(), only_free=True)
    log.info("poster_named_for_plex", folder=found.parent.name, poster=found.name)
    return found


def _missed_seasons(show: Path) -> dict[int, list[Path]]:
    """List the season posters Plex does not read, of the seasons that hold none it reads.

    Args:
        show: The show's folder.

    Returns:
        Them, by season; a season the show has no folder of is not one.

    Raises:
        OSError: A folder could not be listed.
    """
    held = list(show.iterdir())
    missed: dict[int, list[Path]] = {}
    for folder in sorted(one for one in held if SEASON_DIR_RE.match(one.name) and one.is_dir()):
        season = season_number_from_dir(folder.name)
        if season is None or season in missed:
            continue
        files = sorted([*held, *folder.iterdir()])
        names = season_posters_plex_misses([one.name for one in files], season)
        if posters := [one for one in files if one.name in names and one.is_file()]:
            missed[season] = posters
    return missed


def misses_poster(folder: Path) -> bool:
    """Whether a film holds posters, and Plex finds none of them.

    Args:
        folder: The film's folder.

    Returns:
        It.

    Raises:
        OSError: The folder could not be listed.
    """
    return bool(_missed(folder))


def _missed(folder: Path) -> list[Path]:
    """List a film's posters when Plex finds none of them.

    Args:
        folder: The film's folder.

    Returns:
        Them.

    Raises:
        OSError: The folder could not be listed.
    """
    names = [one.name for one in folder.iterdir() if one.is_file()]
    return [folder / name for name in posters_plex_misses(names, (folder.name, parse_title_year(folder.name)[0]))]

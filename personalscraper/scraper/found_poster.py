"""A film's poster under a name Plex finds, when the one it holds has an accent.

Plex keeps a file's path composed (NFC) and compares it, byte for byte, with what the disk lists. HFS+ lists every
name decomposed, whatever form was written, so the image « {video}-poster.jpg » of an accented film is never found and
no spelling of it would be. ``poster.jpg`` is compared with no other name: it always is.

NOTHING IS RENAMED NOR REMOVED: the poster is written a second time under the bare name, whole, and the first stays
where it is. A torrent may seed from the film's own folder, and a person may have put that image there.

THE COPY IS ALWAYS ``poster.jpg``, whatever the first one's ending, as every image a provider gives is: it is the one
name a correction moves out of the folder, and a reader judges an image by its content.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Final

from personalscraper.core.artwork_naming import posters_plex_misses
from personalscraper.core.image_file import ImageState, place_image
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS
from personalscraper.nfo_utils import parse_title_year
from personalscraper.scraper.held_images import best_of

__all__ = ["give_found_poster", "misses_poster"]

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
        poster, state = best_of(_missed(folder))
        if poster is None or state not in _SHOWN:
            return None
        found = folder / PATTERNS.accented_movie_poster
        place_image(found, poster.read_bytes(), only_free=True)
    log.info("poster_named_for_plex", folder=folder.name, poster=found.name)
    return found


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

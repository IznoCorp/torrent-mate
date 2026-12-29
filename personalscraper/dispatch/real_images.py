"""A real image of the library is never lost to one the application took from a video.

A scrape that found no poster at any provider leaves one taken from the video in the staged folder. The library may
hold a real one for the same medium, from another day or put there by a person: it stays, or follows the new copy.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from personalscraper.core.artwork_naming import artwork_inventory
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.logger import get_logger

__all__ = ["carry_real_images", "drop_needless_stand_ins"]

log = get_logger("dispatcher.images")

#: The images a scrape puts at the root of a medium's folder, by their name in its inventory.
_KINDS: Final = ("poster", "landscape")


def carry_real_images(parked: Path, dest: Path) -> None:
    """Move the replaced film's real poster and landscape into its new copy, when that one has no real one.

    An image the new copy holds for real is never written over, and one the application took from the video never
    replaces the library's, judged or not. A library image that could not be judged takes no other image's place. A
    move that fails changes nothing of the replacement: the old image goes with the old copy, as it always did.

    Args:
        parked: The replaced copy, parked.
        dest: The new copy, in place.
    """
    try:
        if not parked.is_dir():
            return
        held, filed = artwork_inventory(parked), artwork_inventory(dest)
        for kind in _KINDS:
            old, new = held[kind], filed[kind]
            if old is None:
                continue
            there = ImageState.ABSENT if new is None else image_state(dest / new, decode=True)
            state = image_state(parked / old, decode=True)
            if not there.replaceable or state not in (ImageState.REAL, ImageState.UNREAD):
                continue
            if state is ImageState.UNREAD and there is ImageState.BROKEN:
                # Nothing says it is a real one: it takes no other's place, save that of an image of the video.
                if not (dest / old).exists():
                    os.replace(parked / old, dest / old)
                    log.warning("replace_image_carried_unjudged", image=str(dest / old))
                continue
            # The new copy's own name is kept when it has one: it goes by the title the folder now bears.
            named = new is not None and Path(new).suffix == Path(old).suffix
            place = dest / new if named and new is not None else dest / old
            os.replace(parked / old, place)
            if new is not None and place != dest / new:
                (dest / new).unlink()
            log.info("replace_image_carried", image=str(place))
    except OSError as exc:
        log.warning("replace_image_not_carried", dest=str(dest), error=str(exc), exc_info=True)


def drop_needless_stand_ins(source: Path, dest: Path) -> None:
    """Remove from a staged show the images taken from its video that its library folder holds for real.

    Only a file carrying the application's own mark is removed, and only from the staging: the merge that follows
    would have written it over the library's.

    Args:
        source: The staged show.
        dest: Its library folder.

    Raises:
        OSError: A folder could not be read, or a file not removed.
    """
    held, staged = artwork_inventory(dest), artwork_inventory(source)
    otherwise = {staged[kind]: held[kind] for kind in _KINDS if staged[kind] is not None}
    for image in sorted(source.rglob("*.jpg")):
        below = image.relative_to(source)
        real = dest / (otherwise.get(str(below)) or below)
        # The library's side first: most staged images have no counterpart, and are not read at all.
        if image.is_symlink() or not real.is_file() or image_state(image) is not ImageState.STAND_IN:
            continue
        if image_state(real, decode=True) in (ImageState.REAL, ImageState.UNREAD):
            image.unlink()
            log.info("merge_stand_in_dropped", image=str(below), kept=str(real))

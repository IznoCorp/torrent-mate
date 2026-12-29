"""What a filed medium's folder still lacks: read on the disk, so that a repair clears it by itself.

The rule is :mod:`personalscraper.scraper.lacks`'s.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from personalscraper.app.library.listing import resolve_media_folder
from personalscraper.core.image_file import ImageState
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import MissingPart, StepReason
from personalscraper.scraper.held_images import held_state
from personalscraper.scraper.lacks import CODES, lacks_of_folder

__all__ = ["folder_lacks", "still_lacking"]

log = get_logger("app.library.lacks")

_NUMBERS = ("season", "episode")


def folder_lacks(
    mounted: Sequence[tuple[str, str]],
    kind: Literal["movie", "show"],
    judge: Callable[[Path], ImageState] | None = None,
) -> tuple[StepReason, ...] | None:
    """Say what the first folder of a medium that can be read lacks.

    Args:
        mounted: The medium's media folders, ``(mount path, folder)``, on mounted disks.
        kind: ``"movie"`` or ``"show"``.
        judge: Judges an image; ``None`` reads each by its structure.

    Returns:
        One reason for each image or episode sheet that is not there, or that nothing could judge; empty when all is;
        ``None`` when no folder could be read: nothing is then known of what it lacks.
    """
    for mount_path, folder in mounted:
        resolved = resolve_media_folder(mount_path, folder)
        if resolved is None:
            continue
        try:
            return lacks_of_folder(resolved[1], show=kind == "show", judge=judge)
        except OSError as exc:
            # A disk gone between the index and the read says nothing: the next folder may.
            log.info("library.lacks_unread", folder=folder, error=type(exc).__name__)
    return None


def still_lacking(said: Sequence[StepReason], folder: Path) -> tuple[StepReason, ...]:
    """Keep of what a scrape said was missing what a folder still lacks, once the medium is filed there.

    The library may hold what the scrape did not find: the filing keeps it.

    Args:
        said: What the scrape said.
        folder: The medium's library folder.

    Returns:
        The reasons that still hold, each saying what is there now; those that name no part are kept as they are, and
        so are all of them when the folder cannot be read.
    """
    kept: list[StepReason] = []
    for one in said:
        season, episode = (value if isinstance(value := one.params.get(key), int) else None for key in _NUMBERS)
        try:
            part = MissingPart(str(one.params.get("part")))
            state = held_state(folder, part, season, episode)
        except ValueError:
            kept.append(one)
            continue
        except OSError as exc:
            log.warning("library.lacks_unread", folder=folder.name, error=type(exc).__name__)
            return tuple(said)
        code = CODES.get(state) if state is not None else None
        if code is not None:
            kept.append(StepReason(one.code if part is MissingPart.EPISODE_NFO else code, one.params))
    return tuple(kept)

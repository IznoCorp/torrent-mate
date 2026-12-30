"""The bonus folders a release brings with a show's episodes, put where Plex reads them: at the show's own root."""

from __future__ import annotations

import os
from pathlib import Path

from personalscraper.core.media_types import EXTRAS_DIR_NAMES
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE
from personalscraper.verify.unplaced import episode_videos

__all__ = ["lift_extras"]

log = get_logger("scraper")


def lift_extras(show_dir: Path) -> None:
    """Move the bonus folders of the releases whose episodes are all placed up to the show's root.

    Left in it, « Dark.S01/Featurettes » entered the library inside its raw release folder, which Plex does not read.
    A release that still holds an episode stays whole. No file is written over: one whose name is taken stays.

    Args:
        show_dir: The staged show, its episodes placed.

    Raises:
        OSError: A folder of the show cannot be listed.
    """
    waiting = {below.parts[0] for below in episode_videos(show_dir)}
    for release in sorted(show_dir.iterdir()):
        own = release.name.lower() in EXTRAS_DIR_NAMES or SEASON_DIR_RE.match(release.name) is not None
        if own or release.is_symlink() or not release.is_dir() or release.name in waiting:
            continue
        for base, folders, _ in os.walk(release):
            for extras in [Path(base) / one for one in folders if one.lower() in EXTRAS_DIR_NAMES]:
                folders.remove(extras.name)
                _lift(extras, show_dir / extras.name)


def _lift(extras: Path, target: Path) -> None:
    """Move what a bonus folder holds into another, then remove the folders it leaves empty.

    Args:
        extras: The folder.
        target: Where.
    """
    for file in sorted(one for one in extras.rglob("*") if one.is_file()):
        to = target / file.relative_to(extras)
        if os.path.lexists(to):
            log.warning("extras_name_taken", file=str(file), taken=str(to))
            continue
        try:
            to.parent.mkdir(parents=True, exist_ok=True)
            file.rename(to)
        except OSError as exc:
            log.warning("extras_not_lifted", file=str(file), error=str(exc))
            continue
        log.info("extras_lifted", file=file.name, to=str(to.parent))
    for folder in sorted((one for one in (extras, *extras.rglob("*")) if one.is_dir()), reverse=True):
        try:
            folder.rmdir()
        except OSError:
            continue  # it holds something still

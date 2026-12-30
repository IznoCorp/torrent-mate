"""The bonuses that lie loose beside a staged film, put in the bonus folder Plex reads."""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from personalscraper.logger import get_logger
from personalscraper.scraper._pieces import subtitles_of

__all__ = ["set_aside"]

log = get_logger("scraper")

#: The bonus folder they are put in; one of :data:`~personalscraper.core.media_types.EXTRAS_DIR_NAMES`.
_BONUS_DIR: Final = "Featurettes"


def set_aside(movie_dir: Path, bonuses: Iterable[Path]) -> None:
    """Put the bonuses that lie beside a staged film into its bonus folder, each with the subtitles that bear its name.

    A bonus that came alone waits in the staging: left there, it held back every later copy of the film, the folder
    holding two videos.

    Args:
        movie_dir: The film's folder.
        bonuses: The files; one that bears a name already taken there stays.
    """
    for bonus in bonuses:
        for file in (*subtitles_of(bonus), bonus):
            _put(file, movie_dir / _BONUS_DIR / file.name)


def _put(file: Path, to: Path) -> None:
    """Move a bonus, never over another file.

    Args:
        file: It.
        to: Where.
    """
    if os.path.lexists(to):
        log.warning("extras_name_taken", file=str(file), taken=str(to))
        return
    try:
        to.parent.mkdir(parents=True, exist_ok=True)
        file.rename(to)
    except OSError as exc:
        log.warning("extras_not_moved", file=str(file), error=str(exc))
        return
    log.info("extras_moved", file=file.name, to=str(to.parent))

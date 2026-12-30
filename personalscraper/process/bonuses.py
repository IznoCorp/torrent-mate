"""Put a release's bonus videos where the library keeps them: ``Featurettes/`` directly under the medium's folder.

A release lies whole in its medium's staged folder. The scrape takes its film or its episodes out; its ``Featurettes/``
stayed in a folder bearing the release's name, which was filed so. Nothing is removed nor written over here.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.media_types import EXTRAS_DIR_NAMES, TV_TRAILER_SUBFOLDER
from personalscraper.indexer.destructive_journal import OP_MOVE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, is_merge_landing
from personalscraper.process._journal import journaled

__all__ = ["bring_bonuses_up"]

log = get_logger("process.bonuses")

#: Trailers have their own folder and their own rules.
_BONUS_FOLDERS: Final = EXTRAS_DIR_NAMES - {TV_TRAILER_SUBFOLDER.casefold()}
_SEASON: Final = re.compile(r"(?<![a-z0-9])s(\d{1,2})(?!\d)", re.IGNORECASE)


def bring_bonuses_up(folder: Path, *, journal: DestructionPort, dry_run: bool = False) -> int:
    """Move the bonus folders of a staged medium's releases directly under it.

    « Dark (2017)/Dark.S01.MULTi-SEiGHT/Featurettes/Making.of.mkv » becomes « Dark (2017)/Featurettes/S01 - Making.of.mkv »:
    without its season, the same name of the next season's release would take its place in the library.

    A file that cannot be moved, or whose place is taken, stays, and the log says it.

    Args:
        folder: The medium's folder, in the staging.
        journal: The destructive journal: each move is recorded before and after it.
        dry_run: If True, move nothing.

    Returns:
        How many files were moved, or would be.
    """
    moved = 0
    for bonuses in _bonus_folders(folder):
        kept = folder / bonuses.name
        season = _SEASON.search("/".join(bonuses.relative_to(folder).parts[:-1]))
        for file in sorted(one for one in bonuses.rglob("*") if one.is_file() and not one.is_symlink()):
            below = file.relative_to(bonuses)
            if season is not None and _SEASON.search(file.name) is None:
                below = below.with_name(f"S{int(season[1]):02d} - {file.name}")
            place = kept / below
            if is_merge_landing(file.relative_to(folder)) or place.exists():
                log.warning("process_bonus_left", path=str(file.relative_to(folder)), folder=folder.name)
                continue
            if not dry_run:
                try:
                    _move(file, place, journal)
                except OSError as exc:
                    log.warning("process_bonus_failed", path=str(file.relative_to(folder)), error=str(exc))
                    continue
            log.info("process_bonus_moved", path=str(place.relative_to(folder)), folder=folder.name, dry_run=dry_run)
            moved += 1
    return moved


def _move(file: Path, place: Path, journal: DestructionPort) -> None:
    """Move one file to a place that is free, between its journal's rows.

    Args:
        file: The file.
        place: Where it goes.
        journal: The destructive journal.

    Raises:
        OSError: It could not be moved, or the journal does not answer: it stays where it was.
    """
    place.parent.mkdir(parents=True, exist_ok=True)
    detail = f"bonus of the release, kept as {place.name}"
    journaled(journal, op=OP_MOVE, path=file, actor="clean", detail=detail, act=lambda: file.rename(place))


def _bonus_folders(folder: Path) -> list[Path]:
    """The bonus folders that lie in a release's folder, the outermost of each.

    Args:
        folder: The medium's folder.

    Returns:
        Them, sorted; none directly under the medium's folder, nor in a season's.
    """
    found: list[Path] = []
    for one in sorted(folder.rglob("*")):
        above = one.relative_to(folder).parts[:-1]
        if (
            above
            and one.name.casefold() in _BONUS_FOLDERS
            and one.is_dir()
            and not one.is_symlink()
            and SEASON_DIR_RE.match(above[-1]) is None
            and not any(part.casefold() in _BONUS_FOLDERS for part in above)
        ):
            found.append(one)
    return found

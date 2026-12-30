"""Put a release's bonus videos where the library keeps them: ``Featurettes/`` directly under the medium's folder.

A release lies whole in its medium's staged folder. The scrape takes its film or its episodes out; its ``Featurettes/``
stayed in a folder bearing the release's name, which was filed so. Nothing is removed nor written over here
(:mod:`personalscraper.bonus_files`).
"""

from __future__ import annotations

import os
from itertools import count
from pathlib import Path

from personalscraper.bonus_files import BonusUnit, bonus_folders, move_together, units_of
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.indexer.destructive_journal import OP_MOVE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE
from personalscraper.process._journal import journaled

__all__ = ["bring_bonuses_up"]

log = get_logger("process.bonuses")


def bring_bonuses_up(folder: Path, *, show: bool, journal: DestructionPort, dry_run: bool = False) -> int:
    """Move the bonus folders of a staged medium's releases directly under it.

    « Dark.S01.MULTi-SEiGHT/Featurettes/Making.of.mkv » becomes « Featurettes/S01 - Making.of.mkv »: without its season,
    nothing would tell it from the next season's. One whose place is taken takes a number.

    What cannot be moved stays, and the log says it: nothing here stops the clean of the next medium.

    Args:
        folder: The medium's folder, in the staging.
        show: Whether the medium is a show: a film's bonuses have no season.
        journal: The destructive journal: each move is recorded before and after it.
        dry_run: If True, move nothing.

    Returns:
        How many files, or folders of a disc, were moved, or would be.
    """
    moved = 0
    try:
        for bonus in bonus_folders(folder):
            above = bonus.relative_to(folder).parts[:-1]
            if not above or (len(above) == 1 and SEASON_DIR_RE.match(above[0]) is not None):
                continue  # the medium's own, or its season's
            for unit in units_of(bonus):
                label = _season_label(unit, above) if show else ""
                moved += _bring_up(unit, folder / bonus.name, label, journal, dry_run)
    except OSError as exc:
        log.warning("process_bonuses_unread", folder=folder.name, error=str(exc))
    return moved


def _bring_up(unit: BonusUnit, kept: Path, label: str, journal: DestructionPort, dry_run: bool) -> int:
    """Move one unit to the first place that is free.

    Args:
        unit: It.
        kept: The medium's own bonus folder.
        label: What its name takes in front.
        journal: The destructive journal.
        dry_run: If True, move nothing.

    Returns:
        How many entries were moved, or would be; 0 when it stays.
    """
    places = (unit.placed(kept, label, number) for number in count(1))
    moves = next(one for one in places if not any(os.path.lexists(place) for _, place in one))

    def move(one: Path, place: Path) -> None:
        """Move one entry between its journal's rows."""
        detail = f"bonus of the release, kept as {place.name}"
        journaled(journal, op=OP_MOVE, path=one, actor="clean", detail=detail, act=lambda: one.rename(place))

    try:
        if not dry_run:
            move_together(moves, move)
    except OSError as exc:
        log.warning("process_bonus_failed", path=str(unit.entries[0]), error=str(exc))
        return 0
    medium = kept.parent
    for _, place in moves:
        log.info("process_bonus_moved", path=str(place.relative_to(medium)), folder=medium.name, dry_run=dry_run)
    return len(moves)


def _season_label(unit: BonusUnit, folders: tuple[str, ...]) -> str:
    """The season a show's bonus is of, as its name takes it in front.

    Args:
        unit: The bonus.
        folders: Those it lies in, below the show's.

    Returns:
        « S01 - »; empty when its own name says a season, or when its folders say none, or several.
    """
    from personalscraper.scraper._subtitle_episodes import seasons_allowed
    from personalscraper.scraper.episode_manager import _file_season

    seasons = seasons_allowed(folders)
    if seasons is None or len(seasons) != 1 or _file_season(unit.stem) is not None:
        return ""
    return f"S{min(seasons):02d} - "

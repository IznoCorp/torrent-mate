"""The bonuses of a staged show met by others of the same name in its library folder: both stay.

An episode is its number, and the last arrival replaces it. A BONUS HAS NO NUMBER: « Bonus/Making.of.mkv » is what each
season's release calls its own, and the merge wrote one season's over the other's.
"""

from __future__ import annotations

import os
from itertools import count
from pathlib import Path

from personalscraper.bonus_files import bonus_folders, differs, move_together, units_of
from personalscraper.logger import get_logger
from personalscraper.verify.unplaced import is_unplaced

__all__ = ["part_bonuses"]

log = get_logger("dispatch.bonuses")


def part_bonuses(source: Path, dest: Path, leave: frozenset[Path]) -> None:
    """Number each staged bonus whose name another one bears in the library, before the show is filed.

    The very same file keeps the name, and is filed over itself.

    Args:
        source: The staged show.
        dest: Its library folder.
        leave: What stays in the staging, by path below *source*.

    Raises:
        OSError: One could not be read, or renamed: it is then under its former name.
    """
    for bonus in bonus_folders(source):
        held = dest / bonus.relative_to(source)
        if not held.is_dir():
            continue
        for unit in units_of(bonus):
            if unit.stem.startswith(".") or any(is_unplaced(one.relative_to(source), leave) for one in unit.entries):
                continue  # what the system writes (« .DS_Store »), or what is not filed
            for number in count(1):
                moves = unit.placed(bonus, number=number)
                if any(
                    (one != place and os.path.lexists(place))
                    or (os.path.lexists(filed := dest / place.relative_to(source)) and differs(one, filed))
                    for one, place in moves
                ):
                    continue
                if number > 1:
                    move_together(moves, Path.rename)
                    log.info("bonus_kept_beside_another", file=str(moves[0][0]), named=moves[0][1].name)
                break

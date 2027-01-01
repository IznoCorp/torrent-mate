"""The bonus files of a medium, moved and named so that none ever takes the place of another.

« Making.of.mkv » is what every release calls its bonus: a name proves nothing here. WHAT IS MOVED OR RENAMED IS A UNIT
(:class:`BonusUnit`): a video with its subtitles, or the whole of a disc, whose « VIDEO_TS.IFO » means nothing under
another name. Whose place is taken takes a number of its own (« Making.of (2).mkv »).

Read by the clean, which brings a release's bonuses up under the medium, and by the filing, which meets those the
library holds.
"""

from __future__ import annotations

import filecmp
import os
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Final

from personalscraper.core.media_types import EXTRAS_DIR_NAMES, TV_TRAILER_SUBFOLDER, VIDEO_EXTENSIONS
from personalscraper.core.path_forms import after_prefix
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import is_merge_landing

__all__ = ["BONUS_FOLDERS", "BonusUnit", "bonus_folders", "differs", "move_together", "units_of"]

log = get_logger("bonus_files")

#: Trailers have their own folder and their own rules.
BONUS_FOLDERS: Final = EXTRAS_DIR_NAMES - {TV_TRAILER_SUBFOLDER.casefold()}
#: What a disc copied as it is holds, in lower case.
_DISC_FOLDERS: Final = frozenset({"video_ts", "bdmv"})
#: The longest name a disk takes, in bytes.
_LONGEST_NAME: Final = 255


@dataclass(frozen=True)
class BonusUnit:
    """What keeps its names and its place together.

    Attributes:
        entries: Its files, or its folder; for a disc copied straight into the bonus folder, all this one holds.
        below: Where it is, below its bonus folder.
        stem: What its entries' names begin with; empty for such a disc, whose entries keep their names.
    """

    entries: tuple[Path, ...]
    below: PurePath
    stem: str

    def placed(self, bonus: Path, label: str = "", number: int = 1) -> list[tuple[Path, Path]]:
        """Say where it goes in a bonus folder.

        Args:
            bonus: The folder.
            label: What its name takes in front (« S01 - »).
            number: Which of its name it is.

        Returns:
            Each entry with its place.
        """
        end = f" ({number})" if number > 1 else ""
        if not self.stem:
            # In a folder of its own, or what is put beside it would be taken for a part of the disc.
            in_place = number == 1 and self.entries[0].parent == bonus
            own = "" if in_place else f"{label.rstrip(' -') or 'Disc'}{end}"
            return [(one, bonus / own / one.name) for one in self.entries]
        tails = [after_prefix(one.name, self.stem) or "" for one in self.entries]
        room = _LONGEST_NAME - _bytes(end) - max(map(_bytes, tails))
        stem = f"{label}{self.stem}"
        while _bytes(stem) > room and stem:
            stem = stem[:-1]
        return [(one, bonus / self.below / f"{stem}{end}{tail}") for one, tail in zip(self.entries, tails, strict=True)]


def _bytes(name: str) -> int:
    """The bytes a name takes on the disk that spells it longest."""
    return len(unicodedata.normalize("NFD", name).encode())


def bonus_folders(folder: Path) -> list[Path]:
    """The bonus folders of a medium, the outermost of each.

    Args:
        folder: The medium's folder.

    Returns:
        Them, sorted.
    """
    return sorted(
        one
        for one in folder.rglob("*")
        if one.name.casefold() in BONUS_FOLDERS
        and one.is_dir()
        and not one.is_symlink()
        and not any(part.casefold() in BONUS_FOLDERS for part in one.relative_to(folder).parts[:-1])
    )


def _is_disc(folder: Path) -> bool:
    """Whether a folder holds a disc's structure directly."""
    return any(
        one.suffix.lower() == ".ifo" or (one.name.lower() in _DISC_FOLDERS and one.is_dir()) for one in folder.iterdir()
    )


def units_of(bonus: Path) -> list[BonusUnit]:
    """Part what a bonus folder holds into what moves together.

    Args:
        bonus: The folder.

    Returns:
        The units, sorted; a link, and what an interrupted merge left, are in none.

    Raises:
        OSError: A folder could not be listed.
    """
    if _is_disc(bonus):
        return [BonusUnit(tuple(sorted(bonus.iterdir())), PurePath(), "")]
    found: list[BonusUnit] = []
    folders = [bonus]
    while folders:
        folder = folders.pop()
        entries = [one for one in sorted(folder.iterdir()) if not one.is_symlink() and not is_merge_landing(one)]
        for one in (one for one in entries if one.is_dir()):
            if _is_disc(one):
                found.append(BonusUnit((one,), folder.relative_to(bonus), one.name))
            else:
                folders.append(one)
        files = [one for one in entries if one.is_file()]
        stems = [one.stem for one in files if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS]
        groups: dict[str, list[Path]] = {}
        for one in files:
            own = [stem for stem in stems if (after_prefix(one.name, stem) or "").startswith((".", "-"))]
            groups.setdefault(max(own, key=len, default=one.stem), []).append(one)
        found.extend(BonusUnit(tuple(files), folder.relative_to(bonus), stem) for stem, files in groups.items())
    return sorted(found, key=lambda unit: unit.entries)


def differs(one: Path, other: Path) -> bool:
    """Whether two files, or two folders, hold anything different.

    Args:
        one: The first.
        other: The second.

    Returns:
        ``True`` too when they are not of one kind.

    Raises:
        OSError: One could not be read.
    """
    if one.is_dir() and other.is_dir():
        held = {below.relative_to(one) for below in one.rglob("*")}
        return held != {below.relative_to(other) for below in other.rglob("*")} or any(
            differs(one / below, other / below) for below in held if not (one / below).is_dir()
        )
    return not (one.is_file() and other.is_file()) or not filecmp.cmp(one, other, shallow=False)


def move_together(moves: list[tuple[Path, Path]], move: Callable[[Path, Path], object]) -> None:
    """Move a unit's entries to places that are free: all of them, or none.

    Args:
        moves: Each entry with its place.
        move: Moves one.

    Raises:
        OSError: One could not be moved; those before it are put back.
    """
    done: list[tuple[Path, Path]] = []
    try:
        for one, place in moves:
            if os.path.lexists(place):
                raise FileExistsError(f"{place} is taken")
            place.parent.mkdir(parents=True, exist_ok=True)
            move(one, place)
            done.append((one, place))
    except OSError:
        for one, place in reversed(done):
            try:
                move(place, one)
            except OSError as again:
                log.error("bonus_not_put_back", file=str(place), former=str(one), error=str(again))
        raise

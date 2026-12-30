"""The episodes and the seasons a subtitle's name and folders say, or that they cannot be told.

A subtitle is moved on a certainty alone: a name that says more than one reading of it holds (« S01E01 & E02 »), a
season its folder contradicts (« Saison 2/E04 » beside a season 1), or two folders that disagree, tell nothing.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from typing import Final

from personalscraper.naming_patterns import SEASON_DIR_RE, season_number_from_dir

__all__ = ["after_episode", "episodes_of_name", "same_episodes", "said_episodes", "seasons_allowed"]

#: An episode said without its season: « E04 », « Ep 4 », « Episode 4 ».
_EPISODE_ALONE: Final = re.compile(
    r"(?<![^\W_])(?:e|ep|[eé]pisode)[ ._-]?(\d{1,4})(?![^\W_])",  # french-ok: a release's own word
    re.IGNORECASE,
)
#: Each run of digits is taken whole, and never given back: a name of two hundred is read as fast as any other.
_SEASON_AND_EPISODE: Final = re.compile(
    r"s\d{1,4}[ ._-]?e\d++(?:(?:-e?|e)\d++)*+(?![^\W_])|(?<!\d)\d{1,2}x\d{1,3}(?!\d)", re.IGNORECASE
)
#: What says that a further episode follows the one read, its number alone: a year after it is none.
_NUMBER: Final = r"(?!(?:19|20)\d\d(?!\d))\d{1,4}(?![^\W_])"
_AND_ANOTHER: Final = re.compile(r"\s*(?:[&+,]|and|et|und)\s*(?:e|ep)?" + _NUMBER, re.IGNORECASE)
_TO_ANOTHER: Final = re.compile(r"\s*[-–~]\s*(?:e|ep)?" + _NUMBER, re.IGNORECASE)
#: A season said in a name, or several (« S01-S03 »); its word alone (« Season Two ») says one that is not read.
_SEASONS: Final = re.compile(
    r"(?<![^\W_])(?:s|(?:saison|season|staffel|temporada|stagione)[ ._-]*)(\d{1,4})"
    r"(?:\s*[-&+]\s*(?:s|saison|season)?\s*(\d{1,2}))?(?![^\W_])",
    re.IGNORECASE,
)
_SEASON_WORD: Final = re.compile(r"(?:saison|season|staffel|temporada|stagione)(?![^\W_])", re.IGNORECASE)

#: An episode: its season, ``None`` when it is not said, and its number.
_Said = frozenset[tuple[int | None, int]]


def episodes_of_name(name: str) -> _Said | None:
    """The episodes a name says.

    Args:
        name: The name, without its extension.

    Returns:
        Them, none when it says none; ``None`` when it says more than can be read.
    """
    from personalscraper.dispatch import covered_episodes  # noqa: PLC0415 — dispatch imports this package

    name = unicodedata.normalize("NFC", name)
    marked = _SEASON_AND_EPISODE.search(name)
    if marked is not None and _AND_ANOTHER.match(name, marked.end()):
        return None
    covered = covered_episodes(name)
    if covered:
        return frozenset(covered)
    if marked is not None:
        return None if covered is None else frozenset()
    alone = list(_EPISODE_ALONE.finditer(name))
    if not alone:
        return frozenset() if covered is not None else None
    after = alone[0].end()
    if len(alone) > 1 or _AND_ANOTHER.match(name, after) or _TO_ANOTHER.match(name, after):
        return None
    return frozenset({(None, int(alone[0].group(1)))})


def same_episodes(subtitle: str, video: str) -> bool:
    """Whether a subtitle whose name begins by a video's says no other episode than it.

    Args:
        subtitle: The subtitle's name, without its extension.
        video: The video's.

    Returns:
        Whether it does: « Show.S01E01 & E02.fr » is not the subtitle of « Show.S01E01 ».
    """
    return episodes_of_name(subtitle) == episodes_of_name(video)


def _seasons_of(name: str) -> frozenset[int] | None:
    """The seasons a name or a folder says.

    Args:
        name: It.

    Returns:
        Them, none when it says one that cannot be read; ``None`` when it says nothing of a season.
    """
    name = unicodedata.normalize("NFC", name)
    if SEASON_DIR_RE.match(name) is not None:
        season = season_number_from_dir(name)
        return frozenset() if season is None else frozenset({season})
    found = [
        frozenset(range(int(first), int(last or first) + 1) if int(last or first) >= int(first) else (int(first),))
        for first, last in _SEASONS.findall(name)
    ]
    if found:
        return frozenset().union(*found)
    return frozenset() if _SEASON_WORD.match(name) is not None else None


def seasons_allowed(names: Collection[str]) -> frozenset[int] | None:
    """The seasons a subtitle may be of, by its name and the folders it is in.

    Args:
        names: Them.

    Returns:
        Those all of them admit, none when two disagree or one cannot be read; ``None`` when none says any.
    """
    said = [seasons for seasons in map(_seasons_of, names) if seasons is not None]
    return frozenset.intersection(*said) if said else None


def said_episodes(
    stem: str, folders: tuple[str, ...], seasons: Collection[int]
) -> tuple[frozenset[tuple[int, int]], bool] | None:
    """The episodes a subtitle is for, by its name and the folders it is in.

    Args:
        stem: Its name, without its extension.
        folders: The folders it is in, below the show's.
        seasons: The seasons the show has here: with one alone, « E04 » says enough where no folder says another.

    Returns:
        Them, none when nothing says any, and whether the subtitle's own name does; ``None`` when they cannot be told
        for certain: a name that says more, a season that is another's, folders that disagree.
    """
    allowed = seasons_allowed((stem, *folders))
    known = allowed if allowed is not None else frozenset(seasons)
    found: frozenset[tuple[int, int]] = frozenset()
    own = False
    for name in (stem, *reversed(folders)):
        if SEASON_DIR_RE.match(name) is not None:
            continue
        said = episodes_of_name(name)
        if said is None:
            return None
        if any(season is None for season, _number in said) and len(known) != 1:
            return None
        here = frozenset((next(iter(known)) if season is None else season, number) for season, number in said)
        if not here:
            continue
        # A folder around says the same, or a pack that holds it.
        if found and not found <= here:
            return None
        if not found:
            found, own = here, name is stem
    if allowed is not None and any(season not in allowed for season, _number in found):
        return None
    return found, own


def after_episode(name: str) -> str:
    """What a name says after its episode.

    Args:
        name: The name.

    Returns:
        It; nothing when the name says no episode.
    """
    name = unicodedata.normalize("NFC", name)
    said = _SEASON_AND_EPISODE.search(name) or _EPISODE_ALONE.search(name)
    return name[said.end() :] if said is not None else ""

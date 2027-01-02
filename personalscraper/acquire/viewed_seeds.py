"""What a title watched weighs as a seed of suggestions, and whether it is one at all (2027-01-02).

The one rule: :func:`weigh`, over a title's viewings by one person's history and the episodes its show has aired (the
aired catalogue, not what the library holds). Its table of cases is ``tests/acquire/test_viewed_seeds.py``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Final

__all__ = ["AGAIN_EPISODES", "GOING_S", "REWATCH_GAP_S", "STARTED_S", "TRIED_EPISODES", "SeedWeight", "Viewed", "weigh"]

_DAY: Final = 86400.0
#: Up to this many episodes ever watched, a show was only tried.
TRIED_EPISODES: Final = 2
#: A show tried is no try when its first viewing is younger than this...
STARTED_S: Final = 30 * _DAY
#: ...and its last one younger than this: it is still going on.
GOING_S: Final = 14 * _DAY
#: Two viewings of one item this far apart are two watchings, not one resumed.
REWATCH_GAP_S: Final = _DAY / 2
#: A show is watched again when this many episodes (or all those watched, if fewer) were.
AGAIN_EPISODES: Final = 3


class SeedWeight(IntEnum):
    """How far a title was watched; the lowest comes first."""

    AGAIN = 0
    WHOLE = 1
    PART = 2


@dataclass(frozen=True, slots=True)
class Viewed:
    """One viewing of a film or of an episode.

    Attributes:
        season: The season; ``0`` for a film and for a special.
        episode: The episode; ``0`` for a film.
        at: When, epoch seconds.
        marked: Marked « watched » by hand.
        finished: Watched past Plex's threshold; ``False`` for a playback the live listening heard given up.
    """

    season: int
    episode: int
    at: float
    marked: bool = False
    finished: bool = True


def weigh(
    kind: str, viewings: Sequence[Viewed], aired: frozenset[tuple[int, int]] | None, *, now: float
) -> tuple[SeedWeight, float] | None:
    """Weigh a film or a show as a seed.

    A mark by hand and a playback given up count for nothing, and a show's specials neither. A film counted was
    watched whole. A show of :data:`TRIED_EPISODES` episodes or fewer was only tried, unless it has aired no more
    than were watched, or it was started lately and is going on. A show is whole when every aired episode of one of
    its seasons was watched, or as many episodes as it aired (Plex may number them otherwise).

    Args:
        kind: ``"movie"`` or ``"show"``.
        viewings: Every viewing of the title.
        aired: The show's aired episodes, ``(season, episode)``, specials left out; ``None`` when not known.
        now: Epoch seconds.

    Returns:
        The weight and when it was last watched; ``None`` when the title is no seed.
    """
    counted = sorted(
        (one for one in viewings if one.finished and not one.marked and (kind == "movie" or one.season >= 1)),
        key=lambda one: one.at,
    )
    if not counted:
        return None
    first, last = counted[0].at, counted[-1].at
    seen: dict[tuple[int, int], float] = {}
    again: set[tuple[int, int]] = set()
    for one in counted:
        item = (one.season, one.episode)
        if item in seen and one.at - seen[item] >= REWATCH_GAP_S:
            again.add(item)
        seen[item] = one.at
    if kind == "movie":
        return (SeedWeight.AGAIN if again else SeedWeight.WHOLE), last
    whole = bool(aired) and (
        len(seen) >= len(aired or ())
        or any(
            all((season, episode) in seen for other, episode in aired or () if other == season)
            for season in {season for season, _ in aired or ()}
        )
    )
    tried = len(seen) <= TRIED_EPISODES and not (bool(aired) and len(aired or ()) <= len(seen))
    if tried:
        if now - first > STARTED_S or now - last > GOING_S:
            return None
        return SeedWeight.PART, last
    if len(again) >= min(AGAIN_EPISODES, len(seen)):
        return SeedWeight.AGAIN, last
    return (SeedWeight.WHOLE if whole else SeedWeight.PART), last

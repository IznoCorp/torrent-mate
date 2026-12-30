"""A double episode met by the single ones the library holds: « S01E05-E06 » arrives, E05 and E06 are filed.

The last arrival replaces what it brings again, and a double brings both. Its name is no proof: a file of one episode
named as two would send the only copy of the other to its end. A double replaces the singles it names only when it is
long enough to hold them; when it is read as too short, both stay.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from personalscraper.dispatch._item import _covered_episodes
from personalscraper.dispatch.specials import goes_with, videos_of
from personalscraper.logger import get_logger
from personalscraper.scraper.video_frame import seconds_of

__all__ = ["Singles", "singles_met"]

log = get_logger("dispatch.doubles")


class Singles(NamedTuple):
    """The library's files a staged double names the episodes of, with what lies beside them.

    Attributes:
        held: Those the double holds: they go, as any replaced episode does.
        apart: Those it is not proved to hold: they stay.
    """

    held: frozenset[Path]
    apart: frozenset[Path]


def singles_met(filed: Iterable[Path], staged: Iterable[Path]) -> Singles:
    """Tell which files of a library season a staged double replaces, and which it must leave.

    Args:
        filed: The files of the library's season folder.
        staged: The staged files of the same season.

    Returns:
        Them. A special is in neither (its number is not its key), nor the double's
        first episode when a length could not be read: it is then judged by its number alone, as every other.
    """
    in_place = [one for one in filed if one.is_file()]
    arriving = [one for one in staged if one.is_file()]
    videos = {name: folder for name in videos_of(arriving) for folder in {one.parent for one in arriving}}
    covering = {name: set(_covered_episodes(name) or ()) for name in videos}
    verdicts: dict[str, bool] = {}
    for video in in_place:
        if video.name not in videos_of([video]) or video.name in videos:
            continue
        own = set(_covered_episodes(video.name) or ())
        if not own or any(season == 0 for season, _ in own) or any(own == one for one in covering.values()):
            continue
        for name, covered in covering.items():
            if not own < covered:
                continue
            fits = _fits(videos[name] / name, len(covered), video, len(own))
            if fits is None and min(own) == min(covered):
                continue
            # Unread, nothing proves the double holds the episodes after its first: those stay.
            verdicts[video.name] = verdicts.get(video.name, False) or bool(fits)
    names = videos_of(in_place)
    owners = {one: goes_with(one.name, names) for one in in_place}
    return Singles(
        frozenset(one for one, owner in owners.items() if owner is not None and verdicts.get(owner) is True),
        frozenset(one for one, owner in owners.items() if owner is not None and verdicts.get(owner) is False),
    )


def _fits(double: Path, episodes: int, single: Path, own: int) -> bool | None:
    """Tell whether a double lasts long enough to hold a single and its other episodes.

    Args:
        double: The staged video.
        episodes: How many episodes its name covers.
        single: The library's.
        own: How many episodes that one covers.

    Returns:
        Whether it lasts as long as its episodes, half of one less; ``None`` when a length could not be read.
    """
    whole, part = seconds_of(double), seconds_of(single)
    if whole <= 0 or part <= 0:
        log.warning("dispatch.double_length_unread", double=double.name, single=single.name)
        return None
    fits = whole >= (episodes - 0.5) * part / own
    log.info("dispatch.double_measured", double=double.name, single=single.name, holds=fits)
    return fits

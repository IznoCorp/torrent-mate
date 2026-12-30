"""A double episode met by the single ones the library holds: « S01E05-E06 » arrives, E05 and E06 are filed.

The last arrival replaces what it brings again, and a double brings both. Its name is no proof: a file of one episode
named as two would send the only copy of the other to its end. A double is measured against ALL the singles it names,
added up: long enough to hold them it replaces them all, else it replaces none, a length nobody could read included.

ONE READING, ONE DECISION. The lengths are read once for a filing (:func:`singles_met`) and what they say is handed to
each step that acts on it: read again at the removal, a disk that answered late would have a single destroyed that
neither the seeding nor the journal had been asked about. The whole-work guard (:mod:`personalscraper.dispatch._whole`)
judges first, and by the same readings (:func:`~personalscraper.core.video_length.each_length_read_once`): a double too
short for its singles, or cut before its end, is filed beside them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from personalscraper.core.video_length import played_minutes, video_minutes
from personalscraper.dispatch._item import _covered_episodes
from personalscraper.dispatch.specials import goes_with, videos_of
from personalscraper.logger import get_logger
from personalscraper.verify.unplaced import is_unplaced

__all__ = ["Singles", "singles_met"]

log = get_logger("dispatch.doubles")


def seconds_of(video: Path, *, arriving: bool = False) -> float:
    """How long a video lasts.

    Args:
        video: The video.
        arriving: Whether it is about to take another's place: it is then read to its end too.

    Returns:
        Seconds; ``0`` when nothing could tell, or when the arriving one stops before its end.
    """
    return ((played_minutes if arriving else video_minutes)(video) or 0.0) * 60


@dataclass(frozen=True)
class Singles:
    """The library's files the staged doubles name the episodes of, with what lies beside them.

    Attributes:
        held: Those a double holds, each with that double: they go, as any replaced episode does.
        apart: Those no double is proved to hold: they stay.
    """

    held: Mapping[Path, Path] = field(default_factory=dict)
    apart: frozenset[Path] = frozenset()

    def __bool__(self) -> bool:
        """Whether a double was met at all."""
        return bool(self.held or self.apart)

    def go(self, file: Path) -> bool:
        """Whether a file gives way to a double that is still staged: one set aside since replaces nothing.

        Args:
            file: The library's file.

        Returns:
            Whether it does.
        """
        double = self.held.get(file)
        return double is not None and double.is_file()


def singles_met(source: Path, dest: Path, leave: frozenset[Path] = frozenset()) -> Singles:
    """Tell which files of a library show its staged doubles replace, and which they must leave.

    Args:
        source: The staged show.
        dest: Its library folder.
        leave: What stays in the staging, by path below *source*.

    Returns:
        Them. A special is in neither (its number is not its key), nor a single that arrives again on its own.
    """
    held: dict[Path, Path] = {}
    apart: set[Path] = set()
    for season in (one for one in source.iterdir() if one.is_dir() and (dest / one.name).is_dir()):
        staged = [one for one in season.iterdir() if one.is_file() and not is_unplaced(one.relative_to(source), leave)]
        filed = [one for one in (dest / season.name).iterdir() if one.is_file()]
        goes, stays = _of_season(filed, staged)
        held |= goes
        apart |= stays
    return Singles(held, frozenset(apart))


def _of_season(filed: list[Path], staged: list[Path]) -> tuple[dict[Path, Path], set[Path]]:
    """The same, of one season.

    Args:
        filed: The files of the library's season folder.
        staged: The staged files of the same season.

    Returns:
        Those that go, each with its double, and those that stay.
    """
    arriving = {name: set(_covered_episodes(name) or ()) for name in videos_of(staged)}
    in_place = {name: set(_covered_episodes(name) or ()) for name in videos_of(filed)}
    folder = {one.name: one for one in filed}
    going: dict[str, Path] = {}
    staying: set[str] = set()
    for double, episodes in arriving.items():
        met = {
            name: own
            for name, own in in_place.items()
            if own and own < episodes and name not in arriving and all(season != 0 for season, _ in own)
        }
        if not met:
            continue
        place = next(one for one in staged if one.name == double)
        holds = _holds(place, len(episodes), {folder[name]: own for name, own in met.items()})
        # One that arrives again on its own is replaced by that copy, whatever the double is.
        for name in (one for one, own in met.items() if own not in arriving.values()):
            if holds:
                going[name] = place
            else:
                staying.add(name)
    owners = {one: goes_with(one.name, in_place) for one in filed}
    return (
        {one: going[owner] for one, owner in owners.items() if owner in going},
        {one for one, owner in owners.items() if owner in staying and owner not in going},
    )


def _holds(double: Path, episodes: int, singles: Mapping[Path, set[tuple[int, int]]]) -> bool:
    """Tell whether a double lasts long enough to hold every single it names, and its other episodes.

    Args:
        double: The staged video.
        episodes: How many episodes its name covers.
        singles: The library's videos it names the episodes of, with those of each.

    Returns:
        Whether it lasts as long as them all, half of the shortest less: one episode more or less is always seen. An
        episode the library does not hold counts for the mean of the others. ``False`` when a length was not read.
    """
    lengths: list[float] = []
    counted: set[tuple[int, int]] = set()
    # The longest first, so that an episode filed twice counts once.
    for single, seconds in sorted(((one, seconds_of(one)) for one in singles), key=lambda one: -one[1]):
        if seconds <= 0:
            log.warning("dispatch.double_length_unread", double=double.name, unread=single.name)
            return False
        if not singles[single] <= counted:
            counted |= singles[single]
            lengths.append(seconds)
    whole = seconds_of(double, arriving=True)
    if whole <= 0:
        log.warning("dispatch.double_length_unread", double=double.name, unread=double.name)
        return False
    expected = sum(lengths) * episodes / len(counted)
    holds = whole >= expected - min(lengths) / 2
    log.info(
        "dispatch.double_measured",
        double=double.name,
        singles=sorted(one.name for one in singles),
        seconds=round(whole),
        expected=round(expected),
        holds=holds,
    )
    return holds

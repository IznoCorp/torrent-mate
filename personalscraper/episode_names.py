"""The episodes a name says: the one reader of them, a video's name or a release's.

The scrape names a file by it, verify lets it pass, the filing replaces what the library holds of the same episodes, the
index says which are held, and an acquisition weighs what a release brings. Two readings of one name would file a video
over another episode, or show as missing one that is held: every step asks here.

What a name says is read whole or not at all. :attr:`EpisodesRead.certain` tells a name whose episodes are all known
from one that says more than can be read (« S01E01 & E02 », « Saison 1 Episode 4 »): a step that replaces or removes
takes only the first kind.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal, overload

from personalscraper.naming_patterns import MAX_BARE_SPAN, is_frame_size

__all__ = ["EpisodesRead", "covered_episodes", "episode_span", "episodes_read", "episodes_said", "first_episode"]

#: What a number after a dash is when it is no episode: a depth, a resolution, a frame size, a rate, channels.
_TECHNICAL: Final = (
    r"(?:(?:240|360|480|540|576|720|1080|1440|2160|4320)[pi]|\d{3,4}x(?!26[45](?!\d))\d{3,4}(?!\d)"
    r"|(?:(?:8|10|12)bits?|[248]k|[268]ch|(?:2[345]|30|48|50|60|120)fps|\d{2,3}k?hz|\d{2,4}kbps)(?![a-z]))"
)
#: What a release writes against its last number and that says nothing of it: a version, a language, a source, a codec.
_GLUED: Final = re.compile(
    r"(?:v\d{1,2}|(?:sub|true)?french|vf[fqi]?|vost(?:fr|a)?|vo|multi|fr|eng?|final|fin|proper|repack|internal"
    r"|[hx]26[45]|hevc|web(?:rip|dl)?|hdtv|bluray|[bd]drip|dvdrip|mkv|mp4|avi)(?![^\W_])",
    re.IGNORECASE,
)
#: Three digits alone after a dash, too far to end a span, that are known for something else: a codec, a resolution.
_NO_EPISODES: Final = frozenset({264, 265, 480, 540, 576, 720})
#: Channels or a depth set apart, told from an episode's number by nothing: « S01E05-7.1 », « S01E05-10 bit ».
_SET_APART: Final = re.compile(
    r"(?<=[-–][2567])\.[01](?!\d)|(?:(?<=\D8)|(?<=1[02]))[ ._-]bits?(?![a-z])", re.IGNORECASE
)
#: « S01E04 », « S01E01E02 », « S02E01-E151 » (the scraper's own range), « S09E23-24 »; a season and its episode may
#: be set apart by one mark (« S01.E05 », « S01 E05 »). A spaced « - » separates the episodes from the title, never a
#: span. The season has one or two digits, or four for a show its provider numbers by year (« S1946E14 »). Each number
#: has four digits at most and is read whole: the first three of « E1015 » name another episode. A resolution or a codec
#: after the dash (:data:`_TECHNICAL`) ends no span; any other number does, whatever letters touch it.
_MARKED: Final = re.compile(
    r"S(?P<season>\d{1,2}|\d{4})[ ._-]?(?P<chain>(?:E\d{1,4}(?!\d))+)"
    r"(?:[-–](?:E(?P<to>\d{1,4})(?!\d)|(?!" + _TECHNICAL + r")(?P<bare>\d{1,4})(?!\d)))?",
    re.IGNORECASE,
)
#: « 1x04 », each number whole: the tail of a frame size (« 1920x1080 ») is none, and a whole one never fits.
_CROSSED: Final = re.compile(r"(?<!\d)(?P<season>\d{1,2})x(?P<episode>\d{1,3})(?!\d)")
#: Spelled out, French or English, its accent composed or not, as some web releases name them. It says the first
#: episode alone: « Saison 1 Episode 1 & Episode 2 » is a double, and nothing tells it from a single one for certain.
_SPELLED: Final = re.compile(
    r"(?:saison|season)[\s._-]*(?P<season>\d{1,2})[\s._-]*"  # french-ok: releases
    r"(?:e\u0301?|é)pisode[\s._-]*(?P<episode>\d{1,4})(?!\d)",  # french-ok: releases
    re.IGNORECASE,
)
#: Another episode after the ones read, whatever joins them (« -S01E02 », « .E02 », « & E02 », « -1x02 »). An « E »
#: that ends a word (a release group, « -FLEE2 », « -ZONE7 ») is none; glued to a letter with two digits or more
#: (« S01E01andE02 ») it stays one: a false doubt is the safe side.
_FURTHER: Final = re.compile(r"(?<![A-Za-z])[Ee]\d+|[Ee]\d{2,}|(?<!\d)\d+x\d+")


@dataclass(frozen=True)
class EpisodesRead:
    """What a name says of its episodes.

    Attributes:
        season: The season.
        numbers: The episodes read, in order; never empty.
        certain: Whether they are all the name says.
        marked: Whether it writes them « SxxEyy », not « 1x04 » nor spelled out.
        end: Where in the name they end: its title, and whatever follows, comes after.
        bare_from: The last episode written with its « E » when a number without one ends the span (« S01E05-08 »).
    """

    season: int
    numbers: tuple[int, ...]
    certain: bool
    marked: bool
    end: int
    bare_from: int | None = None


def _doubtful(name: str, end: int) -> bool:
    """Whether what touches a span's bare end leaves it in doubt: « -06a » may be half an episode, « -10th » a title."""
    touched = name[end : end + 1].isalnum()
    return (touched and _GLUED.match(name, end) is None) or _SET_APART.match(name, end) is not None


def _further(name: str, start: int) -> bool:
    """Whether another episode follows, a resolution not counted (« S01E04.1920x1080 » says one)."""
    return any(not is_frame_size(found.group()) for found in _FURTHER.finditer(name, start))


def episodes_read(name: str) -> EpisodesRead | None:
    """Read the episodes a name says.

    Args:
        name: The name of a file, a release or a folder.

    Returns:
        Them; ``None`` when it says none. Not ``certain``: a spelled-out name, one that goes on with another episode, a
        reversed or equal span (« S01E10-05 »), one whose end is a year (« S01E01-E2023 »), and one whose bare end is
        touched by letters nothing explains (« S01E05-06a ») or is too far to be believed (« S01E01-100 »): its
        episodes are said, and none is replaced on them.
    """
    found = _MARKED.search(name)
    if found is not None:
        numbers = {int(one) for one in re.findall(r"\d+", found["chain"])}
        last = int(re.findall(r"\d+", found["chain"])[-1])
        certain = not _further(name, found.end())
        if (written := found["to"] or found["bare"]) is not None:
            to = int(written)
            far = to - last > MAX_BARE_SPAN
            if to <= last or (far and found["to"] is not None and to > 999):
                certain = False
            elif not far or found["to"] is not None:
                numbers.update(range(last + 1, to + 1))
            if found["bare"] and (_doubtful(name, found.end()) or (far and to <= 999 and to not in _NO_EPISODES)):
                certain = False
        bare_from = last if found["bare"] else None
        return EpisodesRead(int(found["season"]), tuple(sorted(numbers)), certain, True, found.end(), bare_from)
    crossed, spelled = _CROSSED.search(name), _SPELLED.search(name)
    one = crossed or spelled
    if one is None:
        return None
    certain = spelled is None and not _further(name, one.end())
    return EpisodesRead(int(one["season"]), (int(one["episode"]),), certain, False, one.end())


@overload
def covered_episodes(name: str, *, marked_only: Literal[True]) -> tuple[tuple[int, int], ...]: ...


@overload
def covered_episodes(name: str, *, marked_only: bool = False) -> tuple[tuple[int, int], ...] | None: ...


def covered_episodes(name: str, *, marked_only: bool = False) -> tuple[tuple[int, int], ...] | None:
    """Every episode a file or a release covers, by its name.

    Args:
        name: The name.
        marked_only: Answer what « SxxEyy » says, certain or not, and nothing of another form: never ``None``.

    Returns:
        The ``(season, episode)`` pairs, in order; empty when the name says none (a season pack); ``None`` when what it
        covers is unknown, and no step may take it as covered by the episodes read.
    """
    read = episodes_read(name)
    if read is None or (marked_only and not read.marked):
        return ()
    if not read.certain and not marked_only:
        return None
    return tuple((read.season, number) for number in read.numbers)


def episodes_said(name: str) -> frozenset[tuple[int, int]]:
    """The episodes a name says, whether or not it covers more: for a caller that counts a doubt as held.

    Args:
        name: The name.

    Returns:
        The ``(season, episode)`` pairs; none when the name says none.
    """
    read = episodes_read(name)
    return frozenset() if read is None else frozenset((read.season, number) for number in read.numbers)


def episode_span(name: str) -> tuple[int, int, int] | None:
    """The episodes a name covers, as one span.

    Args:
        name: The name.

    Returns:
        ``(season, first, last)``, both the same for one episode; ``None`` when the name says none, when what it covers
        is unknown, or when they do not follow one another (« S01E01E03 »): no span would hold them alone.
    """
    read = episodes_read(name)
    if read is None or not read.certain or read.numbers[-1] - read.numbers[0] != len(read.numbers) - 1:
        return None
    return read.season, read.numbers[0], read.numbers[-1]


def first_episode(name: str) -> tuple[int | None, int | None]:
    """The first episode a name says, whatever else it may cover.

    Args:
        name: The name.

    Returns:
        Its season and its number, both ``None`` when the name says none.
    """
    read = episodes_read(name)
    return (None, None) if read is None else (read.season, read.numbers[0])

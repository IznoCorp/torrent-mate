"""Whether a video is the whole of its work, or a piece of it: a bonus, one part of several, a cut-off copy.

An identity proves WHICH work a release is of, never that its file IS that work: « 1917.2019.BONUS » and « 1917.2019 »
are one film for every provider. Two independent signs tell them apart, and only them:

* THE WORDS of the arriving name, read where a title has ended (after the year, after the episode's number) and less
  what the work's own titles say (« The Interview », « Part 1 », « The Making Of… » are titles);
* THE LENGTH of the video, against the copy it would replace and the provider's runtime.

Never the file's size nor its quality: the last copy to arrive replaces a better one, as the operator wants. A doubt
replaces nothing. Everything here is pure: the lengths are read by :mod:`personalscraper.core.video_length`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from personalscraper.core.path_forms import fold_text

__all__ = [
    "EPISODE_SLACK",
    "EXTRAS_WORDS",
    "FILM_SLACK",
    "MAKING_OF_WORDS",
    "Piece",
    "Said",
    "WITH_EXTRAS_RE",
    "after_year",
    "complete_parts",
    "is_piece",
    "much_shorter",
    "part_suffix",
    "said_by",
    "same_parts",
]


class Piece(StrEnum):
    """What a video that is not the whole work is; the values are the keys of the interface's ``pieceCause`` words."""

    BONUS = "bonus"
    PART = "part"
    #: Nothing in its name says it, its length does.
    SHORT = "short"


@dataclass(frozen=True)
class Said:
    """What a name says of a piece.

    Attributes:
        kind: A bonus or a part.
        number: The part's number; ``None`` for a bonus.
        total: How many parts there are, when the name says it (« 1of2 »).
    """

    kind: Piece
    number: int | None = None
    total: int | None = None


#: How far from the runtime a video named as a bonus may be and still be the work: a film's runtime is exact (nineteen
#: in twenty of the library's films lie within 6 % of it, a PAL copy at 4 %), an episode's is its broadcast slot.
FILM_SLACK: Final = 0.06
EPISODE_SLACK: Final = 0.15

#: Under this share of the held copy AND of the runtime, a video is not the same whole: a theatrical cut is 0.72 to 0.86
#: of its extended version, one disc of two about half.
_SHORT_OF_HELD: Final = 0.7
#: The same when only the runtime is known: placeholders (« 120 ») make it a weaker witness.
_SHORT_OF_RUNTIME: Final = 0.5
#: The length from which parts, or a file named as one, make the whole.
_WHOLE_SHARE: Final = 0.9

#: The words of a work's extras: ONE LIST, the search's and the filing's. No episode is titled with one of these alone:
#: a search, which knows no episode's title, refuses a release on them.
EXTRAS_WORDS: Final = r"bonus(?:es)?|extras|featurettes?|sample"
#: The making-of of a film names it before the year too (« The.Odyssey.The.Making.of.an.Epic.2026 »).
MAKING_OF_WORDS: Final = r"making[-_. ]of"
#: The others, an episode may be titled with (« The Interview », « The One That Goes Behind the Scenes »): read only
#: where the work's titles are known.
_TITLE_LIKE_WORDS: Final = (
    r"behind the scenes|deleted scenes?|outtakes?|interviews?|trailers?|teasers?|bloopers?|gag reels?"
    r"|betisiers?|bandes? annonces?|scenes? (?:coupee|supprimee|inedite)s?"  # french-ok: release titles
)
#: What says the extras come WITH the work (« + Bonus », ``AVEC.BONUS``).
WITH_EXTRAS_RE: Final = re.compile(
    r"(?:[+&]|\b(?:AVEC|INCL|INCLUS|WITH|ET|PLUS)[-_. ]+)[-_. ]*(?:BONUS|EXTRAS)\b", re.IGNORECASE
)
_BONUS_RE: Final = re.compile(rf"\b(?:{EXTRAS_WORDS}|{MAKING_OF_WORDS}|{_TITLE_LIKE_WORDS})\b")
_NUMBERS: Final[Mapping[str, int]] = {
    **{str(number): number for number in range(1, 21)},
    **{f"0{number}": number for number in range(1, 10)},
    **{"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6},
    **{"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6},
    **{"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4},  # french-ok: release titles
    **{"1ere": 1, "premiere": 1, "2eme": 2, "deuxieme": 2, "seconde": 2, "3eme": 3},  # french-ok: release titles
    **{"troisieme": 3, "first": 1, "second": 2, "third": 3},  # french-ok: release titles
}
_NUMBER: Final = "|".join(sorted(_NUMBERS, key=len, reverse=True))
_DISC_RE: Final = re.compile(r"\b(?:cd|dis[ck]) ?(\d{1,2})\b")
_PART_RE: Final = re.compile(
    rf"\b(?:(?:part|partie|pt) ?({_NUMBER})\b(?: of (\d))?"  # french-ok: release titles
    rf"|({_NUMBER}) (?:part|partie)\b"  # french-ok: release titles
    r"|(\d) ?of ?(\d)\b)"
)
_LAST_NUMBER_RE: Final = re.compile(rf"\b({_NUMBER})$")
#: What a provider calls an episode it has no title for: its number says nothing of a part.
_NO_TITLE_RE: Final = re.compile(r"ep(?:isode)? ?\d+")
_YEAR_RE: Final = re.compile(r"(?<![0-9a-z])(?:19|20)\d\d(?![0-9a-z])", re.IGNORECASE)
#: How a placed file says its part, in the forms Plex joins: « Title - cd1 », « Title-part2 ».
_SUFFIX_RE: Final = re.compile(r"[ ._-]+(?:cd|dis[ck]|dvd|part|pt)[ ._-]?(\d{1,2})$", re.IGNORECASE)


def _plain(text: str) -> str:
    """A name's words, folded, without accents, parted by one space.

    Args:
        text: The name.

    Returns:
        Them.
    """
    bare = "".join(one for one in unicodedata.normalize("NFKD", fold_text(text)) if not unicodedata.combining(one))
    return " ".join(re.findall(r"[^\W_]+", bare))


def after_year(stem: str, years: Iterable[int | None] = ()) -> str:
    """What a film's release name says once its title is over: after its year.

    Args:
        stem: The name, without its extension.
        years: The years the film is known by. The one of them last written ends the title; else the last year of the
            name that does not begin it (« 1917.2019 », « 2012 »).

    Returns:
        The rest; the whole name when it writes no year.
    """
    found = [one for one in _YEAR_RE.finditer(stem) if one.start() > 0]
    known = {str(year) for year in years if year}
    ending = [one for one in found if one.group() in known] or found
    return stem[ending[-1].end() :] if ending else stem


def _part_in(words: str) -> Said | None:
    """The part a text names.

    Args:
        words: The text, plain.

    Returns:
        It; ``None`` when it names none.
    """
    found = _PART_RE.search(words)
    if found is None:
        return None
    number, total, before, of_number, of_total = found.groups()
    said = _NUMBERS[number or before] if (number or before) else int(of_number)
    many = total or of_total
    return Said(Piece.PART, said, int(many) if many else None)


def said_by(rest: str, titles: Iterable[str | None] = (), *, film: str | None = None) -> Said | None:
    """What a name says of a piece, less what the work's titles say themselves.

    Args:
        rest: What the name says after its title: after the year, or after the episode's number.
        titles: The titles of the work, or of the episode, in every language known.
        film: A film's whole name, whose making-of may be said before the year.

    Returns:
        The bonus or the part it names; ``None`` when it names none, or when a title is what says it.
    """
    words = _plain(rest)
    own = [plain for title in titles if title and not _NO_TITLE_RE.fullmatch(plain := _plain(title))]
    disc = _DISC_RE.search(words)
    if disc is not None and not any(_DISC_RE.search(title) for title in own):
        return Said(Piece.PART, int(disc[1]))
    named = words if film is None else _plain(film)
    with_the_work = WITH_EXTRAS_RE.search(rest) is not None
    if not with_the_work and _BONUS_RE.search(named) is not None and not any(_BONUS_RE.search(title) for title in own):
        return Said(Piece.BONUS)
    part = _part_in(words)
    if part is None:
        return None
    for title in own:
        its, last = _part_in(title), _LAST_NUMBER_RE.search(title)
        if (its and its.number == part.number) or (last and _NUMBERS[last[1]] == part.number):
            return None
    return part


def is_piece(said: Said, minutes: float | None, runtime: float | None, slack: float) -> bool:
    """Whether a video whose name says a piece is one: its length may prove that it holds the whole work.

    Args:
        said: What its name says.
        minutes: Its length; ``None`` when it cannot be read.
        runtime: The work's, or that of the copy held; ``None`` when nobody knows it.
        slack: How far from the runtime a whole work may be.

    Returns:
        ``True`` unless its length is the work's: a doubt leaves the name its word.
    """
    if not minutes or not runtime:
        return True
    if said.kind is Piece.BONUS:
        return abs(minutes / runtime - 1) > slack
    return minutes < _WHOLE_SHARE * runtime


def complete_parts(
    said: Mapping[Path, Said | None], minutes: Mapping[Path, float | None], runtime: float | None
) -> list[Path] | None:
    """The videos of one work in the order of their parts, when they are all of them.

    Args:
        said: What the name of each video of the work says.
        minutes: Their lengths.
        runtime: The work's; ``None`` when nobody knows it.

    Returns:
        Them; ``None`` when one is no part, a number is missing or held twice, or their lengths together are short of
        the runtime.
    """
    numbers: dict[int, Path] = {}
    total = 0
    for video, one in said.items():
        if one is None or one.kind is not Piece.PART or one.number is None or one.number in numbers:
            return None
        numbers[one.number] = video
        total = max(total, one.total or 0)
    if len(numbers) < 2 or sorted(numbers) != list(range(1, len(numbers) + 1)) or len(numbers) < total:
        return None
    lengths = [minutes.get(video) for video in said]
    known = [length for length in lengths if length]
    if runtime and len(known) == len(lengths) and sum(known) < _WHOLE_SHARE * runtime:
        return None
    return [numbers[number] for number in sorted(numbers)]


def much_shorter(new: float | None, held: float | None, runtime: float | None = None) -> bool:
    """Whether a video is too short to take the place of a copy held, or cannot be told not to be.

    Args:
        new: The arriving length; ``None`` when it cannot be read.
        held: The held one; ``None`` when it cannot be read.
        runtime: The work's; ``None`` when nobody knows it.

    Returns:
        ``True`` for a doubt too: the arriving video cannot be read while the held one can. ``False`` when neither can,
        nobody knowing how long the work is.
    """
    if held:
        if not new:
            return True
        return new < _SHORT_OF_HELD * held and (not runtime or new < _SHORT_OF_HELD * runtime)
    return bool(new and runtime and new < _SHORT_OF_RUNTIME * runtime)


def part_suffix(stem: str) -> str | None:
    """The end of a placed file's name that says its part, as it is written.

    Args:
        stem: The name, without its extension.

    Returns:
        « - cd1 », « -part2 » with what parts it from the title; ``None`` when it says none.
    """
    found = _SUFFIX_RE.search(stem)
    return None if found is None else found.group()


def same_parts(stems: Iterable[str]) -> str | None:
    """The one title several placed files are the parts of, all of them there, numbered from 1.

    Args:
        stems: Their names, without their extensions.

    Returns:
        It; ``None`` when they are not the parts of one work.
    """
    titles: set[str] = set()
    numbers: list[int] = []
    for stem in stems:
        found = _SUFFIX_RE.search(stem)
        if found is None:
            return None
        titles.add(fold_text(stem[: found.start()]))
        title = stem[: found.start()]
        numbers.append(int(found[1]))
    if len(titles) != 1 or len(numbers) < 2 or sorted(numbers) != list(range(1, len(numbers) + 1)):
        return None
    return title

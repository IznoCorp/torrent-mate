"""Whether a video is the whole of its work, or a piece of it: a bonus, one part of several, a cut-off copy.

An identity proves WHICH work a release is of, never that its file IS that work: « 1917.2019.BONUS » and « 1917.2019 »
are one film for every provider. Two independent signs tell them apart, and only them:

* THE WORDS of the arriving name, read where a title has ended (after the year, after the episode's number) and less
  what the work's own titles say (« The Interview », « Part 1 », « The Making Of… » are titles);
* THE LENGTH of the video, against the copy it would replace and the provider's runtime.

EACH FILE IS JUDGED ON ITS OWN, against what it takes the place of (:func:`doubt_of`): lengths added up over several
episodes once let a whole one hide a cut-off one. The parts of one episode or one film are one work, added up.

Never the file's size nor its quality: the last copy to arrive replaces a better one, as the operator wants. A doubt
replaces nothing. Everything here is pure: the lengths are read by :mod:`personalscraper.core.video_length`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Final

from personalscraper.core.letters import without_accents
from personalscraper.core.path_forms import fold_text

__all__ = [
    "EXTRAS_WORDS",
    "MAKING_OF_WORDS",
    "WHOLE_EPISODE",
    "WHOLE_FILM",
    "Doubt",
    "Piece",
    "Said",
    "WITH_EXTRAS_RE",
    "after_year",
    "complete_parts",
    "doubt_of",
    "is_named_part",
    "is_piece",
    "part_suffix",
    "parts_said",
    "said_by",
    "same_parts",
]


class Piece(StrEnum):
    """What a video that is not the whole work is; the values are the keys of the interface's ``pieceCause`` words."""

    BONUS = "bonus"
    PART = "part"
    #: Nothing in its name says it, its length does.
    SHORT = "short"
    #: It cannot be read to its end, or nothing could measure it: nothing says that it is whole.
    UNREAD = "unread"
    #: A whole episode beside its parts, or a part beside the whole: neither takes the other's place.
    BESIDE = "beside"


class Doubt(StrEnum):
    """Why a video does not take the place of another."""

    #: It is much shorter than what it would destroy.
    SHORTER = "shorter"
    #: It cannot be read to its end, or nothing could measure it.
    ARRIVAL_UNREAD = "arrival_unread"
    #: Nothing could measure the copy held, nor says how long the work is.
    HELD_UNREAD = "held_unread"


@dataclass(frozen=True)
class Said:
    """What a name says of a piece.

    Attributes:
        kind: A bonus or a part.
        number: The part's number; ``None`` for a bonus.
        total: How many parts there are, when the name says it (« 1of2 »).
        title_like: The words may be those of a title nobody told (« The Interview », « Part 1 »).
        before_year: A film's part said where its title is said too (« Dune.Part.One.2021 »): its length alone tells.
    """

    kind: Piece
    number: int | None = None
    total: int | None = None
    title_like: bool = False
    before_year: bool = False


#: The shares of its runtime between which a video is the whole work, whatever piece its name says. A film's runtime is
#: exact: nineteen in twenty of the library's films lie within 6 % of it, a PAL copy at 4 %.
WHOLE_FILM: Final = (0.9, 1.06)
#: An episode's is its broadcast slot, advertisements included: 42 minutes for a slot of 60. Of 7,443 episodes of the
#: library, one in a hundred is under 0.66 of its slot; one part of two is about half of the EPISODE.
WHOLE_EPISODE: Final = (0.65, 1.15)
#: From where a video named with words no title is made of (« BONUS », « Making.Of ») is the work with its extras.
_SURE_WORDS_SHARE: Final = 0.85

#: Under this share of the held copy AND of the runtime, a video is not the same whole: a theatrical cut is 0.72 to 0.86
#: of its extended version, one disc of two about half.
_SHORT_OF_HELD: Final = 0.7
#: The same for the parts of a work added up: a whole one never hides a second one cut off.
_PARTS_SHORT_OF_HELD: Final = 0.8
#: The same when only the runtime is known: placeholders (« 120 ») make it a weaker witness.
_SHORT_OF_RUNTIME: Final = 0.6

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
_SURE_BONUS_RE: Final = re.compile(rf"\b(?:{EXTRAS_WORDS}|{MAKING_OF_WORDS})\b")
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
#: A part as a file's name writes it, whatever digits or words touch it: « cd1of2 », « CD1a », « cd1x264 », « 2010CD1 ».
_GLUED_PART_RE: Final = re.compile(r"(?<![a-z])(?:cd|dis[ck]|partie|part|pt)[ ._-]*(\d{1,2})(?!\d)")  # french-ok: idem
#: A disc numbered by a word or in Roman: « Disc Two », « CD II ».
_DISC_WORD_RE: Final = re.compile(rf"\b(?:cd|dis[ck]) ?({_NUMBER})\b")
_LAST_NUMBER_RE: Final = re.compile(rf"\b({_NUMBER})$")
#: What a provider calls an episode it has no title for: its number says nothing of a part.
_NO_TITLE_RE: Final = re.compile(r"ep(?:isode)? ?\d+")
_YEAR_RE: Final = re.compile(r"(?<![0-9a-z])(?:19|20)\d\d(?![0-9a-z])", re.IGNORECASE)
#: How a placed file says its part, in the forms Plex joins: « Title - cd1 », « Title-part2 ».
#: The same, as the scrape alone writes it: no title ends so, while an episode may be titled « Part 1 ».
_NAMED_PART_RE: Final = re.compile(r" - (?:cd|pt)\d+$", re.IGNORECASE)
_SUFFIX_RE: Final = re.compile(r"[ ._-]+(?:cd|dis[ck]|dvd|part|pt)[ ._-]?(\d{1,2})$", re.IGNORECASE)


def _plain(text: str) -> str:
    """A name's words, folded, without accents, parted by one space.

    Args:
        text: The name.

    Returns:
        Them.
    """
    return " ".join(re.findall(r"[^\W_]+", without_accents(fold_text(text))))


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
    return Said(Piece.PART, said, int(many) if many else None, title_like=True)


def said_by(rest: str, titles: Iterable[str | None] = (), *, film: str | None = None) -> Said | None:
    """What a name says of a piece, less what the work's titles say themselves.

    Args:
        rest: What the name says after its title: after the year, or after the episode's number.
        titles: The titles of the work, or of the episode, in every language known.
        film: A film's whole name, whose making-of, disc or part may be said before the year.

    Returns:
        The bonus or the part it names; ``None`` when it names none, or when a title is what says it.
    """
    words = _plain(rest)
    own = [plain for title in titles if title and not _NO_TITLE_RE.fullmatch(plain := _plain(title))]
    named = words if film is None else _plain(film)
    disc = _DISC_RE.search(words) or _DISC_RE.search(named)
    if disc is not None and not any(_DISC_RE.search(title) for title in own):
        return Said(Piece.PART, int(disc[1]))
    with_the_work = WITH_EXTRAS_RE.search(rest) is not None
    if not with_the_work and _BONUS_RE.search(named) is not None and not any(_BONUS_RE.search(title) for title in own):
        return Said(Piece.BONUS, title_like=_SURE_BONUS_RE.search(named) is None)
    part = _part_in(words)
    if part is None and (part := _part_in(named)) is not None:
        part = replace(part, before_year=True)
    if part is None:
        return None
    for title in own:
        its, last = _part_in(title), _LAST_NUMBER_RE.search(title)
        if (its and its.number == part.number) or (last and _NUMBERS[last[1]] == part.number):
            return None
    return part


def is_piece(said: Said, minutes: float | None, runtime: float | None, whole: tuple[float, float]) -> bool:
    """Whether a video whose name says a piece is one: its length may prove that it holds the whole work.

    Args:
        said: What its name says.
        minutes: Its length; ``None`` or 0 when it cannot be read.
        runtime: The work's; ``None`` when nobody knows it.
        whole: The shares of the runtime between which it is whole.

    Returns:
        ``True`` unless its length is the work's: a doubt leaves the name its word, save a part said where a film's
        title is.
    """
    if not minutes or not runtime:
        return not said.before_year
    least, most = whole
    share = minutes / runtime
    if said.kind is Piece.BONUS:
        return not (least if said.title_like else max(least, _SURE_WORDS_SHARE)) <= share <= most
    return share < least


def complete_parts(
    said: Mapping[Path, Said | None],
    minutes: Mapping[Path, float | None],
    runtime: float | None,
    whole: tuple[float, float],
) -> list[Path] | None:
    """The videos of one work in the order of their parts, when they are all of them.

    Args:
        said: What the name of each video of the work says.
        minutes: Their lengths.
        runtime: The work's; ``None`` when nobody knows it.
        whole: The shares of the runtime between which they are the whole work.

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
    if runtime and len(known) == len(lengths) and sum(known) < whole[0] * runtime:
        return None
    return [numbers[number] for number in sorted(numbers)]


def doubt_of(
    new: float | None, held: float | None, runtime: float | None = None, *, parts: bool = False
) -> Doubt | None:
    """Why a video does not take the place of a copy held, were it alone to replace it.

    A length nothing could measure (``None``: no ffprobe, a disk too slow) is our failure, never a fact about the file:
    nothing is replaced on it. A length of 0 is a fact: the file cannot be read as a video.

    Args:
        new: The arriving length; 0 too when the file stops before the end it announces.
        held: That of what it would destroy, or its fair share of it.
        runtime: The work's; ``None`` when nobody knows it.
        parts: The arriving length is that of several parts added up.

    Returns:
        The doubt; ``None`` when it may. A held copy that cannot be read as a video gives way to one that can.
    """
    if not new:
        return Doubt.ARRIVAL_UNREAD
    if held:
        least = _PARTS_SHORT_OF_HELD if parts else _SHORT_OF_HELD
        return Doubt.SHORTER if new < least * held and (not runtime or new < least * runtime) else None
    if runtime:
        return Doubt.SHORTER if new < _SHORT_OF_RUNTIME * runtime else None
    return Doubt.HELD_UNREAD if held is None else None


def parts_said(name: str) -> frozenset[int]:
    """The parts of a work a name says, wherever it says them: « CD1 », « Part.II », « Partie 2 », « 1of2 ».

    A digit or a word that touches it hides none (« CD1a », « cd1x264 », « part1of2 »):
    one missed is a part removed.

    For a caller that must not take one part for the whole, nor for another part. A title may say one itself (« Dune
    Part Two »): :func:`said_by` tells it from the file's.

    Args:
        name: The name, without its extension.

    Returns:
        Their numbers; none when it says none.
    """
    words = _plain(name)
    glued = {
        int(found[1])
        for text in (name.casefold(), without_accents(name).casefold())
        for found in _GLUED_PART_RE.finditer(text)
    }
    discs = {_NUMBERS[found[1]] for found in _DISC_WORD_RE.finditer(words)}
    parts = {
        _NUMBERS[found[1] or found[3]] if (found[1] or found[3]) else int(found[4])
        for found in _PART_RE.finditer(words)
    }
    return frozenset(glued | discs | parts)


def is_named_part(stem: str) -> bool:
    """Whether the scrape named a file as one part of its work (« Title - cd1 », « S01E01 - Title - pt1 »).

    Args:
        stem: The name, without its extension.

    Returns:
        Whether it did.
    """
    return _NAMED_PART_RE.search(stem) is not None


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

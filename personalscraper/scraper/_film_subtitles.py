"""The names of a staged film's subtitles: after its video, so that Plex attaches them.

Plex reads ``<video>.<language>[.forced][.sdh].<ext>`` beside the video. A release names its subtitle after itself,
and the scrape renames the video: left as it was, the subtitle is attached to nothing. It follows the video here, its
language and its marks kept.

A NAME THAT DOES NOT SAY IT IS THIS FILM'S IS LEFT: another cut's lines come at the wrong moment, and a sample's or
another film's are not this one's. Nothing is ever written over, and nothing is removed.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.core.languages import LANGUAGE_ALIASES
from personalscraper.core.media_types import SUBTITLE_EXTENSIONS
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._root_videos import PART_RE, root_feature_videos

if TYPE_CHECKING:
    from personalscraper.scraper._shared import ScrapeResult

__all__ = ["name_film_subtitles"]

log = get_logger("scraper")

#: Codes Plex reads that :data:`LANGUAGE_ALIASES` does not fold.
_CODES: Final[frozenset[str]] = frozenset(LANGUAGE_ALIASES) | frozenset(
    {"ar", "ara", "bg", "bul", "cs", "cze", "ces", "el", "gre", "ell", "fi", "fin", "he", "heb", "hr", "hrv", "hu"}
    | {"hun", "id", "ind", "no", "nor", "nob", "pl", "pol", "ro", "rum", "ron", "sk", "slo", "slk", "sl", "slv"}
    | {"sr", "srp", "sv", "swe", "th", "tha", "tr", "tur", "uk", "ukr", "vi", "vie", "hin"}
)

#: A language written in full, or as a release tag, and the code Plex reads.
_NAMED: Final[dict[str, str]] = {
    **dict.fromkeys(("french", "francais", "vf", "vff", "vfq", "vostfr", "subfrench"), "fr"),
    "english": "en",
    **dict.fromkeys(("german", "deutsch"), "de"),
    **dict.fromkeys(("spanish", "espanol"), "es"),
    **dict.fromkeys(("italian", "italiano"), "it"),
    "japanese": "ja",
    "korean": "ko",
    "chinese": "zh",
    "portuguese": "pt",
    "dutch": "nl",
    "russian": "ru",
    "danish": "da",
    "swedish": "sv",
    "norwegian": "no",
    "finnish": "fi",
    "polish": "pl",
    "arabic": "ar",
    "turkish": "tr",
    "greek": "el",
    "hebrew": "he",
    "hindi": "hi",
}

#: Release tags that say French subtitles wherever they stand in the name.
_FRENCH_TAGS: Final[frozenset[str]] = frozenset({"vostfr", "subfrench"})

#: What a subtitle is beside its language. ``hi`` is one only beside a language: alone, it is Hindi's code.
_FLAGS: Final[frozenset[str]] = frozenset({"forced", "sdh", "cc", "default", "full"})
_HEARING: Final = "hi"

#: Words that name another cut of a film, and what is no feature at all.
_CUTS: Final[frozenset[str]] = frozenset(
    {"cut", "extended", "uncut", "unrated", "theatrical", "directors", "redux", "imax", "openmatte"}
)
_NOT_THE_FEATURE: Final[frozenset[str]] = frozenset({"sample", "trailer"})

#: A language with its region is one word (``pt-BR``); every other separator splits.
_WORD: Final = re.compile(r"(?<![^\W_])[a-z]{2}-(?:[A-Z]{2}|Hans|Hant|419)(?![^\W_])|[^\W_]+")
_YEAR: Final = re.compile(r"(?:19|20)\d{2}")


@dataclass(frozen=True)
class _Marks:
    """What a subtitle's name says beside whose it is.

    Attributes:
        words: What it says that is no mark (« Commentary »), as written.
        languages: Its languages, as written when they are codes.
        flags: Forced, SDH and their like.
    """

    words: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()

    def stem(self, video: str, number: int) -> str:
        """The subtitle's name after its video, without its extension.

        The language stands after every other word but the marks: it is where Plex reads it.

        Args:
            video: The video's name, without its extension.
            number: Which of the subtitles that say the same it is, from 1.

        Returns:
            The name.
        """
        rank = () if number == 1 else (str(number),)
        return ".".join((video, *self.words, *rank, *self.languages, *self.flags))


@dataclass(frozen=True)
class _Film:
    """What a subtitle's name is compared to.

    Attributes:
        former: The video's name when it was found, without its extension.
        titles: The titles the film is known by, in folded words, the longest first.
        years: Its years, each with its neighbours: a release and a catalogue are often one apart.
    """

    former: str
    titles: tuple[tuple[str, ...], ...]
    years: frozenset[str]


def _fold(word: str) -> str:
    """A word without its case nor its accents.

    Args:
        word: The word.

    Returns:
        It.
    """
    bare = unicodedata.normalize("NFKD", word)
    return "".join(one for one in bare if not unicodedata.combining(one)).casefold()


def _words(text: str) -> list[str]:
    """The words of a name, as written.

    Args:
        text: The name.

    Returns:
        Them.
    """
    return _WORD.findall(unicodedata.normalize("NFC", text))


def _folded(text: str) -> tuple[str, ...]:
    """The words of a name, folded.

    Args:
        text: The name.

    Returns:
        Them.
    """
    return tuple(_fold(word) for word in _words(text))


def _language(word: str) -> str | None:
    """The language a word names, as Plex reads it.

    Args:
        word: The word, as written.

    Returns:
        The code as written, or the one of a language written in full; ``None`` for any other word.
    """
    if "-" in word:
        return word if word.split("-")[0] in _CODES else None
    folded = _fold(word)
    return folded if folded in _CODES else _NAMED.get(folded)


def _read_marks(words: list[str]) -> tuple[list[str], _Marks]:
    """Take the marks off the end of a name.

    A small number among them (``2_English``) is dropped: the subtitles that say the same are counted again.

    Args:
        words: The words, as written.

    Returns:
        The words before the marks, and the marks.
    """
    rest = list(words)
    languages: list[str] = []
    flags: list[str] = []
    while rest:
        word = rest[-1]
        folded = _fold(word)
        if folded in _FLAGS or folded == _HEARING:
            flags.insert(0, folded)
        elif (language := _language(word)) is not None:
            languages.insert(0, language)
        elif not (folded.isdigit() and len(folded) <= 2):
            break
        rest.pop()
    if not languages and _HEARING in flags:
        flags.remove(_HEARING)
        languages.append(_HEARING)
    return rest, _Marks(languages=tuple(languages), flags=tuple(dict.fromkeys(flags)))


def _after_title(words: list[str], film: _Film) -> list[str] | None:
    """What follows the film's title in a name.

    Args:
        words: The name's words, as written.
        film: The film.

    Returns:
        It; ``None`` when the name does not start by one of its titles.
    """
    folded = tuple(_fold(word) for word in words)
    return next((words[len(title) :] for title in film.titles if folded[: len(title)] == title), None)


def _cuts(words: Iterable[str]) -> frozenset[str]:
    """The words of a name that tell a cut or a part of the film from another.

    Args:
        words: The words.

    Returns:
        Them, folded.
    """
    folded = [_fold(word) for word in words]
    parts = {found.group().casefold() for found in PART_RE.finditer(" ".join(folded))}
    return frozenset(word for word in folded if word in _CUTS) | parts


def _marks_of(stem: str, film: _Film) -> _Marks | None:
    """What a subtitle's name says of it, when it says that it goes with the film's video.

    Args:
        stem: Its name, without its extension.
        film: The film.

    Returns:
        Its marks; ``None`` when it may be another cut's, another film's, or a sample's.
    """
    stem = unicodedata.normalize("NFC", stem)
    release = _after_title(_words(film.former), film)
    # A release's own name, not a bare title: « Alien.Resurrection » starts by « Alien » and is another film.
    if release != [] and re.match(re.escape(film.former) + r"(?![^\W_])", stem, re.IGNORECASE):
        said = _words(stem[len(film.former) :])
        rest, marks = _read_marks(said)
        if _cuts(said) or any(_YEAR.fullmatch(word) or _fold(word) in _NOT_THE_FEATURE for word in rest):
            return None
        return _Marks(tuple(rest), marks.languages, marks.flags)
    words = _words(stem)
    named = _after_title(words, film)
    if named is not None:
        rest, marks = _read_marks(named)
        if not rest:
            return marks
        if rest[0] not in film.years or _cuts(named) != _cuts(release or ()):
            return None
        if any(_fold(word) in _NOT_THE_FEATURE for word in rest):
            return None
        if not marks.languages and any(_fold(word) in _FRENCH_TAGS for word in rest):
            return _Marks(languages=("fr",), flags=marks.flags)
        return marks
    rest, marks = _read_marks(words)
    return marks if not rest and (marks.languages or marks.flags) else None


def _groups(folder: Path) -> dict[str, list[Path]]:
    """The subtitles of a folder, those of one name together: an ``idx`` is nothing without its ``sub``.

    Args:
        folder: The folder.

    Returns:
        Them by name without extension, sorted.

    Raises:
        OSError: The folder could not be listed.
    """
    groups: dict[str, list[Path]] = {}
    for entry in sorted(folder.iterdir()):
        if entry.name.startswith(".") or entry.suffix.lstrip(".").lower() not in SUBTITLE_EXTENSIONS:
            continue
        if entry.is_file():
            groups.setdefault(entry.stem, []).append(entry)
    return groups


def _key(stem: str) -> str:
    """What two names the disk would hold for one have in common (it ignores the case and the accents' form).

    Args:
        stem: The name.

    Returns:
        It.
    """
    return unicodedata.normalize("NFC", stem).casefold()


def _is_named(stem: str, video: str) -> bool:
    """Whether a subtitle is named after the video already, as Plex reads it: a second one keeps its number.

    Args:
        stem: Its name, without its extension.
        video: The video's.

    Returns:
        Whether it is: the video's name, then nothing but codes, marks and a number, a dot before each.
    """
    if _key(stem) == _key(video):
        return True
    if not _key(stem).startswith(_key(video) + "."):
        return False
    marks = _key(stem)[len(_key(video)) + 1 :].split(".")
    return all(
        one.split("-")[0] in _CODES or one in _FLAGS or one == _HEARING or (one.isdigit() and len(one) <= 2)
        for one in marks
    )


def _move_together(files: list[Path], folder: Path, stem: str) -> None:
    """Rename the files of one subtitle, all or none, never over a file already there.

    Args:
        files: Its files.
        folder: The folder they go in.
        stem: Their new name, without the extension.

    Raises:
        OSError: One could not be renamed, or its place is taken: each is where it was.
    """
    pairs = [(one, folder / f"{stem}{one.suffix.lower()}") for one in files]
    for source, dest in pairs:
        if (dest.exists() or dest.is_symlink()) and not dest.samefile(source):
            raise FileExistsError(f"subtitle name already taken: {dest.name}")
    moved: list[tuple[Path, Path]] = []
    try:
        for source, dest in pairs:
            source.rename(dest)
            moved.append((source, dest))
    except OSError:
        for source, dest in reversed(moved):
            dest.rename(source)
        raise


def name_film_subtitles(
    movie_dir: Path,
    video: Path,
    result: ScrapeResult,
    *,
    former: Path,
    titles: Iterable[str | None],
    years: Iterable[int | None],
    dry_run: bool,
) -> bool:
    """Name the subtitles found beside a staged film's video after it.

    Asked for a folder of the staging alone, and nothing is done where the video had another beside it: whose a
    subtitle is would be a guess. Several that say the same are told apart by a number; one named after the video
    already keeps its name.

    Args:
        movie_dir: The film's folder.
        video: The video, under its name now (what it would be, in a dry run).
        result: The scrape's result, given what could not be renamed.
        former: The video where and as it was found: its subtitles were beside it.
        titles: The titles the film is, or was, known by.
        years: Its years, those known.
        dry_run: Rename nothing; log what would be.

    Returns:
        Whether a subtitle was renamed.
    """
    folder = former.parent
    try:
        others = [one for one in root_feature_videos(folder) if one.name not in (video.name, former.name)]
        groups = _groups(folder)
        there = groups if folder == movie_dir else _groups(movie_dir)
    except OSError as exc:
        log.warning("film_subtitles_unlisted", directory=folder.name, error=str(exc))
        return False
    if others or not groups:
        return False
    known = {_folded(title) for title in titles if title}
    film = _Film(
        former=unicodedata.normalize("NFC", former.stem),
        titles=tuple(sorted(known - {()}, key=len, reverse=True)),
        years=frozenset(str(near) for year in years if year for near in (year - 1, year, year + 1)),
    )
    taken = {_key(stem) for stem in there}
    renamed = False
    # THE SHORTEST NAME FIRST: « Film.fr » stays before « Film.2.fr » when an identity is corrected.
    for stem, files in sorted(groups.items(), key=lambda one: (len(one[0]), one[0])):
        if folder == movie_dir and _is_named(stem, video.stem):
            continue
        marks = _marks_of(stem, film)
        if marks is None:
            log.info("film_subtitle_left", filename=files[0].name, directory=folder.name)
            continue
        # A NAME GIVEN HERE IS KEPT, its words and its number with it: counted again, it is taken by itself.
        if folder == movie_dir and any(_key(marks.stem(video.stem, rank)) == _key(stem) for rank in range(1, 100)):
            continue
        number = 1
        while _key(marks.stem(video.stem, number)) in taken:
            number += 1
        name = marks.stem(video.stem, number)
        taken.add(_key(name))
        if dry_run:
            log.info("film_subtitle_would_rename", source=stem, dest=name)
            continue
        try:
            _move_together(files, movie_dir, name)
        except OSError as exc:
            log.warning("film_subtitle_rename_failed", source=stem, dest=name, error=str(exc))
            # The words of this reason name the file, whatever it is: « … not renamed ».
            result.reasons.append(
                StepReason(
                    StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED,
                    {"file": files[0].name, "errorClass": type(exc).__name__},
                )
            )
            continue
        renamed = True
        log.info("film_subtitle_renamed", source=stem, dest=name)
    return renamed

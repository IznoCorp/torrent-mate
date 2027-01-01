"""The names of a film's subtitles: after its video, so that Plex attaches them.

Plex reads ``<video>[.sdh].<language>[.forced].<ext>`` beside the video (:meth:`_Marks.stem`). A release names its
subtitle after itself, and the scrape renames the video: left as it was, the subtitle is attached to nothing. It
follows the video here, its language and its marks kept. A filed film's follow too, when its video is renamed.

A NAME THAT DOES NOT SAY IT IS THIS FILM'S IS LEFT, AND SAID: another cut's lines come at the wrong moment, and a
sample's or another film's are not this one's. Nothing is ever written over, and nothing is removed. A staged film's
subtitle whose name says no language has it read in the file (:mod:`._subtitle_text`).

What a release puts in a folder of its own (``Subs/``) is :mod:`._loose_subtitles`'.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.core.languages import FRENCH_SUBTITLE_WORDS, LANGUAGE_ALIASES
from personalscraper.core.letters import without_accents
from personalscraper.core.media_types import SUBTITLE_EXTENSIONS
from personalscraper.core.path_forms import after_prefix
from personalscraper.core.whole_work import parts_said
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._root_videos import root_feature_videos
from personalscraper.scraper._subtitle_text import languages_said

if TYPE_CHECKING:
    from personalscraper.scraper._shared import ScrapeResult

__all__ = ["NamesGiven", "name_film_subtitles"]

log = get_logger("scraper")

#: Codes Plex reads that :data:`LANGUAGE_ALIASES` does not fold.
_CODES: Final[frozenset[str]] = frozenset(LANGUAGE_ALIASES) | frozenset(
    {"ar", "ara", "bg", "bul", "cs", "cze", "ces", "el", "gre", "ell", "fi", "fin", "he", "heb", "hr", "hrv", "hu"}
    | {"hun", "id", "ind", "no", "nor", "nob", "pl", "pol", "ro", "rum", "ron", "sk", "slo", "slk", "sl", "slv"}
    | {"sr", "srp", "sv", "swe", "th", "tha", "tr", "tur", "uk", "ukr", "vi", "vie", "hin"}
    | {"ca", "cat", "gl", "glg", "eu", "baq", "eus", "et", "lt", "lit", "lv", "lav", "isl", "mk", "mkd", "bs", "bos"}
    | {"fa", "fas", "msa", "sq", "sqi"}
)

#: A language written in full, or as a release tag, and the code Plex reads.
_NAMED: Final[dict[str, str]] = {
    **dict.fromkeys(FRENCH_SUBTITLE_WORDS, "fr"),
    "english": "en",
    **dict.fromkeys(("german", "deutsch"), "de"),
    **dict.fromkeys(("spanish", "espanol"), "es"),
    **dict.fromkeys(("italian", "italiano"), "it"),
    "japanese": "ja",
    "korean": "ko",
    "chinese": "zh",
    **dict.fromkeys(("portuguese", "portugues", "brazilian"), "pt"),
    **dict.fromkeys(("dutch", "flemish", "nederlands"), "nl"),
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
    **dict.fromkeys(("czech", "cesky", "cestina"), "cs"),
    **dict.fromkeys(("slovak", "slovensky", "slovencina"), "sk"),
    **dict.fromkeys(("slovenian", "slovene", "slovenscina"), "sl"),
    **dict.fromkeys(("hungarian", "magyar"), "hu"),
    **dict.fromkeys(("croatian", "hrvatski"), "hr"),
    **dict.fromkeys(("serbian", "srpski"), "sr"),
    "bosnian": "bs",
    "macedonian": "mk",
    "albanian": "sq",
    **dict.fromkeys(("romanian", "romana"), "ro"),
    "bulgarian": "bg",
    "ukrainian": "uk",
    **dict.fromkeys(("catalan", "catala"), "ca"),
    "galician": "gl",
    "basque": "eu",
    "estonian": "et",
    "latvian": "lv",
    "lithuanian": "lt",
    "icelandic": "isl",
    "indonesian": "id",
    "malay": "msa",
    "vietnamese": "vi",
    "thai": "th",
    **dict.fromkeys(("persian", "farsi"), "fa"),
    **dict.fromkeys(("castilian", "castellano"), "es"),
    **dict.fromkeys(("mandarin", "cantonese"), "zh"),
    "polski": "pl",
    "svenska": "sv",
    "dansk": "da",
    "norsk": "no",
    "suomi": "fi",
}

#: Release tags that say French subtitles wherever they stand in the name.
_FRENCH_TAGS: Final[frozenset[str]] = frozenset({"vostfr", "subfrench"})

#: What a subtitle is beside its language. ``hi`` is one only beside a language: alone, it is Hindi's code.
_FLAGS: Final[frozenset[str]] = frozenset({"forced", "sdh", "cc", "default", "full"})
_HEARING: Final = "hi"
#: The same said in full, or in French.
_FLAGS_NAMED: Final[dict[str, str]] = {
    **dict.fromkeys(("force", "forces"), "forced"),  # french-ok: a French release's own words
    **dict.fromkeys(("complet", "complets"), "full"),  # french-ok: idem
    **dict.fromkeys(("malentendant", "malentendants", "sme"), "sdh"),  # french-ok: idem
}
#: The marks Plex takes off the end of a name before it reads the language, one of them at most.
_AFTER_LANGUAGE: Final = ("forced", "default")

#: Words that say which of a film's subtitles this is, and never another film.
_KINDS: Final[frozenset[str]] = frozenset({"commentary", "signs", "songs"})
#: Words that stand beside one of them (« Director's Commentary », « Commentary 3 Track »), and mean nothing alone.
_WITH_KINDS: Final[frozenset[str]] = frozenset({"director", "s", "cast", "crew", "audio", "track", "and", "by", "with"})

#: Words that name another cut of a film, and what is no feature at all.
_CUTS: Final[frozenset[str]] = frozenset(
    {"cut", "extended", "uncut", "unrated", "theatrical", "directors", "redux", "imax", "openmatte"}
)
_NOT_THE_FEATURE: Final[frozenset[str]] = frozenset({"sample", "trailer"})

#: Words a release puts between a film's title and its first technical tag, beside the languages of :data:`_NAMED`.
_RELEASE_WORDS: Final[frozenset[str]] = frozenset(
    {
        "multi",
        "vfi",
        "vof",
        "vf2",
        "vo",
        "repack",
        "proper",
        "web",
        "dl",
        "rip",
        "blu",
        "ray",
        "uhd",
        "hdr",
    }
)
#: A tag no title holds: the resolution, the codec or the source of a release.
_TECHNICAL: Final = re.compile(
    r"\d{3,4}[pi]|4k|bluray|bdrip|brrip|remux|webrip|webdl|hdtv|dvdrip|hdrip|x26[45]|h26[45]|hevc|avc|av1|xvid"
)

#: A language with its region is one word (``pt-BR``); every other separator splits. In small letters, « en-fr » is two
#: languages: only the regions releases write so are one, and « pt.br » whatever parts it, ``br`` alone being Breton.
_WORD: Final = re.compile(
    r"(?<![^\W_])(?:[a-z]{2}-(?:[A-Z]{2}|Hans|Hant|419)|(?i:pt[-_. ]br|pt-pt|es-(?:419|mx|es|ar)|en-(?:us|gb|au)"
    r"|fr-(?:ca|fr|be|ch)|zh-(?:cn|tw|hk|hans|hant)|de-(?:at|ch|de)|nl-(?:be|nl)))(?![^\W_])|[^\W_]+"
)
_REGION: Final = re.compile(r"([a-z]{2})[-_. ]([a-z]{2}|hans|hant|419)", re.IGNORECASE)
_YEAR: Final = re.compile(r"(?:19|20)\d{2}")


class NamesGiven:
    """The names a correction gave a filed film's folder and files: given back unless its new sheet is written.

    Left through an error, or before :meth:`keep`, its block puts each back under the name it had, the folder last.
    The former sheet, the index, Plex and the journey all name the former film then: one identity, whole.
    """

    def __init__(self) -> None:
        """Hold nothing yet."""
        self._moved: list[tuple[Path, Path, Callable[[Path, Path], object] | None]] = []
        #: The film's folder under its former name, once it was given back.
        self.folder: Path | None = None

    def __enter__(self) -> NamesGiven:
        """Follow the names given in the block.

        Returns:
            Itself.
        """
        return self

    def __exit__(self, *_raised: object) -> None:
        """Give back what was not kept.

        Args:
            _raised: What the block raised, if anything, which goes on.
        """
        self.give_back()

    def note(self, source: Path, dest: Path) -> None:
        """Remember a file renamed.

        Args:
            source: The name it had.
            dest: The one it has.
        """
        if source != dest:
            self._moved.append((source, dest, None))

    def note_folder(self, former: Path, renamed: Path, move: Callable[[Path, Path], object]) -> None:
        """Remember the film's folder renamed, before any of its files is.

        Args:
            former: The name it had.
            renamed: The one it has.
            move: What renames it with what is recorded of it, from a path to another; it raises ``OSError`` where
                either cannot follow, and the folder then keeps its name.
        """
        self._moved.append((former, renamed, move))

    def keep(self) -> None:
        """The film is the new one: its files keep their names."""
        self._moved.clear()

    def give_files_back(self) -> None:
        """Put the files back, and leave the folder its new name: the correction goes on, its video kept its own name.

        THE FOLDER STAYS NOTED: refused later, the correction still gives it back. Given back here, the sheet and the
        images would be written into a second folder, with no film in it.
        """
        folders = [one for one in self._moved if one[2] is not None]
        self._moved = [one for one in self._moved if one[2] is None]
        self.give_back()
        self._moved = folders

    def give_back(self) -> None:
        """Put each back under the name it had, the last first, never over another: it never raises."""
        while self._moved:
            source, dest, move = self._moved.pop()
            try:
                if (source.exists() or source.is_symlink()) and not source.samefile(dest):
                    raise FileExistsError(f"former name taken meanwhile: {source.name}")
                if move is None:
                    dest.rename(source)
                else:
                    move(dest, source)
                    self.folder = source
            except OSError as exc:
                log.error("film_file_name_not_given_back", filename=dest.name, former=source.name, error=str(exc))
                continue
            log.info("film_file_name_given_back", filename=dest.name, former=source.name)


def _rank(number: int) -> tuple[str, ...]:
    """The word that tells apart the subtitles that say the same.

    Args:
        number: Which of them it is, from 1.

    Returns:
        It; nothing for the first.
    """
    return () if number == 1 else (str(number),)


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

        THE LANGUAGE IS LAST, before « forced » or « default » alone. Plex's own reader of local files
        (``LocalMedia.bundle``, ``subtitlehelpers.py``) takes one of these two off the end, then reads the last word
        as the language: « .en.sdh » is Southern Kurdish, whose code is ``sdh``. Its server looks for ``sdh`` and
        ``hi`` between any two dots, so « .sdh.en » says both.

        Args:
            video: The video's name, without its extension.
            number: Which of the subtitles that say the same it is, from 1.

        Returns:
            The name.
        """
        last = next((one for one in _AFTER_LANGUAGE if one in self.flags), None) if self.languages else None
        before = tuple(one for one in self.flags if one != last)
        return ".".join(
            (video, *self.words, *_rank(number), *before, *self.languages, *(() if last is None else (last,)))
        )

    def former_stem(self, video: str, number: int) -> str:
        """The name an earlier version gave (« .en.sdh »), which is kept once given.

        Args:
            video: The video's name, without its extension.
            number: Which of the subtitles that say the same it is, from 1.

        Returns:
            The name.
        """
        return ".".join((video, *self.words, *_rank(number), *self.languages, *self.flags))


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


def _film_of(former: Path, titles: Iterable[str | None], years: Iterable[int | None]) -> _Film:
    """What the names of a film's subtitles are compared to.

    Args:
        former: The video as it was found.
        titles: The titles the film is, or was, known by.
        years: Its years, those known.

    Returns:
        It.
    """
    known = {_folded(title) for title in titles if title}
    return _Film(
        former=unicodedata.normalize("NFC", former.stem),
        titles=tuple(sorted(known - {()}, key=len, reverse=True)),
        years=frozenset(str(near) for year in years if year for near in (year - 1, year, year + 1)),
    )


def _fold(word: str) -> str:
    """A word without its case nor its accents.

    Args:
        word: The word.

    Returns:
        It.
    """
    return without_accents(word).casefold()


def _words(text: str) -> list[str]:
    """The words of a name, as written.

    Args:
        text: The name.

    Returns:
        Them; a language with its region as Plex reads it (« pt_br » is ``pt-BR``).
    """
    return [_with_region(word) for word in _WORD.findall(unicodedata.normalize("NFC", text))]


def _with_region(word: str) -> str:
    """A word, or a language and its region in their usual letters.

    Args:
        word: The word.

    Returns:
        It.
    """
    if (said := _REGION.fullmatch(word)) is None:
        return word
    region = said.group(2)
    return f"{said.group(1).lower()}-{region.upper() if len(region) == 2 else region.capitalize()}"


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
        folded = _FLAGS_NAMED.get(_fold(word), _fold(word))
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
    return rest, _Marks(languages=tuple(dict.fromkeys(languages)), flags=tuple(dict.fromkeys(flags)))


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


def _cuts(words: Iterable[str]) -> frozenset[str | int]:
    """The words of a name that tell a cut or a part of the film from another.

    Args:
        words: The words.

    Returns:
        Its cuts, folded, and the numbers of its parts.
    """
    folded = [_fold(word) for word in words]
    return frozenset(word for word in folded if word in _CUTS) | parts_said(" ".join(folded))


def _is_release_of(rest: list[str], film: _Film) -> bool:
    """Whether what follows the title in a name is a release's own words, never the rest of a longer title.

    Args:
        rest: The words, as written, the marks at the end taken off.
        film: The film.

    Returns:
        Whether they open by the film's year, or, saying no year, by a release's tags up to a technical one.
    """
    if rest[0] in film.years:
        return True
    if any(_YEAR.fullmatch(word) for word in rest):
        return False
    for word in map(_fold, rest):
        if _TECHNICAL.fullmatch(word):
            return True
        if word not in _NAMED and word not in _RELEASE_WORDS:
            return False
    return False


def _kind_at_end(words: list[str]) -> list[str]:
    """The words ending a name that say which of the film's subtitles it is.

    Args:
        words: The words, as written, the marks at the end taken off.

    Returns:
        Them, « Director », « s », « Commentary » together; none when no word of :data:`_KINDS` is among them.
    """
    start = len(words)
    while start and (
        _fold(words[start - 1]) in _KINDS | _WITH_KINDS or (words[start - 1].isdigit() and len(words[start - 1]) <= 2)
    ):
        start -= 1
    # A number opening them is the release's (« 5.1.Commentary »).
    while start < len(words) and words[start].isdigit():
        start += 1
    return words[start:] if any(_fold(word) in _KINDS for word in words[start:]) else []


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
    after = after_prefix(stem, film.former, any_case=True)
    if release != [] and after is not None and not after[:1].isalnum():
        said = _words(after)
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
        if (kind := _kind_at_end(rest)) == rest:
            return _Marks(tuple(kind), marks.languages, marks.flags)
        if not _is_release_of(rest, film) or _cuts(named) != _cuts(release or ()):
            return None
        if any(_fold(word) in _NOT_THE_FEATURE for word in rest):
            return None
        # « ….Commentary.en » is never the plain subtitle: what tells it apart is kept, wherever the release says it.
        if kind:
            _release, before = _read_marks(rest[: -len(kind)])
            marks = _Marks((), marks.languages or before.languages, tuple(dict.fromkeys(before.flags + marks.flags)))
        kind = kind or [word for word in rest if _fold(word) in _KINDS]
        french = ("fr",) if any(_fold(word) in _FRENCH_TAGS for word in rest) else ()
        return _Marks(tuple(kind), marks.languages or french, marks.flags)
    rest, marks = _read_marks(words)
    return marks if not rest and (marks.languages or marks.flags) else None


def _groups(folder: Path) -> dict[str, list[Path]]:
    """The subtitles of a folder, those of one name together: an ``idx`` is nothing without its ``sub``.

    One name whatever its case, as Plex and the disks here read it. Where the disk holds two files that differ by it
    alone, the second stays apart: one name cannot hold both.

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
        if not entry.is_file():
            continue
        named = next((one for one in groups if _key(one) == _key(entry.stem)), entry.stem)
        if entry.suffix.lower() in {one.suffix.lower() for one in groups.get(named, [])}:
            named = entry.stem
        groups.setdefault(named, []).append(entry)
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
    after = after_prefix(stem, video, any_case=True)
    if after == "":
        return True
    if after is None or not after.startswith("."):
        return False
    marks = _key(after[1:]).split(".")
    return all(
        one.split("-")[0] in _CODES or one in _FLAGS or one == _HEARING or (one.isdigit() and len(one) <= 2)
        for one in marks
    )


def _is_given(stem: str, video: str, marks: _Marks) -> bool:
    """Whether a subtitle bears a name given here after the video, its words and its number with it.

    Args:
        stem: Its name, without its extension.
        video: The video's.
        marks: What it says.

    Returns:
        Whether it does, by this version or an earlier one.
    """
    return _is_named(stem, video) or any(
        _key(stem) in (_key(marks.stem(video, rank)), _key(marks.former_stem(video, rank))) for rank in range(1, 100)
    )


def _move_together(files: list[Path], folder: Path, stem: str) -> list[tuple[Path, Path]]:
    """Rename the files of one subtitle, all or none, never over a file already there.

    Args:
        files: Its files.
        folder: The folder they go in.
        stem: Their new name, without the extension.

    Returns:
        Each file's former path and its new one.

    Raises:
        OSError: One could not be renamed, or its place is taken: each is where it was.
    """
    pairs = [(one, folder / f"{stem}{one.suffix.lower()}") for one in files]
    if len({dest for _source, dest in pairs}) < len(pairs):
        raise FileExistsError(f"two files would take one subtitle name: {stem}")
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
    return moved


def _name_after(stem: str, video: str, marks: _Marks, film: _Film, taken: set[str], *, to_the_letter: bool) -> str:
    """The free name a subtitle takes after its video.

    Args:
        stem: Its name, without its extension.
        video: The video's.
        marks: What it says.
        film: The film, by the video's former name.
        taken: The names held already, by their key.
        to_the_letter: Keep what follows the video's former name as it is written, when it was given here.

    Returns:
        It.
    """
    after = after_prefix(stem, film.former, any_case=True)
    if to_the_letter and after is not None and _is_given(stem, film.former, marks):
        kept = video + after
        if _key(kept) not in taken:
            return kept
    number = 1
    while _key(marks.stem(video, number)) in taken:
        number += 1
    return marks.stem(video, number)


def with_language(marks: _Marks, files: list[Path]) -> tuple[_Marks, bool]:
    """What a subtitle's name says, its language read in the file when the name says none.

    Args:
        marks: What the name says.
        files: The subtitle's files.

    Returns:
        The marks, and whether its language is known. An index that holds several is given none in its name: Plex reads
        each in the index itself.
    """
    if marks.languages:
        return marks, True
    said = languages_said(files)
    return (replace(marks, languages=said) if len(said) == 1 else marks), bool(said)


def say_subtitles(result: ScrapeResult, *, left: list[str], unknown: list[str]) -> None:
    """Say the subtitles Plex will not attach, and those attached without their language.

    Args:
        result: The scrape's result, given the reasons.
        left: The files kept where they were, whose they are being unknown.
        unknown: The files beside their video whose language could not be told.
    """
    if left:
        log.warning("subtitles_left", files=sorted(left))
        result.reasons.append(StepReason(StepReasonCode.SCRAPE_SUBTITLE_LEFT, {"files": sorted(left)}))
    if unknown:
        log.warning("subtitles_of_unknown_language", files=sorted(unknown))
        result.reasons.append(StepReason(StepReasonCode.SCRAPE_SUBTITLE_LANGUAGE_UNKNOWN, {"files": sorted(unknown)}))


def say_not_renamed(result: ScrapeResult, name: str, exc: OSError) -> None:
    """Say that a subtitle could not be renamed. The words of this reason name the file: « … not renamed ».

    Args:
        result: The scrape's result, given the reason.
        name: The file.
        exc: Why.
    """
    result.reasons.append(
        StepReason(StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED, {"file": name, "errorClass": type(exc).__name__})
    )


def name_film_subtitles(
    movie_dir: Path,
    video: Path,
    result: ScrapeResult,
    *,
    former: Path,
    titles: Iterable[str | None],
    years: Iterable[int | None],
    dry_run: bool,
    filed: NamesGiven | None = None,
) -> bool:
    """Name the subtitles found beside a film's video after it.

    Nothing is done where the video had another beside it: whose a subtitle is would be a guess. Several that say
    the same are told apart by a number; one named after the video already keeps its name.

    A FILED FILM'S are named only when its video is renamed, and before it is: were the process to die between the
    two, the next correction would still know them by the video's former name. What follows that name is kept to the
    letter, so that correcting back gives each the name it had.

    Args:
        movie_dir: The film's folder.
        video: The video, under its name now (what it would be, in a dry run).
        result: The scrape's result, given what could not be renamed.
        former: The video where and as it was found: its subtitles were beside it.
        titles: The titles the film is, or was, known by.
        years: Its years, those known.
        dry_run: Rename nothing; log what would be.
        filed: Where the names given to a filed film's are kept; ``None`` for a staged film.

    Returns:
        Whether a subtitle was renamed.
    """
    folder = former.parent
    try:
        # In one spelling: a disk may list decomposed the name the scrape builds composed.
        own = {unicodedata.normalize("NFC", one.name) for one in (video, former)}
        others = [one for one in root_feature_videos(folder) if unicodedata.normalize("NFC", one.name) not in own]
        groups = _groups(folder)
        there = groups if folder == movie_dir else _groups(movie_dir)
    except OSError as exc:
        log.warning("film_subtitles_unlisted", directory=folder.name, error=str(exc))
        return False
    if others or not groups:
        return False
    film = _film_of(former, titles, years)
    taken = {_key(stem) for stem in there}
    renamed = False
    left: list[str] = []
    unknown: list[str] = []
    # THE SHORTEST NAME FIRST: « Film.fr » stays before « Film.2.fr » when an identity is corrected.
    for stem, files in sorted(groups.items(), key=lambda one: (len(one[0]), one[0])):
        named = folder == movie_dir and _is_named(stem, video.stem)
        after = after_prefix(stem, video.stem, any_case=True) if named else None
        marks = _marks_of(stem, film) if after is None else _read_marks(_words(after))[1]
        if named and (filed is not None or marks is None or marks.languages):
            continue
        if marks is None:
            log.info("film_subtitle_left", filename=files[0].name, directory=folder.name)
            # Bearing the video's name with words of its own, it is one Plex attaches: nothing to say.
            attached = folder == movie_dir and _key(stem).startswith(_key(video.stem) + ".")
            left.extend([] if attached else [files[0].name])
            continue
        # A NAME GIVEN HERE IS KEPT: counted again, it is taken by itself.
        given = folder == movie_dir and _is_given(stem, video.stem, marks)
        known = True
        if filed is None:
            silent = not marks.languages
            marks, known = with_language(marks, files)
            given = given and not (silent and marks.languages)
        if given:
            unknown.extend([] if known else [files[0].name])
            continue
        name = _name_after(stem, video.stem, marks, film, taken, to_the_letter=filed is not None)
        taken.add(_key(name))
        if dry_run:
            log.info("film_subtitle_would_rename", source=stem, dest=name)
            continue
        try:
            moved = _move_together(files, movie_dir, name)
        except OSError as exc:
            log.warning("film_subtitle_rename_failed", source=stem, dest=name, error=str(exc))
            say_not_renamed(result, files[0].name, exc)
            continue
        if filed is not None:
            for source, dest in moved:
                filed.note(source, dest)
        renamed = True
        unknown.extend([] if known else [moved[0][1].name])
        log.info("film_subtitle_renamed", source=stem, dest=name)
    say_subtitles(result, left=left, unknown=unknown)
    return renamed

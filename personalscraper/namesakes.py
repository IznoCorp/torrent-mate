"""Tell two works of one title apart by what their names state: a year, a part's number, a provider's id.

« Kill Bill Volume 2 » is no « Kill Bill Volume 1 », « Doctor Who » of 2023 no « Doctor Who » of 2005, however alike
their names score. Everything that joins two names asks here: the sort before it puts a release into a staged folder,
the fuzzy score behind the clean's merge and the filing's search for the copy held, the scrape before it gives an
episode's title to a file.

ONLY A CONTRADICTION PARTS: a name that says nothing (no year, no number) contradicts nothing, and two spellings of one
work go on joining. The words are read by the acquisition's own rule (``acquire/_filters.py``), so a sequel is told
from its first film alike whether it is grabbed, sorted or filed.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.naming_patterns import SEASON_DIR_RE

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef

__all__ = [
    "aired_years",
    "ids_contradict",
    "names_contradict",
    "of_another_show",
    "stated_show_year",
    "years_of_folder",
    "years_part",
]

#: What two sources of one work's year may differ by (a festival, a December release, a country's own date).
YEAR_TOLERANCE = 1

_YEAR_SUFFIX = re.compile(r"\s*\((\d{4})\)\s*$")
_YEAR = re.compile(r"(?<![0-9A-Za-z])((?:19|20)\d{2})(?![0-9A-Za-z])")
#: A film's title may hold a number read as a year in any century (« 1883 »).
_YEAR_WORD = re.compile(r"(?:18|19|20)\d\d")
#: The season or the episode a name writes, from which its title is over: « S01 », « S01E02 », « 1x02 », « Saison 2 ».
_MARKER = re.compile(
    r"(?<![^\W_])(?:s(?P<season>\d{1,4})(?P<episode>[ ._-]?e\d+)?|(?P<crossed>\d{1,2}x\d{2,3})"
    r"|(?:saison|season)[ ._-]?(?P<said>\d+))",
    re.IGNORECASE,
)
#: A provider's id written in a name: « {tmdb-24} », « [tvdbid=76156] », « tt0266697 ».
_NAMED_ID = re.compile(r"(?<![0-9A-Za-z])(tmdb|tvdb)(?:id)?[-=: ](\d+)(?!\d)|(?<![0-9A-Za-z])(tt\d{7,})(?!\d)", re.I)


def years_part(one: int | None, other: int | None) -> bool:
    """Whether two stated years are those of two works.

    Args:
        one: A year, ``None`` when none is stated.
        other: Another, likewise.

    Returns:
        ``True`` when both are stated and more than :data:`YEAR_TOLERANCE` apart.
    """
    return one is not None and other is not None and abs(one - other) > YEAR_TOLERANCE


def _split_year(name: str) -> tuple[str, int | None]:
    """Part a folder's name from the year in brackets that ends it, one written twice included.

    Args:
        name: « Title (Year) », or a title alone.

    Returns:
        The title, and the year or ``None``.
    """
    year: int | None = None
    while (found := _YEAR_SUFFIX.search(name)) is not None and name[: found.start()].strip():
        year = int(found[1]) if year is None else year
        name = name[: found.start()]
    return name, year


def _named_ids(name: str) -> dict[str, str]:
    """The provider ids a name writes, by provider.

    Args:
        name: A folder's or a release's name.

    Returns:
        Them, none for most names.
    """
    return {(found[1] or "imdb").casefold(): (found[2] or found[3]).casefold() for found in _NAMED_ID.finditer(name)}


def names_contradict(one: str, other: str, one_year: int | None = None, other_year: int | None = None) -> bool:
    """Whether two names cannot be one work's: another id, another part's number, another year in the title.

    A number on one side only (« Rocky II » and « Rocky », the number 1 aside: « Dune Part One » is « Dune ») parts them
    unless both state the very same year: « Thor 3 Ragnarok (2017) » is « Thor Ragnarok (2017) ». The works' own years
    are the caller's to compare (:func:`years_part`): how far they may differ depends on where they come from.

    Args:
        one: A name, « Title (Year) » or a title.
        other: Another.
        one_year: The first's year when its name does not end with it.
        other_year: The second's, likewise.

    Returns:
        ``True`` when what they state contradicts; ``False`` when nothing does.
    """
    from personalscraper.acquire._filters import _numbers_apart, _title_words, _words_apart  # noqa: PLC0415

    ids, others = _named_ids(one), _named_ids(other)
    if any(ids[provider] != others[provider] for provider in ids.keys() & others.keys()):
        return True
    (one_title, one_dated), (other_title, other_dated) = _split_year(one), _split_year(other)
    years = {one_dated or one_year, other_dated or other_year}
    words, theirs = _title_words(_NAMED_ID.sub(" ", one_title)), _title_words(_NAMED_ID.sub(" ", other_title))
    added, left_out = _numbers_apart(words, theirs)
    if added and left_out:
        return True
    dated = {word for word in _words_apart(words, theirs) if _YEAR_WORD.fullmatch(word)}
    undated = {word for word in _words_apart(theirs, words) if _YEAR_WORD.fullmatch(word)}
    if dated and undated:
        return True
    if len(years) == 1 and None not in years:
        return False
    return bool((added | left_out) - {"1"} or (dated | undated) - {str(year) for year in years})


def ids_contradict(one: MediaRef, other: MediaRef) -> bool:
    """Whether two sets of ids are those of two works: a provider names both, by another id, and none by the same.

    Args:
        one: A work's ids.
        other: Another's.

    Returns:
        ``True`` when they contradict; ``False`` when they share no provider.
    """
    shared = [
        (ours, theirs)
        for ours, theirs in (
            (one.tvdb_id, other.tvdb_id),
            (one.tmdb_id, other.tmdb_id),
            (one.imdb_id, other.imdb_id),
        )
        if ours is not None and theirs is not None
    ]
    return bool(shared) and all(ours != theirs for ours, theirs in shared)


def stated_show_year(name: str) -> int | None:
    """The year a show's release states of the show itself, read where a release writes it: between title and season.

    « Doctor.Who.2023.S01E01 » says 2023. What follows an episode's marker is that episode's (« Fargo.S01E02.1979 »),
    what opens the name is a title (« 1923.S01E01 »), and a season numbered by its year (« S2024E05 ») states none.
    A pack may write the year after its season (« Chernobyl.S01.INTEGRALE.2019 »).

    Args:
        name: A file's or a folder's name.

    Returns:
        The year, ``None`` when the name states none.
    """
    marker = _MARKER.search(name)
    if marker is None:
        return _split_year(name)[1] or _last_year(name)
    whole = marker["episode"] is None and marker["crossed"] is None
    return _last_year(name[: marker.start()]) or (_last_year(name[marker.end() :], lead=False) if whole else None)


def _last_year(text: str, *, lead: bool = True) -> int | None:
    """The last year of a part of a name.

    Args:
        text: That part.
        lead: Whether the text opens the name: a year nothing precedes is then its title's.

    Returns:
        The year, or ``None``.
    """
    years = [int(found[1]) for found in _YEAR.finditer(text) if not lead or re.search(r"[^\W_]", text[: found.start()])]
    return years[-1] if years else None


def years_of_folder(folder: Path) -> frozenset[int]:
    """The years a staged show's folder states: the one its name ends with, else those of the releases in it.

    Args:
        folder: The show's folder.

    Returns:
        Them; none when nothing in it states one, or when it cannot be listed.
    """
    own = _split_year(folder.name)[1]
    if own is not None:
        return frozenset({own})
    try:
        names = [one.name for one in folder.iterdir() if not one.name.startswith(".") and _may_state(one)]
    except OSError:
        return frozenset()
    title = _split_year(folder.name)[0]
    return frozenset(year for name in names if (year := stated_show_year(name)) and str(year) not in title)


def _may_state(entry: Path) -> bool:
    """Whether an entry of a show's folder is a release: a video, or a folder that is no season's.

    Args:
        entry: The entry.

    Returns:
        Whether it is.
    """
    if entry.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS:
        return True
    return SEASON_DIR_RE.match(entry.name) is None and entry.is_dir()


def aired_years(episodes: Mapping[tuple[int, int], Mapping[str, Any]]) -> dict[int, frozenset[int]]:
    """The years each season aired in, as the provider dates its episodes.

    Args:
        episodes: The provider's episodes by ``(season, episode)``, each with its ``air_date`` when it is known.

    Returns:
        By season, the years; a season nothing dates is absent.
    """
    found: dict[int, set[int]] = {}
    for (season, _), episode in episodes.items():
        head = str(episode.get("air_date") or "")[:4]
        if head.isdigit() and len(head) == 4:
            found.setdefault(season, set()).add(int(head))
    return {season: frozenset(years) for season, years in found.items()}


def _is_of_another(
    show_dir: Path, file: Path, season: int | None, year: int, aired: Mapping[int, Collection[int]], doubts: bool
) -> bool:
    """Whether what brought one file of a show's folder states another show's year.

    Args:
        show_dir: The show's folder.
        file: The file, under it.
        season: The season its name says.
        year: The show's year.
        aired: The years each season aired in.
        doubts: What to answer of a later season nothing dates.

    Returns:
        ``True`` when the nearest name that states a year states neither the show's nor its season's.
    """
    title = _split_year(show_dir.name)[0]
    for name in reversed(file.relative_to(show_dir).parts):
        if SEASON_DIR_RE.match(name) is not None:
            continue
        stated = stated_show_year(name)
        if stated is None or str(stated) in title:
            continue
        dated = aired.get(season, ()) if season is not None else ()
        if not all(years_part(stated, one) for one in (year, *dated)):
            return False
        return doubts or bool(dated) or stated < year or season is None or season <= 1
    return False


def of_another_show(
    show_dir: Path,
    files: Iterable[Path],
    year: int | None,
    aired: Mapping[int, Collection[int]],
    *,
    doubts: bool = True,
) -> Iterator[Path]:
    """The files of a show's folder that name another show of the same title: « Doctor.Who.2023 » in that of 2005.

    A release may also state the year its SEASON aired (« Show.2025.S03E01 » of a show begun in 2022): that year is the
    show's own. Of a later season nothing dates, a later year may be either: *doubts* says which way it goes.

    Args:
        show_dir: The show's folder.
        files: The files looked at, under it.
        year: The show's year; ``None`` when it is not known, and nothing then contradicts it.
        aired: The years each season aired in (:func:`aired_years`).
        doubts: Whether a doubt counts as another show, as it must before anything is replaced or named.

    Yields:
        Those that are not this show's.
    """
    from personalscraper.scraper.episode_manager import _extract_season_episode  # noqa: PLC0415 — it imports this module

    if year is None:
        return
    for file in files:
        if _is_of_another(show_dir, file, _extract_season_episode(file.name)[0], year, aired, doubts):
            yield file

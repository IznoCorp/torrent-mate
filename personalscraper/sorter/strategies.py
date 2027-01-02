"""Sorting strategies for placing media items into destination directories.

Each strategy determines the target subdirectory based on media type:
- MovieStrategy: {dirname}/Title (Year)/
- TVShowStrategy: {dirname}/Show Name/
- DefaultStrategy: type-specific directory ({dirname}/)

Strategies use fuzzy matching to find existing folders and prevent duplicates.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from pathlib import Path

from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import find_by_file_type, staging_path
from personalscraper.core.media_types import FileType
from personalscraper.logger import get_logger
from personalscraper.namesakes import YEAR_TOLERANCE, stated_years, years_apart, years_of_folder
from personalscraper.nfo_utils import parse_title_year
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.matcher import find_matching_directory

_log = get_logger("sorter.strategies")


#: The country a show's folder states, as the providers write it.
_COUNTRY = re.compile(r"\([A-Z]{2}\)")

#: Tells of a staged folder whether it holds another work than the item sorted, by the ids both were grabbed for:
#: the mark that names the item's own folder then, ``""`` when it holds the same work, ``None`` when nothing says.
type OtherWork = Callable[[Path], str | None]


def _by_ids(candidates: Iterable[Path], other_work: OtherWork | None) -> tuple[list[Path], str | None, bool]:
    """Leave out the staged folders known to hold another work, and all but those known to hold the item's.

    Args:
        candidates: The staged folders of the category.
        other_work: What tells it; ``None`` when no grab is recorded.

    Returns:
        The others, the item's own mark when one was left out, and whether those left are known to be its work's.
    """
    kept: list[Path] = []
    same: list[Path] = []
    mark: str | None = None
    for candidate in candidates:
        said = None if other_work is None else other_work(candidate)
        if said is None:
            kept.append(candidate)
        elif not said:
            same.append(candidate)
        else:
            mark = said
    return same or kept, mark, bool(same)


def _own_folder(category: Path, name: str, mark: str | None) -> Path:
    """The folder of a work no staged folder holds.

    Args:
        category: The category's folder.
        name: The name it bears.
        mark: What names it when that name is another work's (« tvdb-76156 »); ``None`` when it is free.

    Returns:
        The folder.
    """
    folder = category / name
    return category / f"{name} [{mark}]" if mark is not None and folder.exists() else folder


class SortingStrategy(ABC):
    """Base class for sorting strategies.

    Each strategy computes a destination path for a media item based on
    its cleaned name and the staging directory structure.
    """

    @abstractmethod
    def get_destination(
        self,
        name: str,
        staging_dir: Path,
        cleaner: NameCleaner,
        config: Config,
        *,
        other_work: OtherWork | None = None,
    ) -> Path:
        """Compute the destination path for a media item.

        Args:
            name: Raw filename or directory name of the item being sorted.
            staging_dir: Root staging directory (staging/).
            cleaner: NameCleaner for title/year extraction.
            config: Loaded Config instance for staging_dirs lookup.
            other_work: Tells the staged folders another grabbed work holds.

        Returns:
            The destination Path where the item should be moved.
        """


class MovieStrategy(SortingStrategy):
    """Place movies in {dirname}/Title (Year)/ subfolders.

    Uses fuzzy matching to find existing movie folders and prevent
    duplicates. If a match is found, returns the existing folder.
    Otherwise creates a new folder named 'Title (Year)' or 'Title'.
    Another part of the film's saga is no match, however alike the names
    (:mod:`personalscraper.namesakes`).
    """

    def get_destination(
        self,
        name: str,
        staging_dir: Path,
        cleaner: NameCleaner,
        config: Config,
        *,
        other_work: OtherWork | None = None,
    ) -> Path:
        """Return {dirname}/Title (Year)/ or existing matching folder.

        Args:
            name: Raw movie filename or directory name.
            staging_dir: Root staging directory.
            cleaner: NameCleaner for title/year extraction.
            config: Loaded Config instance for staging_dirs lookup.
            other_work: Tells the staged folders another grabbed work holds.

        Returns:
            Destination path inside the movies staging directory.
        """
        entry = find_by_file_type(config, FileType.MOVIE)
        movies_dir = staging_path(config, entry)
        clean_name = cleaner.clean_for_folder(name)
        mark: str | None = None

        # Check for existing matching folder
        if movies_dir.is_dir():
            # A hidden folder is a parked or staged copy (``.tmp_sort_old_*``, ``.ingest_tmp_*``), never a film
            # to sort onto; a cleaned folder name never starts with a dot, so no film is lost from the match.
            candidates, mark, known = _by_ids(
                (d for d in movies_dir.iterdir() if d.is_dir() and not d.name.startswith(".")), other_work
            )
            years = {
                d: parse_title_year(d.name)[1]
                for d in candidates
                if find_matching_directory(clean_name, [d], respect_year=True, fuzzy_config=config.fuzzy_match)
            }
            if not known and len(set(years.values())) > 1:
                # Several films of one title: only the very year the release states, or leaves out, tells its own.
                stated = parse_title_year(clean_name)[1]
                candidates = [d for d, year in years.items() if year == stated]
            match = find_matching_directory(clean_name, candidates, respect_year=True, fuzzy_config=config.fuzzy_match)
            if match is not None:
                return match

        return _own_folder(movies_dir, clean_name, mark)


class TVShowStrategy(SortingStrategy):
    """Place TV shows in {dirname}/Show Name/ subfolders.

    Sort creates folders WITHOUT year (e.g. 'Shrinking/', not 'Shrinking (2023)/');
    year is added after API matching in the scraping step. Uses fuzzy matching
    to merge new episodes into existing show folders.

    Two shows of one title never share a folder: a release that states another
    year than the staged folder of its title goes into 'Show Name (Year)/', and
    one that states none, met by the folders of several, into 'Show Name/'. That
    other year may be the season's own ('Top.Chef.2025.S16E01' of a show begun in
    2010): the sort has no air dates, so the release waits apart, and the scrape,
    which has them, puts it into its show's folder. What both were grabbed for
    comes before any year.
    """

    def get_destination(
        self,
        name: str,
        staging_dir: Path,
        cleaner: NameCleaner,
        config: Config,
        *,
        other_work: OtherWork | None = None,
    ) -> Path:
        """Return {dirname}/Show Name/ or existing matching folder.

        Args:
            name: Raw TV show filename or directory name.
            staging_dir: Root staging directory.
            cleaner: NameCleaner for title extraction.
            config: Loaded Config instance for staging_dirs lookup.
            other_work: Tells the staged folders another grabbed work holds.

        Returns:
            Destination path inside the TV shows staging directory.
        """
        entry = find_by_file_type(config, FileType.TVSHOW)
        tvshows_dir = staging_path(config, entry)

        # Extract show name without season/episode info and without year.
        # Sort creates "Show Name/"; the scraping step renames to "Show Name (Year)/".
        cleaned = cleaner.clean(name)
        # Remove season/episode suffix to get just the show name
        # clean() returns "Show S01E04" or "Show S03" — we want just "Show"
        parts = cleaned.split()
        show_parts = []
        for part in parts:
            # Stop at season/episode marker
            if part.upper().startswith("S") and len(part) >= 3 and part[1:].replace("E", "").isdigit():
                break
            show_parts.append(part)
        show_name = " ".join(show_parts) if show_parts else cleaned
        # The country tells two shows apart (« The Office (US) »): kept as the providers write it.
        country = cleaner.country(name)
        if country is not None and not show_name.endswith(")"):
            show_name = f"{show_name} {country}"

        stated = stated_years(name)
        if stated is not None and str(stated[0]) in show_name:
            stated = None  # a word of the title, whatever else it looks like
        if not tvshows_dir.is_dir():
            return tvshows_dir / show_name

        # A folder that states another country, or none, holds another show or one nobody told yet: the scrape
        # names both by their provider's title and joins them when their ids are the same.
        country_said = _COUNTRY.search(show_name)
        alike = [
            d
            for d in tvshows_dir.iterdir()
            if d.is_dir()
            and ((said := _COUNTRY.search(d.name)) and said[0]) == (country_said and country_said[0])
            and find_matching_directory(show_name, [d], respect_year=False, fuzzy_config=config.fuzzy_match)
        ]
        candidates, mark, known = _by_ids(alike, other_work)
        years = {d: years_of_folder(d) for d in candidates}
        parted = False
        if known:
            pass  # they were grabbed for one show: a year either states is its season's, or an error
        elif stated is not None:
            same = [d for d in candidates if any(not years_apart(one, stated) for one in years[d])]
            silent = [d for d in candidates if not years[d]]
            parted = len(same) + len(silent) < len(candidates)
            candidates = same or silent
        elif _hold_several_shows(years.values()):
            # Which of them the release means is not said: it goes under the bare name, and the scrape says.
            candidates = [d for d in candidates if not years[d]]
        match = find_matching_directory(show_name, candidates, respect_year=False, fuzzy_config=config.fuzzy_match)
        if match is not None:
            return match
        return _own_folder(tvshows_dir, f"{show_name} ({stated[0]})" if stated and parted else show_name, mark)


def _hold_several_shows(years: Iterable[frozenset[tuple[int, int]]]) -> bool:
    """Whether the staged folders of one title state the years of several shows.

    Args:
        years: What each states (:func:`~personalscraper.namesakes.years_of_folder`).

    Returns:
        ``True`` when two of those years are too far apart to be one show's.
    """
    stated = {first for one in years for first, _ in one}
    return bool(stated) and max(stated) - min(stated) > YEAR_TOLERANCE


class DefaultStrategy(SortingStrategy):
    """Place items in their type-specific directory (flat).

    Used for ebooks, audio, apps, and other types.
    """

    def __init__(self, file_type: FileType) -> None:
        """Initialize with the target file type.

        Args:
            file_type: The FileType determining the destination directory.
        """
        self.file_type = file_type

    def get_destination(
        self,
        name: str,
        staging_dir: Path,
        cleaner: NameCleaner,
        config: Config,
        *,
        other_work: OtherWork | None = None,
    ) -> Path:
        """Return the type-specific directory path.

        Args:
            name: Raw filename or directory name (unused for default strategy).
            staging_dir: Root staging directory.
            cleaner: NameCleaner (unused for default strategy).
            config: Loaded Config instance for staging_dirs lookup.
            other_work: Tells the staged folders another grabbed work holds.

        Returns:
            The type-specific directory path.
        """
        try:
            entry = find_by_file_type(config, self.file_type)
        except KeyError:
            # Warn operator: this file_type has no dedicated staging dir.
            # Log available types so the config gap is immediately actionable.
            available = [e.file_type for e in config.staging_dirs if e.file_type is not None]
            _log.warning(
                "sort_no_staging_entry",
                file_type=self.file_type.value,
                available=available,
            )
            entry = find_by_file_type(config, FileType.OTHER)
        return staging_path(config, entry)

"""What the scrape and its repair leave under its own name: a file that says it is another work's.

A file named as an episode, or as the film, of a folder is filed as it: over the real one when the library holds it.
So a name that contradicts the folder's work is not given that work's; the file stays where it is, is said, and a
person tells what it is.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from personalscraper.core.media_types import VIDEO_EXTENSIONS, in_trailers_folder, is_sample_path
from personalscraper.logger import get_logger
from personalscraper.namesakes import aired_years, of_another_show
from personalscraper.naming_patterns import season_number_from_dir
from personalscraper.nfo_utils import parse_title_year, read_episode_nfo_roots
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.scraper._shared import ScrapeResult

log = get_logger("scraper")


def say_names_another(folder: Path, files: Iterable[Path], reasons: list[StepReason] | None) -> None:
    """Say which files of a folder name another work, once for the same ones.

    Args:
        folder: The work's folder.
        files: Them.
        reasons: What the step says of the work, if anything listens.
    """
    names = sorted({one.name for one in files})
    if not names:
        return
    log.warning("file_names_another_work", folder=folder.name, files=names)
    said = StepReason(StepReasonCode.SCRAPE_NAMES_ANOTHER, {"files": list(names)})
    if reasons is not None and said not in reasons:
        reasons.append(said)


def names_only_another_show(
    show_dir: Path, year: int | None, episodes: Mapping[tuple[int, int], Mapping[str, Any]]
) -> bool:
    """Whether every video of a folder states a year the show a grab names for it cannot explain.

    Args:
        show_dir: The show's folder.
        year: The year of the show named.
        episodes: That show's episodes, as the provider dates them.

    Returns:
        ``True`` when each states a year before the show, or one its dated season did not air in; ``False`` for a
        season nothing dates, and for a folder with no video.
    """
    videos = {
        one
        for one in show_dir.rglob("*")
        if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        and one.is_file()
        and not in_trailers_folder(show_dir, one)
        and not is_sample_path(show_dir, one)
    }
    return bool(videos) and videos == set(of_another_show(show_dir, videos, year, aired_years(episodes), doubts=False))


def left_for_another_show(
    show_dir: Path,
    files: Iterable[Path],
    episodes: Mapping[tuple[int, int], Mapping[str, Any]] | None,
    reasons: list[StepReason] | None,
) -> set[Path]:
    """The files of a show already identified that state another show's year, said.

    Args:
        show_dir: The show's folder, its sheet in it.
        files: The files the repair is about to name, move or replace an episode with.
        episodes: The provider's episodes, when they were read; ``None`` reads the dates of the episodes in place.
        reasons: What the step says of the show, if anything listens.

    Returns:
        Them, to leave as they are.
    """
    aired = _aired_in_place(show_dir) if episodes is None else aired_years(episodes)
    foreign = set(of_another_show(show_dir, files, _year_of(show_dir), aired))
    say_names_another(show_dir, foreign, reasons)
    return foreign


def _year_of(show_dir: Path) -> int | None:
    """The year of the show a folder was identified as: its sheet's, else the one its name ends with.

    Args:
        show_dir: The show's folder.

    Returns:
        The year, or ``None`` when neither says one.
    """
    try:
        root = ET.parse(show_dir / "tvshow.nfo").getroot()  # trusted NFO we wrote
    except (ET.ParseError, OSError, ValueError, LookupError):
        return parse_title_year(show_dir.name)[1]
    said = (root.findtext("year") or root.findtext("premiered") or "").strip()[:4]
    return int(said) if said.isdigit() and len(said) == 4 else parse_title_year(show_dir.name)[1]


def _aired_in_place(show_dir: Path) -> dict[int, Collection[int]]:
    """The years the seasons in place aired in, as their episodes' sheets say.

    Args:
        show_dir: The show's folder.

    Returns:
        By season, the years; a season whose sheets date nothing is absent.
    """
    episodes: dict[tuple[int, int], dict[str, Any]] = {}
    for season_dir in show_dir.iterdir():
        season = season_number_from_dir(season_dir.name) if season_dir.is_dir() else None
        if season is None:
            continue
        for index, sheet in enumerate(sorted(season_dir.glob("*.nfo"))):
            try:
                roots = read_episode_nfo_roots(sheet)
            except (ET.ParseError, OSError, ValueError, LookupError):
                continue  # it dates nothing
            for root in roots:
                episodes[(season, index)] = {"air_date": (root.findtext("aired") or "").strip()}
    return dict(aired_years(episodes))


def refuse_another_film(
    movie_dir: Path, video: Path | None, titles: tuple[str | None, ...], year: int | None, result: ScrapeResult
) -> bool:
    """Refuse to name a staged video as a film its own name contradicts (``Kill.Bill.Vol.2`` as the first volume).

    Args:
        movie_dir: The film's folder.
        video: The video that would be named, if one was found.
        titles: Every title known of the film matched.
        year: Its year.
        result: The scrape's result, given the error and its reason.

    Returns:
        Whether it is refused.
    """
    from personalscraper.acquire._filters import other_film_named  # noqa: PLC0415 — the sequel rule

    if video is None:
        return False
    named = other_film_named(video.name, titles, year)
    if named is None:
        return False
    say_names_another(movie_dir, [video], result.reasons)
    result.error = f"The video names another film: {named}"
    result.code = StepReasonCode.SCRAPE_NAMES_ANOTHER
    result.refusal = StepReason(result.code, {"name": movie_dir.name, "files": [video.name]})
    return True

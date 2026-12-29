"""What a medium's folder lacks: the one rule of its images and its episode sheets, read on the disk.

The same reasons a scrape gives of what it could not put in place (their ``part``, ``season`` and ``episode``), without
the cause: the folder does not say why an image is not there. The medium's sheet, the retry and the rescrape read it.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from personalscraper.core.image_file import ImageState
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.naming_patterns import SEASON_DIR_RE, season_number_from_dir
from personalscraper.reports.reasons import MissingPart, ReasonParam, StepReason, StepReasonCode
from personalscraper.scraper.episode_manager import episode_name_span
from personalscraper.scraper.held_images import best_of, episode_sheets, held_state, images_of_season, season_posters

__all__ = ["CODES", "images_to_repair", "lacks_of_folder"]

#: The reason of each state that is no real image.
CODES = {
    ImageState.ABSENT: StepReasonCode.SCRAPE_IMAGE_MISSING,
    ImageState.BROKEN: StepReasonCode.SCRAPE_IMAGE_MISSING,
    ImageState.STAND_IN: StepReasonCode.SCRAPE_IMAGE_STAND_IN,
    ImageState.UNREAD: StepReasonCode.SCRAPE_IMAGE_UNREAD,
}


def lacks_of_folder(
    folder: Path, *, show: bool, judge: Callable[[Path], ImageState] | None = None
) -> tuple[StepReason, ...]:
    """Say what one folder lacks.

    Args:
        folder: The medium's.
        show: Whether it is a show's.
        judge: Judges an image, ``None`` reads each by its structure.

    Returns:
        What it lacks.

    Raises:
        OSError: It, or one of its seasons, could not be listed.
    """
    entries = sorted(folder.iterdir())
    lacks: list[StepReason] = []
    for part in (MissingPart.POSTER, MissingPart.LANDSCAPE):
        _add(lacks, folder, part, held_state(folder, part, judge=judge))
    if not show:
        return tuple(lacks)
    for season_dir in entries:
        if not SEASON_DIR_RE.match(season_dir.name) or not season_dir.is_dir():
            continue
        season = season_number_from_dir(season_dir.name)
        if season is None:
            continue
        _add(
            lacks,
            folder,
            MissingPart.SEASON_POSTER,
            best_of(season_posters(folder, season), judge=judge)[1],
            season=season,
        )
        lacks += _episode_lacks(folder, season_dir, season, judge)
    return tuple(lacks)


def images_to_repair(folder: Path, *, show: bool) -> tuple[StepReason, ...]:
    """The images of a folder a repair asks for: absent, broken, or an image of the video standing in for the real one.

    Args:
        folder: The medium's.
        show: Whether it is a show's.

    Returns:
        One reason an image; one nothing could judge may be a real one, and is left alone.

    Raises:
        OSError: It, or one of its seasons, could not be listed.
    """
    return tuple(
        one
        for one in lacks_of_folder(folder, show=show)
        if one.code is not StepReasonCode.SCRAPE_IMAGE_UNREAD and one.params["part"] != MissingPart.EPISODE_NFO
    )


def _episode_lacks(
    folder: Path, season_dir: Path, season: int, judge: Callable[[Path], ImageState] | None
) -> list[StepReason]:
    """Read one season's folder: its images are judged and found as the scraper's repair does, its sheets by name.

    Args:
        folder: The show's folder.
        season_dir: The season's.
        season: Its number.
        judge: Judges an image, ``None`` reads each by its structure.

    Returns:
        The images and the sheets its episodes lack.

    Raises:
        OSError: It could not be listed.
    """
    entries = list(season_dir.iterdir())
    names = {entry.name for entry in entries}
    images = images_of_season(entries)
    lacks: list[StepReason] = []
    for name in sorted(names):
        video = Path(name)
        if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS or is_trailer_filename(name):
            continue
        span = episode_name_span(name)
        if span is None:
            continue
        state = best_of(images.get(span, []), judge=judge)[1]
        _add(lacks, folder, MissingPart.EPISODE_IMAGE, state, season=season, episode=span[1])
        if not episode_sheets(entries, name):
            _add(lacks, folder, MissingPart.EPISODE_NFO, ImageState.ABSENT, season=season, episode=span[1])
    return lacks


def _add(
    lacks: list[StepReason],
    folder: Path,
    part: MissingPart,
    state: ImageState | None,
    *,
    season: int | None = None,
    episode: int | None = None,
) -> None:
    """Add what is at a place, when it is no real image.

    Args:
        lacks: Receives the reason.
        folder: The medium's folder.
        part: What goes there.
        state: What is there; ``None`` when there is nothing it would be of.
        season: Its season, if any.
        episode: Its episode, if any.
    """
    code = CODES.get(state) if state is not None else None
    if code is None:
        return
    facts: dict[str, ReasonParam] = {"name": folder.name, "part": part.value}
    if season is not None:
        facts["season"] = season
    if episode is not None:
        facts["episode"] = episode
    lacks.append(StepReason(code, facts))

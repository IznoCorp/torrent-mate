"""What a filed medium's folder still lacks: read on the disk, so that a repair clears it by itself.

The same reasons a scrape gives of what it could not put in place (their ``part``, ``season`` and ``episode``), without
the cause: the folder does not say why an image is not there.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from personalscraper.app.library.listing import resolve_media_folder
from personalscraper.core.image_file import ImageState
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, season_number_from_dir
from personalscraper.reports.reasons import MissingPart, ReasonParam, StepReason, StepReasonCode
from personalscraper.scraper.episode_manager import episode_name_span
from personalscraper.scraper.held_images import best_of, held_state, images_of_season, season_posters

__all__ = ["folder_lacks", "lacks_of_folder", "still_lacking"]

log = get_logger("app.library.lacks")

_NUMBERS = ("season", "episode")
_CODES = {
    ImageState.ABSENT: StepReasonCode.SCRAPE_IMAGE_MISSING,
    ImageState.BROKEN: StepReasonCode.SCRAPE_IMAGE_MISSING,
    ImageState.STAND_IN: StepReasonCode.SCRAPE_IMAGE_STAND_IN,
    ImageState.UNREAD: StepReasonCode.SCRAPE_IMAGE_UNREAD,
}


def folder_lacks(
    mounted: Sequence[tuple[str, str]],
    kind: Literal["movie", "show"],
    judge: Callable[[Path], ImageState] | None = None,
) -> tuple[StepReason, ...] | None:
    """Say what the first folder of a medium that can be read lacks.

    Args:
        mounted: The medium's media folders, ``(mount path, folder)``, on mounted disks.
        kind: ``"movie"`` or ``"show"``.
        judge: Judges an image; ``None`` reads each by its structure.

    Returns:
        One reason for each image or episode sheet that is not there, or that nothing could judge; empty when all is;
        ``None`` when no folder could be read: nothing is then known of what it lacks.
    """
    for mount_path, folder in mounted:
        resolved = resolve_media_folder(mount_path, folder)
        if resolved is None:
            continue
        try:
            return lacks_of_folder(resolved[1], show=kind == "show", judge=judge)
        except OSError as exc:
            # A disk gone between the index and the read says nothing: the next folder may.
            log.info("library.lacks_unread", folder=folder, error=type(exc).__name__)
    return None


def lacks_of_folder(
    folder: Path, *, show: bool, judge: Callable[[Path], ImageState] | None = None
) -> tuple[StepReason, ...]:
    """Say what one folder lacks.

    Args:
        folder: The medium's.
        show: Whether it is a show's.
        judge: Judges an image, as :func:`folder_lacks` takes it.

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


def still_lacking(said: Sequence[StepReason], folder: Path) -> tuple[StepReason, ...]:
    """Keep of what a scrape said was missing what a folder still lacks, once the medium is filed there.

    The library may hold what the scrape did not find: the filing keeps it.

    Args:
        said: What the scrape said.
        folder: The medium's library folder.

    Returns:
        The reasons that still hold, each saying what is there now; those that name no part are kept as they are, and
        so are all of them when the folder cannot be read.
    """
    kept: list[StepReason] = []
    for one in said:
        season, episode = (value if isinstance(value := one.params.get(key), int) else None for key in _NUMBERS)
        try:
            part = MissingPart(str(one.params.get("part")))
            state = held_state(folder, part, season, episode)
        except ValueError:
            kept.append(one)
            continue
        except OSError as exc:
            log.warning("library.lacks_unread", folder=folder.name, error=type(exc).__name__)
            return tuple(said)
        code = _CODES.get(state) if state is not None else None
        if code is not None:
            kept.append(StepReason(one.code if part is MissingPart.EPISODE_NFO else code, one.params))
    return tuple(kept)


def _episode_lacks(
    folder: Path, season_dir: Path, season: int, judge: Callable[[Path], ImageState] | None
) -> list[StepReason]:
    """Read one season's folder: its images are judged and found as the scraper's repair does, its sheets by name.

    Args:
        folder: The show's folder.
        season_dir: The season's.
        season: Its number.
        judge: Judges an image, as :func:`folder_lacks` takes it.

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
        if f"{video.stem}.nfo" not in names:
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
    code = _CODES.get(state) if state is not None else None
    if code is None:
        return
    facts: dict[str, ReasonParam] = {"name": folder.name, "part": part.value}
    if season is not None:
        facts["season"] = season
    if episode is not None:
        facts["episode"] = episode
    lacks.append(StepReason(code, facts))

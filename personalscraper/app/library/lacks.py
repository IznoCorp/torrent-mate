"""What a filed medium's folder still lacks: read on the disk, so that a repair clears it by itself.

The same reasons a scrape gives of what it could not put in place (their ``part``, ``season`` and ``episode``), without
the cause: the folder does not say why an image is not there.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from personalscraper.app.library.listing import resolve_media_folder
from personalscraper.core.artwork_naming import artwork_inventory
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS, SEASON_DIR_RE, season_number_from_dir
from personalscraper.reports.reasons import MissingPart, ReasonParam, StepReason, StepReasonCode
from personalscraper.scraper.episode_manager import episode_name_span

__all__ = ["folder_lacks"]

log = get_logger("app.library.lacks")

_CODES = {
    ImageState.ABSENT: StepReasonCode.SCRAPE_IMAGE_MISSING,
    ImageState.BROKEN: StepReasonCode.SCRAPE_IMAGE_MISSING,
    ImageState.STAND_IN: StepReasonCode.SCRAPE_IMAGE_STAND_IN,
}


def folder_lacks(
    mounted: Sequence[tuple[str, str]],
    kind: Literal["movie", "show"],
    judge: Callable[[Path], ImageState] | None = None,
) -> tuple[StepReason, ...]:
    """Say what the first folder of a medium that can be read lacks.

    Args:
        mounted: The medium's media folders, ``(mount path, folder)``, on mounted disks.
        kind: ``"movie"`` or ``"show"``.
        judge: Judges an image; ``None`` decodes the medium's own and reads the start of its seasons'.

    Returns:
        One reason for each image or episode sheet that is not there; empty when all is, or nothing can be read.
    """
    for mount_path, folder in mounted:
        resolved = resolve_media_folder(mount_path, folder)
        if resolved is None:
            continue
        try:
            return tuple(_lacks_of(resolved[1], show=kind == "show", judge=judge))
        except OSError as exc:
            # A disk gone between the index and the read says nothing: the next folder may.
            log.info("library.lacks_unread", folder=folder, error=type(exc).__name__)
    return ()


def _lacks_of(folder: Path, *, show: bool, judge: Callable[[Path], ImageState] | None = None) -> list[StepReason]:
    """Read one folder.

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
    held = artwork_inventory(folder)
    lacks: list[StepReason] = []
    for part, name in ((MissingPart.POSTER, held["poster"]), (MissingPart.LANDSCAPE, held["landscape"])):
        _add(lacks, folder, part, ImageState.ABSENT if name is None else (judge or image_state)(folder / name))
    if not show:
        return lacks
    names = {entry.name for entry in entries}
    for season_dir in entries:
        if not SEASON_DIR_RE.match(season_dir.name) or not season_dir.is_dir():
            continue
        season = season_number_from_dir(season_dir.name)
        if season is None:
            continue
        # The specials have no poster of their own: none is looked for.
        poster = PATTERNS.format("season_poster", Season=season)
        if season != 0:
            state = ImageState.ABSENT
            if poster in names:
                state = judge(folder / poster) if judge else image_state(folder / poster, whole=False)
            _add(lacks, folder, MissingPart.SEASON_POSTER, state, season=season)
        lacks += _episode_lacks(folder, season_dir, season)
    return lacks


def _episode_lacks(folder: Path, season_dir: Path, season: int) -> list[StepReason]:
    """Read one season's folder, by its names alone.

    Args:
        folder: The show's folder.
        season_dir: The season's.
        season: Its number.

    Returns:
        The images and the sheets its episodes lack.

    Raises:
        OSError: It could not be listed.
    """
    names = {entry.name for entry in season_dir.iterdir()}
    lacks: list[StepReason] = []
    for name in sorted(names):
        video = Path(name)
        if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS or is_trailer_filename(name):
            continue
        span = episode_name_span(name)
        if span is None:
            continue
        if f"{video.stem}-thumb.jpg" not in names:
            _add(lacks, folder, MissingPart.EPISODE_IMAGE, ImageState.ABSENT, season=season, episode=span[1])
        if f"{video.stem}.nfo" not in names:
            _add(lacks, folder, MissingPart.EPISODE_NFO, ImageState.ABSENT, season=season, episode=span[1])
    return lacks


def _add(
    lacks: list[StepReason],
    folder: Path,
    part: MissingPart,
    state: ImageState,
    *,
    season: int | None = None,
    episode: int | None = None,
) -> None:
    """Add what is at a place, when it is no real image.

    Args:
        lacks: Receives the reason.
        folder: The medium's folder.
        part: What goes there.
        state: What is there.
        season: Its season, if any.
        episode: Its episode, if any.
    """
    code = _CODES.get(state)
    if code is None:
        return
    facts: dict[str, ReasonParam] = {"name": folder.name, "part": part.value}
    if season is not None:
        facts["season"] = season
    if episode is not None:
        facts["episode"] = episode
    lacks.append(StepReason(code, facts))

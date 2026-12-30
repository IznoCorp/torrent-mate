"""The videos at a film folder's root, and the video's rename: what the scrape may remove or write over (R-1).

A second video at a film's root is removed only after this pass merged two staged folders whose NFO ids
were read and equal, each holding exactly one root video before the merge (``ScrapeResult.merged_one_onto_one``),
and never a part file (``CD1``/``CD2``, ``part1``), nor for a newer one much shorter than it: only then is it the
same film twice, of which the operator keeps the latest download. Otherwise every root
video stays, the video is not renamed, and the scrape says why. The video's rename never writes over a
file that is already there.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_sample_filename, is_trailer_filename
from personalscraper.core.video_length import outlasted_short_of, played_minutes, video_minutes
from personalscraper.core.whole_work import doubt_of
from personalscraper.indexer.destructive_journal import OP_DELETE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import is_merge_landing
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.scraper._shared import ScrapeResult

log = get_logger("scraper")

#: A part of a film split over several files: ``CD1``, ``part2``, ``pt.1``, ``Disc 2``.
PART_RE = re.compile(r"(?<![a-z])(?:cd|dis[ck]|part|pt)[ ._-]*\d{1,2}(?!\d)", re.IGNORECASE)

#: What the destructive journal says of a root video removed after a proven merge.
_DUPLICATE_DETAIL = "older root video removed after a proven merge"


def root_feature_videos(movie_dir: Path) -> list[Path]:
    """The videos at the film's root that are not its trailer, a sample, or a hidden file.

    A hidden name (an AppleDouble ``._`` sidecar, a ``.merging-`` landing) is no video of the film, as
    ``_find_video_file`` reads it: counted, the newest such file would be kept and the film removed.

    Args:
        movie_dir: The film's folder.

    Returns:
        Them, sorted by name.

    Raises:
        OSError: The folder could not be listed.
    """
    return sorted(
        entry
        for entry in movie_dir.iterdir()
        if entry.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        and not entry.name.startswith(".")
        and not is_sample_filename(entry.name)
        and not is_trailer_filename(entry.name)
        and entry.is_file()
    )


def _say_root_landings(movie_dir: Path) -> None:
    """Say each merge landing among the film's root videos: never one of its videos, so never removed (wave 3, W3).

    An interrupted merge's ``.merging-`` landing may hold the only copy; :func:`root_feature_videos` already
    leaves it out, this names it in the log. A listing that fails here says nothing more: the caller's own
    listing has just been read. A landing whose kind cannot be read is said as unlisted. Nothing here raises.

    Args:
        movie_dir: The film's folder.
    """
    try:
        entries = sorted(movie_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        if (
            entry.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS
            or is_trailer_filename(entry.name)
            or not is_merge_landing(entry)
        ):
            continue
        try:
            is_file = entry.is_file()
        except OSError:
            # An entry whose kind cannot be read is said as unlisted: never removed, nothing raised.
            log.warning("movie_merge_landing_kept", filename=entry.name, parent=movie_dir.name, landing="unlisted")
            continue
        if is_file:
            log.warning("movie_merge_landing_kept", filename=entry.name, parent=movie_dir.name)


def settle_root_videos(
    movie_dir: Path,
    result: ScrapeResult,
    *,
    staged: bool,
    journal: DestructionPort,
    dry_run: bool,
) -> bool:
    """Leave the film's root with one video when that is proven safe, and say whether it has one.

    With two root videos, the older is removed, journaled first, only when this pass merged one root
    video onto the one the folder held, ids proven (``result.merged_one_onto_one``), the folder is staged,
    neither is a part file, both modification times were read and the newer is whole beside the older
    (:func:`~personalscraper.core.whole_work.doubt_of`). Otherwise all stay, with
    ``SCRAPE_ROOT_VIDEOS_KEPT``.

    Args:
        movie_dir: The film's folder.
        result: The scrape's result: read for ``merged_one_onto_one``, given the reasons.
        staged: Whether the folder is in the staging (never a library folder).
        journal: The destructive journal each removal is recorded in.
        dry_run: Remove nothing; log what would go.

    Returns:
        Whether the root holds at most one video now, so the video may be renamed.
    """
    try:
        videos = root_feature_videos(movie_dir)
    except OSError as exc:
        log.warning("movie_root_videos_unlisted", directory=movie_dir.name, error=str(exc))
        result.reasons.append(StepReason(StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT, {"count": 0}))
        return False
    _say_root_landings(movie_dir)
    if len(videos) <= 1:
        return True
    newest = _newest(videos) if result.merged_one_onto_one and staged and len(videos) == 2 else None
    if newest is not None and any(
        doubt_of(played_minutes(newest), video_minutes(video)) or outlasted_short_of(newest, video)
        for video in videos
        if video != newest
    ):
        newest = None  # a bonus, or one disc of two, of the same ids: the longer one may be the only whole copy
    if newest is None or any(PART_RE.search(video.stem) for video in videos):
        log.warning("movie_root_videos_kept", directory=movie_dir.name, files=[video.name for video in videos])
        result.reasons.append(StepReason(StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT, {"count": len(videos)}))
        return False
    from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports the scraper

    left = 1
    for video in videos:
        if video == newest:
            continue
        if dry_run:
            log.info("movie_video_orphan_would_remove", filename=video.name, parent=movie_dir.name)
            continue
        try:
            journaled(journal, op=OP_DELETE, path=video, actor="scrape", detail=_DUPLICATE_DETAIL, act=video.unlink)
            log.info("movie_video_orphan_removed", filename=video.name, parent=movie_dir.name)
        except OSError as exc:
            left += 1
            log.warning("movie_video_orphan_remove_failed", filename=video.name, parent=movie_dir.name, error=str(exc))
            result.warnings.append(f"Orphan video not removed: {video.name}: {exc}")
            result.reasons.append(
                StepReason(
                    StepReasonCode.SCRAPE_ORPHAN_VIDEO_KEPT, {"file": video.name, "errorClass": type(exc).__name__}
                )
            )
    return left == 1 or dry_run


def _newest(videos: list[Path]) -> Path | None:
    """The most recently modified video, the latest download; ``None`` when a time cannot be read.

    Args:
        videos: The root videos.

    Returns:
        The newest (size breaks a tie), or ``None``: an unread time proves no order.
    """
    try:
        stats = {video: video.stat() for video in videos}
    except OSError as exc:
        log.warning("movie_root_videos_unstated", error=str(exc))
        return None
    return max(videos, key=lambda video: (stats[video].st_mtime, stats[video].st_size))


def rename_video(video_file: Path, new_video: Path, result: ScrapeResult) -> Path:
    """Rename the film's video to its canonical name, never over a file already there.

    The same file under another case (a case-insensitive volume) is renamed; any other file holding the
    name, or one that cannot be told apart, refuses the rename with ``SCRAPE_VIDEO_RENAME_FAILED``.

    Args:
        video_file: The video.
        new_video: Its canonical path.
        result: The scrape's result, given the refusal.

    Returns:
        The video's path after the call.
    """
    try:
        if new_video.exists() or new_video.is_symlink():
            if not new_video.samefile(video_file):
                raise FileExistsError(f"canonical video name already taken: {new_video.name}")
        video_file.rename(new_video)
    except OSError as exc:
        log.warning(
            "movie_video_rename_failed",
            source=video_file.name,
            dest=new_video.name,
            directory=new_video.parent.name,
            error=str(exc),
        )
        result.warnings.append(f"Video rename failed: {video_file.name}: {exc}")
        result.reasons.append(
            StepReason(
                StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED, {"file": video_file.name, "errorClass": type(exc).__name__}
            )
        )
        return video_file
    log.info("movie_video_renamed", source=video_file.name, dest=new_video.name)
    return new_video

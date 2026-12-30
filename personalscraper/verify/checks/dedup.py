"""No-duplicate-videos check (DISPATCH stage, movie-only).

TV shows are EXEMPT (multi-file seasons by design), so this check is
movie-only — exactly as ``check_movie`` wires it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_path
from personalscraper.core.whole_work import same_parts
from personalscraper.i18n import t
from personalscraper.verify.checks.base import CheckResult, CheckStage, Severity
from personalscraper.verify.checks.registry import register_check

if TYPE_CHECKING:
    from pathlib import Path

    from personalscraper.verify.checks.base import CheckContext


@register_check
class NoDuplicateVideos:
    """Verify a movie directory holds at most one (non-trailer) root video, or the parts of one, all there."""

    name = "no_duplicate_videos"
    group = "dedup"
    stages = frozenset({CheckStage.DISPATCH})
    media_types = frozenset({"movie"})
    default_severity = Severity.ERROR
    description = "Movie root must hold at most one feature video"

    def run(self, ctx: CheckContext) -> list[CheckResult]:
        """Return ``[CheckResult]`` — passed when ≤ 1 non-trailer root video.

        The scan is non-recursive (root only): videos inside sub-dirs such
        as ``Extras/`` are legitimate and ignored. The flat Plex movie
        trailer ``{media_name}-trailer.{ext}`` is EXEMPT — filtered out
        before the count. The parts of one film (« Title - cd1 », « Title - cd2 »)
        are one copy of it, which Plex joins.

        Args:
            ctx: Shared check context.

        Returns:
            Single-element list with the ``no_duplicate_videos`` result.
        """
        videos = [f for f in _find_video_files(ctx.media_dir) if not is_trailer_path(ctx.media_dir, f)]
        passed = len(videos) <= 1 or same_parts([f.stem for f in videos]) is not None
        filenames = sorted(f.name for f in videos)
        return [
            CheckResult(
                name="no_duplicate_videos",
                passed=passed,
                severity=Severity.ERROR,
                message="" if passed else t("cli_verify.no_duplicate_videos.several", files=str(filenames)),
            )
        ]


def _find_video_files(directory: Path) -> list[Path]:
    """Find video files in a directory (non-recursive).

    Args:
        directory: Directory to search.

    Returns:
        List of video file paths, sorted by path for deterministic order.
    """
    return sorted(f for f in directory.iterdir() if f.is_file() and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS)

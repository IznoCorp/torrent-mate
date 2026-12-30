"""Extracted scraper service module."""

from __future__ import annotations

import errno
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.core.clips import films_among
from personalscraper.core.media_types import VIDEO_EXTENSIONS, in_clips_folder, is_archive_filename, is_extras_path
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.confidence import MatchResult

if TYPE_CHECKING:
    from personalscraper.scraper.decision_candidate import DecisionCandidate

log = get_logger("scraper")

_FOLDER_PATTERN = re.compile(r"^(.+?)\s*\((\d{4})\)\s*$")
_SXXEXX_RE = re.compile(r"S(\d+)E(\d+)", re.IGNORECASE)
_EPISODE_STRICT_RE = re.compile(r"^S\d{2}E\d{2}(?:-E\d{2,})? - .+\.\w+$")
_EPISODE_FALLBACK_RE = re.compile(r"^S\d{2}E0*(\d+) - Episode 0*\1\.\w+$", re.IGNORECASE)


@dataclass
class ScrapeResult:
    """Result of scraping a single media item.

    Attributes:
        media_path: Path to the media directory.
        media_type: Type of media ("movie" or "tvshow").
        match: Matched API result, or None if no match.
        category_id: Category ID from classifier.classify(), or None.
        nfo_written: Whether an NFO file was written.
        artwork_downloaded: List of downloaded artwork filenames.
        episodes_renamed: Number of episodes renamed (0 for movies).
        action: Result action ("scraped", "skipped_low_confidence",
            "skipped_already_done", "artwork_recovered", "error",
            "skipped_no_category", "queued_for_decision",
            "restored_from_db").
        error: Error message if action is "error".
        warnings: Non-fatal issues (e.g. artwork download failure).
        code: Why ``action`` is "error", for the step report.
        error_class: The class of the exception behind that error, never its message.
        reasons: The codes of ``warnings``, one each; the step report adds the item's name.
        decision_candidates: Top-5 scored candidates for the scrape-arbiter
            decision queue. Set when the item is enqueued for operator
            review (action is "queued_for_decision") or additively when
            below the confidence threshold ("skipped_low_confidence").
            None when the match was clean (action "scraped").
        decision_trigger: Reason the item was enqueued. One of
            "below_threshold" (confidence < LOW_CONFIDENCE, additive),
            "mid_band" (confidence between LOW and HIGH, replaces
            auto-accept), or "ambiguous" (>= HIGH_CONFIDENCE but top two
            candidates within AMBIGUITY_DELTA). None for clean matches.
        question_unwritten: Whether the decision the folder needs could not be written: nobody will be
            asked, so the folder does not wait for an answer, it failed.
        merged: Whether this pass merged the folder into another whose NFO ids were read and
            equal (R-2).
        merged_one_onto_one: Whether that merge brought exactly one root video onto a folder that held
            exactly one, counted on each side before the merge, every item moved: the only case in
            which the second root video may be removed (R-1), the same film twice.
        refusal: On an error the card words, why, with the names it says.
        folder_taken: On an error, the name another library folder already holds: nothing was renamed nor merged.
    """

    media_path: Path
    media_type: str
    match: MatchResult | None = None
    category_id: str | None = None
    nfo_written: bool = False
    artwork_downloaded: list[str] = field(default_factory=list)
    episodes_renamed: int = 0
    action: str = "error"
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    code: StepReasonCode | None = None
    error_class: str | None = None
    reasons: list[StepReason] = field(default_factory=list)
    decision_candidates: list[DecisionCandidate] | None = None
    decision_trigger: str | None = None
    merged: bool = False
    merged_one_onto_one: bool = False
    refusal: StepReason | None = None
    folder_taken: str | None = None
    question_unwritten: bool = False


#: Why a file of a medium could not be written or removed, by the error the system gave; another is the disk's.
_UNWRITTEN_CAUSES: Final = {
    errno.EACCES: "denied",
    errno.EPERM: "denied",
    errno.EROFS: "denied",
    errno.ENOSPC: "full",
    errno.EDQUOT: "full",
    errno.ENOENT: "gone",
    errno.ENOTDIR: "gone",
}


def unwritten_cause(exc: OSError) -> str:
    """What of the disk kept a file from being written.

    Args:
        exc: What the writing raised.

    Returns:
        ``denied``, ``full``, ``gone``, or ``disk`` for any other error.
    """
    return _UNWRITTEN_CAUSES.get(exc.errno or 0, "disk")


def unwritten_sheet(name: str, exc: Exception) -> StepReason:
    """Say why a medium's sheet was not written.

    Args:
        name: The medium's folder, by name.
        exc: What the writing raised; one that is no ``OSError`` is about what the sheet says, not about its place.

    Returns:
        The reason the card and the passage word.
    """
    cause = unwritten_cause(exc) if isinstance(exc, OSError) else "content"
    return StepReason(
        StepReasonCode.SCRAPE_NFO_FAILED, {"name": name, "errorClass": type(exc).__name__, "cause": cause}
    )


def refuse_unwritten_sheet(result: ScrapeResult, exc: Exception) -> None:
    """Say on a scrape's result that its medium's sheet was not written, and what kept it from being.

    Args:
        result: The result, given its code, its error's class and its refusal.
        exc: What the writing raised; one that is no ``OSError`` is about what the sheet says, not about its place.
    """
    result.refusal = unwritten_sheet(result.media_path.name, exc)
    result.code, result.error_class = result.refusal.code, type(exc).__name__


def refuse_former_left(result: ScrapeResult, exc: OSError) -> None:
    """Say on a scrape's result that a file of the medium its folder was first taken for is still there, and why.

    Args:
        result: The result, given its code, its error's class and its refusal.
        exc: What the removal raised; one with no error of the system is not about the disk.
    """
    result.code, result.error_class = StepReasonCode.SCRAPE_FORMER_LEFT, type(exc).__name__
    cause = "unknown" if exc.errno is None else _UNWRITTEN_CAUSES.get(exc.errno, "disk")
    result.refusal = StepReason(
        result.code, {"name": result.media_path.name, "errorClass": result.error_class, "cause": cause}
    )


def _find_video_file(directory: Path) -> Path | None:
    """Find the main video file in a directory tree.

    Searches recursively for video files. When multiple are found, returns the
    most recently modified one (largest ``st_mtime``) — i.e. the last
    downloaded version, per the operator's same-TMDB multi-source dedup spec.
    File size (``st_size``) is the tie-breaker when modification times are
    identical, so the larger file wins on equal mtime.
    Skips hidden files, ``.actors/`` directories, and ``Trailers/`` directories.
    Flat movie trailers (``{name}-trailer.{ext}``, Plex Local Media Assets
    convention) are excluded so a trailer downloaded after the feature can
    never win on mtime and be mistaken for the canonical feature video.
    Scene-release sample clips (``Sample/`` subdirs and ``*-sample.*`` files)
    are likewise excluded so a 30-50 MB preview clip is never picked as the
    feature (DEV #1). So is what lies in a bonus folder (``Extras/``,
    ``Featurettes/``…): an interview newer than the film would be named as
    it. A video so named that is alone, and of a film's size, is the film
    (:func:`~personalscraper.core.clips.films_among`).

    Args:
        directory: Root directory to search.

    Returns:
        Path to the most recently modified video file (size as tie-breaker),
        or None if no video found.
    """
    files = [f for f in directory.rglob("*") if f.is_file() and not f.name.startswith(".")]
    candidates = films_among(
        directory,
        [
            f
            for f in files
            if f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
            and ".actors" not in f.relative_to(directory).parts
            and not in_clips_folder(directory, f)
            and not is_extras_path(directory, f)
        ],
        film_beside=any(is_archive_filename(f.name) for f in files),
    )
    if not candidates:
        return None
    try:
        # Newest wins (st_mtime); on identical mtime the larger file wins.
        return max(candidates, key=lambda f: (f.stat().st_mtime, f.stat().st_size))
    except OSError:
        # stat() failed on a candidate (broken symlink, NTFS metadata issue)
        # — fall back to first candidate rather than crashing the scrape
        log.warning("video_stat_failed", directory=directory.name)
        return candidates[0]

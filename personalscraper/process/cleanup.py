"""Recursive empty directory cleanup.

Bottom-up traversal removes leaf empty directories first, then checks
if parents became empty. Treats directories containing only .DS_Store
as empty. Never removes the category root directory itself.
"""

import os
from pathlib import Path

from personalscraper.core.destruction_port import DestructionPort
from personalscraper.indexer.destructive_journal import OP_DELETE
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.process._journal import journaled
from personalscraper.reports.reasons import StepReason, StepReasonCode, staging_relative
from personalscraper.text_utils import JUNK_FILE_NAMES as _JUNK_FILES

log = get_logger("process.cleanup")

#: Who the destructive journal names for a removal of this step.
_JOURNAL_ACTOR = "cleanup"
#: What the destructive journal says of a removal of this step.
_JOURNAL_DETAIL = "empty staging directory removed"


def _is_effectively_empty(entries: list[Path]) -> bool:
    """Check if a directory's listing is empty or holds only junk files.

    Args:
        entries: The directory's entries, listed once by the caller.

    Returns:
        True if the listing has no meaningful content.
    """
    return all(item.name in _JUNK_FILES for item in entries)


def _remove_listed(directory: Path, entries: list[Path]) -> None:
    """Remove the junk entries listed and judged, then the directory.

    Only what was listed goes: a file that landed after the listing makes ``rmdir`` fail and stays.

    Args:
        directory: The directory judged effectively empty.
        entries: Its junk entries, as listed when it was judged.

    Raises:
        OSError: An entry or the directory could not be removed.
    """
    for junk in entries:
        junk.unlink()
    directory.rmdir()


def _is_in_a_held(directory: Path, category_dir: Path) -> bool:
    """Whether a directory is, or is inside, a first-level folder that holds a file.

    Args:
        directory: The directory, below the category.
        category_dir: The category.

    Returns:
        True when that folder holds a file other than junk, or something of it cannot be read.
    """
    first = category_dir / directory.relative_to(category_dir).parts[0]
    unread: list[OSError] = []
    held = any(name not in _JUNK_FILES for _, _, names in os.walk(first, onerror=unread.append) for name in names)
    return held or bool(unread)


def cleanup_empty_dirs(
    category_dir: Path,
    dry_run: bool = False,
    *,
    journal: DestructionPort,
    staging_dir: Path | None = None,
    whole_trees: bool = False,
) -> StepReport:
    """Recursively remove empty directories within a category.

    Bottom-up traversal: removes leaf empty dirs first, then checks
    if parent became empty. Directories containing only .DS_Store
    are treated as empty. The category_dir root is never removed.

    Args:
        category_dir: Path to {movies_dir}/ or {tvshows_dir}/.
        dry_run: If True, log without deleting.
        journal: The destructive journal: each removal is recorded before and after it.
        staging_dir: The staging root a reason names a directory from;
            ``category_dir``'s parent when not given.
        whole_trees: Look only into the first-level folders that hold no file but junk, anywhere in them: a folder
            that holds something keeps its empty directories.

    Returns:
        StepReport with success_count = dirs removed. Its ``details`` hold the directories'
        paths below ``category_dir`` (a ``[DRY-RUN] `` prefix on a dry run): the machine fact
        the cleanup payload's ``removed`` is built from. What a directory's fate says is
        in ``reasons``.
    """
    report = StepReport(name="cleanup")
    if not category_dir.exists():
        return report
    root = staging_dir or category_dir.parent

    # Bottom-up: walk deepest directories first
    # sorted(reverse=True) by path length gives bottom-up order
    all_dirs = sorted(
        [d for d in category_dir.rglob("*") if d.is_dir() and not (whole_trees and _is_in_a_held(d, category_dir))],
        key=lambda d: len(d.parts),
        reverse=True,
    )

    for directory in all_dirs:
        # Never remove the category root
        if directory == category_dir:
            continue

        if not directory.exists():
            continue

        try:
            entries = list(directory.iterdir())
            if not _is_effectively_empty(entries):
                continue
        except OSError as exc:
            log.warning("process_cleanup_access_error", dir=directory.name, exc_info=True, error=str(exc))
            continue

        rel_path = directory.relative_to(category_dir)
        path = staging_relative(directory, root)
        if dry_run:
            log.info("process_cleanup_dry_run", rel_path=str(rel_path))
            report.success_count += 1
            report.details.append(f"[DRY-RUN] {rel_path}")
            report.reasons.append(StepReason(StepReasonCode.CLEANUP_WOULD_REMOVE, {"path": path}))
        else:
            try:
                journaled(
                    journal,
                    op=OP_DELETE,
                    path=directory,
                    actor=_JOURNAL_ACTOR,
                    detail=_JOURNAL_DETAIL,
                    act=lambda: _remove_listed(directory, entries),  # noqa: B023 — called at once
                )
                log.info("process_cleanup_removed", rel_path=str(rel_path))
                report.success_count += 1
                report.details.append(str(rel_path))
                report.reasons.append(StepReason(StepReasonCode.CLEANUP_REMOVED, {"path": path}))
            except OSError as exc:
                log.warning("process_cleanup_remove_failed", rel_path=str(rel_path), exc_info=True, error=str(exc))
                report.error_count += 1
                report.reasons.append(
                    StepReason(StepReasonCode.CLEANUP_REMOVE_FAILED, {"path": path, "errorClass": type(exc).__name__})
                )

    return report

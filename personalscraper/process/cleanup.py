"""Recursive empty directory cleanup.

Bottom-up traversal removes leaf empty directories first, then checks
if parents became empty. Treats directories containing only .DS_Store
as empty. Never removes the category root directory itself.
"""

from pathlib import Path

from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.reports.reasons import StepReason, StepReasonCode, staging_relative
from personalscraper.text_utils import JUNK_FILE_NAMES as _JUNK_FILES

log = get_logger("process.cleanup")


def _is_effectively_empty(directory: Path) -> bool:
    """Check if a directory is empty or contains only junk files.

    Args:
        directory: Path to check.

    Returns:
        True if the directory has no meaningful content.
    """
    for item in directory.iterdir():
        if item.name not in _JUNK_FILES:
            return False
    return True


def cleanup_empty_dirs(
    category_dir: Path,
    dry_run: bool = False,
    *,
    staging_dir: Path | None = None,
) -> StepReport:
    """Recursively remove empty directories within a category.

    Bottom-up traversal: removes leaf empty dirs first, then checks
    if parent became empty. Directories containing only .DS_Store
    are treated as empty. The category_dir root is never removed.

    Args:
        category_dir: Path to {movies_dir}/ or {tvshows_dir}/.
        dry_run: If True, log without deleting.
        staging_dir: The staging root a reason names a directory from;
            ``category_dir``'s parent when not given.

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
        [d for d in category_dir.rglob("*") if d.is_dir()],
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
            if not _is_effectively_empty(directory):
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
                # Remove junk files first, then the directory
                for junk in directory.iterdir():
                    junk.unlink()
                directory.rmdir()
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

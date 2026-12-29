"""Leave out of a staged medium what its release carried beside the video.

The clean runs it once the archives are extracted and before the scrape, which then writes its own sheet and images in
folders that hold no other. The rules of what is kept, and the proof each removal asks, are ``brought_files.py``'s.
Only the staged copy is touched: the ingest copies what still seeds, and removes from the client what it moves.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from personalscraper._fs_utils import is_apple_double
from personalscraper.brought_files import BroughtFiles, beside_the_medium, is_identifying_sheet
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.indexer.destructive_journal import OP_DELETE
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.process._journal import journaled
from personalscraper.reports.reasons import StepReason, StepReasonCode, staging_relative
from personalscraper.text_utils import JUNK_FILE_NAMES
from personalscraper.written_files import WrittenFiles

log = get_logger("process.release_files")

#: Who the destructive journal names for a removal of this step, and what it says of it.
_JOURNAL_ACTOR: Final = "clean"
_JOURNAL_DETAIL: Final = "brought by the release beside its video, no part of the medium"
#: The actors' portraits a media manager writes: known, and nothing to say of them.
_PORTRAITS: Final = ".actors"


def leave_out_release_files(
    folder: Path,
    *,
    app_db: Path | None,
    staging_dir: Path,
    journal: DestructionPort,
    dry_run: bool = False,
) -> StepReport:
    """Remove from one staged medium the files its release brought that are no part of it.

    A file nothing proves to be the release's stays, and is said, unless the application wrote it or it identifies the
    medium: a person may have put it there, and it will be filed.

    Args:
        folder: The medium's folder, in the staging.
        app_db: ``app.db``, where what releases brought and what the application wrote are recorded.
        staging_dir: The staging root a reason names a file from.
        journal: The destructive journal: each removal is recorded before and after it.
        dry_run: If True, say what would go without removing it.

    Returns:
        StepReport with ``success_count`` = files removed (or that would be) and ``error_count`` = files that could not
        be judged or removed; those stay.
    """
    report = StepReport(name="release_files")
    brought, written = BroughtFiles(app_db), WrittenFiles(app_db)
    try:
        files = beside_the_medium(folder)
    except OSError as exc:
        _failed(report, folder, staging_dir, exc)
        return report
    for path in files:
        try:
            if written.wrote(path):
                continue
            if not brought.left_out(path):
                _say_kept(report, path, folder, staging_dir)
                continue
            if not dry_run:
                journaled(
                    journal, op=OP_DELETE, path=path, actor=_JOURNAL_ACTOR, detail=_JOURNAL_DETAIL, act=path.unlink
                )
        except OSError as exc:
            _failed(report, path, staging_dir, exc)
            continue
        log.info("process_release_file_left_out", path=str(path.relative_to(folder)), dry_run=dry_run)
        report.success_count += 1
    if report.success_count:
        code = StepReasonCode.CLEAN_WOULD_LEAVE_OUT if dry_run else StepReasonCode.CLEAN_LEFT_OUT
        report.reasons.append(StepReason(code, {"name": folder.name, "count": report.success_count}))
    return report


def _say_kept(report: StepReport, path: Path, folder: Path, staging_dir: Path) -> None:
    """Say a file of no known kind that stays, unless it is one the application has a use for or removes elsewhere.

    Args:
        report: The report, updated in place.
        path: The file.
        folder: The medium's folder.
        staging_dir: The staging root.
    """
    below = path.relative_to(folder)
    if path.name in JUNK_FILE_NAMES or is_apple_double(path.name) or _PORTRAITS in below.parts:
        return
    if is_identifying_sheet(path):
        return
    log.warning("process_unknown_file_kept", path=str(below), folder=folder.name)
    report.reasons.append(StepReason(StepReasonCode.CLEAN_UNKNOWN_KEPT, {"path": staging_relative(path, staging_dir)}))


def _failed(report: StepReport, path: Path, staging_dir: Path, exc: OSError) -> None:
    """Count and name what could not be judged or removed.

    Args:
        report: The report, updated in place.
        path: The file, or the folder that could not be listed.
        staging_dir: The staging root.
        exc: Why.
    """
    log.warning("process_release_file_failed", path=str(path), exc_info=True, error=str(exc))
    report.error_count += 1
    report.reasons.append(
        StepReason(
            StepReasonCode.CLEAN_LEAVE_OUT_FAILED,
            {"path": staging_relative(path, staging_dir), "errorClass": type(exc).__name__},
        )
    )

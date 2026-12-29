"""Leave out of a staged medium what its release carried beside the video.

The clean runs it once the archives are extracted and before the scrape, which then writes its own sheet and images in
folders that hold no other. What may go, and the proof each removal asks, are ``brought_files.py``'s: all else stays.
Only the staged copy is touched: the ingest copies what still seeds, and removes from the client what it moves.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from personalscraper._fs_utils import is_apple_double
from personalscraper.brought_files import BroughtFiles, sort_out
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.indexer.destructive_journal import OP_DELETE
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.nfo_utils import is_nfo_complete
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

    NOTHING IT MEETS STOPS THE CLEAN: a file, or a folder, that cannot be judged or removed stays, and is said.

    Args:
        folder: The medium's folder, in the staging.
        app_db: ``app.db``, where what releases brought and what the application wrote are recorded.
        staging_dir: The staging root a reason names a file from.
        journal: The destructive journal: each removal is recorded before and after it.
        dry_run: If True, say what would go without removing it.

    Returns:
        StepReport with ``success_count`` = files removed (or that would be); what stays is in its reasons.
    """
    report = StepReport(name="release_files")
    try:
        found = sort_out(folder, BroughtFiles(app_db).landed(folder))
    except Exception as exc:  # noqa: BLE001 — one folder never stops the batch
        _say_failed(report, folder, staging_dir, exc)
        return report
    for path in found.left_out:
        try:
            if not dry_run:
                journaled(
                    journal, op=OP_DELETE, path=path, actor=_JOURNAL_ACTOR, detail=_JOURNAL_DETAIL, act=path.unlink
                )
        except Exception as exc:  # noqa: BLE001 — it stays, the others go on
            _say_failed(report, path, staging_dir, exc)
            continue
        log.info("process_release_file_left_out", path=str(path.relative_to(folder)), dry_run=dry_run)
        report.success_count += 1
    if report.success_count:
        code = StepReasonCode.CLEAN_WOULD_LEAVE_OUT if dry_run else StepReasonCode.CLEAN_LEFT_OUT
        report.reasons.append(StepReason(code, {"name": folder.name, "count": report.success_count}))
    for path, failure in found.failed.items():
        _say_failed(report, path, staging_dir, failure)
    written = WrittenFiles(app_db)
    for path in found.kept:
        if path not in found.failed and not _is_expected(path, folder, written):
            log.warning("process_unknown_file_kept", path=str(path.relative_to(folder)), folder=folder.name)
            report.reasons.append(
                StepReason(StepReasonCode.CLEAN_UNKNOWN_KEPT, {"path": staging_relative(path, staging_dir)})
            )
    return report


def _is_expected(path: Path, folder: Path, written: WrittenFiles) -> bool:
    """Whether a file that stays needs no word: the application wrote it, reads it, or removes it elsewhere.

    Args:
        path: The file.
        folder: The medium's folder.
        written: The record of what the application wrote.

    Returns:
        ``False`` too when that could not be read.
    """
    try:
        if path.name in JUNK_FILE_NAMES or is_apple_double(path.name) or _PORTRAITS in path.relative_to(folder).parts:
            return True
        return written.wrote(path) or (path.suffix.lower() == ".nfo" and is_nfo_complete(path))
    except Exception as exc:  # noqa: BLE001 — unknown, hence said
        log.info("process_kept_file_unread", path=str(path), error=str(exc))
        return False


def _say_failed(report: StepReport, path: Path, staging_dir: Path, exc: Exception) -> None:
    """Say what could not be judged or removed, and stays.

    Args:
        report: The report, updated in place.
        path: The file, or the folder that could not be listed.
        staging_dir: The staging root.
        exc: Why.
    """
    log.warning("process_release_file_failed", path=str(path), exc_info=exc, error=str(exc))
    report.reasons.append(
        StepReason(
            StepReasonCode.CLEAN_LEAVE_OUT_FAILED,
            {"path": staging_relative(path, staging_dir), "errorClass": type(exc).__name__},
        )
    )

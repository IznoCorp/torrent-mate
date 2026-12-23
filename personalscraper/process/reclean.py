"""Re-clean folder names in category directories.

Detects folder names still containing release-group tokens
(screen_size, video_codec, release_group, etc.) and re-cleans
them via NameCleaner (guessit). Handles target-exists by merging.
When a ``Config`` is supplied, the rename is also propagated to
every configured disk so that staging and storage stay aligned
and the next dispatch treats the item as a merge rather than a
new (duplicate) folder.
"""

import re
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.indexer.destructive_journal import OP_OVERWRITE
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.process._identity import merge_refusal
from personalscraper.process._journal import journaled
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.text_utils import sanitize_filename

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("process.reclean")

#: What the destructive journal says of a merge, by the name of the folder merged away.
_MERGE_DETAIL = "reclean merge of {}"


def _propagate_rename_to_disks(
    config: "Config",
    old_name: str,
    new_name: str,
    dry_run: bool,
    *,
    reasons: list[StepReason] | None = None,
) -> list[str]:
    """Rename matching folders on every configured disk from old_name to new_name.

    When reclean renames a folder in staging, the same folder sitting on a
    storage disk (from a previous dispatch) must follow — otherwise the next
    dispatch looks up ``new_name`` on disks, fails to find it, treats the
    staging item as NEW, and creates a duplicate folder next to the old one,
    fragmenting the show/movie across two directories.

    For each disk in ``config.disks``:
      * iterate category subdirectories (skipping unmounted disks)
      * if ``category / old_name`` exists, rename it to ``category / new_name``
      * if the target already exists (merge case), skip and log a warning —
        reclean does not merge across disks, that is dispatch's job

    Args:
        config: Loaded Config with disk layout.
        old_name: Previous folder name (as it still exists on disks).
        new_name: New folder name (matching the just-renamed staging folder).
        dry_run: If True, log intended actions without performing them.
        reasons: When given, receives the codes of what the returned texts say:
            the ids of the disks that follow, then one refused rename per folder
            left as it was.

    Returns:
        List of human-readable strings describing the disks and categories
        that were touched (for inclusion in the StepReport details).
    """
    touched: list[str] = []
    followed: list[str] = []
    refused: list[str] = []  # one exception class per folder left under its old name
    for disk in config.disks:
        if not is_mounted(disk.path):
            continue
        try:
            category_dirs = [p for p in disk.path.iterdir() if p.is_dir()]
        except OSError as exc:
            log.warning("process_reclean_disk_scan_error", disk=disk.id, exc_info=True, error=str(exc))
            continue
        for cat_dir in category_dirs:
            src = cat_dir / old_name
            if not src.is_dir():
                continue
            dst = cat_dir / new_name
            if dst.exists():
                log.warning(
                    "process_reclean_disk_target_exists",
                    disk=disk.id,
                    category=cat_dir.name,
                    new_name=new_name,
                )
                touched.append(f"{disk.id}:{cat_dir.name} target exists (skipped)")
                refused.append(FileExistsError.__name__)
                continue
            if dry_run:
                log.info(
                    "process_reclean_disk_would_rename",
                    disk=disk.id,
                    category=cat_dir.name,
                    old_name=old_name,
                    new_name=new_name,
                )
                touched.append(f"{disk.id}:{cat_dir.name} (dry-run)")
                followed.append(disk.id)
                continue
            try:
                src.rename(dst)
                log.info(
                    "process_reclean_disk_renamed",
                    disk=disk.id,
                    category=cat_dir.name,
                    old_name=old_name,
                    new_name=new_name,
                )
                touched.append(f"{disk.id}:{cat_dir.name}")
                followed.append(disk.id)
            except OSError as exc:
                log.warning(
                    "process_reclean_disk_rename_failed",
                    disk=disk.id,
                    category=cat_dir.name,
                    exc_info=True,
                    error=str(exc),
                )
                touched.append(f"{disk.id}:{cat_dir.name} failed: {exc}")
                refused.append(type(exc).__name__)
    if reasons is not None:
        if followed:
            code = StepReasonCode.CLEAN_WOULD_PROPAGATE_RENAME if dry_run else StepReasonCode.CLEAN_RENAME_PROPAGATED
            reasons.append(StepReason(code, {"disks": list(dict.fromkeys(followed))}))
        reasons.extend(
            StepReason(StepReasonCode.CLEAN_RENAME_FAILED, {"name": old_name, "errorClass": error_class})
            for error_class in refused
        )
    return touched


# guessit keys that indicate a folder name is still "polluted"
# with release artifacts (not a clean media title)
_POLLUTION_KEYS = frozenset(
    {
        "screen_size",
        "video_codec",
        "release_group",
        "source",
        "audio_codec",
        "video_profile",
        "streaming_service",
    }
)


#: The guessit keys a real title word can carry (« Charlotte's Web », « Cam », « VHS », « Dolby »): they
#: flag a name only when it is written as a release.
_TITLE_WORD_KEYS = frozenset({"source", "audio_codec"})

#: Two word characters joined by a dot or an underscore: a release name's separator, never a title
#: someone wrote with spaces (« Mr. Robot » keeps a space after its dot).
_RELEASE_SEPARATOR = re.compile(r"\w[._]\w")


def _has_polluted_folders(category_dir: Path) -> bool:
    """Check if any folder in category_dir has a polluted name.

    Quick scan that returns True as soon as the first polluted
    folder is found. Used for fast-skip in the clean phase.

    Args:
        category_dir: Path to {movies_dir}/ or {tvshows_dir}/.

    Returns:
        True if at least one folder has release tokens in its name.
    """
    if not category_dir.exists():
        return False
    for folder in category_dir.iterdir():
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        if is_title_polluted(folder.name):
            return True
    return False


def is_title_polluted(title: str) -> bool:
    """Check if a folder title contains release group tokens.

    Uses guessit to parse the title and detect non-title tokens
    such as screen_size, video_codec, release_group, source, etc.
    Clean titles like "Scream 7" or "2001 A Space Odyssey" only
    contain title/year tokens and are not flagged. Nor is a title holding
    one word guessit reads as a source or an audio codec ("Charlotte's Web",
    "Cam", "Dolby"): such tokens flag a name only when it is written as a
    release (dot- or underscore-separated), never on a title word alone (N-4).

    Args:
        title: Extracted title from folder name.

    Returns:
        True if title contains release tokens.
    """
    import guessit

    parsed = guessit.guessit(title)
    tokens = _POLLUTION_KEYS & set(parsed.keys())
    if tokens - _TITLE_WORD_KEYS:
        return True
    return bool(tokens) and _RELEASE_SEPARATOR.search(title) is not None


def _format_clean_name(title: str, year: int | None) -> str:
    """Format a clean folder name as 'Title (Year)' or 'Title'.

    Args:
        title: Cleaned media title.
        year: Detected year, if any.

    Returns:
        Formatted folder name.
    """
    if year:
        return f"{title} ({year})"
    return title


def reclean_folders(
    category_dir: Path,
    dry_run: bool = False,
    config: "Config | None" = None,
    *,
    journal: DestructionPort,
    media_type: str,
) -> StepReport:
    """Re-clean folder names in a category directory.

    Scans all folders in category_dir. For each folder whose name
    is polluted (contains release tokens), re-cleans via NameCleaner
    and renames to "Title (Year)" format.

    If the target name already exists, merges the polluted folder
    into the existing one via _merge_dirs — only once both folders are
    proven one medium by their provider ids.

    When ``config`` is provided, each successful staging rename is
    propagated to every configured disk so dispatch can still match
    the item by its (new) folder name. Without propagation, a reclean
    turns the next dispatch into a "new" move and fragments the show.

    Args:
        category_dir: Path to {movies_dir}/ or {tvshows_dir}/.
        dry_run: If True, log without renaming.
        config: Loaded Config. When provided, staging renames are
            propagated to the configured disks. When ``None``, only
            the staging folder is renamed (used by unit tests that do
            not need disk propagation).
        journal: The destructive journal: each merge is recorded before and after it.
        media_type: ``"movie"`` or ``"tvshow"``: which NFO proves a folder's identity.

    Returns:
        StepReport with success (re-cleaned), skip (already clean),
        error (failed) counts.  ``report.renames`` maps ``new_name →
        old_name`` for every folder that was actually renamed (not merged).
        This is consumed by ``run_process`` to revert renames whose
        subsequent scrape yields ``skipped_low_confidence``.
    """
    report = StepReport(name="reclean")
    if not category_dir.exists():
        return report

    cleaner = NameCleaner()

    for folder in sorted(category_dir.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        folder_report = reclean_folder(folder, cleaner, config, dry_run, journal=journal, media_type=media_type).report
        report.success_count += folder_report.success_count
        report.skip_count += folder_report.skip_count
        report.error_count += folder_report.error_count
        report.reasons.extend(folder_report.reasons)
        report.renames.update(folder_report.renames)

    return report


class RecleanResult(NamedTuple):
    """What re-cleaning one folder did.

    Attributes:
        report: The folder's counters, details, warnings and rename.
        folder: Where the medium lives afterwards — the clean name after a rename
            or a merge, the folder itself otherwise (clean already, dry run, failure).
    """

    report: StepReport
    folder: Path


def reclean_folder(
    folder: Path,
    cleaner: NameCleaner,
    config: "Config | None" = None,
    dry_run: bool = False,
    *,
    journal: DestructionPort,
    media_type: str,
) -> RecleanResult:
    """Re-clean one medium folder's name: the reclean's kernel.

    A polluted name (release tokens) is re-cleaned via ``cleaner`` and the folder
    renamed to "Title (Year)" — or merged into that folder when it already exists
    beside it and both are proven one medium by their provider ids; else left
    as it is, with a reason (a name with no title left once cleaned names the
    category itself, which no NFO proves: never a spill into it).
    ``reclean_folders`` calls it for each folder of a category; a
    tunnel calls it on its own medium.

    Args:
        folder: The medium folder, directly under its category directory.
        cleaner: The name cleaner (built once by a batch, reused per folder).
        config: Loaded Config. When provided, a staging rename is propagated to
            every configured disk; ``None`` renames the staging folder only.
        dry_run: If True, log without renaming.
        journal: The destructive journal: a merge is recorded before and after it.
        media_type: ``"movie"`` or ``"tvshow"``: which NFO proves a folder's identity.

    Returns:
        The folder's report (``renames`` maps ``new_name → old_name`` on an
        actual rename) and the folder's path afterwards.
    """
    from personalscraper.scraper.scraper import _merge_dirs

    report = StepReport(name="reclean")

    if not is_title_polluted(folder.name):
        report.skip_count += 1
        return RecleanResult(report, folder)

    # Re-clean via guessit
    title = cleaner.clean(folder.name)
    year = cleaner.extract_year(folder.name)
    clean_name = sanitize_filename(_format_clean_name(title, year))

    if clean_name == folder.name:
        report.skip_count += 1
        return RecleanResult(report, folder)

    target = folder.parent / clean_name
    propagation: list[StepReason] = []

    if target.exists():
        refusal = merge_refusal(media_type, folder, target)
        if refusal is not None:
            log.warning("process_reclean_identity_unproven", folder=folder.name, clean_name=clean_name, reason=refusal)
            report.skip_count += 1
            report.reasons.append(
                StepReason(StepReasonCode.CLEAN_MERGE_IDENTITY_UNVERIFIED, {"name": folder.name, "newName": clean_name})
            )
            return RecleanResult(report, folder)

    if dry_run:
        action = "merge into" if target.exists() else "rename"
        log.info("process_reclean_dry_run", action=action, folder=folder.name, clean_name=clean_name)
        report.success_count += 1
        report.reasons.append(
            StepReason(StepReasonCode.CLEAN_WOULD_RENAME, {"name": folder.name, "newName": clean_name})
        )
        if config is not None and not target.exists():
            touched = _propagate_rename_to_disks(config, folder.name, clean_name, dry_run=True, reasons=propagation)
            if touched:
                report.reasons.extend(propagation)
        return RecleanResult(report, folder)

    try:
        if target.exists():
            moved, merge_failed = journaled(
                journal,
                op=OP_OVERWRITE,
                path=target,
                actor="clean",
                detail=_MERGE_DETAIL.format(folder.name),
                act=lambda: _merge_dirs(folder, target),
            )
            log.info("process_reclean_merged", folder=folder.name, clean_name=clean_name, moved=moved)
            report.reasons.append(
                StepReason(StepReasonCode.CLEAN_MERGED, {"name": folder.name, "newName": clean_name, "count": moved})
            )
            if merge_failed:
                report.reasons.append(
                    StepReason(StepReasonCode.CLEAN_MERGE_INCOMPLETE, {"name": folder.name, "count": merge_failed})
                )
        else:
            old_name = folder.name
            folder.rename(target)
            # Record rename so run_process can revert when scrape fails to match.
            report.renames[clean_name] = old_name
            log.info("process_reclean_renamed", old_name=old_name, clean_name=clean_name)
            report.reasons.append(StepReason(StepReasonCode.CLEAN_RENAMED, {"name": old_name, "newName": clean_name}))
            if config is not None:
                touched = _propagate_rename_to_disks(config, old_name, clean_name, dry_run=False, reasons=propagation)
                if touched:
                    report.reasons.extend(propagation)
        report.success_count += 1
    except OSError as exc:
        log.warning("process_reclean_failed", folder=folder.name, exc_info=True, error=str(exc))
        report.error_count += 1
        report.reasons.append(
            StepReason(StepReasonCode.CLEAN_RENAME_FAILED, {"name": folder.name, "errorClass": type(exc).__name__})
        )
        return RecleanResult(report, folder)
    except Exception as exc:
        log.error("process_reclean_unexpected_error", folder=folder.name, exc_info=True, error=str(exc))
        report.error_count += 1
        report.reasons.append(
            StepReason(StepReasonCode.CLEAN_RENAME_FAILED, {"name": folder.name, "errorClass": type(exc).__name__})
        )
        return RecleanResult(report, folder)

    return RecleanResult(report, target)

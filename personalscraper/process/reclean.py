"""Re-clean folder names in category directories.

Detects folder names still containing release-group tokens
(screen_size, video_codec, release_group, etc.) and re-cleans
them via NameCleaner (guessit). Handles target-exists by merging, on a
proven identity only. The rename stays in staging: a library folder on a
disk is never renamed from the clean step.
"""

from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.dispatch._identity import identity_proven
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.text_utils import sanitize_filename

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("process.reclean")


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
    contain title/year tokens and are not flagged.

    Args:
        title: Extracted title from folder name.

    Returns:
        True if title contains release tokens.
    """
    import guessit

    parsed = guessit.guessit(title)
    return bool(_POLLUTION_KEYS & set(parsed.keys()))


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


def _library_folders_kept(config: "Config | None", old_name: str) -> list[str]:
    """Name every library folder on the disks that still carries a staged folder's old name (read only).

    The clean step renames in staging alone (row 660): a same-named library folder keeps its name, and the
    step says so rather than renaming it on a cleaned title.

    Args:
        config: Loaded Config with the disk layout, or ``None`` (nothing to read).
        old_name: The staged folder's name before the rename.

    Returns:
        ``"<disk id>:<category folder>"`` for each library folder named *old_name*; a disk that is absent
        or cannot be listed is passed over.
    """
    if config is None:
        return []
    found: list[str] = []
    for disk in config.disks:
        try:
            categories = [p for p in disk.path.iterdir() if p.is_dir()]
        except OSError:
            continue
        found.extend(f"{disk.id}:{cat.name}" for cat in categories if (cat / old_name).is_dir())
    return found


def _report_kept(report: StepReport, old_name: str, clean_name: str, kept: list[str]) -> None:
    """Tell, as a warning of the step, each library folder left under its old name by a staged rename.

    Args:
        report: The step's report.
        old_name: The staged folder's name before the rename.
        clean_name: Its name after it.
        kept: ``"<disk id>:<category folder>"`` of each library folder kept under *old_name*.
    """
    for where in kept:
        log.warning("process_reclean_library_name_kept", old_name=old_name, clean_name=clean_name, where=where)
        report.warnings.append(f"{old_name} → {clean_name}: library folder kept under its name on {where}")


def reclean_folders(
    category_dir: Path,
    dry_run: bool = False,
    config: "Config | None" = None,
    *,
    media_type: str = "movie",
) -> StepReport:
    """Re-clean folder names in a category directory.

    Scans all folders in category_dir. For each folder whose name
    is polluted (contains release tokens), re-cleans via NameCleaner
    and renames to "Title (Year)" format.

    If the target name already exists, merges the polluted folder
    into the existing one via _merge_dirs.

    The rename stays in staging: a library folder on a disk is never
    renamed from here, on a cleaned title (row 660).

    Args:
        category_dir: Path to {movies_dir}/ or {tvshows_dir}/.
        dry_run: If True, log without renaming.
        config: Loaded Config, read to report a library folder kept under its old name; no disk is renamed.
        media_type: ``"tvshow"`` proves a merge by the ``tvshow.nfo``, anything else by the movie NFO.

    Returns:
        StepReport with success (re-cleaned), skip (already clean),
        error (failed) counts.  ``report.renames`` maps ``new_name →
        old_name`` for every folder that was actually renamed (not merged).
        This is consumed by ``run_process`` to revert renames whose
        subsequent scrape yields ``skipped_low_confidence``.
    """
    from personalscraper.scraper.scraper import _merge_dirs

    report = StepReport(name="reclean")
    if not category_dir.exists():
        return report

    cleaner = NameCleaner()

    for folder in sorted(category_dir.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue

        if not is_title_polluted(folder.name):
            report.skip_count += 1
            continue

        # Re-clean via guessit
        title = cleaner.clean(folder.name)
        year = cleaner.extract_year(folder.name)
        clean_name = sanitize_filename(_format_clean_name(title, year))

        if clean_name == folder.name:
            report.skip_count += 1
            continue

        target = category_dir / clean_name

        if target.exists() and not identity_proven(media_type, folder, target):
            # A cleaned title matching a folder proves nothing: the merge would overwrite the other medium's
            # files with this one's. Merged only once both provider ids are read and equal (row 660, N-1).
            log.warning("process_reclean_identity_unproven", folder=folder.name, clean_name=clean_name)
            report.skip_count += 1
            report.warnings.append(f"Reclean: identity not proven, kept apart: {folder.name} / {clean_name}")
            continue

        if dry_run:
            action = "merge into" if target.exists() else "rename"
            log.info("process_reclean_dry_run", action=action, folder=folder.name, clean_name=clean_name)
            report.success_count += 1
            report.details.append(f"[DRY-RUN] {folder.name} → {clean_name}")
            if not target.exists():
                _report_kept(report, folder.name, clean_name, _library_folders_kept(config, folder.name))
            continue

        try:
            if target.exists():
                moved, merge_failed = _merge_dirs(folder, target)
                log.info("process_reclean_merged", folder=folder.name, clean_name=clean_name, moved=moved)
                report.details.append(f"{folder.name} → {clean_name} (merged {moved} items)")
                if merge_failed:
                    report.warnings.append(f"{folder.name}: {merge_failed} item(s) failed during merge")
            else:
                old_name = folder.name
                folder.rename(target)
                # Record rename so run_process can revert when scrape fails to match.
                report.renames[clean_name] = old_name
                log.info("process_reclean_renamed", old_name=old_name, clean_name=clean_name)
                report.details.append(f"{old_name} → {clean_name}")
                # The rename stays in staging: a library folder on a disk is never renamed from the clean
                # step, on a cleaned title (row 660). Dispatch matches the medium on the disks.
                _report_kept(report, old_name, clean_name, _library_folders_kept(config, old_name))
            report.success_count += 1
        except OSError as exc:
            log.warning("process_reclean_failed", folder=folder.name, exc_info=True, error=str(exc))
            report.error_count += 1
            report.warnings.append(f"{folder.name}: {exc}")
        except Exception as exc:
            log.error("process_reclean_unexpected_error", folder=folder.name, exc_info=True, error=str(exc))
            report.error_count += 1
            report.warnings.append(f"{folder.name}: unexpected error: {exc}")

    return report

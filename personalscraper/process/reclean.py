"""Re-clean folder names in category directories.

Detects folder names still containing release-group tokens
(screen_size, video_codec, release_group, etc.) and re-cleans
them via NameCleaner (guessit). Handles target-exists by merging.
Only the staging folder is renamed, never a library folder: the
new name is a title guess with no id, and the library has one
writer, the dispatch (N-4).
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.folder_renames import merging_folder, rename_folder
from personalscraper.indexer.destructive_journal import OP_OVERWRITE
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.naming_patterns import series_title
from personalscraper.process._identity import merge_refusal
from personalscraper.process._journal import journaled, merge_failure
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.text_utils import canonical_name

log = get_logger("process.reclean")

#: What the destructive journal says of a merge, by the name of the folder merged away.
_MERGE_DETAIL = "reclean merge of {}"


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
#: flag a name only when they stand after its year, where a title never reaches.
_TITLE_WORD_KEYS = frozenset({"source", "audio_codec"})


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
    "Cam.2018", "Web_Therapy", "Dolby"): such a token is debris only when it
    stands after the name's year ("Dune 2021 BluRay", "Movie.2020.WEB"),
    however the name is written; before the year, or in a name with no year,
    it is a title word (N-4).

    Args:
        title: Extracted title from folder name.

    Returns:
        True if title contains release tokens.
    """
    import guessit

    parsed = guessit.guessit(title, {"advanced": True})
    tokens = _POLLUTION_KEYS & set(parsed.keys())
    if tokens - _TITLE_WORD_KEYS:
        return True
    years = _matches(parsed, "year")
    if not years:
        return False
    year_end = min(match.end for match in years)
    return any(match.start >= year_end for key in tokens for match in _matches(parsed, key))


def _matches(parsed: Mapping[str, Any], key: str) -> list[Any]:
    """Return guessit's matches for one key as a list (it gives one match or several).

    Args:
        parsed: guessit's advanced result, whose values carry their position in the name.
        key: The guessit key.

    Returns:
        The key's matches, empty when guessit found none.
    """
    value = parsed.get(key)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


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

    Only the staging folder is renamed; a library folder of the old name
    is never touched (N-4).

    Args:
        category_dir: Path to {movies_dir}/ or {tvshows_dir}/.
        dry_run: If True, log without renaming.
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
        folder_report = reclean_folder(folder, cleaner, dry_run, journal=journal, media_type=media_type).report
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
    if media_type == "tvshow":  # a folder is a whole show's: the episode it came with is no part of its title
        title = series_title(title)
    year = cleaner.extract_year(folder.name)
    clean_name = canonical_name(_format_clean_name(title, year))

    if clean_name == folder.name:
        report.skip_count += 1
        return RecleanResult(report, folder)

    target = folder.parent / clean_name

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
        return RecleanResult(report, folder)

    try:
        if target.exists():
            with merging_folder(folder, target):
                moved, merge_failed = journaled(
                    journal,
                    op=OP_OVERWRITE,
                    path=target,
                    actor="clean",
                    detail=_MERGE_DETAIL.format(folder.name),
                    act=lambda: _merge_dirs(folder, target),
                    failure=merge_failure(folder),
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
            rename_folder(folder, target)
            # Record rename so run_process can revert when scrape fails to match.
            report.renames[clean_name] = old_name
            log.info("process_reclean_renamed", old_name=old_name, clean_name=clean_name)
            report.reasons.append(StepReason(StepReasonCode.CLEAN_RENAMED, {"name": old_name, "newName": clean_name}))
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

"""Process phase entry point — run_process() and sub-step functions.

Coordinates reclean, dedup, scrape, and cleanup across all category
directories. Returns 3 StepReports for the pipeline:
clean (reclean+dedup), scrape, cleanup.

Each sub-step can be called independently for error isolation.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from personalscraper.brought_files import BroughtFiles
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.conf.staging import find_by_file_type, find_ingest_dir, folder_name, is_staged_medium
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.folder_renames import rename_folder
from personalscraper.core.media_types import FileType
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.clean import CleanDetails
from personalscraper.reports.cleanup import CleanupDetails
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.core.decision_port import DecisionPort
    from personalscraper.core.destruction_port import DestructionPort

log = get_logger("process.run")


def _revert_unmatched_recleans(
    category_dirs: list[Path],
    unmatched_names: set[str],
    rename_map: dict[str, str],
    dry_run: bool = False,
) -> int:
    """Revert reclean renames whose scrape produced no confident match.

    When reclean renames a polluted folder (e.g.
    ``Les.secrets.du.Prince.Andrew.2023.S01.…`` → ``Les secrets du Prince
    Andrew S01 (2023)``) but the scraper subsequently fails to match the
    resulting clean name, the folder is left in a half-processed state:
    canonical outer name, raw torrent subdir still nested inside, no NFO
    or artwork.  This function reverts such folders to their original
    torrent name so a manual ``rescrape`` or future pipeline run can
    re-attempt the match from the original filename.

    Only folders that are both in ``rename_map`` (were renamed by reclean)
    AND appear in ``unmatched_names`` (scraper returned ``skipped_low_confidence``)
    are reverted.  Folders that were successfully scraped or skipped for other
    reasons are left untouched.

    Args:
        category_dirs: List of category root paths (movies, tvshows staging
            directories).  Used to resolve the absolute path of each renamed
            folder.
        unmatched_names: Set of folder names for which the scraper returned
            ``skipped_low_confidence``.  Derived from the scrape StepReport
            details by the caller.
        rename_map: Mapping of ``new_name → old_name`` populated by
            ``reclean_folders``.  Keys are the clean names that replaced the
            original torrent folder names.
        dry_run: If True, log intended reversions without performing them.

    Returns:
        Number of folders reverted (or that would be reverted in dry-run).
    """
    if not rename_map:
        return 0

    if not unmatched_names:
        return 0

    # Build a lookup from category dir path → path object for all category dirs.
    reverted = 0
    for category_dir in category_dirs:
        if not category_dir.exists():
            continue
        for new_name, old_name in rename_map.items():
            if new_name not in unmatched_names:
                continue
            current = category_dir / new_name
            if not current.exists():
                # Already renamed by scraper (e.g. folder was moved) — skip.
                continue
            original = category_dir / old_name
            if dry_run:
                log.warning(
                    "process.clean.skipped_unmatched",
                    folder=new_name,
                    reverted_to=old_name,
                    dry_run=True,
                )
                reverted += 1
                continue
            try:
                if original.exists():
                    # Edge case: original name reappeared (parallel run?) — skip.
                    log.warning(
                        "process.clean.revert_target_exists",
                        folder=new_name,
                        original=old_name,
                    )
                    continue
                rename_folder(current, original)
                log.warning(
                    "process.clean.skipped_unmatched",
                    folder=new_name,
                    reverted_to=old_name,
                )
                reverted += 1
            except OSError as exc:
                log.warning(
                    "process.clean.revert_failed",
                    folder=new_name,
                    original=old_name,
                    error=str(exc),
                )
    return reverted


def revert_unmatched_recleans(
    config: Config,
    clean_report: StepReport,
    scrape_report: StepReport,
    *,
    dry_run: bool = False,
) -> int:
    """Revert reclean renames the scraper failed to match, from the two reports.

    Single shared owner of the "reclean → scrape-miss → revert" seam, invoked by
    BOTH the CLI :func:`run_process` path and ``Pipeline.run`` (F3 parity —
    ``solidify`` P1.6). Reads the reclean rename map from ``clean_report.renames``
    (``new_name → old_name``, produced by ``reclean_folders``) and the scraper's
    unmatched folder set from ``scrape_report.unmatched_paths``, resolves the
    movie/tvshow category directories from ``config``, and reverts the folders
    that are in both. A no-op when reclean renamed nothing.

    The rename record threads across the clean → scrape boundary via the two
    :class:`StepReport` fields alone (no ``AppContext``), so the function is
    reachable from the engine's ``process/`` layer under the boundary rule.

    Args:
        config: Loaded Config used to resolve the movie/tvshow staging dirs.
        clean_report: The ``clean`` step report carrying ``renames``.
        scrape_report: The ``scrape`` step report carrying ``unmatched_paths``.
        dry_run: If True, log intended reversions without performing them.

    Returns:
        Number of folders reverted (or that would be reverted in dry-run).
    """
    # Guard before resolving any paths so a run with no reclean renames does no
    # filesystem work — byte-identical to the previous inline ``run_process`` guard.
    if not clean_report.renames:
        return 0

    staging = config.paths.staging_dir
    movies_dir = staging / folder_name(find_by_file_type(config, FileType.MOVIE))
    tvshows_dir = staging / folder_name(find_by_file_type(config, FileType.TVSHOW))
    # Read the typed unmatched_paths field directly (no detail-string parsing).
    unmatched_names: set[str] = set(scrape_report.unmatched_paths)
    return _revert_unmatched_recleans(
        category_dirs=[movies_dir, tvshows_dir],
        unmatched_names=unmatched_names,
        rename_map=clean_report.renames,
        dry_run=dry_run,
    )


def run_clean(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    *,
    event_bus: EventBus,
    journal: DestructionPort,
) -> StepReport:
    """Run reclean + dedup on all category directories.

    Skips reclean when no polluted folder names are found.
    Dedup always runs (lightweight fuzzy comparison).

    Args:
        settings: Pipeline configuration.
        dry_run: If True, preview without modifying files.
        config: Loaded Config for staging dir name resolution.
            Derives movie/tvshow dir names from staging_dirs.
        event_bus: Required in-process EventBus. Each per-item
        lifecycle transition emits an ``ItemProgressed`` event on the bus.
        journal: The destructive journal every removal and merge of the step is recorded in.

    Returns:
        StepReport with combined reclean + dedup counts.

    Raises:
        SandboxGuardError: In a sandbox, the staging tree is outside the sandbox's marked,
            mounted roots. Nothing is touched.
    """
    from personalscraper.process.bonuses import bring_bonuses_up
    from personalscraper.process.dedup import dedup_folders
    from personalscraper.process.extract import extract_release_archives, strip_sample_artifacts
    from personalscraper.process.reclean import _has_polluted_folders, reclean_folders
    from personalscraper.process.release_files import leave_out_release_files

    staging = config.paths.staging_dir
    movies_dir = staging / folder_name(find_by_file_type(config, FileType.MOVIE))
    tvshows_dir = staging / folder_name(find_by_file_type(config, FileType.TVSHOW))
    # Sandbox guard (a no-op in prod): no write or purge outside the sandbox's own roots.
    assert_all_within_sandbox(config, staging, movies_dir, tvshows_dir)

    has_polluted = _has_polluted_folders(movies_dir) or _has_polluted_folders(tvshows_dir)

    clean_report = StepReport(name="clean")
    brought = BroughtFiles(config.app_db_path)
    extracted_total = 0
    stripped_total = 0
    extract_failed_total = 0
    left_out_total = 0

    for category_dir, media_type in ((movies_dir, "movie"), (tvshows_dir, "tvshow")):
        event_bus.emit(ItemProgressed(step="clean", item=str(category_dir.name), status="started"))

        # DEV #1: extract scene RAR sets + strip sample clips BEFORE scrape so
        # the scraper finds the real video and never matches a sample. Extraction
        # failures are warnings (the no_archive_files verify check blocks the
        # item from dispatch) and do NOT count as reclean work.
        extract_report = extract_release_archives(category_dir, dry_run=dry_run, journal=journal, brought=brought)
        strip_report = strip_sample_artifacts(category_dir, dry_run=dry_run, journal=journal, staging_dir=staging)
        extracted_total += extract_report.success_count
        stripped_total += strip_report.success_count
        extract_failed_total += extract_report.error_count
        clean_report.error_count += strip_report.error_count
        clean_report.reasons.extend(extract_report.reasons)
        clean_report.reasons.extend(strip_report.reasons)

        # What the release carried beside its video goes before the scrape writes ours, once the archives are out.
        if category_dir.exists():
            for folder in sorted(category_dir.iterdir()):
                if not folder.is_dir() or folder.is_symlink() or folder.name.startswith("."):
                    continue
                left_report = leave_out_release_files(
                    folder, app_db=config.app_db_path, staging_dir=staging, journal=journal, dry_run=dry_run
                )
                bring_bonuses_up(folder, show=media_type == "tvshow", journal=journal, dry_run=dry_run)
                left_out_total += left_report.success_count
                clean_report.reasons.extend(left_report.reasons)

        # Only run reclean if polluted folders exist
        if has_polluted:
            reclean_report = reclean_folders(category_dir, dry_run=dry_run, journal=journal, media_type=media_type)
            clean_report.success_count += reclean_report.success_count
            clean_report.skip_count += reclean_report.skip_count
            clean_report.error_count += reclean_report.error_count
            clean_report.reasons.extend(reclean_report.reasons)
            # Accumulate rename maps so run_process can revert unmatched recleans.
            clean_report.renames.update(reclean_report.renames)

        # Always run dedup (lightweight fuzzy comparison)
        dedup_merged, dedup_failed = dedup_folders(
            category_dir,
            dry_run=dry_run,
            fuzzy_config=config.fuzzy_match,
            journal=journal,
            media_type=media_type,
            reasons=clean_report.reasons,
        )
        if dedup_merged:
            clean_report.success_count += dedup_merged
            clean_report.reasons.append(
                StepReason(StepReasonCode.CLEAN_DEDUPLICATED, {"name": category_dir.name, "count": dedup_merged})
            )
        if dedup_failed:
            clean_report.error_count += dedup_failed
            clean_report.reasons.append(
                StepReason(StepReasonCode.CLEAN_DEDUP_FAILED, {"name": category_dir.name, "count": dedup_failed})
            )

        if clean_report.error_count > 0:
            cat_status = "error"
        elif clean_report.success_count > 0:
            cat_status = "cleaned"
        else:
            cat_status = "skipped"
        event_bus.emit(ItemProgressed(step="clean", item=str(category_dir.name), status=cat_status))

    # Typed details payload (STEP_REPORT_CONTRACT: CleanDetails). ``renamed`` is
    # the reclean new_name→old_name map (the step's genuinely structured output).
    # ``removed_dirs``/``removed_files`` have no per-name source at this layer
    # (extract/strip/dedup expose counts + detail strings only, not name lists),
    # so they stay honestly empty rather than parsed back out of detail strings.
    clean_report.details_payload = asdict(CleanDetails(renamed=dict(clean_report.renames)))

    log.info(
        "process_clean_complete",
        recleaned=clean_report.success_count,
        skipped=clean_report.skip_count,
        errors=clean_report.error_count,
        extracted=extracted_total,
        sample_stripped=stripped_total,
        extract_failed=extract_failed_total,
        left_out=left_out_total,
    )
    return clean_report


class CleanedItem(NamedTuple):
    """What cleaning one medium folder did.

    Attributes:
        report: The clean's counters, details, warnings and rename.
        folder: Where the medium lives afterwards (its clean name after a reclean).
    """

    report: StepReport
    folder: Path


def clean_item(
    folder: Path,
    config: Config,
    *,
    dry_run: bool = False,
    event_bus: EventBus,
    journal: DestructionPort,
) -> CleanedItem:
    """Clean one medium folder: the clean step's kernel for a tunnel.

    Extracts the release's archives, strips its sample clips, leaves out what else it carried and brings its bonus
    videos up under the medium (all act on the folder they are given, nothing beside it), then re-cleans its name — the
    polluted-name check is the folder's own, where the batch checks the whole
    staging once. The dedup stays the batch's: it compares folders with each other.

    Args:
        folder: The medium folder, directly under its category directory.
        config: Loaded Config, for the sandbox guard and the staging layout.
        dry_run: If True, preview without modifying files.
        event_bus: The bus the folder's ``started`` and terminal events go to.
        journal: The destructive journal every removal and merge of the clean is recorded in.

    Returns:
        The clean's report and the folder's path afterwards.

    Raises:
        SandboxGuardError: In a sandbox, the folder is outside the sandbox's marked,
            mounted roots. Nothing is touched.
        ValueError: The folder is not of the movie or TV category: nothing says it is a medium, nothing is touched.
    """
    from personalscraper.process.bonuses import bring_bonuses_up
    from personalscraper.process.extract import extract_release_archives, strip_sample_artifacts
    from personalscraper.process.reclean import reclean_folder
    from personalscraper.process.release_files import leave_out_release_files
    from personalscraper.sorter.cleaner import NameCleaner

    assert_all_within_sandbox(config, folder)
    if not is_staged_medium(config, folder):
        raise ValueError(f"not a staged movie or TV medium: {folder}")
    event_bus.emit(ItemProgressed(step="clean", item=folder.name, status="started"))
    report = StepReport(name="clean")

    extract_report = extract_release_archives(
        folder, dry_run=dry_run, journal=journal, brought=BroughtFiles(config.app_db_path), holds_media=False
    )
    strip_report = strip_sample_artifacts(
        folder, dry_run=dry_run, journal=journal, holds_media=False, staging_dir=config.paths.staging_dir
    )
    # After the extraction, whose archive may hold the same files, and before the scrape writes ours.
    left_report = leave_out_release_files(
        folder, app_db=config.app_db_path, staging_dir=config.paths.staging_dir, journal=journal, dry_run=dry_run
    )
    tvshows_dir = config.paths.staging_dir / folder_name(find_by_file_type(config, FileType.TVSHOW))
    media_type = "tvshow" if folder.parent == tvshows_dir else "movie"
    bring_bonuses_up(folder, show=media_type == "tvshow", journal=journal, dry_run=dry_run)
    report.error_count += strip_report.error_count
    report.reasons.extend(extract_report.reasons)
    report.reasons.extend(strip_report.reasons)
    report.reasons.extend(left_report.reasons)

    reclean = reclean_folder(folder, NameCleaner(), dry_run, journal=journal, media_type=media_type)
    report.success_count += reclean.report.success_count
    report.skip_count += reclean.report.skip_count
    report.error_count += reclean.report.error_count
    report.reasons.extend(reclean.report.reasons)
    report.renames.update(reclean.report.renames)
    report.details_payload = asdict(CleanDetails(renamed=dict(report.renames)))

    if report.error_count > 0:
        status = "error"
    elif report.success_count > 0:
        status = "cleaned"
    else:
        status = "skipped"
    event_bus.emit(ItemProgressed(step="clean", item=folder.name, status=status))
    log.info(
        "process_clean_item_complete",
        folder=folder.name,
        recleaned=report.success_count,
        extracted=extract_report.success_count,
        sample_stripped=strip_report.success_count,
        extract_failed=extract_report.error_count,
        left_out=left_report.success_count,
    )
    return CleanedItem(report, reclean.folder)


def cleanup_item(
    folder: Path,
    *,
    config: Config,
    dry_run: bool = False,
    event_bus: EventBus,
    journal: DestructionPort,
    whole_trees: bool = False,
) -> StepReport:
    """Remove the empty directories under one folder: the cleanup step's kernel.

    The folder itself is kept. ``run_cleanup`` calls it on each directory it
    sweeps (the category directories, the ingest and « other » directories); a
    tunnel calls it on its own medium's folder.

    Args:
        folder: The directory to sweep.
        config: Loaded Config, for the sandbox guard.
        dry_run: If True, preview without deleting.
        event_bus: The bus the folder's ``started`` and terminal events go to.
        journal: The destructive journal each removal is recorded in.
        whole_trees: Remove only the first-level folders that hold no file at all, never an empty directory
            inside one that holds something.

    Returns:
        StepReport with ``success_count`` = directories removed and their
        relative paths in ``details``.

    Raises:
        SandboxGuardError: In a sandbox, the folder is outside the sandbox's marked,
            mounted roots. Nothing is touched.
    """
    from personalscraper.process.cleanup import cleanup_empty_dirs

    # Sandbox guard (a no-op in prod): a tunnel bypasses run_cleanup's, so the kernel judges its folder.
    assert_all_within_sandbox(config, folder)

    event_bus.emit(ItemProgressed(step="cleanup", item=str(folder.name), status="started"))
    report = cleanup_empty_dirs(
        folder, dry_run=dry_run, journal=journal, staging_dir=config.paths.staging_dir, whole_trees=whole_trees
    )
    # Emit "skipped" when no empty dirs were found in this folder, "removed" otherwise.
    # Aligns with plan phase-07 §7.1 (DESIGN.md §9: removed / skipped).
    terminal_status = "removed" if report.success_count > 0 else "skipped"
    event_bus.emit(
        ItemProgressed(
            step="cleanup",
            item=str(folder.name),
            status=terminal_status,
            details={"removed": report.success_count},
        )
    )
    return report


def run_cleanup(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    *,
    event_bus: EventBus,
    journal: DestructionPort,
) -> StepReport:
    """Run empty directory cleanup on all category directories.

    Args:
        settings: Pipeline configuration.
        dry_run: If True, preview without deleting.
        config: Loaded Config for staging dir name resolution.
            Derives movie/tvshow dir names from staging_dirs.
        event_bus: Required in-process EventBus. Each per-item
        lifecycle transition emits an ``ItemProgressed`` event on the bus.
        journal: The destructive journal each removal is recorded in.

    Returns:
        StepReport with cleanup counts.

    Raises:
        SandboxGuardError: In a sandbox, the staging tree is outside the sandbox's marked,
            mounted roots. Nothing is touched.
    """
    staging = config.paths.staging_dir
    movies_dir = staging / folder_name(find_by_file_type(config, FileType.MOVIE))
    tvshows_dir = staging / folder_name(find_by_file_type(config, FileType.TVSHOW))
    # Sandbox guard (a no-op in prod): no write or purge outside the sandbox's own roots.
    assert_all_within_sandbox(config, staging, movies_dir, tvshows_dir)
    # Artifact-prone dirs: layout debris (e.g. an empty legacy "TV SHOWS/"
    # folder) lands in the ingest dir and gets sorted to the "other" category,
    # where the web UI would present it as a blocked media. Sweeping empty
    # trees here auto-heals that class (operator directive 2026-07-16). A folder that
    # holds something there is a person's: an empty directory inside it is part of it.
    ingest_dir = staging / folder_name(find_ingest_dir(config))
    other_dir = staging / folder_name(find_by_file_type(config, FileType.OTHER))

    cleanup_report = StepReport(name="cleanup")

    for category_dir in (movies_dir, tvshows_dir, ingest_dir, other_dir):
        cat_report = cleanup_item(
            category_dir,
            config=config,
            dry_run=dry_run,
            event_bus=event_bus,
            journal=journal,
            whole_trees=category_dir in (ingest_dir, other_dir),
        )
        cleanup_report.success_count += cat_report.success_count
        cleanup_report.error_count += cat_report.error_count
        cleanup_report.details.extend(cat_report.details)
        cleanup_report.reasons.extend(cat_report.reasons)

    # Typed details payload (STEP_REPORT_CONTRACT: CleanupDetails). ``removed``
    # is the set of removed empty-dir rel-paths: the one machine fact ``details`` still holds
    # (a path, never a sentence). A failed removal is a reason, with no (path, error) pair for ``errors``.
    cleanup_report.details_payload = asdict(CleanupDetails(removed=list(cleanup_report.details), errors=[]))

    log.info("process_cleanup_complete", removed=cleanup_report.success_count)
    return cleanup_report


def run_process(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    interactive: bool = False,
    *,
    event_bus: EventBus,
    registry: ProviderRegistry,
    journal: DestructionPort,
    decisions: DecisionPort | None = None,
) -> tuple[StepReport, StepReport, StepReport]:
    """Run Phase 3: reclean + dedup + scrape + cleanup.

    Each sub-step is isolated so that a crash in one does not prevent
    the others from running (same isolation as Pipeline._run_step).

    Args:
        settings: Pipeline configuration.
        dry_run: If True, preview without modifying files.
        interactive: If True, prompt for ambiguous scrape matches.
        config: Loaded Config passed through to run_clean and run_cleanup
            for staging dir name resolution.
        event_bus: Required in-process EventBus. Each per-item
            lifecycle transition emits an ``ItemProgressed`` event on the bus.
        registry: Required :class:`ProviderRegistry` from the pipeline boot
            sequence. Owns provider instantiation for the scrape sub-step
            (DESIGN §6.1).
        journal: The destructive journal the clean and cleanup sub-steps record in.
        decisions: The decision queue's writer, given by the composition root, for the scrape
            sub-step; ``None`` files no decision.

    Returns:
        Tuple of (clean_report, scrape_report, cleanup_report).
    """
    from personalscraper.scraper.run import run_scrape

    # Error isolation: each sub-step runs independently
    try:
        clean_report = run_clean(settings, dry_run=dry_run, config=config, event_bus=event_bus, journal=journal)
    except Exception as exc:
        log.exception("process_clean_fatal", error=str(exc))
        clean_report = StepReport(
            name="clean",
            error_count=1,
            reasons=[StepReason(StepReasonCode.CRASHED, {"errorClass": type(exc).__name__})],
        )

    try:
        scrape_report = run_scrape(
            settings,
            config=config,
            dry_run=dry_run,
            interactive=interactive,
            event_bus=event_bus,
            registry=registry,
            journal=journal,
            decisions=decisions,
        )
    except Exception as exc:
        log.exception("process_scrape_fatal", error=str(exc))
        scrape_report = StepReport(
            name="scrape",
            error_count=1,
            reasons=[StepReason(StepReasonCode.CRASHED, {"errorClass": type(exc).__name__})],
        )

    # Revert reclean renames for folders the scraper could not match so that
    # they keep their original torrent name and remain rescrape-eligible. The
    # single shared owner (also called by ``Pipeline.run`` for F3 parity)
    # threads the reclean map + unmatched set from the two StepReports.
    revert_unmatched_recleans(config, clean_report, scrape_report, dry_run=dry_run)

    try:
        cleanup_report = run_cleanup(settings, dry_run=dry_run, config=config, event_bus=event_bus, journal=journal)
    except Exception as exc:
        log.exception("process_cleanup_fatal", error=str(exc))
        cleanup_report = StepReport(
            name="cleanup",
            error_count=1,
            reasons=[StepReason(StepReasonCode.CRASHED, {"errorClass": type(exc).__name__})],
        )

    return clean_report, scrape_report, cleanup_report

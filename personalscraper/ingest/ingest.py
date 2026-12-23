"""Main ingest orchestrator — run_ingest() entry point.

Coordinates the boot-wired torrent client, IngestTracker, and atomic file
transfers to move completed torrents from torrents/complete/ to staging area.
The lock is managed by the CLI caller, not by this module.
"""

from __future__ import annotations

import errno
import os
import shutil
import time
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.api.torrent._errors import (
    TorrentAuthError,
    TorrentLockoutError,
    TorrentUnreachableError,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import find_by_file_type, find_ingest_dir, folder_name, staging_path
from personalscraper.config import Settings
from personalscraper.core.delete_permit import SeedObligationChecker
from personalscraper.core.event_bus import EventBus, current_run_uid
from personalscraper.core.media_types import FileType
from personalscraper.core.provenance_port import StagingProvenanceWriter
from personalscraper.core.tags import SEED_PURE
from personalscraper.ingest.tracker import IngestTracker
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.ingest import IngestDetails

if TYPE_CHECKING:
    # Imported under TYPE_CHECKING to mirror AppContext and avoid a circular
    # import: the torrent client modules transitively reach back into config.
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.api.torrent.transmission import TransmissionClient

log = get_logger("ingest")

STAGING_TMP_PREFIX = ".ingest_tmp_"


def _is_orphan_tracker_entry(entry: dict[str, object], ingest_dir: Path | None = None) -> bool:
    """Return ``True`` when a tracker entry's recorded destination is gone.

    Used to detect *orphan tracker entries*: items recorded as ``"copied"`` in
    ``ingested_torrents.json`` whose ``dest_path`` no longer exists on disk —
    typically because a downstream step (sort/process/dispatch) silently
    failed and removed the staging copy without producing a final
    destination. The tracker keeps skipping the hash on every subsequent
    ingest and the operator never sees the item lost.

    The check is intentionally conservative: it relies on the explicit
    ``dest_path`` field stored at ingest time. Legacy entries written before
    ``dest_path`` was recorded return ``False`` (no opinion) so the probe
    never produces false positives on torrents whose destination was never
    captured. Filename-based heuristics are not used here because the
    canonical downstream folder name diverges from the torrent name in
    too many lawful ways (year suffix, translated title, season layout).

    The ``ingest_dir`` argument suppresses a pervasive false positive: when
    sort moves the freshly-ingested file out of the ingest staging dir
    (e.g. ``097-TEMP``) into a category dir (``002-TVSHOWS``), the tracker
    keeps the old path.  Recorded paths inside ``ingest_dir`` that no
    longer exist are therefore *expected* — sort completed successfully —
    rather than orphaned.  Without this carve-out the warning fires on
    every pipeline run after the first successful sort, drowning the
    legitimate "downstream silently failed" signal.

    Args:
        entry: A single tracker dict as returned by
            :meth:`personalscraper.ingest.tracker.IngestTracker.get_entry`.
        ingest_dir: Resolved ingest staging directory.  When provided,
            ``dest_path`` values inside it are treated as "naturally moved
            by sort" and not flagged.

    Returns:
        ``True`` when ``entry['dest_path']`` is set, the path does not
        exist on disk, and (when ``ingest_dir`` is provided) the path is
        not inside the ingest staging area.
    """
    raw_dest = entry.get("dest_path") if isinstance(entry, dict) else None
    if not isinstance(raw_dest, str) or not raw_dest:
        return False
    dest_path = Path(raw_dest)
    if dest_path.exists():
        return False
    if ingest_dir is not None:
        try:
            dest_path.resolve().relative_to(ingest_dir.resolve())
        except (OSError, ValueError):
            # Recorded path is outside the ingest staging dir — it's a
            # final-destination path whose disappearance is a real
            # orphan signal.
            return True
        # Recorded path was inside the ingest staging dir; sort
        # consumed it, no longer interesting.
        return False
    return True


def _get_dir_size(path: Path) -> int:
    """Calculate total size of a directory tree in bytes.

    Uses ``os.scandir`` recursively rather than ``Path.rglob('*')`` +
    ``Path.stat()``: scandir returns DirEntry objects whose ``stat()``
    method reads from the same syscall used to enumerate the directory,
    saving one ``stat()`` per file on filesystems where ``rglob`` would
    issue a separate one (notably NTFS-via-macFUSE on USB).

    Handles permission errors gracefully to avoid crashing the ingest
    step on a single inaccessible file.  Broken symlinks are silently
    skipped (DirEntry.is_file() returns False for them when
    ``follow_symlinks=False``).

    Args:
        path: Directory or file path to measure.

    Returns:
        Total size in bytes.  For a file, returns its size directly.
    """
    if path.is_file():
        return path.stat().st_size

    total = 0
    pending: list[str] = [str(path)]
    while pending:
        current = pending.pop()
        try:
            it = os.scandir(current)
        except OSError as exc:
            log.warning("cannot_scan_dir", path=current, error=str(exc))
            continue
        with it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    log.warning("cannot_stat_file", path=entry.path)
    return total


def _file_sizes(path: Path) -> dict[str, int] | None:
    """List every file of a file or directory tree with its size, keyed on its relative path.

    Unlike :func:`_get_dir_size`, which estimates, this is a figure to verify a transfer with: an
    entry that cannot be listed or stat-ed makes the whole listing unknown.

    Args:
        path: Directory or file path to list.

    Returns:
        Relative path to size of each file (``{".": size}`` for a file), or ``None`` when one entry
        could not be read.
    """
    if path.is_file():
        return {".": path.stat().st_size}
    sizes: dict[str, int] = {}
    pending: list[str] = [str(path)]
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        sizes[os.path.relpath(entry.path, path)] = entry.stat(follow_symlinks=False).st_size
        except OSError as exc:
            log.warning("transfer_size_unknown", path=current, error=str(exc))
            return None
    return sizes


def _verify_transfer(source: Path, dest: Path) -> bool:
    """Verify that dest holds exactly the files of source, each with the same size.

    The trees are compared whole: the same relative paths (so the same file count) and the same size
    for each file. Contents are not read. A tree with an entry that could not be read never verifies.

    Args:
        source: Original source path.
        dest: Transferred destination path.

    Returns:
        True if every file matches and every entry of both trees was read.
    """
    if not dest.exists():
        return False
    source_sizes = _file_sizes(source)
    return source_sizes is not None and source_sizes == _file_sizes(dest)


def _sweep_ingest_orphans(ingest_dir: Path, *, dry_run: bool, recover_orphans: bool) -> int:
    """Sweep ``.ingest_tmp_*`` orphans via the single-owner crash-recovery sweep.

    Standalone ``personalscraper ingest`` (``recover_orphans=True``) owns its
    own crash-recovery sweep of the ingest dir. In a full pipeline run boot
    already swept it once (the :class:`~personalscraper.pipeline_steps.IngestStep`
    passes ``recover_orphans=False``), so this is a no-op — no double-execution.

    Args:
        ingest_dir: The ingest directory to sweep.
        dry_run: Whether the ingest step is a preview (sweep is SKIP-in-dry-run).
        recover_orphans: When False, boot already swept — do nothing.

    Returns:
        Number of orphaned temp directories removed.
    """
    if not recover_orphans:
        return 0
    # Imported lazily to avoid a dispatch↔ingest import cycle at module load.
    from personalscraper.dispatch.crash_recovery import RootKind, SweepRoot, sweep_orphans

    return sweep_orphans([SweepRoot(ingest_dir, RootKind.INGEST_DIR)], dry_run=dry_run)


def _check_disk_space(staging_dir: Path, required_bytes: int, min_free_gb: int) -> bool:
    """Check if staging disk has enough free space.

    Args:
        staging_dir: Path on the target filesystem.
        required_bytes: Space needed for the transfer (bytes).
        min_free_gb: Minimum free space threshold (GB).

    Returns:
        True if there is enough space.
    """
    usage = shutil.disk_usage(staging_dir)
    free_after = usage.free - required_bytes
    return free_after >= min_free_gb * (1024**3)


def _discard_tmp(tmp_dest: Path) -> None:
    """Remove a ``.ingest_tmp_`` copy this module made, best effort.

    Args:
        tmp_dest: The temporary copy, whole or partial.
    """
    try:
        if tmp_dest.is_dir() and not tmp_dest.is_symlink():
            shutil.rmtree(tmp_dest)
        elif os.path.lexists(tmp_dest):
            tmp_dest.unlink()
    except OSError as cleanup_err:
        log.warning("cleanup_failed_after_transfer", path=str(tmp_dest), error=str(cleanup_err))


def _copy_verified(source: Path, dest: Path) -> bool:
    """Copy *source* to a temporary sibling of *dest*, verify it, and only then rename it to *dest*.

    *dest* never holds a partial copy: a copy that raises or does not verify is removed from its
    temporary place and *dest* is not touched. The source is never touched.

    Args:
        source: Source path.
        dest: Final destination; free.

    Returns:
        True once *dest* holds the verified copy, False when the copy did not verify.

    Raises:
        OSError: The copy or the final rename failed; the temporary copy is removed first.
    """
    tmp_dest = dest.parent / f"{STAGING_TMP_PREFIX}{dest.name}"
    try:
        if source.is_dir():
            shutil.copytree(source, tmp_dest)
        else:
            tmp_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, tmp_dest)
        if not _verify_transfer(source, tmp_dest):
            log.error("transfer_size_mismatch", source=str(source), tmp=str(tmp_dest))
            _discard_tmp(tmp_dest)
            return False
        # Atomic rename (same filesystem): the only moment dest comes to exist.
        os.rename(tmp_dest, dest)
    except OSError:
        _discard_tmp(tmp_dest)
        raise
    return True


def transfer_torrent(source: Path, dest: Path, copy: bool, dry_run: bool = False) -> bool:
    """Transfer a torrent's content to staging via atomic copy or move.

    A destination only ever appears whole, and a place already taken is refused. For copy (seeding
    torrents): copies to a .ingest_tmp_ sibling, verifies it file by file, then renames it atomically.
    For move (stopped torrents): renames the source, atomic on one filesystem; a rename across volumes
    (``EXDEV``) copies, verifies, renames, and only then removes the source.

    Args:
        source: Source path in torrents/complete/.
        dest: Destination path in staging area; must not exist.
        copy: True to copy (torrent is seeding), False to move.
        dry_run: If True, log the action without performing it.

    Returns:
        True if transfer succeeded (or dry_run), False on failure; on False the source is whole and
        no partial copy was left at *dest*.
    """
    action = "copy" if copy else "move"

    if dry_run:
        log.info("transfer_dry_run", source=str(source), dest=str(dest), action=action)
        return True

    # os.rename replaces a file or an empty folder at dest: never a move onto a taken place.
    if os.path.lexists(dest):
        log.error("transfer_dest_exists", source=str(source), dest=str(dest), action=action)
        return False

    try:
        if copy:
            if not _copy_verified(source, dest):
                return False
        else:
            try:
                os.rename(source, dest)
            except OSError as exc:
                # Any refusal but a volume boundary touches nothing.
                if exc.errno != errno.EXDEV:
                    raise
                # Another volume: the source goes only once dest holds its verified copy.
                if not _copy_verified(source, dest):
                    return False
                try:
                    shutil.rmtree(source) if source.is_dir() else source.unlink()
                except OSError as rm_err:
                    # dest is whole and verified; what is left of the source is only a duplicate.
                    log.warning("transfer_source_left", source=str(source), dest=str(dest), error=str(rm_err))

            if not dest.exists():
                log.error("transfer_dest_missing", source=str(source), dest=str(dest))
                return False

        log.info("transfer_complete", source=str(source), dest=str(dest), action=action)
        return True

    except (OSError, PermissionError) as e:
        log.error("transfer_failed", source=str(source), dest=str(dest), error=str(e))
        return False


def run_ingest(
    settings: Settings,
    *,
    dry_run: bool = False,
    ingest_dir: Path | None = None,
    staging_dir: Path | None = None,
    config: Config,
    event_bus: EventBus,
    torrent_client: QBitClient | TransmissionClient | None = None,
    seed_checker: SeedObligationChecker | None = None,
    provenance: StagingProvenanceWriter | None = None,
    recover_orphans: bool = True,
) -> StepReport:
    """Run the ingest pipeline step.

    Lists completed torrents via the boot-wired torrent client and transfers
    new ones to the staging area. The lock is managed by the CLI caller.

    Args:
        settings: Pipeline configuration.
        dry_run: If True, preview actions without modifying the filesystem.
        ingest_dir: Absolute path to the ingest directory ({ingest_dir}/).
            When None, resolved from ``config`` via find_ingest_dir.
        staging_dir: Explicit staging area override. When None, resolved from
            ``config.paths.staging_dir``.
        config: Loaded Config instance (required) for staging dir name resolution.
        event_bus: Required in-process EventBus. Each per-torrent lifecycle
            transition emits an ``ItemProgressed`` event on the bus.
        torrent_client: Boot-wired torrent client read from
            ``AppContext.torrent_client`` (DESIGN D3). ``None`` when no torrent
            client is configured (DESIGN D9); in that case the step returns an
            error report instead of building one inline.
        seed_checker: Optional :class:`SeedObligationChecker` (the acquire
            ``DeleteAuthority`` injected at the composition root via the core
            port). Drives the fail-safe copy-vs-move decision (§7 HnR): a
            paused torrent that still owes a seed is copied, not moved. ``None``
            ⇒ the decision relies on the live seeding probe alone.
        provenance: Optional advisory provenance writer (the acquire store's
            ``staging_provenance`` sub-store, injected via the core port). Links
            each ingested torrent's hash → its staging folder for the #30
            deterministic scrape. Best-effort + no-op for an untracked
            (manual/direct) grab; ``None`` ⇒ no provenance is recorded.
        recover_orphans: When True (standalone ingest), sweep ``.ingest_tmp_*``
            orphans before ingesting. The full-run
            :class:`~personalscraper.pipeline_steps.IngestStep` passes False
            because boot already swept once per run (PIPELINE-CORE-07).

    Returns:
        StepReport with success/skip/error counts and details.
    """
    report = StepReport(name="ingest")
    # Typed-payload accumulators (STEP_REPORT_CONTRACT: IngestDetails). Populated
    # alongside the report counters as each torrent is classified. Skip reasons
    # that are NOT "already present" (ratio/seed-pure/insufficient-space) and the
    # step-level qBittorrent errors are intentionally not represented — the
    # dataclass has no field for them (honest under-representation, not a metric
    # invented here).
    _copied: list[str] = []
    _skipped_present: list[str] = []
    _failed: list[tuple[str, str]] = []

    # Resolve ingest_dir + staging_dir up-front so both the orphan-tracker
    # probe and the per-torrent transfer path use the same paths.
    resolved_ingest_dir: Path = ingest_dir if ingest_dir is not None else staging_path(config, find_ingest_dir(config))
    resolved_ingest_dir.mkdir(parents=True, exist_ok=True)
    resolved_staging_dir: Path = staging_dir if staging_dir is not None else config.paths.staging_dir

    # Crash-recovery orphan sweep (single owner). Standalone ingest owns its
    # own sweep; inside a full pipeline run boot already swept
    # (``recover_orphans=False`` ⇒ no double-execution).
    _sweep_ingest_orphans(resolved_ingest_dir, dry_run=dry_run, recover_orphans=recover_orphans)

    # Torrent client is boot-wired into AppContext (DESIGN D3) and read here
    # rather than built inline. None when no torrent client is configured
    # (DESIGN D9) — surface a clear error instead of silently doing nothing.
    client = torrent_client
    if client is None:
        log.warning(
            "ingest_no_torrent_client",
            hint="Set torrent.active in torrent.json5 to enable torrent ingestion",
        )
        report.error_count = 1
        report.details.append("No torrent client configured — set torrent.active in torrent.json5")
        return report

    try:
        try:
            torrents = client.get_completed()
            active_hashes = client.get_all_hashes()
            log.info("torrents_found", completed=len(torrents), total=len(active_hashes))

            tracker = IngestTracker(config.paths.data_dir / "ingested_torrents.json")

            # Clean tracker of removed torrents
            tracker.cleanup(active_hashes)

            content_missing_count = 0
            consecutive_errors = 0
            last_error_type = None
            for torrent in torrents:
                name = torrent.name
                torrent_hash = torrent.hash

                event_bus.emit(ItemProgressed(step="ingest", item=name, status="started"))

                try:
                    # Skip already ingested
                    if tracker.is_ingested(torrent_hash):
                        log.debug("already_ingested", name=name)
                        report.skip_count += 1
                        _skipped_present.append(name)
                        # Orphan-tracker safety net: when a prior ingest
                        # recorded a dest_path and that file/directory has
                        # since vanished without a successor on disk, the
                        # tracker is silently lying — a likely sign of a
                        # mid-pipeline failure. Surface it so the operator
                        # can remove the entry and re-ingest. Legacy
                        # entries without dest_path are skipped (the helper
                        # returns False on missing field).
                        entry = tracker.get_entry(torrent_hash)
                        if entry is not None and _is_orphan_tracker_entry(entry, resolved_ingest_dir):
                            dest_str = str(entry.get("dest_path", ""))
                            warning_msg = (
                                f"{name}: tracker says ingested but recorded "
                                f"dest_path '{dest_str}' no longer exists — orphan entry"
                            )
                            log.warning(
                                "ingest.orphan_tracker_entry",
                                hash=torrent_hash,
                                name=name,
                                dest_path=dest_str,
                            )
                            report.warnings.append(warning_msg)
                        event_bus.emit(
                            ItemProgressed(
                                step="ingest", item=name, status="skipped", details={"reason": "already_ingested"}
                            )
                        )
                        continue

                    # Skip torrents that have not yet reached the minimum ratio threshold.
                    # config.ingest.min_ratio == 0.0 (default) disables this guard so
                    # existing deployments that don't configure a threshold are unaffected.
                    torrent_ratio = getattr(torrent, "ratio", None)
                    if torrent_ratio is None:
                        # Attribute absent: warn so operators can diagnose silent skips
                        # when min_ratio > 0.0 causes the torrent to fall through to the
                        # guard below (0.0 < min_ratio → skip with no other diagnostic).
                        log.warning(
                            "ingest.torrent_ratio_missing",
                            hash=torrent_hash,
                            name=name,
                        )
                        torrent_ratio = 0.0
                    if config.ingest.min_ratio > 0.0 and torrent_ratio < config.ingest.min_ratio:
                        log.info(
                            "ingest.ratio_below_threshold",
                            name=name,
                            ratio=torrent_ratio,
                            min_ratio=config.ingest.min_ratio,
                        )
                        report.skip_count += 1
                        event_bus.emit(
                            ItemProgressed(
                                step="ingest",
                                item=name,
                                status="skipped",
                                details={"reason": "ratio_below_threshold"},
                            )
                        )
                        continue

                    # Skip torrents tagged seed-pure — they were downloaded
                    # only for ratio seeding and must never enter the media
                    # library. This check is unconditional (no config gate).
                    # Check order: already-ingested → ratio → seed-pure →
                    # content resolution.
                    # ``tags`` is read defensively (mirroring the ratio guard's
                    # ``getattr(torrent, "ratio", None)``): a degenerate provider
                    # response may omit the attribute, in which case the torrent
                    # simply carries no tags and is never treated as seed-pure.
                    torrent_tags = getattr(torrent, "tags", None) or []
                    if SEED_PURE in torrent_tags:
                        log.info(
                            "ingest.seed_pure_skipped",
                            name=name,
                            tags=torrent_tags,
                        )
                        report.skip_count += 1
                        event_bus.emit(
                            ItemProgressed(
                                step="ingest",
                                item=name,
                                status="skipped",
                                details={"reason": "seed_pure"},
                            )
                        )
                        continue

                    # Resolve content path — if missing, check if already in staging
                    source = client.get_content_path(torrent)
                    if not source.exists():
                        # Check staging dirs for this content (already ingested pre-tracker).
                        _movies_dir = folder_name(find_by_file_type(config, FileType.MOVIE))
                        _tvshows_dir = folder_name(find_by_file_type(config, FileType.TVSHOW))
                        staging_dirs = [
                            resolved_staging_dir / _movies_dir,
                            resolved_staging_dir / _tvshows_dir,
                            resolved_ingest_dir,
                        ]
                        # Find the actual staging path so the orphan probe can
                        # validate it on subsequent runs.
                        staging_dest = next(
                            (d / source.name for d in staging_dirs if (d / source.name).exists()),
                            None,
                        )
                        if staging_dest is not None:
                            log.info("already_in_staging", name=name)
                            tracker.mark_ingested(
                                torrent_hash,
                                name,
                                "found_in_staging",
                                dest_path=str(staging_dest),
                            )
                            report.skip_count += 1
                            _skipped_present.append(name)
                            event_bus.emit(
                                ItemProgressed(
                                    step="ingest",
                                    item=name,
                                    status="skipped",
                                    details={"reason": "found_in_staging"},
                                )
                            )
                        else:
                            log.warning("content_missing", name=name, path=str(source))
                            content_missing_count += 1
                            report.skip_count += 1
                            _failed.append((name, "content_missing"))
                            report.warnings.append(f"{name}: content path missing ({source})")
                            event_bus.emit(
                                ItemProgressed(
                                    step="ingest",
                                    item=name,
                                    status="failed",
                                    details={"error": "content_missing"},
                                )
                            )
                        continue

                    # Destination in {ingest_dir}/ (sort picks up from here)
                    dest = resolved_ingest_dir / source.name
                    if dest.exists():
                        # Already ingested only when it verifies against the source: a partial
                        # destination left by a failed transfer is a collision, never marked done.
                        if not _verify_transfer(source, dest):
                            log.error("ingest.dest_collision", name=name, source=str(source), dest=str(dest))
                            report.error_count += 1
                            _failed.append((name, "dest_collision"))
                            report.details.append(f"{name}: destination exists and does not match the source")
                            event_bus.emit(
                                ItemProgressed(
                                    step="ingest", item=name, status="failed", details={"error": "dest_collision"}
                                )
                            )
                            continue
                        log.info("already_exists", name=name, dest=str(dest))
                        report.skip_count += 1
                        _skipped_present.append(name)
                        # Still mark as ingested to avoid re-checking
                        tracker.mark_ingested(torrent_hash, name, "skipped_exists", dest_path=str(dest))
                        event_bus.emit(
                            ItemProgressed(
                                step="ingest", item=name, status="skipped", details={"reason": "already_exists"}
                            )
                        )
                        continue

                    # Check disk space
                    source_size = _get_dir_size(source)
                    min_free = config.thresholds.min_free_space_staging_gb
                    if not _check_disk_space(resolved_ingest_dir, source_size, min_free):
                        log.warning("insufficient_space", name=name, size_mb=source_size // (1024 * 1024))
                        report.skip_count += 1
                        report.warnings.append(f"{name}: insufficient disk space")
                        event_bus.emit(
                            ItemProgressed(
                                step="ingest",
                                item=name,
                                status="skipped",
                                details={"reason": "insufficient_space"},
                            )
                        )
                        continue

                    # Copy-vs-move — fail-safe toward COPY (§7, HnR). A live
                    # seeding torrent is copied (its payload keeps seeding). A
                    # torrent that is NOT seeding right now (paused, stopped, a
                    # transient client hiccup) but still carries an ACTIVE seed
                    # obligation is ALSO copied — moving it would destroy the
                    # download-dir payload and break a seed the tracker still
                    # expects (a hit-and-run). Only a torrent that is neither
                    # seeding nor obligated is moved (space reclaim).
                    owes_seed = seed_checker is not None and seed_checker.has_active_obligation(torrent_hash)
                    force_copy = getattr(config.ingest, "force_copy", False)
                    is_copy = force_copy or client.is_seeding(torrent) or owes_seed
                    action = "copied" if is_copy else "moved"
                    success = transfer_torrent(source, dest, copy=is_copy, dry_run=dry_run)

                    if success:
                        report.success_count += 1
                        _copied.append(name)
                        report.details.append(f"{name} → {action}")
                        # Provenance (advisory / best-effort): link this torrent's hash
                        # to its freshly-ingested staging folder so the scrape resolves
                        # identity deterministically (#30). No-op for an untracked
                        # (manual/direct) grab; a write error never fails the ingest.
                        if provenance is not None and not dry_run:
                            try:
                                provenance.set_ingest(
                                    torrent_hash,
                                    ingest_path=str(dest),
                                    ingested_at=int(time.time()),
                                    run_uid=current_run_uid(),  # F3: the ingesting run (None outside a run)
                                )
                            except Exception as exc:  # noqa: BLE001 — advisory: never fails ingest
                                log.warning("ingest_provenance_write_failed", name=name, error=str(exc))
                        event_bus.emit(
                            ItemProgressed(
                                step="ingest",
                                item=name,
                                status="copied",
                                details={"action": action, "dest": str(dest)},
                            )
                        )
                        if not dry_run:
                            tracker.mark_ingested(torrent_hash, name, action, dest_path=str(dest))
                            # A MOVE relocated the payload out of the download
                            # dir — the torrent can no longer seed. Leaving it
                            # registered in the client turns it into a
                            # missingFiles/error torrent (a dangling "en erreur"
                            # entry, cf. the downloads panel). Remove it from the
                            # client (files already moved, so delete_files=False).
                            # Fail-soft: a client error must not fail the ingest.
                            if not is_copy:
                                try:
                                    client.delete(torrent_hash, delete_files=False)
                                    log.info("ingest.torrent_removed_after_move", hash=torrent_hash, name=name)
                                except Exception as exc:  # noqa: BLE001 — client cleanup is best-effort
                                    log.warning(
                                        "ingest.torrent_remove_failed",
                                        hash=torrent_hash,
                                        name=name,
                                        error=str(exc),
                                    )
                                    report.warnings.append(
                                        f"{name} : déplacé mais non retiré du client torrent ({exc})"
                                    )
                    else:
                        report.error_count += 1
                        _failed.append((name, "transfer_failed"))
                        report.details.append(f"{name}: transfer failed")
                        event_bus.emit(
                            ItemProgressed(
                                step="ingest",
                                item=name,
                                status="failed",
                                details={"error": "transfer failed"},
                            )
                        )

                except Exception as torrent_err:
                    # Isolate per-torrent failures so other torrents still process.
                    # OSError/PermissionError from filesystem operations are the most
                    # common — a bad disk sector should not block the whole batch.
                    log.error(
                        "torrent_ingest_failed",
                        name=name,
                        error=str(torrent_err),
                        exc_info=True,
                    )
                    report.error_count += 1
                    _failed.append((name, f"{type(torrent_err).__name__}: {torrent_err}"))
                    report.details.append(f"{name}: {type(torrent_err).__name__}: {torrent_err}")
                    event_bus.emit(
                        ItemProgressed(
                            step="ingest",
                            item=name,
                            status="failed",
                            details={"error": str(torrent_err)},
                        )
                    )

                    # Abort on 2 consecutive identical errors (systemic failure)
                    err_key = type(torrent_err).__name__
                    if err_key == last_error_type:
                        consecutive_errors += 1
                    else:
                        consecutive_errors = 1
                        last_error_type = err_key
                    if consecutive_errors >= 2:
                        log.error(
                            "systemic_failure_detected",
                            error_type=err_key,
                            count=consecutive_errors,
                        )
                        report.details.append(f"Aborted: {consecutive_errors} consecutive {err_key} failures")
                        break

            # Escalate if ALL completed torrents had missing content paths
            # — likely means the source volume is unmounted
            if content_missing_count and content_missing_count == len(torrents):
                log.error(
                    "all_content_missing",
                    count=content_missing_count,
                )
                report.error_count += 1
                report.details.append(
                    f"ALL {content_missing_count} torrents have missing content. Check: is the source volume mounted?"
                )
        finally:
            if hasattr(client, "logout"):
                try:
                    client.logout()
                except Exception:
                    pass

    except TorrentLockoutError as e:
        # Family-neutral: the torrent client's anti-ban lockout is active. The
        # client layer translated its provider-specific lockout exception here.
        log.exception("ingest_qbit_auth_lockout", error=str(e))
        report.error_count += 1
        report.details.append(f"qBittorrent auth lockout active: {e.message}")
    except TorrentAuthError as e:
        # Family-neutral auth rejection. http_status distinguishes the operator
        # remedy: 403 = IP-banned by the client's Web-UI ban list, 401 = wrong
        # credentials. The client layer already baked the actionable guidance
        # into ``e.message`` (with the offending op); surface it verbatim.
        if e.http_status == 403:
            log.exception("ingest_qbit_forbidden", error=str(e))
        else:
            log.exception("ingest_qbit_login_failed", error=str(e))
        report.error_count += 1
        report.details.append(e.message)
    except TorrentUnreachableError as e:
        log.exception("ingest_qbit_unreachable", error=str(e))
        report.error_count += 1
        report.details.append(e.message)
    except Exception as e:  # noqa: BLE001 — safety catch-all for tracker I/O and unexpected qbittorrentapi changes; preserves pipeline continuation on unknown failures
        # Safety catch-all for unexpected errors (e.g. tracker I/O, unexpected API changes)
        log.exception("ingest_unexpected_error", error=str(e), error_type=type(e).__name__)
        report.error_count += 1
        report.details.append(f"Ingest failed: {type(e).__name__}: {e}")

    # Typed details payload (STEP_REPORT_CONTRACT: IngestDetails), flattened to a
    # JSON-safe dict for envelope round-trip + standalone-CLI consistency.
    report.details_payload = asdict(
        IngestDetails(copied=_copied, skipped_already_present=_skipped_present, failed=_failed)
    )

    log.info(
        "ingest_complete",
        success=report.success_count,
        skipped=report.skip_count,
        errors=report.error_count,
        dry_run=dry_run,
    )
    return report

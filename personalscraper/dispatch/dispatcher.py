"""Media dispatch orchestrator: replace, merge, and move operations.

Handles cross-filesystem transfers from the staging area (``paths.staging_dir``)
to storage disks using rsync for reliability. Movies are replaced (delete old
+ move new), TV shows are merged (add new episodes).

Dispatcher accepts ``Config`` as first argument. Category routing uses
``conf.resolver.pick_disk_for`` and ``conf.resolver.folder_for``. The
``category`` parameter is a category_id (e.g. ``"movies"``) rather than
a legacy label (e.g. ``"films"``).

Module-split: core logic lives in ``_movie.py``, ``_tv.py``, ``_transfer.py``
and ``_types.py``. This file is a thin orchestrator with delegator methods
for backward-compatible calls from ``_move_new`` and tests.
"""

from __future__ import annotations

import os
import shutil
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.config import Settings
from personalscraper.core import disk_space
from personalscraper.core.delete_permit import AllowAllPermit, DeletePermit, SeedObligationRecorder
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.dispatch import _movie, _transfer, _tv
from personalscraper.dispatch._types import DispatchError, ExistingCopyUnknown, FilingPrecedencePort
from personalscraper.dispatch._types import DispatchResult as DispatchResult
from personalscraper.dispatch.commit_record import (
    Commit,
    NotBegun,
    NotProven,
    current_filing,
    facts_of,
    files_below,
    is_video,
    size_of,
    sync_files,
)
from personalscraper.dispatch.copy_hold import holding_copy
from personalscraper.dispatch.crash_recovery import dispatch_tmp_dir
from personalscraper.dispatch.disk_scanner import get_disk_configs
from personalscraper.dispatch.filing_progress import announce_turn
from personalscraper.dispatch.filing_signal import announce_filed
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.indexer._fs_capability import NTFS_MACFUSE, FilesystemCapability, resolve_capability
from personalscraper.io_utils import sync_folder
from personalscraper.logger import get_logger
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.verify.verifier import VerifyResult

if TYPE_CHECKING:
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus

log = get_logger("dispatcher")


def _resolve_disk_capability(disk: DiskConfig) -> FilesystemCapability:
    """Resolve the :class:`FilesystemCapability` for a disk.

    Thin delegate to the shared
    :func:`personalscraper.indexer._fs_capability.resolve_capability` resolver,
    which is the single source of truth used by BOTH the dispatch (transfer)
    layer and the indexer scanner.  Behaviour is identical to the historical
    inline logic — an explicit ``disk.fs_type`` override beats auto-detection,
    otherwise the mount table is probed, and an unmounted / unrecognised disk
    falls back to the NTFS-safe ``"unknown"`` capability.

    Args:
        disk: The :class:`DiskConfig` whose capability is needed.

    Returns:
        The capability from the explicit override, the auto-detected mount
        fs-type, or the ``"unknown"`` (NTFS-safe) capability when detection
        fails.
    """
    return resolve_capability(str(disk.path), disk.fs_type)


class Dispatcher:
    """Orchestrate media dispatch to storage disks.

    Handles replace (movies), merge (TV shows), and new item placement
    using rsync for cross-filesystem transfers.

    Accepts ``Config`` as first argument; routing uses
    ``conf.resolver.pick_disk_for`` and ``conf.resolver.folder_for``.

    Attributes:
        dry_run: If True, preview operations without transferring.
    """

    def __init__(
        self,
        config: Config,
        settings: Settings,
        index: MediaIndex,
        dry_run: bool = False,
        *,
        event_bus: EventBus,
        permit: DeletePermit = AllowAllPermit(),
        recorder: SeedObligationRecorder = AllowAllPermit(),
        destruction: DestructionPort | None = None,
    ):
        """Initialize the dispatcher.

        Args:
            config: Loaded Config with disk definitions and category mapping.
            settings: Pipeline settings with numeric thresholds and credentials.
            index: Media index for existing media lookup.
            dry_run: If True, preview without modifying files.
            event_bus: Required :class:`EventBus`. ``_movie.dispatch_movie``
                and ``_tv.dispatch_tvshow`` emit :class:`ItemDispatched`
                after every successful real transfer (dry-run never emits,
                by design — the catalog only records completed transfers).
            permit: Injected :class:`DeletePermit` consulted before any
                media deletion (default: ``AllowAllPermit`` — always permit).
            recorder: Injected :class:`SeedObligationRecorder` for recording
                seed obligations at dispatch time (default:
                ``AllowAllPermit`` — no-op).
            destruction: The destructive journal, given by the composition root, that every
                overwrite, delete or metadata refresh of the library is recorded in; ``None``
                records nothing (a caller that has none, a preview).

        Raises:
            DispatchError: If rsync is not available.
        """
        self.config = config
        self.settings = settings
        self.index = index
        self.dry_run = dry_run
        self._event_bus = event_bus
        self._permit = permit
        self._recorder = recorder
        self._destruction = destruction
        self._disk_configs = get_disk_configs(config)

        # Resolve the filesystem capability per dest disk once (not per file).
        # An explicit ``disk.fs_type`` override beats auto-detection; otherwise
        # each disk auto-detects its fs-type via the mount-table probe. An
        # unmounted/unrecognised disk falls back to the NTFS-safe "unknown"
        # capability (see _resolve_disk_capability).
        self._disk_capabilities: dict[str, FilesystemCapability] = {
            disk.id: _resolve_disk_capability(disk) for disk in self._disk_configs
        }

        # Verify rsync is available
        if not shutil.which("rsync"):
            raise DispatchError("rsync is required but not found in PATH")

    # ------------------------------------------------------------------
    # Internal helpers (kept inline -- orchestrator-level logic)
    # ------------------------------------------------------------------

    def process(
        self,
        verified: list[VerifyResult],
    ) -> list[DispatchResult]:
        """Process verified media items for dispatch.

        Orphan-temp recovery is the single-owner crash-recovery sweep
        (:func:`personalscraper.dispatch.crash_recovery.sweep_orphans`),
        driven once per run by the caller (pipeline boot / ``run_dispatch``)
        rather than here — this method only moves the verified items.

        Args:
            verified: List of VerifyResult from the verify step.

        Returns:
            List of DispatchResult for each item.
        """
        results: list[DispatchResult] = []

        for position, vr in enumerate(verified, start=1):
            announce_turn(position, len(verified))
            # F8 real lifecycle: emit ``started`` from INSIDE the per-item loop,
            # BEFORE this item's dispatch work runs. The terminal ``ItemProgressed``
            # (+ counters) is recorded by ``run_dispatch`` from the returned results.
            self._event_bus.emit(ItemProgressed(step="dispatch", item=vr.media_path.name, status="started"))
            if not vr.category:
                results.append(
                    DispatchResult(
                        source=vr.media_path,
                        action="skipped",
                        reason="No category assigned",
                        step_reason=StepReason(StepReasonCode.DISPATCH_NO_CATEGORY, {"name": vr.media_path.name}),
                    )
                )
                continue
            if vr.media_type == "movie":
                results.append(self.dispatch_movie(vr.media_path, vr.category))
            else:
                results.append(self.dispatch_tvshow(vr.media_path, vr.category))

        return results

    def _resolve_existing_on_filesystem(
        self,
        name: str,
        media_type: str,
        media_dir: Path | None = None,
    ) -> IndexEntry | None:
        """Resolve an existing entry for ``name`` validated against the filesystem.

        media_index can drift when the user moves folders manually between disks.
        This helper trusts the filesystem over the index :

        1. Look up ``name`` in the in-memory index.
        2. If the stored path still exists -> return the entry unchanged.
        3. If not -> scan every configured disk for a directory named exactly
           ``name`` (under any category folder). If found, return a synthetic
           IndexEntry pointing at the real location (disk_id + path resolved
           from filesystem). Index maintenance is handled by the write-through
           and indexer scan paths.
        4. If nowhere on any disk -> return ``None`` (truly new), but only when every
           configured disk was read: a disk that is not mounted or whose root cannot be
           listed may hold the medium, so the answer is then unknown.

        Args:
            name: Directory name (source folder basename).
            media_type: ``"movie"`` or ``"tvshow"``.
            media_dir: Staging directory of the item being dispatched, passed
                through to the index so a name miss can fall back to a
                canonical-provider-id match (recognising the same title on disk
                under a different folder name).

        Returns:
            IndexEntry with a validated (existing) path, or ``None`` if the
            item is not present on any disk.

        Raises:
            ExistingCopyUnknown: The medium was found on no disk read and at least one
                configured disk could not be read.
        """
        entry = self.index.find(
            name,
            media_type,
            media_dir=media_dir,
        )
        if entry is not None and Path(entry.path).exists():
            return entry

        # Index says a location that doesn't exist -- scan disks for reality.
        # Probe the staging name and, for a provider-id match whose stored path
        # has drifted, the matched entry's own (differently-spelled) basename —
        # otherwise a drifted id-match would be demoted to "new" and re-split.
        candidate_names = [name]
        if entry is not None:
            entry_name = Path(entry.path).name
            if entry_name and entry_name != name:
                candidate_names.append(entry_name)

        unreadable: list[str] = []
        for disk_cfg in self._disk_configs:
            if not is_mounted(disk_cfg.path):
                unreadable.append(disk_cfg.id)
                continue
            try:
                category_dirs = [p for p in disk_cfg.path.iterdir() if p.is_dir()]
            except OSError as exc:
                log.warning(
                    "dispatcher_disk_iterdir_failed",
                    disk=disk_cfg.id,
                    path=str(disk_cfg.path),
                    errno=exc.errno,
                    error=exc.strerror or str(exc),
                    exc_info=True,
                )
                unreadable.append(disk_cfg.id)
                continue
            for category_dir in category_dirs:
                for candidate_name in candidate_names:
                    candidate = category_dir / candidate_name
                    if not candidate.is_dir():
                        continue
                    if entry is not None:
                        log.warning(
                            "index_drift_detected",
                            name=name,
                            index_disk=entry.disk,
                            index_path=entry.path,
                            fs_disk=disk_cfg.id,
                        )
                    return IndexEntry(
                        name=candidate_name,
                        disk=disk_cfg.id,
                        category=(entry.category if entry else category_dir.name),
                        path=str(candidate),
                        media_type=media_type,
                    )

        if entry is not None:
            log.warning(
                "index_stale_entry",
                name=name,
                stale_path=entry.path,
            )
        if unreadable:
            log.warning("dispatcher_existing_copy_unknown", name=name, disks=unreadable)
            raise ExistingCopyUnknown(unreadable)
        return None

    # ------------------------------------------------------------------
    # Dispatch dispatchers (delegates to extracted sub-modules)
    # ------------------------------------------------------------------

    def dispatch_movie(
        self,
        movie_dir: Path,
        category_id: str,
        *,
        disk_lock: bool = False,
        precedence: FilingPrecedencePort | None = None,
    ) -> DispatchResult:
        """Dispatch a movie: replace if exists, move to best disk if new.

        Delegates to :func:`_movie.dispatch_movie`.

        Args:
            movie_dir: Source movie directory.
            category_id: Category ID (e.g. ``"movies"``) from the classifier.
            disk_lock: Hold the destination disk's dispatch lock (a tunnel's dispatch).
            precedence: The last chosen wins, bound to the release being filed (a tunnel's dispatch).

        Returns:
            DispatchResult with operation details.
        """
        return _movie.dispatch_movie(self, movie_dir, category_id, disk_lock=disk_lock, precedence=precedence)

    def dispatch_tvshow(
        self,
        show_dir: Path,
        category_id: str,
        *,
        disk_lock: bool = False,
        precedence: FilingPrecedencePort | None = None,
    ) -> DispatchResult:
        """Dispatch a TV show: merge if exists, move to best disk if new.

        Delegates to :func:`_tv.dispatch_tvshow`.

        Args:
            show_dir: Source TV show directory.
            category_id: Category ID (e.g. ``"tv_shows"``) from the classifier.
            disk_lock: Hold the destination disk's dispatch lock (a tunnel's dispatch).
            precedence: The last chosen wins, bound to the release being filed (a tunnel's dispatch).

        Returns:
            DispatchResult with operation details.
        """
        return _tv.dispatch_tvshow(self, show_dir, category_id, disk_lock=disk_lock, precedence=precedence)

    # ------------------------------------------------------------------
    # Delegator methods (kept so ``_move_new`` and tests read them by name)
    # ------------------------------------------------------------------

    @staticmethod
    def _replace(source: Path, dest: Path) -> bool:
        """Delegate to ``_movie.replace``."""
        return _movie.replace(source, dest)

    @staticmethod
    def _rsync(
        source: Path,
        dest: Path,
        delete: bool = False,
        capability: FilesystemCapability = NTFS_MACFUSE,
        resume: bool = False,
        leave: frozenset[Path] = frozenset(),
    ) -> bool:
        """Delegate to ``_transfer.rsync`` (capability defaults to NTFS-safe)."""
        return _transfer.rsync(source, dest, delete=delete, capability=capability, resume=resume, leave=leave)

    @staticmethod
    def _verify_transfer(source: Path, dest: Path, leave: frozenset[Path] = frozenset()) -> bool:
        """Delegate to ``_transfer.verify_transfer``."""
        return _transfer.verify_transfer(source, dest, leave)

    # ------------------------------------------------------------------
    # Move-new (kept inline -- calls delegator methods above)
    # ------------------------------------------------------------------

    def _move_new(
        self,
        source: Path,
        dest: Path,
        capability: FilesystemCapability = NTFS_MACFUSE,
        leave: frozenset[Path] = frozenset(),
    ) -> bool:
        """Move a new media item to disk via staging->commit pattern.

        Writes to a temporary directory first (:func:`dispatch_tmp_dir`: hidden,
        beside the category folders, so no Plex section scans it), then
        atomically renames to the final destination. If rsync
        fails, the temp directory is cleaned up and the disk is left
        in a consistent state. A temporary directory left by an interrupted attempt
        is resumed (rsync keeps the bytes already copied), not deleted.

        Args:
            source: Source directory.
            dest: Destination directory (should not exist).
            capability: Filesystem capability for the destination volume.
                Defaults to ``NTFS_MACFUSE`` (NTFS-safe) so callers that do not
                resolve a capability are byte-identical to the legacy behaviour.
            leave: What stays in the staging, by path below *source*.

        Returns:
            True if successful.
        """
        tmp_dir = dispatch_tmp_dir(dest)
        with ExitStack() as held:
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                # A stage left by an interrupted attempt (a restart mid-copy) is resumed, not deleted: deleting it
                # restarted a 151 GB copy from zero (row 408). What it holds is kept only when proven to come from
                # this source, and nobody else writes it: a file of another version, or of another release of the
                # same size, never ends up in the media folder.
                hold = held.enter_context(holding_copy(tmp_dir))
                origin = facts_of(source)
                resume = hold.keep_what_is_of(source, leave)
            except OSError as e:
                log.error("move_not_started", dest=str(dest), error=str(e), exc_info=True)
                return False
            return _commit_new(
                self, source, dest, tmp_dir, resume=resume, capability=capability, leave=leave, origin=origin
            )


def _commit_new(
    dispatcher: Dispatcher,
    source: Path,
    dest: Path,
    tmp_dir: Path,
    *,
    resume: bool,
    capability: FilesystemCapability,
    leave: frozenset[Path],
    origin: dict[str, list[int]],
) -> bool:
    """Copy a new medium into its stage and commit it (:meth:`Dispatcher._move_new`), the stage held.

    Args:
        dispatcher: The dispatcher.
        source: Source directory.
        dest: Destination directory (should not exist).
        tmp_dir: The stage.
        resume: Whether the stage holds the start of this very copy.
        capability: Filesystem capability for the destination volume.
        leave: What stays in the staging, by path below *source*.
        origin: What the staged files were when their copy began.

    Returns:
        True if successful.
    """
    filing = current_filing()
    try:
        # Stage: rsync to temporary directory. The NTFS flags carry --no-times, so the stage's mtimes never
        # match and a plain rsync would send every file again whole: resume=True (--append-verify) skips the
        # complete files and appends only the missing end of the partial one. Never --delete: the stage holds
        # nothing else, and on a disk that spells accents its own way (HFS+) rsync would delete the half it is
        # about to resume.
        if not dispatcher._rsync(source, tmp_dir, resume=resume, capability=capability, leave=leave):
            if tmp_dir.exists():
                _transfer.force_rmtree(tmp_dir)
            return False
        # Measured before it takes its name: a folder the library shows is whole.
        if not dispatcher._verify_transfer(source, tmp_dir, leave):
            log.error("transfer_verify_failed", source=source.name)
            _transfer.force_rmtree(tmp_dir)
            return False

        # Commit: written down, then an atomic rename to the final destination. A dest that exists is a library
        # folder the disk scan missed: os.rename refuses it, and it is never touched.
        copied = files_below(tmp_dir)
        sync_files(copied.values())
        files = {str(one.relative_to(tmp_dir)): one.lstat().st_size for one in copied.values()}
        filing.write(Commit("new", source, dest, tmp_dir, None, files, origin=origin, leave=leave))
        disk_space.promise_landed()
        os.rename(tmp_dir, dest)
    except OSError as e:
        log.error("move_failed", error=str(e), exc_info=True)
        # Clean up only what this call created: the stage.
        try:
            if tmp_dir.exists():
                _transfer.force_rmtree(tmp_dir)
            filing.forget()
        except OSError as cleanup_err:
            log.warning("move_cleanup_failed", path=str(tmp_dir), error=str(cleanup_err))
        return False

    announce_filed()
    sync_folder(dest.parent)
    # dest is the only whole copy once the source removal starts: a removal that fails leaves the item filed.
    try:
        if leave:
            _transfer.remove_filed(source, dest, leave)
        else:
            _transfer.force_rmtree(source)
    except OSError as e:
        log.warning("move_source_cleanup_failed", path=str(source), error=str(e), exc_info=True)
    return True


def finish_new(commit: Commit) -> None:
    """Say whether a new medium whose commit was cut is in the library; nothing is moved.

    Args:
        commit: What its record says.

    Raises:
        NotBegun: It still waits in its stage, which is resumed.
        NotProven: A video of it is not whole in the library.
        OSError: The disk refused.
    """
    if commit.stage.exists():
        raise NotBegun
    lost = [rel for rel, size in commit.files.items() if is_video(rel) and size_of(commit.dest / rel) != size]
    if lost:
        raise NotProven(lost[0])

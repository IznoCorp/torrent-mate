"""Movie dispatch: replace existing or move new to best disk."""

from __future__ import annotations

import os
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.core import disk_space
from personalscraper.core.media_types import film_trailers
from personalscraper.dispatch import _transfer
from personalscraper.dispatch._identity import replace_identity_conflict
from personalscraper.dispatch._item import (
    DispatchSpec,
    _dispatch_item,
    canonical_name_from_destination,
    replace_transfer,
)
from personalscraper.dispatch._types import DispatchResult, FilingPrecedencePort, GuardVeto
from personalscraper.dispatch._whole import shorter_replace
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
from personalscraper.dispatch.crash_recovery import replace_tmp_dirs
from personalscraper.dispatch.filing_signal import announce_filed
from personalscraper.dispatch.real_images import carry_real_images
from personalscraper.indexer._fs_capability import NTFS_MACFUSE, FilesystemCapability
from personalscraper.indexer.destructive_journal import OP_OVERWRITE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import merge_landings_in
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.dispatch.dispatcher import Dispatcher

log = get_logger("dispatcher.movie")


def _movie_journal_detail(source_dir: Path) -> str:
    """Return the destructive-journal detail for a movie replace (byte-identical).

    Preserves the exact legacy detail string so the append-only ``overwrite``
    row shape is unchanged after routing the movie-replace path through the
    shared :func:`personalscraper.dispatch._item._dispatch_item` template.

    Args:
        source_dir: The staging movie folder that supersedes the on-disk copy.

    Returns:
        The French journal detail string.
    """
    return f"REPLACE film — écrasé par « {source_dir.name} »"


def _replace_guard(staging_dir: Path, target_dir: Path) -> str | None:
    """Block a replace over a disk folder holding a merge landing, then apply the §7 identity and whole-work guards.

    A replace removes the old folder whole: a landing an interrupted merge left there may hold the only copy
    (wave 3, W3).

    Args:
        staging_dir: The staging movie folder.
        target_dir: The disk folder the replace would supersede.

    Returns:
        The reason the replace is refused (a :class:`GuardVeto` carrying its own step reason for a landing or
        an unlisted folder), or ``None`` when it may proceed.
    """
    parked = replace_tmp_dirs(target_dir)[1]
    if parked.exists():
        # A cut replacement is settled before this by its record: nothing says which of the two films this one is.
        log.error("dispatch.replace_parked_kept", target=str(target_dir), parked=str(parked))
        return GuardVeto(
            f"Not replaced: {parked} holds a film an earlier replacement put aside",
            StepReason(StepReasonCode.DISPATCH_MERGE_BACKUP_LEFT, {"path": str(parked)}),
        )
    landings = merge_landings_in(target_dir)
    if landings is None:
        log.warning("dispatch.replace_unlisted", target=str(target_dir))
        return GuardVeto(
            f"Not replaced: {target_dir} cannot be listed, what it holds is unknown",
            StepReason(StepReasonCode.DISPATCH_FOLDER_UNLISTED, {"name": staging_dir.name, "path": str(target_dir)}),
        )
    if landings:
        log.warning("dispatch.replace_merge_landing", target=str(target_dir), landings=[str(p) for p in landings])
        return GuardVeto(
            f"Not replaced: {target_dir} holds a merge landing, to check by hand: {', '.join(map(str, landings))}",
            StepReason(StepReasonCode.DISPATCH_MERGE_LANDING_KEPT, {"name": staging_dir.name, "path": str(target_dir)}),
        )
    return replace_identity_conflict(staging_dir, target_dir) or shorter_replace(staging_dir, target_dir)


#: Movie specialisation of the shared dispatch template: supersede an existing
#: on-disk copy via the 3-phase crash-safe replace, gated by the §7 provider-ID
#: identity guard, journaling the destruction as one ``overwrite`` row (F1).
_MOVIE_SPEC = DispatchSpec(
    media_type="movie",
    existing_action="replaced",
    transfer_fn=replace_transfer,
    identity_guard=_replace_guard,
    canonical_name_rule=canonical_name_from_destination,
    journal_op=OP_OVERWRITE,
    journal_detail=_movie_journal_detail,
    bus_source="dispatch.movie",
)


def dispatch_movie(
    dispatcher: Dispatcher,
    movie_dir: Path,
    category_id: str,
    *,
    disk_lock: bool = False,
    precedence: FilingPrecedencePort | None = None,
) -> DispatchResult:
    """Dispatch a movie: replace if exists, move to best disk if new.

    Thin wrapper over :func:`personalscraper.dispatch._item._dispatch_item`
    parameterised by :data:`_MOVIE_SPEC` (replace strategy, §7 identity guard,
    ``overwrite`` journal on a genuine destruction). The shared scaffold —
    existing-copy detection, free-space + illegal-name gating, the §7.3
    seed-obligation permit consult, the transfer, the destructive journal, the
    index/outbox write-through and the ``ItemDispatched`` emit — lives in the
    template.

    Args:
        dispatcher: Dispatcher instance for config, index, and helper access.
        movie_dir: Source movie directory.
        category_id: Category ID (e.g. ``"movies"``) from the classifier.

        disk_lock: Hold the destination disk's dispatch lock (a tunnel's dispatch); the batch's
            default takes none.
        precedence: The last chosen wins, bound to the release being filed (a tunnel's
            dispatch); the batch's ``None`` files as it always did.

    Returns:
        DispatchResult with operation details.
    """
    return _dispatch_item(dispatcher, movie_dir, category_id, _MOVIE_SPEC, disk_lock=disk_lock, precedence=precedence)


def _is_skipped_for_illegal_names(
    result: DispatchResult,
    source_dir: Path,
    capability: FilesystemCapability,
) -> bool:
    """Gate a transfer on filesystem-illegal filenames for the resolved dest.

    Run AFTER the destination disk (and thus its capability) is chosen, so the
    gate honours the per-disk ``illegal_name_regex``: ``None`` on POSIX
    filesystems (APFS/HFS+/exFAT/ext4) means no restriction, so a ``:``-titled
    item proceeds; on NTFS/unknown the restrictive regex still skips it exactly
    as before this phase. Disk selection is read-only (index lookup +
    free-space), so it is safe to resolve the capability before this gate and
    before any file transfer.

    On a hit, mutates *result* in place with the same ``skipped`` action and
    NTFS-illegal reason the legacy pre-resolution gate set, logs the event, and
    returns ``True`` so the caller returns the skipped result without
    dispatching. Returns ``False`` (no mutation) when the resolved capability
    imposes no name restriction or no illegal name is present.

    Args:
        result: DispatchResult to mutate on a skip (action/reason set in place).
        source_dir: Source media directory whose filenames are scanned.
        capability: Resolved destination-disk capability; its
            ``illegal_name_regex`` drives the gate (``None`` → never skips).

    Returns:
        True if the item is skipped (illegal name on a restricted dest FS);
        False otherwise.
    """
    if _transfer.has_ntfs_illegal_names(source_dir, pattern=capability.illegal_name_regex):
        result.action = "skipped"
        result.reason = f"NTFS-illegal filenames in {source_dir.name}. Run 'personalscraper process' to sanitize."
        result.step_reason = StepReason(StepReasonCode.DISPATCH_ILLEGAL_NAMES, {"name": source_dir.name})
        log.error("dispatch_ntfs_illegal", path=str(source_dir))
        return True
    return False


def _disk_root_for(dispatcher: Dispatcher, disk_id: str | None) -> Path:
    """Return the storage-disk root path for ``disk_id`` (empty path if unknown).

    ``ItemDispatched.target_disk`` is the disk's mount point, NOT the
    per-category sub-folder. The dispatcher holds the list of resolved disk
    configs; this helper is a thin lookup used by the dispatch_movie /
    dispatch_tvshow emit sites.
    """
    if not disk_id:
        return Path("")
    for cfg in dispatcher._disk_configs:
        if cfg.id == disk_id:
            return cfg.path
    return Path("")


def replace(
    source: Path,
    dest: Path,
    capability: FilesystemCapability = NTFS_MACFUSE,
) -> bool:
    """Crash-safe cross-filesystem replace via rsync.

    Phase 1 (Transfer): rsync source → the new copy, verified against the source
    Phase 2 (Atomic swap): rename dest → the parked original, rename the new copy → dest
    Phase 3 (Cleanup, non-critical): keep the original's images, and its trailer when the new copy has
    none, then remove the parked original and source

    The new copy and the parked original are :func:`replace_tmp_dirs`: hidden,
    beside the category folders, so no Plex section scans them.

    Phases 1-2 must succeed; Phase 3 failures are logged as warnings
    since the replace is already complete at that point. If Phase 2
    fails mid-way, the original is restored from the parked copy.

    Args:
        source: Source directory.
        dest: Destination directory to replace.
        capability: Filesystem capability for the destination volume.
            Defaults to ``NTFS_MACFUSE`` (NTFS-safe) so existing callers are
            byte-identical to the legacy behaviour.

    Returns:
        True if successful.
    """
    tmp_new, tmp_old = replace_tmp_dirs(dest)

    # Phase 1: Transfer (critical — must succeed). rsync's exit 0 alone is no proof: the source is
    # deleted in phase 3, so the copy is measured against it first, like the move and the merge.
    # A new copy left half written by an interrupted attempt is taken up again, as the move of a new medium does
    # (Dispatcher._move_new), for the files proven to come from this source; the rest of it goes.
    with ExitStack() as held:
        try:
            hold = held.enter_context(holding_copy(tmp_new))
            origin = facts_of(source)
            resume = hold.keep_what_is_of(source)
        except OSError as e:
            # Another rsync still writes there, or the leftover cannot be cleaned: the library's copy stays.
            log.error("replace_not_started", dest=str(dest), error=str(e), exc_info=True)
            return False
        # Never --delete on a resume: the stage holds nothing else, and on a disk that spells accents its own way
        # (HFS+) rsync would delete the half it is about to resume.
        if not _transfer.rsync(source, tmp_new, resume=resume, capability=capability) or not _transfer.verify_transfer(
            source, tmp_new
        ):
            try:
                if tmp_new.exists():
                    _transfer.force_rmtree(tmp_new)
            except OSError as e:
                log.warning("replace_tmp_cleanup_failed", path=str(tmp_new), error=str(e), exc_info=True)
            return False
        return _swap_in(source, dest, tmp_new, tmp_old, origin)


def _carry_trailer(parked: Path, dest: Path) -> None:
    """Move the replaced copy's trailers into the new one, all of them, when the new one came without any.

    A trailer's download can fail while the film's went well: the replacement then took away a trailer the
    library had. One the new copy holds is never written over, and a move that fails changes nothing of the
    replacement: the old trailer goes with the old copy, as it always did.

    Args:
        parked: The replaced copy, parked.
        dest: The new copy, in place.
    """
    try:
        if not parked.is_dir() or film_trailers(dest, 1):
            return
        # Parked, the folder bears another name: the film's own must be told, or a film titled « …-trailer » is one.
        for trailer in film_trailers(parked, 1, film=dest.name):
            target = dest / trailer.name
            if not target.exists():
                os.rename(trailer, target)
                log.info("replace_trailer_carried", trailer=str(target))
    except OSError as e:
        log.warning("replace_trailer_not_carried", dest=str(dest), error=str(e), exc_info=True)


def _drop_parked(tmp_old: Path, dest: Path) -> None:
    """Remove the film a replacement parked, what the new copy lacks of it kept (phase 3, never critical).

    Args:
        tmp_old: The parked film.
        dest: The new copy, in place.
    """
    _carry_trailer(tmp_old, dest)
    carry_real_images(tmp_old, dest)
    try:
        if tmp_old.exists():
            _transfer.force_rmtree(tmp_old)
    except OSError as e:
        log.warning("replace_old_copy_cleanup_failed", path=str(tmp_old), error=str(e), exc_info=True)


def finish_replace(commit: Commit) -> None:
    """Bring a cut replacement to its end in the library; its staged files are left to its journey.

    Args:
        commit: What its record says.

    Raises:
        NotBegun: The former film is in its place: the new copy is resumed.
        NotProven: The new film is not whole in the library, or both films wait beside it: neither is removed.
        OSError: The disk refused.
    """
    dest, stage, parked = commit.dest, commit.stage, commit.parked
    assert parked is not None  # a replacement always names where it parks the former film
    if stage.exists():
        if dest.exists():
            if parked.exists():
                raise NotProven(str(parked))
            raise NotBegun
        if any(size_of(stage / rel) != size for rel, size in commit.files.items()):
            if parked.exists():
                os.rename(parked, dest)
            raise NotBegun
        os.rename(stage, dest)
    elif not dest.exists() and parked.exists():
        os.rename(parked, dest)
        raise NotBegun
    lost = [rel for rel, size in commit.files.items() if is_video(rel) and size_of(dest / rel) != size]
    if lost:
        raise NotProven(lost[0])
    _drop_parked(parked, dest)


def _swap_in(source: Path, dest: Path, tmp_new: Path, tmp_old: Path, origin: dict[str, list[int]]) -> bool:
    """Phases 2 and 3 of :func:`replace`: put the verified new copy in the old one's place.

    The swap is written down before its first rename (:mod:`~personalscraper.dispatch.commit_record`): cut between the
    two, the library would hold neither copy under the film's name, and nothing would say which one is parked.

    Args:
        source: Source directory, removed once its copy is in place.
        dest: Destination directory to replace.
        tmp_new: The new copy, whole.
        tmp_old: Where the original is parked during the swap.
        origin: What the staged files were when their copy began.

    Returns:
        True if successful.
    """
    # Phase 2: Atomic swap (critical — rollback on failure)
    filing = current_filing()
    try:
        copied = files_below(tmp_new)
        sync_files(copied.values())
        files = {str(one.relative_to(tmp_new)): one.lstat().st_size for one in copied.values()}
        filing.write(Commit("replace", source, dest, tmp_new, tmp_old, files, origin=origin))
        disk_space.promise_landed()
        if dest.exists():
            os.rename(dest, tmp_old)
        os.rename(tmp_new, dest)
    except OSError as e:
        log.error(
            "replace_swap_failed",
            exc_info=True,
            error=str(e),
            tmp_old=str(tmp_old),
            tmp_new=str(tmp_new),
        )
        # Attempt to restore original from backup
        try:
            if tmp_old.exists() and not dest.exists():
                os.rename(tmp_old, dest)
                log.info("replace_restored_from_backup", dest=str(dest))
        except OSError as restore_err:
            log.error(
                "replace_restore_failed",
                exc_info=True,
                error=str(restore_err),
                tmp_old=str(tmp_old),
                dest=str(dest),
            )
        # Clean up the successful transfer so it is not left orphaned
        # on disk (occupies space and could be picked up by a
        # subsequent dispatch run as a stale sibling).
        try:
            if tmp_new.exists():
                _transfer.force_rmtree(tmp_new)
        except OSError as e:
            log.warning("replace_tmp_new_cleanup_failed", path=str(tmp_new), error=str(e), exc_info=True)
        if dest.exists() and not tmp_old.exists():
            filing.forget()
        return False

    announce_filed()
    _drop_parked(tmp_old, dest)
    try:
        _transfer.force_rmtree(source)
    except OSError as e:
        log.warning("replace_source_cleanup_failed", path=str(source), error=str(e), exc_info=True)
    return True

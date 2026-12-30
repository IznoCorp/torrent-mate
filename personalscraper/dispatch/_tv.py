"""TV show dispatch: merge existing or move new to best disk."""

from __future__ import annotations

import errno
import os
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.core.dispatch_marks import MERGE_BACKUP_NAME
from personalscraper.dispatch import _transfer
from personalscraper.dispatch._identity import merge_identity_conflict
from personalscraper.dispatch._item import (
    DispatchSpec,
    _covered_episodes,
    _dispatch_item,
    canonical_name_from_destination,
    merge_transfer,
)
from personalscraper.dispatch._types import DispatchResult, FilingPrecedencePort, GuardVeto
from personalscraper.dispatch._whole import shorter_merge
from personalscraper.dispatch.commit_record import (
    Commit,
    NotBegun,
    NotProven,
    current_filing,
    facts_of,
    files_below,
    is_video,
    same_name,
    size_of,
    spelled,
    sync_files,
)
from personalscraper.dispatch.copy_hold import holding_copy
from personalscraper.dispatch.crash_recovery import merge_tmp_dir
from personalscraper.dispatch.doubles import Singles, singles_met
from personalscraper.dispatch.filing_signal import announce_filed
from personalscraper.dispatch.real_images import (
    holds_images_alone,
    images_brought,
    keep_images_alone,
    keep_real_images,
    restore_real_images,
    settle_image_backup,
)
from personalscraper.dispatch.specials import goes_with, replaced_by, videos_of
from personalscraper.indexer._fs_capability import NTFS_MACFUSE, FilesystemCapability
from personalscraper.indexer.destructive_journal import OP_OVERWRITE
from personalscraper.io_utils import sync_folder
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import is_merge_landing, merge_landings_in
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.verify.unplaced import is_unplaced

if TYPE_CHECKING:
    from personalscraper.dispatch.dispatcher import Dispatcher

log = get_logger("dispatcher.tv")


def _tv_journal_detail(source_dir: Path) -> str:
    """Return the destructive-journal detail for a TV merge-overwrite.

    A TV merge journals a destruction only when it genuinely supersedes an
    existing episode **video** — a same-filename overwrite, or a
    re-scrape-rename purge (same ``(season, episode)`` key under a different
    filename). The detail names the show folder whose episode(s) were superseded
    (**F1**, DESIGN §6/§7).

    Args:
        source_dir: The staging show folder that supersedes on-disk episode(s).

    Returns:
        The French journal detail string.
    """
    return f"MERGE série — épisode(s) écrasé(s) par « {source_dir.name} »"


def _tv_metadata_journal_detail(source_dir: Path) -> str:
    """Return the NON-destructive journal detail for a metadata-only TV merge.

    The scraper regenerates ``tvshow.nfo`` and the artwork on every pass, so a
    merge into an already-scraped show rewrites them even when it only ADDS a
    new episode. That is traced, but as a ``metadata-refresh`` — not as an
    overwrite: no episode is lost.

    Args:
        source_dir: The staging show folder whose sidecars were written.

    Returns:
        The French journal detail string.
    """
    return f"MERGE série — métadonnées et visuels régénérés pour « {source_dir.name} » (aucun épisode écrasé)"


def _staged_tree_refusal(source: Path) -> str | None:
    """Refuse a merge of a staged show holding a merge landing anywhere, or that cannot be listed whole.

    The merge moves a library file of the same relative path into ``.merge_backup``, which a successful merge removes:
    a staged landing could thus take the place of a library landing, which may hold the only copy. With no landing in
    the staged tree, nothing can take the place of one (wave 3, finding 3).

    Args:
        source: The staged show folder.

    Returns:
        The reason the merge is refused, each said by its own log event and carrying its own step reason (a
        :class:`GuardVeto`), or ``None`` when it may proceed.
    """
    landings = merge_landings_in(source)
    if landings is None:
        log.warning("dispatch.merge_staged_unlisted", source=str(source))
        return GuardVeto(
            f"Not merged: {source} cannot be listed whole, what it holds is unknown",
            StepReason(StepReasonCode.DISPATCH_FOLDER_UNLISTED, {"name": source.name, "path": str(source)}),
        )
    if landings:
        log.warning("dispatch.merge_staged_landing", source=str(source), landings=[str(p) for p in landings])
        return GuardVeto(
            f"Not merged: {source} holds a merge landing, to check by hand: {', '.join(map(str, landings))}",
            StepReason(StepReasonCode.DISPATCH_MERGE_LANDING_KEPT, {"name": source.name, "path": str(source)}),
        )
    return None


def _backup_refusal(dest: Path) -> str | None:
    """Refuse a merge into a show that still holds the backup of an earlier one.

    A merge that was cut is settled before this by its own record
    (:func:`~personalscraper.dispatch.commit_record.settle_cut_filings`): this backup has none that proves it, and may
    hold the only copy of an episode.

    Args:
        dest: The library show folder.

    Returns:
        The reason, said by its own step reason (a :class:`GuardVeto`); ``None`` without a backup, or with one that
        holds images alone, which the merge settles.
    """
    backup = dest / MERGE_BACKUP_NAME
    if not (backup.exists() or backup.is_symlink()) or holds_images_alone(backup):
        return None
    log.error("merge_refused_backup_present", show=dest.name, backup=str(backup))
    return GuardVeto(
        f"Not merged: {backup} holds what an earlier merge replaced, and nothing proves which files are the good ones",
        StepReason(StepReasonCode.DISPATCH_MERGE_BACKUP_LEFT, {"path": str(backup)}),
    )


def _merge_guard(staging_dir: Path, target_dir: Path) -> str | None:
    """Skip a merge of a show holding a landing, unlisted, or over a backup, then apply the §7 and whole-work guards.

    Args:
        staging_dir: The staged show folder.
        target_dir: The library show folder the merge would write into.

    Returns:
        The reason the merge is skipped, or ``None`` when it may proceed.
    """
    return (
        _staged_tree_refusal(staging_dir)
        or _backup_refusal(target_dir)
        or merge_identity_conflict(staging_dir, target_dir)
        or shorter_merge(staging_dir, target_dir)
    )


#: TV specialisation of the shared dispatch template: merge into an existing
#: on-disk show (backup/restore), gated by the §7 provider-ID identity guard so
#: a same-named but DIFFERENT series is never overwritten (``tvshow.nfo``, TVDB
#: primary; blocked too when the identity cannot be proven, row 645). Journals a
#: supersede of an existing episode as an intent row, then one ``overwrite`` row (F1); a merge that only rewrote the
#: regenerated NFO/artwork sidecars as one non-destructive ``metadata-refresh``
#: row. An add-only merge touches nothing pre-existing and journals nothing
#: (see ``merge_transfer``).
_TV_SPEC = DispatchSpec(
    media_type="tvshow",
    existing_action="merged",
    transfer_fn=merge_transfer,
    identity_guard=_merge_guard,
    canonical_name_rule=canonical_name_from_destination,
    journal_op=OP_OVERWRITE,
    journal_detail=_tv_journal_detail,
    bus_source="dispatch.tv",
    metadata_journal_detail=_tv_metadata_journal_detail,
)


def dispatch_tvshow(
    dispatcher: Dispatcher,
    show_dir: Path,
    category_id: str,
    *,
    disk_lock: bool = False,
    precedence: FilingPrecedencePort | None = None,
) -> DispatchResult:
    """Dispatch a TV show: merge if exists, move to best disk if new.

    Thin wrapper over :func:`personalscraper.dispatch._item._dispatch_item`
    parameterised by :data:`_TV_SPEC` (merge strategy, §7 provider-ID identity
    guard, ``overwrite`` journal on a genuine episode supersede). The shared scaffold —
    existing-copy detection, free-space + illegal-name gating, the §7.3
    seed-obligation permit consult, the transfer, the destructive journal, the
    index/outbox write-through and the ``ItemDispatched`` emit — lives in the
    template.

    Args:
        dispatcher: Dispatcher instance for config, index, and helper access.
        show_dir: Source TV show directory.
        category_id: Category ID (e.g. ``"tv_shows"``) from the classifier.

        disk_lock: Hold the destination disk's dispatch lock (a tunnel's dispatch); the batch's
            default takes none.
        precedence: The last chosen wins, bound to the release being filed (a tunnel's
            dispatch); the batch's ``None`` files as it always did.

    Returns:
        DispatchResult with operation details.
    """
    return _dispatch_item(dispatcher, show_dir, category_id, _TV_SPEC, disk_lock=disk_lock, precedence=precedence)


def merge(
    source: Path,
    dest: Path,
    capability: FilesystemCapability = NTFS_MACFUSE,
    leave: frozenset[Path] = frozenset(),
    singles: Singles | None = None,
) -> bool:
    """Merge a staged show into its library folder, which holds at every instant whole files alone.

    1. Copy: the staged show goes to a hidden stage at the disk's root (:func:`merge_tmp_dir`), measured against its
       source. A stage an interrupted attempt left is taken up again, as a new medium's is. The library is untouched.
    2. Commit: written down first (:mod:`~personalscraper.dispatch.commit_record`), the library files that give their
       place go to ``.merge_backup`` and the staged ones take theirs: renames alone (:func:`_place`). One the disk
       refuses undoes them all.
    3. Cleanup: the backup and the staged copy go, the images the library held are put back.

    The files that give their place are those of the same path, and those of the same episode under another name: the
    unique key of an episode file is the (season, episode) tuple, NOT the full filename. A re-scrape can change the
    title segment (e.g. EN ``S04E06 - YOU LOOK HORRIBLE.mkv`` vs FR ``S04E06 - T'AS UNE SALE GUEULE.mkv``), and the
    library would keep both (:func:`purge_episode_conflicts`).

    A ``.merge_backup`` already in ``dest`` that no record proves may hold the only copy of a library episode, which
    this merge's cleanup would delete with its own backup: the merge refuses to start (row 645). So does a staged show
    holding a merge landing or that cannot be listed whole (:func:`_staged_tree_refusal`); a backup holding a landing,
    or that cannot be listed whole, is kept and said, never removed (wave 3, finding 3). Once the files are placed the
    merge has succeeded: a cleanup that fails afterwards is logged, never reported as a failed merge.

    Args:
        source: Source TV show directory.
        dest: Existing destination directory.
        capability: Filesystem capability for the destination volume.
            Defaults to ``NTFS_MACFUSE`` (NTFS-safe).
        leave: What stays in the staging, by path below *source*: the merge neither copies nor removes it, and
            moves no library file away for it.
        singles: What the staged doubles replace, as the filing decided it; read here when ``None``.

    Returns:
        True if successful.
    """
    backup_dir = dest / MERGE_BACKUP_NAME
    if _backup_refusal(dest) is not None or _staged_tree_refusal(source) is not None:
        return False
    stage = merge_tmp_dir(dest)
    with ExitStack() as held:
        try:
            hold = held.enter_context(holding_copy(stage))
            if holds_images_alone(backup_dir) and not settle_image_backup(backup_dir, dest):
                # An earlier merge ended, but the disk still refuses to give an image back.
                log.error("merge_refused_backup_present", show=dest.name, backup=str(backup_dir))
                return False
            # The images the library holds stay: no staged one takes the place of a real one, nor of one not judged.
            stay = keep_real_images(source, dest, leave)
            origin = facts_of(source)
            resume = hold.keep_what_is_of(source, leave)
        except OSError as e:
            log.error("merge_not_started", show=dest.name, error=str(e), exc_info=True)
            return False
        try:
            copied = _transfer.rsync(source, stage, resume=resume, capability=capability, leave=leave)
            if copied and _transfer.verify_transfer(source, stage, leave):
                commit = _commit_of(source, dest, stage, origin, leave, stay, singles)
                if not _commit(commit):
                    return False
            else:
                log.error("merge_copy_failed", show=dest.name, copied=copied)
                _drop_stage(stage)
                return False
        except OSError as e:
            log.error("merge_failed", show=dest.name, error=str(e), exc_info=True)
            _drop_stage(stage)
            return False
        _drop_stage(stage)
    # Outside what undoes it: the merge is done and verified (wave 3, finding 3).
    _clean_after_merge(source, backup_dir, dest, leave)
    return True


def _drop_stage(stage: Path) -> None:
    """Remove a merge's stage, over or failed; one the disk refuses to remove is said.

    Args:
        stage: The stage.
    """
    try:
        if stage.exists():
            _transfer.force_rmtree(stage)
    except OSError as e:
        log.warning("merge_stage_left", path=str(stage), error=str(e))


def _commit_of(
    source: Path,
    dest: Path,
    stage: Path,
    origin: dict[str, list[int]],
    leave: frozenset[Path],
    stay: frozenset[Path],
    singles: Singles | None,
) -> Commit:
    """Say what the commit of a copied show will rename, renaming nothing.

    Args:
        source: The staged show.
        dest: Its library folder.
        stage: Its copy, whole.
        origin: What its files were when the copy began.
        leave: What stays in the staging, by path below *source*.
        stay: The library's images nothing takes the place of.
        singles: What the staged doubles replace, as :func:`merge`'s: written down here, never read again after a cut.

    Returns:
        The commit.

    Raises:
        OSError: A folder cannot be read, or a folder of the library has the name of a staged file.
    """
    copied = files_below(stage)
    files = {str(path.relative_to(stage)): path.lstat().st_size for path in copied.values()}
    giving_way: list[Path] = []
    purge_episode_conflicts(source, dest, dest / MERGE_BACKUP_NAME, leave, stay, singles, giving_way)
    olds = {str(old.relative_to(dest)): old.lstat().st_size for old in giving_way}
    known = set(map(same_name, olds))  # the disk may take two spellings for one file
    for rel in files:
        there = size_of(dest / rel)
        if there is None or same_name(rel) in known:
            continue
        if (dest / rel).is_dir() and not (dest / rel).is_symlink():
            raise OSError(errno.EISDIR, "a folder of the library has the name of a staged file", str(dest / rel))
        olds[rel] = there
    return Commit(
        kind="merge",
        source=source,
        dest=dest,
        stage=stage,
        parked=dest / MERGE_BACKUP_NAME,
        files=files,
        olds=olds,
        origin=origin,
        leave=leave,
        brought=images_brought(source),
    )


def _commit(commit: Commit) -> bool:
    """Write a merge down, then place its files; undone whole when the disk refuses one.

    Args:
        commit: The commit.

    Returns:
        Whether they are placed.

    Raises:
        OSError: The disk refused the copy's bytes, or the record cannot be written: nothing was renamed.
    """
    sync_files(files_below(commit.stage).values())
    filing = current_filing()
    filing.write(commit)
    # From here the merge goes to its end: a cut is settled forward, never back.
    announce_filed()
    try:
        _place(commit)
    except (OSError, NotProven) as e:
        log.error("merge_failed", show=commit.dest.name, error=str(e), exc_info=True)
        if _undo(commit):
            filing.forget()
            _drop_stage(commit.stage)
        return False
    return True


def _place(commit: Commit) -> None:
    """Rename the library files that give their place into the backup, then the staged files into theirs.

    Run again after a cut, it does what is left: a file still in the stage is not placed yet, and what bears its name
    in the library is then the former one.

    Args:
        commit: The commit.

    Raises:
        NotProven: A video is neither in the stage nor, whole, in the library; or one that the record does not name
            stands where a staged file goes.
        OSError: The disk refused a rename.
    """
    dest, backup = commit.dest, commit.dest / MERGE_BACKUP_NAME
    staged = files_below(commit.stage)
    kept = set(map(same_name, files_below(backup)))
    # A disk that leaves the case out finds the new file under the former one's name.
    arriving = set(map(same_name, commit.files))
    waiting = set(map(same_name, staged))

    def put_aside(rel: str) -> None:
        """Move one file of the library to the backup."""
        (backup / rel).parent.mkdir(parents=True, exist_ok=True)
        os.rename(dest / rel, backup / rel)

    for rel, size in commit.olds.items():
        there = size_of(dest / rel)
        name = same_name(rel)
        if name in kept or there is None or (name in arriving and name not in waiting):
            continue
        if name not in arriving and there != size:
            continue  # written since by someone else: no more the file this merge replaces
        put_aside(rel)
    for rel, size in commit.files.items():
        there = size_of(dest / rel)
        if spelled(rel) in staged:
            if there is not None:
                if is_video(rel) or os.path.lexists(backup / rel):
                    raise NotProven(rel)
                put_aside(rel)
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            os.rename(staged[spelled(rel)], dest / rel)
        elif there != size and is_video(rel):
            raise NotProven(rel)
    sync_folder(dest)


def _undo(commit: Commit) -> bool:
    """Give a merge's files back: the placed ones to the stage, the library's to their places.

    Args:
        commit: The commit, whose placing failed.

    Returns:
        Whether the library is as it was; ``False`` keeps the record, which settles it once the disk answers.
    """
    try:
        staged = files_below(commit.stage)
        for rel, size in commit.files.items():
            if spelled(rel) not in staged and size_of(commit.dest / rel) == size:
                (commit.stage / rel).parent.mkdir(parents=True, exist_ok=True)
                os.rename(commit.dest / rel, commit.stage / rel)
        backup = commit.dest / MERGE_BACKUP_NAME
        _transfer.restore_merge_backup(commit.dest, backup)
        # Seen again whole in the stage: of a disk that is no more mounted, nothing is said to be missing.
        whole = set(map(spelled, commit.files)) <= files_below(commit.stage).keys()
        return whole and commit.dest.is_dir() and not backup.exists()
    except OSError as e:
        log.error("merge_not_undone", show=commit.dest.name, error=str(e), exc_info=True)
        return False


def finish_merge(commit: Commit) -> None:
    """Bring a cut merge to its end in the library; its staged files are left to its journey.

    Args:
        commit: What its record says.

    Raises:
        NotBegun: No file had moved: the library is as it was, the stage is resumed.
        NotProven: A video of it is found nowhere: the backup stays.
        OSError: The disk refused.
    """
    backup = commit.dest / MERGE_BACKUP_NAME
    staged = files_below(commit.stage)
    kept = files_below(backup)
    if not kept and staged.keys() >= set(map(spelled, commit.files)):
        if backup.exists():
            _transfer.remove_emptied_tree(backup)
        raise NotBegun
    _place(commit)
    _drop_stage(commit.stage)
    ours = set(map(same_name, commit.olds))
    strangers = [rel for rel in files_below(backup) if same_name(rel) not in ours]
    if any(is_video(rel) for rel in strangers):
        # Not this merge's: kept, and said to the next one.
        log.error("dispatch.merge_backup_not_proven", backup=str(backup), files=sorted(strangers))
        return
    _settle_backup(backup, commit.dest, commit.brought)


def _clean_after_merge(source: Path, backup_dir: Path, dest: Path, leave: frozenset[Path] = frozenset()) -> None:
    """Remove a verified merge's backup and staged source; nothing here restores the backup, nor raises.

    The merge is done, verified and announced: restoring the backup now would put the old files back over the
    new ones, while a partly removed source may no longer hold them. A failure leaves a leftover the next sweep
    settles (the backup) or the next run sees again (the staged copy), logged.

    Args:
        source: The staged show folder, merged and verified.
        backup_dir: The merge's ``.merge_backup``.
        dest: The library folder merged into.
        leave: What stays in the staging, by path below *source*.
    """
    # Read before the staged copy goes: what the merge brought gives way to an image a person put there meanwhile.
    brought = images_brought(source)
    if leave:
        # Before any image is put back: what was filed is told from the rest by its size in the library.
        try:
            _transfer.remove_filed(source, dest, leave)
        except OSError as e:
            log.error("merge_cleanup_failed", path=str(source), error=str(e))
    _settle_backup(backup_dir, dest, brought)
    if not leave:
        _remove_leftover(source)


def _remove_leftover(leftover: Path) -> None:
    """Remove a folder a finished merge no longer needs; one the disk refuses to remove is said.

    Args:
        leftover: The folder.
    """
    try:
        if leftover.exists():
            _transfer.force_rmtree(leftover)
    except OSError as e:
        log.error("merge_cleanup_failed", path=str(leftover), error=str(e))


def _settle_backup(backup_dir: Path, dest: Path, brought: frozenset[bytes]) -> None:
    """Give back the images a finished merge moved away, then remove its backup.

    A backup holding a landing, or whose presence or content cannot be read, is kept and said (wave 3, finding 3).

    Args:
        backup_dir: The merge's ``.merge_backup``.
        dest: The library folder merged into.
        brought: What images the merge brought.
    """
    try:
        landings = merge_landings_in(backup_dir) if backup_dir.exists() else []
    except OSError:
        landings = None
    if backup_dir.exists() and not restore_real_images(backup_dir, dest, brought=brought):
        # Kept for its images alone, tried again by every sweep and by the show's next merge: with the former
        # episodes in it, the sweep would bring those back beside the new ones.
        log.warning("dispatch.merge_backup_image_kept", backup=str(backup_dir), show=dest.name)
        if landings == []:
            try:
                keep_images_alone(backup_dir)
            except OSError as e:
                log.error("merge_cleanup_failed", path=str(backup_dir), error=str(e))
    elif landings is None or landings:
        # A landing may hold the only copy: the backup stays, said here and by every sweep's
        # ``merge_backups_left``, and the show's next merge refuses until it is checked by hand.
        log.warning(
            "dispatch.merge_backup_landing_kept",
            backup=str(backup_dir),
            landings="unlisted" if landings is None else [str(p) for p in landings],
        )
    else:
        _remove_leftover(backup_dir)


def purge_episode_conflicts(
    source: Path,
    dest: Path,
    backup_dir: Path,
    leave: frozenset[Path] = frozenset(),
    stay: frozenset[Path] = frozenset(),
    singles: Singles | None = None,
    giving_way: list[Path] | None = None,
) -> None:
    """Move dest files that conflict with source on (season, episode) key.

    The unique key for a TV episode file is the (season, episode)
    tuple parsed from the filename (``S04E06`` etc.), not the full
    filename. A re-scrape that swaps the title segment (English
    original vs French localised) would otherwise leave both copies
    on disk after a plain rsync merge.

    For every source episode file we move any destination file that
    shares the same (season, episode) key but has a different
    filename into ``backup_dir``. The companion sidecars (.nfo and
    ``-thumb.jpg``) are matched the same way. The rsync that runs
    immediately after sees a clean destination for these episodes
    and writes exactly one file per (season, episode) — the source
    version — so duplicates cannot survive.

    A destination file is moved only when the source files of its season cover EVERY episode it
    covers (row 645): a double episode ``S01E01E02`` or a season pack ``S02E01-E10`` met by a
    single ``S01E01`` stays, or its other episodes would be in no copy once the backup is cleared.
    The other way round, a staged double long enough to hold them all takes every single it names, else it takes none
    (:mod:`personalscraper.dispatch.doubles`).

    For season 0 the number is not the key: a special is moved only when a staged one that is filed says the same words
    (:mod:`personalscraper.dispatch.specials`), and what lies beside it only with it.

    On rsync failure ``restore_merge_backup`` puts the moved files
    back, restoring the previous state.

    Args:
        source: Staging show directory (the new version).
        dest: On-disk show directory (the existing version).
        backup_dir: Directory where conflicting dest files are
            relocated to. Created on demand.
        leave: What stays in the staging, by path below *source*: no library file goes for it.
        stay: Library files left where they are: images nothing could read, so nothing replaces them.
        singles: What the staged doubles replace, as the filing decided it; read here when ``None``.
        giving_way: When given, receives the files instead of their being moved: the merge writes them down first.
    """
    # Lazy-import to avoid circular module load between dispatcher
    # and scraper at package init.
    from personalscraper.scraper.episode_manager import _extract_season_episode  # noqa: PLC0415

    if not dest.is_dir():
        return

    # Collect (season, episode) → list of relative paths under source
    # so we know which keys to clean on the destination side. We only
    # care about top-level video / sidecar files in season subdirs;
    # rsync handles other tree shapes naturally.
    source_keys: set[tuple[int, int, str]] = set()
    for season_dir in source.iterdir():
        if not season_dir.is_dir():
            continue
        for f in season_dir.iterdir():
            if not f.is_file() or is_unplaced(f.relative_to(source), leave):
                continue
            season, episode = _extract_season_episode(f.name)
            if season is None or episode is None:
                continue
            source_keys.add((season, episode, season_dir.name))

    if not source_keys:
        return
    if singles is None:
        singles = singles_met(source, dest, leave)

    # Build the inverse lookup: for each season, which (season,
    # episode) keys does the source provide? Reduces per-file work
    # in the destination scan to a single set lookup.
    source_keys_by_season: dict[str, set[tuple[int, int]]] = {}
    for season, episode, season_dir_name in source_keys:
        source_keys_by_season.setdefault(season_dir_name, set()).add((season, episode))

    for season_dir_name, keys in source_keys_by_season.items():
        dest_season = dest / season_dir_name
        if not dest_season.is_dir():
            continue
        # Collect the source filenames so we can tell "same key,
        # same filename" (rsync will overwrite — leave alone) from
        # "same key, different filename" (must purge).
        src_filenames_for_keys: dict[tuple[int, int], set[str]] = {}
        src_season = source / season_dir_name
        src_covered: set[tuple[int, int]] = set()
        for f in src_season.iterdir():
            if not f.is_file() or is_unplaced(f.relative_to(source), leave):
                continue
            src_covered.update(_covered_episodes(f.name) or ())
            s, e = _extract_season_episode(f.name)
            if s is None or e is None:
                continue
            if (s, e) in keys:
                src_filenames_for_keys.setdefault((s, e), set()).add(f.name)

        filed = list(dest_season.iterdir())
        staged_videos = videos_of(f for f in src_season.iterdir() if not is_unplaced(f.relative_to(source), leave))
        for f in filed:
            if not f.is_file():
                continue
            if is_merge_landing(f):
                # An interrupted merge's landing may hold the only copy: said, never moved aside (wave 3, W3).
                log.warning("dispatch.merge_landing_kept", path=str(f))
                continue
            s, e = _extract_season_episode(f.name)
            if s is None or e is None:
                continue
            if ((s, e) not in keys and not singles.go(f)) or f in singles.apart:
                continue
            if f in stay:
                log.warning("dispatch.merge_unread_image_kept", path=str(f))
                continue
            if f.name in src_filenames_for_keys.get((s, e), set()):
                # Same filename → rsync will overwrite normally.
                continue
            if s == 0:
                # A special goes only for one of the same words, and what lies beside it with it.
                its_video = goes_with(f.name, videos_of(filed))
                if its_video is None or not replaced_by(its_video, staged_videos):
                    log.info("merge_special_kept", show=dest.name, season=season_dir_name, kept=f.name)
                    continue
            covered = _covered_episodes(f.name)
            if covered is None or not set(covered) <= src_covered:
                # The file also holds episodes the staged show does not bring, or may (its coverage is
                # unknown): it stays.
                log.info("merge_episode_conflict_kept", show=dest.name, season=season_dir_name, kept=f.name)
                continue
            # Same (season, episode) under a different filename:
            # move it to backup_dir mirroring its relative path so
            # restore_merge_backup can roll it back unchanged on
            # rsync failure.
            if giving_way is not None:
                giving_way.append(f)
                continue
            rel = f.relative_to(dest)
            target = backup_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            f.rename(target)
            log.info(
                "merge_episode_conflict_purged",
                show=dest.name,
                season=season_dir_name,
                episode=f"S{s:02d}E{e:02d}",
                removed=f.name,
                replacements=sorted(src_filenames_for_keys.get((s, e), set())),
            )

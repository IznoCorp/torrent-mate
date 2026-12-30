"""Single-owner crash-recovery orphan sweep (PIPELINE-CORE-07).

Consolidates the four historical orphan-cleanup implementations
(``Dispatcher._cleanup_orphan_temps``, ``dispatch/run.py::_cleanup_staging_orphans``,
``pipeline.py::_recover_from_previous_run`` and ``ingest/ingest.py::_cleanup_orphan_temps``)
into ONE declarative sweep.

The **artifact table** (:data:`ARTIFACT_TABLE`) is the single home for every
orphan marker (``.tmp_dispatch_*`` staging dirs and their legacy
``_tmp_dispatch_*`` form, ``.tmp_merge_*`` merge stages, ``.merge_backup/`` restore
snapshots, ``.ingest_tmp_*`` copy stages) and the stale qBittorrent auth-lockout
file.  Each :class:`SweepRoot` a caller supplies is tagged with a
:class:`RootKind` (how the root is walked) and a :class:`DryRunPolicy` (what the
root does in dry-run mode), so per-site behaviour is preserved without
duplicating logic.

Removal uses :func:`~personalscraper.dispatch._transfer.force_rmtree` (the
NTFS/macOS-safe primitive) for directory artifacts — strictly the safest of the
former implementations' semantics: it never deletes more than plain
``shutil.rmtree`` would, but succeeds on read-only NTFS entries the plain call
would leave behind.

A ``.merge_backup/`` is never removed with what it holds: after a stop mid-merge it
may hold the only copy of a library episode (row 645). Each file it holds goes back
to its place in the library when that place is free; a file whose place is taken
stays in the backup, which is then left and reported. Every removal is journaled
when a destruction port is given: an intent row before, a closing row after.

A ``.tmp_sort_old_<Title (Year)>`` is the staged film the sorter parked while it replaced it (row 646),
hidden so that no staging reader takes it for a film; ``<Title (Year)>.old.tmp`` is the name the sorter
gave it before. After a kill between the move and the removal either may be the only copy. It is renamed
back when its place is free, else left and reported (``old_tmp_left``); the sweep never deletes it.

A ``<Title (Year)>.case-rename-tmp`` is a medium's folder killed between the two halves of a rename that
changes its case only. It is the medium itself: named back the same way, never deleted.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from personalscraper.conf.environment import is_sandboxed
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.dispatch_marks import (
    COPY_RECORD_PREFIX,
    DISPATCH_TMP_PREFIX,
    KEPT_DIR,
    LEGACY_DISPATCH_TMP_PREFIX,
    MERGE_BACKUP_NAME,
    MERGE_TMP_PREFIX,
    REPLACE_NEW_PREFIX,
    REPLACE_OLD_PREFIX,
)
from personalscraper.dispatch._transfer import force_rmtree, list_tree_entries, remove_emptied_tree
from personalscraper.dispatch.commit_record import held_by_commits, settle_cut_filings, spelled
from personalscraper.dispatch.copy_hold import copy_running, forget_ended_copy
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, OP_DELETE, OP_MOVE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import CASE_RENAME_MARK, before_case_rename
from personalscraper.reports.reasons import StepReason, StepReasonCode

log = get_logger("crash_recovery")

# ---------------------------------------------------------------------------
# Orphan markers of the staging. Those of a library disk are ``core/dispatch_marks.py``'s, which the
# indexer reads too.
# ---------------------------------------------------------------------------

#: Prefix of the copy-stage temp directory created during ingest transfers.
INGEST_TMP_PREFIX = ".ingest_tmp_"
#: Prefix of the folder the sorter parks a staged film in while it replaces it
#: (``.tmp_sort_old_<Title (Year)>``, beside the film). Hidden, as :data:`INGEST_TMP_PREFIX` is, so
#: every staging reader skips it. A kill between the move and the removal leaves the old film only
#: there: the sweep puts it back when its place is free, else leaves and reports it.
SORT_PARKED_PREFIX = ".tmp_sort_old_"
#: Suffix the sorter parked a staged film under before :data:`SORT_PARKED_PREFIX`
#: (``<Title (Year)>.old.tmp``): a crash under older code can still leave one, so the sweep keeps
#: giving it back.
LEGACY_REPLACE_BACKUP_SUFFIX = ".old.tmp"
#: A qBittorrent auth-lockout file is considered stale after this age (seconds).
LOCKOUT_STALE_AGE_S = 3600
#: The actor of the sweep's journal rows.
JOURNAL_ACTOR = "crash-recovery"


class RootKind(Enum):
    """How a :class:`SweepRoot` is walked to locate its orphan artifacts."""

    #: ``<root>/<category>/<media>`` — storage disks and the staging root.
    #: Sweeps ``.tmp_dispatch_*`` dirs beside the categories, legacy
    #: ``_tmp_dispatch_*`` media dirs and the ``.merge_backup/`` subdirs.
    MEDIA_TREE = "media_tree"
    #: ``<root>/<tmp>`` — an ingest directory. Sweeps ``.ingest_tmp_*`` dirs.
    INGEST_DIR = "ingest_dir"
    #: The root path IS a file — a stale qBit auth-lockout, age-gated unlink.
    LOCKOUT_FILE = "lockout_file"


class Shape(Enum):
    """Where an orphan marker sits relative to the walked directory level."""

    #: The marker names a media directory (``<category>/<marker>*``).
    MEDIA_DIR = "media_dir"
    #: The marker is a subdirectory inside each media dir (``<media>/<marker>``).
    MEDIA_SUBDIR = "media_subdir"
    #: The marker starts the name of a media directory (``<category>/<marker><media>``): a parked original.
    PARKED_MEDIA_DIR = "parked_media_dir"
    #: The marker ends the name of a media directory (``<category>/<media><marker>``): a parked original.
    MEDIA_DIR_SUFFIX = "media_dir_suffix"
    #: The marker ends the name of a media directory, numbered or not: a case-only rename cut half-way.
    CASE_RENAME = "case_rename"
    #: The marker names a directory directly under the root (``<root>/<marker>*``).
    TOP_LEVEL_DIR = "top_level_dir"
    #: The root itself is a stale file removed once past its age threshold.
    STALE_FILE = "stale_file"


class DryRunPolicy(Enum):
    """What a root's sweep does when ``dry_run`` is True."""

    #: Do nothing at all in dry-run (the historical boot/ingest/staging sweeps).
    SKIP = "skip"
    #: Count and log ``would clean`` but do not delete (the historical
    #: ``Dispatcher._cleanup_orphan_temps`` — keeps ``dispatch --dry-run``
    #: side-effect-free yet visible).
    REPORT = "report"


@dataclass(frozen=True)
class OrphanArtifact:
    """One declarative row of the artifact table: a marker + its shape + kind."""

    marker: str
    root_kind: RootKind
    shape: Shape


@dataclass(frozen=True)
class SweepRoot:
    """A root to sweep, tagged with how to walk it and its dry-run policy.

    Attributes:
        path: The root.
        kind: How it is walked.
        dry_run: What it does in a dry run.
        categories: The names of the only directories of it whose folders are looked at; ``None`` for all. The
            staging names its film and show directories: in any other, a folder that bears one of the marks is a
            person's.
    """

    path: Path
    kind: RootKind
    dry_run: DryRunPolicy = DryRunPolicy.SKIP
    categories: frozenset[str] | None = None


#: The declarative artifact table — marker prefix/name, root kind, and shape for
#: every orphan the sweep recognises. This is the ONE place markers live.
ARTIFACT_TABLE: tuple[OrphanArtifact, ...] = (
    OrphanArtifact(DISPATCH_TMP_PREFIX, RootKind.MEDIA_TREE, Shape.TOP_LEVEL_DIR),
    OrphanArtifact(MERGE_TMP_PREFIX, RootKind.MEDIA_TREE, Shape.TOP_LEVEL_DIR),
    OrphanArtifact(LEGACY_DISPATCH_TMP_PREFIX, RootKind.MEDIA_TREE, Shape.MEDIA_DIR),
    OrphanArtifact(MERGE_BACKUP_NAME, RootKind.MEDIA_TREE, Shape.MEDIA_SUBDIR),
    OrphanArtifact(SORT_PARKED_PREFIX, RootKind.MEDIA_TREE, Shape.PARKED_MEDIA_DIR),
    OrphanArtifact(LEGACY_REPLACE_BACKUP_SUFFIX, RootKind.MEDIA_TREE, Shape.MEDIA_DIR_SUFFIX),
    OrphanArtifact(CASE_RENAME_MARK, RootKind.MEDIA_TREE, Shape.CASE_RENAME),
    OrphanArtifact(INGEST_TMP_PREFIX, RootKind.INGEST_DIR, Shape.TOP_LEVEL_DIR),
    OrphanArtifact("", RootKind.LOCKOUT_FILE, Shape.STALE_FILE),
)


def _stage_name(prefix: str, dest: Path) -> str:
    """Name a hidden stage for *dest*, unique per category and media name.

    The stages of every category share the disk root, so the name carries the
    category folder as well as the media name: two same-named films of two
    categories on one disk never share a stage, and a crash leftover of one is
    never mixed into, cleared by, or in the way of the other. The category is
    length-prefixed, ``<prefix><len>_<category>_<name>``, so no pair of category
    and media names can produce another pair's name, whatever characters they hold.

    Args:
        prefix: The stage's marker prefix.
        dest: The media folder, ``<disk>/<category>/<name>``.

    Returns:
        The stage's directory name.
    """
    category = dest.parent.name
    return f"{prefix}{len(category)}_{category}_{dest.name}"


def stage_medium_name(entry_name: str, prefix: str) -> str:
    """Read back the media name a temporary entry was named after: the inverse of :func:`_stage_name`.

    A stage beside the categories (``<prefix><len>_<category>_<name>``) drops its length-prefixed
    category; any other entry (``<prefix><name>``) only its prefix.

    Args:
        entry_name: The entry's directory name.
        prefix: The marker it starts with.

    Returns:
        The media name, its accents composed: an HFS+ or NTFS disk gives them back decomposed.
    """
    rest = spelled(entry_name[len(prefix) :])
    if prefix in (DISPATCH_TMP_PREFIX, REPLACE_NEW_PREFIX, REPLACE_OLD_PREFIX, MERGE_TMP_PREFIX):
        length, sep, tail = rest.partition("_")
        if sep and length.isdigit() and tail[int(length) : int(length) + 1] == "_":
            return tail[int(length) + 1 :]
    return rest


def dispatch_tmp_dir(dest: Path) -> Path:
    """Return the staging directory a dispatch move writes before its rename.

    The stage is ``<disk>/.tmp_dispatch_<len>_<category>_<name>`` for a destination
    ``<disk>/<category>/<name>`` (:func:`_stage_name`): beside the category folders,
    so outside every library section rooted at a category, and hidden, so ignored
    by a scanner rooted higher. It stays on the destination's volume, keeping the
    final ``os.rename`` atomic.

    Args:
        dest: The final media folder, ``<disk>/<category>/<name>``.

    Returns:
        The staging directory path (not created).
    """
    return dest.parent.parent / _stage_name(DISPATCH_TMP_PREFIX, dest)


def replace_tmp_dirs(dest: Path) -> tuple[Path, Path]:
    """Return the new-copy and parked-original directories of a film replace.

    Both sit beside the category folders, ``<disk>/.tmp_replace_new_<len>_<category>_<name>``
    and ``<disk>/.tmp_replace_old_<len>_<category>_<name>`` for a destination
    ``<disk>/<category>/<name>`` (:func:`_stage_name`), on the destination's volume
    so the swap's renames stay atomic.

    Args:
        dest: The media folder being replaced, ``<disk>/<category>/<name>``.

    Returns:
        ``(new_copy, parked_original)`` paths (not created).
    """
    root = dest.parent.parent
    return root / _stage_name(REPLACE_NEW_PREFIX, dest), root / _stage_name(REPLACE_OLD_PREFIX, dest)


def merge_tmp_dir(dest: Path) -> Path:
    """Return the directory a show's merge copies into before any file of it takes its place in the library.

    ``<disk>/.tmp_merge_<len>_<category>_<name>`` for a destination ``<disk>/<category>/<name>``
    (:func:`_stage_name`): hidden, beside the category folders and on the destination's volume, as
    :func:`dispatch_tmp_dir` is.

    Args:
        dest: The show's library folder.

    Returns:
        The directory path (not created).
    """
    return dest.parent.parent / _stage_name(MERGE_TMP_PREFIX, dest)


def _is_held(folder: Path, held: frozenset[str]) -> bool:
    """Whether a commit that is not over holds a folder.

    Args:
        folder: The folder, as its disk spells it.
        held: What those commits hold (:func:`held_by_commits`).

    Returns:
        Whether one does.
    """
    return spelled(str(folder)) in held


def give_back_parked(
    root: Path, held: frozenset[str], *, name: str | None = None, destruction: DestructionPort | None = None
) -> int:
    """Put a film a cut replacement parked back in its place, when that place is empty.

    Its commit's record settles a cut replacement (:mod:`~personalscraper.dispatch.commit_record`): what is left here
    has none. A film whose place is taken stays parked, and the next replacement of it says so.

    Args:
        root: A library disk.
        held: The folders of a commit that is not over: left to its record.
        name: The only medium looked for; ``None`` for all.
        destruction: The destructive journal (one move row per film), or ``None``.

    Returns:
        How many were put back.
    """
    count = 0
    try:
        parked = [entry for entry in root.iterdir() if entry.name.startswith(REPLACE_OLD_PREFIX)]
    except OSError as exc:
        log.warning("orphan_scan_failed", path=str(root), error=str(exc))
        return 0
    for entry in parked:
        medium = stage_medium_name(entry.name, REPLACE_OLD_PREFIX)
        length, _, rest = spelled(entry.name[len(REPLACE_OLD_PREFIX) :]).partition("_")
        if (name is not None and medium != spelled(name)) or not length.isdigit() or _is_held(entry, held):
            continue
        original = root / rest[: int(length)] / medium
        try:
            if original.exists() or original.is_symlink() or not original.parent.is_dir():
                continue
            entry.rename(original)
        except OSError as exc:
            log.error("replace_parked_left", path=str(entry), error=str(exc))
            continue
        log.warning("replace_parked_restored", path=str(original))
        if destruction is not None:
            destruction.record(op=OP_MOVE, path=entry, actor=JOURNAL_ACTOR, detail=f"{entry} -> {original}")
        count += 1
    return count


def sweep_orphans(
    roots: Sequence[SweepRoot],
    *,
    artifacts: Sequence[OrphanArtifact] = ARTIFACT_TABLE,
    dry_run: bool,
    config: Config | None = None,
    resumable_from: Path | None = None,
    destruction: DestructionPort | None = None,
    left: list[Path] | None = None,
) -> int:
    """Sweep crash-recovery orphans across *roots* (the single-owner sweep).

    For each root, the artifact rows matching its :class:`RootKind` are applied
    according to their :class:`Shape`.  Directory artifacts are removed with
    :func:`force_rmtree`; the stale lockout file is unlinked once past
    :data:`LOCKOUT_STALE_AGE_S`.  Every removal is guarded so a single failing
    entry never aborts the sweep, and a root that cannot be read (a disk answering
    I/O errors) is said and left to the next sweep: the other roots are swept.

    Args:
        roots: Roots to sweep, each carrying its walk kind and dry-run policy.
        artifacts: The declarative artifact table (defaults to
            :data:`ARTIFACT_TABLE`; overridable for tests).
        dry_run: When True, ``SKIP`` roots do nothing and ``REPORT`` roots log
            what they *would* clean (and count it) without deleting.
        config: Loaded configuration naming the sandbox's roots. Only read in
            a sandbox, where it is required: a directory-walking root (a storage
            disk, the staging tree or the ingest dir) outside the marked, mounted
            roots is skipped with an error log, before anything under it is touched.
        resumable_from: The staging root whose media a dispatch will come back for. A
            ``.tmp_dispatch_*`` stage named after a medium still at ``<resumable_from>/<category>/<name>``
            is kept: it is the half of a copy a requeued tunnel (or the run's own dispatch step)
            resumes (:meth:`Dispatcher._move_new`), and sweeping it restarted the copy from zero
            (row 408). ``None`` keeps nothing.
        destruction: The destructive journal: each directory removal is journaled before and after,
            each file a ``.merge_backup`` gives back as a move. ``None`` records nothing.
        left: When given, receives every ``.merge_backup/`` the sweep left in place, so the caller can say
            each one in its report.

    Returns:
        Number of orphan artifacts cleaned (or, for ``REPORT`` roots in dry-run,
        that *would* have been cleaned).

    Raises:
        SandboxGuardError: In a sandbox, no *config* was given. Nothing is removed.
    """
    if is_sandboxed() and config is None:
        raise SandboxGuardError("cannot sweep orphans: a sandbox needs the config to know its roots")
    total = 0
    found: list[Path] = []
    data_dir = config.paths.data_dir if config is not None else None
    held: frozenset[str] = frozenset()
    if not dry_run and isinstance(data_dir, Path):
        # What a cut filing left is told by its record, before any rule that only knows names.
        settle_cut_filings(data_dir)
        held = held_by_commits(data_dir)
    staged = _staged_media_names(resumable_from) if resumable_from is not None else frozenset()
    for root in roots:
        if config is not None and root.kind is not RootKind.LOCKOUT_FILE:
            try:
                assert_within_sandbox(config, root.path)
            except SandboxGuardError as exc:
                log.error("preprod_orphan_sweep_refused", path=str(root.path), error=str(exc))
                continue
        rules = tuple(a for a in artifacts if a.root_kind == root.kind)
        if root.kind is RootKind.MEDIA_TREE:
            try:
                total += _sweep_media_tree(
                    root, rules, dry_run=dry_run, staged=staged, destruction=destruction, left=found, held=held
                )
            except OSError as exc:  # a disk that answers errors: the others are swept, and it is at the next sweep
                log.error("orphan_sweep_root_unread", path=str(root.path), error=str(exc))
        elif root.kind is RootKind.INGEST_DIR:
            total += _sweep_ingest_dir(root, rules, dry_run=dry_run, destruction=destruction)
        elif root.kind is RootKind.LOCKOUT_FILE:
            total += _sweep_lockout_file(root, dry_run=dry_run)
    if total:
        log.info("orphans_swept", count=total, dry_run=dry_run)
    if found:
        log.warning("merge_backups_left", count=len(found), paths=[str(p) for p in found])
    if left is not None:
        left.extend(found)
    return total


def merge_backup_left_reasons(left: Sequence[Path]) -> list[StepReason]:
    """Give one report reason per ``.merge_backup/`` the sweep left in place.

    A merge stopped mid-way leaves its backup, which may hold the only copy of a library episode: the
    sweep never removes what it cannot give back (row 645), so the run says each one, for the operator
    to check and clean it.

    Args:
        left: The backups the sweep left.

    Returns:
        One reason per backup, naming its path.
    """
    return [StepReason(StepReasonCode.DISPATCH_MERGE_BACKUP_LEFT, {"path": str(path)}) for path in left]


def _remove_dir(
    target: Path, root: SweepRoot, *, dry_run: bool, kind: str, destruction: DestructionPort | None = None
) -> int:
    """Remove *target* (or report it in dry-run per the root's policy), journaled before and after.

    Args:
        target: Directory to remove.
        root: The owning sweep root (supplies the dry-run policy).
        dry_run: Whether the sweep is in dry-run mode.
        kind: Short marker kind for structured logging.
        destruction: The destructive journal, or ``None``.

    Returns:
        1 when the artifact was cleaned or counted; 0 otherwise.
    """
    if dry_run:
        if root.dry_run is DryRunPolicy.SKIP:
            return 0
        log.info("orphan_would_clean", path=str(target), kind=kind)
        return 1
    detail = f"orphan {kind} swept"
    if destruction is not None:
        destruction.record(op=OP_DELETE, path=target, actor=JOURNAL_ACTOR, detail=f"{INTENT_PREFIX}{detail}")
    try:
        force_rmtree(target)
    except OSError as exc:
        log.warning("orphan_sweep_failed", path=str(target), kind=kind, error=str(exc))
        if destruction is not None:
            destruction.record(op=OP_DELETE, path=target, actor=JOURNAL_ACTOR, detail=f"{FAILED_PREFIX}{detail}")
        return 0
    log.info("orphan_swept", path=str(target), kind=kind)
    if destruction is not None:
        destruction.record(op=OP_DELETE, path=target, actor=JOURNAL_ACTOR, detail=detail)
    return 1


def _recover_merge_backup(
    media: Path,
    backup: Path,
    root: SweepRoot,
    *,
    dry_run: bool,
    destruction: DestructionPort | None = None,
    left_backups: list[Path] | None = None,
) -> int:
    """Give a ``.merge_backup`` back to its library folder; never delete what it holds.

    Each file goes back to its place under *media* when that place is free. A file whose place holds
    another file stays where it is, and the backup is left and reported (``merge_backup_left``): the
    merge that wrote it refuses to start over it, so its show waits for a hand to settle it. A backup
    that holds images alone is settled by the rule every merge follows
    (:func:`~personalscraper.dispatch.real_images.settle_image_backup`). A
    folder of the backup that cannot be listed counts as a file left. The backup's emptied folders
    are removed with ``rmdir`` alone, never a forced removal, journaled intent first.

    Args:
        media: The library folder the backup belongs to.
        backup: Its ``.merge_backup`` folder.
        root: The owning sweep root (supplies the dry-run policy).
        dry_run: Whether the sweep is in dry-run mode.
        destruction: The destructive journal (one move row per file given back), or ``None``.
        left_backups: When given, receives *backup* when it is left in place.

    Returns:
        1 when the backup was emptied and removed (or counted in dry-run REPORT mode); 0 otherwise.
    """
    if dry_run:
        if root.dry_run is DryRunPolicy.SKIP:
            return 0
        log.info("orphan_would_restore", path=str(backup), kind="merge_backup")
        return 1
    from personalscraper.dispatch.real_images import (  # noqa: PLC0415 — the scraper loads with it
        holds_images_alone,
        settle_image_backup,
    )

    detail = "orphan merge_backup swept"

    def moved_back(parked: Path, original: Path) -> None:
        """Say and journal one file given back."""
        log.warning("merge_backup_restored", path=str(original))
        if destruction is not None:
            destruction.record(op=OP_MOVE, path=parked, actor=JOURNAL_ACTOR, detail=f"{parked} -> {original}")

    if holds_images_alone(backup):
        # A merge that ended, whose disk then refused to give a real image back: tried again, by the merge's rule.
        if destruction is not None:
            destruction.record(op=OP_DELETE, path=backup, actor=JOURNAL_ACTOR, detail=f"{INTENT_PREFIX}{detail}")
        settled = settle_image_backup(backup, media, moved_back)
        if destruction is not None:
            ended = detail if settled else f"{FAILED_PREFIX}{detail}"
            destruction.record(op=OP_DELETE, path=backup, actor=JOURNAL_ACTOR, detail=ended)
        if settled:
            log.info("orphan_swept", path=str(backup), kind="merge_backup")
            return 1
        log.error("merge_backup_left", path=str(backup), reason="an image could not be given back")
        if left_backups is not None:
            left_backups.append(backup)
        return 0
    # A folder of the backup that cannot be listed may hide files: each counts as one left.
    files, left = list_tree_entries(backup)
    for parked in files:
        original = media / parked.relative_to(backup)
        try:
            if original.exists() or original.is_symlink():
                left += 1
                continue
            original.parent.mkdir(parents=True, exist_ok=True)
            parked.rename(original)
        except OSError as exc:
            left += 1
            log.error("merge_backup_restore_failed", path=str(parked), error=str(exc))
            continue
        moved_back(parked, original)
    if left:
        # Reported, never removed: the files left may be the only copies of library episodes.
        log.error("merge_backup_left", path=str(backup), files_left=left)
        if left_backups is not None:
            left_backups.append(backup)
        return 0
    # Folders alone should remain: removed with ``rmdir``, which refuses any that still holds something.
    if destruction is not None:
        destruction.record(op=OP_DELETE, path=backup, actor=JOURNAL_ACTOR, detail=f"{INTENT_PREFIX}{detail}")
    if not remove_emptied_tree(backup):
        log.error("merge_backup_left", path=str(backup), reason="a folder still holds something")
        if destruction is not None:
            destruction.record(op=OP_DELETE, path=backup, actor=JOURNAL_ACTOR, detail=f"{FAILED_PREFIX}{detail}")
        if left_backups is not None:
            left_backups.append(backup)
        return 0
    log.info("orphan_swept", path=str(backup), kind="merge_backup")
    if destruction is not None:
        destruction.record(op=OP_DELETE, path=backup, actor=JOURNAL_ACTOR, detail=detail)
    return 1


def _recover_replace_backup(
    backup: Path, original: Path, root: SweepRoot, *, dry_run: bool, destruction: DestructionPort | None = None
) -> int:
    """Give a parked staged film (``.tmp_sort_old_<media>``, or ``<media>.old.tmp``) back to its place; never delete it.

    A folder cut half-way through a case-only rename (``<media>.case-rename-tmp``) comes back the same way.

    The sorter parks the film it replaces beside it. After a kill the parked film may be the only copy.
    When its place is free it is renamed back; when the place is taken (the new film landed, or
    something else did) it is left and reported (``old_tmp_left``): which of the two to keep is for a hand.

    Args:
        backup: The parked film folder.
        original: The place it was parked from, ``<category>/<media>``.
        root: The owning sweep root (supplies the dry-run policy).
        dry_run: Whether the sweep is in dry-run mode.
        destruction: The destructive journal (one move row for a restore), or ``None``.

    Returns:
        1 when the film was put back (or counted in dry-run REPORT mode); 0 otherwise.
    """
    try:
        taken = original.exists() or original.is_symlink()
    except OSError as exc:
        log.error("old_tmp_left", path=str(backup), reason="its place cannot be read", error=str(exc))
        return 0
    if taken:
        # Reported, never removed: this may be the only copy of the film the sort replaced.
        log.error("old_tmp_left", path=str(backup), reason="its place is taken")
        return 0
    if dry_run:
        if root.dry_run is DryRunPolicy.SKIP:
            return 0
        log.info("orphan_would_restore", path=str(backup), kind="old_tmp")
        return 1
    try:
        backup.rename(original)
    except OSError as exc:
        log.error("old_tmp_left", path=str(backup), reason="it cannot be put back", error=str(exc))
        return 0
    log.warning("old_tmp_restored", path=str(original))
    if destruction is not None:
        destruction.record(op=OP_MOVE, path=backup, actor=JOURNAL_ACTOR, detail=f"{backup} -> {original}")
    return 1


def _staged_media_names(staging: Path) -> frozenset[str]:
    """Name the media folders sitting in a staging tree, ``<staging>/<category>/<name>``.

    Args:
        staging: The staging root.

    Returns:
        The media folder names, their accents composed, whatever their category; empty when the tree cannot be read.
    """
    names: set[str] = set()
    try:
        for category in staging.iterdir():
            if category.is_dir():
                names.update(spelled(media.name) for media in category.iterdir() if media.is_dir())
    except OSError as exc:
        log.warning("orphan_scan_failed", path=str(staging), error=str(exc))
    return frozenset(names)


def _sweep_media_tree(
    root: SweepRoot,
    rules: Sequence[OrphanArtifact],
    *,
    dry_run: bool,
    staged: frozenset[str] = frozenset(),
    destruction: DestructionPort | None = None,
    left: list[Path] | None = None,
    held: frozenset[str] = frozenset(),
) -> int:
    """Sweep a ``<root>/<category>/<media>`` tree for its media-level artifacts.

    Args:
        root: The media-tree root (a storage disk or the staging root).
        rules: Artifact rows applicable to :attr:`RootKind.MEDIA_TREE`.
        dry_run: Whether the sweep is in dry-run mode.
        staged: Names of the media still in staging: a ``.tmp_dispatch_*`` stage named after one is kept.
        destruction: The destructive journal, or ``None``.
        left: When given, receives every ``.merge_backup/`` left in place.
        held: The folders of a commit that is not over (:func:`held_by_commits`): left to its record.

    Returns:
        Number of artifacts cleaned (or counted in dry-run REPORT mode).
    """
    if not root.path.exists():
        return 0
    try:
        categories = list(root.path.iterdir())
    except OSError as exc:
        log.warning("orphan_scan_failed", path=str(root.path), error=str(exc))
        return 0

    count = 0 if dry_run else give_back_parked(root.path, held, destruction=destruction)
    top_level = tuple(r for r in rules if r.shape is Shape.TOP_LEVEL_DIR)
    for category in categories:
        if not category.is_dir():
            if not dry_run and category.name.startswith(COPY_RECORD_PREFIX):
                forget_ended_copy(category)
            continue
        if category.name == KEPT_DIR:
            # A person's files, moved out of a folder being corrected: whatever they are called, no dispatch left them.
            continue
        stage_rule = next((r for r in top_level if category.name.startswith(r.marker)), None)
        if stage_rule is not None:
            # A dispatch stage beside the categories: removed whole, never walked as a category,
            # unless its medium is still staged (a dispatch will resume the copy).
            if _is_held(category, held) or stage_medium_name(category.name, stage_rule.marker) in staged:
                log.info("orphan_kept", path=str(category), kind="tmp_dispatch")
                continue
            if copy_running(category):
                log.info("orphan_kept", path=str(category), kind="tmp_dispatch", reason="an rsync still writes it")
                continue
            count += _remove_dir(category, root, dry_run=dry_run, kind="tmp_dispatch", destruction=destruction)
            continue
        if root.categories is not None and category.name not in root.categories:
            continue
        try:
            media_dirs = list(category.iterdir())
        except OSError as exc:
            log.warning("orphan_scan_failed", path=str(category), error=str(exc))
            continue
        for media in media_dirs:
            if not media.is_dir():
                continue
            for rule in rules:
                if rule.shape is Shape.MEDIA_DIR:
                    if media.name.startswith(rule.marker):
                        count += _remove_dir(media, root, dry_run=dry_run, kind="tmp_dispatch", destruction=destruction)
                elif rule.shape is Shape.MEDIA_SUBDIR:
                    subdir = media / rule.marker
                    if subdir.exists() and not _is_held(media, held):
                        count += _recover_merge_backup(
                            media, subdir, root, dry_run=dry_run, destruction=destruction, left_backups=left
                        )
                elif rule.shape is Shape.PARKED_MEDIA_DIR and media.name.startswith(rule.marker):
                    original = media.with_name(media.name.removeprefix(rule.marker))
                    count += _recover_replace_backup(media, original, root, dry_run=dry_run, destruction=destruction)
                elif rule.shape is Shape.MEDIA_DIR_SUFFIX and media.name.endswith(rule.marker):
                    original = media.with_name(media.name.removesuffix(rule.marker))
                    count += _recover_replace_backup(media, original, root, dry_run=dry_run, destruction=destruction)
                elif rule.shape is Shape.CASE_RENAME and (former := before_case_rename(media.name)) is not None:
                    original = media.with_name(former)
                    count += _recover_replace_backup(media, original, root, dry_run=dry_run, destruction=destruction)
    return count


def _sweep_ingest_dir(
    root: SweepRoot, rules: Sequence[OrphanArtifact], *, dry_run: bool, destruction: DestructionPort | None = None
) -> int:
    """Sweep an ingest directory for top-level ``.ingest_tmp_*`` artifacts.

    Args:
        root: The ingest-directory root.
        rules: Artifact rows applicable to :attr:`RootKind.INGEST_DIR`.
        dry_run: Whether the sweep is in dry-run mode.
        destruction: The destructive journal, or ``None``.

    Returns:
        Number of artifacts cleaned (or counted in dry-run REPORT mode).
    """
    if not root.path.exists():
        return 0
    try:
        items = list(root.path.iterdir())
    except OSError as exc:
        log.warning("orphan_scan_failed", path=str(root.path), error=str(exc))
        return 0

    count = 0
    for item in items:
        for rule in rules:
            if rule.shape is Shape.TOP_LEVEL_DIR and item.name.startswith(rule.marker) and item.is_dir():
                count += _remove_dir(item, root, dry_run=dry_run, kind="ingest_tmp", destruction=destruction)
    return count


def _sweep_lockout_file(root: SweepRoot, *, dry_run: bool) -> int:
    """Unlink the qBit auth-lockout file once it is older than the threshold.

    Args:
        root: The lockout-file root (``root.path`` is the file itself).
        dry_run: Whether the sweep is in dry-run mode.

    Returns:
        1 when the stale lockout was removed (or counted); 0 otherwise.
    """
    path = root.path
    if not path.exists():
        return 0
    try:
        age = time.time() - path.stat().st_mtime
    except OSError as exc:
        log.warning("orphan_sweep_failed", path=str(path), kind="stale_lockout", error=str(exc))
        return 0
    if age <= LOCKOUT_STALE_AGE_S:
        return 0
    if dry_run:
        if root.dry_run is DryRunPolicy.SKIP:
            return 0
        log.info("orphan_would_clean", path=str(path), kind="stale_lockout")
        return 1
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("orphan_sweep_failed", path=str(path), kind="stale_lockout", error=str(exc))
        return 0
    log.info("orphan_swept", path=str(path), kind="stale_lockout", age_s=int(age))
    return 1


__all__ = [
    "ARTIFACT_TABLE",
    "DISPATCH_TMP_PREFIX",
    "INGEST_TMP_PREFIX",
    "LEGACY_DISPATCH_TMP_PREFIX",
    "LEGACY_REPLACE_BACKUP_SUFFIX",
    "LOCKOUT_STALE_AGE_S",
    "MERGE_BACKUP_NAME",
    "MERGE_TMP_PREFIX",
    "REPLACE_NEW_PREFIX",
    "REPLACE_OLD_PREFIX",
    "SORT_PARKED_PREFIX",
    "DryRunPolicy",
    "OrphanArtifact",
    "RootKind",
    "Shape",
    "SweepRoot",
    "dispatch_tmp_dir",
    "give_back_parked",
    "merge_tmp_dir",
    "replace_tmp_dirs",
    "stage_medium_name",
    "sweep_orphans",
]

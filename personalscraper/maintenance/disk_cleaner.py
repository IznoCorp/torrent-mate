"""Filesystem-level cleanup for the media library — remove .actors/, empty dirs, junk files.

Dry-run by default. Requires --apply to actually delete.
Handles NTFS deletion failures gracefully (per-item error, continues).
Folder deletion goes through :func:`personalscraper.indexer.deletion.delete_media_folder`,
which tolerates NTFS ghost-dirents (macFUSE/NTFS known issue).

``clean_library`` accepts a ``Config`` object and resolves folder names
from ``config.category(id).folder_name``. Disk filter uses ``disk.id``;
category filter uses ``category_id``.

Write-through: every real deletion (not dry-run) publishes a best-effort
outbox event (folders: inside ``delete_media_folder``; junk files: here) so
the indexer can reconcile removed files at the next drain cycle (DESIGN
§10.2).  The event uses ``op='move'`` with an empty ``dst_rel_path`` to
signal removal.  On any outbox error the deletion is still reported as
successful — the indexer will reconcile the drift at the next scan.

Moved from the legacy library disk-cleaner module during lib-fold Phase 5.
"""

from __future__ import annotations

import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort

from personalscraper._fs_utils import is_apple_double
from personalscraper.conf.environment import is_sandboxed
from personalscraper.conf.ids import NON_VIDEO_CATEGORY_IDS
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox
from personalscraper.core.delete_permit import ALLOW, AllowAllPermit, DeletePermit, PermitDecision
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.core.unread import Unread, UnreadReason
from personalscraper.i18n import t
from personalscraper.indexer.deletion import JOURNAL_UNREACHABLE, DeleteOutcome, _publish_deleted, delete_media_folder
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, JUNK_FILE_LABEL, OP_DELETE
from personalscraper.logger import get_logger

log = get_logger("library.disk_cleaner")

# --- Orphan-detection constants -------------------------------------------
# Video extensions considered for "main video" presence — canonical SSOT from
# core.media_types. Subtitle/audio-only files do not count: a release with
# only an .mp3 or .srt is not a watchable release. Audiobook items (.m4b) are
# intentionally excluded from this check because the orphan mode targets video
# releases, not audiobook collections.
# Note: core.media_types stores extensions WITHOUT leading dot (e.g. "mkv").
# Callers must use ``path.suffix.lower().lstrip(".")`` when comparing.
from personalscraper.core.media_types import SAMPLE_MAX_BYTES, may_be_the_medium  # noqa: E402
from personalscraper.core.media_types import VIDEO_EXTENSIONS as _VIDEO_EXTENSIONS  # noqa: E402
from personalscraper.text_utils import JUNK_FILE_NAMES as _JUNK_FILES  # noqa: E402

# Filename markers of a trailer / sample / extra video — matched case-insensitively against the
# WHOLE stem or its final token only (``movie-trailer``, ``sample``), never inside a word:
# « Extraction.mkv » is a film. The name alone never makes a video residue: it is one only when
# its name says so AND it weighs under ``SAMPLE_MAX_BYTES`` (:func:`_is_residue`). A film titled
# « Extra » or « The Sample », an episode whose title ends in « Trailer », is the folder's medium,
# and a folder holding it is no orphan; a size that cannot be read keeps the file.
_TRAILER_MARKERS: frozenset[str] = frozenset({"trailer", "teaser", "sample", "extra"})

# What separates the final token of a stem from the rest: ``-``, ``.``, ``_`` or a space.
_STEM_TOKEN_SEPARATORS = re.compile(r"[-._ ]")

# The kinds a lost medium leaves behind, by extension (without the dot): its NFO, its artwork,
# its subtitles, text. A folder is an orphan only when every file of its subtree is one of these,
# a junk file, or a small trailer / sample video (:func:`_is_residue`); any other kind keeps
# it (row 697): a disc image, a DVD or Blu-ray structure, a film split in ``CD1/``.
_RESIDUE_EXTENSIONS: frozenset[str] = frozenset(
    {"nfo", "jpg", "jpeg", "png", "gif", "webp", "bmp", "tbn", "srt", "sub", "idx", "ass", "ssa", "vtt", "sup", "txt"}
)

# Categories whose "main content" is not a video file. ``orphans`` mode
# always skips these because its definition of orphan ("no main video") is
# meaningless for them. An audiobook with only the cover image left is also
# an orphan, but identifying that requires inspecting .m4b / .mp3 presence,
# which is out of scope for this video-centric mode. Use --category-specific
# tooling for those instead.
_ORPHAN_NON_VIDEO_CATEGORIES: frozenset[str] = frozenset({"audiobooks"})


@dataclass
class CleanResult:
    """Result of a library cleanup operation.

    Attributes:
        dry_run: Whether this was a dry-run (no actual deletions).
        deleted_count: Number of items deleted (or would-be-deleted in dry-run).
        error_count: Number of deletion failures (NTFS errors, etc.).
        freed_bytes: Approximate bytes freed (or would be freed).
        skipped_by_obligation: Number of deletions vetoed by the
            :class:`~personalscraper.core.delete_permit.DeletePermit`
            (hard-skip — counted but never deleted in both dry-run and
            apply modes).
        details: Per-item details (path + action).
        errors: Per-item error details (path + error message).
        unread: The disks and folders the pass could not read.
    """

    dry_run: bool = True
    deleted_count: int = 0
    error_count: int = 0
    freed_bytes: int = 0
    skipped_by_obligation: int = 0
    details: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    unread: list[Unread] = field(default_factory=list)


def _kind_in_words(label: str) -> str:
    """The words a trial's line says an entry's kind with.

    Args:
        label: The kind as the logs and the destruction journal name it.

    Returns:
        Its words in the current language; the label itself for an unknown one.
    """
    return {
        ".actors": t("cli_library.clean_entry.kind.actors"),
        "empty dir": t("cli_library.clean_entry.kind.empty_dir"),
        JUNK_FILE_LABEL: t("cli_library.clean_entry.kind.junk_file"),
        "orphan release": t("cli_library.clean_entry.kind.orphan_release"),
        "release artifact": t("cli_library.clean_entry.kind.release_artifact"),
    }.get(label, label)


def _delete_dir(
    path: Path,
    result: CleanResult,
    dry_run: bool,
    label: str,
    db_path: Path,
    journal: DestructionPort,
    permit: DeletePermit = AllowAllPermit(),
    config: Config | None = None,
    run_uid: str | None = None,
) -> None:
    """Delete a directory through :func:`delete_media_folder` and fold its outcome into *result*.

    The primitive consults *permit*, removes the tree (tolerating NTFS ghost
    dirents), journals the deletion and publishes the best-effort outbox event
    so the indexer can reconcile removed content at drain time. A VETO is a
    hard skip, counted as ``skipped_by_obligation``; the consult runs in both
    dry-run and apply modes so a preview shows what would be skipped.

    Args:
        path: Directory to delete.
        result: CleanResult to update.
        dry_run: If True, only count without deleting.
        label: Human label for logging (e.g. ".actors", "empty dir").
        db_path: Resolved ``Config.indexer.db_path`` forwarded to
            :func:`delete_media_folder` for the outbox (DESIGN §9.4).
        journal: The destructive journal, given by the composition root, that records it.
        permit: Deletion authority (default: AllowAllPermit, for a caller with no seed to guard);
            a consult that raises refuses.
        config: Loaded configuration forwarded to :func:`delete_media_folder`, whose
            sandbox guard needs it in a sandbox.
        run_uid: The ``pipeline_run`` uid the journal row is tied to, ``None`` outside a run.

    Returns:
        None. *result* is updated in place; a deletion the sandbox guard refuses is
        counted as an error.
    """
    try:
        outcome = delete_media_folder(
            path,
            db_path=db_path,
            journal=journal,
            actor="disk-clean",
            label=label,
            permit=permit,
            run_uid=run_uid,
            dry_run=dry_run,
            config=config,
        )
    except SandboxGuardError as exc:
        result.error_count += 1
        result.errors.append(
            t("cli_maintenance.clean.refused", kind=_kind_in_words(label), entry=str(path), reason=str(exc))
        )
        return
    if outcome.outcome is DeleteOutcome.VETOED:
        result.skipped_by_obligation += 1
        return
    if outcome.refused:
        result.error_count += 1
        result.errors.append(
            t("cli_maintenance.clean.refused", kind=_kind_in_words(label), entry=str(path), reason=str(outcome.error))
        )
        return
    if outcome.outcome is DeleteOutcome.DELETED:
        result.deleted_count += outcome.deleted_count
        result.freed_bytes += outcome.size_bytes
        if dry_run:
            kind = _kind_in_words(label)
            line = t("cli_library.clean_entry.folder", kind=kind, entry=str(path), size=outcome.size_bytes)
        else:
            line = t(
                "cli_maintenance.clean.deleted_folder",
                kind=_kind_in_words(label),
                entry=str(path),
                size=outcome.size_bytes,
            )
        result.details.append(line)
        return
    result.error_count += 1
    if outcome.ghosts:
        ghost_summary = ", ".join(g.rsplit("/", 1)[-1] for g in outcome.ghosts[:3])
        if len(outcome.ghosts) > 3:
            ghost_summary = t(
                "cli_maintenance.clean.ghost_names_more", names=ghost_summary, count=len(outcome.ghosts) - 3
            )
        result.errors.append(
            t(
                "cli_maintenance.clean.partial_delete",
                kind=_kind_in_words(label),
                entry=str(path),
                count=len(outcome.ghosts),
                names=ghost_summary,
            )
        )
    else:
        result.errors.append(
            t(
                "cli_maintenance.clean.failed",
                kind=_kind_in_words(label),
                entry=str(path),
                reason=str(outcome.error),
            )
        )


def _delete_file(
    path: Path,
    result: CleanResult,
    dry_run: bool,
    label: str,
    db_path: Path,
    journal: DestructionPort,
    permit: DeletePermit = AllowAllPermit(),
    config: Config | None = None,
    run_uid: str | None = None,
) -> None:
    """Delete a single file, handling errors gracefully.

    On a successful real deletion (not dry-run) publishes a best-effort
    outbox event so the indexer can reconcile removed content at drain time.

    Consults *permit* before any deletion (VETO → hard-skip, counted as
    ``skipped_by_obligation``). The consult runs in both dry-run and apply
    modes so a dry-run preview correctly shows what would be skipped.

    Args:
        path: File to delete.
        result: CleanResult to update.
        dry_run: If True, only count without deleting.
        label: Human label for logging.
        db_path: Resolved ``Config.indexer.db_path`` forwarded to
            :func:`_publish_deleted` (DESIGN §9.4).
        journal: The destructive journal, given by the composition root, that records it.
        permit: Deletion authority (default: AllowAllPermit, for a caller with no seed to guard);
            a consult that raises refuses.
        config: Loaded configuration naming the sandbox's roots. Only read in
            a sandbox, where it is required: a file outside the marked, mounted
            roots (or any file when no *config* is given) is refused and counted as
            an error, before any consult, unlink, journal row or outbox event.
        run_uid: The ``pipeline_run`` uid the journal row is tied to, ``None`` outside a run.
    """
    if is_sandboxed():
        try:
            if config is None:
                raise SandboxGuardError(f"cannot delete {path}: a sandbox needs the config to know its roots")
            assert_within_sandbox(config, path)
        except SandboxGuardError as exc:
            result.error_count += 1
            result.errors.append(
                t("cli_maintenance.clean.refused", kind=_kind_in_words(label), entry=str(path), reason=str(exc))
            )
            return
    # A permit whose may_delete raises refuses this deletion (row 662, auditor ruling Q1): what
    # the file's seeding owes is unknown, and unknown is never deleted. The error is counted and
    # the clean goes on.
    try:
        decision: PermitDecision = permit.may_delete(path)
    except Exception as exc:  # noqa: BLE001 — any failure of the consult is an unknown, refused
        log.warning("disk_cleaner.permit_error", path=str(path), label=label, error=str(exc))
        result.error_count += 1
        result.errors.append(
            t(
                "cli_maintenance.clean.refused",
                kind=_kind_in_words(label),
                entry=str(path),
                reason=str(exc) or type(exc).__name__,
            )
        )
        return
    if decision is not ALLOW:
        log.info(
            "disk_cleaner.skipped_by_obligation",
            path=str(path),
            label=label,
            reason=str(decision),
        )
        result.skipped_by_obligation += 1
        return

    try:
        size = path.stat().st_size
    except OSError:
        size = 0

    if dry_run:
        result.deleted_count += 1
        result.freed_bytes += size
        result.details.append(t("cli_library.clean_entry.file", kind=_kind_in_words(label), entry=str(path)))
        return

    if not journal.reachable():
        # §7, R-5: an act the journal could not trace is not done.
        result.error_count += 1
        result.errors.append(
            t("cli_maintenance.clean.failed", kind=_kind_in_words(label), entry=str(path), reason=JOURNAL_UNREACHABLE)
        )
        log.warning("library_clean_journal_unreachable", label=label, path=str(path))
        return
    detail = f"disk-clean: {label}"
    # §7 / Star City, R-5: the intent row goes BEFORE the unlink, the act's row or a failed row after it.
    journal.record(op=OP_DELETE, path=path, actor="disk-clean", detail=f"{INTENT_PREFIX}{detail}", run_uid=run_uid)
    try:
        path.unlink()
    except OSError as exc:
        journal.record(op=OP_DELETE, path=path, actor="disk-clean", detail=f"{FAILED_PREFIX}{detail}", run_uid=run_uid)
        result.error_count += 1
        result.errors.append(
            t("cli_maintenance.clean.failed", kind=_kind_in_words(label), entry=str(path), reason=str(exc))
        )
        log.warning("library_clean_file_delete_failed", label=label, path=str(path), exc_info=True, error=str(exc))
        return
    result.deleted_count += 1
    result.freed_bytes += size
    result.details.append(t("cli_maintenance.clean.deleted_file", kind=_kind_in_words(label), entry=str(path)))
    journal.record(op=OP_DELETE, path=path, actor="disk-clean", detail=detail, run_uid=run_uid)
    # Write-through: notify the indexer that this file was removed.
    _publish_deleted(path, label, db_path)


def _is_effectively_empty(directory: Path, unread: list[Unread] | None = None) -> bool:
    """Check if a directory is empty or contains only junk files; one it cannot list goes to *unread*."""
    try:
        for item in directory.iterdir():
            if item.name not in _JUNK_FILES and not is_apple_double(item.name):
                return False
        return True
    except OSError:
        if unread is not None:
            unread.append(Unread(str(directory), UnreadReason.FOLDER))
        return False


def _has_main_video(directory: Path, media_dir: Path | None = None) -> bool:
    """Return True unless the whole subtree of *directory* is read as residue.

    Every entry is read, at every depth: a file is residue when it is a junk file, its
    extension is one of :data:`_RESIDUE_EXTENSIONS`, or it is a video named as a trailer /
    sample / extra AND under the sample size (:func:`_is_residue`). Any other file (a film, a
    full-size video whatever its name, an episode in a release-named folder, a disc image, a
    ``VIDEO_TS`` or ``BDMV`` structure) keeps the folder (row 697).

    It returns True on the first entry that is not residue, and on any OSError listing a
    folder or reading the type or the size of an entry (a macFUSE ghost dirent): a folder
    holding something it cannot read is never an orphan. A symbolic link is judged by its name
    and its own size, never followed: removing it removes nothing it points to.

    Args:
        directory: Absolute path to the release / show root to inspect.
        media_dir: The medium's folder, when *directory* is one below it.

    Returns:
        False only when every entry of the subtree was read as residue.
    """
    media_dir = media_dir or directory
    try:
        entries = list(directory.iterdir())
    except OSError:
        return True

    for entry in entries:
        try:
            mode = entry.stat(follow_symlinks=False).st_mode
        except OSError:
            return True
        if stat.S_ISDIR(mode):
            if _has_main_video(entry, media_dir):
                return True
        elif not _is_residue(entry, media_dir):
            return True
    return False


def _is_residue(path: Path, media_dir: Path) -> bool:
    """Return True if *path* is what a lost medium leaves behind.

    Args:
        path: A file's path. Only a video named as a trailer / sample / extra is read from the
            disk, for its size.
        media_dir: The medium's folder it lies in, at any depth.

    Returns:
        True for a junk file, a :data:`_RESIDUE_EXTENSIONS` file, or a video that is named as a
        trailer / sample / extra AND weighs under
        :data:`~personalscraper.core.media_types.SAMPLE_MAX_BYTES`, unless it may be the medium
        itself (:func:`~personalscraper.core.media_types.may_be_the_medium`: a short film titled
        « …-trailer »). False for any other video,
        and for one whose size cannot be read: an unknown is kept.
    """
    extension = path.suffix.lower().lstrip(".")
    if path.name in _JUNK_FILES or extension in _RESIDUE_EXTENSIONS:
        return True
    if extension not in _VIDEO_EXTENSIONS or _looks_like_main_video(path):
        return False
    try:
        # Never followed, as the entry's type is read: a link's own size is a clip's.
        size = path.stat(follow_symlinks=False).st_size
        return size < SAMPLE_MAX_BYTES and not may_be_the_medium(path.relative_to(media_dir), media_dir.name, size)
    except OSError:
        return False


def _looks_like_main_video(path: Path) -> bool:
    """Return True if *path* is named as a video that is not a trailer / sample / extra.

    Args:
        path: A file's path; nothing is read from the disk.

    Returns:
        True when its extension is a video's and neither its whole stem nor its final token
        (after ``-``, ``.``, ``_`` or a space) is a marker of :data:`_TRAILER_MARKERS`.
    """
    if path.suffix.lower().lstrip(".") not in _VIDEO_EXTENSIONS:
        return False
    return _STEM_TOKEN_SEPARATORS.split(path.stem.lower())[-1] not in _TRAILER_MARKERS


def _is_orphan_release_dir(media_dir: Path, unread: list[Unread]) -> bool:
    """Return True if *media_dir* is read as a stale release holding only residue.

    A release directory is an orphan only when every file of its subtree is read
    as residue (:func:`_has_main_video`). Such directories
    typically result from a manual delete of the video file that left behind
    the ``.actors/`` thumbnails, the ``-trailer.mp4`` extra, the ``.nfo``,
    and the artwork — a real-world residue pattern observed across this
    project's library after partial migrations.

    The directory must contain something (an empty dir is handled by the
    existing ``--only empty`` mode, not this one).

    Args:
        media_dir: Absolute path to the candidate release directory.
        unread: Receives the folder when it cannot be listed, so a dry run names it.

    Returns:
        True if the directory is non-empty AND holds nothing but residue.
    """
    if _is_effectively_empty(media_dir, unread):
        return False
    return not _has_main_video(media_dir)


def clean_library(
    config: Config,
    apply: bool = False,
    only: str | None = None,
    disk_filter: str | None = None,
    category_filter: str | None = None,
    permit: DeletePermit = AllowAllPermit(),
    run_uid: str | None = None,
    *,
    journal: DestructionPort,
) -> CleanResult:
    """Clean the media library across storage disks.

    Dry-run by default — set apply=True to actually delete.
    Iterates ``config.disks``, resolves folder names from
    ``config.category(id).folder_name``, and cleans media directories.

    On real deletions (``apply=True``) each removed file or directory is
    reported to the indexer outbox (best-effort write-through per DESIGN
    §10.2) so the indexer can reconcile removed content at drain time.

    Args:
        config: Config with disk and category definitions.
        apply: If True, actually delete files. If False, only report.
        only: Filter cleanup type: "actors", "empty", "junk", "release",
            "orphans", or None (all). ``orphans`` removes release dirs that
            hold nothing but residue (typical residue: ``.actors/`` + trailer
            + NFO left behind after a manual video delete) and is opt-in:
            it is NEVER part of the default "all" run because deletion is
            irreversible at the release-dir granularity.
        disk_filter: Only clean this disk (by disk.id). None = all.
        category_filter: Only clean this category_id. None = all.
        permit: Deletion authority consulted before each deletion.
            Defaults to :class:`~personalscraper.core.delete_permit.AllowAllPermit`
            (always ALLOW); the command boundary injects the real one. A consult that
            raises refuses that deletion, counted as an error, and the clean goes on.
        run_uid: The ``pipeline_run`` uid of the run that asked the clean, written on every journal
            row so a row can be tied to its run; ``None`` outside a run (a command typed by hand).
        journal: The destructive journal, given by the composition root, that every deletion is recorded in.

    Returns:
        CleanResult with counts and details.
    """
    from personalscraper.indexer.scanner._modes._item_stage import _category_dirs_on_disk  # noqa: PLC0415

    result = CleanResult(dry_run=not apply)

    # Orphans is opt-in: only triggered when the user passes --only orphans.
    # All other modes keep their default "include in all" behaviour.
    clean_actors = only in (None, "actors")
    clean_empty = only in (None, "empty")
    clean_junk = only in (None, "junk")
    clean_release = only in (None, "release")
    clean_orphans = only == "orphans"

    for disk in config.disks:
        if disk_filter and disk.id != disk_filter:
            continue
        if not is_mounted(disk.path):
            log.warning("library_disk_not_mounted", disk=disk.id, path=str(disk.path))
            result.unread.append(Unread(disk.id, UnreadReason.DISK_NOT_MOUNTED))
            continue

        # A disk's ``categories`` gate where NEW media go, not what exists on it: every
        # video category folder present is cleaned. Its own non-video categories
        # (audiobooks) are not video, so the helper skips them; they stay cleaned.
        try:
            category_dirs = _category_dirs_on_disk(config, disk)
        except OSError as exc:
            log.warning("library_clean_list_error", path=str(disk.path), error=str(exc))
            result.unread.append(Unread(str(disk.path), UnreadReason.FOLDER))
            continue
        category_dirs.extend(
            (category_id, disk.path / config.category(category_id).folder_name)
            for category_id in disk.categories
            if category_id in NON_VIDEO_CATEGORY_IDS
        )
        for category_id, category_dir in category_dirs:
            if category_filter and category_id != category_filter:
                continue

            if not category_dir.is_dir():
                log.debug("library_category_not_found", category_dir=str(category_dir), disk=disk.id)
                continue

            # Orphan mode targets video releases only — audiobooks and any
            # future non-video category have a different "main content"
            # definition and would otherwise be flagged as orphans because
            # their .m4b / .mp3 / etc. files are not in _VIDEO_EXTENSIONS.
            skip_orphans_for_category = clean_orphans and category_id in _ORPHAN_NON_VIDEO_CATEGORIES

            try:
                media_dirs = sorted(category_dir.iterdir())
            except OSError as exc:
                result.error_count += 1
                result.errors.append(t("cli_maintenance.clean.cannot_list", entry=str(category_dir), reason=str(exc)))
                result.unread.append(Unread(str(category_dir), UnreadReason.FOLDER))
                log.warning("library_clean_list_error", media_dir=str(category_dir), exc_info=True, error=str(exc))
                continue

            for media_dir in media_dirs:
                if not media_dir.is_dir() or media_dir.name.startswith("."):
                    continue
                if clean_orphans:
                    if skip_orphans_for_category:
                        continue
                    if _is_orphan_release_dir(media_dir, result.unread):
                        db_path = config.indexer.db_path
                        assert db_path is not None, "indexer.db_path must be resolved"
                        _delete_dir(
                            media_dir,
                            result,
                            not apply,
                            "orphan release",
                            db_path,
                            journal,
                            permit=permit,
                            config=config,
                            run_uid=run_uid,
                        )
                    continue
                db_path = config.indexer.db_path
                assert db_path is not None, "indexer.db_path must be resolved"
                _clean_media_dir(
                    media_dir,
                    result,
                    not apply,
                    clean_actors,
                    clean_empty,
                    clean_junk,
                    clean_release,
                    db_path,
                    journal,
                    permit=permit,
                    config=config,
                    run_uid=run_uid,
                )

    return result


def _clean_media_dir(
    media_dir: Path,
    result: CleanResult,
    dry_run: bool,
    clean_actors: bool,
    clean_empty: bool,
    clean_junk: bool,
    clean_release: bool,
    db_path: Path,
    journal: DestructionPort,
    permit: DeletePermit = AllowAllPermit(),
    config: Config | None = None,
    run_uid: str | None = None,
) -> None:
    """Clean a single media directory.

    Args:
        media_dir: Path to media directory.
        result: CleanResult to update.
        dry_run: If True, only count.
        clean_actors: Whether to remove .actors/.
        clean_empty: Whether to remove empty dirs.
        clean_junk: Whether to remove junk files.
        clean_release: Whether to remove release-group artifacts.
        db_path: Resolved ``Config.indexer.db_path`` forwarded to deletion
            helpers for write-through outbox publish (DESIGN §9.4).
        journal: The destructive journal, given by the composition root, that records it.
        permit: Deletion authority forwarded to ``_delete_dir`` / ``_delete_file``
            (default: AllowAllPermit).
        config: Loaded configuration forwarded to ``_delete_dir`` / ``_delete_file`` for the sandbox guard.
        run_uid: The ``pipeline_run`` uid forwarded to ``_delete_dir`` / ``_delete_file`` for the journal.
    """
    try:
        entries = list(media_dir.iterdir())
    except OSError as exc:
        result.error_count += 1
        result.errors.append(t("cli_maintenance.clean.cannot_list", entry=str(media_dir), reason=str(exc)))
        result.unread.append(Unread(str(media_dir), UnreadReason.FOLDER))
        log.warning("library_clean_list_error", media_dir=str(media_dir), exc_info=True, error=str(exc))
        return

    for item in entries:
        name = item.name

        # .actors directory
        if clean_actors and name == ".actors" and item.is_dir():
            _delete_dir(
                item, result, dry_run, ".actors", db_path, journal, permit=permit, config=config, run_uid=run_uid
            )
            continue

        # Junk files (including macOS resource forks "._*")
        if clean_junk and (name in _JUNK_FILES or is_apple_double(name)) and item.is_file():
            _delete_file(
                item, result, dry_run, JUNK_FILE_LABEL, db_path, journal, permit=permit, config=config, run_uid=run_uid
            )
            continue

        # Empty directories and release-group artifacts
        if item.is_dir() and _is_effectively_empty(item, result.unread):
            # Detect release-group style names (contain dots + group suffix)
            is_release = "." in name and any(c.isupper() for c in name.split(".")[-1] if c.isalpha())
            if clean_release and is_release:
                _delete_dir(
                    item,
                    result,
                    dry_run,
                    "release artifact",
                    db_path,
                    journal,
                    permit=permit,
                    config=config,
                    run_uid=run_uid,
                )
            elif clean_empty:
                _delete_dir(
                    item,
                    result,
                    dry_run,
                    "empty dir",
                    db_path,
                    journal,
                    permit=permit,
                    config=config,
                    run_uid=run_uid,
                )

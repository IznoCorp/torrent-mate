"""The one folder-deletion primitive: consult the permit, delete, journal, publish.

Extracted from the disk cleaner's ``_delete_dir`` so that every folder deletion
shares the same trail: a deletion-authority consult (a consult that raises refuses), an
intent row in the ``destructive_op`` journal, an NTFS-tolerant recursive removal, the row
that closes the intent (the act, a failure, or a partial removal naming what was left)
and one best-effort outbox event the indexer drains to retire the removed files.

A journal or outbox failure never raises: the filesystem operation already
succeeded and the indexer reconciles drift at its next scan.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.conf.environment import is_sandboxed
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox
from personalscraper.core.delete_permit import ALLOW, AllowAllPermit, DeletePermit, PermitDecision
from personalscraper.core.identity import ItemId
from personalscraper.core.sqlite import refuse_newer_schema
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INDEX_ONLY_DETAIL,
    INTENT_PREFIX,
    OP_DELETE,
    PARTIAL_PREFIX,
)
from personalscraper.indexer.drift import _soft_delete_file_row
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR
from personalscraper.indexer.phantom_rows import tombstone_item
from personalscraper.indexer.repos.item_repo import (
    _ATTR_DISPATCH_DISK,
    _ATTR_DISPATCH_PATH,
    dispatch_path_key,
    forget_second_folder,
    get_attr,
    name_by_folder,
)
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import parse_title_year

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort

log = get_logger("library.disk_cleaner")

#: ``deleted_item.reason`` of a file retired with the lesser copy of a medium it belonged to.
COPY_TOMBSTONE_REASON = "lesser_copy_deleted"


class DeleteOutcome(StrEnum):
    """How one folder-deletion request ended."""

    DELETED = "deleted"
    VETOED = "vetoed"
    FAILED = "failed"
    PARTIAL = "partial"


@dataclass(frozen=True)
class DeleteResult:
    """What :func:`delete_media_folder` did, with what its callers report.

    Attributes:
        outcome: How the request ended.
        size_bytes: Bytes under the folder before deletion (0 when vetoed).
        deleted_count: 1 when the folder was deleted (or would be, in dry-run), else 0.
        ghosts: Paths of entries that blocked the removal (NTFS NFC/NFD ghost dirents).
        error: The OS error text when *outcome* is ``FAILED`` or ``PARTIAL``, or the permit's failure.
        refused: ``True`` when *outcome* is ``FAILED`` because the permit could not answer:
            nothing was touched.
    """

    outcome: DeleteOutcome
    size_bytes: int = 0
    deleted_count: int = 0
    ghosts: tuple[str, ...] = ()
    error: str | None = None
    refused: bool = False


def _dir_size(path: Path) -> int:
    """Calculate total byte size of a directory recursively."""
    total = 0
    try:
        for f in path.rglob("*"):
            if f.is_file():
                try:
                    total += f.stat().st_size
                except OSError:
                    continue
    except OSError as exc:
        log.warning("library_clean_dir_size_error", path=str(path), exc_info=True, error=str(exc))
    return total


#: The error of a deletion refused because the destructive journal does not answer.
JOURNAL_UNREACHABLE = "the deletion journal does not answer"

#: How many of the entries a partial removal left its journal row names.
_LEFT_SAMPLE = 5


def _entries(path: Path) -> set[str] | None:
    """List every entry below *path*, relative to it, without following symlinks.

    Args:
        path: The folder to list.

    Returns:
        The entries' relative paths (empty when *path* is gone); ``None`` when a directory of
        the tree could not be listed, so what it holds is unknown.
    """
    if not os.path.lexists(path):
        return set()
    unreadable: list[OSError] = []
    found: set[str] = set()
    for top, dirs, files in os.walk(path, onerror=unreadable.append):
        found.update(os.path.relpath(os.path.join(top, name), path) for name in (*dirs, *files))
    return None if unreadable else found


def _publish_deleted(path: Path, label: str, db_path: Path) -> None:
    """Publish a best-effort outbox event signalling that *path* was removed.

    Uses ``op='move'`` with ``src_rel_path=<path-str>`` and an empty
    ``dst_rel_path`` as a convention understood by the drainer to mean the
    path was deleted from the filesystem.  Any exception is swallowed — the
    FS operation already succeeded; the indexer reconciles drift at the next
    scan.

    Args:
        path: Absolute path that was deleted.
        label: Human label for logging (e.g. ``".actors"``, ``"junk file"``).
        db_path: Resolved ``Config.indexer.db_path`` so the event lands in the
            user-configured DB (DESIGN §9.4).
    """
    try:
        from personalscraper.indexer.outbox._disk import disk_id_for_path  # noqa: PLC0415
        from personalscraper.indexer.outbox._publish import publish_event  # noqa: PLC0415

        resolved = disk_id_for_path(path, db_path)
        if resolved is None:
            # Path not in any mounted disk's mount_path — skip outbox publish.
            return
        disk_pk, rel_path = resolved
        publish_event(
            disk_pk,
            op="move",
            payload={
                "src_rel_path": rel_path,
                "dst_rel_path": "",
                "filename": path.name,
                "size_bytes": None,
                "mtime_ns": None,
                "_clean_label": label,
            },
            db_path=db_path,
            source="scanner",
        )
    except Exception as exc:  # noqa: BLE001
        log.debug(
            "library_clean_outbox_skipped",
            path=str(path),
            label=label,
            error=str(exc),
        )


def _scandir_rmtree(path: Path, ghosts: list[str] | None = None) -> None:
    """Recursive delete that survives NTFS-via-macFUSE NFC/NFD filename quirks.

    ``shutil.rmtree`` walks the tree by re-listing each directory and then
    re-stat'ing each entry by its decoded name. macFUSE-NTFS sometimes returns
    a filename in one Unicode normalization form (NFD with combining accent)
    while the kernel inode is reachable only via the other (NFC, single
    codepoint), so the follow-up ``os.unlink(name)`` raises ``FileNotFoundError``
    even though the file was just listed.

    This walker:

    * Uses the ``os.DirEntry`` objects from :func:`os.scandir` and their
      ``.path`` attribute (no re-encoding round-trip).
    * Tolerates **ghost dirents** — entries that ``scandir`` lists but the
      kernel cannot ``stat`` / ``unlink``. These are recorded in *ghosts* and
      skipped. They typically come from filesystem-level inconsistencies that
      only an unmount + fsck can repair; we report them rather than abort the
      whole rmtree, so the caller can free what is freeable.
    * Bottom-up traversal so directories are emptied before they are removed.

    Args:
        path: Directory to remove (symlinks are unlinked, not descended).
        ghosts: Mutable list that receives the path of every entry that
            could not be removed because of a ghost-dirent inconsistency.
            Pass ``None`` (default) to disable collection. The caller may
            then decide whether the parent ``rmdir`` failure is fatal or
            should be reported as a partial cleanup.

    Raises:
        OSError: If the final ``rmdir`` of *path* itself fails for a reason
            other than ``ENOTEMPTY`` (i.e. caused by a ghost remnant). When
            ``ENOTEMPTY`` is raised the function lets it propagate so the
            caller can correlate with the ghost list.
    """
    if path.is_symlink() or not path.is_dir():
        os.unlink(path)
        return

    with os.scandir(path) as it:
        entries = list(it)
    for entry in entries:
        try:
            is_subdir = entry.is_dir(follow_symlinks=False)
        except OSError:
            # Ghost dirent: even is_dir() round-trips through stat and may
            # fail. Treat as a leaf-level ghost so we keep walking siblings.
            if ghosts is not None:
                ghosts.append(entry.path)
            continue
        try:
            if is_subdir:
                _scandir_rmtree(Path(entry.path), ghosts=ghosts)
            else:
                os.unlink(entry.path)
        except FileNotFoundError:
            # Classic NTFS-macFUSE NFC/NFD ghost: listed but unreachable.
            if ghosts is not None:
                ghosts.append(entry.path)
            # Carry on with siblings; the parent rmdir at the bottom of
            # the recursion will surface ENOTEMPTY if any ghost remains.
            continue
    os.rmdir(path)


def tell_gone(folder: Path, db_path: Path) -> None:
    """Ask the index to look at a folder again: its drain retires the files the disk answers « no such file » for.

    Args:
        folder: The media folder, gone or having lost files.
        db_path: The index.
    """
    _publish_deleted(folder, "deletion cut short", db_path)


def clear_leavings(folder: Path, leavings: Iterable[Path]) -> bool:
    """Remove the files named, one by one, then the folders they leave empty, *folder* with them.

    NEVER A TREE: a file nobody named, one that came meanwhile, keeps its folder and stays.

    Args:
        folder: The media folder.
        leavings: Its files that go.

    Returns:
        Whether the folder is gone whole.
    """
    try:
        for path in leavings:
            path.unlink(missing_ok=True)
        for top, _folders, _files in os.walk(folder, topdown=False):
            os.rmdir(top)
    except OSError as exc:
        log.warning("library_clean_leavings_kept", path=str(folder), error=str(exc))
    return not os.path.lexists(folder)


def delete_media_folder(
    path: Path,
    *,
    db_path: Path,
    journal: DestructionPort,
    actor: str,
    label: str,
    permit: DeletePermit = AllowAllPermit(),
    run_uid: str | None = None,
    dry_run: bool = False,
    config: Config | None = None,
) -> DeleteResult:
    """Consult *permit*, delete the folder, journal it and publish the outbox event.

    A permit whose ``may_delete`` raises refuses the deletion (row 662, auditor
    ruling Q1): what a folder's seeding owes is unknown, and unknown is never
    deleted. The failure is logged and answered ``FAILED`` with ``refused`` set,
    so the caller reports an error and goes on. The consult runs in dry-run too,
    so a preview shows what would be skipped or refused. Never raises on a
    journal or outbox failure.

    Args:
        path: Folder to delete.
        db_path: Resolved ``Config.indexer.db_path`` (the outbox target).
        journal: The destructive journal, given by the composition root, that records it.
        actor: Who deletes (``"disk-clean"``, …), written to the journal.
        label: Human label for logs and the journal (e.g. ``".actors"``).
        permit: Deletion authority (default: ``AllowAllPermit``, for a caller with no seed to guard).
        run_uid: Optional correlating ``pipeline_run`` uid for the journal row.
        dry_run: Consult the permit and measure the folder; delete, journal and
            publish nothing.
        config: The loaded configuration, naming the sandbox's roots. Only read in
            a sandbox, where it is required (without it the roots are unknown).

    Returns:
        A :class:`DeleteResult`: ``VETOED`` when the permit refused, ``FAILED``
        when the permit raised (``refused`` and ``error`` filled, nothing touched),
        the folder is absent, the journal does not answer, or its removal raised an ``OSError`` before anything
        went, ``PARTIAL`` when it raised after some entries went (``ghosts`` and
        ``error`` filled for both), otherwise ``DELETED`` with the folder's size.

    Raises:
        SandboxGuardError: In a sandbox, *path* is outside the sandbox's marked,
            mounted roots, or no *config* was given. Nothing is deleted or journaled.
    """
    if is_sandboxed():
        if config is None:
            raise SandboxGuardError(f"cannot delete {path}: a sandbox needs the config to know its roots")
        assert_within_sandbox(config, path)
    try:
        decision: PermitDecision = permit.may_delete(path)
    except Exception as exc:  # noqa: BLE001 — any failure of the consult is an unknown, refused
        log.warning("disk_cleaner.permit_error", path=str(path), label=label, error=str(exc))
        return DeleteResult(DeleteOutcome.FAILED, error=str(exc) or type(exc).__name__, refused=True)
    if decision is not ALLOW:
        log.info(
            "disk_cleaner.skipped_by_obligation",
            path=str(path),
            label=label,
            reason=str(decision),
        )
        return DeleteResult(DeleteOutcome.VETOED)

    size = _dir_size(path)
    if dry_run:
        return DeleteResult(DeleteOutcome.DELETED, size_bytes=size, deleted_count=1)

    if not os.path.lexists(path):
        # Nothing is there to destroy: no intent to write, the removal is reported failed as before.
        return DeleteResult(DeleteOutcome.FAILED, error=f"{path} does not exist")
    if not journal.reachable():
        # §7, R-5: an act the journal could not trace is not done (as dispatch, torrent-mate#1397).
        log.warning("library_clean_journal_unreachable", label=label, path=str(path))
        return DeleteResult(DeleteOutcome.FAILED, size_bytes=size, error=JOURNAL_UNREACHABLE)
    before = _entries(path)
    # The detail names who deletes, as its row's actor does: a deletion asked from the library's page
    # was recorded as a disk clean (row 778).
    detail = f"{actor}: {label}"
    # §7 / Star City, R-5: the intent row goes BEFORE the first unlink, so a removal that stops part-way
    # is never untraced.
    journal.record(op=OP_DELETE, path=path, actor=actor, detail=f"{INTENT_PREFIX}{detail}", run_uid=run_uid)
    ghosts: list[str] = []
    try:
        _scandir_rmtree(path, ghosts=ghosts)
    except OSError as exc:
        # Most common failure: ENOTEMPTY raised by os.rmdir(path) because at
        # least one ghost dirent (NFC/NFD inconsistency) blocked the leaf
        # walk. The caller gets the ghost list so the operator can decide on a
        # manual fix (typically unmount + fsck of the NTFS volume).
        if ghosts:
            log.warning(
                "library_clean_ghost_dirent",
                label=label,
                path=str(path),
                ghost_count=len(ghosts),
                ghost_sample=ghosts[:5],
                error=str(exc),
            )
        else:
            log.warning(
                "library_clean_ntfs_error",
                label=label,
                path=str(path),
                exc_info=True,
                error=str(exc),
            )
        left = _entries(path)
        if before is not None and left is not None and not before - left:
            journal.record(op=OP_DELETE, path=path, actor=actor, detail=f"{FAILED_PREFIX}{detail}", run_uid=run_uid)
            return DeleteResult(DeleteOutcome.FAILED, size_bytes=size, ghosts=tuple(ghosts), error=str(exc))
        # Some entries went (or what went cannot be told): the row says what was left, the caller is told
        # PARTIAL, and the indexer is asked to retire the files that are gone.
        named = sorted(left)[:_LEFT_SAMPLE] if left is not None else []
        what_left = f"{len(left)} left: {', '.join(named)}" if left is not None else "what is left is unreadable"
        if before is not None and left is not None:
            # What went, as well as what was left: the row alone tells how much of the folder is gone.
            what_left = f"{len(before - left)} gone, {what_left}"
        journal.record(
            op=OP_DELETE, path=path, actor=actor, detail=f"{PARTIAL_PREFIX}{detail} — {what_left}", run_uid=run_uid
        )
        _publish_deleted(path, label, db_path)
        return DeleteResult(DeleteOutcome.PARTIAL, size_bytes=size, ghosts=tuple(ghosts), error=str(exc))

    log.info("library_clean_deleted_dir", label=label, path=str(path))
    journal.record(op=OP_DELETE, path=path, actor=actor, detail=detail, run_uid=run_uid)
    # Write-through: notify the indexer that this subtree was removed.
    _publish_deleted(path, label, db_path)
    return DeleteResult(DeleteOutcome.DELETED, size_bytes=size, deleted_count=1)


def remove_items(
    db_path: Path, item_ids: Sequence[ItemId], *, journal: DestructionPort | None, actor: str, reason: str
) -> int:
    """Remove index rows (their releases, files, seasons and episodes by cascade), tombstoned and journaled.

    The rows go in one transaction, each with its ``deleted_item`` tombstone; the journal
    rows (``record_destruction(op="delete", path="index:media_item/<id>")``) are written
    after it commits, through the journal's own connection, and never raise.

    The index row's own line (``index:media_item/<id>``, an id each re-index reuses) names
    nothing: a caller that already journaled the folders it deleted, which name the medium,
    passes no journal so the deletion is one line, not two.

    Args:
        db_path: Path of ``library.db``.
        item_ids: The ``media_item`` rows to remove.
        journal: The destructive journal, given by the composition root, that records it;
            ``None`` when the rows' removal is already traced by the folders' own lines.
        actor: Who deletes, written to the journal (``web:<account id>``).
        reason: The tombstones' ``deleted_item.reason``.

    Returns:
        The rows removed (a row already gone is not counted).

    Raises:
        sqlite3.Error: When the transaction fails; it is rolled back and nothing is removed.
    """
    if not item_ids:
        return 0
    now = int(time.time())
    removed: list[ItemId] = []
    with closing(sqlite3.connect(str(db_path), isolation_level=None)) as conn:
        refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
        apply_pragmas(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            for item_id in dict.fromkeys(item_ids):
                if conn.execute("SELECT 1 FROM media_item WHERE id = ?", (item_id,)).fetchone() is None:
                    continue
                tombstone_item(conn, item_id, now, reason=reason)
                conn.execute("DELETE FROM media_item WHERE id = ?", (item_id,))
                removed.append(item_id)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    for item_id in removed:
        if journal is not None:
            journal.record(op=OP_DELETE, path=f"index:media_item/{item_id}", actor=actor, detail=INDEX_ONLY_DETAIL)
        log.info("app.library.delete_row_removed", item_id=item_id, actor=actor)
    return len(removed)


def forget_copy_files(
    db_path: Path,
    item_id: ItemId,
    file_ids: Sequence[int],
    *,
    kept_disk: str | None = None,
    kept_folder: Path | None = None,
) -> int:
    """Tombstone the files a medium's lesser copies lost and point its dispatch folder at the copy kept.

    Each file is retired as the scanner retires one: ``deleted_at`` and its ``deleted_item``
    tombstone (reason :data:`COPY_TOMBSTONE_REASON`), together.

    The medium's row stays. Its ``dispatch_disk`` / ``dispatch_path`` attributes, when it
    has them, are repointed in the same transaction: left on a deleted folder, the next
    dispatch would file the medium somewhere new. A row whose folder changes is named by the one it takes:
    « Friends [UNCUT] » stayed the title of « Friends (1994) », kept, once its own folder was deleted.

    Args:
        db_path: Path of ``library.db``.
        item_id: The medium's row.
        file_ids: The ``media_file`` rows of the files that left the disk, possibly none.
        kept_disk: ``disk.label`` of the copy kept.
        kept_folder: The media folder kept; ``None`` when no folder went (files beside the ones kept), and the
            row's folder and title then stay as they are.

    Returns:
        The files tombstoned (one already tombstoned is not counted).

    Raises:
        sqlite3.Error: When the transaction fails; it is rolled back.
    """
    now = int(time.time())
    with closing(sqlite3.connect(str(db_path), isolation_level=None)) as conn:
        refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
        apply_pragmas(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.row_factory = sqlite3.Row
            live = [
                row
                for file_id in file_ids
                for row in conn.execute(
                    "SELECT id, path_id, filename, oshash, size_bytes, mtime_ns, miss_strikes"
                    " FROM media_file WHERE id = ? AND deleted_at IS NULL",
                    (file_id,),
                )
            ]
            conn.row_factory = None
            for row in live:
                _soft_delete_file_row(conn, row, now, COPY_TOMBSTONE_REASON)
            forgotten = len(live)
            if kept_folder is not None:
                recorded = get_attr(conn, item_id, _ATTR_DISPATCH_PATH)
                if (
                    recorded is not None
                    and recorded.value
                    and dispatch_path_key(recorded.value) != dispatch_path_key(str(kept_folder))
                ):
                    name_by_folder(conn, item_id, *parse_title_year(kept_folder.name))
                conn.executemany(
                    "UPDATE item_attribute SET value = ? WHERE item_id = ? AND key = ?",
                    [(kept_disk, item_id, _ATTR_DISPATCH_DISK), (str(kept_folder), item_id, _ATTR_DISPATCH_PATH)],
                )
                # The folder kept is the medium's own from now on.
                forget_second_folder(conn, str(kept_folder))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    log.info("app.library.delete_copy_files_forgotten", item_id=item_id, files=forgotten)
    return forgotten


__all__ = [
    "JOURNAL_UNREACHABLE",
    "clear_leavings",
    "tell_gone",
    "DeleteOutcome",
    "DeleteResult",
    "delete_media_folder",
    "forget_copy_files",
    "remove_items",
]

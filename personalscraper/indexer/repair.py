"""Repair queue management for the media indexer.

Provides functions to enqueue repair requests, drain pending repairs within a
time budget, and inspect queue health for monitoring.

Functions:
- :func:`enqueue_repair` — insert a new ``repair_queue`` row with ``status='pending'``.
- :func:`drain` — process pending repair rows in FIFO order within a wall-clock budget.
- :func:`get_queue_health` — return ``(oldest_pending_age_seconds, pending_depth)``
  for use by ``library-status``.
- :func:`soft_delete_subtree` — soft-delete every ``media_file`` row under a given
  ``path.id`` (the ``soft_delete_subtree`` action consumed by ``library-repair``).
- :func:`repair_content_drift` — refresh the content-derived columns (oshash,
  xxh3_partial, enrichment invalidation) of a drifted ``media_file`` row.
- :func:`repair_processor` — default repair processor wired into ``library-repair``;
  dispatches on ``scope`` + ``payload_json['action']`` (or ``reason``).
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from personalscraper.core.listed_absent import listed_absent
from personalscraper.indexer.repos import log_repo, unidentified_repo
from personalscraper.indexer.schema import DeletedItemRow, DiskRow, RepairQueueRow, RepairScope
from personalscraper.logger import get_logger

log = get_logger("indexer.repair")


class RepairDeferred(Exception):
    """A repair that could not be done now: its row stays ``pending`` for a later drain.

    Raised by a processor when what it must read cannot be read (the disk is not mounted
    or not verified, the file cannot be stat'd or hashed). The row was not done, so it is
    never marked ``done``; it was not refused, so it is not ``failed``.
    """


class RepairUntreated(Exception):
    """A repair row of a kind no handler treats: :func:`drain` marks it ``failed``, never ``done``."""


#: The reason of a content-drift repair (the incremental scan and ``verify``).
CONTENT_DRIFT_REASON = "content_drift"

#: The action of a path whose directory is gone (``detect_path_missing``).
SOFT_DELETE_SUBTREE_ACTION = "soft_delete_subtree"


def has_treatment(scope: str, reason: str, payload: dict[str, Any]) -> bool:
    """Say whether :func:`repair_processor` treats a repair row of this kind.

    The one list of treated kinds: the processor dispatches on it, and a producer asks it
    before enqueuing (a row nothing treats was marked ``done`` with no work, X-7).

    Args:
        scope: ``repair_queue.scope``.
        reason: ``repair_queue.reason``.
        payload: The parsed ``payload_json``.

    Returns:
        ``True`` for ``path`` + action ``soft_delete_subtree`` and for ``file`` + reason
        ``content_drift``.
    """
    if scope == "path":
        return payload.get("action") == SOFT_DELETE_SUBTREE_ACTION
    return scope == "file" and reason == CONTENT_DRIFT_REASON


# ---------------------------------------------------------------------------
# enqueue_repair
# ---------------------------------------------------------------------------


def enqueue_repair(
    conn: sqlite3.Connection,
    *,
    scope: RepairScope,
    scope_id: int,
    reason: str,
    payload: dict[str, Any] | None = None,
) -> int | None:
    """Insert a new repair queue entry and return the assigned rowid.

    The row is created with ``status='pending'``, ``attempts=0``, and
    ``attempted_at=NULL``.  The caller is responsible for managing the
    enclosing transaction.

    The one gate of the queue: a kind :func:`has_treatment` does not list is not
    enqueued, and ``None`` is returned. Enqueued, such a row was marked ``failed`` by
    the drain (it was marked ``done`` with no work before X-7), where nothing counts
    failed rows, and its pending row swallowed a later treated repair of the same
    target (the pending-unique index). The producer counts what this gate keeps out.

    Args:
        conn: Open SQLite connection.
        scope: Logical scope of the repair, e.g. ``'file'``, ``'item'``,
            ``'release'``, ``'disk'``.
        scope_id: Application-managed soft FK whose meaning depends on *scope*.
        reason: Human-readable reason string, e.g. ``'content_drift'`` or
            ``'oshash_collision'``.
        payload: Optional dict of additional context.  Serialised to JSON.
            Defaults to an empty dict when ``None``.

    Returns:
        The ``rowid`` (= ``id``) of the newly inserted row (or of the pending row that
        already covered the target), or ``None`` when no handler treats the kind.
    """
    if not has_treatment(scope, reason, payload or {}):
        log.info("indexer.repair.untreated_not_enqueued", scope=scope, scope_id=scope_id, reason=reason)
        return None
    payload_json: str = json.dumps(payload or {})
    now: int = int(time.time())

    row = RepairQueueRow(
        id=0,  # ignored on insert
        scope=scope,
        scope_id=scope_id,
        reason=reason,
        payload_json=payload_json,
        enqueued_at=now,
        status="pending",
        attempted_at=None,
        attempts=0,
    )

    # Migration 003 added a partial UNIQUE index keyed on
    # ``(scope, scope_id) WHERE status='pending'`` so that repeated drift
    # events targeting the same artefact do not pile up redundant queue
    # entries.  ``INSERT OR IGNORE`` makes the dedup invisible to callers.
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO repair_queue (
            scope, scope_id, reason, payload_json,
            enqueued_at, status, attempted_at, attempts
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.scope,
            row.scope_id,
            row.reason,
            row.payload_json,
            row.enqueued_at,
            row.status,
            row.attempted_at,
            row.attempts,
        ),
    )
    rowid: int | None = cursor.lastrowid
    if rowid is None or cursor.rowcount == 0:
        existing = conn.execute(
            "SELECT id FROM repair_queue WHERE scope = ? AND scope_id = ? AND status = 'pending'",
            (scope, scope_id),
        ).fetchone()
        rowid = int(existing[0]) if existing is not None else 0
        log.debug("indexer.repair.enqueue_deduped", scope=scope, scope_id=scope_id, existing_rowid=rowid)
        return rowid
    log.debug("indexer.repair.enqueued", scope=scope, scope_id=scope_id, reason=reason, rowid=rowid)
    return rowid


# ---------------------------------------------------------------------------
# RepairStats
# ---------------------------------------------------------------------------


@dataclass
class RepairStats:
    """Statistics returned by :func:`drain` after processing the repair queue.

    Args:
        processed: Total number of rows visited (regardless of outcome).
        succeeded: Number of rows transitioned to ``status='done'``.
        failed: Number of rows transitioned to ``status='failed'`` (an untreated kind
            among them).
        deferred: Number of rows left ``pending`` because their processor could not
            read what the repair needs (:class:`RepairDeferred`); a later drain retries them.
        budget_exhausted: ``True`` if the drain loop was halted because the
            wall-clock budget was exceeded before the queue was empty.
        oldest_pending_age_seconds: Age of the oldest *still-pending* row at
            drain-end in seconds.  ``None`` if no pending rows remain.
        pending_depth: Number of rows still in ``status='pending'`` at drain-end.
    """

    processed: int
    succeeded: int
    failed: int
    budget_exhausted: bool
    oldest_pending_age_seconds: int | None
    pending_depth: int
    deferred: int = 0


# ---------------------------------------------------------------------------
# drain
# ---------------------------------------------------------------------------

#: Batch size for the SELECT-pending loop.
_DRAIN_BATCH: int = 100


def drain(
    conn: sqlite3.Connection,
    *,
    budget_seconds: float,
    processor: Callable[[sqlite3.Connection, RepairQueueRow], None] | None = None,
    only_ids: Collection[int] | None = None,
) -> RepairStats:
    """Process pending repair rows in FIFO order within a wall-clock time budget.

    Algorithm:

    1. SELECT up to :data:`_DRAIN_BATCH` rows with ``status='pending'`` ordered by
       ``enqueued_at ASC``.
    2. For each row, check whether the elapsed wall time exceeds *budget_seconds*.
       If so, set ``budget_exhausted=True`` and return early.
    3. Within a short transaction: set ``attempted_at=now``, increment ``attempts``.
    4. Call *processor(conn, row)*.  The default processor (``None``) is a no-op
       that logs ``indexer.repair.noop`` — real handlers are wired in later phases.
    5. On success set ``status='done'``; on :class:`RepairDeferred` leave the row
       ``pending`` (not fetched again by this drain); on any other exception (an
       untreated kind among them, :class:`RepairUntreated`) set ``status='failed'``
       and log the error.
    6. Commit and log ``indexer.repair.processed``.
    7. When the batch is exhausted (no more pending rows), return.

    Args:
        conn: Open SQLite connection.  Transaction management is handled
            internally — do **not** hold an open transaction when calling.
        budget_seconds: Maximum wall-clock seconds to spend draining.  The check
            is performed **before** processing each row, so the actual runtime
            may slightly exceed the budget by the duration of one processor call.
        processor: Optional callable taking ``(conn, row)`` that performs the
            actual repair for a single queue entry.  When ``None`` the default
            noop processor is used.
        only_ids: When given, only the pending rows whose ``repair_queue.id`` is in
            this collection are drained (a targeted refresh must not process the
            rest of the queue). ``None`` drains every pending row.

    Returns:
        :class:`RepairStats` with counts and queue-health snapshot at drain-end.
    """
    deadline: float = time.monotonic() + budget_seconds
    processed = 0
    succeeded = 0
    failed = 0
    deferred: list[int] = []
    budget_exhausted = False
    # Keyset cursor over the FIFO order: the last row this drain fetched. A row deferred
    # by this drain stays pending, and the cursor alone keeps it from being fetched again
    # until the next drain. An ``id NOT IN (...)`` list of them grew one SQL variable per
    # deferred row, past SQLite's variable limit, and was re-sent whole at every batch.
    cursor: tuple[int, int] | None = None

    while True:
        # Fetch the next batch of pending rows in FIFO order.
        only_clause = ""
        only_params: list[int] = []
        if only_ids is not None:
            only_params = sorted(only_ids)
            only_clause = f" AND id IN ({','.join('?' * len(only_params))})"
        if cursor is not None:
            only_clause += " AND (enqueued_at > ? OR (enqueued_at = ? AND id > ?))"
            only_params = [*only_params, cursor[0], cursor[0], cursor[1]]
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"""
            SELECT id, scope, scope_id, reason, payload_json,
                   enqueued_at, status, attempted_at, attempts
              FROM repair_queue
             WHERE status = 'pending'{only_clause}
             ORDER BY enqueued_at ASC, id ASC
             LIMIT ?
            """,  # noqa: S608 — only placeholders are interpolated
            (*only_params, _DRAIN_BATCH),
        ).fetchall()
        conn.row_factory = None

        if not rows:
            # Queue empty — normal termination.
            break

        for raw in rows:
            # Budget check before each row.
            if time.monotonic() >= deadline:
                budget_exhausted = True
                oldest, depth = get_queue_health(conn)
                return RepairStats(
                    processed=processed,
                    succeeded=succeeded,
                    failed=failed,
                    budget_exhausted=True,
                    oldest_pending_age_seconds=oldest,
                    pending_depth=depth,
                    deferred=len(deferred),
                )

            cursor = (int(raw["enqueued_at"]), int(raw["id"]))
            row = RepairQueueRow(
                id=raw["id"],
                scope=raw["scope"],
                scope_id=raw["scope_id"],
                reason=raw["reason"],
                payload_json=raw["payload_json"],
                enqueued_at=raw["enqueued_at"],
                status=raw["status"],
                attempted_at=raw["attempted_at"],
                attempts=raw["attempts"],
            )

            now = int(time.time())
            # Update attempt metadata before calling the processor.
            conn.execute(
                "UPDATE repair_queue SET attempted_at = ?, attempts = attempts + 1 WHERE id = ?",
                (now, row.id),
            )

            try:
                if processor is not None:
                    processor(conn, row)
                else:
                    # Default noop processor — real handlers wired in later phases.
                    log.debug("indexer.repair.noop", row_id=row.id, scope=row.scope, reason=row.reason)

                conn.execute(
                    "UPDATE repair_queue SET status = 'done' WHERE id = ?",
                    (row.id,),
                )
                conn.commit()
                succeeded += 1

            except RepairDeferred as exc:
                # Not done and not refused: the row stays pending, its attempt counted.
                conn.commit()
                deferred.append(row.id)
                log.warning(
                    "indexer.repair.deferred",
                    row_id=row.id,
                    scope=row.scope,
                    reason=row.reason,
                    error=str(exc),
                )

            except Exception as exc:  # noqa: BLE001 — catch-all to mark failed
                conn.execute(
                    "UPDATE repair_queue SET status = 'failed' WHERE id = ?",
                    (row.id,),
                )
                conn.commit()
                failed += 1
                log.error(
                    "indexer.repair.failed",
                    row_id=row.id,
                    scope=row.scope,
                    reason=row.reason,
                    error=str(exc),
                )

            processed += 1
            log.debug("indexer.repair.processed", row_id=row.id, scope=row.scope, reason=row.reason)

    oldest, depth = get_queue_health(conn)
    return RepairStats(
        processed=processed,
        succeeded=succeeded,
        failed=failed,
        budget_exhausted=budget_exhausted,
        oldest_pending_age_seconds=oldest,
        pending_depth=depth,
        deferred=len(deferred),
    )


# ---------------------------------------------------------------------------
# get_queue_health
# ---------------------------------------------------------------------------


def get_queue_health(conn: sqlite3.Connection) -> tuple[int | None, int]:
    """Return the age of the oldest pending row and the total pending depth.

    Used by ``library-status`` to emit a WARNING when the queue is stale or deep.

    Args:
        conn: Open SQLite connection.

    Returns:
        A ``(oldest_pending_age_seconds, pending_depth)`` tuple.  When no
        pending rows exist, ``oldest_pending_age_seconds`` is ``None`` and
        ``pending_depth`` is ``0``.
    """
    row = conn.execute(
        """
        SELECT MIN(enqueued_at) AS oldest_enqueued_at, COUNT(*) AS depth
          FROM repair_queue
         WHERE status = 'pending'
        """
    ).fetchone()

    if row is None:
        return (None, 0)

    depth: int = row[1] if isinstance(row, tuple) else row["depth"]
    oldest_enqueued_at: int | None = row[0] if isinstance(row, tuple) else row["oldest_enqueued_at"]

    if depth == 0 or oldest_enqueued_at is None:
        return (None, 0)

    age_seconds: int = int(time.time()) - oldest_enqueued_at
    return (age_seconds, depth)


# ---------------------------------------------------------------------------
# soft_delete_subtree
# ---------------------------------------------------------------------------


def _refresh_disk_merkle(
    conn: sqlite3.Connection,
    disk_id: int,
    fs_type_overrides: dict[str, str] | None = None,
) -> str | None:
    """Recompute and persist ``disk.merkle_root`` from the current live file set.

    Reads every live (``deleted_at IS NULL``, ``oshash IS NOT NULL``)
    ``media_file`` row whose path belongs to *disk_id*, recomputes the merkle
    root via :func:`compute_merkle_root`, and writes it back into the
    ``disk`` row.  Used after destructive operations (e.g.
    :func:`soft_delete_subtree`) so the stored root stays coherent with the
    live file set — without this, ``library-index --mode quick`` later trips
    the bulk-change protection because the stored vs computed delta is huge.

    The recomputed root MUST be FS-aware and match the scanner's bucketing,
    otherwise the next scan's Merkle short-circuit can never reproduce the
    root this function wrote and a coarse filesystem (exFAT 2 s, HFS+ 1 s)
    re-walks (or bulk-change-freezes) forever.  The recomputation therefore
    goes through the SAME helper the scanner uses —
    :func:`~personalscraper.indexer.scanner._walker._build_disk_fingerprints` —
    with the per-disk capability resolved exactly the way the scanner resolves
    it (:func:`~personalscraper.indexer._fs_capability.resolve_capability`).
    On NTFS/APFS/ext4 (granularity 1) the bucketing is the identity transform,
    so the written root is byte-identical to the legacy raw behaviour.

    .. note::
       The repair cascade (``library-repair`` → :func:`drain` →
       :func:`repair_processor` → :func:`soft_delete_subtree`) calls this with
       *fs_type_overrides* left at ``None`` because the
       ``Callable[[conn, row], None]`` processor protocol consumed by
       :func:`drain` has no channel for the operator override map.  Auto-detect
       (``resolve_capability(mount_path, None)``) is correct for that path: it
       probes the live mount and matches the scanner for the common
       no-override case.  The operator ``DiskConfig.fs_type`` override is
       honoured end-to-end via the scan and ``library-doctor`` paths, which DO
       thread the map; *fs_type_overrides* is exposed here so a direct caller
       that already holds the map (e.g. a future batched end-of-drain refresh)
       can pass it.

    Args:
        conn: Open SQLite connection with an active transaction.
        disk_id: PK of the ``disk`` row whose ``merkle_root`` should be
            refreshed. If the disk row has ``merkle_root IS NULL`` (never
            scanned), this is a no-op.
        fs_type_overrides: Optional mapping of the STABLE disk identity
            (``DiskConfig.id`` == ``DiskRow.label``) to a canonical fs-type
            override token.  ``None`` (the default, used by the repair cascade)
            means auto-detect the capability from the disk's ``mount_path``.

    Returns:
        The new merkle root that was written, or ``None`` if the disk had no
        prior merkle (no-op).
    """
    # Lazy imports keep the (scanner ↔ repair) import edge acyclic — the
    # scanner package transitively reaches repair during normal runs.
    from personalscraper.indexer._fs_capability import resolve_capability  # noqa: PLC0415
    from personalscraper.indexer.merkle import compute_merkle_root  # noqa: PLC0415
    from personalscraper.indexer.scanner._walker import _build_disk_fingerprints  # noqa: PLC0415

    row = conn.execute("SELECT label, mount_path, merkle_root FROM disk WHERE id = ?", (disk_id,)).fetchone()
    if row is None or row[2] is None:
        return None
    overrides = fs_type_overrides or {}
    # Resolve the per-disk capability the SAME way the scanner does: override
    # keyed on the STABLE label, else auto-detect from mount_path.
    capability = resolve_capability(row[1] or "", overrides.get(row[0]))
    fingerprints = _build_disk_fingerprints(conn, disk_id, capability)
    new_root = compute_merkle_root(fingerprints)
    conn.execute("UPDATE disk SET merkle_root = ? WHERE id = ?", (new_root, disk_id))
    log.info(
        "indexer.repair.merkle_refreshed",
        disk_id=disk_id,
        new_root=new_root,
        files_hashed=len(fingerprints),
    )
    return new_root


def soft_delete_subtree(conn: sqlite3.Connection, path_id: int, *, refresh_merkle: bool = True) -> int:
    """Soft-delete, then hard-prune a phantom path subtree.

    Five-step cascade so the path row is actually removed AND the disk's
    stored merkle stays coherent with the live file set:

    1. Soft-delete every live ``media_file`` row (``deleted_at = now``). The
       count returned reflects this step.
    1b. Write a ``deleted_item`` tombstone for every row about to be
       hard-deleted, ``reason='subtree_pruned'``. This is the audit trail, and
       it has to be a row rather than a log line: step 2 destroys the only
       other record of what was here. The snapshot carries the disk id and the
       relative path, not just ``path_id``, because step 3 deletes the path row
       too and an id alone would point at nothing.
    2. Hard-DELETE every ``media_file`` row under the path (including any
       already tombstoned) — the foreign key
       ``media_file.path_id REFERENCES path(id) ON DELETE RESTRICT`` would
       otherwise block step 3.
    3. Hard-DELETE the ``path`` row itself. ``detect_path_missing`` then
       stops seeing it (closes the reconcile loop).
    4. Refresh ``disk.merkle_root`` for the disk that owned the path so that
       a subsequent ``library-index --mode quick`` does not trip the
       bulk-change-detected protection (each pruned subtree shifts the merkle
       — without this refresh, deleting N paths makes the stored merkle
       diverge by N×files / total ratio and the next quick scan refuses to
       commit).  No-op when the disk has no stored merkle.

    Steps 1-4 run in the caller's enclosing transaction; the caller commits.

    .. note::
       Step 4 cost is O(files-on-disk).  When called inside a tight loop
       (e.g. ``library-repair`` draining 300+ pending rows for the same
       disk), each call re-hashes the whole disk.  Future work: batch the
       refresh at end-of-drain via a "dirty disks" set in
       :func:`repair_processor`.

    Args:
        conn: Open SQLite connection with an active transaction.
        path_id: PK of the ``path`` row whose subtree should be pruned.
        refresh_merkle: Whether step 4 runs. ``False`` for a path holding no live file: the
            fingerprint covers live files alone, so nothing it reads has moved.

    Returns:
        Number of ``media_file`` rows that this call tombstoned (step 1 only
        — does NOT include files already tombstoned by a previous run).
    """
    # Capture the path's identity BEFORE the row is deleted (step 3). The
    # disk_id is needed for the merkle refresh, and both it and the relative path go
    # into the audit records: a snapshot naming only ``path_id`` would point
    # at a row that no longer exists once this call returns.
    path_row = conn.execute("SELECT disk_id, rel_path FROM path WHERE id = ?", (path_id,)).fetchone()
    disk_id: int | None = int(path_row[0]) if path_row else None
    relative_path: str | None = str(path_row[1]) if path_row else None

    now = int(time.time())

    # Steps 1-3 are one unit of work. Before the audit records existed, the
    # soft-delete UPDATE and the hard DELETE were adjacent statements with
    # nothing between them that could raise; the tombstone loop sits in that
    # gap and CAN raise. ``drain`` marks the queue row ``failed`` and then
    # COMMITS, and nothing in this module rolls back, so without this savepoint
    # a failure mid-loop leaves every file under the path marked deleted —
    # invisible to the library while still present on disk — with the path row
    # surviving, so ``detect_path_missing`` re-flags it forever and the merkle
    # is never refreshed. ``apply_soft_deletes`` guards its own loop the same
    # way, for the same reason.
    conn.execute("SAVEPOINT prune_subtree")
    try:
        n_soft: int = conn.execute(
            "UPDATE media_file SET deleted_at = ? WHERE path_id = ? AND deleted_at IS NULL",
            (now, path_id),
        ).rowcount

        # Step 1b — the audit record, written before the rows stop existing.
        # Every row about to be hard-deleted leaves a ``deleted_item`` tombstone
        # in the same table ``apply_soft_deletes`` writes to, so a prune that
        # turns out to have been wrong can be read back rather than merely
        # regretted. A row the strike mechanism had already tombstoned gets one
        # here too: that record describes a soft delete and names a path row
        # about to vanish, while this one records the prune and stands on its
        # own.
        #
        # ``release_id`` and ``miss_strikes`` are in the snapshot because
        # reading a tombstone back is the whole point of writing it:
        # ``release_id`` is the only link from the file to its release and its
        # title, without which a record names a filename belonging to nothing,
        # and ``miss_strikes`` is the corroborating evidence for whether the
        # scanner had also stopped seeing the file or only the path check
        # failed — the same reasoning ``apply_soft_deletes`` spells out.
        doomed = conn.execute(
            "SELECT id, release_id, filename, oshash, size_bytes, mtime_ns, miss_strikes, deleted_at "
            "FROM media_file WHERE path_id = ?",
            (path_id,),
        ).fetchall()
        for file_row in doomed:
            log_repo.insert_deleted_item(
                conn,
                DeletedItemRow(
                    id=0,  # ignored on insert
                    kind="file",
                    original_id=int(file_row[0]),
                    deleted_at=now,
                    reason="subtree_pruned",
                    payload_json=json.dumps(
                        {
                            "id": int(file_row[0]),
                            "release_id": file_row[1],
                            "path_id": path_id,
                            "disk_id": disk_id,
                            "rel_path": relative_path,
                            "filename": file_row[2],
                            "oshash": file_row[3],
                            "size_bytes": file_row[4],
                            "mtime_ns": file_row[5],
                            "miss_strikes": file_row[6],
                            "deleted_at": file_row[7],
                        }
                    ),
                ),
            )

        n_hard: int = conn.execute(
            "DELETE FROM media_file WHERE path_id = ?",
            (path_id,),
        ).rowcount
        conn.execute("DELETE FROM path WHERE id = ?", (path_id,))
    except sqlite3.Error:
        conn.execute("ROLLBACK TO prune_subtree")
        conn.execute("RELEASE prune_subtree")
        raise
    conn.execute("RELEASE prune_subtree")

    new_merkle: str | None = None
    if disk_id is not None and refresh_merkle:
        new_merkle = _refresh_disk_merkle(conn, disk_id)

    log.info(
        "indexer.repair.soft_delete_subtree",
        path_id=path_id,
        files_soft_deleted=n_soft,
        files_hard_deleted=n_hard,
        path_row_deleted=True,
        disk_merkle_refreshed=new_merkle is not None,
        deleted_at=now,
    )
    return n_soft


def settle_gone_folders(conn: sqlite3.Connection, disk: DiskRow, *, dry_run: bool = False) -> int:
    """Take out of the index the folders of a disk that are gone and hold no live file any more.

    A deletion retires a folder's files and leaves their rows, and with them the folder's own row: no walk ever
    visited it again, so ``library-doctor`` counted it missing for good and nothing said how to settle it.

    THE STRIKES STAY THE SAFETY: a folder whose file is still live is left alone, so a file the walks stopped
    finding keeps its folder until the threshold retires it; so is one a repair still waits on. What is taken
    out keeps its audit record
    (:func:`soft_delete_subtree`). The disk is verified, each folder positively absent from its parent's listing,
    and the disk is verified again after the listings, before the first delete.

    Args:
        conn: Open SQLite connection; the caller commits.
        disk: The disk, walked to its end by the caller.
        dry_run: Count the folders and write nothing.

    Returns:
        How many folders were taken out, or would be; 0 when the disk does not verify.
    """
    from personalscraper.indexer.merkle import DiskMountStatus, verify_disk_mounted  # noqa: PLC0415

    if disk.mount_path is None or verify_disk_mounted(disk) is not DiskMountStatus.MOUNTED_AND_VERIFIED:
        return 0
    mount = Path(disk.mount_path)
    rows = conn.execute(
        "SELECT p.id, p.rel_path FROM path p WHERE p.disk_id = ? AND p.rel_path != ''"
        " AND NOT EXISTS (SELECT 1 FROM media_file mf WHERE mf.path_id = p.id AND mf.deleted_at IS NULL)"
        " AND NOT EXISTS (SELECT 1 FROM media_file mf JOIN repair_queue rq ON rq.scope = 'file' AND rq.scope_id = mf.id"
        " WHERE mf.path_id = p.id AND rq.status IN ('pending', 'running'))",
        (disk.id,),
    ).fetchall()
    gone = [int(path_id) for path_id, rel_path in rows if listed_absent(mount / str(rel_path), mount)]
    # Those no provider id names have no row of their own, only the list a person identifies them from.
    unlisted = unidentified_repo.gone_from(conn, mount)
    found = len(gone) + len(unlisted)
    if dry_run or not found:
        return found
    if verify_disk_mounted(disk) is not DiskMountStatus.MOUNTED_AND_VERIFIED:
        log.warning("indexer.repair.gone_folders_kept_unmounted", disk_id=disk.id, folders=found)
        return 0
    for one in unlisted:
        unidentified_repo.forget(conn, one)
    for path_id in gone:
        soft_delete_subtree(conn, path_id, refresh_merkle=False)
    log.info("indexer.repair.gone_folders_settled", disk_id=disk.id, folders=found)
    return found


# ---------------------------------------------------------------------------
# repair_content_drift
# ---------------------------------------------------------------------------


def repair_content_drift(conn: sqlite3.Connection, file_id: int) -> None:
    """Refresh the content-derived columns of a drifted ``media_file`` row.

    A drifted row's columns *derived from the file content* stay
    stale: ``oshash`` (rename detection + release linking), ``xxh3_full``,
    and the Stage-B enrichment (``media_stream`` rows keyed off ``enriched_at``).
    The enrich pass only recomputes ``oshash`` when it is NULL, so without this
    handler a drifted video file keeps its OLD content identity forever.

    Steps:

    1. Re-stat the live file and recompute ``xxh3_partial`` (the file may have
       changed again since the scan that enqueued the row).
    2. Recompute ``oshash`` — only when the stored row has one (non-video
       sidecars keep ``oshash IS NULL``).
    3. Reset ``xxh3_full`` to NULL (unknown after a content change) and
       ``enriched_at`` to NULL so the next enrich pass replaces the
       ``media_stream`` rows and re-checks NFO/artwork state.
    4. When the oshash actually changed, refresh ``disk.merkle_root`` so the
       stored root stays coherent with the live fingerprint set (same
       contract as :func:`soft_delete_subtree`).

    Rows whose ``media_file`` row is gone or tombstoned, or whose file its folder lists
    without, complete as graceful no-ops: disappearance is owned by the scan's
    miss-strikes path. A live file that cannot be read (stat or hash raises otherwise,
    or a ghost entry) is not done: :class:`RepairDeferred` leaves the row pending for
    the next drain.

    Args:
        conn: Open SQLite connection.  The caller (drain loop) commits.
        file_id: PK of the ``media_file`` row to refresh.

    Raises:
        RepairDeferred: The live file could not be read.
    """
    # Lazy imports keep the (drift ↔ repair) edge acyclic — drift.py imports
    # this module at module level.
    from personalscraper.indexer import fingerprint as _fp  # noqa: PLC0415
    from personalscraper.indexer.drift import clamp_mtime_ns  # noqa: PLC0415

    conn.row_factory = sqlite3.Row
    row = conn.execute(
        """
        SELECT mf.filename, mf.oshash, mf.deleted_at,
               p.rel_path, p.disk_id, d.mount_path
          FROM media_file mf
          JOIN path p ON p.id = mf.path_id
          JOIN disk d ON d.id = p.disk_id
         WHERE mf.id = ?
        """,
        (file_id,),
    ).fetchone()
    conn.row_factory = None

    if row is None:
        log.warning("indexer.repair.content_drift_row_missing", file_id=file_id)
        return
    if row["deleted_at"] is not None:
        log.info("indexer.repair.content_drift_tombstoned_skip", file_id=file_id)
        return

    full_path = Path(row["mount_path"]) / row["rel_path"] / row["filename"]
    stored_oshash: str | None = row["oshash"]
    try:
        stat = os.stat(full_path)
        new_xxh3: str = _fp.xxh3_partial(full_path)
        new_oshash: str | None = _fp.oshash(full_path) if stored_oshash is not None else None
    except OSError as exc:
        if isinstance(exc, FileNotFoundError) and listed_absent(full_path, Path(row["mount_path"])):
            # Gone, as its folder lists: disappearance is owned by the scan's miss-strikes
            # path, and there is nothing left to refresh.
            log.info("indexer.repair.content_drift_file_gone", file_id=file_id, path=str(full_path))
            return
        # Could not read is not done: the scan already rewrote size and mtime, so no later
        # scan sees this drift again and the streams stay those of the replaced file. The
        # row stays pending and the next drain reads the file again (X-8). A « no such
        # file » for an entry its folder still lists (a ghost) is the same: unknown.
        log.warning(
            "indexer.repair.content_drift_file_unreadable",
            file_id=file_id,
            path=str(full_path),
            error=str(exc),
            error_type=type(exc).__name__,
        )
        raise RepairDeferred(f"media_file {file_id} could not be read: {exc}") from exc

    clamped_mtime_ns = clamp_mtime_ns(stat.st_mtime_ns, time.time_ns())
    conn.execute(
        """
        UPDATE media_file
           SET size_bytes = ?, mtime_ns = ?, ctime_ns = ?,
               oshash = ?, xxh3_partial = ?, xxh3_full = NULL,
               enriched_at = NULL
         WHERE id = ?
        """,
        (stat.st_size, clamped_mtime_ns, stat.st_ctime_ns, new_oshash, new_xxh3, file_id),
    )

    oshash_changed = stored_oshash is not None and new_oshash != stored_oshash
    if oshash_changed:
        _refresh_disk_merkle(conn, int(row["disk_id"]))

    log.info(
        "indexer.repair.content_drift_repaired",
        file_id=file_id,
        oshash_refreshed=oshash_changed,
        size_bytes=stat.st_size,
    )


# ---------------------------------------------------------------------------
# repair_processor
# ---------------------------------------------------------------------------


def _prune_still_due(conn: sqlite3.Connection, path_id: int) -> bool:
    """Re-read, at drain time, whether the directory of *path_id* is still gone.

    A row may have waited in the queue since its disk dropped, and the disk may be back.
    So the prune is asked again here, on the same evidence ``detect_path_missing``
    demands: the disk mounted and verified, and the directory positively absent from its
    parent's listing.

    Args:
        conn: Open SQLite connection.
        path_id: PK of the ``path`` row to prune.

    Returns:
        ``True`` when the directory is still gone; ``False`` when it is back (or the
        ``path`` row is already gone), so there is nothing to prune.

    Raises:
        RepairDeferred: The disk is not mounted or not verified, or the directory
            cannot be read as gone nor as present (an unreadable parent, a ghost entry).
    """
    from personalscraper.indexer.reconcile import verified_disk  # noqa: PLC0415

    row = conn.execute("SELECT disk_id, rel_path FROM path WHERE id = ?", (path_id,)).fetchone()
    if row is None:
        return False
    disk = verified_disk(conn, int(row[0]))
    if disk is None or disk.mount_path is None:
        raise RepairDeferred(f"path {path_id}: disk {row[0]} is not mounted and verified")
    mount = Path(disk.mount_path)
    folder = mount / str(row[1])
    if listed_absent(folder, mount):
        return True
    if os.path.lexists(folder):
        log.info("indexer.repair.path_present_again", path_id=path_id, rel_path=str(row[1]))
        return False
    raise RepairDeferred(f"path {path_id}: cannot tell whether {row[1]!r} is gone")


def repair_processor(conn: sqlite3.Connection, row: RepairQueueRow) -> None:
    """Default repair processor dispatched by ``library-repair``.

    Dispatches on ``scope`` and the ``action`` key inside ``payload_json``
    (falling back to ``reason`` for detector rows enqueued without a payload).
    The treated kinds are :func:`has_treatment`'s:

    - ``scope='path'`` + ``action='soft_delete_subtree'``:
      prune the index rows under the path identified by ``scope_id``, once the
      directory is read gone again at drain time (:func:`_prune_still_due`).
      Enqueued by ``library-reconcile --enqueue-repairs`` when
      ``detect_path_missing`` detects a missing directory (BD-D).
    - ``scope='file'`` + ``reason='content_drift'``:
      refresh the content-derived columns (oshash, xxh3_partial, enrichment)
      of the file identified by ``scope_id``.  Enqueued by the incremental
      scan and by ``verify``.

    Any other kind raises :class:`RepairUntreated`: the drain marks it ``failed``.
    It was marked ``done`` with no work before (X-7), and ``library-repair``
    printed it as succeeded.

    Args:
        conn: Open SQLite connection.  The drain loop has already set
            ``attempted_at`` and incremented ``attempts`` before calling this
            function; the caller commits on success.
        row: The ``RepairQueueRow`` being processed.

    Raises:
        ValueError: When ``scope_id`` is ``None`` for a scope that requires it
            (e.g. ``'path'``), since there is no meaningful repair without a
            target ID.
        RepairDeferred: What the repair must read cannot be read now.
        RepairUntreated: No handler treats this kind of row.
    """
    payload: dict[str, Any] = json.loads(row.payload_json or "{}")
    if not has_treatment(row.scope, row.reason, payload):
        raise RepairUntreated(
            f"repair_queue row {row.id}: no treatment for scope={row.scope!r} "
            f"action={payload.get('action')!r} reason={row.reason!r}"
        )
    if row.scope_id is None:
        raise ValueError(f"repair_queue row {row.id}: scope={row.scope!r} requires a non-NULL scope_id")

    if row.scope == "path":
        if _prune_still_due(conn, row.scope_id):
            soft_delete_subtree(conn, row.scope_id)
        return

    repair_content_drift(conn, row.scope_id)

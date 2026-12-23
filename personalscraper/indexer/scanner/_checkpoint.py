"""Checkpoint and crash-resume helpers for the scanner (sub-phase 3.4).

Provides:
- :func:`_checkpoint_scan_run` — persist current walk position.
- :func:`_check_crash_resume` — detect a previous crashed scan.
- :func:`_maybe_checkpoint` — conditionally write a checkpoint and test budget.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

from personalscraper.indexer.scanner._types import IndexerScanActiveError
from personalscraper.logger import get_logger

log = get_logger("indexer.scan")


def _checkpoint_scan_run(conn: sqlite3.Connection, scan_run_id: int, last_path_str: str) -> None:
    """Persist the current walk position so a crashed scan can resume.

    Writes ``last_path`` on the ``scan_run`` row and immediately commits so
    the update survives a hard kill.  Called every ``checkpoint_every_n_files``
    files during the walk.

    Args:
        conn: Open SQLite connection.
        scan_run_id: PK of the active ``scan_run`` row.
        last_path_str: Opaque path string of the form ``"<disk_label>/<rel>/<filename>"``
            that identifies the last successfully processed file.
    """
    conn.execute(
        "UPDATE scan_run SET last_path = ? WHERE id = ?",
        (last_path_str, scan_run_id),
    )
    conn.commit()


def _check_crash_resume(conn: sqlite3.Connection, db_path: Path, own_scan_run_id: int | None = None) -> str | None:
    """Detect a previous crashed scan and return its resume position.

    Queries ``scan_run`` for the newest row with ``status='running'`` other than
    *own_scan_run_id*. If found, checks whether the locking process is still alive by
    reading the PID from the companion lock file (``<db_path>.lock.json``).

    It is called after this run inserted its own ``running`` row: without excluding
    that row the query read it, own PID, and the resume path was unreachable (J-13).
    A predecessor found is marked ``aborted`` once its position is taken, so the next
    run does not resume from it again. Its position is taken only by a run of the same
    mode and the same disk filter as its own; any other run closes it ``aborted`` too and
    resumes from nothing (``None``).

    A walk resumed from that position skips the files before it; the caller leaves
    such a disk out of the completed set, so nothing after the walk reads the skipped
    files as gone (:func:`~personalscraper.indexer.scanner._scan_orchestrator._scan_one_disk`).

    Args:
        conn: Open SQLite connection.
        db_path: Filesystem path of the SQLite database file.  Used to derive
            the lock-file path as ``<db_path.parent>/<db_path.name>.lock.json``.
        own_scan_run_id: PK of this run's own ``scan_run`` row, never read as a
            predecessor. ``None`` reads every running row.

    Returns:
        The ``last_path`` value from the stale scan_run row (may be ``None``
        if the previous scan crashed before any checkpoint was written), or
        ``None`` if no stale run is found or it walked another mode or disk set.

    Raises:
        IndexerScanActiveError: When the process that holds the lock is still
            alive, indicating a genuinely concurrent scan.
    """
    row = conn.execute(
        "SELECT id, started_at, last_path, mode, disk_filter FROM scan_run WHERE status='running' AND id IS NOT ?"
        " ORDER BY started_at DESC, id DESC LIMIT 1",
        (own_scan_run_id,),
    ).fetchone()
    if row is None:
        return None

    # The position is a label-prefixed path of the crashed run's own walk: another mode
    # or another disk set skips, below it, files that walk never read (a post-dispatch
    # incremental of one disk skipped its freshly dispatched files behind a full walk's
    # position). Only the same mode over the same disks resumes; any other run still
    # closes the predecessor, and starts from nothing.
    own = (
        conn.execute("SELECT mode, disk_filter FROM scan_run WHERE id = ?", (own_scan_run_id,)).fetchone()
        if own_scan_run_id is not None
        else None
    )
    same_walk = own is None or (own[0], own[1]) == (row[3], row[4])
    last_path: str | None = row[2] if same_walk else None
    if not same_walk:
        log.info(
            "indexer.scan.resume_refused_other_walk",
            crashed_scan_run_id=row[0],
            crashed_mode=row[3],
            crashed_disk_filter=row[4],
            mode=own[0] if own is not None else None,
            disk_filter=own[1] if own is not None else None,
        )

    # Derive lock-file path alongside the database.
    lock_path = db_path.parent / (db_path.name + ".lock.json")
    if not lock_path.exists():
        # Lock file missing — process probably died without cleanup; resume best-effort.
        log.info("indexer.scan.resumed", reason="lock_file_missing", last_path=last_path)
        return _take_position(conn, row[0], last_path)

    try:
        with lock_path.open() as fh:
            lock_data = json.load(fh)
        pid: int = int(lock_data["pid"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        # Invalid or unreadable lock file — treat as dead process, resume best-effort.
        log.info("indexer.scan.resumed", reason="lock_file_invalid", last_path=last_path)
        return _take_position(conn, row[0], last_path)

    if pid == os.getpid():
        # This process holds the writer lock, so the predecessor row is not a live
        # scan: it crashed without closing its row.
        log.info("indexer.scan.resumed", reason="lock_held_by_this_run", last_path=last_path)
        return _take_position(conn, row[0], last_path)

    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OSError):
        # Signal 0 raised — process is dead; safe to resume.
        log.info("indexer.scan.resumed", reason="process_dead", pid=pid, last_path=last_path)
        return _take_position(conn, row[0], last_path)

    # Process is alive — genuine concurrent scan; refuse to proceed.
    raise IndexerScanActiveError(pid)


def _take_position(conn: sqlite3.Connection, scan_run_id: int, last_path: str | None) -> str | None:
    """Close the crashed predecessor *scan_run_id* as ``aborted`` and return its *last_path*.

    Args:
        conn: Open SQLite connection.
        scan_run_id: PK of the crashed run's row.
        last_path: Its last checkpointed position.

    Returns:
        *last_path*, unchanged.
    """
    conn.execute(
        "UPDATE scan_run SET status = 'aborted', finished_at = ? WHERE id = ? AND status = 'running'",
        (int(time.time()), scan_run_id),
    )
    # No commit here: the write joins the run's transaction (a dry run's savepoint
    # rolls it back with the rest), and the run's own commits carry it.
    return last_path


def _maybe_checkpoint(
    conn: sqlite3.Connection,
    scan_run_id: int,
    current_path: str,
    files_since_checkpoint: int,
    checkpoint_every: int,
    started_at_monotonic: float,
    budget_seconds: float | None,
) -> tuple[int, bool]:
    """Conditionally write a checkpoint and test whether the budget is exhausted.

    Called after every file processed during the walk.  When
    ``files_since_checkpoint`` reaches ``checkpoint_every`` the walk position is
    persisted via :func:`_checkpoint_scan_run`.  If ``budget_seconds`` is set and
    elapsed time exceeds it, the budget-exhausted flag is returned so the caller
    can stop the walk early.

    Args:
        conn: Open SQLite connection.
        scan_run_id: PK of the active ``scan_run`` row.
        current_path: Opaque path string identifying the file just processed.
        files_since_checkpoint: Number of files processed since the last checkpoint.
        checkpoint_every: How many files to process between checkpoints.
        started_at_monotonic: :func:`time.monotonic` timestamp captured at scan start.
        budget_seconds: Maximum wall-clock seconds allowed for the scan; ``None``
            means unlimited.

    .. warning::
       This commits MID-DISK, and the counter it is driven by is scan-wide
       rather than per-disk, so a checkpoint can fall anywhere inside a disk's
       transaction. What is committed there survives the per-disk rollback that
       DESIGN §15.5 performs when a disk raises ``EIO`` mid-walk — the ``path``
       rows written so far, and the ``last_path`` this writes, both outlive it.
       So a resumed scan can skip files belonging to a disk whose walk was
       rolled back. Draining full mode's ``insert_buffer`` here would have made
       the committed position honest but would also have made the ``media_file``
       rows survive that rollback, which
       ``test_indexer_unplug_during_scan.py`` refuses — the two guarantees are
       in tension and choosing between them is not a scanner-local decision.

    Returns:
        A ``(new_counter, budget_exhausted)`` tuple.  ``new_counter`` resets to
        ``0`` when a checkpoint was written, otherwise increments by one.
        ``budget_exhausted`` is ``True`` only when the budget is set and exceeded.
    """
    if files_since_checkpoint >= checkpoint_every:
        _checkpoint_scan_run(conn, scan_run_id, current_path)
        if budget_seconds is not None and time.monotonic() - started_at_monotonic >= budget_seconds:
            return 0, True
        return 0, False
    return files_since_checkpoint, False

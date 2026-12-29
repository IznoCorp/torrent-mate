"""Drift detection and reconciliation engine for the media indexer.

Implements the per-file reconciliation loop described in DESIGN §8.1.

Functions:

- :func:`detect_rename` — search for an OSHash match on a new path that
  corresponds to a disappeared old path.
- :func:`enqueue_repair` — insert a row into ``repair_queue`` via
  :func:`personalscraper.indexer.repair.enqueue_repair`.
- :func:`mark_missed_files` — increment ``miss_strikes`` for every file on a
  disk that was not visited in the current scan generation.
- :func:`clamp_mtime_ns` — sanitise raw mtime values from the filesystem
  (future or pre-1970) before storing or comparing them.
- :func:`apply_soft_deletes` — promote files that exceeded the strike threshold
  to soft-deleted state by setting ``deleted_at`` and inserting a tombstone.
- :func:`retire_dispatch_marks` — take out at once the rows an earlier scan
  wrote for what a dispatch keeps on a disk while it copies.
- :func:`should_apply_drift_for_disk` — guard: returns ``False`` for any mount
  state that should freeze drift processing.
- :func:`purge_old_tombstones` — delete ``deleted_item`` rows older than a
  configurable retention window.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from personalscraper.conf.sandbox_guard import ROOT_MARKERS
from personalscraper.core.dispatch_marks import DISPATCH_PREFIXES, KEPT_DIR, MERGE_BACKUP_NAME, inside_dispatch_mark
from personalscraper.core.listed_absent import absence, listed_absent
from personalscraper.indexer import repair as _repair_mod
from personalscraper.indexer.merkle import DiskMountStatus
from personalscraper.indexer.release_linker import relink_after_rename
from personalscraper.indexer.repos import log_repo
from personalscraper.indexer.schema import DeletedItemRow, DiskRow
from personalscraper.logger import get_logger

log = get_logger("indexer.drift")

# ---------------------------------------------------------------------------
# Public type aliases
# ---------------------------------------------------------------------------

RenameOutcome = Literal["rename_applied", "oshash_collision", "no_match"]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Clamp mtime values older than this many nanoseconds before Unix epoch to 0.
_PRE_EPOCH_CLAMP: int = 0

#: Default maximum age for mtimes: 50 years in nanoseconds.
_DEFAULT_MAX_AGE_NS: int = 50 * 365 * 24 * 3600 * 1_000_000_000


# ---------------------------------------------------------------------------
# clamp_mtime_ns
# ---------------------------------------------------------------------------


def clamp_mtime_ns(mtime_ns: int, now_ns: int, max_age_ns: int = _DEFAULT_MAX_AGE_NS) -> int:
    """Clamp a raw filesystem mtime to a valid range.

    Clamps values that are:

    - In the future relative to *now_ns* — clamped down to *now_ns*.
    - Negative (pre-1970) or unreasonably old (older than *max_age_ns* before
      the Unix epoch represented as a positive age) — clamped to 0.

    Any value outside ``[0, now_ns]`` is invalid and triggers
    ``indexer.fs.invalid_mtime`` at WARNING level.

    Args:
        mtime_ns: Raw ``st_mtime_ns`` from the filesystem.
        now_ns: Current time in nanoseconds (typically ``time.time_ns()`` captured
            at scan start).
        max_age_ns: Unused — kept for API stability.  All pre-epoch values
            (``mtime_ns < 0``) are clamped to 0 regardless of magnitude.

    Returns:
        A sanitised mtime value in the range ``[0, now_ns]``.
    """
    if mtime_ns > now_ns:
        log.warning("indexer.fs.invalid_mtime", raw_mtime_ns=mtime_ns, now_ns=now_ns, action="clamped_to_now")
        return now_ns

    if mtime_ns < 0:
        log.warning(
            "indexer.fs.invalid_mtime",
            raw_mtime_ns=mtime_ns,
            now_ns=now_ns,
            action="clamped_to_epoch",
        )
        return _PRE_EPOCH_CLAMP

    return mtime_ns


# ---------------------------------------------------------------------------
# enqueue_repair
# ---------------------------------------------------------------------------


def enqueue_repair(conn: sqlite3.Connection, file_id: int, reason: str) -> bool:
    """Insert a repair queue entry for the given file.

    Delegates to :func:`~personalscraper.indexer.repair.enqueue_repair` with
    ``scope='file'``, keeping backward compatibility for all existing callers. Its
    gate keeps out a kind no handler treats (``oshash_collision``): the scan counts
    those findings in its summary instead.

    Args:
        conn: Open SQLite connection.
        file_id: PK of the ``media_file`` row requiring repair.
        reason: Human-readable reason string, e.g. ``'content_drift'`` or
            ``'oshash_collision'``.

    Returns:
        ``True`` when a row is pending for the file, ``False`` when the gate kept the
        kind out.
    """
    if _repair_mod.enqueue_repair(conn, scope="file", scope_id=file_id, reason=reason, payload=None) is None:
        return False
    log.debug("indexer.drift.repair_enqueued", file_id=file_id, reason=reason)
    return True


# ---------------------------------------------------------------------------
# detect_rename
# ---------------------------------------------------------------------------


def detect_rename(
    conn: sqlite3.Connection,
    disk_id: int,
    current_path_id: int,
    filename: str,
    current_oshash: str,
) -> RenameOutcome:
    """Attempt to match a new file location to an existing index row via OSHash.

    Algorithm (DESIGN §8.1 + §17.1):

    a. Search for any ``media_file`` row on the same disk with matching
       ``oshash`` that is NOT at the current ``(path_id, filename)`` location.
    b. If no match found, return ``"no_match"``.
    c. If exactly one match: check whether the old path exists on disk.
       - Old path listed absent AND ``(oshash, size_bytes)`` match → apply rename
         (update ``path_id`` and ``filename``, reset ``miss_strikes=0``).
         Return ``"rename_applied"``.
       - Old path still exists, or cannot be read as gone (its folder does not
         list, a ghost entry) → collision (two files, same hash, both present).
         Return ``"oshash_collision"``.
    d. If multiple matches → cannot determine which is the source.  Return
       ``"oshash_collision"``.

    A collision is offered to the repair queue, whose gate keeps it out: no handler
    treats ``oshash_collision``. The scan counts the outcome in its summary instead.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the ``disk`` row being scanned.
        current_path_id: ``path.id`` of the directory where the new file was
            found.
        filename: Bare filename (no directory component) of the new file.
        current_oshash: Pre-computed OSHash hex string for the new file.

    Returns:
        A :data:`RenameOutcome` literal.
    """
    if not current_oshash:
        # No OSHash available (non-video or symlink) — cannot detect renames.
        return "no_match"

    # Get size of the current file for the collision guard (size must also match).
    conn.row_factory = sqlite3.Row
    current_row = conn.execute(
        "SELECT mf.size_bytes, p.rel_path, d.mount_path "
        "  FROM media_file mf "
        "  JOIN path p ON p.id = mf.path_id "
        "  JOIN disk d ON d.id = p.disk_id "
        " WHERE mf.path_id = ? AND mf.filename = ?",
        (current_path_id, filename),
    ).fetchone()
    conn.row_factory = None

    current_size: int | None = None
    if current_row is not None:
        current_size = current_row["size_bytes"]

    # Find candidates: same oshash on this disk, different location.
    conn.row_factory = sqlite3.Row
    candidates = conn.execute(
        """
        SELECT mf.id, mf.size_bytes, mf.path_id, mf.filename, mf.miss_strikes,
               p.rel_path, d.mount_path
          FROM media_file mf
          JOIN path p ON p.id = mf.path_id
          JOIN disk d ON d.id = p.disk_id
         WHERE mf.oshash = ?
           AND p.disk_id = ?
           AND NOT (mf.path_id = ? AND mf.filename = ?)
           AND mf.deleted_at IS NULL
        """,
        (current_oshash, disk_id, current_path_id, filename),
    ).fetchall()
    conn.row_factory = None

    if not candidates:
        return "no_match"

    if len(candidates) > 1:
        # Multiple candidates — ambiguous; enqueue collision for all.
        for cand in candidates:
            enqueue_repair(conn, cand["id"], "oshash_collision")
        log.warning(
            "indexer.drift.oshash_collision_multi",
            oshash=current_oshash,
            count=len(candidates),
        )
        return "oshash_collision"

    # Exactly one candidate.
    cand = candidates[0]
    old_full_path = Path(cand["mount_path"]) / cand["rel_path"] / cand["filename"]

    # Size guard (DESIGN §17.1): oshash + size must match.
    if current_size is not None and cand["size_bytes"] != current_size:
        enqueue_repair(conn, cand["id"], "oshash_collision")
        log.warning(
            "indexer.drift.oshash_collision_size_mismatch",
            candidate_id=cand["id"],
            cand_size=cand["size_bytes"],
            current_size=current_size,
        )
        return "oshash_collision"

    # The old file is gone only when its folder lists without it. ``os.path.exists``
    # answered False on ANY error (a refused stat, an unreadable folder, a ghost entry),
    # and the row of a file still there was re-pointed onto a copy (R-9). A file present,
    # or one that cannot be read as gone, is the collision branch: both rows stay.
    if not listed_absent(old_full_path, Path(cand["mount_path"])):
        enqueue_repair(conn, cand["id"], "oshash_collision")
        log.warning(
            "indexer.drift.oshash_collision_both_present",
            candidate_id=cand["id"],
            old_path=str(old_full_path),
        )
        return "oshash_collision"

    # Old path is gone — treat as rename.
    conn.execute(
        "UPDATE media_file SET path_id = ?, filename = ?, miss_strikes = 0 WHERE id = ?",
        (current_path_id, filename, cand["id"]),
    )
    log.info(
        "indexer.drift.rename_applied",
        file_id=cand["id"],
        old_path=str(old_full_path),
        new_path_id=current_path_id,
        new_filename=filename,
    )
    _relink_renamed_file(conn, cand["id"], current_path_id, filename)
    return "rename_applied"


def _relink_renamed_file(conn: sqlite3.Connection, file_id: int, path_id: int, filename: str) -> None:
    """Re-resolve the release of a file a rename just moved, when the new path names another identity.

    ``media_file.release_id`` survives a rename untouched, so a file moved to another
    season or episode would stay on the release of its old path: the release linker only
    handles ``release_id IS NULL``. See
    :func:`personalscraper.indexer.release_linker.relink_after_rename`. The relink runs in
    a savepoint. A failure never aborts the scan (the rename itself is already applied): the
    relink is rolled back, and the file is left unlinked (``release_id`` and ``enriched_at``
    cleared) so the enrich pass's linker retries it, rather than keeping the release of its
    old path for good.

    Args:
        conn: Open SQLite connection.
        file_id: PK of the renamed ``media_file`` row.
        path_id: ``path.id`` of the file's new directory.
        filename: The file's new bare filename.
    """
    row = conn.execute(
        "SELECT d.mount_path, p.rel_path FROM path p JOIN disk d ON d.id = p.disk_id WHERE p.id = ?",
        (path_id,),
    ).fetchone()
    if row is None or row[0] is None:
        return
    conn.execute("SAVEPOINT relink_after_rename")
    try:
        relink_after_rename(conn, file_id, str(Path(row[0]) / row[1] / filename))
        conn.execute("RELEASE SAVEPOINT relink_after_rename")
    except sqlite3.Error as exc:
        log.warning(
            "indexer.drift.relink_after_rename_failed",
            file_id=file_id,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        conn.execute("ROLLBACK TO SAVEPOINT relink_after_rename")
        conn.execute("RELEASE SAVEPOINT relink_after_rename")
        conn.execute("UPDATE media_file SET release_id = NULL, enriched_at = NULL WHERE id = ?", (file_id,))


# ---------------------------------------------------------------------------
# mark_missed_files
# ---------------------------------------------------------------------------


def mark_missed_files(conn: sqlite3.Connection, disk_id: int, current_generation: int) -> int:
    """Increment ``miss_strikes`` for every file on a disk not seen in the current scan.

    Targets rows where ``scan_generation < current_generation`` AND
    ``deleted_at IS NULL``.  The disk must be mounted (the caller is responsible
    for checking mount status before calling this function).

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the ``disk`` row whose files should be checked.
        current_generation: The ``scan_generation`` value assigned to files
            visited in the current scan pass.

    Returns:
        Number of rows whose ``miss_strikes`` was incremented.
    """
    cursor = conn.execute(
        """
        UPDATE media_file
           SET miss_strikes = miss_strikes + 1
         WHERE path_id IN (
               SELECT id FROM path WHERE disk_id = ?
           )
           AND scan_generation < ?
           AND deleted_at IS NULL
        """,
        (disk_id, current_generation),
    )
    count: int = cursor.rowcount
    if count > 0:
        log.info("indexer.drift.miss_strikes_incremented", disk_id=disk_id, count=count, generation=current_generation)
    return count


def _soft_delete_file_row(conn: sqlite3.Connection, row: sqlite3.Row, now_seconds: int, reason: str) -> None:
    """Soft-delete one ``media_file`` row and write its ``deleted_item`` tombstone.

    Args:
        conn: Open SQLite connection.
        row: A row carrying ``id, path_id, filename, oshash, size_bytes, mtime_ns, miss_strikes``.
        now_seconds: Epoch seconds stamped on ``deleted_at`` and the tombstone.
        reason: Why the file is retired (``'n_strikes'`` from the scanner, ``'refresh_path'`` from a targeted
            refresh of a deleted folder, ``'dispatch_replaced'`` for a file a filing took the place of).
    """
    file_id: int = row["id"]

    # Per-row atomic transaction: the deleted_at SET and the
    # tombstone INSERT must commit together or not at all so a
    # crash mid-loop cannot leave a row marked deleted without a
    # tombstone (audit gap) or vice versa.
    conn.execute("SAVEPOINT soft_delete_row")
    try:
        # Mark the live row as soft-deleted.
        conn.execute(
            "UPDATE media_file SET deleted_at = ? WHERE id = ?",
            (now_seconds, file_id),
        )

        # Build a JSON snapshot of the key fields for the tombstone.
        # ``miss_strikes`` belongs in the snapshot because it is the only
        # record of WHY this row was retired, and the row that carried it is
        # about to stop saying so: a later walk that sees the file again
        # resets the counter to 0 on sight. Diagnosing the 2026-06-30
        # mass-tombstone meant reading strike counts off live rows; had a
        # scan reached them first, the evidence would have been gone.
        snapshot_payload = json.dumps(
            {
                "id": file_id,
                "path_id": row["path_id"],
                "filename": row["filename"],
                "oshash": row["oshash"],
                "size_bytes": row["size_bytes"],
                "mtime_ns": row["mtime_ns"],
                "miss_strikes": row["miss_strikes"],
            }
        )

        tombstone = DeletedItemRow(
            id=0,  # ignored on insert
            kind="file",
            original_id=file_id,
            deleted_at=now_seconds,
            reason=reason,
            payload_json=snapshot_payload,
        )
        log_repo.insert_deleted_item(conn, tombstone)
    except sqlite3.Error:
        conn.execute("ROLLBACK TO soft_delete_row")
        conn.execute("RELEASE soft_delete_row")
        raise
    conn.execute("RELEASE soft_delete_row")

    log.info(
        "indexer.drift.soft_delete",
        file_id=file_id,
        filename=row["filename"],
        reason=reason,
    )


def soft_delete_live_files_under(
    conn: sqlite3.Connection,
    disk_id: int,
    rel_path_variants: set[str],
    *,
    reason: str,
    unseen_before: int | None = None,
    gone_from: Path | None = None,
    unknown: list[Path] | None = None,
) -> int:
    """Soft-delete every live file of a disk subtree, whatever the scanner's strike count.

    Used when the operator names a folder that is gone from the disk, or a folder that
    was just re-walked in full: the answer is known, so no strikes are waited for. The
    subtree is every ``path`` row equal to or below one of *rel_path_variants* (the
    spellings the rows may be stored under).

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk owning the subtree.
        rel_path_variants: Spellings of the subtree root, relative to the disk mount.
        reason: Tombstone reason.
        unseen_before: When given, only the files whose ``scan_generation`` is below it —
            the ones a walk of generation ``unseen_before`` did not see — are retired.
        gone_from: The disk's mount point. When given, only the files read gone are retired
            (:func:`~personalscraper.core.listed_absent.listed_absent`: their folder lists and
            lacks them): a file still there, a ghost its folder still lists, or one whose folder
            cannot be listed (unknown) stays live.
        unknown: When given with *gone_from*, receives every file no listing could answer for.

    Returns:
        Number of ``media_file`` rows soft-deleted.
    """
    now_seconds = int(time.time())
    clauses = " OR ".join("(p.rel_path = ? OR substr(p.rel_path, 1, ?) = ?)" for _ in rel_path_variants)
    params: list[object] = [disk_id]
    for variant in sorted(rel_path_variants):
        params.extend([variant, len(variant) + 1, variant + "/"])
    unseen_clause = ""
    if unseen_before is not None:
        unseen_clause = " AND mf.scan_generation < ?"
        params.append(unseen_before)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            f"""
            SELECT mf.id, mf.path_id, mf.filename, mf.oshash, mf.size_bytes, mf.mtime_ns, mf.miss_strikes,
                   p.rel_path
              FROM media_file mf
              JOIN path p ON p.id = mf.path_id
             WHERE p.disk_id = ? AND mf.deleted_at IS NULL AND ({clauses}){unseen_clause}
            """,  # noqa: S608 — only placeholders are interpolated
            params,
        ).fetchall()
    finally:
        conn.row_factory = None
    if gone_from is not None:
        answers = [(row, gone_from / row["rel_path"] / row["filename"]) for row in rows]
        read = [(row, path, absence(path, gone_from)) for row, path in answers]
        if unknown is not None:
            unknown.extend(path for _row, path, gone in read if gone is None)
        rows = [row for row, _path, gone in read if gone is True]
    for row in rows:
        _soft_delete_file_row(conn, row, now_seconds, reason)
    return len(rows)


# ---------------------------------------------------------------------------
# retire_dispatch_marks
# ---------------------------------------------------------------------------


def retire_dispatch_marks(conn: sqlite3.Connection, disk_ids: Sequence[int]) -> int:
    """Take out of the index the files a scan indexed inside what a dispatch keeps on a disk while it copies.

    A scan running beside a copy indexed the stage, its record or a merge's backup
    (:mod:`personalscraper.core.dispatch_marks`), and the row then outlived the copy: looked for, not found, still
    counted as owned until enough full scans missed it. No walk visits those names now, and none is ever a
    medium's: nothing is waited for, and nothing is kept of the row. Soft-deleted, it stood in System as a lost
    file for ever, so a row an earlier version soft-deleted goes too, with its streams and with the release no other
    file is of. The marker that declares a disk root a sandbox's own
    (``conf/sandbox_guard.py``) leaves with them: indexed, it was counted among the library's files and listed
    as one no medium owns. Only index rows change; no file on a disk is read nor touched.

    Args:
        conn: Open SQLite connection.
        disk_ids: PKs of the ``disk`` rows whose files are read.

    Returns:
        Number of rows taken out.
    """
    markers = frozenset(ROOT_MARKERS.values())
    names = (*DISPATCH_PREFIXES, MERGE_BACKUP_NAME, KEPT_DIR, *sorted(markers))
    # The candidates by SQL, wide; the names decide below, path by path.
    wide = " OR ".join("instr(p.rel_path, ?) OR instr(mf.filename, ?)" for _ in names)
    params = [name for name in names for _ in range(2)]
    retired = 0
    for disk_id in disk_ids:
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                f"""
                SELECT mf.id, mf.release_id, mf.filename, p.rel_path
                  FROM media_file mf
                  JOIN path p ON p.id = mf.path_id
                 WHERE p.disk_id = ? AND ({wide})
                """,  # noqa: S608 — only placeholders are interpolated
                (disk_id, *params),
            ).fetchall()
        finally:
            conn.row_factory = None
        for row in rows:
            if row["filename"] in markers or inside_dispatch_mark(f"{row['rel_path']}/{row['filename']}"):
                _forget_file_row(conn, row["id"], row["release_id"])
                retired += 1
    if retired:
        log.info("indexer.drift.dispatch_marks_retired", files=retired)
    return retired


def _forget_file_row(conn: sqlite3.Connection, file_id: int, release_id: int | None) -> None:
    """Delete the row of what is no medium, and its release when no other file is of it.

    Its streams go by their foreign key, asked here too for a connection that does not enforce it; the scan's
    events that named it stay, unnamed.

    Args:
        conn: Open SQLite connection.
        file_id: The row.
        release_id: The release it was linked to.
    """
    conn.execute("SAVEPOINT forget_file_row")
    try:
        conn.execute("DELETE FROM media_stream WHERE file_id = ?", (file_id,))
        conn.execute("UPDATE scan_event SET file_id = NULL WHERE file_id = ?", (file_id,))
        conn.execute("DELETE FROM media_file WHERE id = ?", (file_id,))
        conn.execute(
            "DELETE FROM media_release WHERE id = ? AND NOT EXISTS (SELECT 1 FROM media_file WHERE release_id = ?)",
            (release_id, release_id),
        )
    except sqlite3.Error:
        conn.execute("ROLLBACK TO forget_file_row")
        conn.execute("RELEASE forget_file_row")
        raise
    conn.execute("RELEASE forget_file_row")


# ---------------------------------------------------------------------------
# apply_soft_deletes
# ---------------------------------------------------------------------------


#: How many of the files not found are named; the count says them all.
_MISSES_NAMED = 20


def pending_misses(
    conn: sqlite3.Connection, disk_ids: Sequence[int], n_strikes_for_softdelete: int
) -> dict[str, object]:
    """The files looked for and not found, which the index still holds as owned.

    Args:
        conn: Open SQLite connection.
        disk_ids: PKs of the ``disk`` rows asked about.
        n_strikes_for_softdelete: How many misses in a row take a file out of the index.

    Returns:
        ``count``, and ``first``: the files closest to being taken out, each with its name and how
        many more passes without it do that.
    """
    if not disk_ids:
        return {"count": 0, "first": []}
    where = (
        "FROM media_file mf JOIN path p ON p.id = mf.path_id "
        f"WHERE mf.miss_strikes > 0 AND mf.deleted_at IS NULL AND p.disk_id IN ({','.join('?' * len(disk_ids))})"  # noqa: S608
    )
    (count,) = conn.execute(f"SELECT COUNT(*) {where}", tuple(disk_ids)).fetchone()  # noqa: S608
    rows = conn.execute(
        f"SELECT mf.filename, mf.miss_strikes {where} ORDER BY mf.miss_strikes DESC, mf.filename LIMIT ?",  # noqa: S608
        (*disk_ids, _MISSES_NAMED),
    ).fetchall()
    return {
        "count": count,
        "first": [{"title": row[0], "passes_left": max(1, n_strikes_for_softdelete - row[1])} for row in rows],
    }


def apply_soft_deletes(conn: sqlite3.Connection, disk_id: int, n_strikes_for_softdelete: int) -> int:
    """Promote files that exceeded the miss-strike threshold to soft-deleted state.

    For each ``media_file`` row on *disk_id* where ``miss_strikes >= n_strikes_for_softdelete``
    and ``deleted_at IS NULL``:

    a. Sets ``deleted_at`` to the current epoch-seconds timestamp.
    b. Inserts a tombstone row into ``deleted_item`` with ``kind='file'``,
       ``original_id=file.id``, ``reason='n_strikes'``, and a JSON snapshot of
       the file's key fields (id, path_id, filename, oshash, size_bytes, mtime_ns).

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the ``disk`` row whose files should be evaluated.
        n_strikes_for_softdelete: Minimum ``miss_strikes`` value required to
            trigger a soft-delete.

    Returns:
        Number of rows soft-deleted.
    """
    now_seconds = int(time.time())

    conn.row_factory = sqlite3.Row
    candidates = conn.execute(
        """
        SELECT mf.id, mf.path_id, mf.filename, mf.oshash, mf.size_bytes, mf.mtime_ns,
               mf.miss_strikes
          FROM media_file mf
          JOIN path p ON p.id = mf.path_id
         WHERE p.disk_id = ?
           AND mf.miss_strikes >= ?
           AND mf.deleted_at IS NULL
        """,
        (disk_id, n_strikes_for_softdelete),
    ).fetchall()
    conn.row_factory = None

    count = 0
    for row in candidates:
        _soft_delete_file_row(conn, row, now_seconds, "n_strikes")
        count += 1

    return count


# ---------------------------------------------------------------------------
# should_apply_drift_for_disk
# ---------------------------------------------------------------------------


def should_apply_drift_for_disk(disk: DiskRow, mount_status: DiskMountStatus) -> bool:
    """Determine whether drift processing should proceed for a given disk.

    Guards against modifying strike/delete state when a disk is unavailable or
    its identity cannot be confirmed, which would produce incorrect miss strikes.

    Mount-state decision table:

    - ``UNMOUNTED`` → ``False`` (freeze, log ``indexer.disk.skipped_unmounted``).
    - ``MOUNTED_WRONG_DISK`` → ``False`` (freeze, log ``indexer.disk.uuid_mismatch``).
    - ``MOUNTED_AND_VERIFIED`` → ``True`` (proceed with drift).
    - ``NO_SENTINEL`` → ``True`` (no sentinel yet, but disk appears mounted; allow drift).

    Args:
        disk: :class:`~personalscraper.indexer.schema.DiskRow` for the disk being evaluated.
        mount_status: :class:`~personalscraper.indexer.merkle.DiskMountStatus` from the
            most recent mount verification.

    Returns:
        ``True`` if drift processing should proceed, ``False`` if it should be frozen.
    """
    if mount_status is DiskMountStatus.UNMOUNTED:
        log.warning("indexer.disk.skipped_unmounted", disk_id=disk.id, label=disk.label)
        return False

    if mount_status is DiskMountStatus.MOUNTED_WRONG_DISK:
        log.warning("indexer.disk.uuid_mismatch", disk_id=disk.id, label=disk.label)
        return False

    # MOUNTED_AND_VERIFIED or NO_SENTINEL — proceed.
    return True


# ---------------------------------------------------------------------------
# purge_old_tombstones
# ---------------------------------------------------------------------------


def purge_old_tombstones(conn: sqlite3.Connection, retention_days: int) -> int:
    """Delete ``deleted_item`` tombstone rows older than *retention_days*.

    This is a basic stub; the full implementation lives in the library-repair
    phase.  Rows whose ``deleted_at`` epoch-seconds value is older than
    ``now - retention_days * 86400`` are permanently removed.

    Args:
        conn: Open SQLite connection.
        retention_days: Number of days after which a tombstone may be purged.

    Returns:
        Number of rows deleted from ``deleted_item``.
    """
    cutoff = int(time.time()) - retention_days * 86400
    cursor = conn.execute(
        "DELETE FROM deleted_item WHERE deleted_at < ?",
        (cutoff,),
    )
    count: int = cursor.rowcount
    if count > 0:
        log.info("indexer.drift.tombstones_purged", count=count, retention_days=retention_days)
    return count

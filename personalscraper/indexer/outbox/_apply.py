"""Per-op apply functions for outbox row handlers: move, nfo_write, artwork_write, trailer_download."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path, PurePosixPath
from typing import Any

from personalscraper.core.listed_absent import absence
from personalscraper.core.path_forms import fold_text
from personalscraper.core.sqlite import is_mounted
from personalscraper.indexer.drift import soft_delete_live_files_under
from personalscraper.indexer.outbox._disk import _ensure_path_id, _resolve_path_id
from personalscraper.indexer.outbox._types import OutboxPayloadError
from personalscraper.indexer.repos import log_repo
from personalscraper.indexer.schema import DeletedItemRow, ItemAttributeRow
from personalscraper.logger import get_logger

log = get_logger("indexer.outbox")

# ---------------------------------------------------------------------------
# Artwork kind whitelist (DESIGN §9.6 defensive depth)
# ---------------------------------------------------------------------------

#: Allowed values for ``payload["kind"]`` in ``artwork_write`` outbox rows.
#: Cross-checked against :class:`personalscraper.indexer.schema.ArtworkInventory` field names.
_ALLOWED_ARTWORK_KINDS: frozenset[str] = frozenset(
    {"poster", "fanart", "landscape", "banner", "clearlogo", "clearart", "discart", "characterart"}
)


# ---------------------------------------------------------------------------
# Per-op apply functions (DESIGN §9.3 idempotence contracts)
# ---------------------------------------------------------------------------


#: The tombstone reason of a file retired by the deletion event of its folder.
_FOLDER_DELETED_REASON = "folder_deleted"


class RemovalUnanswered(RuntimeError):
    """A folder's deletion event met files no listing could answer for: nothing is retired, the row fails.

    A failed row is retried by the drains of :data:`~personalscraper.indexer.outbox._drain.FAILED_RETRY_WINDOW_S`;
    marked ``done``, the files left unread would stay live for good.
    """


def _apply_removal(conn: sqlite3.Connection, disk_id: int, src_rel_path: str) -> None:
    """Retire the live files of a deleted folder that are gone from the disk, each tombstoned.

    Then the folder's ``path`` rows leave, with its subfolders' (:func:`_prune_gone_paths`, row 923):
    left behind, a stale row's spelling was kept to index a re-created folder of the same name.

    The folder is found under every spelling the index stores it in whose
    :func:`~personalscraper.core.path_forms.fold_text` is the event's (row 885): a row composed, an event
    decomposed, or the reverse. A stored spelling other than the event's whose parent still lists it, byte
    for byte, is another folder of a byte-exact disk, still there: it is left out.

    A file still on the disk (a removal stopped part-way) stays live. A file no listing answers for
    raises :class:`RemovalUnanswered`, so nothing is retired and the row fails, to be retried. Nothing is
    retired while the disk is not mounted, read live by the shared predicate
    (:func:`~personalscraper.core.sqlite.is_mounted`) as well as by the index's flag, which lags: a
    dropped disk leaves a plain folder of the system root under its mount path, where every file
    reads gone. The next scan reconciles it.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk holding the folder.
        src_rel_path: The folder deleted, relative to the disk's mount point.

    Raises:
        RemovalUnanswered: A file's folder could not be listed.
    """
    found = conn.execute("SELECT mount_path FROM disk WHERE id = ? AND is_mounted = 1", (disk_id,)).fetchone()
    if found is None or found[0] is None:
        log.info("indexer.outbox.removal.disk_unmounted", disk_id=disk_id, src_rel_path=src_rel_path)
        return
    if not is_mounted(found[0]):
        log.info("indexer.outbox.removal.mount_path_unmounted", disk_id=disk_id, src_rel_path=src_rel_path)
        return
    mount = Path(found[0])
    spellings = _stored_spellings(conn, disk_id, src_rel_path, mount)
    unknown: list[Path] = []
    retired = soft_delete_live_files_under(
        conn, disk_id, spellings, reason=_FOLDER_DELETED_REASON, gone_from=mount, unknown=unknown
    )
    if unknown:
        raise RemovalUnanswered(f"{len(unknown)} file(s) under {src_rel_path!r} could not be read; nothing retired")
    pruned = _prune_gone_paths(conn, disk_id, spellings, mount)
    log.info(
        "indexer.outbox.applied.removal",
        disk_id=disk_id,
        src_rel_path=src_rel_path,
        retired=retired,
        paths_pruned=pruned,
    )
    left = _live_files_under(conn, disk_id, spellings)
    if not retired and left:
        log.warning("indexer.outbox.removal.nothing_retired", disk_id=disk_id, src_rel_path=src_rel_path, left=left)


def _prune_gone_paths(conn: sqlite3.Connection, disk_id: int, spellings: set[str], mount: Path) -> int:
    """Delete the ``path`` rows of a deleted folder and its subfolders that hold no live file and are read gone.

    A row is a candidate only when it is one of *spellings* or below one: a parent or a sibling never is.
    It leaves only when no live file is stored at or below it AND a listing shows its folder absent
    (:func:`~personalscraper.core.listed_absent.absence` answering ``True``); a folder still listed, or one
    no listing answers for (``None``, or the read raising), keeps its row. Its files, all retired, are
    deleted with it, each keeping exactly one ``deleted_item`` tombstone (:func:`_tombstone_once`).

    The deletes are one unit under a savepoint: whatever fails (the foreign key refusing a path row that
    still holds a live file included) undoes every one of them and is logged, never raised, so the files
    the event retired stay retired and the event is not failed for a row that would not leave.

    Args:
        conn: Open SQLite connection, inside the drain's transaction.
        disk_id: PK of the disk holding the folder.
        spellings: The folder's stored spellings (:func:`_stored_spellings`).
        mount: The disk's mount point.

    Returns:
        How many ``path`` rows were deleted (0 when the step was undone).
    """
    clauses = " OR ".join("(rel_path = ? OR substr(rel_path, 1, ?) = ?)" for _ in spellings)
    params: list[object] = [disk_id]
    for spelling in sorted(spellings):
        params.extend([spelling, len(spelling) + 1, spelling + "/"])
    query = f"SELECT id, rel_path FROM path WHERE disk_id = ? AND ({clauses})"  # noqa: S608 — only placeholders
    rows = conn.execute(query, params).fetchall()
    doomed = [(int(path_id), str(rel)) for path_id, rel in rows if _gone_and_empty(conn, disk_id, str(rel), mount)]
    now = int(time.time())
    conn.execute("SAVEPOINT prune_gone_paths")
    try:
        for path_id, rel in doomed:
            _tombstone_once(conn, disk_id, path_id, rel, now)
            conn.execute("DELETE FROM media_file WHERE path_id = ? AND deleted_at IS NOT NULL", (path_id,))
            conn.execute("DELETE FROM path WHERE id = ?", (path_id,))
    except Exception:  # noqa: BLE001 — any failure undoes the step alone; the event's retire stands
        conn.execute("ROLLBACK TO prune_gone_paths")
        conn.execute("RELEASE prune_gone_paths")
        log.warning("indexer.outbox.removal.paths_kept", disk_id=disk_id, paths=len(doomed), exc_info=True)
        return 0
    conn.execute("RELEASE prune_gone_paths")
    return len(doomed)


def _gone_and_empty(conn: sqlite3.Connection, disk_id: int, rel: str, mount: Path) -> bool:
    """Whether a ``path`` row may leave: no live file at or below it, and its folder read gone.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk.
        rel: The row's relative path.
        mount: The disk's mount point.

    Returns:
        ``True`` only when both hold; a listing that raises or cannot answer says no.
    """
    if _holds_live_files(conn, disk_id, rel):
        return False
    try:
        return absence(mount / rel, mount) is True
    except Exception:  # noqa: BLE001 — an unreadable answer keeps the row
        log.warning("indexer.outbox.removal.path_unread", disk_id=disk_id, rel_path=rel, exc_info=True)
        return False


def _holds_live_files(conn: sqlite3.Connection, disk_id: int, rel: str) -> bool:
    """Whether a live file is stored at or below *rel*.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk.
        rel: The folder, relative to the disk's mount point.

    Returns:
        ``True`` when one is.
    """
    return _live_files_under(conn, disk_id, {rel}) > 0


def _tombstone_once(conn: sqlite3.Connection, disk_id: int, path_id: int, rel: str, now: int) -> None:
    """Write the ``folder_deleted`` tombstone of each file of *path_id* that has none, before it is deleted.

    A file retired by the event or by the scanner already has its tombstone: it gets no second one.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk, kept in the snapshot since the path row goes too.
        path_id: The ``path`` row about to be deleted.
        rel: Its relative path, kept in the snapshot.
        now: Epoch seconds of the deletion.
    """
    files = conn.execute(
        "SELECT id, release_id, filename, oshash, size_bytes, mtime_ns, miss_strikes, deleted_at FROM media_file"
        " mf WHERE path_id = ? AND NOT EXISTS"
        " (SELECT 1 FROM deleted_item di WHERE di.kind = 'file' AND di.original_id = mf.id)",
        (path_id,),
    ).fetchall()
    for file_id, release_id, filename, oshash, size_bytes, mtime_ns, miss_strikes, deleted_at in files:
        snapshot = {
            "id": file_id,
            "release_id": release_id,
            "path_id": path_id,
            "disk_id": disk_id,
            "rel_path": rel,
            "filename": filename,
            "oshash": oshash,
            "size_bytes": size_bytes,
            "mtime_ns": mtime_ns,
            "miss_strikes": miss_strikes,
            "deleted_at": deleted_at,
        }
        row = DeletedItemRow(
            id=0,
            kind="file",
            original_id=int(file_id),
            deleted_at=now,
            reason=_FOLDER_DELETED_REASON,
            payload_json=json.dumps(snapshot),
        )
        log_repo.insert_deleted_item(conn, row)


def _stored_spellings(conn: sqlite3.Connection, disk_id: int, src_rel_path: str, mount: Path) -> set[str]:
    """The spellings of a deleted folder the index stores its rows under: the event's, and those of its fold.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk holding the folder.
        src_rel_path: The folder, as the event names it.
        mount: The disk's mount point.

    Returns:
        The event's spelling, with every stored spelling of the same fold whose parent does not list it as spelt.
    """
    depth = len(PurePosixPath(src_rel_path).parts)
    wanted = fold_text(src_rel_path)
    stored = {
        str(PurePosixPath(*PurePosixPath(row[0]).parts[:depth]))
        for row in conn.execute("SELECT rel_path FROM path WHERE disk_id = ?", (disk_id,))
        if len(PurePosixPath(row[0]).parts) >= depth
    }
    return {src_rel_path} | {
        spelling
        for spelling in stored
        if fold_text(spelling) == wanted and spelling != src_rel_path and not _listed_as_spelt(mount / spelling)
    }


def _listed_as_spelt(path: Path) -> bool:
    """Whether *path*'s parent lists its name byte for byte; a listing that fails says no.

    Args:
        path: The folder.

    Returns:
        ``True`` when the parent's listing holds the exact name.
    """
    try:
        return path.name in os.listdir(path.parent)
    except OSError:
        return False


def _live_files_under(conn: sqlite3.Connection, disk_id: int, spellings: set[str]) -> int:
    """Count the live files of a disk under any of *spellings*.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk.
        spellings: The folder's spellings, relative to the disk's mount point.

    Returns:
        How many ``media_file`` rows are live there.
    """
    clauses = " OR ".join("(p.rel_path = ? OR substr(p.rel_path, 1, ?) = ?)" for _ in spellings)
    params: list[object] = [disk_id]
    for spelling in sorted(spellings):
        params.extend([spelling, len(spelling) + 1, spelling + "/"])
    query = (
        "SELECT COUNT(*) FROM media_file mf JOIN path p ON p.id = mf.path_id"  # noqa: S608 — only placeholders
        f" WHERE p.disk_id = ? AND mf.deleted_at IS NULL AND ({clauses})"
    )
    return int(conn.execute(query, params).fetchone()[0])


def _apply_move(conn: sqlite3.Connection, payload: dict[str, Any]) -> None:
    """Apply a ``move`` outbox row: UPSERT ``media_file`` keyed by ``(path_id, filename)``.

    A row with an empty ``dst_rel_path`` and a ``src_rel_path`` is a folder's deletion
    (:func:`personalscraper.indexer.deletion._publish_deleted`): its files gone from the disk
    are retired (:func:`_apply_removal`).

    Idempotent: replaying with the same payload produces the same row.

    A move this function cannot write (a field missing, ``size_bytes`` or ``mtime_ns``
    absent) raises, so the drain marks the row ``failed``: it used to return and the row
    went ``done`` having written nothing — a treatment that did nothing, the X-7 family.
    The one producer of such rows (the dispatch's folder publish) is gone; a failed row
    stays counted by ``library-doctor`` until a completed walk of its disk retires it.

    Args:
        conn: Open SQLite connection.
        payload: Parsed JSON payload with keys:
            ``disk_id``, ``dst_rel_path``, ``filename``, ``size_bytes``, ``mtime_ns``.

    Raises:
        ValueError: The payload lacks a field the write needs.
    """
    disk_id_raw = payload.get("disk_id")
    dst_rel_path_raw = payload.get("dst_rel_path")
    filename_raw = payload.get("filename")
    size_bytes_raw = payload.get("size_bytes")
    mtime_ns_raw = payload.get("mtime_ns")
    src_rel_path_raw = payload.get("src_rel_path")

    if disk_id_raw is not None and dst_rel_path_raw == "" and src_rel_path_raw:
        _apply_removal(conn, int(disk_id_raw), str(src_rel_path_raw))
        return

    # disk_id, dst_rel_path, filename are required for any meaningful update.
    if (
        disk_id_raw is None
        or dst_rel_path_raw is None
        or filename_raw is None
        or size_bytes_raw is None
        or mtime_ns_raw is None
    ):
        log.warning(
            "indexer.outbox.move.fields_missing",
            disk_id=disk_id_raw,
            dst_rel_path=dst_rel_path_raw,
            filename=filename_raw,
            size_bytes=size_bytes_raw,
            mtime_ns=mtime_ns_raw,
        )
        raise ValueError("move row lacks a field its write needs; nothing written")

    disk_id: int = int(disk_id_raw)
    dst_rel_path: str = str(dst_rel_path_raw)
    filename: str = str(filename_raw)
    size_bytes: int = int(size_bytes_raw)
    mtime_ns: int = int(mtime_ns_raw)

    path_id = _ensure_path_id(conn, disk_id, dst_rel_path)
    now = int(time.time())

    conn.execute(
        """
        INSERT INTO media_file (
            release_id, path_id, filename, size_bytes, mtime_ns, ctime_ns,
            oshash, xxh3_partial, xxh3_full, scan_generation,
            last_verified_at, enriched_at, miss_strikes, deleted_at
        ) VALUES (NULL, ?, ?, ?, ?, NULL, NULL, NULL, NULL, 0, ?, NULL, 0, NULL)
        ON CONFLICT(path_id, filename) DO UPDATE SET
            size_bytes = excluded.size_bytes,
            mtime_ns   = excluded.mtime_ns,
            last_verified_at = excluded.last_verified_at,
            deleted_at = NULL,
            miss_strikes = 0
        """,
        (path_id, filename, size_bytes, mtime_ns, now),
    )
    log.info("indexer.outbox.applied.move", disk_id=disk_id, dst_rel_path=dst_rel_path, filename=filename)


def _apply_nfo_write(conn: sqlite3.Connection, payload: dict[str, Any]) -> None:
    """Apply an ``nfo_write`` outbox row: UPDATE ``media_item.nfo_status`` and IDs.

    Resolved by ``(disk_id, rel_dir)`` → nearest ``media_item`` via ``path`` table.
    ``rel_path`` in the payload is the .nfo FILE path; ``path`` table stores
    directories, so we resolve via the parent directory.
    Idempotent when current values equal payload.

    Args:
        conn: Open SQLite connection.
        payload: Parsed JSON payload with keys:
            ``disk_id``, ``rel_path``, ``item_kind``, ``tmdb_id``, ``imdb_id``.
    """
    disk_id: int = int(payload["disk_id"])
    rel_path: str = str(payload["rel_path"])
    tmdb_id: int | None = payload.get("tmdb_id")
    imdb_id: str | None = payload.get("imdb_id")

    # rel_path points at the .nfo file; resolve via its parent directory
    # because the path table stores directories, not individual files.
    rel_dir = str(Path(rel_path).parent) if "/" in rel_path else ""
    if rel_dir == ".":
        rel_dir = ""  # disk-root edge case

    path_id = _resolve_path_id(conn, disk_id, rel_dir)
    if path_id is None:
        log.warning(
            "indexer.outbox.nfo_write.path_not_found",
            disk_id=disk_id,
            rel_path=rel_path,
            rel_dir=rel_dir,
        )
        return

    now = int(time.time())
    # Build the JSON patch for ``external_ids_json``. We only merge the
    # provider sub-objects the payload actually carries — missing IDs
    # keep their previous value via ``json_patch``'s null-aware merge.
    patch_obj: dict[str, dict[str, str]] = {}
    if tmdb_id is not None:
        patch_obj.setdefault("tmdb", {})["series_id"] = str(tmdb_id)
    if imdb_id is not None:
        patch_obj.setdefault("imdb", {})["series_id"] = str(imdb_id)
    import json as _json  # noqa: PLC0415

    patch_json = _json.dumps(patch_obj) if patch_obj else None

    # Primary path: resolve item via media_file → media_release.  Fallback
    # path: resolve via item_attribute(key='dispatch_path') so files still
    # in Stage A (release_id=NULL because enrich / release_linker has not
    # run yet) are not silently dropped.  The fallback matches the
    # absolute on-disk media directory: mount_path + parent(rel_path).
    cursor = conn.execute(
        """
        UPDATE media_item SET
            nfo_status = 'valid',
            external_ids_json = CASE
                WHEN ? IS NULL THEN external_ids_json
                ELSE json_patch(COALESCE(external_ids_json, '{}'), ?)
            END,
            date_modified = ?
        WHERE id IN (
            SELECT DISTINCT mr.item_id
              FROM media_file mf
              JOIN media_release mr ON mr.id = mf.release_id
             WHERE mf.path_id = ?
            UNION
            SELECT mi.id
              FROM media_item mi
              JOIN item_attribute ia ON ia.item_id = mi.id AND ia.key = 'dispatch_path'
              JOIN path p ON p.id = ?
              JOIN disk d ON d.id = p.disk_id
             WHERE ia.value = d.mount_path || CASE WHEN p.rel_path = '' THEN '' ELSE '/' || p.rel_path END
        )
        """,
        (patch_json, patch_json, now, path_id, path_id),
    )
    if cursor.rowcount == 0:
        log.warning(
            "indexer.outbox.nfo_write.no_item_matched",
            disk_id=disk_id,
            rel_path=rel_path,
            path_id=path_id,
        )
    log.info(
        "indexer.outbox.applied.nfo_write",
        disk_id=disk_id,
        rel_path=rel_path,
        rows_updated=cursor.rowcount,
    )


def _apply_artwork_write(conn: sqlite3.Connection, payload: dict[str, Any]) -> None:
    """Apply an ``artwork_write`` outbox row: flip boolean in ``media_item.artwork_json``.

    Uses SQLite JSON1 ``json_set`` to toggle the ``kind`` key to ``true``.
    Idempotent: replaying when the bit is already set is a no-op.

    ``rel_path`` in the payload is the artwork FILE path; ``path`` table stores
    directories, so we resolve via the parent directory.

    Args:
        conn: Open SQLite connection.
        payload: Parsed JSON payload with keys:
            ``disk_id``, ``rel_path``, ``kind``.

    Raises:
        OutboxPayloadError: If ``kind`` is not in :data:`_ALLOWED_ARTWORK_KINDS`.
    """
    disk_id: int = int(payload["disk_id"])
    rel_path: str = str(payload["rel_path"])
    kind: str = str(payload["kind"])

    # Whitelist kind before it is interpolated into the JSON path expression.
    # The internal trust boundary is narrow, but defensive depth is cheap.
    if kind not in _ALLOWED_ARTWORK_KINDS:
        raise OutboxPayloadError(f"unknown artwork kind: {kind!r}")

    # rel_path points at the artwork file; resolve via its parent directory
    # because the path table stores directories, not individual files.
    rel_dir = str(Path(rel_path).parent) if "/" in rel_path else ""
    if rel_dir == ".":
        rel_dir = ""  # disk-root edge case

    path_id = _resolve_path_id(conn, disk_id, rel_dir)
    if path_id is None:
        log.warning(
            "indexer.outbox.artwork_write.path_not_found",
            disk_id=disk_id,
            rel_path=rel_path,
            rel_dir=rel_dir,
        )
        return

    now = int(time.time())
    # Use json_set on the artwork_json column; initialise to '{}' if NULL.
    # Same fallback semantics as _apply_nfo_write — Stage A files have
    # release_id=NULL so we resolve via dispatch_path attribute too.
    cursor = conn.execute(
        f"""
        UPDATE media_item SET
            artwork_json = json_set(COALESCE(artwork_json, '{{}}'), '$.{kind}', json('true')),
            date_modified = ?
        WHERE id IN (
            SELECT DISTINCT mr.item_id
              FROM media_file mf
              JOIN media_release mr ON mr.id = mf.release_id
             WHERE mf.path_id = ?
            UNION
            SELECT mi.id
              FROM media_item mi
              JOIN item_attribute ia ON ia.item_id = mi.id AND ia.key = 'dispatch_path'
              JOIN path p ON p.id = ?
              JOIN disk d ON d.id = p.disk_id
             WHERE ia.value = d.mount_path || CASE WHEN p.rel_path = '' THEN '' ELSE '/' || p.rel_path END
        )
        """,
        (now, path_id, path_id),
    )
    if cursor.rowcount == 0:
        log.warning(
            "indexer.outbox.artwork_write.no_item_matched",
            disk_id=disk_id,
            rel_path=rel_path,
            kind=kind,
            path_id=path_id,
        )
    log.info(
        "indexer.outbox.applied.artwork_write",
        disk_id=disk_id,
        rel_path=rel_path,
        kind=kind,
        rows_updated=cursor.rowcount,
    )


def _apply_trailer_download(conn: sqlite3.Connection, payload: dict[str, Any]) -> None:
    """Apply a ``trailer_download`` outbox row: UPSERT ``item_attribute(key='trailer_found')``.

    Idempotent: replaying with the same ``trailer_path`` is a no-op.

    ``rel_path`` in the payload is the trailer FILE path; ``path`` table stores
    directories, so we resolve via the parent directory.

    Args:
        conn: Open SQLite connection.
        payload: Parsed JSON payload with keys:
            ``disk_id``, ``rel_path``, ``trailer_path``.
    """
    disk_id: int = int(payload["disk_id"])
    rel_path: str = str(payload["rel_path"])
    trailer_path: str = str(payload["trailer_path"])

    # rel_path points at the trailer file; resolve via its parent directory
    # because the path table stores directories, not individual files.
    rel_dir = str(Path(rel_path).parent) if "/" in rel_path else ""
    if rel_dir == ".":
        rel_dir = ""  # disk-root edge case

    path_id = _resolve_path_id(conn, disk_id, rel_dir)
    if path_id is None:
        log.warning(
            "indexer.outbox.trailer_download.path_not_found",
            disk_id=disk_id,
            rel_path=rel_path,
            rel_dir=rel_dir,
        )
        return

    # Find item_id via path → media_file → media_release → media_item,
    # with the same dispatch_path fallback used by nfo_write / artwork_write
    # so Stage A files (release_id NULL) still resolve to their owning item.
    conn.row_factory = sqlite3.Row
    item_row = conn.execute(
        """
        SELECT DISTINCT mr.item_id AS item_id
          FROM media_file mf
          JOIN media_release mr ON mr.id = mf.release_id
         WHERE mf.path_id = ?
        UNION
        SELECT mi.id AS item_id
          FROM media_item mi
          JOIN item_attribute ia ON ia.item_id = mi.id AND ia.key = 'dispatch_path'
          JOIN path p ON p.id = ?
          JOIN disk d ON d.id = p.disk_id
         WHERE ia.value = d.mount_path || CASE WHEN p.rel_path = '' THEN '' ELSE '/' || p.rel_path END
        LIMIT 1
        """,
        (path_id, path_id),
    ).fetchone()

    if item_row is None:
        log.warning("indexer.outbox.trailer_download.item_not_found", disk_id=disk_id, rel_path=rel_path)
        return

    item_id: int = item_row["item_id"]
    attr = ItemAttributeRow(item_id=item_id, key="trailer_found", value=trailer_path)
    conn.execute(
        """
        INSERT INTO item_attribute (item_id, key, value)
        VALUES (?, ?, ?)
        ON CONFLICT(item_id, key) DO UPDATE SET value = excluded.value
        """,
        (attr.item_id, attr.key, attr.value),
    )
    log.info(
        "indexer.outbox.applied.trailer_download",
        disk_id=disk_id,
        rel_path=rel_path,
        trailer_path=trailer_path,
    )


# Map op → apply function.
_OP_HANDLERS = {
    "move": _apply_move,
    "nfo_write": _apply_nfo_write,
    "artwork_write": _apply_artwork_write,
    "trailer_download": _apply_trailer_download,
}

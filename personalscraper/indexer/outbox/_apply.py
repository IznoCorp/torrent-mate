"""Per-op apply functions for outbox row handlers: move, nfo_write, artwork_write, trailer_download."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path, PurePosixPath
from typing import Any

from personalscraper._fs_utils import name_variants
from personalscraper.core.listed_absent import absence
from personalscraper.core.path_forms import fold_text
from personalscraper.core.sqlite import is_mounted
from personalscraper.indexer.drift import soft_delete_live_files_under
from personalscraper.indexer.outbox._disk import _ensure_path_id
from personalscraper.indexer.outbox._types import OutboxPayloadError
from personalscraper.indexer.repos.item_repo import ids_by_dispatch_path
from personalscraper.indexer.schema import ItemAttributeRow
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


class MediumNotKnownYet(RuntimeError):
    """A file was written for a medium the index does not hold yet: nothing is written, the row waits.

    The scrape publishes its NFO and its artwork before the scan that gives the folder its row. Marked ``done``
    then, the fact was lost until the next full scan. The row stays ``pending`` for the drains of
    :data:`~personalscraper.indexer.outbox._drain.FAILED_RETRY_WINDOW_S`, then fails and is counted.
    """


def _items_recorded_at(conn: sqlite3.Connection, disk_id: int, rel_dir: str) -> list[int]:
    """The media a folder is known to be: by the files it holds, else by the folder a medium records as its own.

    Read in every spelling: the walk stores what the volume lists (decomposed), the scrape publishes what it wrote
    (composed). Compared byte for byte, no accented folder was ever found.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk.
        rel_dir: The folder, relative to the disk's mount point; empty for the mount point itself.

    Returns:
        Their ids, each once.
    """
    spellings = sorted(name_variants(rel_dir))
    marks = ",".join("?" * len(spellings))
    found = [
        int(row[0])
        for row in conn.execute(
            "SELECT DISTINCT mr.item_id FROM media_file mf JOIN media_release mr ON mr.id = mf.release_id"  # noqa: S608
            f" JOIN path p ON p.id = mf.path_id WHERE p.disk_id = ? AND p.rel_path IN ({marks})"
            " AND mr.item_id IS NOT NULL",
            (disk_id, *spellings),
        )
    ]
    mount = conn.execute("SELECT mount_path FROM disk WHERE id = ?", (disk_id,)).fetchone()
    if mount is not None and mount[0]:
        found.extend(ids_by_dispatch_path(conn, f"{mount[0]}/{rel_dir}" if rel_dir else str(mount[0])))
    return list(dict.fromkeys(found))


def _media_of_file(conn: sqlite3.Connection, op: str, disk_id: int, rel_path: str) -> tuple[list[int], bool]:
    """The media a written file belongs to, and whether it lies in their own folder.

    A file in a folder below its medium's (a season's NFO, a trailer of a show) belongs to that medium.

    Args:
        conn: Open SQLite connection.
        op: The row's operation, for the log.
        disk_id: PK of the disk holding the file.
        rel_path: The file, relative to the disk's mount point.

    Returns:
        Their ids, and ``True`` when the file's own folder is theirs. No id when the file is gone from its disk: a
        folder renamed or deleted since takes its fact with it, and what replaced it published its own.

    Raises:
        MediumNotKnownYet: The index holds no medium there yet, and the file is there or its disk does not answer.
    """
    folder = PurePosixPath(rel_path).parent
    own = "" if str(folder) == "." else str(folder)
    if found := _items_recorded_at(conn, disk_id, own):
        return found, True
    # Never the category's folder nor the mount point: no medium is one of them.
    for above in [one for one in folder.parents if len(one.parts) > 1]:
        if found := _items_recorded_at(conn, disk_id, str(above)):
            return found, False
    row = conn.execute("SELECT mount_path FROM disk WHERE id = ?", (disk_id,)).fetchone()
    mount = Path(row[0]) if row is not None and row[0] else None
    if mount is not None and is_mounted(mount) and absence(mount / rel_path, mount) is True:
        log.info("indexer.outbox.file_gone", op=op, disk_id=disk_id, rel_path=rel_path)
        return [], False
    raise MediumNotKnownYet(f"no medium of the index holds {rel_path!r} yet")


def _apply_removal(conn: sqlite3.Connection, disk_id: int, src_rel_path: str) -> None:
    """Retire the live files of a deleted folder that are gone from the disk, each tombstoned.

    Then the folder's ``path`` rows holding no file row leave, with its subfolders' (:func:`_prune_gone_paths`,
    row 923): left behind, a stale row's spelling was kept to index a re-created folder of the same name.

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
    """Delete the ``path`` rows of a deleted folder and its subfolders that hold no file row and are read gone.

    A row is a candidate only when it is one of *spellings* or below one: a parent or a sibling never is.
    It leaves only when no ``media_file`` row, live or retired, is stored at or below it AND a listing shows
    its folder absent (:func:`~personalscraper.core.listed_absent.absence` answering ``True``). A folder
    still listed, or one no listing answers for (``None``, or the read raising), keeps its row. A retired
    file row is kept, so the row holding it stays: the System page counts retired files, and a scan that
    sees the same file again revives its row.

    The disk's mount is read again once the listings are made, before the first delete: a disk that
    dropped in between prunes nothing.

    The deletes are one unit under a savepoint: whatever fails (the foreign key refusing a path row that
    still holds a file row included) undoes every one of them and is logged, never raised, so the files
    the event retired stay retired and the event is not failed for a row that would not leave. The reads
    before it (the candidates and their file rows) are not caught: a store error there raises, and the
    drain rolls the whole event back and fails its row, to be retried.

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
    doomed = [int(path_id) for path_id, rel in rows if _gone_and_empty(conn, disk_id, str(rel), mount)]
    if not is_mounted(mount):
        # Read again after the listings: a disk dropped since the caller's check leaves a plain folder where
        # every folder reads gone, and unlike the retire (which the next scan undoes) a pruned row stays pruned.
        log.warning("indexer.outbox.removal.paths_kept_unmounted", disk_id=disk_id, paths=len(doomed))
        return 0
    conn.execute("SAVEPOINT prune_gone_paths")
    try:
        for path_id in doomed:
            conn.execute("DELETE FROM path WHERE id = ?", (path_id,))
    except Exception:  # noqa: BLE001 — any failure undoes the step alone; the event's retire stands
        conn.execute("ROLLBACK TO prune_gone_paths")
        conn.execute("RELEASE prune_gone_paths")
        log.warning("indexer.outbox.removal.paths_kept", disk_id=disk_id, paths=len(doomed), exc_info=True)
        return 0
    conn.execute("RELEASE prune_gone_paths")
    return len(doomed)


def _gone_and_empty(conn: sqlite3.Connection, disk_id: int, rel: str, mount: Path) -> bool:
    """Whether a ``path`` row may leave: no file row at or below it, and its folder read gone.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk.
        rel: The row's relative path.
        mount: The disk's mount point.

    Returns:
        ``True`` only when both hold; a listing that raises or cannot answer says no.
    """
    if _holds_file_rows(conn, disk_id, rel):
        return False
    try:
        return absence(mount / rel, mount) is True
    except Exception:  # noqa: BLE001 — an unreadable answer keeps the row
        log.warning("indexer.outbox.removal.path_unread", disk_id=disk_id, rel_path=rel, exc_info=True)
        return False


def _holds_file_rows(conn: sqlite3.Connection, disk_id: int, rel: str) -> bool:
    """Whether a ``media_file`` row, live or retired, is stored at or below *rel*.

    Args:
        conn: Open SQLite connection.
        disk_id: PK of the disk.
        rel: The folder, relative to the disk's mount point.

    Returns:
        ``True`` when one is.
    """
    found = conn.execute(
        "SELECT 1 FROM media_file mf JOIN path p ON p.id = mf.path_id"
        " WHERE p.disk_id = ? AND (p.rel_path = ? OR substr(p.rel_path, 1, ?) = ?) LIMIT 1",
        (disk_id, rel, len(rel) + 1, rel + "/"),
    ).fetchone()
    return found is not None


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

    ``rel_path`` in the payload is the .nfo FILE path: the media are those of its folder
    (:func:`_media_of_file`).
    Idempotent when current values equal payload.

    Args:
        conn: Open SQLite connection.
        payload: Parsed JSON payload with keys:
            ``disk_id``, ``rel_path``, ``item_kind``, ``tmdb_id``, ``imdb_id``.

    Raises:
        MediumNotKnownYet: No row of the index holds the folder yet.
    """
    disk_id: int = int(payload["disk_id"])
    rel_path: str = str(payload["rel_path"])
    tmdb_id: int | None = payload.get("tmdb_id")
    imdb_id: str | None = payload.get("imdb_id")

    items, own = _media_of_file(conn, "nfo_write", disk_id, rel_path)
    if not own:
        return  # an episode's NFO says nothing of its show's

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

    cursor = conn.executemany(
        """
        UPDATE media_item SET
            nfo_status = 'valid',
            external_ids_json = CASE
                WHEN ? IS NULL THEN external_ids_json
                ELSE json_patch(COALESCE(external_ids_json, '{}'), ?)
            END,
            date_modified = ?
        WHERE id = ?
        """,
        [(patch_json, patch_json, now, item_id) for item_id in items],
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

    ``rel_path`` in the payload is the artwork FILE path: the media are those of its folder
    (:func:`_media_of_file`).

    Args:
        conn: Open SQLite connection.
        payload: Parsed JSON payload with keys:
            ``disk_id``, ``rel_path``, ``kind``.

    Raises:
        OutboxPayloadError: If ``kind`` is not in :data:`_ALLOWED_ARTWORK_KINDS`.
        MediumNotKnownYet: No row of the index holds the folder yet.
    """
    disk_id: int = int(payload["disk_id"])
    rel_path: str = str(payload["rel_path"])
    kind: str = str(payload["kind"])

    # Whitelist kind before it is interpolated into the JSON path expression.
    # The internal trust boundary is narrow, but defensive depth is cheap.
    if kind not in _ALLOWED_ARTWORK_KINDS:
        raise OutboxPayloadError(f"unknown artwork kind: {kind!r}")

    items, own = _media_of_file(conn, "artwork_write", disk_id, rel_path)
    if not own:
        return  # an image in a folder below is not the medium's own

    now = int(time.time())
    # Use json_set on the artwork_json column; initialise to '{}' if NULL.
    cursor = conn.executemany(
        f"""
        UPDATE media_item SET
            artwork_json = json_set(COALESCE(artwork_json, '{{}}'), '$.{kind}', json('true')),
            date_modified = ?
        WHERE id = ?
        """,
        [(now, item_id) for item_id in items],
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

    ``rel_path`` in the payload is the trailer FILE path: the medium is its folder's, or the one
    of the folder above (:func:`_media_of_file`).

    Args:
        conn: Open SQLite connection.
        payload: Parsed JSON payload with keys:
            ``disk_id``, ``rel_path``, ``trailer_path``.

    Raises:
        MediumNotKnownYet: No row of the index holds the folder yet.
    """
    disk_id: int = int(payload["disk_id"])
    rel_path: str = str(payload["rel_path"])
    trailer_path: str = str(payload["trailer_path"])

    items, _own = _media_of_file(conn, "trailer_download", disk_id, rel_path)
    if not items:
        return
    item_id = items[0]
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

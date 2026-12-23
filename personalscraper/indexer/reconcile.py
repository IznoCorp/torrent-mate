"""Index ↔ filesystem coherence detection without a full rescan.

The indexer DB and the on-disk reality drift over time:

- Files get modified externally (size / mtime change) and the indexer's
  ``enriched_at`` becomes stale relative to the new ``mtime_ns``.
- Media directories are renamed, moved between disks, or deleted by the
  user — the ``item_attribute(dispatch_path)`` chain points to a
  no-longer-existing path.
- ``media_release`` rows are left orphaned when their files were
  soft-deleted faster than the release row was cleaned up.
- ``media_file`` rows linger with ``release_id IS NULL`` because Stage B
  (enrich + release_linker) never ran for them.
- ``season.episode_count`` becomes stale because new episodes were
  ingested without the season row being recomputed.

Each scenario above can be detected with a small targeted SQL query
that runs in milliseconds, even for a 100k-row library — no walk of
the actual disks is needed.  When the user wants the index to converge
back to reality, the divergent rows are escalated into ``repair_queue``
with the appropriate ``scope`` so that ``library-repair`` (which already
drains the queue with a wall-clock budget) can fix them one by one
without a full rescan.

Public entry point: :func:`reconcile`, which runs the requested
detectors and returns a :class:`ReconcileReport`.  Each detector is also
exposed individually so the CLI can present granular findings and the
test suite can exercise one branch at a time.

This is the "fast convergence" complement to ``ScanMode.verify``:
``verify`` does the I/O-bound re-stat pass; ``reconcile`` does the
DB-only structural checks.  The two are orthogonal — typical
maintenance flow is ``reconcile`` (cheap) → ``library-verify`` (only
on disks the reconcile flagged) → ``library-repair`` (drain).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from personalscraper.core.listed_absent import listed_absent
from personalscraper.indexer.merkle import DiskMountStatus, verify_disk_mounted
from personalscraper.indexer.schema import DiskRow
from personalscraper.logger import get_logger

log = get_logger("indexer.reconcile")


ReconcileScope = Literal[
    "merkle",
    "dispatch_path",
    "enrich",
    "release",
    "season",
    "item",
    "path_missing",
]
"""Logical detection scopes exposed to callers.

- ``merkle`` — disk-level drift (stored vs computed merkle root).
- ``dispatch_path`` — items whose ``dispatch_path`` attribute points to a
  filesystem path that no longer exists.
- ``enrich`` — files where ``enriched_at`` is stale relative to ``mtime_ns``.
- ``release`` — orphan ``media_release`` rows (no surviving file) and
  ``media_file`` rows with ``release_id IS NULL`` despite mtime > 0.
- ``season`` — ``season.episode_count`` mismatching the actual episode
  count (counted on the same row).
- ``item`` — ``media_item`` rows that have no file evidence at all.
- ``path_missing`` — ``path`` rows whose resolved absolute path
  (``disk.mount_path + rel_path``) no longer exists on the filesystem.
  Only evaluated for mounted disks (``disk.is_mounted = 1``).
"""


_ALL_SCOPES: tuple[ReconcileScope, ...] = (
    "merkle",
    "dispatch_path",
    "enrich",
    "release",
    "season",
    "item",
    "path_missing",
)


@dataclass
class DivergenceItem:
    """A single divergence finding ready for ``repair_queue`` enqueue.

    Attributes:
        scope: One of the values accepted by ``repair_queue.scope`` —
            ``'file'``, ``'item'``, ``'release'``, ``'subtree'``, ``'path'``,
            ``'disk'``.  This maps the detection scope into the repair
            scope expected by the worker.
        scope_id: Application-managed soft-FK whose meaning depends on
            ``scope``.  ``None`` is permitted for ``'disk'`` scope when the
            divergence affects the whole disk uniformly.
        reason: Human-readable reason, e.g.
            ``"reconcile.dispatch_path.missing"``.
        payload: Optional dict serialised as JSON in the repair row's
            ``payload_json``.  Carries diagnostic context (expected vs
            actual values) so the worker / operator does not have to
            re-derive it.
    """

    scope: str
    scope_id: int | None
    reason: str
    payload: dict[str, object] = field(default_factory=dict)


@dataclass
class ReconcileReport:
    """Aggregate result of a :func:`reconcile` run.

    Attributes:
        merkle_drift: Disk IDs whose stored merkle_root differs from the
            value computed live from the indexer's own fingerprints.
        dispatch_path_missing: Item IDs whose ``dispatch_path`` attribute
            no longer exists on disk.
        enrich_stale: Number of ``media_file`` rows whose ``enriched_at``
            predates their ``mtime_ns`` (need re-enrich).
        release_orphans: ``media_release`` IDs with no surviving file.
        files_without_release: Number of ``media_file`` rows with
            ``release_id IS NULL`` whose owning item is not Stage A any more
            (i.e. enrich budget should have reached them but didn't).
        season_count_drift: Season IDs whose ``episode_count`` does not
            match the count of ``episode`` rows joined to it.
        items_without_files: Item IDs that have no ``media_file`` link
            at all (release-linked or otherwise).
        path_missing: ``path.id`` values whose resolved absolute path
            (``disk.mount_path / rel_path``) no longer exists on the
            filesystem.  Only populated for mounted disks.
        enqueued_repairs: Number of repair_queue rows actually inserted
            (deduped via the partial UNIQUE index from migration 003).
    """

    merkle_drift: list[int] = field(default_factory=list)
    dispatch_path_missing: list[int] = field(default_factory=list)
    enrich_stale: int = 0
    release_orphans: list[int] = field(default_factory=list)
    files_without_release: int = 0
    season_count_drift: list[int] = field(default_factory=list)
    items_without_files: list[int] = field(default_factory=list)
    path_missing: list[int] = field(default_factory=list)
    enqueued_repairs: int = 0

    @property
    def total_findings(self) -> int:
        """Sum of every detector's count — the operator's headline number."""
        return (
            len(self.merkle_drift)
            + len(self.dispatch_path_missing)
            + self.enrich_stale
            + len(self.release_orphans)
            + self.files_without_release
            + len(self.season_count_drift)
            + len(self.items_without_files)
            + len(self.path_missing)
        )


@dataclass
class FkOrphanReport:
    """Foreign-key orphan detection / cleanup result (DEV #3).

    A foreign-key orphan is a child row whose parent ``media_item`` was deleted
    without its children being cascade-removed (a historical FK-off delete — see
    migration 007). ``open_db``'s FK guard then aborts every indexer command;
    the cleanup deletes the orphan child rows under ``foreign_keys=ON`` so the
    declared ``ON DELETE CASCADE`` chain removes their dependent rows too.

    Attributes:
        by_table: Orphan child-row count per table (e.g.
            ``{"media_release": 5, "item_issue": 6}``).
        cascade_media_files: ``media_file`` rows that the cascade will remove
            (children of orphan ``media_release`` rows).
        cascade_media_streams: ``media_stream`` rows the cascade will remove
            (grandchildren via ``media_file``).
    """

    by_table: dict[str, int] = field(default_factory=dict)
    cascade_media_files: int = 0
    cascade_media_streams: int = 0

    @property
    def total_orphans(self) -> int:
        """Total orphan child rows across all tables."""
        return sum(self.by_table.values())


def _scan_fk_orphans(conn: sqlite3.Connection) -> tuple[dict[str, list[int]], int, int]:
    """Scan FK orphans and the cascade impact of removing them.

    Uses ``PRAGMA foreign_key_check`` (a whole-DB diagnostic that works
    regardless of the ``foreign_keys`` pragma state) to enumerate every child
    row whose parent is missing, grouped by table. Also counts the
    ``media_file`` / ``media_stream`` rows that ``ON DELETE CASCADE`` will remove
    when the orphans are deleted — counting BOTH the directly-orphaned
    ``media_release`` rows AND the releases reachable from orphan ``season`` rows
    via ``season → episode → media_release`` (review BUG-4: for a TV show the
    orphan is the season, not the release, so the release-only count missed the
    real cascade entirely).

    Args:
        conn: Open SQLite connection.

    Returns:
        ``(by_table_rowids, cascade_media_files, cascade_media_streams)`` where
        ``by_table_rowids`` maps each table to the rowids of its orphan rows.
    """
    by_table: dict[str, list[int]] = {}
    for row in conn.execute("PRAGMA foreign_key_check").fetchall():
        table, rowid = row[0], row[1]
        if rowid is None:
            continue
        by_table.setdefault(str(table), []).append(int(rowid))

    # Resolve the full set of media_release IDs that the cascade will delete:
    # direct orphan releases + releases under orphan seasons' episodes.
    release_ids: set[int] = set()
    release_rowids = by_table.get("media_release", [])
    if release_rowids:
        marks = ",".join("?" * len(release_rowids))
        release_ids.update(
            r[0]
            for r in conn.execute(
                f"SELECT id FROM media_release WHERE rowid IN ({marks})",  # noqa: S608 (rowids are ints)
                release_rowids,
            ).fetchall()
        )
    season_rowids = by_table.get("season", [])
    if season_rowids:
        marks = ",".join("?" * len(season_rowids))
        release_ids.update(
            r[0]
            for r in conn.execute(
                f"SELECT mr.id FROM media_release mr JOIN episode e ON mr.episode_id = e.id "  # noqa: S608
                f"WHERE e.season_id IN (SELECT id FROM season WHERE rowid IN ({marks}))",
                season_rowids,
            ).fetchall()
        )

    cascade_files = 0
    cascade_streams = 0
    if release_ids:
        ids = list(release_ids)
        marks = ",".join("?" * len(ids))
        cascade_files = conn.execute(
            f"SELECT COUNT(*) FROM media_file WHERE release_id IN ({marks})",  # noqa: S608 (ids are ints)
            ids,
        ).fetchone()[0]
        cascade_streams = conn.execute(
            f"SELECT COUNT(*) FROM media_stream WHERE file_id IN "  # noqa: S608 (ids are ints)
            f"(SELECT id FROM media_file WHERE release_id IN ({marks}))",
            ids,
        ).fetchone()[0]
    return by_table, cascade_files, cascade_streams


def detect_fk_orphans(conn: sqlite3.Connection) -> FkOrphanReport:
    """Report foreign-key orphans without modifying the DB (DEV #3).

    Args:
        conn: Open SQLite connection (may be opened with
            ``allow_fk_orphans=True`` on a dirty DB).

    Returns:
        :class:`FkOrphanReport` with per-table counts and cascade impact.
    """
    by_table, files, streams = _scan_fk_orphans(conn)
    return FkOrphanReport(
        by_table={t: len(rows) for t, rows in by_table.items()},
        cascade_media_files=files,
        cascade_media_streams=streams,
    )


def clean_fk_orphans(conn: sqlite3.Connection, *, dry_run: bool = False) -> FkOrphanReport:
    """Delete foreign-key orphan rows, letting CASCADE clean dependents (DEV #3).

    Deletes each orphan child row (parent ``media_item`` gone) under
    ``foreign_keys=ON`` so the declared ``ON DELETE CASCADE`` removes the
    dependent ``media_file`` / ``media_stream`` rows in the same transaction.
    The schema FKs are already correct (migrations 001/009); this is a pure
    runtime row cleanup — no schema change, no migration script (pre-1.0).

    The deletes run inside an explicit ``BEGIN IMMEDIATE`` transaction (the
    connection is autocommit — ``isolation_level=None`` — so a bare ``with conn``
    would NOT roll back; review BUG-2) so a mid-loop failure rolls every table's
    deletes back together rather than leaving the DB half-cleaned.

    Args:
        conn: Open SQLite connection (open with ``allow_fk_orphans=True``).
        dry_run: If True, report what would be deleted without deleting.

    Returns:
        :class:`FkOrphanReport` describing the rows removed (or that would be
        removed in dry-run) and their cascade impact.
    """
    by_table, files, streams = _scan_fk_orphans(conn)
    report = FkOrphanReport(
        by_table={t: len(rows) for t, rows in by_table.items()},
        cascade_media_files=files,
        cascade_media_streams=streams,
    )
    if dry_run or not by_table:
        return report

    # PRAGMA must be set outside a transaction (no-op within one); open_db
    # already enables it, this is belt-and-braces.
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        for table, rowids in by_table.items():
            # Table names come from sqlite's own schema (foreign_key_check), not
            # user input; rowids are ints. Quoted identifier is safe.
            conn.executemany(
                f'DELETE FROM "{table}" WHERE rowid = ?',  # noqa: S608
                [(rowid,) for rowid in rowids],
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    log.info(
        "indexer.reconcile.fk_orphans_cleaned",
        by_table=report.by_table,
        cascade_media_files=files,
        cascade_media_streams=streams,
    )
    return report


# ---------------------------------------------------------------------------
# Detectors
# ---------------------------------------------------------------------------


def detect_merkle_drift(
    conn: sqlite3.Connection,
    *,
    fs_type_overrides: dict[str, str] | None = None,
) -> list[int]:
    """Return disk IDs whose stored merkle differs from the live computation.

    The stored merkle (``disk.merkle_root``) is the value persisted at
    the end of the last walk that reached the disk.  The live merkle is
    re-computed here from the indexer's own ``media_file`` fingerprints —
    no on-disk read.  If the two values differ, either a recent scan
    finished partially (``enriched_at`` not yet propagated to merkle) or
    the file fingerprints have moved without the disk row being refreshed.

    The live root MUST be computed exactly the way the scanner stores it,
    otherwise a *false* drift is reported on every clean scan of a coarse
    filesystem.  The scanner (full-scan finalize + quick/incremental
    short-circuit) buckets each ``mtime_ns`` to the disk's
    :class:`~personalscraper.indexer._fs_capability.FilesystemCapability`
    granularity via
    :func:`~personalscraper.indexer.scanner._walker._build_disk_fingerprints`.
    This detector therefore goes through the SAME helper, resolving the
    per-disk capability the SAME way the scanner does — via
    :func:`~personalscraper.indexer._fs_capability.resolve_capability` (mount,
    override) — so the live root and the stored root use identical bucketing.
    On a coarse FS (exFAT 2 s, HFS+ 1 s) a raw recomputation would never
    reproduce the bucketed stored root and the merkle check would warn
    forever; on NTFS/APFS/ext4 (granularity 1) the bucketing is the identity
    transform, so the result is byte-identical to the legacy raw behaviour.

    Args:
        conn: Open SQLite connection on the indexer DB.
        fs_type_overrides: Optional mapping of the STABLE disk identity
            (``DiskConfig.id``, persisted as the immutable ``DiskRow.label``)
            to a canonical fs-type override token.  Threaded from the doctor
            caller via
            :func:`~personalscraper.indexer.commands._bootstrap.build_fs_type_overrides`
            so the detector honours the operator override exactly like the
            scanner.  ``None`` (the default) means pure auto-detection per
            disk — which matches the scanner for the common no-override case.

    Returns:
        Sorted list of ``disk.id`` values whose merkle has drifted.
        Disks with ``merkle_root IS NULL`` are excluded — they have never
        been fingerprinted, which is "missing" rather than "drifted".
    """
    # Lazy import: ``scanner._walker`` is heavy and the scanner package
    # transitively pulls reconcile into its import graph during normal runs,
    # so an in-function import keeps the (scanner ↔ reconcile) edge acyclic.
    from personalscraper.indexer._fs_capability import resolve_capability  # noqa: PLC0415
    from personalscraper.indexer.merkle import compute_merkle_root  # noqa: PLC0415
    from personalscraper.indexer.scanner._walker import _build_disk_fingerprints  # noqa: PLC0415

    overrides = fs_type_overrides or {}
    conn.row_factory = sqlite3.Row
    disks = conn.execute(
        "SELECT id, label, mount_path, merkle_root FROM disk WHERE merkle_root IS NOT NULL ORDER BY id"
    ).fetchall()
    drifted: list[int] = []

    for d in disks:
        # Resolve the per-disk capability the SAME way the scanner does: look
        # the override up by the STABLE ``DiskRow.label`` (== ``DiskConfig.id``)
        # and auto-detect from ``mount_path`` when no override is supplied. An
        # unmounted disk (``mount_path IS NULL``) probes to the NTFS-safe
        # ``unknown`` superset (granularity 1 → identity), so its stored root —
        # which was likewise bucketed at granularity 1 if NTFS — still matches.
        capability = resolve_capability(d["mount_path"] or "", overrides.get(d["label"]))
        fingerprints = _build_disk_fingerprints(conn, int(d["id"]), capability)
        # ``compute_merkle_root`` handles the empty case (yields a fixed
        # empty-set hash).  A disk with zero live fingerprints whose stored
        # merkle equals that empty-set hash is COHERENT, not drifted —
        # treating it as drifted would force ``library-index --mode quick``
        # to bulk-change-fail forever after every full prune (see the
        # ``_refresh_disk_merkle`` post-cascade write in ``repair.py``).
        live_root = compute_merkle_root(fingerprints)
        if live_root != d["merkle_root"]:
            drifted.append(int(d["id"]))
    return drifted


def detect_dispatch_path_missing(conn: sqlite3.Connection) -> list[int]:
    """Return item IDs whose ``dispatch_path`` attribute points off-disk.

    Iterates ``item_attribute(key='dispatch_path')`` rows and checks
    ``Path.exists()`` for each value.  Cheap on APFS (~10 µs / stat) and
    bounded to the number of indexed items, not files.

    Args:
        conn: Open SQLite connection.

    Returns:
        Sorted list of ``media_item.id`` values whose dispatch_path is gone.
    """
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT item_id, value FROM item_attribute WHERE key = 'dispatch_path' ORDER BY item_id"
    ).fetchall()
    missing: list[int] = []
    for r in rows:
        path_value = r["value"]
        if not path_value:
            continue
        if not Path(path_value).exists():
            missing.append(int(r["item_id"]))
    return missing


def detect_enrich_stale(conn: sqlite3.Connection) -> int:
    """Count files whose ``enriched_at`` predates their on-disk ``mtime_ns``.

    A file is enrich-stale when the indexer's last enrichment timestamp
    is older than the file's last modification, meaning the cached
    ``media_stream`` rows reflect a previous content version.  The query
    is fully DB-side; no filesystem access.

    Args:
        conn: Open SQLite connection.

    Returns:
        Number of ``media_file`` rows that need re-enrichment.
    """
    row = conn.execute(
        """
        SELECT COUNT(*)
          FROM media_file
         WHERE deleted_at IS NULL
           AND enriched_at IS NOT NULL
           AND enriched_at < (mtime_ns / 1000000000)
        """
    ).fetchone()
    return int(row[0]) if row is not None else 0


def detect_release_orphans(conn: sqlite3.Connection) -> tuple[list[int], int]:
    """Return orphan ``media_release`` IDs and the count of NULL-release files.

    Two related findings reported together:

    - ``media_release`` rows with no surviving (non-deleted) ``media_file``
      pointing to them.  Could be left over after bulk soft-delete or a
      crashed dispatch.
    - ``media_file`` rows still ``release_id IS NULL`` despite having a
      non-zero ``enriched_at`` — this means enrich processed the file
      but ``release_linker`` never linked it (missing ``dispatch_path``
      attribute on the owning item, malformed path chain, etc.).

    Args:
        conn: Open SQLite connection.

    Returns:
        ``(release_orphan_ids, file_without_release_count)``.
    """
    conn.row_factory = sqlite3.Row
    orphan_rows = conn.execute(
        """
        SELECT mr.id
          FROM media_release mr
         WHERE NOT EXISTS (
             SELECT 1 FROM media_file mf
              WHERE mf.release_id = mr.id
                AND mf.deleted_at IS NULL
         )
         ORDER BY mr.id
        """
    ).fetchall()
    orphan_ids = [int(r["id"]) for r in orphan_rows]

    null_release = conn.execute(
        """
        SELECT COUNT(*)
          FROM media_file
         WHERE deleted_at IS NULL
           AND release_id IS NULL
           AND enriched_at IS NOT NULL
        """
    ).fetchone()
    null_count = int(null_release[0]) if null_release is not None else 0
    return orphan_ids, null_count


def detect_season_count_drift(conn: sqlite3.Connection) -> list[int]:
    """Return season IDs whose ``episode_count`` mismatches actual rows.

    The ``season.episode_count`` column is a denormalised cache populated
    by the library scanner from the directory walk.  Drift happens when
    new episodes are ingested without the season row being recomputed.

    Args:
        conn: Open SQLite connection.

    Returns:
        Sorted list of ``season.id`` values whose count is wrong.
    """
    rows = conn.execute(
        """
        SELECT s.id
          FROM season s
          LEFT JOIN (
              SELECT season_id, COUNT(*) AS cnt FROM episode GROUP BY season_id
          ) e ON e.season_id = s.id
         WHERE s.episode_count != COALESCE(e.cnt, 0)
         ORDER BY s.id
        """
    ).fetchall()
    return [int(r[0]) for r in rows]


def detect_items_without_files(conn: sqlite3.Connection) -> list[int]:
    """Return item IDs that have no surviving ``media_file`` evidence.

    Items in this state are either freshly inserted on a walk that did not
    also populate ``media_file`` rows (e.g. the delegated ``indexer.scan``
    failed mid-disk) or are stale ghosts left behind after every file under
    them was soft-deleted.

    Args:
        conn: Open SQLite connection.

    Returns:
        Sorted list of ``media_item.id`` values with zero file linkage.
    """
    rows = conn.execute(
        """
        SELECT mi.id
          FROM media_item mi
         WHERE NOT EXISTS (
             SELECT 1
               FROM media_release mr
               JOIN media_file mf ON mf.release_id = mr.id
              WHERE mr.item_id = mi.id
                AND mf.deleted_at IS NULL
         )
         ORDER BY mi.id
        """
    ).fetchall()
    return [int(r[0]) for r in rows]


def verified_disk(conn: sqlite3.Connection, disk_id: int) -> DiskRow | None:
    """Return the disk row of *disk_id* when its volume is mounted and its identity verified.

    The ``disk.is_mounted`` column is not the signal (it lags: a physically unmounted disk
    keeps reading 1); the volume is read live through :func:`verify_disk_mounted`, which
    asks the one mount rule (:func:`~personalscraper.core.sqlite.is_mounted`) first. Only
    ``MOUNTED_AND_VERIFIED`` lets an index row of that disk be read as gone, as the ghost
    pass demands.

    Args:
        conn: Open SQLite connection on the indexer DB.
        disk_id: PK of the ``disk`` row.

    Returns:
        The :class:`DiskRow`, or ``None`` when the disk is unknown, has no mount path, or
        does not verify.
    """
    row = conn.execute(
        "SELECT id, uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes "
        "FROM disk WHERE id = ?",
        (disk_id,),
    ).fetchone()
    if row is None or row[3] is None:
        return None
    disk = DiskRow(
        id=int(row[0]),
        uuid=str(row[1]),
        label=str(row[2]),
        mount_path=str(row[3]),
        last_seen_at=row[4],
        merkle_root=row[5],
        is_mounted=int(row[6]),
        unreachable_strikes=int(row[7]),
    )
    if verify_disk_mounted(disk) is not DiskMountStatus.MOUNTED_AND_VERIFIED:
        log.warning("indexer.reconcile.disk_not_verified", disk_id=disk.id, label=disk.label)
        return None
    return disk


@dataclass(frozen=True)
class PathMissingScan:
    """What :func:`scan_path_missing` read: the gone paths, and the disks it could not read.

    Attributes:
        missing: Sorted ``path.id`` values whose directory is positively gone.
        unverified_disks: Labels of the disks holding paths whose volume did not verify,
            by label. None of their paths was checked: an empty ``missing`` says nothing
            about them.
    """

    missing: list[int]
    unverified_disks: list[str]


def scan_path_missing(conn: sqlite3.Connection) -> PathMissingScan:
    """Read every path row against its disk's listing, and name the disks not read.

    A disk is read only when its volume verifies (:func:`verified_disk`); the
    ``disk.is_mounted`` column alone let every path of a physically unmounted disk read
    missing. A directory is gone only when its parent lists without it
    (:func:`~personalscraper.core.listed_absent.listed_absent`): a stat refused, a ghost
    entry the parent still lists, or an unreadable parent is not « missing ». A disk
    with a mount path whose volume does not verify is named in ``unverified_disks``:
    skipping it silently read « no phantom path » for a disk nobody looked at.

    Args:
        conn: Open SQLite connection on the indexer DB.

    Returns:
        The :class:`PathMissingScan`.
    """
    rows = conn.execute("SELECT p.id, p.disk_id, p.rel_path FROM path p ORDER BY p.id").fetchall()
    disks: dict[int, DiskRow | None] = {}
    missing: list[int] = []
    for path_id, disk_id, rel_path in rows:
        if disk_id not in disks:
            disks[disk_id] = verified_disk(conn, int(disk_id))
        disk = disks[disk_id]
        if disk is None or disk.mount_path is None or rel_path == "":
            continue
        mount = Path(disk.mount_path)
        if listed_absent(mount / rel_path, mount):
            missing.append(int(path_id))
    unread = [disk_id for disk_id, disk in disks.items() if disk is None]
    unverified: list[str] = []
    if unread:
        marks = ",".join("?" * len(unread))
        unverified = sorted(
            str(label)
            for (label,) in conn.execute(
                f"SELECT label FROM disk WHERE id IN ({marks}) AND mount_path IS NOT NULL",  # noqa: S608 — placeholders only
                unread,
            )
        )
    return PathMissingScan(missing=missing, unverified_disks=unverified)


def detect_path_missing(conn: sqlite3.Connection) -> list[int]:
    """Return path.id values whose directory is positively gone from a mounted, verified disk.

    The gone half of :func:`scan_path_missing`; a caller that reports « nothing found »
    reads :func:`scan_path_missing` instead, which names the disks it could not read.

    Args:
        conn: Open SQLite connection on the indexer DB.

    Returns:
        Sorted list of ``path.id`` values whose absolute path is gone from
        the filesystem.
    """
    return scan_path_missing(conn).missing


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


def reconcile(
    conn: sqlite3.Connection,
    *,
    scopes: list[ReconcileScope] | None = None,
    enqueue_repairs: bool = False,
) -> ReconcileReport:
    """Run every detector in ``scopes`` and optionally enqueue repairs.

    By default all detectors run.  Passing a subset (e.g.
    ``scopes=['enrich']``) is useful when the operator already knows
    which divergence they want to converge.

    When ``enqueue_repairs=True``, every finding a handler treats is translated into a
    ``repair_queue`` row via :func:`~personalscraper.indexer.repair.enqueue_repair` so
    the existing ``library-repair`` worker can drain them.  The partial
    UNIQUE INDEX added in migration 003 deduplicates findings that the
    last reconcile already enqueued; the report's ``enqueued_repairs``
    counter reflects net new rows, not the raw call count.

    Args:
        conn: Open SQLite connection on the indexer DB.
        scopes: Subset of detectors to run.  ``None`` runs all.
        enqueue_repairs: When True, push every finding a handler treats into
            ``repair_queue``; the queue's gate
            (:func:`~personalscraper.indexer.repair.has_treatment`) keeps the others out,
            and they stay counts of the report.

    Returns:
        Populated :class:`ReconcileReport`.
    """
    if scopes is None:
        scopes = list(_ALL_SCOPES)

    report = ReconcileReport()
    divergences: list[DivergenceItem] = []

    if "merkle" in scopes:
        report.merkle_drift = detect_merkle_drift(conn)
        for disk_id in report.merkle_drift:
            divergences.append(
                DivergenceItem(
                    scope="disk",
                    scope_id=disk_id,
                    reason="reconcile.merkle.drift",
                    payload={"detector": "merkle"},
                )
            )

    if "dispatch_path" in scopes:
        report.dispatch_path_missing = detect_dispatch_path_missing(conn)
        for item_id in report.dispatch_path_missing:
            divergences.append(
                DivergenceItem(
                    scope="item",
                    scope_id=item_id,
                    reason="reconcile.dispatch_path.missing",
                    payload={"detector": "dispatch_path"},
                )
            )

    if "enrich" in scopes:
        report.enrich_stale = detect_enrich_stale(conn)
        # enrich_stale is a count-only finding because the corrective
        # action is the same for every row (run library-index --mode enrich).
        # No per-row scope_id repair is enqueued — the operator runs the
        # bulk action once instead.

    if "release" in scopes:
        report.release_orphans, report.files_without_release = detect_release_orphans(conn)
        for release_id in report.release_orphans:
            divergences.append(
                DivergenceItem(
                    scope="release",
                    scope_id=release_id,
                    reason="reconcile.release.orphan",
                    payload={"detector": "release"},
                )
            )

    if "season" in scopes:
        report.season_count_drift = detect_season_count_drift(conn)
        for season_id in report.season_count_drift:
            divergences.append(
                DivergenceItem(
                    scope="release",  # season has no scope value; release covers it
                    scope_id=season_id,
                    reason="reconcile.season.count_drift",
                    payload={"detector": "season"},
                )
            )

    if "item" in scopes:
        report.items_without_files = detect_items_without_files(conn)
        for item_id in report.items_without_files:
            divergences.append(
                DivergenceItem(
                    scope="item",
                    scope_id=item_id,
                    reason="reconcile.item.no_files",
                    payload={"detector": "item"},
                )
            )

    if "path_missing" in scopes:
        report.path_missing = detect_path_missing(conn)
        for path_id in report.path_missing:
            divergences.append(
                DivergenceItem(
                    scope="path",
                    scope_id=path_id,
                    reason="reconcile.path.missing",
                    # action='soft_delete_subtree' tells library-repair to set
                    # deleted_at on every media_file row under this path (BD-D).
                    payload={"detector": "path_missing", "action": "soft_delete_subtree"},
                )
            )

    log.info(
        "indexer.reconcile.report",
        merkle_drift=len(report.merkle_drift),
        dispatch_path_missing=len(report.dispatch_path_missing),
        enrich_stale=report.enrich_stale,
        release_orphans=len(report.release_orphans),
        files_without_release=report.files_without_release,
        season_count_drift=len(report.season_count_drift),
        items_without_files=len(report.items_without_files),
        path_missing=len(report.path_missing),
    )

    if enqueue_repairs and divergences:
        from personalscraper.indexer.repair import enqueue_repair  # noqa: PLC0415

        before = conn.execute("SELECT COUNT(*) FROM repair_queue WHERE status='pending'").fetchone()[0]
        for div in divergences:
            # A finding no handler treats is kept out by the queue's one gate and stays a
            # count of the report: enqueued, it was marked done with no work by every drain
            # and enqueued again by every reconcile.
            enqueue_repair(
                conn,
                scope=div.scope,  # type: ignore[arg-type]
                scope_id=div.scope_id,  # type: ignore[arg-type]  # every treated kind names its row
                reason=div.reason,
                payload=div.payload,
            )
        after = conn.execute("SELECT COUNT(*) FROM repair_queue WHERE status='pending'").fetchone()[0]
        report.enqueued_repairs = max(0, after - before)
        log.info("indexer.reconcile.enqueued", count=report.enqueued_repairs)

    return report

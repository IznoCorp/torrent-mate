"""Shared indexer CLI bootstrap helpers."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from personalscraper.conf.environment import is_sandboxed
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.sqlite import is_mounted
from personalscraper.indexer.merkle import SENTINEL_FILENAME, _resolve_volume_root
from personalscraper.indexer.schema import DiskRow
from personalscraper.logger import get_logger

log = get_logger("indexer.cli")


def _bootstrap_disks_from_config(
    conn: sqlite3.Connection,
    cfg_disks: Sequence[DiskConfig],
) -> int:
    """Populate the ``disk`` table from ``Config.disks`` entries on first run.

    Called when the ``disk`` table is empty and ``Config.disks`` is non-empty.
    For each :class:`~personalscraper.conf.models.DiskConfig`, this function:

    1. Resolves the volume mount root via :func:`_resolve_volume_root`.
    2. Calls ``diskutil`` via
       :func:`~personalscraper.indexer.merkle.bootstrap_disk_identity` to
       obtain the volume UUID and write the sentinel file.
    3. INSERTs the disk row with ``is_mounted=1`` and ``last_seen_at=now``.

    If ``bootstrap_disk_identity`` raises :class:`~personalscraper.indexer.merkle.BootstrapError`
    (e.g. disk offline or not a macOS system), the disk is skipped with a
    warning so that offline disks do not block the bootstrap entirely.

    Args:
        conn: Open :class:`sqlite3.Connection` with migrations applied.
        cfg_disks: Sequence of :class:`~personalscraper.conf.models.DiskConfig`
            objects from the loaded config.

    Returns:
        Number of disk rows successfully inserted.
    """
    from personalscraper.indexer.merkle import BootstrapError, bootstrap_disk_identity  # noqa: PLC0415

    registered = 0
    now = int(time.time())

    for disk_cfg in cfg_disks:
        mount_root = _resolve_volume_root(disk_cfg.path)
        try:
            uuid = bootstrap_disk_identity(mount_root)
        except BootstrapError as exc:
            log.warning(
                "indexer.bootstrap.disk_skipped",
                disk_id=disk_cfg.id,
                mount_root=str(mount_root),
                reason=str(exc),
            )
            continue

        conn.execute(
            "INSERT OR IGNORE INTO disk "
            "(uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
            "VALUES (?, ?, ?, ?, NULL, 1, 0)",
            (uuid, disk_cfg.id, str(disk_cfg.path), now),
        )
        log.info(
            "indexer.bootstrap.disk_registered",
            disk_id=disk_cfg.id,
            uuid=uuid,
            mount_path=str(disk_cfg.path),
        )
        registered += 1

    return registered


def _register_newly_listed_disks(
    conn: sqlite3.Connection,
    cfg_disks: Sequence[DiskConfig],
) -> int:
    """Give its ``disk`` row to every configured disk that has none and whose volume is mounted.

    The table was filled from the config only while it was empty (row 728): a disk added to the config
    afterwards got its row from the full scan's first pass, after the command had read the rows it hands to
    the walk, and under its label in place of its volume's identity. Its first full scan staged its media,
    never walked its files, and said it unfinished though mounted and read. Each scan calls this before it
    reads the rows.

    A disk whose volume is not mounted is left without a row: its path then resolves to the system disk,
    whose identity must never be written under the disk's name.

    Args:
        conn: Open :class:`sqlite3.Connection` with migrations applied.
        cfg_disks: The configured disks.

    Returns:
        Number of disk rows inserted.
    """
    from personalscraper.core.sqlite import is_mounted  # noqa: PLC0415 — resolved at call, a test's patch is asked
    from personalscraper.indexer.repos import disk_repo  # noqa: PLC0415

    missing = [
        disk_cfg
        for disk_cfg in cfg_disks
        if disk_repo.get_by_label(conn, disk_cfg.id) is None and is_mounted(disk_cfg.path)
    ]
    return _bootstrap_disks_from_config(conn, missing) if missing else 0


def _rows_outside_sandbox(disks: Sequence[DiskRow], roots: Sequence[Path]) -> list[DiskRow]:
    """Name the disk rows a sandbox must not walk: those mounted outside every root of its own.

    An index copied from another environment keeps that environment's disk rows (row 815): matched by
    label, they point at ITS roots, so a sandbox's scan walked production's disk and never saw the medium
    it had just filed. A row with no mount path is walked by nobody and is not named here.

    Args:
        disks: The disk rows read from the index.
        roots: The roots the sandbox may write under (:func:`~personalscraper.conf.sandbox_guard.sandbox_roots`).

    Returns:
        The rows whose mount path is neither a root nor under one.
    """
    outside = []
    for row in disks:
        if row.mount_path is None:
            continue
        mount = Path(row.mount_path)
        if not any(mount == root or root in mount.parents for root in roots):
            outside.append(row)
    return outside


def _restore_disk_mounts(
    conn: sqlite3.Connection,
    cfg_disks: Sequence[DiskConfig],
) -> int:
    """Restore the mount of every configured disk whose volume verifies again.

    A walk on a volume that went away sets its disk row ``is_mounted = 0,
    mount_path = NULL``; until something writes it back the disk is never scanned,
    its outbox events are deferred and deletions on it are refused. Each scan calls
    this first: a configured disk whose row is unmounted gets its configured path
    back when the volume there is mounted and carries the disk's own sentinel.

    Args:
        conn: Open :class:`sqlite3.Connection` with migrations applied.
        cfg_disks: Sequence of :class:`~personalscraper.conf.models.DiskConfig`
            objects from the loaded config.

    Returns:
        Number of disk rows whose mount was restored.
    """
    # Resolved through the module so a patched ``verify_disk_mounted`` is the one asked.
    from personalscraper.indexer import merkle  # noqa: PLC0415
    from personalscraper.indexer.repos import disk_repo  # noqa: PLC0415

    restored = 0
    for disk_cfg in cfg_disks:
        row = disk_repo.get_by_label(conn, disk_cfg.id)
        if row is None or row.is_mounted == 1:
            continue
        if is_sandboxed() and _holds_files_found_nowhere_under(conn, row.id, disk_cfg.path):
            # A COPIED ROW IS NOT REPOINTED (row 815): an unmounted row whose files are not under this
            # environment's root was filled elsewhere. Pointed here, a full scan finds none of them and
            # retires them all. The sandbox's own row, whose files are there, comes back as before.
            log.warning("indexer.disk.mount_not_restored_in_sandbox", disk_id=disk_cfg.id)
            continue
        candidate = replace(row, mount_path=str(disk_cfg.path))
        if merkle.verify_disk_mounted(candidate) is not merkle.DiskMountStatus.MOUNTED_AND_VERIFIED:
            continue
        disk_repo.update_mount_path(conn, row.id, str(disk_cfg.path))
        log.info("indexer.disk.mount_restored", disk_id=disk_cfg.id, mount_path=str(disk_cfg.path))
        restored += 1
    return restored


class ReplacedDiskRefused(Exception):
    """A disk said replaced is not: it is away, it is the one the index knows, or it is another of the library's."""


def adopt_replaced_disk(conn: sqlite3.Connection, disk: DiskConfig) -> int:
    """Give a disk's row the identity of the volume that took the place of the one it knew.

    A dead disk replaced by an empty one is mounted at the same path under another identity: every scan refuses it,
    and rightly, since an empty volume would read as « these titles are gone ». Only a person can say that the former
    one will not come back. The row keeps its files: the scans that follow count what they do not find, as on any disk.

    Args:
        conn: Open :class:`sqlite3.Connection`, which the caller commits.
        disk: The configured disk.

    Returns:
        How many files the index still holds for it, which the next scans will look for.

    Raises:
        ReplacedDiskRefused: The disk has no row or is away, its volume is the one the row knows, or that of another
            disk of the library.
    """
    from personalscraper.indexer import merkle  # noqa: PLC0415 — resolved at call, a test's patch is asked
    from personalscraper.indexer.repos import disk_repo  # noqa: PLC0415

    row = disk_repo.get_by_label(conn, disk.id)
    if row is None:
        raise ReplacedDiskRefused(f"{disk.id} is not in the index")
    if not is_mounted(disk.path):
        raise ReplacedDiskRefused(f"{disk.id} is not mounted at {disk.path}")
    sentinel = _resolve_volume_root(disk.path) / SENTINEL_FILENAME
    try:
        found = sentinel.read_text(encoding="utf-8").strip() if sentinel.exists() else ""
        found = found or merkle.bootstrap_disk_identity(disk.path)
    except (OSError, merkle.BootstrapError) as exc:
        raise ReplacedDiskRefused(f"the identity of {disk.id} cannot be read: {exc}") from exc
    if found == row.uuid:
        raise ReplacedDiskRefused(f"{disk.id} is the same disk as before")
    holder = conn.execute("SELECT label FROM disk WHERE uuid = ?", (found,)).fetchone()
    if holder is not None:
        raise ReplacedDiskRefused(f"the volume at {disk.path} is the disk {holder[0]}")
    conn.execute(
        "UPDATE disk SET uuid = ?, mount_path = ?, is_mounted = 1, merkle_root = NULL, unreachable_strikes = 0"
        " WHERE id = ?",
        (found, str(disk.path), row.id),
    )
    log.warning("indexer.disk.replaced", disk_id=disk.id, former_uuid=row.uuid, uuid=found)
    held: int = conn.execute(
        "SELECT COUNT(*) FROM media_file f JOIN path p ON p.id = f.path_id"
        " WHERE p.disk_id = ? AND f.deleted_at IS NULL",
        (row.id,),
    ).fetchone()[0]
    return held


#: How many indexed files are looked for under a root before a row is read as filled elsewhere.
_FOUND_SAMPLE = 25


def _holds_files_found_nowhere_under(conn: sqlite3.Connection, disk_id: int, root: Path) -> bool:
    """Whether a disk row holds live files and none of a sample of them is under a root.

    Args:
        conn: Open SQLite connection.
        disk_id: The disk row.
        root: The root the row would be pointed at.

    Returns:
        ``True`` when the row holds at least one live file and no sampled one exists under *root*; ``False``
        for a row holding no file, and as soon as one sampled file is found there.
    """
    sample = conn.execute(
        "SELECT p.rel_path, f.filename FROM media_file f JOIN path p ON p.id = f.path_id"
        " WHERE p.disk_id = ? AND f.deleted_at IS NULL ORDER BY f.id LIMIT ?",
        (disk_id, _FOUND_SAMPLE),
    ).fetchall()
    return bool(sample) and not any((root / rel_path / filename).exists() for rel_path, filename in sample)


def build_fs_type_overrides(cfg_disks: Sequence[DiskConfig]) -> dict[str, str]:
    """Build the scanner ``fs_type_overrides`` map keyed on the STABLE disk id.

    The override map links an operator ``DiskConfig.fs_type`` to the disk it
    applies to.  The link MUST use a stable identity, not the mutable
    ``DiskRow.mount_path`` (which is rewritten by
    :func:`~personalscraper.indexer.repos.disk_repo.update_mount_path` and set
    to ``NULL`` on unmount).  :func:`_bootstrap_disks_from_config` persists
    ``DiskConfig.id`` into the immutable ``DiskRow.label`` column, so the label
    is the durable join key between a config disk and its DB row.

    Keying on ``DiskConfig.id`` (== ``DiskRow.label``) therefore guarantees the
    scanner resolves the SAME capability the transfer layer resolves for that
    disk — the two can never diverge after a remount.  The scanner looks the
    map up by ``DiskRow.label`` in
    :func:`~personalscraper.indexer.scanner._scan_orchestrator._scan_one_disk`.

    Args:
        cfg_disks: Sequence of :class:`~personalscraper.conf.models.DiskConfig`
            objects from the loaded config.

    Returns:
        Mapping ``{DiskConfig.id: DiskConfig.fs_type}`` for every disk that
        carries an explicit ``fs_type`` override.  Disks with ``fs_type=None``
        are omitted (pure auto-detection on the scan side).
    """
    return {disk.id: disk.fs_type for disk in cfg_disks if disk.fs_type is not None}


# ---------------------------------------------------------------------------
# library-status
# ---------------------------------------------------------------------------

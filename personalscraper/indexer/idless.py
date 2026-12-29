"""The media holding no provider id: the index rows, and the folders the index refuses.

:func:`idless_rows` lists the rows with what their NFO can give them,
:func:`repair_idless_rows` writes those ids, and :func:`skipped_folders` lists the
media folders a full scan would skip rather than create a row holding none. No id
is ever guessed from a title.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.conf.ids import TV_CATEGORY_IDS
from personalscraper.core.sqlite import apply_migrations, refuse_newer_schema
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.indexer.backfill_ids import merge_ids_without_overwrite
from personalscraper.indexer.db import _apply_pragmas
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.scanner._modes._canonical import derive_canonical_provider
from personalscraper.indexer.scanner._modes._item_stage import (
    _category_dirs_on_disk,
    _nfo_metadata_for_dir,
    idless_reason,
    media_dirs_in,
    scan_and_stage_dir,
)
from personalscraper.indexer.scanner._modes.backfill_ids_canonical import _parse_canonical_from_nfo, _resolve_nfo_path
from personalscraper.nfo_utils import parse_title_year

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.indexer.schema import MediaItemKind


@dataclass(frozen=True)
class IdlessRow:
    """One ``media_item`` row holding no provider id.

    Attributes:
        item_id: Its primary key.
        kind: ``"movie"`` or ``"show"``.
        title: Its stored title.
        folder: Its ``dispatch_path``, or ``None``.
        ids: ``{provider: id}`` its NFO holds; empty when it cannot be repaired.
        nfo_default: The NFO's default provider, or ``None``.
        reason: Why it cannot be repaired (``"folder_missing"``, ``"nfo_missing"``,
            ``"nfo_incomplete"``, ``"no_provider_id"``), or ``None``.
    """

    item_id: int
    kind: str
    title: str
    folder: str | None
    ids: dict[str, str]
    nfo_default: str | None
    reason: str | None


def idless_rows(conn: sqlite3.Connection) -> list[IdlessRow]:
    """List the rows holding no provider id, with what their NFO can give them.

    Args:
        conn: Open connection on the index; read only.

    Returns:
        One :class:`IdlessRow` per such row, by ``item_id``.
    """
    rows = conn.execute(
        "SELECT m.id, m.kind, m.title, m.external_ids_json, a.value FROM media_item m "
        "LEFT JOIN item_attribute a ON a.item_id = m.id AND a.key = 'dispatch_path' ORDER BY m.id"
    ).fetchall()
    found: list[IdlessRow] = []
    for item_id, kind, title, external_ids_json, folder in rows:
        if item_repo.holds_provider_id(external_ids_json):
            continue
        ids: dict[str, str] = {}
        default: str | None = None
        reason: str | None = None
        present = bool(folder) and Path(folder).is_dir()
        nfo = _resolve_nfo_path(folder, kind) if present else None
        if not present:
            reason = "folder_missing"
        elif nfo is None or not nfo.exists():
            reason = "nfo_missing"
        else:
            default, outcome, read = _parse_canonical_from_nfo(nfo)
            # The scanner's rule: TVDB and TMDB ids are numbers, an IMDb id is a string.
            ids = {
                provider: value
                for provider, value in read.items()
                if value.lower() not in ("0", "none") and (provider == "imdb" or value.isdigit())
            }
            if outcome in ("parse_error", "read_error"):
                reason = "nfo_incomplete"
            elif not ids:
                reason = "no_provider_id"
        found.append(IdlessRow(item_id, kind, title, folder, ids, default, reason))
    return found


def repair_idless_rows(conn: sqlite3.Connection, rows: list[IdlessRow]) -> int:
    """Write the ids read from the NFO into the rows that have some.

    Args:
        conn: Open writer connection in autocommit mode.
        rows: The rows of :func:`idless_rows`.

    Returns:
        Number of rows written.
    """
    repaired = 0
    for row in rows:
        if not row.ids:
            continue
        # Merged into an empty object: such a row holds placeholders at most,
        # which the merge would keep as ids.
        external_ids_json, _added = merge_ids_without_overwrite("{}", row.ids)
        canonical = derive_canonical_provider(row.kind, row.ids.get("tvdb"), row.ids.get("tmdb"), row.nfo_default)
        conn.execute(
            "UPDATE media_item SET external_ids_json = ?, canonical_provider = COALESCE(?, canonical_provider), "
            "date_modified = ? WHERE id = ?",
            (external_ids_json, canonical, int(time.time()), row.item_id),
        )
        repaired += 1
    return repaired


def skipped_folders(conn: sqlite3.Connection, config: Config) -> tuple[list[tuple[str, str]], list[str]]:
    """List the media folders a full scan would skip for holding no provider id.

    Computed from the disks as they are now: each folder no row owns is staged by
    the scanner itself into an in-memory copy of the index, so *conn* is not written.

    Args:
        conn: Open connection on the index.
        config: Loaded application config (disks and categories).

    Returns:
        ``(folder, reason)`` pairs, then the ids of the disks that are not mounted.
    """
    skipped: list[tuple[str, str]] = []
    unmounted: list[str] = []
    preview = sqlite3.connect(":memory:", isolation_level=None)
    _apply_pragmas(preview)
    try:
        conn.backup(preview)
        refuse_newer_schema(preview, LIBRARY_MIGRATIONS_DIR)
        # The copy only: a dry run opens a store no process of this release migrated yet, and writes nothing in it.
        apply_migrations(preview, LIBRARY_MIGRATIONS_DIR)
        for disk_cfg in config.disks:
            if not is_mounted(disk_cfg.path):
                unmounted.append(disk_cfg.id)
                continue
            for category_id, category_dir in _category_dirs_on_disk(config, disk_cfg):
                kind: MediaItemKind = "show" if category_id in TV_CATEGORY_IDS else "movie"
                for media_dir in media_dirs_in(category_dir):
                    if item_repo.find_id_by_dispatch_path(preview, str(media_dir)) is not None:
                        continue
                    try:
                        staged = scan_and_stage_dir(preview, media_dir, disk_cfg, category_id, kind, disks=config.disks)
                        if staged is None:
                            title = parse_title_year(media_dir.name)[0]
                            meta, nfo_status = _nfo_metadata_for_dir(media_dir, title, kind == "show")
                            reason = idless_reason(nfo_status, meta["legacy_ids_conflict"], meta["nfo_unreadable"])
                            skipped.append((str(media_dir), reason))
                    except OSError:
                        skipped.append((str(media_dir), "unreadable"))
    finally:
        preview.close()
    return skipped, unmounted

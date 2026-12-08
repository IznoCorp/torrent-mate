"""The carried write of the date a title entered the library.

A scan stamps ``media_item.date_created`` with the present, so a rebuilt index would say every
title arrived that day. The carried write moves that one column BACK to the date v0 held, never
forward; nothing else of the row changes. A title is named by its provider id, then by its folder.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.sqlite import refuse_newer_schema
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR
from personalscraper.indexer.repos import item_repo

__all__ = ["TitleAmbiguous", "TitleNotFound", "carry_date_created"]


class TitleNotFound(Exception):
    """No row of the kind holds one of the ids or owns the folder."""


class TitleAmbiguous(Exception):
    """Several rows of the kind hold the id, and the folder names none of them."""


def carry_date_created(
    db_path: Path,
    *,
    kind: str,
    ids: Sequence[tuple[str, str]],
    folder: str | None,
    entered_at: int,
) -> CarriedAnswer:
    """Move one title's ``date_created`` back to *entered_at*.

    Args:
        db_path: Absolute path to ``library.db``.
        kind: ``"movie"`` or ``"show"``.
        ids: ``(provider, id)`` pairs, tried in order.
        folder: The title's media folder, tried after the ids.
        entered_at: When it entered the library, epoch seconds.

    Returns:
        ``carried``; ``already there`` when the row holds that date; ``differs`` when it holds an
        older one, which is left.

    Raises:
        TitleNotFound: No row answers.
        TitleAmbiguous: Several rows answer and the folder does not choose.
        sqlite3.Error: The index cannot be read or written (an absent one included).
    """
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=rw", uri=True, isolation_level=None)
    try:
        refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
        apply_pragmas(conn)
        conn.execute("BEGIN IMMEDIATE")
        item_id = _find(conn, kind, ids, folder)
        held = int(conn.execute("SELECT date_created FROM media_item WHERE id = ?", (item_id,)).fetchone()[0])
        if held <= entered_at:
            conn.execute("ROLLBACK")
            return CarriedAnswer.ALREADY_THERE if held == entered_at else CarriedAnswer.DIFFERS
        conn.execute("UPDATE media_item SET date_created = ? WHERE id = ?", (entered_at, item_id))
        conn.execute("COMMIT")
    finally:
        conn.close()
    return CarriedAnswer.CARRIED


def _find(conn: sqlite3.Connection, kind: str, ids: Sequence[tuple[str, str]], folder: str | None) -> int:
    """Name the one row of *kind* the ids, then the folder, point at.

    Args:
        conn: Open connection on the index.
        kind: ``"movie"`` or ``"show"``.
        ids: ``(provider, id)`` pairs, tried in order.
        folder: The title's media folder.

    Returns:
        The ``media_item.id``.

    Raises:
        TitleNotFound: No row answers.
        TitleAmbiguous: Several rows answer and the folder does not choose.
    """
    owner = None if folder is None else item_repo.find_id_by_dispatch_path(conn, folder)
    for provider, provider_id in ids:
        holders = [
            int(row[0])
            for row in conn.execute(
                "SELECT id FROM media_item WHERE kind = ? AND CAST(json_extract(external_ids_json, ?) AS TEXT) = ?",
                (kind, f"$.{provider}.series_id", provider_id),
            )
        ]
        if len(holders) == 1:
            return holders[0]
        if holders:
            if owner in holders:
                return owner
            raise TitleAmbiguous(f"{len(holders)} rows hold {provider}:{provider_id}")
    if owner is not None:
        row = conn.execute("SELECT 1 FROM media_item WHERE id = ? AND kind = ?", (owner, kind)).fetchone()
        if row is not None:
            return owner
    raise TitleNotFound("no row answers the ids nor the folder")

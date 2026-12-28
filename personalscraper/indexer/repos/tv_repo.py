"""Repository for the ``season`` table.

The ``trg_season_requires_show`` trigger enforces that seasons can only be
attached to ``media_item`` rows with ``kind='show'``; callers must handle
:exc:`sqlite3.IntegrityError` when this invariant is violated.

Only raw ``sqlite3`` is used — no ORM.
"""

from __future__ import annotations

import sqlite3

from personalscraper.indexer.schema import SeasonRow


def upsert_season(conn: sqlite3.Connection, row: SeasonRow) -> int:
    """Insert a season row or refresh the denormalized columns on conflict.

    Args:
        conn: Open SQLite connection.
        row: :class:`SeasonRow` carrying the latest counts/flags. ``id``
            is ignored on the insert path.

    Returns:
        The PK of the inserted-or-updated row.

    Raises:
        sqlite3.IntegrityError: If ``item_id`` references a non-show
            ``media_item`` (trigger ``trg_season_requires_show``).
    """
    conn.execute(
        """
        INSERT INTO season (item_id, number, episode_count, has_poster, episodes_with_nfo)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(item_id, number) DO UPDATE SET
            episode_count = excluded.episode_count,
            has_poster = excluded.has_poster,
            episodes_with_nfo = excluded.episodes_with_nfo
        """,
        (row.item_id, row.number, row.episode_count, row.has_poster, row.episodes_with_nfo),
    )
    season_id_row = conn.execute(
        "SELECT id FROM season WHERE item_id = ? AND number = ?",
        (row.item_id, row.number),
    ).fetchone()
    if season_id_row is None:
        msg = f"season upsert lost the row (item_id={row.item_id}, number={row.number})"
        raise RuntimeError(msg)
    return int(season_id_row[0])

"""Rows of ``acquire.db`` a test needs in a state production reaches by a longer road."""

from __future__ import annotations

import json
from typing import Any

from personalscraper.acquire.cadence import Cadence


def _write(store: Any, sql: str, params: tuple[object, ...]) -> None:
    """Run one committed write on the store's own connection.

    Args:
        store: The open acquire store.
        sql: The statement.
        params: Its values.
    """
    connection = store.provenance._conn
    connection.execute(sql, params)
    if connection.in_transaction:
        connection.commit()


def file_journey(store: Any, info_hash: str, *, dispatch_path: str, dispatched_at: int) -> None:
    """Mark a journey filed in the library, as the dispatch does from the staging folder.

    Args:
        store: The open acquire store.
        info_hash: The journey's torrent.
        dispatch_path: Where it was filed.
        dispatched_at: When, Unix-epoch seconds.
    """
    _write(
        store,
        "UPDATE staging_provenance SET dispatch_path = ?, dispatched_at = ?, status = 'dispatched' WHERE info_hash = ?",
        (dispatch_path, dispatched_at, info_hash.lower()),
    )


def place_journey(store: Any, info_hash: str, *, path: str) -> None:
    """Put a journey in a staging folder.

    Args:
        store: The open acquire store.
        info_hash: The journey's torrent.
        path: The folder.
    """
    _write(store, "UPDATE staging_provenance SET current_path = ? WHERE info_hash = ?", (path, info_hash.lower()))


def remove_follow_row(store: Any, followed_id: int, *, now: int) -> None:
    """Mark a follow or a request removed and inactive, its wanted rows kept.

    Args:
        store: The open acquire store.
        followed_id: The row.
        now: The removal, Unix-epoch seconds.
    """
    _write(store, "UPDATE followed_series SET removed_at = ?, active = 0 WHERE id = ?", (now, followed_id))


def cadence_json(cadence: Cadence) -> str:
    """The JSON a follow's own cadence is stored as.

    Args:
        cadence: The cadence.

    Returns:
        The text of ``followed_series.cadence_json``.
    """
    return json.dumps(
        {
            "tiers": [{"max_age_s": tier.max_age_s, "interval_s": tier.interval_s} for tier in cadence.tiers],
            "cutoff_s": cadence.cutoff_s,
        }
    )

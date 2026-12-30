"""Each account's Plex watchlist as last read, in ``app.db``.

A row is a :class:`~personalscraper.acquire.domain.SuggestionRow`: the suggestions service reads it
as it reads a card of the deck. Every read and write names the account.

The connection is shared by the web's threads: every public method holds the store's lock.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Sequence

from personalscraper.acquire.domain import FollowKind, SuggestionRow
from personalscraper.core.sqlite import serialised

__all__ = ["PlexWatchlistRepository"]


class PlexWatchlistRepository:
    """The ``plex_watchlist`` rows over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's).
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def rows(self, account_id: str) -> list[SuggestionRow]:
        """Read an account's watchlist, in its order.

        Args:
            account_id: The account.

        Returns:
            The titles; ``id`` is the place in the list.
        """
        read = self._conn.execute(
            "SELECT position, provider, provider_id, kind, title, year, poster, external_ids, details_at"
            " FROM plex_watchlist WHERE account_id = ? ORDER BY position",
            (account_id,),
        ).fetchall()
        return [
            SuggestionRow(
                id=int(position),
                provider=str(provider),
                provider_id=str(provider_id),
                kind=_kind(kind),
                title=str(title),
                year=None if year is None else int(year),
                rating=None,
                poster=None if poster is None else str(poster),
                reason="on_plex_watchlist",
                seed_key="",
                refreshed_at=0,
                external_ids=json.loads(external_ids),
                details_at=None if details_at is None else int(details_at),
            )
            for position, provider, provider_id, kind, title, year, poster, external_ids, details_at in read
        ]

    @serialised
    def replace(self, account_id: str, rows: Sequence[SuggestionRow]) -> None:
        """Replace an account's watchlist whole; the caller holds the transaction.

        Args:
            account_id: The account.
            rows: The titles, each once; ``id`` is the place in the list.
        """
        self._conn.execute("DELETE FROM plex_watchlist WHERE account_id = ?", (account_id,))
        self._conn.executemany(
            "INSERT INTO plex_watchlist (account_id, position, provider, provider_id, kind, title, year, poster,"
            " external_ids, details_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    account_id,
                    row.id,
                    row.provider,
                    row.provider_id,
                    row.kind,
                    row.title,
                    row.year,
                    row.poster,
                    json.dumps(row.external_ids, sort_keys=True),
                    row.details_at,
                )
                for row in rows
            ],
        )

    @serialised
    def account_ids(self) -> list[str]:
        """Name the accounts a watchlist is held for.

        Returns:
            The account ids.
        """
        return [str(row[0]) for row in self._conn.execute("SELECT DISTINCT account_id FROM plex_watchlist")]


def _kind(value: object) -> FollowKind:
    """Narrow a stored kind.

    Args:
        value: ``"movie"`` or ``"show"`` (the table checks it).

    Returns:
        The kind.
    """
    return "movie" if value == "movie" else "show"

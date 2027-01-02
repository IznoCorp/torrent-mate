"""``viewed_suggestion`` sub-store: the cards the titles watched bring (migration 071).

Kept apart from the deck: a card stands under the title that brought it, and nothing here says who watched that title.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import cast

from personalscraper.acquire.domain import FollowKind, SuggestionRow

_COLUMNS = (
    "id, seed_key, provider, provider_id, kind, title, year, rating, poster, refreshed_at, external_ids, details_at"
)


class _ViewedSubStore:
    """Writer + reader for ``viewed_suggestion``, ``viewed_seed`` and ``viewed_waiting``."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared connection to ``acquire.db``.
            write_tx: The ``BEGIN IMMEDIATE`` context manager.
        """
        self._conn = conn
        self._write_tx = write_tx

    def asked_at(self) -> dict[str, int]:
        """Return when each watched title was last asked.

        Returns:
            ``seed_key`` → unix time.
        """
        rows = self._conn.execute("SELECT seed_key, asked_at FROM viewed_seed").fetchall()
        return {str(key): int(at) for key, at in rows}

    def waiting(self) -> dict[str, int]:
        """Return the watched titles a refused source alone left unanswered, and when each was last tried.

        Returns:
            ``seed_key`` → unix time.
        """
        rows = self._conn.execute("SELECT seed_key, tried_at FROM viewed_waiting").fetchall()
        return {str(key): int(at) for key, at in rows}

    def wait(self, seed_keys: Collection[str], now: int) -> None:
        """Note titles a refused source alone left unanswered; what they brought and their last ask stand.

        Args:
            seed_keys: Them.
            now: Unix time.
        """
        with self._write_tx(self._conn):
            self._conn.executemany(
                "INSERT OR REPLACE INTO viewed_waiting (seed_key, tried_at) VALUES (?, ?)",
                [(key, now) for key in seed_keys],
            )

    def replace(self, seed_key: str, rows: Sequence[SuggestionRow], now: int) -> None:
        """Write what one watched title brings, over what it brought before, and when it was asked.

        Args:
            seed_key: The title.
            rows: Its cards, in the order the source gave them, each title once.
            now: Unix time.
        """
        with self._write_tx(self._conn):
            self._conn.execute("DELETE FROM viewed_suggestion WHERE seed_key = ?", (seed_key,))
            self._conn.execute("DELETE FROM viewed_waiting WHERE seed_key = ?", (seed_key,))
            self._conn.executemany(
                "INSERT OR IGNORE INTO viewed_suggestion (seed_key, provider, provider_id, kind, title, year,"
                " rating, poster, refreshed_at, external_ids, details_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        seed_key,
                        r.provider,
                        r.provider_id,
                        r.kind,
                        r.title,
                        r.year,
                        r.rating,
                        r.poster,
                        r.refreshed_at,
                        json.dumps(r.external_ids, sort_keys=True),
                        r.details_at,
                    )
                    for r in rows
                ],
            )
            self._conn.execute("INSERT OR REPLACE INTO viewed_seed (seed_key, asked_at) VALUES (?, ?)", (seed_key, now))

    def forget(self, seed_keys: Collection[str]) -> None:
        """Drop the titles no account's viewing holds any more, with what they brought.

        Args:
            seed_keys: Them.
        """
        if not seed_keys:
            return
        keys = [(key,) for key in seed_keys]
        with self._write_tx(self._conn):
            self._conn.executemany("DELETE FROM viewed_suggestion WHERE seed_key = ?", keys)
            self._conn.executemany("DELETE FROM viewed_seed WHERE seed_key = ?", keys)
            self._conn.executemany("DELETE FROM viewed_waiting WHERE seed_key = ?", keys)

    def rows(self) -> list[SuggestionRow]:
        """Return every card, in the order written.

        Returns:
            The cards, their ``seed_key`` the watched title's, their reason ``similar_to_viewed``.
        """
        rows = self._conn.execute(f"SELECT {_COLUMNS} FROM viewed_suggestion ORDER BY id").fetchall()  # noqa: S608
        return [_to_row(tuple(row)) for row in rows]

    def undetailed(self) -> list[SuggestionRow]:
        """Return one card per title TMDB has not answered for.

        Returns:
            Them, in the order written.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM viewed_suggestion WHERE id IN (SELECT MIN(id) FROM viewed_suggestion"  # noqa: S608
            " WHERE details_at IS NULL GROUP BY provider, provider_id, kind) ORDER BY id"
        ).fetchall()
        return [_to_row(tuple(row)) for row in rows]

    def set_details(
        self, row_id: int, *, title: str, poster: str | None, external_ids: Mapping[str, str], details_at: int
    ) -> None:
        """Write what TMDB answered for one title, on every card of it.

        Args:
            row_id: One card of the title.
            title: The title to show.
            poster: The poster's address.
            external_ids: The ids beside ``provider_id``.
            details_at: When TMDB answered.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "UPDATE viewed_suggestion SET title = ?, poster = ?, external_ids = ?, details_at = ?"
                " WHERE (provider, provider_id, kind) IN"
                " (SELECT provider, provider_id, kind FROM viewed_suggestion WHERE id = ?)",
                (title, poster, json.dumps(dict(external_ids), sort_keys=True), details_at, row_id),
            )


def _to_row(row: tuple[object, ...]) -> SuggestionRow:
    """Map a row, columns in :data:`_COLUMNS` order.

    Args:
        row: The selected columns.

    Returns:
        The card.
    """
    row_id, seed_key, provider, provider_id, kind, title, year, rating, poster, refreshed_at, ids, details_at = row
    return SuggestionRow(
        id=cast(int, row_id),
        seed_key=cast(str, seed_key),
        provider=cast(str, provider),
        provider_id=cast(str, provider_id),
        kind=cast(FollowKind, kind),
        title=cast(str, title),
        year=cast("int | None", year),
        rating=cast("float | None", rating),
        poster=cast("str | None", poster),
        reason="similar_to_viewed",
        refreshed_at=cast(int, refreshed_at),
        external_ids=cast("dict[str, str]", json.loads(cast(str, ids))),
        details_at=cast("int | None", details_at),
    )

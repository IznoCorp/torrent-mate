"""``explore_kept`` sub-store (migration 067): the last list each exploration page read from the provider.

Same pattern as ``_rule_store.py``. A list holds provider facts only, never what the library or an account knows: those
are read at each display. It is kept so that a page still shows something, with its date, when the provider does not
answer. Bounded three ways: in age (TMDB's terms forbid keeping its information over six months), in number and in
the size of one list.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Final

__all__ = ["KEPT_BYTES_MAX", "KEPT_DAYS", "KEPT_MAX"]

#: How long a list is kept.
KEPT_DAYS: Final[int] = 30
#: How many lists are kept; the oldest read leaves first.
KEPT_MAX: Final[int] = 300
#: The largest list kept, in bytes: a larger one is not kept at all.
KEPT_BYTES_MAX: Final[int] = 256 * 1024

_KEPT_S: Final[int] = KEPT_DAYS * 86400


class _ExploreSubStore:
    """Writer + reader of the kept lists."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager of :mod:`personalscraper.acquire.store`.
        """
        self._conn = conn
        self._write_tx = write_tx

    def get(self, key: str, *, now: int) -> tuple[str, int] | None:
        """Read a list still kept.

        Args:
            key: The page it is of.
            now: Epoch seconds.

        Returns:
            Its body and when it was read, or ``None`` when none is kept or it is too old.
        """
        row = self._conn.execute(
            "SELECT body, read_at FROM explore_kept WHERE key = ? AND read_at > ?", (key, now - _KEPT_S)
        ).fetchone()
        return None if row is None else (str(row[0]), int(row[1]))

    def put(self, key: str, body: str, *, now: int) -> None:
        """Keep a list just read, and drop what is too old or past the bound.

        Args:
            key: The page it is of.
            body: The list.
            now: Epoch seconds.
        """
        if len(body.encode("utf-8")) > KEPT_BYTES_MAX:
            return
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT INTO explore_kept (key, read_at, body) VALUES (?, ?, ?)"
                " ON CONFLICT (key) DO UPDATE SET read_at = excluded.read_at, body = excluded.body",
                (key, now, body),
            )
            self._conn.execute("DELETE FROM explore_kept WHERE read_at <= ?", (now - _KEPT_S,))
            self._conn.execute(
                "DELETE FROM explore_kept WHERE key IN"
                " (SELECT key FROM explore_kept ORDER BY read_at DESC, key LIMIT -1 OFFSET ?)",
                (KEPT_MAX,),
            )

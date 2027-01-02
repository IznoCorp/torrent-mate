"""``long_wait_kept`` sub-store (migration 072).

A show nothing has come of for two years is proposed to leave the follows, to each of its followers. An account that
keeps it is not asked again until a new episode airs: the row names the last air date the answer was given on.

Reads are lock-free (WAL); writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date


class _LongWaitSubStore:
    """Writer + reader for the ``long_wait_kept`` table."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager of ``store`` (BEGIN IMMEDIATE), passed as a
                callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def keep(self, followed_id: int, account_id: str, last_aired: date, *, at: int) -> None:
        """Keep a show for an account, over whatever it answered before.

        Args:
            followed_id: The follow's rowid.
            account_id: Who keeps it.
            last_aired: The show's last air date now.
            at: Unix epoch seconds of the act.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT OR REPLACE INTO long_wait_kept (followed_id, account_id, last_aired, kept_at)"
                " VALUES (?, ?, ?, ?)",
                (followed_id, account_id, last_aired.isoformat(), at),
            )

    def kept_by(self, account_id: str) -> dict[int, tuple[date, int]]:
        """Read what an account kept.

        Args:
            account_id: The account.

        Returns:
            By follow, the air date it was answered on and when, epoch seconds.
        """
        rows = self._conn.execute(
            "SELECT followed_id, last_aired, kept_at FROM long_wait_kept WHERE account_id = ?", (account_id,)
        ).fetchall()
        return {int(row[0]): (date.fromisoformat(row[1]), int(row[2])) for row in rows}

    def keepers(self, followed_id: int) -> dict[str, tuple[date, int]]:
        """Read who kept a follow.

        Args:
            followed_id: The follow's rowid.

        Returns:
            By account, the air date it was answered on and when, epoch seconds.
        """
        rows = self._conn.execute(
            "SELECT account_id, last_aired, kept_at FROM long_wait_kept WHERE followed_id = ?", (followed_id,)
        ).fetchall()
        return {str(row[0]): (date.fromisoformat(row[1]), int(row[2])) for row in rows}

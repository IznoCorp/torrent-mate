"""Stall marks of grabbed torrents over the ``stall_watch`` table (row 647, audit A2).

One row per torrent hash read stalled or broken by the reswitch: the instant of the first such
reading and the progress the torrent had then. The reswitch switches a torrent only on a mark that
lasted with no progress gained; a torrent read healthy loses its mark, and so does a hash no
grabbed row holds any more.

Reads are lock-free (WAL). Writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context
manager from :mod:`personalscraper.acquire.store`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass


@dataclass(frozen=True)
class StallMark:
    """The first reading of a torrent stalled, or broken, since it last progressed.

    Attributes:
        info_hash: The torrent's info hash, lower-case.
        stalled_since: Unix epoch seconds of that reading.
        progress: The torrent's progress then, 0.0 to 1.0.
    """

    info_hash: str
    stalled_since: int
    progress: float


class _StallWatchSubStore:
    """Writer + reader for the ``stall_watch`` table, bound to the shared ``acquire.db`` connection."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager of :mod:`personalscraper.acquire.store`,
                passed in to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def get(self, info_hash: str) -> StallMark | None:
        """Return the mark of *info_hash*, or ``None``.

        Args:
            info_hash: The torrent's info hash (case-insensitive, stored lower-case).

        Returns:
            The mark, or ``None`` when the torrent is unmarked.
        """
        row = self._conn.execute(
            "SELECT info_hash, stalled_since, progress FROM stall_watch WHERE info_hash = ?",
            (info_hash.lower(),),
        ).fetchone()
        return StallMark(info_hash=row[0], stalled_since=int(row[1]), progress=float(row[2])) if row else None

    def mark(self, info_hash: str, stalled_since: int, progress: float) -> None:
        """Write *info_hash*'s mark, replacing the one it had.

        Args:
            info_hash: The torrent's info hash (stored lower-case).
            stalled_since: Unix epoch seconds of the reading.
            progress: The torrent's progress at that reading.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT INTO stall_watch (info_hash, stalled_since, progress) VALUES (?, ?, ?) "
                "ON CONFLICT(info_hash) DO UPDATE SET stalled_since = excluded.stalled_since, "
                "progress = excluded.progress",
                (info_hash.lower(), stalled_since, progress),
            )

    def clear(self, info_hash: str) -> None:
        """Delete *info_hash*'s mark (none is a no-op).

        Args:
            info_hash: The torrent's info hash.
        """
        with self._write_tx(self._conn):
            self._conn.execute("DELETE FROM stall_watch WHERE info_hash = ?", (info_hash.lower(),))

    def prune(self, kept_hashes: Iterable[str]) -> int:
        """Delete the marks whose hash is not in *kept_hashes*.

        Args:
            kept_hashes: The hashes the grabbed rows still hold.

        Returns:
            The number of marks deleted.
        """
        kept = {h.lower() for h in kept_hashes}
        with self._write_tx(self._conn):
            stale = [row[0] for row in self._conn.execute("SELECT info_hash FROM stall_watch") if row[0] not in kept]
            for info_hash in stale:
                self._conn.execute("DELETE FROM stall_watch WHERE info_hash = ?", (info_hash,))
        return len(stale)


__all__ = ["StallMark"]

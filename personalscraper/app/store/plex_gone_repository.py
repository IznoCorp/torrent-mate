"""What left the disks and Plex may still list, in ``app.db`` (migration 048)."""

from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from personalscraper.core.sqlite import serialised

__all__ = ["PlexGoneRepository", "PlexGoneRow"]


@dataclass(frozen=True, slots=True)
class PlexGoneRow:
    """One folder, or one file, that left the disks.

    Attributes:
        path: Where it was.
        gone_at: When it went, epoch seconds.
        cause: Why Plex still lists it (``app.library.plex_gone.PlexKeeps``); ``None`` before Plex said anything.
        attempts: How many times Plex was told.
        next_try: When it is told again.
    """

    path: Path
    gone_at: float
    cause: str | None
    attempts: int
    next_try: float

    @property
    def back(self) -> bool:
        """Whether something is there again, filed since: what Plex lists is then the library's."""
        return os.path.lexists(self.path)


class PlexGoneRepository:
    """The table over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it; a lock of its own when ``conn`` is this
                repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def rows(self) -> list[PlexGoneRow]:
        """Read what Plex may still list.

        Returns:
            The rows, the oldest first.
        """
        return [
            PlexGoneRow(Path(path), gone_at, cause, attempts, next_try)
            for path, gone_at, cause, attempts, next_try in self._conn.execute(
                "SELECT path, gone_at, cause, attempts, next_try FROM plex_gone ORDER BY gone_at, path"
            )
        ]

    @serialised
    def save(self, row: PlexGoneRow) -> None:
        """Write a row whole.

        Args:
            row: It.
        """
        self._conn.execute(
            "INSERT OR REPLACE INTO plex_gone (path, gone_at, cause, attempts, next_try) VALUES (?, ?, ?, ?, ?)",
            (str(row.path), row.gone_at, row.cause, row.attempts, row.next_try),
        )

    @serialised
    def forget(self, path: Path) -> None:
        """Drop a row: Plex lists nothing there any more, or the folder is back.

        Args:
            path: Where it was.
        """
        self._conn.execute("DELETE FROM plex_gone WHERE path = ?", (str(path),))

"""The episodes off the catalogue a person said are right, in ``app.db`` (migration 035)."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Collection
from dataclasses import dataclass

from personalscraper.core.sqlite import serialised

__all__ = ["AcceptedEpisode", "OffCatalogueRepository"]


@dataclass(frozen=True, slots=True, order=True)
class AcceptedEpisode:
    """An episode off the catalogue, named as nothing renumbers it.

    Attributes:
        provider: ``"tvdb"`` or ``"tmdb"``.
        provider_id: The show's id there.
        season: Its season.
        first: Its first number.
        last: Its last one.
    """

    provider: str
    provider_id: str
    season: int
    first: int
    last: int


class OffCatalogueRepository:
    """The table over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's); a lock of its own when
                ``conn`` is this repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def accepted(self) -> set[AcceptedEpisode]:
        """Read what is right as it is.

        Returns:
            The episodes.
        """
        return {
            AcceptedEpisode(*row)
            for row in self._conn.execute(
                "SELECT provider, provider_id, season, episode, last_episode FROM off_catalogue_accepted"
            )
        }

    @serialised
    def accept(self, episodes: Collection[AcceptedEpisode], *, by: str, now: float) -> None:
        """Say episodes are right as they are, for good; one said already keeps who said it first.

        Args:
            episodes: The episodes.
            by: The account.
            now: Epoch seconds.
        """
        self._conn.executemany(
            "INSERT OR IGNORE INTO off_catalogue_accepted VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(one.provider, one.provider_id, one.season, one.first, one.last, now, by) for one in episodes],
        )

    @serialised
    def withdraw(self, episodes: Collection[AcceptedEpisode]) -> None:
        """Take back that episodes are right: the queue asks again.

        Args:
            episodes: The episodes.
        """
        self._conn.executemany(
            "DELETE FROM off_catalogue_accepted WHERE provider = ? AND provider_id = ? AND season = ?"
            " AND episode = ? AND last_episode = ?",
            [(one.provider, one.provider_id, one.season, one.first, one.last) for one in episodes],
        )

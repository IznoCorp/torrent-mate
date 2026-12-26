"""``episode_set_aside`` sub-store (migration 052).

The episodes, or whole seasons, of a followed show a person stopped waiting for (« Ne plus attendre cet
épisode »). The mark is the person's word against the detection, which reopens an abandoned row of a
standing follow: detection writes and reopens no row for a marked episode, mints and reopens no season
row for a season holding a mark, and the two claims of the passes refuse a row a mark covers
(:data:`COVERED_BY_A_MARK`, read by ``_wanted_store``). « Reprendre » deletes a season's marks; the
detection deletes the mark of an episode the library now holds, which nothing is set aside of any more.

Lives in its own module like the other sub-stores. Reads are lock-free (WAL); writes use
``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Final

from personalscraper.acquire.domain import SetAsideMark

__all__ = ["COVERED_BY_A_MARK"]

#: SQL predicate over a ``wanted`` row (unaliased): a mark covers it. An episode row is covered by its own
#: mark or by its season's; a season row by ANY mark of its season, since its pack would bring the episode
#: set aside back. A film has no season and is never covered.
COVERED_BY_A_MARK: Final = (
    "EXISTS (SELECT 1 FROM episode_set_aside s WHERE s.followed_id = wanted.followed_id"
    " AND s.season = wanted.season"
    " AND (wanted.kind = 'season' OR s.episode IS NULL OR s.episode = wanted.episode))"
)


class _SetAsideSubStore:
    """Writer + reader for the ``episode_set_aside`` table."""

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

    def mark(self, followed_id: int, season: int, episode: int | None, *, at: int, account_id: str | None) -> bool:
        """Set an episode, or a whole season, aside.

        Args:
            followed_id: The follow's rowid.
            season: The season's number.
            episode: The episode's number; ``None`` sets the whole season aside.
            at: Unix epoch seconds of the act.
            account_id: Who asked, or ``None``.

        Returns:
            ``True`` when this call wrote the mark; ``False`` when it stood already (kept as it was).
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO episode_set_aside (followed_id, season, episode, set_aside_at, account_id)"
                " VALUES (?, ?, ?, ?, ?)",
                (followed_id, season, episode, at, account_id),
            )
            return cur.rowcount == 1

    def lift_season(self, followed_id: int, season: int) -> int:
        """Delete every mark of one season: its episodes' and the season's own.

        Args:
            followed_id: The follow's rowid.
            season: The season's number.

        Returns:
            How many marks were deleted.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                "DELETE FROM episode_set_aside WHERE followed_id = ? AND season = ?", (followed_id, season)
            )
            return cur.rowcount

    def lift_episode(self, followed_id: int, season: int, episode: int) -> bool:
        """Delete one episode's OWN mark; its season's mark, if any, stands.

        Args:
            followed_id: The follow's rowid.
            season: The season's number.
            episode: The episode's number.

        Returns:
            ``True`` when a mark was deleted.
        """
        # Read first, lock-free: the detection asks this of every held episode, and almost none is marked.
        marked = self._conn.execute(
            "SELECT 1 FROM episode_set_aside WHERE followed_id = ? AND season = ? AND episode = ? LIMIT 1",
            (followed_id, season, episode),
        ).fetchone()
        if marked is None:
            return False
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                "DELETE FROM episode_set_aside WHERE followed_id = ? AND season = ? AND episode = ?",
                (followed_id, season, episode),
            )
            return cur.rowcount > 0

    def holds(self, followed_id: int, season: int, episode: int | None) -> bool:
        """Whether an episode is set aside, by its own mark or by its season's.

        Args:
            followed_id: The follow's rowid.
            season: The season's number.
            episode: The episode's number; ``None`` asks whether the season holds ANY mark.

        Returns:
            ``True`` when a mark covers it.
        """
        if episode is None:
            row = self._conn.execute(
                "SELECT 1 FROM episode_set_aside WHERE followed_id = ? AND season = ? LIMIT 1", (followed_id, season)
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT 1 FROM episode_set_aside WHERE followed_id = ? AND season = ?"
                " AND (episode IS NULL OR episode = ?) LIMIT 1",
                (followed_id, season, episode),
            ).fetchone()
        return row is not None

    def list_for(self, followed_id: int) -> list[SetAsideMark]:
        """The marks of one follow.

        Args:
            followed_id: The follow's rowid.

        Returns:
            Its marks by season, a season's own mark before its episodes'.
        """
        rows = self._conn.execute(
            "SELECT followed_id, season, episode, set_aside_at, account_id FROM episode_set_aside"
            " WHERE followed_id = ? ORDER BY season, COALESCE(episode, -1)",
            (followed_id,),
        ).fetchall()
        return [
            SetAsideMark(followed_id=row[0], season=row[1], episode=row[2], set_aside_at=row[3], account_id=row[4])
            for row in rows
        ]

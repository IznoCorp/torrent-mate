"""``aired_episode`` catalog-cache sub-store (P0-B.1).

Caches the provider's aired catalog per followed series so the §5 read
surfaces (completeness matrix, series truth-table status) never have to poll
the provider synchronously. ``follow detect`` is the single writer (it polls
the catalog anyway); the web reads the cache lock-free.

Lives in its own module to keep ``store.py`` under the 1000-line ceiling —
same pattern as ``_watch_store.py`` / ``_wanted_store.py``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import date
from typing import TYPE_CHECKING

from personalscraper.acquire.domain import AiredEpisodeRow, aired_cache_admits, undated_aired_by
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef

log = get_logger("acquire.aired_store")


class _AiredSubStore:
    """Writer + reader for the ``aired_episode`` catalog cache."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from
                :mod:`personalscraper.acquire.store` (BEGIN IMMEDIATE
                serialisation), passed as a callable to avoid a circular
                import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def replace_for_followed(
        self,
        followed_id: int,
        episodes: Sequence[tuple[int, int, str | None, str]],
        *,
        now: int,
        undated_seasons: Sequence[int] = (),
    ) -> int:
        """Replace the whole cached catalog of one followed series.

        Wholesale replacement keeps the cache exactly equal to the provider's
        latest aired view (a provider correction lands on the next pass).
        Called ONLY when the poll produced at least one episode — an empty
        poll (provider outage / Top Chef-style empty catalog) must NOT wipe a
        previously good cache, so callers skip the call instead.

        Args:
            followed_id: FK to the ``followed_series`` row.
            episodes: ``(season, episode, title, air_date)`` tuples, the date empty for an
                episode of a show that is over whose date no provider gives. Duplicate
                ``(season, episode)`` pairs collapse (first wins).
            now: Unix epoch seconds stamped on every row.
            undated_seasons: The seasons the provider lists an undated episode of (row 706),
                replaced with the catalogue, in the same transaction.

        Returns:
            The number of rows written.
        """
        deduped: dict[tuple[int, int], tuple[int, int, str | None, str]] = {}
        for season, episode, title, air_date in episodes:
            deduped.setdefault((season, episode), (season, episode, title, air_date))
        with self._write_tx(self._conn):
            self._conn.execute("DELETE FROM aired_episode WHERE followed_id = ?", (followed_id,))
            self._conn.executemany(
                "INSERT INTO aired_episode (followed_id, season, episode, title, air_date, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(followed_id, s, e, t, d, now) for (s, e, t, d) in deduped.values()],
            )
            self._conn.execute("DELETE FROM aired_season_undated WHERE followed_id = ?", (followed_id,))
            self._conn.executemany(
                "INSERT INTO aired_season_undated (followed_id, season) VALUES (?, ?)",
                [(followed_id, season) for season in sorted(set(undated_seasons))],
            )
        return len(deduped)

    def undated_seasons(self, followed_id: int) -> frozenset[int]:
        """Return the seasons of a follow the provider lists an undated episode of (row 706).

        Args:
            followed_id: FK to the ``followed_series`` row.

        Returns:
            The seasons whose end is not known; empty when every listed episode is dated, or
            when the follow was never cached.
        """
        rows = self._conn.execute(
            "SELECT season FROM aired_season_undated WHERE followed_id = ?", (followed_id,)
        ).fetchall()
        return frozenset(int(row[0]) for row in rows)

    def list_for_followed(self, followed_id: int) -> list[AiredEpisodeRow]:
        """Return the cached aired catalog of one followed series.

        Args:
            followed_id: FK to the ``followed_series`` row.

        Returns:
            Rows ordered by ``(season, episode)`` — empty when the series has
            never been cached (callers fall back to a live poll).
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            "SELECT followed_id, season, episode, title, air_date, updated_at "
            "FROM aired_episode WHERE followed_id = ? ORDER BY season, episode",
            (followed_id,),
        ).fetchall()
        return [
            AiredEpisodeRow(
                followed_id=r["followed_id"],
                season=r["season"],
                episode=r["episode"],
                title=r["title"],
                air_date=r["air_date"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    def list_from_catalogue(self, followed_id: int, media_ref: MediaRef, today: date) -> list[AiredEpisodeRow]:
        """Read a followed show's aired catalogue from the library catalogue (``catalogue_episode``).

        The fallback of an empty cache: ``aired_episode`` is written per follow by detect alone,
        so a follow no detect pass has reached yet (v1's first day: the reprise leaves v0's cache
        behind) reads the provider-id-keyed catalogue ``library-catalogue-refresh`` keeps for every
        show of the library. The show is looked up under its TVDB id, then its TMDB id (the order
        detect polls in); the first key fetched answers. Its rows go through the cache's own
        admission (:func:`~personalscraper.acquire.domain.aired_cache_admits`), so they read as
        the rows detect would have written.

        Args:
            followed_id: The follow's row, stamped on every row returned.
            media_ref: The show's provider ids.
            today: The reference date.

        Returns:
            Rows ordered by ``(season, episode)``, each stamped with the catalogue's fetch time;
            empty when neither id was ever fetched.
        """
        ids = (("tvdb", media_ref.tvdb_id), ("tmdb", media_ref.tmdb_id))
        for key in [(name, str(value)) for name, value in ids if value]:
            fetched = self._conn.execute(
                "SELECT fetched_at, status FROM catalogue_show WHERE provider = ? AND provider_id = ?", key
            ).fetchone()
            if fetched is None or fetched[0] is None:
                continue
            rows = self._conn.execute(
                "SELECT season, episode, title, air_date FROM catalogue_episode "
                "WHERE provider = ? AND provider_id = ? ORDER BY season, episode",
                key,
            ).fetchall()
            aired_by = undated_aired_by(fetched[1], (_iso_date(row[3]) for row in rows if int(row[0]) >= 1))
            return [
                AiredEpisodeRow(
                    followed_id=followed_id,
                    season=int(season),
                    episode=int(episode),
                    title=title,
                    air_date=air_date if _iso_date(air_date) else "",
                    updated_at=int(fetched[0]),
                )
                for season, episode, title, air_date in rows
                if aired_cache_admits(int(season), _iso_date(air_date), aired_by, today)
            ]
        return []


def _iso_date(raw: str | None) -> date | None:
    """Parse a stored ISO air date; ``None`` for empty or malformed.

    Args:
        raw: The stored text, or ``None``.

    Returns:
        The date, or ``None``.
    """
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None

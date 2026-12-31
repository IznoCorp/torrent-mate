"""``cross_seed_history``, ``cross_seed_quota`` and ``cross_seed_clock`` sub-store.

Lives in its own module (not in ``store.py``) to keep the concrete store under
the module-size ceiling — same pattern as ``_wanted_store.py`` /
``_watch_store.py`` / ``_set_aside_store.py``. Reads are lock-free (WAL); writes use
``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager injected by
:mod:`personalscraper.acquire.store`.
"""

from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date

from personalscraper.acquire.domain import SearchClaim
from personalscraper.core.carried import CarriedAnswer
from personalscraper.logger import get_logger

log = get_logger("acquire.cross_seed_store")


class _CrossSeedSubStore:
    """Writer + reader for ``cross_seed_history``, ``cross_seed_quota`` and ``cross_seed_clock``.

    Records every cross-seed search attempt (upsert by source_hash+tracker)
    and holds the daily quota and the delay every search claims, whichever
    process asks.  Reads are lock-free (WAL); writes use ``BEGIN IMMEDIATE``.
    """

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

    def record_search(self, source_hash: str, tracker: str) -> None:
        """Record a cross-seed search attempt (upsert).

        A re-search for the same source_hash+tracker pair updates
        ``searched_at`` in-place so that the most recent attempt is
        always the one checked by :meth:`was_searched_recently`.

        Args:
            source_hash: Torrent info-hash of the source (hex string).
            tracker: Tracker identifier string (e.g. ``"c411"``).
        """
        now = time.time()
        with self._write_tx(self._conn):
            self._conn.execute(
                """
                INSERT INTO cross_seed_history (source_hash, tracker, searched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(source_hash, tracker) DO UPDATE SET
                    searched_at = excluded.searched_at
                """,
                (source_hash, tracker, now),
            )

    def carry_search(self, source_hash: str, tracker: str, searched_at: float) -> CarriedAnswer:
        """Write a search with its own date, never over one (a carried write).

        Unlike :meth:`record_search` it takes the instant, and leaves the one already there.

        Args:
            source_hash: The origin's info-hash, stored in lower case.
            tracker: The tracker searched.
            searched_at: Unix epoch seconds of the search.

        Returns:
            ``carried``; ``already there`` when the pair holds that instant; ``differs`` when it
            holds another.
        """
        key = (source_hash.lower(), tracker)
        with self._write_tx(self._conn):
            held = self._conn.execute(
                "SELECT searched_at FROM cross_seed_history WHERE lower(source_hash) = ? AND tracker = ?", key
            ).fetchone()
            if held is not None:
                return CarriedAnswer.ALREADY_THERE if held[0] == searched_at else CarriedAnswer.DIFFERS
            self._conn.execute(
                "INSERT INTO cross_seed_history (source_hash, tracker, searched_at) VALUES (?, ?, ?)",
                (*key, searched_at),
            )
        return CarriedAnswer.CARRIED

    def was_searched_recently(self, source_hash: str, tracker: str, days: int) -> bool:
        """Return ``True`` if the pair was searched within *days*.

        Args:
            source_hash: Torrent info-hash of the source (hex string).
            tracker: Tracker identifier string.
            days: Look-back window in calendar days (86400 seconds each).

        Returns:
            ``True`` if a row exists with ``searched_at >= cutoff``.
        """
        cutoff = time.time() - (days * 86400)
        self._conn.row_factory = sqlite3.Row
        row = self._conn.execute(
            """
            SELECT 1 FROM cross_seed_history
            WHERE source_hash = ? AND tracker = ? AND searched_at >= ?
            LIMIT 1
            """,
            (source_hash, tracker, cutoff),
        ).fetchone()
        return row is not None

    def last_searches(self) -> dict[str, float]:
        """Return when each source torrent was last searched, on any tracker.

        Returns:
            The epoch of the latest search by lower-case info-hash; a torrent never searched is absent.
        """
        rows = self._conn.execute(
            "SELECT lower(source_hash), MAX(searched_at) FROM cross_seed_history GROUP BY lower(source_hash)"
        ).fetchall()
        return {row[0]: row[1] for row in rows}

    def claim_search(self, max_per_day: int, delay_s: int, now: float) -> SearchClaim:
        """Claim one torrent's search against the daily quota and the delay.

        One write transaction over both, so of two processes claiming at once a
        single one goes.  A claim that goes counts one unit on the local
        calendar day of *now* and stamps the instant of the last search.

        Args:
            max_per_day: Maximum number of searches allowed per calendar day.
            delay_s: Minimum seconds between two searches.
            now: Unix epoch seconds of the claim.

        Returns:
            ``spent`` when the day has no unit left, else ``wait_s`` when the
            delay is still running, else a claim that goes.
        """
        today = date.fromtimestamp(now).isoformat()
        with self._write_tx(self._conn):
            used = self._conn.execute("SELECT count FROM cross_seed_quota WHERE date = ?", (today,)).fetchone()
            if used is not None and used[0] >= max_per_day:
                return SearchClaim(spent=True)
            last = self._conn.execute("SELECT last_search_at FROM cross_seed_clock WHERE id = 1").fetchone()
            if last is not None:
                wait_s = math.ceil(last[0] + delay_s - now)
                if wait_s > 0:
                    return SearchClaim(wait_s=wait_s)
            self._conn.execute(
                """
                INSERT INTO cross_seed_quota (date, count) VALUES (?, 1)
                ON CONFLICT(date) DO UPDATE SET count = count + 1
                """,
                (today,),
            )
            self._conn.execute(
                """
                INSERT INTO cross_seed_clock (id, last_search_at) VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET last_search_at = excluded.last_search_at
                """,
                (now,),
            )
        return SearchClaim()

    def daily_searches_remaining(self, max_per_day: int) -> int:
        """Return the remaining quota for today.

        Reads the ``cross_seed_quota`` row for the current local date
        (``YYYY-MM-DD``).  Returns ``max_per_day - used``, clamped to
        ``>= 0``.

        Args:
            max_per_day: Maximum number of searches allowed per calendar day.

        Returns:
            Remaining quota, never negative.
        """
        today = date.today().isoformat()
        self._conn.row_factory = sqlite3.Row
        row = self._conn.execute(
            "SELECT count FROM cross_seed_quota WHERE date = ?",
            (today,),
        ).fetchone()
        used = row["count"] if row is not None else 0
        return max(0, max_per_day - used)

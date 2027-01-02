"""``grab_cost`` and ``torrent_upload`` sub-stores (migration 054): the ratio module's own measures.

A grab's cost is written once, at the take, and never changed. A torrent's upload is kept after the torrent
left the client; its daily figures are pruned by age, so the tables stay bounded.

Reads are lock-free (WAL); writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from typing import Any, Final

from personalscraper.acquire.ratio_cost import (
    GrabCost,
    RatioCost,
    TorrentUpload,
    UploadPoint,
    UploadReading,
    local_day,
    next_reading,
)

#: How long a torrent's daily figures are kept: well past the period a recent yield is read over.
DAY_RETENTION_SECONDS: Final = 90 * 24 * 60 * 60

#: How long a torrent no sweep reads any more is kept: its yield is what a later decision is sized on.
GONE_RETENTION_SECONDS: Final = 730 * 24 * 60 * 60

#: The ``watch_state`` key migration 054 dates the recording of the costs by.
_SINCE_KEY: Final = "grab_cost_since"

#: The hashes asked per statement, under SQLite's parameter bound.
_CHUNK: Final = 500

_GRAB_COLUMNS: Final = "info_hash, taken_at, tracker, size_bytes, download_factor"

_UPLOAD_COLUMNS: Final = (
    "info_hash, name, tracker, size_bytes, added_at, counter_bytes, first_added_at, uploaded_bytes, sampled_at"
)


def _to_grab(row: Any) -> GrabCost:
    """Map a ``grab_cost`` row.

    Args:
        row: The row, its columns in :data:`_GRAB_COLUMNS`' order.

    Returns:
        The grab.
    """
    info_hash, taken_at, tracker, size_bytes, factor = row
    return GrabCost(info_hash, taken_at, tracker, RatioCost(size_bytes, factor))


def _to_upload(row: Any) -> TorrentUpload:
    """Map a ``torrent_upload`` row.

    Args:
        row: The row, its columns in :data:`_UPLOAD_COLUMNS`' order.

    Returns:
        What is kept of the torrent.
    """
    info_hash, name, tracker, size_bytes, added_at, counter, first_added_at, uploaded, sampled_at = row
    reading = UploadReading(info_hash, name, tracker, size_bytes, added_at, counter)
    return TorrentUpload(reading, first_added_at, uploaded, sampled_at)


class _GrabCostSubStore:
    """Writer + reader for the ``grab_cost`` table."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from :mod:`personalscraper.acquire.store`, passed
                as a callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def record(self, grab: GrabCost) -> None:
        """Keep what a grab cost; a grab recorded twice keeps its first figures.

        Args:
            grab: The grab.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                f"INSERT OR IGNORE INTO grab_cost ({_GRAB_COLUMNS}) VALUES (?, ?, ?, ?, ?)",  # noqa: S608 — constant columns
                (
                    grab.info_hash.lower(),
                    grab.taken_at,
                    grab.tracker,
                    grab.cost.size_bytes,
                    grab.cost.download_factor,
                ),
            )

    def by_hashes(self, info_hashes: Iterable[str]) -> dict[str, GrabCost]:
        """Read the last grab of each torrent asked.

        Args:
            info_hashes: The hashes, in any letter case.

        Returns:
            Lower-case hash to its latest grab; a hash no recorded grab took is absent.
        """
        asked = sorted({one.lower() for one in info_hashes})
        found: dict[str, GrabCost] = {}
        for start in range(0, len(asked), _CHUNK):
            chunk = asked[start : start + _CHUNK]
            marks = ", ".join("?" * len(chunk))
            rows = self._conn.execute(
                f"SELECT {_GRAB_COLUMNS} FROM grab_cost WHERE info_hash IN ({marks}) ORDER BY taken_at",  # noqa: S608 — constant columns, placeholders
                chunk,
            )
            found.update({grab.info_hash: grab for grab in map(_to_grab, rows)})
        return found

    def taken_since(self, start: int) -> list[GrabCost]:
        """Read the grabs taken from an instant on.

        Args:
            start: Unix epoch seconds; a grab at exactly this instant is read.

        Returns:
            The grabs, oldest first.
        """
        rows = self._conn.execute(
            f"SELECT {_GRAB_COLUMNS} FROM grab_cost WHERE taken_at >= ? ORDER BY taken_at, info_hash",  # noqa: S608 — constant columns
            (start,),
        )
        return [_to_grab(row) for row in rows]

    def recorded_since(self) -> int | None:
        """Say when this store started to record what its grabs cost.

        Returns:
            Unix epoch seconds, ``None`` when nothing dates it.
        """
        row = self._conn.execute("SELECT value FROM watch_state WHERE key = ?", (_SINCE_KEY,)).fetchone()
        return None if row is None else int(row[0])


class _TorrentUploadSubStore:
    """Writer + reader for the ``torrent_upload`` and ``torrent_upload_day`` tables."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from :mod:`personalscraper.acquire.store`, passed
                as a callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def sample(self, readings: Sequence[UploadReading], now: int) -> None:
        """Add one pass's readings, one figure per torrent and Paris day, and drop what is past its age.

        A second pass of the same day replaces the day's figure. Everything is one transaction.

        Args:
            readings: The complete torrents the client holds, in this instance's scope.
            now: Unix epoch seconds of the pass.
        """
        day = local_day(now).isoformat()
        with self._write_tx(self._conn):
            for reading in readings:
                row = self._conn.execute(
                    f"SELECT {_UPLOAD_COLUMNS} FROM torrent_upload WHERE info_hash = ?",  # noqa: S608 — constant columns
                    (reading.info_hash,),
                ).fetchone()
                self._keep(next_reading(None if row is None else _to_upload(row), reading, now), day)
            gone = now - GONE_RETENTION_SECONDS
            self._conn.execute("DELETE FROM torrent_upload_day WHERE sampled_at < ?", (now - DAY_RETENTION_SECONDS,))
            # Its days are long past their own age: none is left to orphan.
            self._conn.execute("DELETE FROM torrent_upload WHERE sampled_at < ?", (gone,))

    def _keep(self, kept: TorrentUpload, day: str) -> None:
        """Write one torrent's row and its day, inside the pass's transaction.

        Args:
            kept: What to keep of the torrent.
            day: The pass's Paris day, ``YYYY-MM-DD``.
        """
        read = kept.reading
        self._conn.execute(
            f"INSERT INTO torrent_upload ({_UPLOAD_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"  # noqa: S608 — constant columns
            " ON CONFLICT(info_hash) DO UPDATE SET name = excluded.name, tracker = excluded.tracker,"
            " size_bytes = excluded.size_bytes, added_at = excluded.added_at,"
            " counter_bytes = excluded.counter_bytes, first_added_at = excluded.first_added_at,"
            " uploaded_bytes = excluded.uploaded_bytes, sampled_at = excluded.sampled_at",
            (
                read.info_hash,
                read.name,
                read.tracker,
                read.size_bytes,
                read.added_at,
                read.counter_bytes,
                kept.first_added_at,
                kept.uploaded_bytes,
                kept.sampled_at,
            ),
        )
        self._conn.execute(
            "INSERT INTO torrent_upload_day (info_hash, day, sampled_at, uploaded_bytes) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(info_hash, day) DO UPDATE SET"
            " sampled_at = excluded.sampled_at, uploaded_bytes = excluded.uploaded_bytes",
            (read.info_hash, day, kept.sampled_at, kept.uploaded_bytes),
        )

    def all(self) -> list[tuple[TorrentUpload, list[UploadPoint]]]:
        """Read every torrent kept, with its daily figures.

        Returns:
            Each torrent and its days, oldest first; the torrents by hash.
        """
        days: dict[str, list[UploadPoint]] = {}
        for info_hash, at, uploaded in self._conn.execute(
            "SELECT info_hash, sampled_at, uploaded_bytes FROM torrent_upload_day ORDER BY info_hash, sampled_at"
        ):
            days.setdefault(info_hash, []).append(UploadPoint(at, uploaded))
        rows = self._conn.execute(
            f"SELECT {_UPLOAD_COLUMNS} FROM torrent_upload ORDER BY info_hash"  # noqa: S608 — constant columns
        )
        return [(kept, days.get(kept.reading.info_hash, [])) for kept in map(_to_upload, rows)]


class _RatioSubStore:
    """``ratio_pass`` and ``ratio_take``: RWK's last passes and what it added (migration 066)."""

    #: The passes kept; older ones are dropped at each write.
    KEPT: Final = 20
    #: How long a take stays, seconds: well past the day a tracker's batch counts.
    TAKES_KEPT_S: Final = 30 * 86400

    def __init__(
        self, conn: sqlite3.Connection, write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]]
    ) -> None:
        """Bind the sub-store to the shared connection.

        Args:
            conn: The store's connection.
            write_tx: The store's write transaction.
        """
        self._conn = conn
        self._write_tx = write_tx

    def save_pass(self, run_uid: str, started_at: int, body: str) -> None:
        """Write a pass, over its earlier state, and drop the passes beyond those kept.

        Args:
            run_uid: The request it ran under.
            started_at: When it started, Unix epoch seconds.
            body: The pass, JSON.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT INTO ratio_pass(run_uid, started_at, body) VALUES (?, ?, ?) "
                "ON CONFLICT(run_uid) DO UPDATE SET body = excluded.body",
                (run_uid, started_at, body),
            )
            self._conn.execute(
                "DELETE FROM ratio_pass WHERE run_uid NOT IN "
                "(SELECT run_uid FROM ratio_pass ORDER BY started_at DESC, rowid DESC LIMIT ?)",
                (self.KEPT,),
            )

    def last_pass(self) -> str | None:
        """Read the latest pass.

        Returns:
            Its JSON body, ``None`` when no pass is kept.
        """
        row = self._conn.execute("SELECT body FROM ratio_pass ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        return None if row is None else str(row[0])

    def record_take(self, info_hash: str, tracker: str, taken_at: int) -> None:
        """Keep one take.

        Args:
            info_hash: The torrent's info-hash.
            tracker: The tracker it came from.
            taken_at: When, Unix epoch seconds.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT OR REPLACE INTO ratio_take(info_hash, tracker, taken_at) VALUES (?, ?, ?)",
                (info_hash.lower(), tracker, taken_at),
            )
            self._conn.execute("DELETE FROM ratio_take WHERE taken_at < ?", (taken_at - self.TAKES_KEPT_S,))

    def forget_take(self, info_hash: str) -> None:
        """Drop the take of a torrent the client refused.

        Args:
            info_hash: The torrent's info-hash.
        """
        with self._write_tx(self._conn):
            self._conn.execute("DELETE FROM ratio_take WHERE info_hash = ?", (info_hash.lower(),))

    def taken_since(self, tracker: str, since: int) -> int:
        """Count the takes of a tracker since a moment.

        Args:
            tracker: The tracker.
            since: Unix epoch seconds; a take at that moment is left out.

        Returns:
            The count.
        """
        row = self._conn.execute(
            "SELECT COUNT(*) FROM ratio_take WHERE tracker = ? AND taken_at > ?", (tracker, since)
        ).fetchone()
        return int(row[0])

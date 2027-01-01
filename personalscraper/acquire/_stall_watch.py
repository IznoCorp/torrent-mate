"""Stall marks of grabbed torrents over the ``stall_watch`` table (row 647, audit A2).

One row per torrent hash read stalled or broken by the reswitch: the instant of the first such
reading and the progress the torrent had then. The reswitch switches a torrent only on a mark that
lasted with no progress gained; a torrent read healthy loses its mark, and so does a hash no
grabbed row holds any more.

Beside the marks, the instant of the last pass that read the client connected (row 717, R1), one key of
the ``watch_state`` key-value table: a mark counts only time such passes covered.

Beside it, the client's connected streak (row 732), two more keys: when a frequent reader of the client
(the supervisor's watch cadence) last read its connection, and since when every such read found it up. The
reswitch's own passes are too far apart to see an outage that began and ended between two of them.

Beside them, the downloads whose replacement the reswitch holds back (row 954, migration 046): one row per
hash with the cause, when the run began and when the cause was last read. A row stays until the download is
switched, moves, completes or leaves the client's list: a withholding dates the marks again, so the next pass
reads the same download merely stalled.

Reads are lock-free (WAL). Writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context
manager from :mod:`personalscraper.acquire.store`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass

#: The ``watch_state`` key of the last reswitch pass that read the client connected (row 717, R1).
_READ_PASS_KEY = "reswitch_read_pass_at"

#: The ``watch_state`` keys of the client's connected streak (row 732): the last read, and the streak's start.
_CONNECTION_READ_KEY = "client_connection_read_at"
_CONNECTED_SINCE_KEY = "client_connected_since"

#: The ``watch_state`` key of the gap the frequent reader declared with its last read (its cadence's).
_CONNECTION_GAP_KEY = "client_connection_read_gap_s"

#: The ``watch_state`` keys of the last bytes the frequent reader saw move, and of its last asked pass.
_MOVED_KEY = "client_bytes_moved_at"
_ASKED_KEY = "reswitch_asked_at"

#: The shortest « longest time between two reads of the connection that still makes one streak »: a few of
#: the supervisor's watch cycles at their default (60 s), so one slow cycle or a restart of the process does
#: not break it. A slower cadence widens it (:func:`connection_read_gap`).
CONNECTION_READ_GAP_S = 300

#: How many of the reader's cycles may pass between two reads of one streak.
_CONNECTION_GAP_CYCLES = 5


def connection_read_gap(cadence_s: float | None) -> int:
    """Return the longest time between two reads of one streak, for a reader of the given cadence.

    ``watch.poll_interval_s`` goes up to an hour: under a fixed gap of five minutes a slower reader's
    streak never carried, and every pass was withheld for ever.

    Args:
        cadence_s: Seconds between two reads of the connection, or ``None`` when not known.

    Returns:
        :data:`CONNECTION_READ_GAP_S`, or five cycles of the cadence when that is longer.
    """
    if cadence_s is None:
        return CONNECTION_READ_GAP_S
    return max(CONNECTION_READ_GAP_S, int(_CONNECTION_GAP_CYCLES * cadence_s))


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


@dataclass(frozen=True)
class ReplacementWithheld:
    """A grabbed download whose replacement the reswitch holds back (row 954).

    Attributes:
        info_hash: The torrent's info hash, lower-case.
        reason: The ``WithheldBecause`` code of the latest pass that held it back.
        since: Unix epoch seconds of the first pass that held it back, whatever the cause since.
        read_at: Unix epoch seconds of the latest pass that held it back: when ``reason`` was last read.
        progress: The progress (``0.0`` to ``1.0``) the download had when it was first held back.
    """

    info_hash: str
    reason: str
    since: int
    read_at: int
    progress: float

    def stands_at(self, progress: float) -> bool:
        """Tell whether the record still describes a download read at *progress*.

        A reader serves the record only while this holds. The pass that deletes the record of a download that
        finished or moved again may not have run yet (a record otherwise outlives the stall by a whole interval
        between two passes), so the live progress decides, by the pass's own rule.

        Args:
            progress: The download's live progress, ``0.0`` to ``1.0``.

        Returns:
            ``True`` while the download is incomplete and not beyond the progress it was held back at.
        """
        return progress < 1.0 and progress <= self.progress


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

    def restamp_all(self, stalled_since: int) -> None:
        """Date every mark *stalled_since*, its progress kept: time no pass could judge is no stall time (R1).

        Args:
            stalled_since: Unix epoch seconds of the pass.
        """
        with self._write_tx(self._conn):
            self._conn.execute("UPDATE stall_watch SET stalled_since = ?", (stalled_since,))

    def read_pass(self) -> int | None:
        """Return when a reswitch pass last read the client connected, or ``None`` when none is recorded.

        Returns:
            Unix epoch seconds, or ``None``.
        """
        row = self._conn.execute("SELECT value FROM watch_state WHERE key = ?", (_READ_PASS_KEY,)).fetchone()
        return int(row[0]) if row else None

    def record_read_pass(self, at: int) -> None:
        """Record that a reswitch pass read the client connected at *at*.

        Args:
            at: Unix epoch seconds of the pass.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT INTO watch_state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_READ_PASS_KEY, float(at)),
            )

    def _stamp(self, key: str, at: int) -> None:
        """Write the instant *at* under *key* of ``watch_state``."""
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT INTO watch_state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, float(at)),
            )

    def _stamped(self, key: str) -> int | None:
        """Read the instant under *key* of ``watch_state``, or ``None``."""
        row = self._conn.execute("SELECT value FROM watch_state WHERE key = ?", (key,)).fetchone()
        return int(row[0]) if row else None

    def record_moved(self, at: int) -> None:
        """Record that the frequent reader saw the client move bytes at *at*.

        Args:
            at: Unix epoch seconds of the read.
        """
        self._stamp(_MOVED_KEY, at)

    def moved_at(self) -> int | None:
        """Return when the frequent reader last saw the client move bytes, or ``None``.

        Returns:
            Unix epoch seconds, or ``None``.
        """
        return self._stamped(_MOVED_KEY)

    def record_asked(self, at: int) -> None:
        """Record that the frequent reader asked a pass at *at*.

        Args:
            at: Unix epoch seconds.
        """
        self._stamp(_ASKED_KEY, at)

    def asked_at(self) -> int | None:
        """Return when the frequent reader last asked a pass, or ``None``.

        Returns:
            Unix epoch seconds, or ``None``.
        """
        return self._stamped(_ASKED_KEY)

    def record_connection(self, at: int, up: bool, gap_s: int = CONNECTION_READ_GAP_S) -> None:
        """Record one read of the client's network connection by its frequent reader (row 732).

        A read that finds it up carries the streak on when the read before is no further than
        *gap_s*, and starts one otherwise; a read that does not (down, unreadable) ends it. The gap
        is recorded with the read, for the pass that judges whether the read is still a living one.

        Args:
            at: Unix epoch seconds of the read.
            up: Whether the connection was read up.
            gap_s: The longest time between two reads of one streak, from the reader's cadence
                (:func:`connection_read_gap`).
        """
        with self._write_tx(self._conn):
            state = dict(
                self._conn.execute(
                    "SELECT key, value FROM watch_state WHERE key IN (?, ?)",
                    (_CONNECTION_READ_KEY, _CONNECTED_SINCE_KEY),
                ).fetchall()
            )
            last, since = state.get(_CONNECTION_READ_KEY), state.get(_CONNECTED_SINCE_KEY)
            carried = since is not None and last is not None and 0 <= at - int(last) <= gap_s
            self._conn.execute(
                "INSERT INTO watch_state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_CONNECTION_READ_KEY, float(at)),
            )
            self._conn.execute(
                "INSERT INTO watch_state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_CONNECTION_GAP_KEY, float(gap_s)),
            )
            if not up:
                self._conn.execute("DELETE FROM watch_state WHERE key = ?", (_CONNECTED_SINCE_KEY,))
            elif not carried:
                self._conn.execute(
                    "INSERT INTO watch_state (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (_CONNECTED_SINCE_KEY, float(at)),
                )

    def connection_streak(self) -> tuple[int, int | None] | None:
        """Return the client's connected streak as its frequent reader recorded it (row 732).

        Returns:
            ``(last read, start of the streak)`` in Unix epoch seconds, the start ``None`` when the
            last read did not find the connection up; ``None`` when no reader ever recorded one.
        """
        state = dict(
            self._conn.execute(
                "SELECT key, value FROM watch_state WHERE key IN (?, ?)",
                (_CONNECTION_READ_KEY, _CONNECTED_SINCE_KEY),
            ).fetchall()
        )
        last, since = state.get(_CONNECTION_READ_KEY), state.get(_CONNECTED_SINCE_KEY)
        if last is None:
            return None
        return int(last), (int(since) if since is not None else None)

    def connection_read_gap(self) -> int:
        """Return the gap the frequent reader declared with its last read of the connection.

        Returns:
            Seconds; :data:`CONNECTION_READ_GAP_S` when no read recorded one.
        """
        row = self._conn.execute("SELECT value FROM watch_state WHERE key = ?", (_CONNECTION_GAP_KEY,)).fetchone()
        return int(row[0]) if row is not None else CONNECTION_READ_GAP_S

    def settle_withheld(
        self,
        reason: str | None,
        standing: Mapping[str, float],
        dead: Collection[str],
        now: int,
        left: Mapping[str, str] | None = None,
    ) -> None:
        """Settle the downloads held back after a pass, in ONE transaction (row 954).

        A row stays while its download is still read stalled or broken, with no progress beyond what it had when
        first held back: a pass that judges and reads it so changes nothing of it. A row whose download is not
        among *standing* leaves (switched, moving, complete, gone from the client). A pass that holds back
        (*reason*) dates every row left with its cause and writes a row for each of *dead* that has none, since
        now. The delete and the writes touch this table alone, and a reader never sees it emptied between them.

        Args:
            reason: The ``WithheldBecause`` code of the pass, ``None`` when it held nothing back.
            standing: Lower-case hash → progress, of every download this pass read incomplete and not healthy.
            dead: Lower-case hashes this pass judged dead (read before a withholding dates the marks again).
            now: Unix epoch seconds of the pass.
            left: Lower-case hash → the cause of its own, for each download a pass that judged left in
                place though dead (its size, or the folder it writes to, the client does not say): written
                like a withholding, for that download alone.
        """
        with self._write_tx(self._conn):
            rows = {row[0]: row[1] for row in self._conn.execute("SELECT info_hash, progress FROM reswitch_withheld")}
            for info_hash, held_at in rows.items():
                if info_hash not in standing or standing[info_hash] > held_at:
                    self._conn.execute("DELETE FROM reswitch_withheld WHERE info_hash = ?", (info_hash,))
            for info_hash in standing:
                cause = reason if reason is not None else (left or {}).get(info_hash)
                if cause is None:
                    continue
                if info_hash in rows and standing[info_hash] <= rows[info_hash]:
                    self._conn.execute(
                        "UPDATE reswitch_withheld SET reason = ?, read_at = ? WHERE info_hash = ?",
                        (cause, now, info_hash),
                    )
                elif info_hash in dead:
                    self._conn.execute(
                        "INSERT OR REPLACE INTO reswitch_withheld (info_hash, reason, since, read_at, progress) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (info_hash, cause, now, now, standing[info_hash]),
                    )

    def withheld(self, info_hashes: Collection[str]) -> dict[str, ReplacementWithheld]:
        """Read which of *info_hashes* the last pass held the replacement of back.

        The caller keeps to what it serves: a record left behind for a download that finished or whose grab is
        gone is the caller's to leave out (the pass that would clear it may not have run).

        Args:
            info_hashes: The hashes asked, in any letter case.

        Returns:
            Lower-case hash → its record; a hash held back by no pass is absent.
        """
        asked = {h.lower() for h in info_hashes}
        if not asked:
            return {}
        rows = self._conn.execute("SELECT info_hash, reason, since, read_at, progress FROM reswitch_withheld")
        return {
            row[0]: ReplacementWithheld(
                info_hash=row[0], reason=row[1], since=int(row[2]), read_at=int(row[3]), progress=float(row[4])
            )
            for row in rows
            if row[0] in asked
        }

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


__all__ = ["ReplacementWithheld", "StallMark"]

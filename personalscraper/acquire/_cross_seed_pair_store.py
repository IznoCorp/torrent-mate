"""``cross_seed_pair`` + ``cross_seed_exclusion`` sub-store (migration 031).

What is known of each (origin torrent, other tracker) and what the engine must leave alone. This module
only stores: what to write is decided by its callers.

Lives in its own module to keep ``store.py`` from growing — same pattern as ``_cross_seed_store.py``.
Reads are lock-free (WAL); writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager.
Every hash is written and looked up in lower case.
"""

from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Callable, Collection, Sequence
from contextlib import AbstractContextManager
from typing import cast

from personalscraper.acquire.domain import (
    CrossSeedOutcome,
    CrossSeedPair,
    CrossSeedPairState,
    CrossSeedReason,
    CrossSeedStopCause,
    CrossSeedUploadIssue,
    CrossSeedVia,
    CrossSeedWrite,
)

_PAIR_COLUMNS = (
    "source_hash, tracker, state, reason, candidate, via, at, stopped_at, stop_cause, entry_hash, "
    "attempt_hash, attempt_at, absent_since, tracker_reason, upload_issue, adopted"
)


def _row_to_pair(row: sqlite3.Row | tuple[object, ...]) -> CrossSeedPair:
    """Map a ``cross_seed_pair`` row (selected as :data:`_PAIR_COLUMNS`) to its value object.

    Args:
        row: The row, columns in the order of :data:`_PAIR_COLUMNS`.

    Returns:
        The frozen :class:`CrossSeedPair`.
    """
    return CrossSeedPair(
        source_hash=cast(str, row[0]),
        tracker=cast(str, row[1]),
        state=cast("CrossSeedPairState | None", row[2]),
        reason=cast("CrossSeedReason | None", row[3]),
        candidate=cast("str | None", row[4]),
        via=cast("CrossSeedVia | None", row[5]),
        at=cast("float | None", row[6]),
        stopped_at=cast("float | None", row[7]),
        stop_cause=cast("CrossSeedStopCause | None", row[8]),
        entry_hash=cast("str | None", row[9]),
        attempt_hash=cast("str | None", row[10]),
        attempt_at=cast("float | None", row[11]),
        absent_since=cast("float | None", row[12]),
        tracker_reason=cast("str | None", row[13]),
        upload_issue=cast("CrossSeedUploadIssue | None", row[14]),
        adopted=bool(row[15]),
    )


class _CrossSeedPairSubStore:
    """Writer + reader for the ``cross_seed_pair`` and ``cross_seed_exclusion`` tables."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from
                :mod:`personalscraper.acquire.store`, passed as a callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def _select(self, where: str, params: tuple[object, ...] = ()) -> list[CrossSeedPair]:
        """Return the pairs matching *where*, by origin then tracker.

        Args:
            where: A constant SQL clause of this module, empty for every row.
            params: The clause's bound values.

        Returns:
            The matching pairs.
        """
        rows = self._conn.execute(
            f"SELECT {_PAIR_COLUMNS} FROM cross_seed_pair {where} ORDER BY source_hash, tracker",  # noqa: S608
            params,
        ).fetchall()
        return [_row_to_pair(row) for row in rows]

    def get(self, source_hash: str, tracker: str) -> CrossSeedPair | None:
        """Return one pair.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.

        Returns:
            The pair, ``None`` when nothing was ever written of it.
        """
        pairs = self._select("WHERE source_hash = ? AND tracker = ?", (source_hash.lower(), tracker))
        return pairs[0] if pairs else None

    def of_source(self, source_hash: str) -> list[CrossSeedPair]:
        """Return the stored pairs of one origin.

        Args:
            source_hash: The origin's info-hash.

        Returns:
            Its pairs, by tracker.
        """
        return self._select("WHERE source_hash = ?", (source_hash.lower(),))

    def of_tracker(self, tracker: str) -> list[CrossSeedPair]:
        """Return the stored pairs towards one tracker.

        Args:
            tracker: The other tracker.

        Returns:
            Its pairs, by origin.
        """
        return self._select("WHERE tracker = ?", (tracker,))

    def by_entry(self, entry_hash: str) -> list[CrossSeedPair]:
        """Return the pairs whose cross-seed is this client entry.

        Args:
            entry_hash: The entry's info-hash.

        Returns:
            The pairs naming it, empty when it is no pair's entry.
        """
        return self._select("WHERE entry_hash = ?", (entry_hash.lower(),))

    def all(self) -> list[CrossSeedPair]:
        """Return every stored pair.

        Returns:
            The pairs, by origin then tracker.
        """
        return self._select("")

    def begin_attempt(self, source_hash: str, tracker: str, attempt_hash: str, at: float) -> bool:
        """Claim an injection before it is sent.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
            attempt_hash: The info-hash about to be injected.
            at: When the attempt begins.

        Returns:
            ``False``, writing nothing, when the pair is ``active`` (a second release of the tracker would
            leave its entry running unnamed), or an attempt is already open on this pair or on this hash.
        """
        source, attempt = source_hash.lower(), attempt_hash.lower()
        with self._write_tx(self._conn):
            held = self._conn.execute(
                "SELECT 1 FROM cross_seed_pair WHERE attempt_hash = ? "
                "OR (source_hash = ? AND tracker = ? AND (attempt_hash IS NOT NULL OR state = 'active')) LIMIT 1",
                (attempt, source, tracker),
            ).fetchone()
            if held is not None:
                return False
            self._conn.execute(
                """
                INSERT INTO cross_seed_pair (source_hash, tracker, attempt_hash, attempt_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(source_hash, tracker) DO UPDATE SET
                    attempt_hash = excluded.attempt_hash,
                    attempt_at = excluded.attempt_at
                """,
                (source, tracker, attempt, at),
            )
        return True

    def clear_attempt(self, source_hash: str, tracker: str) -> None:
        """Drop the open attempt of a pair that ends without an outcome.

        A pair that had nothing but the attempt is removed: it was never searched to an end.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
        """
        key = (source_hash.lower(), tracker)
        with self._write_tx(self._conn):
            self._conn.execute(
                "DELETE FROM cross_seed_pair WHERE source_hash = ? AND tracker = ? AND state IS NULL", key
            )
            self._conn.execute(
                "UPDATE cross_seed_pair SET attempt_hash = NULL, attempt_at = NULL "
                "WHERE source_hash = ? AND tracker = ?",
                key,
            )

    def open_attempts(self) -> list[CrossSeedPair]:
        """Return the pairs with an injection in progress, or left by a killed process.

        Returns:
            The pairs holding an ``attempt_hash``.
        """
        return self._select("WHERE attempt_hash IS NOT NULL")

    def write_outcome(
        self,
        source_hash: str,
        tracker: str,
        *,
        state: CrossSeedOutcome,
        at: float,
        reason: CrossSeedReason | None = None,
        candidate: str | None = None,
        via: CrossSeedVia | None = None,
        entry_hash: str | None = None,
        tracker_reason: str | None = None,
        upload_issue: CrossSeedUploadIssue | None = None,
        keep_claim: bool = False,
        failures: Collection[str] = (),
        adopted: bool = False,
    ) -> CrossSeedWrite:
        """Write what an attempt on a pair ended in, replacing the whole earlier row.

        The open attempt is closed with it, so a caller :meth:`begin_attempt` refused writes no outcome
        for that pair: one that claimed none passes *keep_claim*, which also keeps a running pair from a
        pass that started before it ran.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
            state: ``active``, ``error`` or ``noMatch``.
            at: When the state was taken.
            reason: The code of a failure or a mismatch.
            candidate: The candidate's release name.
            via: How the pair got there.
            entry_hash: The cross-seed's own client entry, on ``active``.
            tracker_reason: The tracker's words on a refused publication, already bounded and cleaned.
            upload_issue: Why TorrentMate sent nothing.
            keep_claim: Write nothing when the pair is active, or an attempt is open on it, whoever holds it.
            failures: The reason codes that are a failure.
            adopted: The entry was already in the client, not injected by the engine.

        Returns:
            ``HELD`` when *keep_claim* left the pair as it was; ``ENTERED_FAILURE`` when *reason* is one of
            *failures* and the replaced row was not in one; ``WRITTEN`` otherwise.
        """
        source = source_hash.lower()
        entry = entry_hash.lower() if entry_hash is not None else None
        with self._write_tx(self._conn):
            if keep_claim:
                claimed = self._conn.execute(
                    "SELECT 1 FROM cross_seed_pair WHERE source_hash = ? AND tracker = ? "
                    "AND (state = 'active' OR attempt_hash IS NOT NULL)",
                    (source, tracker),
                ).fetchone()
                if claimed is not None:
                    return CrossSeedWrite.HELD
            written = CrossSeedWrite.WRITTEN
            if reason in failures:
                # Read in the write's own transaction: of two processes failing a pair, one enters it.
                before = self._conn.execute(
                    "SELECT state, reason FROM cross_seed_pair WHERE source_hash = ? AND tracker = ?",
                    (source, tracker),
                ).fetchone()
                if before is None or before[0] != "error" or before[1] not in failures:
                    written = CrossSeedWrite.ENTERED_FAILURE
            self._conn.execute(
                f"INSERT OR REPLACE INTO cross_seed_pair ({_PAIR_COLUMNS}) "  # noqa: S608
                "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, NULL, NULL, NULL, ?, ?, ?)",
                (source, tracker, state, reason, candidate, via, at, entry, tracker_reason, upload_issue, adopted),
            )
        return written

    def stop(self, source_hash: str, tracker: str, cause: CrossSeedStopCause, at: float) -> bool:
        """Mark a running pair stopped: it holds no entry and no attempt any more.

        The injection's instant, candidate and origin are kept. A pair whose draft is open is left: its
        attempt is the draft's entry, which only the person's own gesture removes.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
            cause: Why it stopped.
            at: When it stopped.

        Returns:
            ``True`` when this call stopped it; ``False`` when the pair is neither active nor being
            attempted, so an earlier stop keeps its cause and date, or holds an open draft.
        """
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                "UPDATE cross_seed_pair SET state = 'stopped', stop_cause = ?, stopped_at = ?, "
                "entry_hash = NULL, attempt_hash = NULL, attempt_at = NULL, absent_since = NULL "
                "WHERE source_hash = ? AND tracker = ? AND (state = 'active' OR attempt_hash IS NOT NULL) "
                "AND NOT EXISTS (SELECT 1 FROM cross_seed_publication d "
                "WHERE d.source_hash = cross_seed_pair.source_hash AND d.tracker = cross_seed_pair.tracker "
                "AND d.state IN ('draft', 'draft_missing'))",
                (cause, at, source_hash.lower(), tracker),
            )
        return cursor.rowcount == 1

    def mark_absent(self, source_hash: str, tracker: str, seen_at: float) -> bool:
        """Record the first pass that did not find a running pair's entry in the client.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
            seen_at: When that pass ran.

        Returns:
            ``True`` when this call marked it; ``False`` when the pair is not active or already marked.
        """
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                "UPDATE cross_seed_pair SET absent_since = ? "
                "WHERE source_hash = ? AND tracker = ? AND state = 'active' AND absent_since IS NULL",
                (seen_at, source_hash.lower(), tracker),
            )
        return cursor.rowcount == 1

    def clear_absent(self, source_hash: str, tracker: str) -> None:
        """Forget a pair's absence.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "UPDATE cross_seed_pair SET absent_since = NULL WHERE source_hash = ? AND tracker = ?",
                (source_hash.lower(), tracker),
            )

    def exclude_pair(self, source_hash: str, tracker: str) -> None:
        """Exclude one pair from the engine's passes; excluding it again changes nothing.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT OR IGNORE INTO cross_seed_exclusion (scope, key, tracker, excluded_at) "
                "VALUES ('pair', ?, ?, ?)",
                (source_hash.lower(), tracker, time.time()),
            )

    def exclude_title(self, keys: Sequence[str]) -> None:
        """Exclude a title, one row per key.

        The rows of one exclusion share one ``excluded_at``, which no other title bears. Keys that
        overlap exclusions already written join them into one, so one undo removes it all.

        Args:
            keys: The title's keys (:func:`~personalscraper.acquire._title_keys.title_keys`).
        """
        if not keys:
            return
        marks = ", ".join("?" for _ in keys)
        with self._write_tx(self._conn):
            held = [
                row[0]
                for row in self._conn.execute(
                    f"SELECT DISTINCT excluded_at FROM cross_seed_exclusion "  # noqa: S608
                    f"WHERE scope = 'title' AND key IN ({marks}) ORDER BY excluded_at",
                    tuple(keys),
                )
            ]
            if held:
                stamp = held[0]
                self._conn.executemany(
                    "UPDATE cross_seed_exclusion SET excluded_at = ? WHERE scope = 'title' AND excluded_at = ?",
                    [(stamp, other) for other in held[1:]],
                )
            else:
                latest = self._conn.execute(
                    "SELECT MAX(excluded_at) FROM cross_seed_exclusion WHERE scope = 'title'"
                ).fetchone()[0]
                # A clock that has not moved (or went back) must not merge two titles into one.
                stamp = time.time() if latest is None else max(time.time(), math.nextafter(latest, math.inf))
            self._conn.executemany(
                "INSERT OR IGNORE INTO cross_seed_exclusion (scope, key, tracker, excluded_at) "
                "VALUES ('title', ?, '', ?)",
                [(key, stamp) for key in keys],
            )

    def undo_pair(self, source_hash: str, tracker: str) -> None:
        """Lift one pair's exclusion; the title's, if any, stays.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "DELETE FROM cross_seed_exclusion WHERE scope = 'pair' AND key = ? AND tracker = ?",
                (source_hash.lower(), tracker),
            )

    def undo_title(self, keys: Sequence[str]) -> None:
        """Lift every title exclusion any of *keys* belongs to, with all its rows.

        Args:
            keys: The keys of one of the title's torrents.
        """
        if not keys:
            return
        marks = ", ".join("?" for _ in keys)
        with self._write_tx(self._conn):
            self._conn.execute(
                "DELETE FROM cross_seed_exclusion WHERE scope = 'title' AND excluded_at IN "  # noqa: S608
                f"(SELECT excluded_at FROM cross_seed_exclusion WHERE scope = 'title' AND key IN ({marks}))",
                tuple(keys),
            )

    def is_excluded(self, source_hash: str, tracker: str, keys: Sequence[str]) -> bool:
        """Whether the engine must leave this pair alone.

        Args:
            source_hash: The origin's info-hash.
            tracker: The other tracker.
            keys: The origin's title keys.

        Returns:
            ``True`` when the pair is excluded, or its title by any of *keys*.
        """
        marks = ", ".join("?" for _ in keys)
        row = self._conn.execute(
            "SELECT 1 FROM cross_seed_exclusion WHERE (scope = 'pair' AND key = ? AND tracker = ?) "  # noqa: S608
            f"OR (scope = 'title' AND key IN ({marks})) LIMIT 1",
            (source_hash.lower(), tracker, *keys),
        ).fetchone()
        return row is not None

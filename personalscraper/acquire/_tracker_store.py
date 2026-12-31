"""``tracker_observation`` (with ``tracker_day``) and ``tracker_health`` sub-stores (migrations 029, 053 and 065).

The account's figures as each tracker published them, and the outcome of every real call into a
tracker (DESIGN §§ 2.2, 2.4). This module only stores: the writers that decide WHAT to record (the
stats poll, the health recorder) arrive in later phases.

Lives in its own module to keep ``store.py`` from growing — same pattern as ``_suggestion_store.py``.
Reads are lock-free (WAL); writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from typing import cast

from personalscraper.acquire.domain import (
    TRACKER_FAILURE_AUTH,
    TrackerDay,
    TrackerDisabledReason,
    TrackerHealthRow,
    TrackerObservation,
)

_OBSERVATION_COLUMNS = (
    "tracker, observed_at, uploaded_bytes, downloaded_bytes, ratio, ratio_infinite, bonus, hnr_count, "
    "bonus_per_hour, bonus_earned"
)

_DAY_COLUMNS = (
    "tracker, day, first_at, last_at, uploaded_bytes, downloaded_bytes, uploaded_delta, downloaded_delta, "
    "from_start, restarted"
)

_HEALTH_COLUMNS = (
    "tracker, reachable, unreachable_since, last_ok_at, last_failure_at, failure_kind, auth_failures, "
    "first_auth_failure_at, disabled_reason, disabled_message, disabled_since, ratio_alerted_at, updated_at, "
    "stats_refusal"
)


def _row_to_observation(row: sqlite3.Row | tuple[object, ...]) -> TrackerObservation:
    """Map a ``tracker_observation`` row (selected as :data:`_OBSERVATION_COLUMNS`) to its value object.

    Args:
        row: The row, columns in the order of :data:`_OBSERVATION_COLUMNS`.

    Returns:
        The frozen :class:`TrackerObservation`.
    """
    return TrackerObservation(
        tracker=cast(str, row[0]),
        observed_at=cast(int, row[1]),
        uploaded_bytes=cast(int, row[2]),
        downloaded_bytes=cast(int, row[3]),
        ratio=cast("float | None", row[4]),
        ratio_infinite=bool(row[5]),
        bonus=cast("float | None", row[6]),
        hnr_count=cast("int | None", row[7]),
        bonus_per_hour=cast("float | None", row[8]),
        bonus_earned=cast("float | None", row[9]),
    )


def _row_to_health(row: sqlite3.Row | tuple[object, ...]) -> TrackerHealthRow:
    """Map a ``tracker_health`` row (selected as :data:`_HEALTH_COLUMNS`) to its value object.

    Args:
        row: The row, columns in the order of :data:`_HEALTH_COLUMNS`.

    Returns:
        The frozen :class:`TrackerHealthRow`.
    """
    return TrackerHealthRow(
        tracker=cast(str, row[0]),
        reachable=bool(row[1]),
        unreachable_since=cast("int | None", row[2]),
        last_ok_at=cast("int | None", row[3]),
        last_failure_at=cast("int | None", row[4]),
        failure_kind=cast("str | None", row[5]),
        auth_failures=cast(int, row[6]),
        first_auth_failure_at=cast("int | None", row[7]),
        disabled_reason=cast("TrackerDisabledReason | None", row[8]),
        disabled_message=cast("str | None", row[9]),
        disabled_since=cast("int | None", row[10]),
        ratio_alerted_at=cast("int | None", row[11]),
        updated_at=cast(int, row[12]),
        stats_refusal=cast("str | None", row[13]),
    )


def _row_to_day(row: sqlite3.Row | tuple[object, ...]) -> TrackerDay:
    """Map a ``tracker_day`` row (selected as :data:`_DAY_COLUMNS`) to its value object.

    Args:
        row: The row, columns in the order of :data:`_DAY_COLUMNS`.

    Returns:
        The frozen :class:`TrackerDay`.
    """
    return TrackerDay(
        tracker=cast(str, row[0]),
        day=cast(str, row[1]),
        first_at=cast(int, row[2]),
        last_at=cast(int, row[3]),
        uploaded_bytes=cast(int, row[4]),
        downloaded_bytes=cast(int, row[5]),
        uploaded_delta=cast("int | None", row[6]),
        downloaded_delta=cast("int | None", row[7]),
        from_start=bool(row[8]),
        restarted=bool(row[9]),
    )


class _TrackerObservationSubStore:
    """Writer + reader for the ``tracker_observation`` table, and for ``tracker_day``, its readings by day."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from :mod:`personalscraper.acquire.store`
                (BEGIN IMMEDIATE serialisation), passed as a callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def append(self, observation: TrackerObservation) -> None:
        """Record one reading; a second reading of the same tracker at the same instant replaces the first.

        Args:
            observation: The reading to persist.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                f"INSERT OR REPLACE INTO tracker_observation ({_OBSERVATION_COLUMNS}) "  # noqa: S608 — constant column list
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    observation.tracker,
                    observation.observed_at,
                    observation.uploaded_bytes,
                    observation.downloaded_bytes,
                    observation.ratio,
                    1 if observation.ratio_infinite else 0,
                    observation.bonus,
                    observation.hnr_count,
                    observation.bonus_per_hour,
                    observation.bonus_earned,
                ),
            )

    def latest(self, tracker: str) -> TrackerObservation | None:
        """Return the tracker's newest reading.

        Args:
            tracker: The tracker's name.

        Returns:
            The newest :class:`TrackerObservation`, ``None`` when the tracker was never read.
        """
        row = self._conn.execute(
            f"SELECT {_OBSERVATION_COLUMNS} FROM tracker_observation "  # noqa: S608 — constant column list
            "WHERE tracker = ? ORDER BY observed_at DESC LIMIT 1",
            (tracker,),
        ).fetchone()
        return _row_to_observation(row) if row is not None else None

    def newest_before(self, tracker: str, observed_at: int) -> TrackerObservation | None:
        """Return the tracker's newest reading made at or before an instant (the trend's comparison point).

        Args:
            tracker: The tracker's name.
            observed_at: The instant, unix epoch seconds; a reading at exactly this instant counts.

        Returns:
            The newest :class:`TrackerObservation` with ``observed_at`` ≤ the instant, ``None`` when
            every reading is later (or there is none).
        """
        row = self._conn.execute(
            f"SELECT {_OBSERVATION_COLUMNS} FROM tracker_observation "  # noqa: S608 — constant column list
            "WHERE tracker = ? AND observed_at <= ? ORDER BY observed_at DESC LIMIT 1",
            (tracker, observed_at),
        ).fetchone()
        return _row_to_observation(row) if row is not None else None

    def prune_before(self, observed_at: int) -> int:
        """Delete the readings of every tracker made strictly before an instant.

        Args:
            observed_at: The cut-off, unix epoch seconds; a reading at exactly this instant stays.

        Returns:
            The number of rows deleted.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute("DELETE FROM tracker_observation WHERE observed_at < ?", (observed_at,))
            return cur.rowcount

    def readings_from(self, tracker: str, observed_at: int) -> list[TrackerObservation]:
        """Return a tracker's readings made at or after an instant.

        Args:
            tracker: The tracker's name.
            observed_at: The instant, unix epoch seconds; a reading at exactly this instant counts.

        Returns:
            The readings, oldest first.
        """
        rows = self._conn.execute(
            f"SELECT {_OBSERVATION_COLUMNS} FROM tracker_observation "  # noqa: S608 — constant column list
            "WHERE tracker = ? AND observed_at >= ? ORDER BY observed_at",
            (tracker, observed_at),
        ).fetchall()
        return [_row_to_observation(row) for row in rows]

    def trackers(self) -> list[str]:
        """Return the trackers that hold a reading.

        Returns:
            Their names, sorted.
        """
        rows = self._conn.execute("SELECT DISTINCT tracker FROM tracker_observation ORDER BY tracker").fetchall()
        return [cast(str, row[0]) for row in rows]

    def days(self, tracker: str, since: str) -> list[TrackerDay]:
        """Return a tracker's kept days (``tracker_day``) from a day on.

        Args:
            tracker: The tracker's name.
            since: The first day wanted, ``YYYY-MM-DD``.

        Returns:
            The days, oldest first.
        """
        rows = self._conn.execute(
            f"SELECT {_DAY_COLUMNS} FROM tracker_day "  # noqa: S608 — constant column list
            "WHERE tracker = ? AND day >= ? ORDER BY day",
            (tracker, since),
        ).fetchall()
        return [_row_to_day(row) for row in rows]

    def last_day(self, tracker: str) -> TrackerDay | None:
        """Return a tracker's newest kept day.

        Args:
            tracker: The tracker's name.

        Returns:
            The day, ``None`` when none was kept.
        """
        row = self._conn.execute(
            f"SELECT {_DAY_COLUMNS} FROM tracker_day "  # noqa: S608 — constant column list
            "WHERE tracker = ? ORDER BY day DESC LIMIT 1",
            (tracker,),
        ).fetchone()
        return _row_to_day(row) if row is not None else None

    def keep_days(self, days: Iterable[TrackerDay]) -> None:
        """Write days in one transaction, each replacing the row of its tracker and day.

        Args:
            days: The days to keep.
        """
        with self._write_tx(self._conn):
            self._conn.executemany(
                f"INSERT OR REPLACE INTO tracker_day ({_DAY_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",  # noqa: S608 — constant column list
                [
                    (
                        day.tracker,
                        day.day,
                        day.first_at,
                        day.last_at,
                        day.uploaded_bytes,
                        day.downloaded_bytes,
                        day.uploaded_delta,
                        day.downloaded_delta,
                        int(day.from_start),
                        int(day.restarted),
                    )
                    for day in days
                ],
            )


class _TrackerHealthSubStore:
    """Writer + reader for the ``tracker_health`` table.

    One row per tracker, made by the first write that names it. Every write is a single upsert, so a
    write never loses what an earlier one recorded.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from :mod:`personalscraper.acquire.store`
                (BEGIN IMMEDIATE serialisation), passed as a callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def get(self, tracker: str) -> TrackerHealthRow | None:
        """Return what was recorded of a tracker's health.

        Args:
            tracker: The tracker's name.

        Returns:
            The :class:`TrackerHealthRow`, ``None`` when nothing was recorded for the tracker.
        """
        row = self._conn.execute(
            f"SELECT {_HEALTH_COLUMNS} FROM tracker_health WHERE tracker = ?",  # noqa: S608 — constant column list
            (tracker,),
        ).fetchone()
        return _row_to_health(row) if row is not None else None

    def record_ok(self, tracker: str, at: int) -> None:
        """Record a call the tracker answered: it is reachable, its run of refusals ends.

        The last failure (its date and kind) stays as history; a disabled state is left to :meth:`lift`.

        Args:
            tracker: The tracker's name.
            at: Unix epoch seconds of the call.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                """
                INSERT INTO tracker_health (tracker, reachable, last_ok_at, updated_at)
                VALUES (?, 1, ?, ?)
                ON CONFLICT(tracker) DO UPDATE SET
                  reachable = 1,
                  unreachable_since = NULL,
                  last_ok_at = excluded.last_ok_at,
                  auth_failures = 0,
                  first_auth_failure_at = NULL,
                  updated_at = excluded.updated_at
                """,
                (tracker, at, at),
            )

    def record_failure(self, tracker: str, at: int, kind: str, *, answered: bool) -> None:
        """Record a call that failed.

        An unanswered failure (circuit open, timeout, ≥ 500) makes the tracker unreachable, dated from
        the first of the run. An answered one (a refusal of the identifier, an error body) proves the
        tracker is up: it is reachable. A failure of kind :data:`TRACKER_FAILURE_AUTH` also counts as one
        more consecutive refusal, the first dated.

        Args:
            tracker: The tracker's name.
            at: Unix epoch seconds of the call.
            kind: What failed (``"auth"``, ``"circuit"``, ``"timeout"``, ``"api"``…).
            answered: Whether the tracker answered the call (with an error). Required, with no default: a
                refusal of the identifier is an answer, and a caller that forgot to say so would record the
                tracker as unreachable.
        """
        is_auth = kind == TRACKER_FAILURE_AUTH
        with self._write_tx(self._conn):
            self._conn.execute(
                """
                INSERT INTO tracker_health
                  (tracker, reachable, unreachable_since, last_failure_at, failure_kind,
                   auth_failures, first_auth_failure_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tracker) DO UPDATE SET
                  reachable = excluded.reachable,
                  unreachable_since = CASE
                    WHEN excluded.reachable = 1 THEN NULL
                    ELSE COALESCE(tracker_health.unreachable_since, excluded.unreachable_since)
                  END,
                  last_failure_at = excluded.last_failure_at,
                  failure_kind = excluded.failure_kind,
                  auth_failures = tracker_health.auth_failures + excluded.auth_failures,
                  first_auth_failure_at = COALESCE(
                    tracker_health.first_auth_failure_at, excluded.first_auth_failure_at
                  ),
                  updated_at = excluded.updated_at
                """,
                (
                    tracker,
                    1 if answered else 0,
                    None if answered else at,
                    at,
                    kind,
                    1 if is_auth else 0,
                    at if is_auth else None,
                    at,
                ),
            )

    def record_stats_refusal(self, tracker: str, at: int, kind: str | None) -> None:
        """Record what the last account read came to: the kind it failed with, ``None`` when it gave figures.

        Only the account read's own outcome: reachability, the run of refusals and the last failure are other
        calls' (:meth:`record_ok`, :meth:`record_failure`), which a refused read leaves to the call that judges
        the key.

        Args:
            tracker: The tracker's name.
            at: Unix epoch seconds of the read.
            kind: ``"scope"`` (the key lacks the right to the statistics), ``"auth"``, ``"api"``, ``"circuit"``,
                ``"timeout"``…; ``None`` when the read gave figures.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                """
                INSERT INTO tracker_health (tracker, stats_refusal, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(tracker) DO UPDATE SET
                  stats_refusal = excluded.stats_refusal,
                  updated_at = excluded.updated_at
                """,
                (tracker, kind, at),
            )

    def disable(self, tracker: str, reason: TrackerDisabledReason, message: str, at: int) -> bool:
        """Switch a tracker off for a failure; a tracker already disabled keeps its first reason and date.

        Args:
            tracker: The tracker's name.
            reason: ``"identifierRefused"`` or ``"unreachable"``.
            message: The engine's message for the switch-off.
            at: Unix epoch seconds.

        Returns:
            ``True`` when the tracker was switched off by this call (the moment to emit the event once),
            ``False`` when it already was.

        Raises:
            sqlite3.IntegrityError: If *reason* is not one the table accepts.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                INSERT INTO tracker_health (tracker, disabled_reason, disabled_message, disabled_since, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(tracker) DO UPDATE SET
                  disabled_reason = excluded.disabled_reason,
                  disabled_message = excluded.disabled_message,
                  disabled_since = excluded.disabled_since,
                  updated_at = excluded.updated_at
                WHERE tracker_health.disabled_reason IS NULL
                """,
                (tracker, reason, message, at, at),
            )
            return cur.rowcount > 0

    def lift(self, tracker: str, at: int) -> bool:
        """Lift a tracker's switch-off and forget its run of refusals, so it is not disabled again at once.

        Args:
            tracker: The tracker's name.
            at: Unix epoch seconds.

        Returns:
            ``True`` when the tracker was disabled and is no longer (the moment to emit the event),
            ``False`` when there was nothing to lift (nothing is written).
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                UPDATE tracker_health
                SET disabled_reason = NULL, disabled_message = NULL, disabled_since = NULL,
                    auth_failures = 0, first_auth_failure_at = NULL, updated_at = ?
                WHERE tracker = ? AND disabled_reason IS NOT NULL
                """,
                (at, tracker),
            )
            return cur.rowcount > 0

    def mark_alerted(self, tracker: str, at: int) -> None:
        """Date the ratio alert, so it is sent once until the ratio recovers.

        Args:
            tracker: The tracker's name.
            at: Unix epoch seconds the alert was sent.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                """
                INSERT INTO tracker_health (tracker, ratio_alerted_at, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(tracker) DO UPDATE SET
                  ratio_alerted_at = excluded.ratio_alerted_at,
                  updated_at = excluded.updated_at
                """,
                (tracker, at, at),
            )

    def clear_alerted(self, tracker: str, at: int) -> None:
        """Forget the ratio alert: the ratio recovered, the next breach alerts again. Creates no row.

        Args:
            tracker: The tracker's name.
            at: Unix epoch seconds.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "UPDATE tracker_health SET ratio_alerted_at = NULL, updated_at = ? "
                "WHERE tracker = ? AND ratio_alerted_at IS NOT NULL",
                (at, tracker),
            )

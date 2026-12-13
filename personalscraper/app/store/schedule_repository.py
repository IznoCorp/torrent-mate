"""Where each scheduled job stands, in ``app.db`` — one ``schedule_state`` row per job.

The connection is in autocommit mode (``isolation_level=None``): a single statement commits on
its own, and a service that needs several calls to be one act wraps them in
:meth:`~personalscraper.app.store.store.AppStore.immediate` — the boundary of a job and the ask
made for it are written together.

The connection is shared by several threads: every public method holds the store's lock.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from typing import Any, Final

from personalscraper.app.supervisor.ids import RunUid
from personalscraper.core.sqlite import serialised

_COLUMNS: Final = "job, last_boundary, last_asked_at, last_uid"


@dataclass(frozen=True)
class ScheduleState:
    """Where one scheduled job stands.

    Attributes:
        job: The job's id.
        last_boundary: The last boundary of its cadence that was handled (epoch).
        last_asked_at: When a pass of it was last asked (epoch); ``None`` before any.
        last_uid: The request of that ask; ``None`` before any.
    """

    job: str
    last_boundary: float
    last_asked_at: float | None = None
    last_uid: RunUid | None = None


def _state(row: tuple[Any, ...]) -> ScheduleState:
    """Build a state from a ``schedule_state`` row selected with ``_COLUMNS``.

    Args:
        row: The row.

    Returns:
        The state.
    """
    job, last_boundary, last_asked_at, last_uid = row
    return ScheduleState(
        job=str(job),
        last_boundary=float(last_boundary),
        last_asked_at=None if last_asked_at is None else float(last_asked_at),
        last_uid=None if last_uid is None else RunUid(str(last_uid)),
    )


class ScheduleRepository:
    """The ``schedule_state`` rows over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's); a lock of
                its own when ``conn`` is this repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def get(self, job: str) -> ScheduleState | None:
        """Where one job stands.

        Args:
            job: The job's id.

        Returns:
            Its state, or ``None`` when none was saved.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM schedule_state WHERE job = ?",  # noqa: S608 — fixed columns
            (job,),
        ).fetchone()
        return None if row is None else _state(row)

    @serialised
    def all(self) -> tuple[ScheduleState, ...]:
        """Every job with a state, by job id.

        Returns:
            The states.
        """
        rows = self._conn.execute(f"SELECT {_COLUMNS} FROM schedule_state ORDER BY job").fetchall()  # noqa: S608 — fixed columns
        return tuple(_state(row) for row in rows)

    @serialised
    def save(self, state: ScheduleState) -> None:
        """Store a job's state, replacing the one it had.

        Args:
            state: The state.
        """
        self._conn.execute(
            f"INSERT INTO schedule_state ({_COLUMNS}) VALUES (?, ?, ?, ?) ON CONFLICT (job) DO UPDATE SET"  # noqa: S608 — fixed columns
            " last_boundary = excluded.last_boundary, last_asked_at = excluded.last_asked_at,"
            " last_uid = excluded.last_uid",
            (state.job, state.last_boundary, state.last_asked_at, state.last_uid),
        )

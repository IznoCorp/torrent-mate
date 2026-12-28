"""Where the filing in progress stands, in ``app.db`` — one ``filing_progress`` row per dispatch that copies.

Two sides. :class:`AppFilingBoard` is the board a dispatch is handed
(:func:`personalscraper.dispatch.filing_progress.reporting_filings`): it writes from the worker's process, one
short connection per report, since the copy's reader reports from a thread of its own.
:class:`FilingRepository` is what the reads ask, over the store's shared connection.

A row outlives the worker killed under it, so a read never trusts one alone: a tunnel's counts only while
that tunnel runs its dispatch, and a pipeline run's only when it was written since that run began.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import astuple, fields, replace
from pathlib import Path
from typing import Any, Final

from personalscraper.core.app_store import connect_for_write
from personalscraper.core.sqlite import serialised
from personalscraper.dispatch.filing_progress import FilingProgress, FilingState

__all__ = ["RUN_OWNER", "AppFilingBoard", "FilingRepository"]

#: The owner of a pipeline run's filings: the run excludes every other writer, so one row is enough.
RUN_OWNER: Final = "run"

_COLUMNS: Final = tuple(field.name for field in fields(FilingProgress))


class AppFilingBoard:
    """The board of one dispatch, over the environment's ``app.db``."""

    def __init__(self, app_db: Path, owner: str) -> None:
        """Name the store and whose dispatch it is; nothing is opened.

        Args:
            app_db: The ``app`` store's file.
            owner: The tunnel's id, or :data:`RUN_OWNER`.
        """
        self._app_db = app_db
        self._owner = owner

    def write(self, progress: FilingProgress) -> None:
        """Keep a report in place of the one before.

        Args:
            progress: Where the filing stands.

        Raises:
            sqlite3.Error: The store refused the write.
        """
        marks = ", ".join("?" for _ in _COLUMNS)
        with closing(connect_for_write(self._app_db)) as conn:
            conn.execute(
                f"INSERT OR REPLACE INTO filing_progress (owner, updated_at, {', '.join(_COLUMNS)})"  # noqa: S608 — fixed names
                f" VALUES (?, ?, {marks})",
                (self._owner, time.time(), *astuple(progress)),
            )

    def clear(self) -> None:
        """Forget the report.

        Raises:
            sqlite3.Error: The store refused the write.
        """
        with closing(connect_for_write(self._app_db)) as conn:
            conn.execute("DELETE FROM filing_progress WHERE owner = ?", (self._owner,))


def _progress(row: tuple[Any, ...]) -> FilingProgress:
    """Build a report from its row, in :data:`_COLUMNS` order.

    Args:
        row: The row.

    Returns:
        The report.
    """
    values = dict(zip(_COLUMNS, row, strict=True))
    return FilingProgress(**{**values, "state": FilingState(values["state"])})


class FilingRepository:
    """The ``filing_progress`` rows over one ``app.db`` connection it is GIVEN; it opens nothing."""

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
    def of_tunnels(self) -> dict[str, FilingProgress]:
        """Read the filing of every tunnel on its dispatch, a waiting one with its rank at its disk.

        Returns:
            The reports by tunnel id. A waiting one's ``position`` counts the filings that reached that disk
            before it, the one that copies included, and ``queue_length`` all of them.
        """
        rows = self._conn.execute(
            f"SELECT filing.owner, {', '.join(f'filing.{name}' for name in _COLUMNS)}"  # noqa: S608 — fixed names
            " FROM filing_progress AS filing JOIN tunnel ON tunnel.id = filing.owner"
            " WHERE tunnel.state = 'running' AND tunnel.rung = 'dispatch' ORDER BY filing.arrived_at, filing.owner"
        ).fetchall()
        found = {str(owner): _progress(tuple(row)) for owner, *row in rows}
        ranked: dict[str, FilingProgress] = {}
        for owner, one in found.items():
            if one.state is FilingState.WAITING:
                at_disk = [other for other, filing in found.items() if filing.disk == one.disk]
                # The one that holds the disk is before every one that waits, whenever each arrived.
                at_disk.sort(key=lambda other: found[other].state is FilingState.WAITING)
                one = replace(one, position=at_disk.index(owner) + 1, queue_length=len(at_disk))
            ranked[owner] = one
        return ranked

    @serialised
    def of_run(self, started_at: float) -> FilingProgress | None:
        """Read what the running pipeline run is filing.

        Args:
            started_at: When that run began, epoch seconds: an older row is another run's.

        Returns:
            Its report; ``None`` while it files nothing.
        """
        row = self._conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM filing_progress WHERE owner = ? AND updated_at >= ?",  # noqa: S608 — idem
            (RUN_OWNER, started_at),
        ).fetchone()
        return None if row is None else _progress(row)

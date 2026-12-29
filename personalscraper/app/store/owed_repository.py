"""What each filed medium still misses and when it is tried again, in ``app.db`` (migrations 045 and 047)."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Collection
from dataclasses import dataclass

from personalscraper.core.sqlite import serialised

__all__ = ["ClosedLane", "OwedRepository", "OwedRow"]

_COLUMNS = "medium, kind, since, backlog, cause, detail, attempts, last_try, next_try, failing_since, progress"


@dataclass(frozen=True, slots=True)
class OwedRow:
    """One thing a medium misses.

    Attributes:
        medium: Its key, ``"<movie|tvshow>:<provider>:<id>"``.
        kind: What it misses.
        since: Since when that is known, epoch seconds.
        backlog: It was found long after its filing: caught up slowly.
        cause: Why the last try gave nothing (``app.owed.model.Cause``); ``None`` before the first.
        detail: The last try's own words, technical.
        attempts: How many tries were spent.
        last_try: When the last one was.
        next_try: When the next one is; ``None`` when none is left.
        failing_since: Since when every try failed; ``None`` when the last one found that nothing exists.
        progress: Where a try that goes on over several passes stopped, in its kind's own words.
    """

    medium: str
    kind: str
    since: float
    backlog: bool = False
    cause: str | None = None
    detail: str | None = None
    attempts: int = 0
    last_try: float | None = None
    next_try: float | None = None
    failing_since: float | None = None
    progress: str | None = None


@dataclass(frozen=True, slots=True)
class ClosedLane:
    """A source that refuses this machine: every medium waiting on it waits.

    Attributes:
        lane: The source.
        refused_since: Since when it refuses.
        refusals: How many times in a row.
        closed_until: From when a pass asks it again.
        detail: Its last words.
    """

    lane: str
    refused_since: float
    refusals: int
    closed_until: float
    detail: str | None = None


def _row(raw: tuple[object, ...]) -> OwedRow:
    """Read one row.

    Args:
        raw: Its columns, in the order of the table.

    Returns:
        It.
    """
    medium, kind, since, backlog, *rest = raw
    return OwedRow(str(medium), str(kind), float(since), bool(backlog), *rest)  # type: ignore[arg-type]


class OwedRepository:
    """The tables over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it; a lock of its own when ``conn`` is this
                repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def rows(self, media: Collection[str] | None = None) -> list[OwedRow]:
        """Read what is owed.

        Args:
            media: The keys of one medium; ``None`` reads everything.

        Returns:
            The rows: what is newly filed first, then by the date of the next try.
        """
        where, keys = "", tuple(media or ())
        if media is not None:
            where = f" WHERE medium IN ({', '.join('?' for _ in keys) or 'NULL'})"
        return [
            _row(raw)
            for raw in self._conn.execute(
                f"SELECT {_COLUMNS} FROM owed{where} ORDER BY next_try IS NULL, backlog, next_try, medium",  # noqa: S608 — the module's own columns and marks
                keys,
            )
        ]

    @serialised
    def save(self, row: OwedRow) -> None:
        """Write a row whole.

        Args:
            row: It.
        """
        self._conn.execute(
            f"INSERT OR REPLACE INTO owed ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",  # noqa: S608 — the module's own columns
            (
                row.medium,
                row.kind,
                row.since,
                int(row.backlog),
                row.cause,
                row.detail,
                row.attempts,
                row.last_try,
                row.next_try,
                row.failing_since,
                row.progress,
            ),
        )

    @serialised
    def forget(self, medium: str, kind: str) -> None:
        """Drop a row: the medium misses it no more, or is gone.

        Args:
            medium: The medium's key.
            kind: What it missed.
        """
        self._conn.execute("DELETE FROM owed WHERE medium = ? AND kind = ?", (medium, kind))

    @serialised
    def lanes(self) -> dict[str, ClosedLane]:
        """Read the sources that refused, one whose wait is over included.

        Returns:
            Them, by name.
        """
        return {
            str(raw[0]): ClosedLane(*raw)
            for raw in self._conn.execute("SELECT lane, refused_since, refusals, closed_until, detail FROM owed_lane")
        }

    @serialised
    def close_lane(self, lane: ClosedLane) -> None:
        """Remember that a source refuses.

        Args:
            lane: It.
        """
        self._conn.execute(
            "INSERT OR REPLACE INTO owed_lane (lane, refused_since, refusals, closed_until, detail)"
            " VALUES (?, ?, ?, ?, ?)",
            (lane.lane, lane.refused_since, lane.refusals, lane.closed_until, lane.detail),
        )

    @serialised
    def open_lane(self, lane: str) -> None:
        """Remember that a source answers again.

        Args:
            lane: It.
        """
        self._conn.execute("DELETE FROM owed_lane WHERE lane = ?", (lane,))

    @serialised
    def looked_at(self, kind: str) -> float | None:
        """When the whole library was last looked at for a kind.

        Args:
            kind: It.

        Returns:
            The epoch; ``None`` when never.
        """
        raw = self._conn.execute("SELECT looked_at FROM owed_look WHERE kind = ?", (kind,)).fetchone()
        return None if raw is None else float(raw[0])

    @serialised
    def looked(self, kind: str, now: float) -> None:
        """Remember that the whole library was looked at for a kind.

        Args:
            kind: It.
            now: When.
        """
        self._conn.execute("INSERT OR REPLACE INTO owed_look (kind, looked_at) VALUES (?, ?)", (kind, now))

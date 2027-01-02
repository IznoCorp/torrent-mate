"""What the passes printed: the heavy part of the history, and the only one that leaves.

A successful pass keeps its text for :data:`PRINTED_KEPT_S`, then its line alone. Any other keeps it for good, one that
left items in error included: it says what went wrong.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Final

from personalscraper.app.history.run_reader import went_whole
from personalscraper.core.run_history_port import RUN_SUCCESS
from personalscraper.core.sqlite import serialised

#: How long the text of a successful pass is kept after its end, in seconds.
PRINTED_KEPT_S: Final = 90 * 86_400.0

#: How many passes one statement empties: a pass's text weighs up to 64 KiB, and a writer waits for the statement.
_AT_ONCE: Final = 200

#: The passes recorded as successes, ended before an instant, whose text is still there, after a given one.
_RECORDED: Final = (
    "SELECT id, outcome, steps_json FROM pipeline_run"
    " WHERE id > ? AND outcome = ? AND ended_at < ? AND output_tail IS NOT NULL ORDER BY id LIMIT ?"
)


def text_left(outcome: str | None, ended_at: float | None, output_tail: str | None, now: float) -> bool:
    """Say whether a pass's text was removed for its age.

    Args:
        outcome: How it is shown to have ended.
        ended_at: When, in epoch seconds.
        output_tail: The text it has.
        now: The epoch.

    Returns:
        ``True`` for a successful pass with no text, ended that long ago.
    """
    return output_tail is None and outcome == RUN_SUCCESS and ended_at is not None and now - ended_at > PRINTED_KEPT_S


class PrintedText:
    """The printed texts over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's).
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    def old(self, before: float) -> int:
        """Count the successful passes that ended before an instant and still have their text.

        Args:
            before: The instant, in epoch seconds.

        Returns:
            How many.
        """
        return self._walk(before, forget=False)

    def forget(self, before: float) -> int:
        """Remove those texts, a few at a time; the passes stay.

        Args:
            before: The instant, in epoch seconds.

        Returns:
            How many.
        """
        return self._walk(before, forget=True)

    def _walk(self, before: float, *, forget: bool) -> int:
        """Go through them a few at a time.

        Args:
            before: The instant.
            forget: Whether their text is removed.

        Returns:
            How many there were.
        """
        total, after = 0, 0
        while True:
            last, found = self._some(before, after, forget=forget)
            if last is None:
                return total
            total, after = total + found, last

    @serialised
    def _some(self, before: float, after: int, *, forget: bool) -> tuple[int | None, int]:
        """Judge a few passes as the history shows them: a recorded success with items in error is none.

        Args:
            before: The instant.
            after: The id they come after.
            forget: Whether the text of the successful ones is removed.

        Returns:
            The last id read, ``None`` when none was left; how many were successful.
        """
        read = self._conn.execute(_RECORDED, (after, RUN_SUCCESS, before, _AT_ONCE)).fetchall()
        if not read:
            return None, 0
        whole = [int(run_id) for run_id, outcome, steps_json in read if went_whole(outcome, steps_json)]
        if forget and whole:
            marks = ",".join("?" * len(whole))
            self._conn.execute(
                f"UPDATE pipeline_run SET output_tail = NULL WHERE id IN ({marks})",  # noqa: S608 — marks alone
                whole,
            )
        return int(read[-1][0]), len(whole)

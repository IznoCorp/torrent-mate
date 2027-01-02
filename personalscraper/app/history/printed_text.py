"""What the passes printed: the heavy part of the history, and the only one that leaves.

A successful pass keeps its text for :data:`PRINTED_KEPT_S`, then its line alone. Any other keeps it for good: it says
what went wrong.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Final

from personalscraper.core.sqlite import serialised

#: How long the text of a successful pass is kept after its end, in seconds.
PRINTED_KEPT_S: Final = 90 * 86_400.0

#: How a pass that did all it was asked ends, in its row.
OUTCOME_SUCCESS: Final = "success"

#: How many passes one statement empties: a pass's text weighs up to 64 KiB, and a writer waits for the statement.
_AT_ONCE: Final = 200

#: The texts that leave: of the successful passes ended before an instant.
_OLD: Final = "outcome = ? AND ended_at < ? AND output_tail IS NOT NULL"


def text_left(outcome: str | None, ended_at: float | None, output_tail: str | None, now: float) -> bool:
    """Say whether a pass's text was removed for its age.

    Args:
        outcome: How it ended.
        ended_at: When, in epoch seconds.
        output_tail: The text it has.
        now: The epoch.

    Returns:
        ``True`` for a successful pass with no text, ended that long ago.
    """
    return (
        output_tail is None and outcome == OUTCOME_SUCCESS and ended_at is not None and now - ended_at > PRINTED_KEPT_S
    )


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

    @serialised
    def old(self, before: float) -> int:
        """Count the successful passes that ended before an instant and still have their text.

        Args:
            before: The instant, in epoch seconds.

        Returns:
            How many.
        """
        found = self._conn.execute(
            f"SELECT COUNT(*) FROM pipeline_run WHERE {_OLD}",  # noqa: S608 — fixed text
            (OUTCOME_SUCCESS, before),
        ).fetchone()
        return int(found[0])

    def forget(self, before: float) -> int:
        """Remove those texts, a few at a time; the passes stay.

        Args:
            before: The instant, in epoch seconds.

        Returns:
            How many.
        """
        total = 0
        while emptied := self._forget_some(before):
            total += emptied
        return total

    @serialised
    def _forget_some(self, before: float) -> int:
        """Remove the texts of a few passes.

        Args:
            before: The instant.

        Returns:
            How many.
        """
        return self._conn.execute(
            f"UPDATE pipeline_run SET output_tail = NULL WHERE id IN (SELECT id FROM pipeline_run WHERE {_OLD} LIMIT ?)",  # noqa: S608, E501
            (OUTCOME_SUCCESS, before, _AT_ONCE),
        ).rowcount

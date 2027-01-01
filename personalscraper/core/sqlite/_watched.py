"""A connection that says when SQLite finds its database damaged, whoever then catches the error.

A file is checked whole only once per process (:mod:`._checked`), so the damage it takes while the process runs
is learnt from the errors SQLite raises. They are read here, where they are raised: a fail-soft reader that
drops the error has said it all the same.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from typing import Any

from personalscraper.core.sqlite._open import _CORRUPT_SIGNALS
from personalscraper.logger import get_logger

log = get_logger("core.sqlite.watched")

#: Called when a damaged database is met; :mod:`._checked` forgets its checks here.
ON_DAMAGE: list[Callable[[], None]] = []


def _note(failure: sqlite3.DatabaseError) -> None:
    """Tell the listeners when a failure says the database is damaged.

    It moves and rebuilds nothing.

    Args:
        failure: What SQLite raised.
    """
    if any(signal in str(failure).lower() for signal in _CORRUPT_SIGNALS):
        log.error("core.sqlite.watched.damaged_while_running", error=str(failure))
        for listener in ON_DAMAGE:
            listener()


class _WatchedCursor(sqlite3.Cursor):
    """A cursor that notes the damage its statements and reads meet."""

    def execute(self, sql: str, parameters: Any = ()) -> _WatchedCursor:
        """See :meth:`sqlite3.Cursor.execute`."""
        try:
            super().execute(sql, parameters)
        except sqlite3.DatabaseError as exc:
            _note(exc)
            raise
        return self

    def executemany(self, sql: str, parameters: Any) -> _WatchedCursor:
        """See :meth:`sqlite3.Cursor.executemany`."""
        try:
            super().executemany(sql, parameters)
        except sqlite3.DatabaseError as exc:
            _note(exc)
            raise
        return self

    def executescript(self, sql_script: str) -> _WatchedCursor:
        """See :meth:`sqlite3.Cursor.executescript`."""
        try:
            super().executescript(sql_script)
        except sqlite3.DatabaseError as exc:
            _note(exc)
            raise
        return self

    def fetchone(self) -> Any:
        """See :meth:`sqlite3.Cursor.fetchone`."""
        try:
            return super().fetchone()
        except sqlite3.DatabaseError as exc:
            _note(exc)
            raise

    def fetchmany(self, size: int | None = None) -> list[Any]:
        """See :meth:`sqlite3.Cursor.fetchmany`."""
        try:
            return super().fetchmany(self.arraysize if size is None else size)
        except sqlite3.DatabaseError as exc:
            _note(exc)
            raise

    def fetchall(self) -> list[Any]:
        """See :meth:`sqlite3.Cursor.fetchall`."""
        try:
            return super().fetchall()
        except sqlite3.DatabaseError as exc:
            _note(exc)
            raise

    def __iter__(self) -> Iterator[Any]:  # type: ignore[override]
        """Yield the rows, read by a C iterator so that a row costs what it did.

        Yields:
            Each row left.
        """
        try:
            yield from iter(super().fetchone, None)
        except sqlite3.DatabaseError as exc:
            _note(exc)
            raise


class WatchedConnection(sqlite3.Connection):
    """A connection whose cursors note the damage they meet.

    ``Connection.execute`` and its siblings build a plain cursor in C, so each goes through :meth:`cursor` here.
    """

    def cursor(self, factory: Any = _WatchedCursor) -> Any:
        """See :meth:`sqlite3.Connection.cursor`."""
        return super().cursor(factory)

    def execute(self, sql: str, parameters: Any = ()) -> Any:
        """See :meth:`sqlite3.Connection.execute`."""
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql: str, parameters: Any) -> Any:
        """See :meth:`sqlite3.Connection.executemany`."""
        return self.cursor().executemany(sql, parameters)

    def executescript(self, sql_script: str) -> Any:
        """See :meth:`sqlite3.Connection.executescript`."""
        return self.cursor().executescript(sql_script)

    def commit(self) -> None:
        """See :meth:`sqlite3.Connection.commit`."""
        try:
            super().commit()
        except sqlite3.DatabaseError as exc:
            _note(exc)
            raise

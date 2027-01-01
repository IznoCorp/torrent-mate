"""Open a store, checked once per process and per file as it stands (SSOT).

The whole opening — the cross-process ``db_lock``, ``integrity_check``, ``foreign_key_check`` and the migration
check — costs seconds under concurrent readers, and says nothing new about a file this process has already
checked. Later openings of that same file only connect, with the same pragmas.

"The same file" is its identity (device, inode, and birth time where the system gives one), the migrations
directory, and the schema version it was left at: a file replaced, restored, quarantined, deleted or migrated by
another checkout is checked whole again. What damage the file takes in place while the process runs is raised by
SQLite on the damaged page; :func:`note_failure` then forgets every check, and the next opening refuses and
quarantines as a first one does.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from personalscraper.core.sqlite._lock import db_lock
from personalscraper.core.sqlite._migrate import apply_migrations
from personalscraper.core.sqlite._open import _CORRUPT_SIGNALS, OpenDbErrorFactories, open_db
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.logger import get_logger

log = get_logger("core.sqlite.checked")

_Key = tuple[str, str]
_Identity = tuple[int, int, float]

#: By database path and migrations directory: the file that was checked, and the version it was left at.
_CHECKED: dict[_Key, tuple[_Identity, int]] = {}
#: One lock a key, so that a second thread waits for the first check instead of running its own.
_GATES: dict[_Key, threading.Lock] = {}
_GATES_LOCK = threading.Lock()


def _reset() -> None:
    """Forget everything in a forked child: it checks for itself, and holds no lock a parent's thread took."""
    global _GATES_LOCK
    _CHECKED.clear()
    _GATES.clear()
    _GATES_LOCK = threading.Lock()


os.register_at_fork(after_in_child=_reset)


def open_checked(
    path: Path,
    *,
    migrations_dir: Path,
    lock_timeout: float,
    lock_error: Callable[[int], BaseException] | None = None,
    errors: OpenDbErrorFactories | None = None,
    migration_error: Callable[[int], BaseException] | None = None,
    guard: Callable[[], None] | None = None,
) -> sqlite3.Connection:
    """Open *path*, checking and migrating it only if this process has not yet done so for the file as it stands.

    Nothing is remembered of an opening that failed.

    Args:
        path: The database file.
        migrations_dir: Its ``*.sql`` scripts.
        lock_timeout: Seconds to wait for the cross-process lock of a whole opening.
        lock_error: Builds the refusal of a lock not taken (:func:`~personalscraper.core.sqlite._lock.db_lock`).
        errors: The rich exceptions of :func:`~personalscraper.core.sqlite._open.open_db`.
        migration_error: Builds the refusal of a failed script.
        guard: Refuses the store by raising; run at EVERY opening, and again under the lock of a whole one.

    Returns:
        A new connection, the pragmas applied; the caller closes it.

    Raises:
        SqliteLockError: The lock of a whole opening was not taken in time.
        SqliteCorruptError: The file is malformed; it was quarantined.
        SqliteFKOrphansError: A whole opening found foreign-key orphans.
        SqliteMigrationError: A pending script failed.
        SqliteSchemaNewerError: The store is newer than the code.
    """
    if guard is not None:
        guard()
    key = (os.path.abspath(path), str(migrations_dir))
    conn = _connect_checked(key)
    if conn is not None:
        return conn
    with _GATES_LOCK:
        gate = _GATES.setdefault(key, threading.Lock())
    with gate:
        conn = _connect_checked(key)
        if conn is not None:
            return conn
        _CHECKED.pop(key, None)
        path.parent.mkdir(parents=True, exist_ok=True)
        with db_lock(path, timeout=lock_timeout, error_factory=lock_error):
            if guard is not None:
                guard()
            conn = open_db(path, errors=errors)
            apply_migrations(conn, migrations_dir, error_factory=migration_error)
            identity = _identity(key[0])
            if identity is not None:
                _CHECKED[key] = (identity, conn.execute("PRAGMA user_version").fetchone()[0])
        return conn


def _identity(path: str) -> _Identity | None:
    """Tell which file stands at *path*.

    Args:
        path: The database file.

    Returns:
        Its device, inode and birth time (``0.0`` where the system gives none); ``None`` when there is none.
    """
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_dev, found.st_ino, float(getattr(found, "st_birthtime", 0.0))


def _connect_checked(key: _Key) -> sqlite3.Connection | None:
    """Connect to a file already checked, never creating one.

    Args:
        key: The database path and its migrations directory.

    Returns:
        The connection; ``None`` when a whole opening is owed: never checked, another file, another schema
        version, or a connection that failed (the whole opening then says why, and quarantines as ever).
    """
    held = _CHECKED.get(key)
    if held is None:
        return None
    identity, version = held
    if _identity(key[0]) != identity:
        return None
    try:
        conn = sqlite3.connect(
            f"{Path(key[0]).as_uri()}?mode=rw", uri=True, isolation_level=None, check_same_thread=False
        )
    except sqlite3.Error:
        return None
    try:
        apply_pragmas(conn)
        if conn.execute("PRAGMA user_version").fetchone()[0] == version:
            return conn
    except sqlite3.Error:
        pass
    except BaseException:
        conn.close()
        raise
    conn.close()
    return None


def forget_checked() -> None:
    """Forget every check: the next opening of each store is a whole one."""
    _CHECKED.clear()


def note_failure(failure: BaseException) -> None:
    """Forget every check when a failure, or what caused it, says a database is damaged.

    It moves and rebuilds nothing: the next opening checks the file, and refuses and quarantines it only if the
    check finds it so.

    Args:
        failure: What was raised.
    """
    seen: set[int] = set()
    current: BaseException | None = failure
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, sqlite3.DatabaseError) and any(s in str(current).lower() for s in _CORRUPT_SIGNALS):
            log.error("core.sqlite.checked.damaged_while_running", error=str(current))
            forget_checked()
            return
        current = current.__cause__ or current.__context__

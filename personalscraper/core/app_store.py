"""How the engine reaches ``app.db`` without importing the application layer.

The run history, the scraping decisions and the destructive journal live in the environment's ``app``
store (``app/store/migrations/026_history_decisions_journal.sql``). The engine writes them from
processes that never build the application layer (a direct CLI step, a scraper run, a dispatch): each
of its writers opens the file with :func:`connect_for_write`, which brings a missing or older store
to the head of its scripts first, under the same short ``db_lock`` the :class:`AppStore` takes around
open + migrate, so the two never migrate at once.

Nothing here imports ``personalscraper.app``: the scripts' folder is located by path.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Final

from personalscraper.core.sqlite import (
    apply_migrations,
    connect_read_only,
    db_lock,
    open_db,
    refuse_newer_schema,
)
from personalscraper.core.sqlite._migrate import _migration_version
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.core.sqlite.errors import SqliteLockError
from personalscraper.logger import get_logger

log = get_logger("core.app_store")

#: The folder of the ``app`` store's migration scripts (the application layer's, located by path).
APP_MIGRATIONS_DIR: Final = Path(__file__).resolve().parent.parent / "app" / "store" / "migrations"

#: Generous wait for the BRIEF open + migrate lock: several short-lived processes (a CLI step, the
#: supervisor, the web) may open the store at the same moment on a first boot.
_MIGRATION_LOCK_TIMEOUT_S: Final = 10.0

#: Stores this process failed to ensure: reported once, then every write skips silently.
_UNENSURABLE: set[Path] = set()

#: Stores this process found at the head of the scripts (or brought there): not probed again.
_AT_HEAD: set[Path] = set()


class AppStoreUnavailable(sqlite3.OperationalError):
    """The ``app`` store does not exist and could not be brought to the current schema.

    A :class:`sqlite3.OperationalError`, so a writer that maps the store's failures (fail-loud) or logs them
    (fail-soft) meets it as it meets a store that cannot be opened.
    """


def _head() -> int:
    """Return the number of the newest ``app`` migration script.

    Returns:
        The highest script number of :data:`APP_MIGRATIONS_DIR`.
    """
    return max((_migration_version(p) for p in APP_MIGRATIONS_DIR.glob("*.sql") if p.is_file()), default=0)


def _at_head(db_path: Path) -> bool:
    """Tell whether an existing store already sits at the newest script, without writing.

    Args:
        db_path: The ``app`` store's file.

    Returns:
        ``True`` only when the file exists and its ``PRAGMA user_version`` is the head; ``False`` for a
        missing, older or unreadable store.

    Raises:
        SqliteSchemaNewerError: The store is newer than the code: refused on this read-only probe.
        AppStoreUnavailable: The file is no database (it is left untouched).
    """
    if not db_path.exists():
        return False
    try:
        conn = connect_read_only(db_path)
    except sqlite3.OperationalError:
        return False  # busy or not yet readable: the migration lock decides
    except sqlite3.DatabaseError as exc:
        raise _not_a_store(db_path, exc) from exc
    try:
        refuse_newer_schema(conn, APP_MIGRATIONS_DIR)
        version: int = conn.execute("PRAGMA user_version").fetchone()[0]
        return version == _head()
    except sqlite3.OperationalError:
        return False
    except sqlite3.DatabaseError as exc:
        raise _not_a_store(db_path, exc) from exc
    finally:
        conn.close()


def _not_a_store(db_path: Path, cause: sqlite3.Error) -> AppStoreUnavailable:
    """Name the refusal of a file that is no database: it is left where it is, never quarantined by a writer.

    Moving the operator's ``app.db`` aside is the application's decision at its own boot, not an engine
    writer's on a failed write.

    Args:
        db_path: The file.
        cause: What SQLite said.

    Returns:
        The error to raise.
    """
    return AppStoreUnavailable(f"{db_path} is not a readable app store: {cause}")


def _require_path(db_path: object) -> None:
    """Refuse anything but a path before a lock or a file is made out of it.

    A configuration double hands a mock where a path is expected; its text would otherwise name a lock
    file and a database in the working directory.

    Args:
        db_path: What was given as the store's file.

    Raises:
        AppStoreUnavailable: *db_path* is not a :class:`~pathlib.Path`.
    """
    if not isinstance(db_path, Path):
        raise AppStoreUnavailable(f"the app store's file is not a path: {type(db_path).__name__}")


def ensure_app_schema(db_path: Path) -> None:
    """Migrate the ``app`` store to the head of its scripts, creating it when it does not exist.

    A store already at head is a no-op that takes no lock and writes nothing; one newer than this code
    is refused by the same read-only probe. Otherwise the brief ``db_lock`` spans open + migrate, and a
    new or empty store is migrated without ``.pre-migration`` backups.

    Args:
        db_path: The ``app`` store's file, from ``Config.app_db_path``.

    Raises:
        AppStoreUnavailable: *db_path* is not a path.
        SqliteLockError: The brief migration lock could not be taken in time.
        SqliteMigrationError: A pending script failed.
        SqliteSchemaNewerError: The store's schema is newer than the code's.
    """
    _require_path(db_path)
    if _at_head(db_path):
        return
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with db_lock(db_path, timeout=_MIGRATION_LOCK_TIMEOUT_S):
        conn = open_db(db_path)
        try:
            apply_migrations(conn, APP_MIGRATIONS_DIR)
        finally:
            conn.close()
    log.info("core.app_store.ensured", db_path=str(db_path))


def connect_for_write(db_path: Path) -> sqlite3.Connection:
    """Open the ``app`` store for a short write — never create an empty file.

    A missing file, or one older than the scripts (an engine that runs before the application has
    opened the store since a release), is first brought to the current schema, once per process: a plain
    ``sqlite3.connect`` would create an EMPTY file that every write then fails on. A store that cannot
    be ensured is logged ONCE as ``core.app_store.unavailable`` and refused silently afterwards; a lock
    timeout is not memoised (that write is skipped and logged, the next one tries again). A writer that
    meets another process's write waits for it (``busy_timeout``, the canonical PRAGMA set): a journal
    line is delayed, never lost.

    Args:
        db_path: The ``app`` store's file.

    Returns:
        An open autocommit connection, with the newer-schema guard and the PRAGMAs applied.

    Raises:
        AppStoreUnavailable: *db_path* is not a path, or the store is missing or older and could not be ensured.
        sqlite3.Error: The file cannot be opened.
    """
    _require_path(db_path)
    if not db_path.exists() or db_path not in _AT_HEAD:
        if db_path in _UNENSURABLE:
            raise AppStoreUnavailable(str(db_path))
        try:
            ensure_app_schema(db_path)
        except Exception as exc:
            # A lock timeout is transient (a migration holds the lock): skip this write, retry on the next.
            if not isinstance(exc, SqliteLockError):
                _UNENSURABLE.add(db_path)
            log.error("core.app_store.unavailable", db_path=str(db_path), error=str(exc), exc_info=True)
            raise AppStoreUnavailable(str(db_path)) from exc
        _AT_HEAD.add(db_path)
    # mode=rw: SQLite itself refuses to create the file if it vanishes between the check and here.
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=rw", uri=True, isolation_level=None)
    refuse_newer_schema(conn, APP_MIGRATIONS_DIR)
    apply_pragmas(conn)
    return conn


__all__ = ["APP_MIGRATIONS_DIR", "AppStoreUnavailable", "connect_for_write", "ensure_app_schema"]

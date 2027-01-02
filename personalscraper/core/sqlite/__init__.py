# personalscraper/core/sqlite/__init__.py
"""Neutral SQLite machinery — event-free, shared by indexer/ and acquire/.

Public API:
  apply_pragmas(conn)          — canonical 8-PRAGMA set
  open_db(path, ...)           — event-free open + corruption-quarantine
  connect_read_only(path, ...) — read-only open that survives a WAL store no process holds
  open_checked(path, ...)      — db_lock, check and migrate once per process and file, then only connect
  forget_checked() — a whole opening is owed again
  db_lock(path, *, timeout=0)  — flock + PID sidecar + stale-sidecar recovery
  apply_migrations(conn, dir_) — apply *.sql migration scripts
  refuse_newer_schema(conn, dir_) — refuse a store migrated past the code (raw writers)
  safe_rollback(conn)          — best-effort ROLLBACK, no error when no transaction
  is_busy(error)               — whether another connection only held the store
  probe_mount(path)            — filesystem-type probe
  is_mounted(path)             — whether a path's volume is mounted
  names_a_volume(path)         — whether a path is on a volume that can be unmounted
  volume_name(path)            — the name of the volume a path is on
  rows_at_once(conn, sql, ...) — a long read handed over in one step
  serialised                   — a store method run under its connection lock
  Sqlite*Error                 — marker exception hierarchy (SqliteBaselineError: a baseline store refused)
"""

from __future__ import annotations

from personalscraper.core.sqlite._at_once import rows_at_once
from personalscraper.core.sqlite._checked import forget_checked, open_checked
from personalscraper.core.sqlite._fs_probe import MountInfo, is_mounted, names_a_volume, probe_mount, volume_name
from personalscraper.core.sqlite._lock import db_lock
from personalscraper.core.sqlite._migrate import apply_migrations, refuse_newer_schema, safe_rollback
from personalscraper.core.sqlite._open import open_db
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.core.sqlite._read_only import connect_read_only
from personalscraper.core.sqlite._serialised import serialised
from personalscraper.core.sqlite.errors import (
    SqliteBaselineError,
    SqliteCorruptError,
    SqliteDiskFullError,
    SqliteFKOrphansError,
    SqliteInvalidPathError,
    SqliteLockError,
    SqliteMigrationError,
    SqliteSchemaNewerError,
    is_busy,
)

__all__ = [
    "MountInfo",
    "SqliteBaselineError",
    "SqliteCorruptError",
    "SqliteDiskFullError",
    "SqliteFKOrphansError",
    "SqliteInvalidPathError",
    "SqliteLockError",
    "SqliteMigrationError",
    "SqliteSchemaNewerError",
    "apply_migrations",
    "apply_pragmas",
    "connect_read_only",
    "db_lock",
    "forget_checked",
    "is_busy",
    "is_mounted",
    "names_a_volume",
    "open_checked",
    "open_db",
    "probe_mount",
    "refuse_newer_schema",
    "rows_at_once",
    "safe_rollback",
    "serialised",
    "volume_name",
]

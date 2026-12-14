# personalscraper/core/sqlite/errors.py
"""Minimal marker exceptions for the core SQLite layer.

These are bare base classes only — they carry NO attributes.
The attribute-bearing ``IndexerXxxError`` subclasses live in
``personalscraper.indexer.db`` and re-parent onto these markers so
``isinstance(IndexerLockError(...), SqliteLockError)`` is True.

Import direction: this module imports only stdlib (RuntimeError, ValueError,
OSError) — never from any package in personalscraper.
"""

from __future__ import annotations

__all__ = [
    "SqliteLockError",
    "SqliteCorruptError",
    "SqliteInvalidPathError",
    "SqliteDiskFullError",
    "SqliteFKOrphansError",
    "SqliteMigrationError",
    "SqliteSchemaNewerError",
]


class SqliteLockError(RuntimeError):
    """Base marker: writer lock held by another process."""


class SqliteCorruptError(RuntimeError):
    """Base marker: database file is malformed."""


class SqliteInvalidPathError(ValueError):
    """Base marker: db_path is on an unsupported filesystem."""


class SqliteDiskFullError(OSError):
    """Base marker: insufficient free disk space."""


class SqliteFKOrphansError(RuntimeError):
    """Base marker: foreign-key orphan rows detected."""


class SqliteMigrationError(RuntimeError):
    """Base marker: migration script failed."""


class SqliteSchemaNewerError(SqliteMigrationError):
    """Base marker: the store's schema is newer than the code's highest migration.

    A store migrated by a newer checkout of the code is refused, never migrated nor written:
    the code that opens it does not know the tables its newer writer relies on.

    Args:
        message: The English diagnostic (what ``str()`` returns, for the logs).
        db_path: The store's path, or ``:memory:``.
        found: The schema version the store is at.
        known: The highest migration the code knows.
    """

    def __init__(self, message: str, *, db_path: str, found: int, known: int) -> None:
        """Initialize with the diagnostic and the facts a sentence needs."""
        super().__init__(message)
        self.db_path = db_path
        self.found = found
        self.known = known

"""What each long-running process loaded when it started, in ``app.db`` — one ``configuration_boot`` row each.

The digests say which version of each configuration file, and of the env file, a process holds; a
file that differs now is a restart owed. A digest is stored, never a file's content.

The connection is in autocommit mode (``isolation_level=None``): a single statement commits on
its own, and a service that needs several calls to be one act wraps them in
:meth:`~personalscraper.app.store.store.AppStore.immediate`.

The connection is shared by several threads: every public method holds the store's lock.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from personalscraper.core.sqlite import serialised

_COLUMNS: Final = "process, booted_at, digests_json"


@dataclass(frozen=True)
class ConfigurationBoot:
    """What one process loaded at its last start.

    Attributes:
        process: The process's name.
        booted_at: When it started (epoch).
        digests: The digest of each file it loaded, by the file's name.
    """

    process: str
    booted_at: float
    digests: Mapping[str, str]


def _boot(row: tuple[Any, ...]) -> ConfigurationBoot:
    """Build a boot from a ``configuration_boot`` row selected with ``_COLUMNS``.

    Args:
        row: The row.

    Returns:
        The boot.
    """
    process, booted_at, digests_json = row
    return ConfigurationBoot(process=str(process), booted_at=float(booted_at), digests=json.loads(digests_json))


class BootRepository:
    """The ``configuration_boot`` rows over one ``app.db`` connection it is GIVEN; it opens nothing."""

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
    def get(self, process: str) -> ConfigurationBoot | None:
        """What one process loaded.

        Args:
            process: Its name.

        Returns:
            Its last boot, or ``None`` when it never recorded one.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM configuration_boot WHERE process = ?",  # noqa: S608 — fixed columns
            (process,),
        ).fetchone()
        return None if row is None else _boot(row)

    @serialised
    def all(self) -> tuple[ConfigurationBoot, ...]:
        """Every process's last boot, by process name.

        Returns:
            The boots.
        """
        rows = self._conn.execute(f"SELECT {_COLUMNS} FROM configuration_boot ORDER BY process").fetchall()  # noqa: S608 — fixed columns
        return tuple(_boot(row) for row in rows)

    @serialised
    def save(self, boot: ConfigurationBoot) -> None:
        """Store a process's boot, replacing its earlier one.

        Args:
            boot: The boot.
        """
        self._conn.execute(
            f"INSERT INTO configuration_boot ({_COLUMNS}) VALUES (?, ?, ?) ON CONFLICT (process) DO UPDATE SET"  # noqa: S608 — fixed columns
            " booted_at = excluded.booted_at, digests_json = excluded.digests_json",
            (boot.process, boot.booted_at, json.dumps(dict(boot.digests), sort_keys=True)),
        )

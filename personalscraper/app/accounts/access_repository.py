"""The assistant accesses' rows in ``app.db``; a key is held as its hash only."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any, Final

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.model import AccessReach
from personalscraper.core.sqlite import serialised


@dataclass(frozen=True)
class AccessRow:
    """One ``assistant_access`` row.

    Attributes:
        id: Its key, assigned by the base on insert.
        account_id: The account it acts as.
        name: The name the account gave it.
        key_hash: The sha256 hex of its key.
        reach: What it may do.
        created_at: Creation (epoch seconds).
        expires_at: When it stops being accepted.
        last_used_at: Its last use; ``None`` while never used.
        revoked_at: When it was revoked; ``None`` while live.
    """

    id: int
    account_id: AccountId
    name: str
    key_hash: str = field(repr=False)
    reach: AccessReach
    created_at: float
    expires_at: float
    last_used_at: float | None
    revoked_at: float | None


_COLUMNS: Final = "id, account_id, name, key_hash, reach, created_at, expires_at, last_used_at, revoked_at"


def _row(values: tuple[Any, ...]) -> AccessRow:
    """An access from its columns.

    Args:
        values: The columns, in ``_COLUMNS`` order.

    Returns:
        The access.
    """
    access_id, account_id, name, key_hash, reach, *dates = values
    return AccessRow(access_id, AccountId(account_id), name, key_hash, AccessReach(reach), *dates)


class AccessRepository:
    """The accesses' rows over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's).
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def insert(self, row: AccessRow) -> int:
        """Insert an access; its ``id`` is ignored and assigned here, never one used before.

        Args:
            row: The access.

        Returns:
            The assigned id.

        Raises:
            sqlite3.IntegrityError: On a taken hash or an unknown account.
        """
        cursor = self._conn.execute(
            "INSERT INTO assistant_access (account_id, name, key_hash, reach, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (row.account_id, row.name, row.key_hash, row.reach.value, row.created_at, row.expires_at),
        )
        assert cursor.lastrowid is not None  # an INSERT into a rowid table always sets it
        return cursor.lastrowid

    @serialised
    def by_hash(self, key_hash: str) -> AccessRow | None:
        """An access by its key's hash, revoked or not.

        Args:
            key_hash: The hash.

        Returns:
            The access, or ``None``.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM assistant_access WHERE key_hash = ?",  # noqa: S608 — fixed column constant
            (key_hash,),
        ).fetchone()
        return _row(row) if row else None

    @serialised
    def get(self, access_id: int) -> AccessRow | None:
        """An access by its key, revoked or not.

        Args:
            access_id: The access.

        Returns:
            The access, or ``None``.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM assistant_access WHERE id = ?",  # noqa: S608 — fixed column constant
            (access_id,),
        ).fetchone()
        return _row(row) if row else None

    @serialised
    def unrevoked(self, account_id: AccountId | None = None) -> list[AccessRow]:
        """The accesses not revoked, expired ones included, the newest first.

        Args:
            account_id: One account's; ``None`` reads every account's.

        Returns:
            The accesses.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM assistant_access"  # noqa: S608 — fixed column constant
            " WHERE revoked_at IS NULL AND account_id = COALESCE(?, account_id) ORDER BY created_at DESC, id DESC",
            (account_id,),
        ).fetchall()
        return [_row(row) for row in rows]

    @serialised
    def touch(self, access_id: int, *, now: float) -> None:
        """Record an access's use.

        Args:
            access_id: The access.
            now: The use's time (epoch seconds).
        """
        self._conn.execute("UPDATE assistant_access SET last_used_at = ? WHERE id = ?", (now, access_id))

    @serialised
    def revoke(self, access_id: int, *, now: float) -> None:
        """Mark an access revoked.

        Args:
            access_id: The access.
            now: The revocation time (epoch seconds).
        """
        self._conn.execute(
            "UPDATE assistant_access SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now, access_id)
        )

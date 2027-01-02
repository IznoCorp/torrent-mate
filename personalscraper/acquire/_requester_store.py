"""``acquisition_requester`` sub-store (K3 P2, migration 027).

Who asked for a follow: one row per (follow, account). The engine never learns of rights,
so an account is an opaque id and the rules over requesters (what is in force, who may
read, when the last one leaving removes the follow) belong to the acquisition model; this
store only holds and reads the rows. The follow service writes them, through
the acquisition model's repository (``save_follow``: the requesters and their projection on the
follow's row in one transaction).

Lives in its own module to keep ``store.py`` from growing — same pattern as
``_set_aside_store.py`` / ``_wanted_store.py``. Reads are lock-free (WAL); writes use
``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import replace

from personalscraper.acquire._store_rows import _row_to_requester
from personalscraper.acquire.domain import FollowRequester, FollowScope


def _ask_json(ask: FollowRequester) -> dict[str, object]:
    """The keys of an ask kept on its follow's row.

    Args:
        ask: The requester's ask.

    Returns:
        Its account, how it asked, its floor, its pause and its date.
    """
    return {
        "account_id": ask.account_id,
        "via": ask.via,
        "floor": ask.floor,
        "paused": ask.paused,
        "since": ask.since,
    }


class _RequesterSubStore:
    """Writer + reader for the ``acquisition_requester`` table."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from
                :mod:`personalscraper.acquire.store` (BEGIN IMMEDIATE
                serialisation), passed as a callable to avoid a circular
                import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def list_for(self, followed_id: int) -> list[FollowRequester]:
        """Return the requesters of one follow, the oldest ask first.

        A follow somebody follows by its scope alone is followed by them all: a season asked once, then the
        show followed, kept ``via`` « request » before ``Follow.followed_by`` moved it, and its cards offered
        to abandon a request where the act ends the whole follow. Read right here, for every reader.

        Args:
            followed_id: Rowid of the ``followed_series`` row.

        Returns:
            The follow's requesters ordered by ``since`` then account id; empty for a
            follow nobody asked for through the model (every follow written before
            migration 027: no backfill).
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT followed_id, account_id, via, floor, paused, since
            FROM acquisition_requester
            WHERE followed_id = ?
            ORDER BY since, account_id
            """,
            (followed_id,),
        ).fetchall()
        asked = [_row_to_requester(r) for r in rows]
        if not asked or any(one.via == "follow" for one in asked):
            return asked
        scope = self._conn.execute("SELECT scope FROM followed_series WHERE id = ?", (followed_id,)).fetchone()
        if scope is None or scope[0] != "follow":
            return asked
        return [replace(one, via="follow") for one in asked]

    def align_vias(self) -> int:
        """Write what :meth:`list_for` reads: a standing follow no requester follows is followed by them all.

        Returns:
            How many requesters were rewritten.
        """
        with self._write_tx(self._conn):
            return self._conn.execute(
                """
                UPDATE acquisition_requester SET via = 'follow'
                WHERE via = 'request'
                  AND followed_id IN (SELECT id FROM followed_series WHERE scope = 'follow')
                  AND NOT EXISTS (
                    SELECT 1 FROM acquisition_requester other
                    WHERE other.followed_id = acquisition_requester.followed_id AND other.via = 'follow'
                  )
                """
            ).rowcount

    def upsert(self, requester: FollowRequester) -> None:
        """Insert a requester, or replace the row of its (follow, account).

        The row is replaced whole: the caller holds the model's state (``since`` kept
        from the first ask), the store does not guess which field changed.

        Args:
            requester: The requester to persist.

        Raises:
            sqlite3.IntegrityError: If the follow does not exist (the foreign key).
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                """
                INSERT INTO acquisition_requester (followed_id, account_id, via, floor, paused, since)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(followed_id, account_id) DO UPDATE SET
                  via = excluded.via,
                  floor = excluded.floor,
                  paused = excluded.paused,
                  since = excluded.since
                """,
                (
                    requester.followed_id,
                    requester.account_id,
                    requester.via,
                    requester.floor,
                    1 if requester.paused else 0,
                    requester.since,
                ),
            )

    def delete(self, followed_id: int, account_id: str) -> bool:
        """Remove one account's ask for a follow.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            account_id: The account that no longer asks.

        Returns:
            ``True`` when a row was removed, ``False`` when the account did not ask.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                "DELETE FROM acquisition_requester WHERE followed_id = ? AND account_id = ?",
                (followed_id, account_id),
            )
        return cur.rowcount > 0

    def save_follow(
        self,
        followed_id: int,
        requesters: Sequence[FollowRequester],
        *,
        removed_at: int | None,
        min_resolution: int | None,
        active: bool,
        scope: FollowScope | None = None,
        left_ask: FollowRequester | None = None,
        or_general: bool = False,
    ) -> bool:
        """Write a follow's requesters and what they put in force, in one transaction.

        The follow's requesters become exactly *requesters* (an account absent is deleted,
        every other row replaced whole), and its ``followed_series`` row takes
        ``removed_at``, ``active`` and the ``min_resolution`` key of its quality profile,
        the profile's other keys kept. A NULL profile stays NULL while no floor is given:
        NULL already reads as the permissive default.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            requesters: Every requester of the follow, each naming *followed_id*.
            removed_at: Epoch seconds the last requester left, ``None`` while it stands.
            min_resolution: The floor in force as a vertical resolution, 0 for every one; ``None`` follows the general
                profile.
            active: Whether the engine takes work for the follow.
            scope: The row's new scope (a request followed, a removed row asked as a request,
                DESIGN § 2.7), written in the same transaction; ``None`` keeps it.
            left_ask: The ask the last requester left with, kept on a removed row (migration 048).
                ``None`` keeps what a removed row holds; a standing row holds none, whatever is given.
            or_general: Whether, beside *min_resolution*, the general profile's floor applies when it is higher.

        Returns:
            The row's ``active`` flag BEFORE the write.

        Raises:
            LookupError: If the follow does not exist (nothing is written).
            sqlite3.IntegrityError: If a requester breaks a constraint (nothing is written).
        """
        accounts = [requester.account_id for requester in requesters]
        with self._write_tx(self._conn):
            row = self._conn.execute(
                "SELECT active, quality_profile_json FROM followed_series WHERE id = ?", (followed_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"followed_series {followed_id} does not exist")
            was_active, profile_json = bool(row[0]), row[1]
            placeholders = ", ".join("?" for _ in accounts)
            self._conn.execute(
                "DELETE FROM acquisition_requester "  # noqa: S608 — placeholders only
                f"WHERE followed_id = ? AND account_id NOT IN ({placeholders})",
                (followed_id, *accounts),
            )
            for requester in requesters:
                self._conn.execute(
                    """
                    INSERT INTO acquisition_requester (followed_id, account_id, via, floor, paused, since)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(followed_id, account_id) DO UPDATE SET
                      via = excluded.via,
                      floor = excluded.floor,
                      paused = excluded.paused,
                      since = excluded.since
                    """,
                    (
                        followed_id,
                        requester.account_id,
                        requester.via,
                        requester.floor,
                        1 if requester.paused else 0,
                        requester.since,
                    ),
                )
            if profile_json is not None or min_resolution is not None:
                profile = json.loads(profile_json) if profile_json else {}
                profile["min_resolution"] = min_resolution
                profile.pop("or_general", None)
                if or_general:
                    profile["or_general"] = True
                profile_json = json.dumps(profile)
            kept = None if left_ask is None else json.dumps(_ask_json(left_ask))
            self._conn.execute(
                "UPDATE followed_series SET active = ?, removed_at = ?, quality_profile_json = ?, "
                "scope = COALESCE(?, scope), "
                "left_ask_json = CASE WHEN ? IS NULL THEN NULL ELSE COALESCE(?, left_ask_json) END WHERE id = ?",
                (1 if active else 0, removed_at, profile_json, scope, removed_at, kept, followed_id),
            )
        return was_active

    def left_ask(self, followed_id: int) -> FollowRequester | None:
        """Return the ask the last requester of a removed follow left with.

        Args:
            followed_id: Rowid of the ``followed_series`` row.

        Returns:
            The ask, or ``None`` when the row keeps none (a standing follow, a follow removed
            before migration 048, an unknown row, or a value that does not read as an ask).
        """
        row = self._conn.execute("SELECT left_ask_json FROM followed_series WHERE id = ?", (followed_id,)).fetchone()
        if row is None or row[0] is None:
            return None
        try:
            held = json.loads(row[0])
            return FollowRequester(
                followed_id=followed_id,
                account_id=str(held["account_id"]),
                via=held["via"],
                floor=None if held["floor"] is None else int(held["floor"]),
                paused=bool(held["paused"]),
                since=int(held["since"]),
            )
        except (ValueError, KeyError, TypeError):
            return None

    def follows_of(self, account_ids: Iterable[str], *, unpaused: bool = False) -> list[int]:
        """Return the follows any of the given accounts asked for.

        Args:
            account_ids: The accounts to look for.
            unpaused: Leave out an ask its own account paused, which another requester may keep at work.

        Returns:
            The distinct ``followed_series`` rowids, ascending; empty when no account is
            given or none asked.
        """
        accounts = list(dict.fromkeys(account_ids))
        if not accounts:
            return []
        placeholders = ", ".join("?" for _ in accounts)
        rows = self._conn.execute(
            "SELECT DISTINCT followed_id FROM acquisition_requester "  # noqa: S608 — placeholders only
            f"WHERE account_id IN ({placeholders}) {'AND paused = 0 ' if unpaused else ''}ORDER BY followed_id",
            accounts,
        ).fetchall()
        return [int(r[0]) for r in rows]

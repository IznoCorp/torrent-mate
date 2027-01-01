"""The suggestions an account rejected, as rows in ``app.db`` (K3-G7, operator ruling O-9 A).

A rejection is the rejecting account's: every read and write names the account, and no read ever
counts another's. A row holds a title's identity in the deck, ``(provider, provider_id, kind)``,
never the deck row's key: a refresh replaces the deck, and the rejection stays. It also names the ids the
title was known by at the other providers, so that the same title under one of them is rejected too.

:class:`SuggestionRejectionRepository` is rows and nothing more; :class:`AccountRejections` is the
store the :class:`~personalscraper.app.acquisition.suggestions.Suggestions` service reads and
writes through, for the account of the actor it is given.

The connection is shared by the web's threads: every public method holds the store's lock.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING

from personalscraper.core.sqlite import serialised

if TYPE_CHECKING:
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.acquisition.suggestions import SuggestionKey
    from personalscraper.app.store.store import AppStore

__all__ = ["AccountRejections", "SuggestionRejectionRepository"]


class SuggestionRejectionRepository:
    """The ``suggestion_rejection`` rows over one ``app.db`` connection it is GIVEN; it opens nothing."""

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
    def add(self, account_id: str, key: SuggestionKey, *, now: float, also: Collection[SuggestionKey] = ()) -> bool:
        """Record that an account rejected a title; one already recorded is left as it was.

        Args:
            account_id: The account.
            key: The title, ``(provider, provider_id, kind)``.
            now: When it was rejected (epoch seconds).
            also: The same title at the other providers.

        Returns:
            Whether it was recorded now.

        Raises:
            sqlite3.IntegrityError: The account does not exist.
        """
        cursor = self._conn.execute(
            "INSERT INTO suggestion_rejection (account_id, provider, provider_id, kind, rejected_at, also_ids)"
            " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (account_id, provider, provider_id, kind) DO NOTHING",
            (account_id, *key, now, " ".join(f"{provider}:{one}" for provider, one, _kind in also)),
        )
        return cursor.rowcount > 0

    @serialised
    def remove(self, account_id: str, key: SuggestionKey) -> bool:
        """Forget an account's rejections of a title, whichever of its ids each was made under.

        Args:
            account_id: The account.
            key: The title, ``(provider, provider_id, kind)``.

        Returns:
            Whether the account had rejected it.
        """
        provider, provider_id, kind = key
        cursor = self._conn.execute(
            "DELETE FROM suggestion_rejection WHERE account_id = ? AND kind = ?"
            " AND ((provider = ? AND provider_id = ?) OR instr(' ' || also_ids || ' ', ?) > 0)",
            (account_id, kind, provider, provider_id, f" {provider}:{provider_id} "),
        )
        return cursor.rowcount > 0

    @serialised
    def rejected(self, account_id: str, keys: Sequence[SuggestionKey]) -> set[SuggestionKey]:
        """Name which of ``keys`` an account rejected, under that id or another of the same title.

        Args:
            account_id: The account.
            keys: The titles to check.

        Returns:
            The keys among ``keys`` the account rejected.
        """
        return {key for one in self.refusals(account_id) for key in one}.intersection(keys) if keys else set()

    @serialised
    def by_account(self) -> list[set[SuggestionKey]]:
        """Read what each account that rejected anything rejected, every id of each title.

        The deck is every account's: its refresh keeps enough cards for each of them.

        Returns:
            One set of keys per account.
        """
        named: dict[str, set[SuggestionKey]] = {}
        accounts = self._conn.execute("SELECT DISTINCT account_id FROM suggestion_rejection").fetchall()
        for (account_id,) in accounts:
            named[str(account_id)] = {key for one in self.refusals(str(account_id)) for key in one}
        return list(named.values())

    @serialised
    def refusals(self, account_id: str) -> list[tuple[SuggestionKey, ...]]:
        """Read every title an account rejected, each under every id it is known by.

        Args:
            account_id: The account.

        Returns:
            The keys of each title, the one it was rejected under first.
        """
        rows = self._conn.execute(
            "SELECT provider, provider_id, kind, also_ids FROM suggestion_rejection WHERE account_id = ?",
            (account_id,),
        ).fetchall()
        named: list[tuple[SuggestionKey, ...]] = []
        for provider, provider_id, kind, also in rows:
            others = (one.partition(":") for one in str(also).split())
            named.append(
                (
                    (str(provider), str(provider_id), str(kind)),
                    *((other, its_id, str(kind)) for other, _, its_id in others),
                )
            )
        return named


class AccountRejections:
    """The rejections of the actor's own account, over the environment's ``app.db``."""

    def __init__(self, app_store: AppStore, *, clock: Callable[[], float] = time.time) -> None:
        """Hold the store; nothing is opened yet.

        Args:
            app_store: The environment's ``app.db``.
            clock: Reads the time a rejection is stamped with (epoch seconds).
        """
        self._app_store = app_store
        self._clock = clock

    def rejected(self, actor: Actor, keys: Sequence[SuggestionKey]) -> Collection[SuggestionKey]:
        """Name which of ``keys`` the actor's own account rejected.

        Args:
            actor: The reader; another account's rejection never counts.
            keys: The titles to check.

        Returns:
            The keys among ``keys`` the account rejected.
        """
        return self._app_store.suggestion_rejections.rejected(actor.account_id, keys)

    def refusals(self, actor: Actor) -> Sequence[tuple[SuggestionKey, ...]]:
        """Read every title the actor's own account rejected, each under every id it is known by.

        Args:
            actor: The reader.

        Returns:
            The keys of each title, the one it was rejected under first.
        """
        return self._app_store.suggestion_rejections.refusals(actor.account_id)

    def reject(self, actor: Actor, key: SuggestionKey, also: Collection[SuggestionKey] = ()) -> bool:
        """Record that the actor's account rejected a title.

        Args:
            actor: Whose rejection it is.
            key: The title.
            also: The same title at the other providers.

        Returns:
            Whether the account had not rejected it before.
        """
        return self._app_store.suggestion_rejections.add(actor.account_id, key, now=self._clock(), also=also)

    def undo(self, actor: Actor, key: SuggestionKey) -> bool:
        """Forget the actor's account's rejection of a title.

        Args:
            actor: Whose rejection it is.
            key: The title.

        Returns:
            Whether the account had rejected it.
        """
        return self._app_store.suggestion_rejections.remove(actor.account_id, key)

"""The named accesses an account gives to an assistant: created, listed, revoked and resolved.

An access is a long random key, shown once and kept as its sha256. It signs an assistant in as
its account — the same :class:`~personalscraper.app.accounts.actor.Actor` a session gives, its
role and rights read at each call — on the MCP endpoint and nowhere else. It never gives more
than the account holds, and a read-only one gives less.

It stops at once when it is revoked or expires, when its account is cut or deleted, and when
the account's sessions are ended together (a password changed or reset: see
``SessionRepository.revoke_sessions_of``).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from personalscraper.app.accounts.access_repository import AccessRow
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.model import AccessReach
from personalscraper.app.accounts.sessions import SessionService
from personalscraper.app.errors import AppBadRequest, AppConflict, AppNotFound, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.logger import get_logger

log = get_logger("app.accounts.assistant_access")

#: What a key starts with, so a scan of a file or a log recognises one.
KEY_PREFIX: Final = "tma_"

#: Bytes of randomness in a key.
_KEY_BYTES: Final = 32

#: The lifetimes offered, in days, and the one taken when none is said.
EXPIRY_DAYS: Final[tuple[int, ...]] = (7, 30, 90, 365)
DEFAULT_EXPIRY_DAYS: Final = 90

#: The most accesses an account holds at once, expired ones not counted.
MAX_LIVE_ACCESSES: Final = 20

#: The longest name an access carries.
NAME_MAX_LENGTH: Final = 80

#: A use is written at most this often (seconds).
_TOUCH_INTERVAL_S: Final = 60.0
_SECONDS_PER_DAY: Final = 86_400


@dataclass(frozen=True)
class AccessView:
    """One access as the account page reads it; never its key.

    Attributes:
        id: Its key, the one ``revokeAssistantAccess`` takes.
        name: The name it was given.
        reach: What it may do.
        created_at: Creation (epoch seconds).
        expires_at: When it stops being accepted.
        last_used_at: Its last use; ``None`` while never used.
        expired: Whether it is past its expiry.
        account_id: The account it acts as, when that is not the reader's own.
        account_name: That account's name.
    """

    id: int
    name: str
    reach: AccessReach
    created_at: float
    expires_at: float
    last_used_at: float | None
    expired: bool
    account_id: AccountId | None = None
    account_name: str | None = None


@dataclass(frozen=True)
class ResolvedAccess:
    """A key that was accepted.

    Attributes:
        access_id: The access.
        reach: What it may do.
        actor: The actor its account is now.
    """

    access_id: int
    reach: AccessReach
    actor: Actor


def _key_hash(key: str) -> str:
    """The stored form of a key.

    Args:
        key: The key.

    Returns:
        Its sha256, hex.
    """
    return hashlib.sha256(key.encode()).hexdigest()


class AssistantAccessService:
    """Creates, lists, revokes and resolves the assistants' accesses."""

    def __init__(self, store: AppStore, sessions: SessionService, *, clock: Callable[[], float] = time.time) -> None:
        """Build the service; nothing is opened until the first call.

        Args:
            store: The environment's ``app.db``, opened on first use.
            sessions: The session service, which says who an account is now.
            clock: The epoch clock.
        """
        self._store = store
        self._sessions = sessions
        self._clock = clock

    def _view(self, row: AccessRow, now: float, *, reader: AccountId) -> AccessView:
        """An access as one account reads it.

        Args:
            row: The access.
            now: The current time.
            reader: Who reads.

        Returns:
            The view, naming the account when it is not the reader's.
        """
        account = None if row.account_id == reader else self._store.accounts.account(row.account_id)
        return AccessView(
            id=row.id,
            name=row.name,
            reach=row.reach,
            created_at=row.created_at,
            expires_at=row.expires_at,
            last_used_at=row.last_used_at,
            expired=now >= row.expires_at,
            account_id=None if account is None else account.id,
            account_name=None if account is None else account.name,
        )

    @requires("createAssistantAccess")
    def create(self, actor: Actor, *, name: str, reach: AccessReach, days: int) -> tuple[str, AccessView]:
        """Give the signed-in account a new access.

        Args:
            actor: The signed-in actor; authorised by ``@requires``.
            name: What the access is for.
            reach: What it may do.
            days: Its lifetime, one of :data:`EXPIRY_DAYS`.

        Returns:
            The key — returned here once, never stored, never logged — and the access.

        Raises:
            AppForbidden: ``instance.read_only`` (``@requires``).
            AppBadRequest: ``request.invalid`` — a blank or over-long name, or a lifetime not offered.
            AppConflict: ``access.limit`` — the account holds :data:`MAX_LIVE_ACCESSES` already.
        """
        name = name.strip()
        if not name or len(name) > NAME_MAX_LENGTH or days not in EXPIRY_DAYS:
            raise AppBadRequest(
                "An access carries a short name and an offered lifetime.", code=RefusalCode.REQUEST_INVALID
            )
        key = KEY_PREFIX + secrets.token_urlsafe(_KEY_BYTES)
        store = self._store
        with store.immediate():
            now = self._clock()
            live = [row for row in store.assistant_accesses.unrevoked(actor.account_id) if now < row.expires_at]
            if len(live) >= MAX_LIVE_ACCESSES:
                raise AppConflict("The account holds as many accesses as it may.", code=RefusalCode.ACCESS_LIMIT)
            row = AccessRow(
                id=0,
                account_id=actor.account_id,
                name=name,
                key_hash=_key_hash(key),
                reach=reach,
                created_at=now,
                expires_at=now + days * _SECONDS_PER_DAY,
                last_used_at=None,
                revoked_at=None,
            )
            access_id = store.assistant_accesses.insert(row)
        self._sessions.tell_moved(actor.account_id)
        log.info("assistant_access_created", account_id=actor.account_id, access_id=access_id, reach=reach.value)
        stored = store.assistant_accesses.get(access_id)
        assert stored is not None  # written just above
        return key, self._view(stored, now, reader=actor.account_id)

    @requires("readAssistantAccesses")
    def read(self, actor: Actor) -> list[AccessView]:
        """The accesses not revoked: the account's own, and every account's for an Admin.

        Args:
            actor: The signed-in actor.

        Returns:
            The accesses, the newest first.
        """
        now = self._clock()
        scope = None if actor.role_kind is RoleKind.ADMIN else actor.account_id
        rows = self._store.assistant_accesses.unrevoked(scope)
        return [self._view(row, now, reader=actor.account_id) for row in rows]

    @requires("revokeAssistantAccess")
    def revoke(self, actor: Actor, access_id: int) -> None:
        """Revoke an access, at once: its next call is refused.

        Args:
            actor: The signed-in actor: the access's account, or an Admin.
            access_id: The access.

        Raises:
            AppForbidden: ``instance.read_only`` (``@requires``).
            AppNotFound: ``access.unknown`` — no access the actor may revoke answers this number.
        """
        store = self._store
        with store.immediate():
            row = store.assistant_accesses.get(access_id)
            theirs = row is not None and (row.account_id == actor.account_id or actor.role_kind is RoleKind.ADMIN)
            if row is None or not theirs or row.revoked_at is not None:
                raise AppNotFound("No access answers this number.", code=RefusalCode.ACCESS_UNKNOWN)
            store.assistant_accesses.revoke(row.id, now=self._clock())
        self._sessions.tell_moved(row.account_id)
        log.info("assistant_access_revoked", account_id=row.account_id, access_id=row.id, by=actor.account_id)

    def resolve(self, key: str) -> ResolvedAccess | None:
        """Who a key signs in now.

        Args:
            key: The key presented.

        Returns:
            The access and its actor, with role and rights read now; ``None`` when the key is
            unknown, revoked or expired, or its account is cut or gone.
        """
        store = self._store
        presented = _key_hash(key)
        row = store.assistant_accesses.by_hash(presented)
        # The lookup is an index equality; the explicit constant-time comparison keeps the
        # acceptance itself free of a timing difference.
        if row is None or not hmac.compare_digest(row.key_hash, presented):
            return None
        now = self._clock()
        if row.revoked_at is not None or now >= row.expires_at:
            return None
        actor = self._sessions.current_actor(row.account_id)
        if actor is None:
            return None
        if row.last_used_at is None or now - row.last_used_at >= _TOUCH_INTERVAL_S:
            store.assistant_accesses.touch(row.id, now=now)
        return ResolvedAccess(access_id=row.id, reach=row.reach, actor=actor)

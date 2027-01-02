"""``PlexSignInService``: the Plex door — a PIN plex.tv confirms, an identity with access to this server signed in.

The browser asks the server to start a sign-in (``startPlexSignIn``): the server creates a PIN on
plex.tv, keeps it with the hash of a nonce the browser alone holds (its pin cookie), and answers
plex.tv's page where the person confirms it. The browser then asks, at most once a second,
whether the PIN is claimed (``signInWithPlex``): the server checks it on plex.tv, reads the
identity behind the token it yields and what that identity is to THIS server, and signs it in.

The operator's rulings, as coded here (K1 P1-7; the contract's ``signInWithPlex``):

- **Who gets in.** The server's OWNER, a member of its owner's Plex HOME, a user it is SHARED
  with. Anyone else — and a linked account that lost its access — is refused ``auth.refused``,
  the one code of every unauthenticated refusal, as if the identity did not exist: no account,
  no link, no token kept, nothing.
- **OWNER is cross-checked.** plex.tv answering « owned » for a resource named by a machine
  identifier is not enough — that identifier is no secret. The identity must also be the account
  behind the server's own token (``PLEX_TOKEN``), read once from plex.tv and cached.
- **The first role, by Plex kind**, applied when the account is created or linked, never
  recomputed: Admin for the owner; the role whose ``default_for`` holds ``plexHome`` for a Home
  member, ``plexGuest`` for any other user. No « default » role exists.
- **A local account whose e-mail is the identity's is linked**: from then on it signs in by Plex
  only, its password dropped, and it drops to its Plex kind's role (``demoted_from`` recorded,
  E8 ``plex_linked``) until an Admin promotes it again — no e-mail link ever carries Admin. The
  owner is the exception: put on (or kept on) Admin, and his password kept as the fallback for
  when Plex is down. An e-mail plex.tv has not confirmed, or whose account is another plex.tv
  identity's, is refused.
- **plex.tv down, the server down and a token refused are told apart**: ``plex.unreachable``,
  ``plex.server_unreachable``, ``plex.token_refused`` — none tells whether an identity matches. An
  installation with no Plex server at all is ``plex.not_configured``.

The user's token, the PIN code, the nonce and the e-mail never reach a log, a refusal or a
``repr``; the token is kept only sealed in the vault, under the account it signs in.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final, Protocol

from personalscraper.api.plex_account import (
    PlexAccount,
    PlexAccountClient,
    PlexAccountUnreachable,
    PlexPinExpired,
    PlexServerAccess,
    PlexTokenRefused,
)
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.credentials import CredentialService, SignInResult
from personalscraper.app.accounts.device import device_label
from personalscraper.app.accounts.events import (
    AccountRightsChanged,
    PlexSessionOpened,
    RightsChangeCause,
    RosterChanged,
)
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.model import Account, PlexLink, Role, StartKind
from personalscraper.app.accounts.pin_repository import PlexPinRow
from personalscraper.app.accounts.ratelimit import SlidingWindowRateLimiter
from personalscraper.app.accounts.token_vault import TokenVault
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppForbidden,
    AppInternalError,
    AppTooManyRequests,
    AppUnauthenticated,
    AppUnavailable,
    RefusalCode,
)
from personalscraper.app.store.store import AppStore
from personalscraper.conf.environment import Environment
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

log = get_logger("app.accounts.plex_sign_in")

#: The least time between two checks of one PIN on plex.tv (NE-DOIT-PAS-8; Plex's article).
PIN_CHECK_MIN_INTERVAL_S: Final[float] = 1.0

#: The ``app_setting`` key of this environment's plex.tv client identifier, created once.
CLIENT_IDENTIFIER_SETTING: Final[str] = "plex.client_identifier"

#: The name plex.tv lists under « Authorized Devices », one per environment.
PRODUCTS: Final[Mapping[Environment, str]] = {
    Environment.PROD: "TorrentMate",
    Environment.STAGING: "TorrentMate (staging)",
    Environment.DEV: "TorrentMate (dev)",
}

#: A PIN's lifetime when plex.tv answers no expiry: the thirty minutes the captures show.
_PIN_LIFETIME_FALLBACK_S: Final[int] = 1800

#: The most dead PINs one start deletes.
_PIN_PURGE_LIMIT: Final[int] = 100

#: The Plex kind each non-owner access starts as (``Role.defaultFor``).
_START_KIND: Final[Mapping[PlexServerAccess, StartKind]] = {
    PlexServerAccess.HOME: "plexHome",
    PlexServerAccess.SHARED: "plexGuest",
}


class ServerIdentity(Protocol):
    """The managed Plex server, as the door needs it: its machine identifier (``PlexClient``)."""

    def machine_identifier(self) -> str | None:
        """The server's ``machineIdentifier``.

        Returns:
            The identifier, or ``None`` while the server does not answer.
        """
        ...


@dataclass(frozen=True)
class PlexPinStarted:
    """A Plex sign-in started: what the browser is answered, and the nonce its cookie carries.

    Attributes:
        pin_id: plex.tv's PIN id, the one ``finish`` takes.
        sign_in_url: plex.tv's page where the person confirms the PIN; it carries the PIN
            code, so it is kept out of the ``repr``.
        nonce: The value the pin cookie carries; only its hash is stored. Kept out of the ``repr``.
        max_age_s: The pin cookie's lifetime: until the PIN expires.
    """

    pin_id: int
    sign_in_url: str = field(repr=False)
    nonce: str = field(repr=False)
    max_age_s: int


@dataclass(frozen=True)
class PlexPending:
    """The PIN is not claimed yet: the browser asks again, at most once a second."""


def _nonce_hash(nonce: str) -> str:
    """The stored form of a pin nonce.

    Args:
        nonce: The cookie's value.

    Returns:
        Its sha256, hex.
    """
    return hashlib.sha256(nonce.encode()).hexdigest()


class PlexSignInService:
    """The Plex door: starts a sign-in on plex.tv, then admits the identity it yields."""

    def __init__(
        self,
        store: AppStore,
        credentials: CredentialService,
        *,
        vault: TokenVault | None,
        client_factory: Callable[[str, str], PlexAccountClient],
        server: ServerIdentity | None,
        server_token: str,
        environment: Environment,
        forward_url: str | None,
        bus: EventBus,
        clock: Callable[[], float] = time.time,
        vault_keys_malformed: bool = False,
        start_limiter: SlidingWindowRateLimiter | None = None,
    ) -> None:
        """Build the door; nothing is opened and plex.tv is not asked until the first call.

        Args:
            store: The environment's ``app.db``, opened on first use.
            credentials: The credential service, whose public door opens the session.
            vault: The token vault; ``None`` when no key is set — the token is then not kept.
            client_factory: Builds the plex.tv account client from the product and the
                client identifier.
            server: The managed Plex server; ``None`` when no server token is configured,
                and then nobody can be admitted.
            server_token: The server's own Plex token, whose account is the only owner admitted.
            environment: The environment, which names the product on plex.tv.
            forward_url: Where plex.tv sends the sign-in window once confirmed, from the
                configuration — never from the request; ``None`` leaves it on Plex.
            bus: The bus E8 is published on after a link moves an account's role, and every
                session opened (:class:`PlexSessionOpened`).
            clock: The epoch clock.
            vault_keys_malformed: Whether ``PLEX_TOKEN_KEYS`` was set but malformed, which left
                the door with no vault: a token not kept is then a warning, not a choice.
            start_limiter: The limiter of PINs asked per client; a new one, with the sign-in
                door's budget, when ``None``.
        """
        self._store = store
        self._credentials = credentials
        self._vault = vault
        self._client_factory = client_factory
        self._server = server
        self._server_token = server_token
        self._environment = environment
        self._forward_url = forward_url
        self._bus = bus
        self._clock = clock
        self._start_limiter = start_limiter if start_limiter is not None else SlidingWindowRateLimiter()
        self._vault_keys_malformed = vault_keys_malformed
        self._no_server_logged = False
        self._client_lock = threading.Lock()
        self._owner_lock = threading.Lock()
        self._owner_plex_id: int | None = None
        self._account_client: PlexAccountClient | None = None

    def __repr__(self) -> str:
        """Name the door by its environment alone — no token, no identifier.

        Returns:
            ``PlexSignInService(environment=<env>)``.
        """
        return f"PlexSignInService(environment={self._environment.value})"

    # -- start ----------------------------------------------------------------

    def start(self, client_key: str) -> PlexPinStarted:
        """Create a PIN on plex.tv, keep it bound to a fresh nonce, and answer plex.tv's page.

        The PINs no sign-in can use any more — consumed, or past their expiry — are deleted first.
        The start is public and every call asks plex.tv and writes a row, so each client may ask
        only a few PINs a minute: every call that gets past the limit counts, as no failure
        tells a start from another.

        Args:
            client_key: The key of the client asking, from ``rate_limit_key``.

        Returns:
            The PIN's id, plex.tv's page, the nonce for the pin cookie and the cookie's lifetime.

        Raises:
            AppTooManyRequests: ``auth.rate_limited`` — ``client_key`` asked too many PINs in
                the window; plex.tv is not asked.
            AppUnavailable: ``plex.not_configured`` — no Plex server is configured, so
                nobody could be admitted (plex.tv is not asked): a server that was never set up is not
                one that « does not answer », and the door says which; ``plex.unreachable`` —
                plex.tv did not answer.
        """
        if self._server is None:
            # Anyone may call the start: the missing server is said once, not once a call.
            if not self._no_server_logged:
                self._no_server_logged = True
                log.warning("plex_sign_in.no_server")
            raise AppUnavailable("No Plex server is configured.", code=RefusalCode.PLEX_NOT_CONFIGURED)
        # The place is never given back: no failure tells a start from another.
        if self._start_limiter.take(client_key) is None:
            log.warning("plex_sign_in.start_rate_limited", client_key=client_key)
            raise AppTooManyRequests("Too many sign-in starts from this client.", code=RefusalCode.AUTH_RATE_LIMITED)
        client = self._client()
        try:
            pin = client.create_pin()
        except PlexAccountUnreachable:
            raise AppUnavailable("plex.tv did not answer.", code=RefusalCode.PLEX_UNREACHABLE) from None
        now = self._clock()
        nonce = secrets.token_urlsafe(32)
        store = self._store
        store.pins.purge_pins(now=now, lifetime=_PIN_LIFETIME_FALLBACK_S, limit=_PIN_PURGE_LIMIT)
        store.pins.insert_pin(
            PlexPinRow(
                pin_id=pin.id,
                code=pin.code,
                nonce_hash=_nonce_hash(nonce),
                created_at=now,
                expires_at=pin.expires_at,
                last_checked_at=None,
                consumed_at=None,
            )
        )
        lifetime = pin.expires_at - now if pin.expires_at is not None else _PIN_LIFETIME_FALLBACK_S
        log.info("plex_sign_in.started", pin_id=pin.id)
        return PlexPinStarted(
            pin_id=pin.id,
            sign_in_url=client.sign_in_url(pin, forward_url=self._forward_url),
            nonce=nonce,
            max_age_s=max(1, int(lifetime)),
        )

    def _client(self) -> PlexAccountClient:
        """The plex.tv account client, under this environment's product and client identifier.

        The identifier is created once, in the same transaction that reads it, so two first
        starts never store two; it never changes after, so the client is built once.

        Returns:
            The client.
        """
        with self._client_lock:
            if self._account_client is None:
                store = self._store
                with store.immediate():
                    identifier = store.settings.setting(CLIENT_IDENTIFIER_SETTING)
                    if identifier is None:
                        identifier = uuid.uuid4().hex
                        store.settings.set_setting(CLIENT_IDENTIFIER_SETTING, identifier)
                self._account_client = self._client_factory(PRODUCTS[self._environment], identifier)
            return self._account_client

    # -- finish ---------------------------------------------------------------

    def _live_pin(self, pin_id: int, nonce: str | None, now: float) -> PlexPinRow:
        """Return the PIN row when it is bound to this browser, unused and not expired.

        Args:
            pin_id: The PIN ``start`` answered.
            nonce: The pin cookie's value; ``None`` when the browser sent none.
            now: The clock's reading.

        Returns:
            The PIN's row.

        Raises:
            AppBadRequest: ``plex.pin_unknown`` — unknown, used, or another browser's nonce.
            AppConflict: ``plex.pin_expired`` — past its expiry.
        """
        row = self._store.pins.pin(pin_id)
        bound = (
            row is not None
            and row.consumed_at is None
            and nonce is not None
            and hmac.compare_digest(row.nonce_hash, _nonce_hash(nonce))
        )
        if row is None or not bound:
            # Anyone may send a forged or stale PIN id: debug only, so they cannot flood the log.
            log.debug("plex_sign_in.pin_unknown", pin_id=pin_id)
            raise AppBadRequest(
                "No Plex sign-in started in this browser answers this PIN.", code=RefusalCode.PLEX_PIN_UNKNOWN
            )
        if row.expires_at is not None and now >= row.expires_at:
            raise AppConflict("The Plex PIN expired.", code=RefusalCode.PLEX_PIN_EXPIRED)
        return row

    def finish(self, pin_id: int, *, nonce: str | None, user_agent: str | None) -> SignInResult | PlexPending:
        """Ask whether the PIN is claimed and, once it is, sign in the identity it yields.

        Order: the PIN, bound to this browser (unknown, used, or another browser's nonce:
        ``plex.pin_unknown``) and alive; the check claimed (a check less than a second ago
        answers pending without asking plex.tv); the PIN checked; the identity read; the
        server's identifier; the identity's access to it; the owner cross-checked; then the
        account found, linked or created — refused if an Admin cut it —, the PIN used, the
        token sealed, in one transaction; then the session. A refusal of the proven identity
        (``auth.refused``, ``auth.access_disabled``) uses the PIN too; a 503 leaves it open.

        Args:
            pin_id: The PIN ``start`` answered.
            nonce: The pin cookie's value; ``None`` when the browser sent none.
            user_agent: The browser's user agent, kept on the session.

        Returns:
            The signed-in account and its session, or :class:`PlexPending` while unclaimed.

        Raises:
            AppBadRequest: ``plex.pin_unknown``.
            AppConflict: ``plex.pin_expired`` — past its expiry, or forgotten by plex.tv.
            AppUnauthenticated: ``plex.token_refused`` — plex.tv refused the token the PIN
                yielded; ``auth.refused`` — no access to this server, an owned resource
                under another account than the server's, or an e-mail another identity holds.
            AppForbidden: ``auth.access_disabled`` — the identity holds an account an Admin cut.
            AppUnavailable: ``plex.unreachable``, ``plex.server_unreachable``, ``plex.not_configured``.
        """
        store = self._store
        now = self._clock()
        row = self._live_pin(pin_id, nonce, now)
        if self._server is None:
            raise AppUnavailable("No Plex server is configured.", code=RefusalCode.PLEX_NOT_CONFIGURED)
        if not store.pins.claim_pin_check(pin_id, now=now, min_interval=PIN_CHECK_MIN_INTERVAL_S):
            return PlexPending()
        client = self._client()
        try:
            token = client.check_pin(pin_id, row.code)
            if token is None:
                return PlexPending()
            plex = client.account(token)
            access = self._access(client, token, plex)
        except PlexPinExpired:
            raise AppConflict("The Plex PIN expired.", code=RefusalCode.PLEX_PIN_EXPIRED) from None
        except PlexTokenRefused:
            log.info("plex_sign_in.token_refused", pin_id=pin_id)
            raise AppUnauthenticated(
                "plex.tv refused the token the sign-in yielded.", code=RefusalCode.PLEX_TOKEN_REFUSED
            ) from None
        except PlexAccountUnreachable:
            raise AppUnavailable("plex.tv did not answer.", code=RefusalCode.PLEX_UNREACHABLE) from None
        # A refusal of a proven identity is definitive: the PIN is used, so polling it again
        # asks plex.tv nothing. An unavailable answer is no verdict and leaves it open.
        if access is PlexServerAccess.NONE:
            store.pins.consume_pin(pin_id, now=now)
            log.info("plex_sign_in.refused", reason="no_access", plex_id=plex.plex_id)
            raise AppUnauthenticated("The sign-in was refused.", code=RefusalCode.AUTH_REFUSED)
        try:
            account_id, moved, joined = self._admit(store, pin_id, plex, access, token)
        except (AppUnauthenticated, AppForbidden):
            # _admit's transaction rolled back; the PIN is used outside it.
            store.pins.consume_pin(pin_id, now=now)
            raise
        self._tell_admission(account_id, moved=moved, joined=joined)
        signed_in = self._credentials.open_proven_session(account_id, user_agent=user_agent)
        # A PIN confirmed by the wrong person signs THEM in: the holder hears of every new session.
        self._bus.emit(PlexSessionOpened(account_id=account_id, device=device_label(user_agent)))
        return signed_in

    def _tell_admission(self, account_id: AccountId, *, moved: bool, joined: bool) -> None:
        """Tell who reads the accounts what a sign-in moved.

        Args:
            account_id: The account admitted.
            moved: Its rights are no longer what they were.
            joined: The identity was met for the first time.
        """
        if moved:
            self._bus.emit(AccountRightsChanged(account_ids=(account_id,), cause=RightsChangeCause.PLEX_LINKED))
        if joined:
            self._bus.emit(RosterChanged())

    def _access(self, client: PlexAccountClient, token: str, plex: PlexAccount) -> PlexServerAccess:
        """What the identity is to this server, OWNER only when cross-checked.

        Args:
            client: The plex.tv client.
            token: The identity's token.
            plex: The identity.

        Returns:
            Its access; an owned resource under another account than the server's own is
            answered NONE — refused as if unknown.

        Raises:
            AppUnavailable: ``plex.server_unreachable`` — the server's identifier unread, or
                plex.tv refused the server's own token.
            PlexTokenRefused: plex.tv refused the identity's token.
            PlexAccountUnreachable: plex.tv did not answer.
        """
        assert self._server is not None  # finish refused a door with no server first
        machine = self._server.machine_identifier()
        # An empty identifier names no server: it would match a resource listed with an empty one.
        if not machine:
            log.warning("plex_sign_in.server_unreachable")
            raise AppUnavailable("The Plex server did not answer.", code=RefusalCode.PLEX_SERVER_UNREACHABLE)
        access = client.server_access(token, machine)
        if access is PlexServerAccess.OWNER and plex.plex_id != self._server_owner(client):
            log.warning("plex_sign_in.owner_mismatch", plex_id=plex.plex_id)
            return PlexServerAccess.NONE
        return access

    def _server_owner(self, client: PlexAccountClient) -> int:
        """The plex.tv id of the account behind the server's own token, read once and cached.

        Args:
            client: The plex.tv client.

        Returns:
            The id.

        Raises:
            AppUnavailable: ``plex.server_unreachable`` — plex.tv refused the server's token,
                or none is configured.
            PlexAccountUnreachable: plex.tv did not answer (nothing cached).
        """
        with self._owner_lock:
            if self._owner_plex_id is not None:
                return self._owner_plex_id
            refused = not self._server_token
            if not refused:
                try:
                    self._owner_plex_id = client.account(self._server_token).plex_id
                except PlexTokenRefused:
                    refused = True
            if refused:
                log.warning("plex_sign_in.server_token_refused")
                raise AppUnavailable(
                    "plex.tv refused the Plex server's token.", code=RefusalCode.PLEX_SERVER_UNREACHABLE
                )
            assert self._owner_plex_id is not None
            return self._owner_plex_id

    def _admit(
        self, store: AppStore, pin_id: int, plex: PlexAccount, access: PlexServerAccess, token: str
    ) -> tuple[AccountId, bool, bool]:
        """Find, link or create the identity's account, use the PIN and keep the token — one transaction.

        Args:
            store: The ``app`` store.
            pin_id: The PIN, used here.
            plex: The identity.
            access: Its access to this server (never NONE).
            token: Its token, sealed under the account when a vault is set.

        Returns:
            The account's key, whether a link moved its role (E8 to publish), and whether the identity
            was met for the first time: its account was created or linked, and the roster moved.

        Raises:
            AppUnauthenticated: ``auth.refused`` — the e-mail's account is another identity's,
                or plex.tv has not confirmed the e-mail; nothing is written.
            AppForbidden: ``auth.access_disabled`` — the account is cut; nothing is written.
            AppBadRequest: ``plex.pin_unknown`` — another sign-in used the PIN meanwhile.
            AppInternalError: ``internal`` — no role answers the identity's Plex kind.
        """
        owner = access is PlexServerAccess.OWNER
        now = self._clock()
        moved = False
        revoked: int | None = None  # sessions ended with a dropped password; None when none was dropped
        with store.immediate():
            link = store.accounts.plex_link_by_plex_id(plex.plex_id)
            if link is not None:
                account = store.accounts.account(link.account_id)
                assert account is not None  # a link's account is a foreign key: it exists
                _refuse_cut(account)
                linked_at = link.linked_at
            else:
                linked_at = now
                found = store.accounts.account_by_email(plex.email)
                if found is None:
                    account = self._create(store, plex, _first_role(store, access), now)
                else:
                    # An e-mail plex.tv has not confirmed proves nothing: whoever typed it
                    # would take the local account that holds it.
                    if not plex.confirmed:
                        log.info("plex_sign_in.refused", reason="email_unconfirmed", plex_id=plex.plex_id)
                        raise AppUnauthenticated("The sign-in was refused.", code=RefusalCode.AUTH_REFUSED)
                    if found.plex_link is not None:
                        log.info("plex_sign_in.refused", reason="email_linked_elsewhere", plex_id=plex.plex_id)
                        raise AppUnauthenticated("The sign-in was refused.", code=RefusalCode.AUTH_REFUSED)
                    _refuse_cut(found)
                    account = found
                    moved, revoked = self._link_by_email(store, found, _first_role(store, access), owner=owner, now=now)
            if not store.pins.consume_pin(pin_id, now=now):
                raise AppBadRequest(
                    "No Plex sign-in started in this browser answers this PIN.", code=RefusalCode.PLEX_PIN_UNKNOWN
                )
            sealed = self._vault.seal(account.id, token) if self._vault is not None else None
            store.accounts.upsert_plex_link(
                PlexLink(
                    account_id=account.id,
                    plex_id=plex.plex_id,
                    plex_uuid=plex.uuid,
                    plex_username=plex.username,
                    server_access="owner" if owner else "shared",
                    token_ciphertext=sealed,
                    token_stored_at=now if sealed is not None else None,
                    linked_at=linked_at,
                    last_sign_in_at=now,
                )
            )
        if sealed is None:
            # No key set is the operator's choice; keys set but malformed are a fault to see.
            not_kept = log.warning if self._vault_keys_malformed else log.info
            not_kept("plex_token.not_kept", account_id=account.id)
        if revoked is not None:
            # Logged here, past the COMMIT: a rollback above must not leave a revocation on record.
            log.info("plex_sign_in.password_dropped", account_id=account.id, sessions_revoked=revoked)
        log.info("plex_sign_in.admitted", account_id=account.id, access=access.value, linked=link is None)
        return account.id, moved, link is None

    @staticmethod
    def _create(store: AppStore, plex: PlexAccount, role: Role, now: float) -> Account:
        """Create the account of an identity met for the first time, on its Plex kind's role, with no password.

        Args:
            store: The ``app`` store, inside the transaction.
            plex: The identity.
            role: Its first role.
            now: The creation time.

        Returns:
            The new account.
        """
        account = Account(
            id=AccountId(f"account-{uuid.uuid4().hex}"),
            name=plex.title or plex.username or plex.email.partition("@")[0],
            email=plex.email,
            avatar="",
            role_id=role.id,
            password_hash=None,
            created_at=now,
            updated_at=now,
        )
        store.accounts.insert_account(account)
        return account

    @staticmethod
    def _link_by_email(
        store: AppStore, account: Account, role: Role, *, owner: bool, now: float
    ) -> tuple[bool, int | None]:
        """Link a local account whose e-mail is the identity's: its role and password as the rulings say.

        The owner is put on, or kept on, Admin and keeps his password (the fallback when Plex is
        down). Anyone else drops its password — it signs in by Plex only, and every session the
        password opened is revoked — and drops to its Plex kind's role, the role it held
        recorded as ``demoted_from`` when it moves.

        Args:
            store: The ``app`` store, inside the transaction.
            account: The local account.
            role: The role its Plex kind starts on (Admin for the owner).
            owner: Whether the identity is the server's owner.
            now: The change time.

        Returns:
            Whether its role moved, and how many sessions the dropped password's revocation
            ended (``None`` when no password was dropped); the caller logs it once committed.
        """
        moved = account.role_id != role.id
        if moved:
            store.accounts.set_role(account.id, role.id, now=now, demoted_from=None if owner else account.role_id)
        revoked: int | None = None
        if not owner and account.password_hash is not None:
            store.accounts.set_password_hash(account.id, None, now=now)
            # The password is gone: no session it opened outlives it (as a password change ends
            # the others). The Plex session is opened after this transaction, so none is spared.
            revoked = store.sessions.revoke_sessions_of(account.id, except_id=None, now=now)
        return moved, revoked


def _first_role(store: AppStore, access: PlexServerAccess) -> Role:
    """The role an identity starts on: Admin for the owner, else its Plex kind's (``Role.defaultFor``).

    Args:
        store: The ``app`` store.
        access: The identity's access (never NONE).

    Returns:
        The role.

    Raises:
        AppInternalError: ``internal`` — the store names no role for it.
    """
    role = (
        store.roles.role(SYSTEM_ROLE_ID)
        if access is PlexServerAccess.OWNER
        else store.roles.role_for_start(_START_KIND[access])
    )
    if role is None:
        log.error("plex_sign_in.no_start_role", access=access.value)
        raise AppInternalError("No role answers this Plex kind.", code=RefusalCode.INTERNAL)
    return role


def _refuse_cut(account: Account) -> None:
    """Refuse an account an Admin cut, before anything is written for it.

    Args:
        account: The account the identity is proven to hold.

    Raises:
        AppForbidden: ``auth.access_disabled``.
    """
    if not account.sign_in_allowed:
        log.info("v1_sign_in_access_disabled", account_id=account.id)
        raise AppForbidden("This account's access is cut.", code=RefusalCode.AUTH_ACCESS_DISABLED)

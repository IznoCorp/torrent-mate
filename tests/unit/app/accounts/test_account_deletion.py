"""``RosterService.delete_account``: an Admin deletes an account, and what it asked for stays (product intent, §17).

The sessions, the devices and the Plex link go with the row, in one transaction; the name is kept for the
requests, which hold the account's key. The server's owner, the caller and the last Admin are never deleted.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.model import Account, PlexLink, RemovedAccount, Role
from personalscraper.app.accounts.passwords import hash_password
from personalscraper.app.accounts.rights import Right
from personalscraper.app.accounts.roster import RosterService
from personalscraper.app.accounts.sessions import SessionService
from personalscraper.app.errors import AppConflict, AppForbidden, AppNotFound, AppRefusal, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.core.event_bus import EventBus

_PASSWORD = "correct horse battery staple"
_NO_CEILING = InstanceCeiling(forbidden=frozenset(), read_only=False)


def _account(account_id: str, role_id: str) -> Account:
    """An account row, its e-mail ``<key>@example.org``, its password :data:`_PASSWORD`.

    Args:
        account_id: Its key.
        role_id: Its role.

    Returns:
        The row.
    """
    return Account(
        id=account_id,
        name=account_id,
        email=f"{account_id}@example.org",
        avatar="",
        role_id=role_id,
        password_hash=hash_password(_PASSWORD),
        created_at=1.0,
        updated_at=1.0,
    )


def _link(account_id: str, plex_id: int, server_access: str) -> PlexLink:
    """A Plex link.

    Args:
        account_id: The linked account.
        plex_id: Its plex.tv id.
        server_access: ``owner`` or ``shared``.

    Returns:
        The link.
    """
    return PlexLink(
        account_id=account_id,
        plex_id=plex_id,
        plex_uuid=f"uuid-{plex_id}",
        plex_username=f"plex-{plex_id}",
        server_access=server_access,  # type: ignore[arg-type]
        token_ciphertext=None,
        token_stored_at=None,
        linked_at=1.0,
        last_sign_in_at=None,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db``: an Admin, a manager who is not Admin, local accounts, the owner, a Plex-linked one.

    ``admin`` (Admin, local), ``manager`` (an ordinary role holding ``accounts.manage``),
    ``local`` and ``other`` (local guests), ``owner`` (the server's owner, on Admin),
    ``shared`` (Plex-linked, a password hash left over).

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    repo = app_store.accounts
    app_store.roles.insert_role(
        Role(id="manager", name="Manager", kind=RoleKind.ORDINARY, rights=frozenset({Right.ACCOUNTS_MANAGE})),
        now=1.0,
    )
    for account_id, role_id in (
        ("admin", "admin"),
        ("manager", "manager"),
        ("local", "local-guest"),
        ("other", "local-guest"),
        ("owner", "admin"),
        ("shared", "household"),
    ):
        repo.insert_account(_account(account_id, role_id))
    repo.upsert_plex_link(_link("owner", 1, "owner"))
    repo.upsert_plex_link(_link("shared", 2, "shared"))
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def sessions(store: AppStore) -> SessionService:
    """The session service over the store, with no ceiling.

    Args:
        store: The store.

    Returns:
        The service.
    """
    return SessionService(store, idle_days=1, ceiling=lambda: _NO_CEILING)


@pytest.fixture
def accounts(store: AppStore) -> RosterService:
    """The roster service.

    Args:
        store: The store.

    Returns:
        The service.
    """
    return RosterService(store, EventBus())


def _signed_in(sessions: SessionService, account_id: str) -> tuple[Actor, str]:
    """Open a session for an account and resolve its actor.

    Args:
        sessions: The session service.
        account_id: The account.

    Returns:
        The actor and the session's value.
    """
    token = sessions.open(account_id, user_agent="pytest")
    actor = sessions.resolve(token)
    assert actor is not None
    return actor, token


def test_the_account_goes_with_its_sessions_and_link_and_leaves_its_name(
    accounts: RosterService, sessions: SessionService, store: AppStore
) -> None:
    """Its next request is refused, the roster no longer lists it, its e-mail is free; its name is kept."""
    admin, own = _signed_in(sessions, "admin")
    _, running = _signed_in(sessions, "shared")

    accounts.delete_account(admin, "shared")

    assert store.accounts.account("shared") is None
    assert store.accounts.plex_link("shared") is None
    assert sessions.resolve(running) is None
    assert sessions.resolve(own) is not None
    assert "shared" not in [one.id for one in accounts.read_roster(admin).accounts]
    assert store.accounts.account_by_email("shared@example.org") is None
    kept = store.accounts.removed_account("shared")
    assert kept is not None and kept.name == "shared"
    assert store.accounts.removed_account("admin") is None


def test_what_its_role_let_it_set_is_kept_with_the_name(
    accounts: RosterService, sessions: SessionService, store: AppStore
) -> None:
    """A role without the two rights had put nothing in force, and nothing comes into force at the deletion."""
    admin, _ = _signed_in(sessions, "admin")
    household = store.roles.role("household")
    assert household is not None

    accounts.delete_account(admin, "shared")
    accounts.delete_account(admin, "manager")

    assert store.accounts.removed_account("shared") == RemovedAccount(
        id="shared",
        name="shared",
        keeps_quality=Right.ACQUISITION_QUALITY_OWN in household.rights,
        keeps_pause=Right.ACQUISITION_PAUSE_OWN in household.rights,
    )
    manager = store.accounts.removed_account("manager")
    assert manager is not None and not manager.keeps_quality and not manager.keeps_pause


@pytest.mark.parametrize(
    ("actor_id", "account_id", "refusal", "code"),
    [
        ("manager", "local", AppForbidden, RefusalCode.ACCOUNT_DELETE_ADMIN_ONLY),
        ("manager", "nobody", AppForbidden, RefusalCode.ACCOUNT_DELETE_ADMIN_ONLY),
        ("admin", "nobody", AppNotFound, RefusalCode.ACCOUNT_UNKNOWN),
        ("admin", "owner", AppForbidden, RefusalCode.ACCOUNT_OWNER_DELETE),
        ("owner", "owner", AppForbidden, RefusalCode.ACCOUNT_OWNER_DELETE),
        ("admin", "admin", AppForbidden, RefusalCode.ACCOUNT_OWN_DELETE),
    ],
    ids=["a-manager", "a-manager-learns-nothing", "unknown", "the-owner", "the-owner-itself", "its-own"],
)
def test_who_is_never_deleted_and_who_never_deletes(
    accounts: RosterService,
    sessions: SessionService,
    store: AppStore,
    actor_id: str,
    account_id: str,
    refusal: type[AppRefusal],
    code: RefusalCode,
) -> None:
    """Each refusal by its code, nothing changed."""
    actor, _ = _signed_in(sessions, actor_id)
    before = store.accounts.accounts()

    with pytest.raises(refusal) as caught:
        accounts.delete_account(actor, account_id)

    assert caught.value.code is code
    assert store.accounts.accounts() == before
    assert store.accounts.removed_account(account_id) is None


def test_the_last_admin_is_never_deleted(store: AppStore) -> None:
    """The guard counts the seats, whoever asks: a caller demoted meanwhile cannot take the last one."""
    account, role = store.accounts.account("admin"), store.roles.role("admin")
    assert account is not None and role is not None

    with pytest.raises(AppConflict) as caught:
        account.check_deletable(by="another", role=role, admins=1)

    assert caught.value.code is RefusalCode.ACCOUNT_LAST_ADMIN

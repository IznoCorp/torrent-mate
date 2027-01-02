"""The accounts screen's bodies, written from the contract's ``Roster``, ``AccountSummary`` and the write bodies.

A property the contract marks ABSENT when empty (``AccountSummary.demotedFrom``) is
``None`` here and left out of the answer: the routes serialise with
``response_model_exclude_none``.
"""

from __future__ import annotations

from pydantic import Field, StrictBool

from personalscraper.app.accounts.model import SignInKind
from personalscraper.app.accounts.rights import Right
from personalscraper.app.accounts.views import AccountSummaryView, RosterView
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.authentication import RoleModel
from personalscraper.http_v1.models.text import EmailText, NameText, PasswordText


class AccountSummaryModel(ContractModel):
    """The contract's ``AccountSummary``: one account of the roster.

    Attributes:
        id: The account's key.
        name: Its display name.
        email: Its e-mail.
        role: Its one role.
        sign_in_kind: How it signs in.
        sign_in_allowed: Whether it may sign in.
        demoted_from: The role it held before its Plex link demoted it; absent otherwise.
        shared_profiles: The shared Plex profiles it was given; absent for a caller who is not Admin.
    """

    id: str
    name: str
    email: EmailText
    role: RoleModel
    sign_in_kind: SignInKind
    sign_in_allowed: bool
    demoted_from: str | None = None
    shared_profiles: list[int] | None = None

    @classmethod
    def from_view(cls, view: AccountSummaryView) -> AccountSummaryModel:
        """Map an account summary view.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        return cls(
            id=view.id,
            name=view.name,
            email=view.email,
            role=RoleModel.from_view(view.role),
            sign_in_kind=view.sign_in_kind,
            sign_in_allowed=view.sign_in_allowed,
            demoted_from=view.demoted_from,
            shared_profiles=None if view.shared_profiles is None else list(view.shared_profiles),
        )


class PlexProfileModel(ContractModel):
    """The contract's ``PlexProfile``: a Plex profile an account may share.

    Attributes:
        id: TorrentMate's number of it.
        name: Its name in Plex.
    """

    id: int
    name: str


class RosterModel(ContractModel):
    """The contract's ``Roster``: every account and every role.

    Attributes:
        accounts: The accounts.
        roles: The roles.
        plex_profiles: The Plex profiles an account may share; absent for a caller who is not Admin.
    """

    accounts: list[AccountSummaryModel]
    roles: list[RoleModel]
    plex_profiles: list[PlexProfileModel] | None = None

    @classmethod
    def from_view(cls, view: RosterView) -> RosterModel:
        """Map a roster view.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        return cls(
            accounts=[AccountSummaryModel.from_view(account) for account in view.accounts],
            roles=[RoleModel.from_view(role) for role in view.roles],
            plex_profiles=None
            if view.plex_profiles is None
            else [PlexProfileModel(id=one.id, name=one.name) for one in view.plex_profiles],
        )


class CreateAccountBody(ContractModel):
    """``createAccount``'s body.

    Attributes:
        name: The display name.
        email: The e-mail, every account's login.
        role: The role it starts on — required: nothing is chosen for the manager.
        password: The provisional password; only its hash is kept.
    """

    name: NameText
    email: EmailText
    role: str
    password: PasswordText | None = Field(default=None, repr=False)


class UpdateAccountBody(ContractModel):
    """``updateAccount``'s body.

    Attributes:
        role: The role the account is put on.
    """

    role: str


class CreateRoleBody(ContractModel):
    """``createRole``'s body.

    Attributes:
        name: The role's name.
        rights: The rights it carries.
    """

    name: NameText
    rights: list[Right]


class UpdateRoleBody(ContractModel):
    """``updateRole``'s body; an absent field is left as it is.

    Attributes:
        name: The new name.
        rights: The new rights, replacing the list whole.
        seen_name: The name the person renaming had under their eyes (``seenName``).
    """

    name: NameText | None = None
    rights: list[Right] | None = None
    seen_name: NameText | None = None


class RoleDeleted(ContractModel):
    """``deleteRole``'s acknowledgement.

    Attributes:
        ok: Always true: the role is gone.
    """

    ok: bool


class AccountDeleted(ContractModel):
    """``deleteAccount``'s acknowledgement.

    Attributes:
        ok: Always true: the account is gone.
    """

    ok: bool


class ResetAccountPasswordBody(ContractModel):
    """``resetAccountPassword``'s body.

    Attributes:
        password: The provisional password an Admin gives the account.
    """

    password: PasswordText = Field(repr=False)


class SetAccountAccessBody(ContractModel):
    """``setAccountAccess``'s body.

    Attributes:
        sign_in_allowed: True to allow the account's sign-in, False to cut it. Strict: a
            string or a number is refused ``request.invalid``, never read as a boolean.
    """

    sign_in_allowed: StrictBool


class SetAccountSharedProfileBody(ContractModel):
    """``setAccountSharedProfile``'s body.

    Attributes:
        shared: True to give the account the profile, false to take it back. Strict, as the access.
    """

    shared: StrictBool

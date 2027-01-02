"""The bodies of the assistants' accesses, as the contract names them."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictInt

from personalscraper.app.accounts.assistant_access import DEFAULT_EXPIRY_DAYS, NAME_MAX_LENGTH, AccessView
from personalscraper.app.accounts.model import AccessReach
from personalscraper.http_v1.contract import ContractModel


class AccessAccountModel(ContractModel):
    """The account another account's access acts as, as an Admin reads it.

    Attributes:
        id: The account's key.
        name: Its name.
    """

    id: str
    name: str


class AssistantAccessModel(ContractModel):
    """The contract's ``AssistantAccess``: one access, never its key.

    Attributes:
        id: Its key, the one ``revokeAssistantAccess`` takes.
        name: The name it was given.
        reach: ``read`` reads only; ``full`` does all its account may do.
        created_at: Creation (epoch seconds).
        expires_at: When it stops being accepted (epoch seconds).
        last_used_at: Its last use; ``None`` while never used.
        expired: Whether it is past its expiry.
        account: The account it acts as, when that is not the reader's own.
    """

    id: int
    name: str
    reach: Literal["read", "full"]
    created_at: float
    expires_at: float
    last_used_at: float | None = None
    expired: bool
    account: AccessAccountModel | None = None

    @classmethod
    def from_view(cls, view: AccessView) -> AssistantAccessModel:
        """Map an access view.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        account = None
        if view.account_id is not None and view.account_name is not None:
            account = AccessAccountModel(id=view.account_id, name=view.account_name)
        return cls(
            id=view.id,
            name=view.name,
            reach=view.reach.value,
            created_at=view.created_at,
            expires_at=view.expires_at,
            last_used_at=view.last_used_at,
            expired=view.expired,
            account=account,
        )


class AssistantAccessesModel(ContractModel):
    """``readAssistantAccesses``'s answer.

    Attributes:
        enabled: Whether this installation serves assistants at all.
        path: The address's path assistants connect to, on the interface's own origin.
        accesses: The accesses, the newest first.
    """

    enabled: bool
    path: str
    accesses: list[AssistantAccessModel]


class NewAssistantAccessBody(ContractModel):
    """``createAssistantAccess``'s body.

    Attributes:
        name: What the access is for.
        reach: What it may do; reading only when left out.
        days: Its lifetime in days: 7, 30, 90 or 365.
    """

    name: Annotated[str, Field(min_length=1, max_length=NAME_MAX_LENGTH)]
    reach: Literal["read", "full"] = AccessReach.READ.value
    days: StrictInt = DEFAULT_EXPIRY_DAYS


class CreatedAssistantAccessModel(ContractModel):
    """``createAssistantAccess``'s answer.

    Attributes:
        key: The access key, answered this once: the server keeps only its hash.
        access: The access.
    """

    key: str
    access: AssistantAccessModel


class AssistantAccessRevoked(ContractModel):
    """``revokeAssistantAccess``'s answer.

    Attributes:
        ok: Always true.
    """

    ok: bool

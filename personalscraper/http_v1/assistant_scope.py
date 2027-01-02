"""What an assistant's call may reach: the operations closed to it, and the mark the perimeter reads.

The MCP endpoint calls the v1 routes inside the process. It leaves an :class:`AssistantCall` in the
request's ASGI state, which no request from outside can set: the perimeter then takes its actor from
there instead of a session cookie, and refuses what an assistant may never do. The access key itself
never reaches a v1 route, and no v1 route reads an ``Authorization`` header.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from personalscraper.app.accounts.actor import Actor

#: The request-state key the mark travels under.
ASSISTANT_CALL_KEY: Final = "assistant_call"

_SIGNS_IN = "Signs a browser in or out: an assistant holds its access key and no session."
_PASSWORD = "Chooses a password: a credential that would outlive the access."
_SESSIONS = "About the signed-in browsers of the account, which an assistant has no session among."
_ACCESSES = "An access never creates, lists or revokes accesses."
_RIGHTS = "Changes a role, a right or an account: a right given would outlive the access."
_DEVICE = "Binds the calling device to the account's push notifications: an assistant is no such device."

#: Every contract operation that is no tool, each with its reason. A test holds that every
#: operation is a tool or is named here.
CLOSED_OPERATIONS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "signIn": _SIGNS_IN,
        "signInWithPlex": _SIGNS_IN,
        "startPlexSignIn": _SIGNS_IN,
        "signOut": _SIGNS_IN,
        "changeOwnPassword": _PASSWORD,
        "resetAccountPassword": _PASSWORD,
        "createAccount": _PASSWORD,
        "createRole": _RIGHTS,
        "updateRole": _RIGHTS,
        "deleteRole": _RIGHTS,
        "updateAccount": _RIGHTS,
        "setAccountAccess": _RIGHTS,
        "deleteAccount": _RIGHTS,
        "setAccountSharedProfile": "Links Plex profiles to an account.",
        "readOwnSessions": _SESSIONS,
        "revokeOwnSession": _SESSIONS,
        "readAssistantAccesses": _ACCESSES,
        "createAssistantAccess": _ACCESSES,
        "revokeAssistantAccess": _ACCESSES,
        "registerPushDevice": _DEVICE,
        "unregisterPushDevice": _DEVICE,
        "updateSecrets": (
            "Writes secrets: a secret would pass through the assistant, and a changed address would send a "
            "stored one elsewhere."
        ),
    }
)


@dataclass(frozen=True)
class AssistantCall:
    """One tool call, as the perimeter sees it.

    Attributes:
        actor: The access's account, its rights read for this call.
        operation_id: The one operation the call is of: a path that routed elsewhere is refused.
        read_only: Whether the access only reads.
    """

    actor: Actor
    operation_id: str
    read_only: bool

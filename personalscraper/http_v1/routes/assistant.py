"""The accesses an account gives its assistants: read, create, revoke."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.model import AccessReach
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES, SQLITE_MAX_INTEGER
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.mcp import MCP_PATH
from personalscraper.http_v1.models.assistant import (
    AssistantAccessesModel,
    AssistantAccessModel,
    AssistantAccessRevoked,
    CreatedAssistantAccessModel,
    NewAssistantAccessBody,
)

router = APIRouter()

#: ``revokeAssistantAccess`` names an access (404), beside the Problem answers of every operation.
_REVOKE_RESPONSES = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}


@router.get(
    "/auth/assistant-accesses",
    operation_id="readAssistantAccesses",
    response_model=AssistantAccessesModel,
    response_model_exclude_none=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_assistant_accesses(
    request: Request,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> AssistantAccessesModel:
    """The account's accesses, and every account's for an Admin.

    Args:
        request: The incoming request, for the configuration.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The accesses, and where assistants connect.
    """
    views = app_services.assistant_accesses.read(signed_in)
    return AssistantAccessesModel(
        enabled=request.app.state.config.mcp.enabled,
        path=MCP_PATH,
        accesses=[AssistantAccessModel.from_view(view) for view in views],
    )


@router.post(
    "/auth/assistant-accesses",
    operation_id="createAssistantAccess",
    response_model=CreatedAssistantAccessModel,
    response_model_exclude_none=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def create_assistant_access(
    body: NewAssistantAccessBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CreatedAssistantAccessModel:
    """Give the signed-in account a new access; its key is answered this once.

    Args:
        body: The name, the reach and the lifetime.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The key and the access.
    """
    key, view = app_services.assistant_accesses.create(
        signed_in, name=body.name, reach=AccessReach(body.reach), days=body.days
    )
    return CreatedAssistantAccessModel(key=key, access=AssistantAccessModel.from_view(view))


@router.delete(
    "/auth/assistant-accesses/{accessId}",
    operation_id="revokeAssistantAccess",
    response_model=AssistantAccessRevoked,
    status_code=200,
    responses=_REVOKE_RESPONSES,
)
def revoke_assistant_access(
    access_id: Annotated[int, Path(alias="accessId", ge=0, le=SQLITE_MAX_INTEGER, description="the access")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> AssistantAccessRevoked:
    """Revoke an access at once: the account's own, or any for an Admin.

    Args:
        access_id: The access.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        ``{"ok": true}``.
    """
    app_services.assistant_accesses.revoke(signed_in, access_id)
    return AssistantAccessRevoked(ok=True)

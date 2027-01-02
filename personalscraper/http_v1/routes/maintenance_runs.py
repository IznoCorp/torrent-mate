"""Maintenance's actions (K8 DESIGN § 2.4): the catalogue read, and one run asked of the supervisor.

The contract files them under its ``maintenance`` tag. Each route makes ONE call to
``MaintenanceRuns``, which holds every guard of an ask; a busy machine is never a refusal.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.maintenance_runs import (
    MaintenanceActionModel,
    MaintenanceCheckModel,
    MaintenanceCheckReportModel,
    RunActionBody,
)
from personalscraper.http_v1.models.pipeline import RunAnswer

router = APIRouter()


@router.get(
    "/maintenance/actions",
    operation_id="readMaintenanceActions",
    response_model=list[MaintenanceActionModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_maintenance_actions(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[MaintenanceActionModel]:
    """The maintenance actions, how risky each is, and why one cannot run now.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Every action of v1's catalogue, in its order.

    Raises:
        AppForbidden: ``right.missing`` (``system.view``).
    """
    return [MaintenanceActionModel.of(listed) for listed in app_services.system.maintenance.list(signed_in)]


@router.post(
    "/maintenance/actions/{actionId}/run",
    operation_id="runMaintenanceAction",
    response_model=RunAnswer,
    status_code=200,
    responses={**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]},
)
def run_maintenance_action(
    action_id: Annotated[str, Path(alias="actionId", description="the action")],
    body: RunActionBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RunAnswer:
    """Ask one run of an action: queued, never started here.

    Args:
        action_id: The action.
        body: Whether it only previews.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The queued request's state and uid.

    Raises:
        AppForbidden: ``right.missing`` or ``instance.forbidden_write``, before anything is queued.
        AppNotFound: ``maintenance.action_unknown``.
        AppBadRequest: ``request.invalid``, a dry run of an action that has none.
        AppConflict: ``maintenance.duplicate`` or ``maintenance.dry_run_first``.
        AppUnavailable: ``maintenance.journal_unavailable`` or ``library.unavailable``.
    """
    if body.check is None:
        asked = app_services.system.maintenance.run(signed_in, action_id, dry_run=body.dry_run)
    else:
        asked = app_services.system.checks.run(signed_in, action_id, body.check, dry_run=body.dry_run)
    return RunAnswer(state=asked.state, uid=asked.uid)


@router.get(
    "/maintenance/checks",
    operation_id="readMaintenanceChecks",
    response_model=list[MaintenanceCheckModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_maintenance_checks(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[MaintenanceCheckModel]:
    """The library's checks, each with its last result.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Every check, in its declared order.

    Raises:
        AppForbidden: ``right.missing`` (``system.view``).
    """
    return [MaintenanceCheckModel.of(state) for state in app_services.system.checks.list(signed_in)]


@router.get(
    "/maintenance/checks/{check}",
    operation_id="readMaintenanceCheck",
    response_model=MaintenanceCheckReportModel,
    status_code=200,
    responses={**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]},
)
def read_maintenance_check(
    check: Annotated[str, Path(description="the check")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> MaintenanceCheckReportModel:
    """One check with the media it found fault with.

    Args:
        check: The check.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The report.

    Raises:
        AppForbidden: ``right.missing`` (``system.view``).
        AppNotFound: ``maintenance.action_unknown``.
        AppUnavailable: ``library.unavailable``.
    """
    return MaintenanceCheckReportModel.of(app_services.system.checks.read(signed_in, check))

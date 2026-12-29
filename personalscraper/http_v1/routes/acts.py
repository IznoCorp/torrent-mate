"""The ``acts`` routes: the acts asked by hand that wait their turn, and taking one back.

An act is asked by the operation it is (``deleteLibraryItems``, ``discardStagedMedia``…), which answers that it waits
when something holds what it touches. These two say what became of it, and take back one that has not begun.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.acts import QueuedActModel, QueuedActs
from personalscraper.http_v1.models.staging import Acknowledged

router = APIRouter()

#: ``cancelQueuedAct``'s refusals: 404 for an act the account may not take back, beside the 409.
_CANCEL_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}


@router.get(
    "/acts",
    operation_id="readQueuedActs",
    response_model=QueuedActs,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_queued_acts(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> QueuedActs:
    """The acts asked by hand that wait, run, or ended in the last day, and the corrections that wait or run.

    An account reads its own; ``system.view`` reads them all.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acts.
    """
    acts = [QueuedActModel.from_view(one) for one in app_services.acts.read(signed_in)]
    corrections = [QueuedActModel.from_correction(one) for one in app_services.acts.corrections(signed_in)]
    return QueuedActs.of([*acts, *corrections])


@router.delete(
    "/acts/{uid}",
    operation_id="cancelQueuedAct",
    response_model=Acknowledged,
    status_code=200,
    responses=_CANCEL_RESPONSES,
)
def cancel_queued_act(
    uid: Annotated[str, Path(description="the act")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledged:
    """Take back an act that still waits: it never runs.

    Args:
        uid: The act.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppNotFound: ``act.unknown``, no act of that id is the account's to take back.
        AppConflict: ``act.started``, it no longer waits.
    """
    app_services.acts.cancel(signed_in, uid)
    return Acknowledged(ok=True)

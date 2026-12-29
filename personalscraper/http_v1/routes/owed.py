"""The route of what the library's filed media still miss."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.owed import OwedMediaModel, OwedMediumModel, StillInPlexModel

router = APIRouter()


@router.get(
    "/maintenance/owed",
    operation_id="readOwedMedia",
    response_model=OwedMediaModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_owed_media(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> OwedMediaModel:
    """The filed media that miss something (a trailer, their episode titles), and when each is tried again.

    With them, what was deleted and Plex still lists.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The list.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    owed = app_services.owed
    return OwedMediaModel(
        media=[OwedMediumModel.of(fact) for fact in owed.read(signed_in)],
        still_in_plex=[StillInPlexModel.of(fact) for fact in owed.still_in_plex(signed_in)],
    )

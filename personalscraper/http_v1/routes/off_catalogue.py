"""The routes of the episodes the catalogue does not know: the queue, and « it is right ».

The contract files them under its ``library`` tag.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.off_catalogue import (
    AcceptedOffCatalogue,
    AcceptOffCatalogueBody,
    OffCatalogueAnswer,
)

router = APIRouter()


@router.get(
    "/library/off-catalogue",
    operation_id="readOffCatalogue",
    response_model=OffCatalogueAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_off_catalogue(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> OffCatalogueAnswer:
    """The episode files the provider's catalogue does not know, by show, and those said right.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The queue.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return OffCatalogueAnswer.of(app_services.off_catalogue.read(signed_in))


@router.post(
    "/library/off-catalogue/accept",
    operation_id="acceptOffCatalogue",
    response_model=AcceptedOffCatalogue,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def accept_off_catalogue(
    body: AcceptOffCatalogueBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> AcceptedOffCatalogue:
    """Say episodes are right as they are, or take that back; no file is touched.

    Args:
        body: The episodes.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        How many were taken.

    Raises:
        AppConflict: ``library.folders_changed`` when a file is not the one shown, or waits no more; none is taken.
        AppUnavailable: ``library.unavailable``.
    """
    shown = {one.shown() for one in body.episodes}
    taken = app_services.off_catalogue.accept(signed_in, shown, accepted=body.accepted)
    return AcceptedOffCatalogue(episodes=taken)

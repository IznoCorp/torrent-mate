"""The ``trackers`` tag's routes: the configured trackers, and a broken obligation marked seen.

§ 18, DOIT-13, NE-DOIT-PAS-1: each tracker says its own figures or that they are unknown, never one
computed or summed here (C411's client alone applies its site's ratio formula to its site's totals),
and neither route calls a tracker. Each makes ONE call to
:class:`~personalscraper.app.trackers.service.TrackerService`.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.trackers import BrokenObligationModel, TrackerModel

router = APIRouter()

#: ``markBrokenObligationSeen``'s refusals: 404 for no such broken obligation; it declares no 503.
_SEEN_RESPONSES: Final = {
    **{status: answer for status, answer in PROBLEM_RESPONSES.items() if status != 503},
    404: PROBLEM_RESPONSES[400],
}


@router.get(
    "/trackers",
    operation_id="readTrackers",
    response_model=list[TrackerModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_trackers(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[TrackerModel]:
    """Every configured tracker: figures (or unknown), trend, alert threshold and health.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The trackers, in the configuration's order.
    """
    return [TrackerModel.from_tracker(one) for one in app_services.trackers.roster.read(signed_in)]


@router.post(
    "/trackers/{tracker}/broken-obligations/{infoHash}/seen",
    operation_id="markBrokenObligationSeen",
    response_model=BrokenObligationModel,
    status_code=200,
    responses=_SEEN_RESPONSES,
)
def mark_broken_obligation_seen(
    tracker: Annotated[str, Path(description="the tracker's configured name")],
    info_hash: Annotated[str, Path(alias="infoHash", description="the torrent the obligation was owed on")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> BrokenObligationModel:
    """Mark one broken obligation of a tracker seen: it leaves the alert's count and stays listed.

    Args:
        tracker: The tracker's configured name.
        info_hash: The torrent the obligation was owed on.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The broken obligation as it now reads.

    Raises:
        AppNotFound: ``tracker.broken_obligation_not_found``.
    """
    return BrokenObligationModel.from_broken(
        app_services.trackers.roster.mark_broken_obligation_seen(signed_in, tracker, info_hash)
    )

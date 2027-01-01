"""The ``trackers`` tag's routes: the configured trackers, one's ledger, and a broken obligation marked seen.

§ 18, DOIT-13, NE-DOIT-PAS-1: each tracker says its own figures or that they are unknown, never one
computed or summed here (C411's client alone applies its site's ratio formula to its site's totals),
and no route calls a tracker. The ratio module's own measures (form B) are
:class:`~personalscraper.app.trackers.ratio_measures.RatioMeasureService`'s: this environment's grabs and
torrents, never an account's volumes. Each route makes ONE call to its service.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.ratio_keeper import RatioKeeperModel, RatioPassStateModel, RatioRunQueuedModel
from personalscraper.http_v1.models.ratio_measures import RatioCostsModel, TorrentYieldModel
from personalscraper.http_v1.models.trackers import BrokenObligationModel, TrackerLedgerModel, TrackerModel

router = APIRouter()

#: ``readTrackerLedger``'s refusals: 404 for a tracker the configuration does not name.
_LEDGER_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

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


@router.get(
    "/trackers/{tracker}/ledger",
    operation_id="readTrackerLedger",
    response_model=TrackerLedgerModel,
    status_code=200,
    responses=_LEDGER_RESPONSES,
)
def read_tracker_ledger(
    tracker: Annotated[str, Path(description="the tracker's configured name")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> TrackerLedgerModel:
    """One tracker account day by day: volumes, the rate, the room before each threshold and its date.

    Args:
        tracker: The tracker's configured name.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The ledger.

    Raises:
        AppNotFound: ``tracker.not_found``.
    """
    return TrackerLedgerModel.from_ledger(app_services.trackers.roster.read_ledger(signed_in, tracker))


@router.get(
    "/trackers/ratio-costs",
    operation_id="readRatioCosts",
    response_model=RatioCostsModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_ratio_costs(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RatioCostsModel:
    """What this environment's own grabs cost in ratio, by tracker and by period.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The totals, and since when the grabs are recorded.
    """
    return RatioCostsModel.from_costs(app_services.trackers.measures.read_costs(signed_in))


@router.get(
    "/trackers/yields",
    operation_id="readTorrentYields",
    response_model=list[TorrentYieldModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_torrent_yields(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[TorrentYieldModel]:
    """What each torrent of this environment gave back for the room it takes, the removed ones included.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        One per torrent a seed sweep has read.
    """
    return [TorrentYieldModel.from_yield(one) for one in app_services.trackers.measures.read_yields(signed_in)]


@router.get(
    "/trackers/ratio-keeper",
    operation_id="readRatioKeeper",
    response_model=RatioKeeperModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_ratio_keeper(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RatioKeeperModel:
    """The room the ratio torrents take (RWK), every environment's together, and its bounds.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The room; what cannot be read is unknown, never 0.
    """
    return RatioKeeperModel.from_keeper(app_services.trackers.keeper.read(signed_in))


#: The refusals of RWK's read and of « look now ».
_RATIO_RESPONSES: Final = PROBLEM_RESPONSES

#: « Take »'s: 404 for a candidate the last pass does not list.
_TAKE_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}


@router.get(
    "/trackers/ratio-keeper/pass",
    operation_id="readRatioPass",
    response_model=RatioPassStateModel,
    status_code=200,
    responses=_RATIO_RESPONSES,
)
def read_ratio_pass(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RatioPassStateModel:
    """RWK's latest pass and what is pending.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Both.
    """
    return RatioPassStateModel.from_state(app_services.trackers.ratio.read(signed_in))


@router.post(
    "/trackers/ratio-keeper/pass",
    operation_id="runRatioPass",
    response_model=RatioRunQueuedModel,
    status_code=202,
    responses=_RATIO_RESPONSES,
)
def run_ratio_pass(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RatioRunQueuedModel:
    """Ask a pass of RWK now.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The queued request's uid.
    """
    return RatioRunQueuedModel(run_uid=app_services.trackers.ratio.run(signed_in))


@router.post(
    "/trackers/ratio-keeper/candidates/{candidateId}/take",
    operation_id="takeRatioCandidate",
    response_model=RatioRunQueuedModel,
    status_code=202,
    responses=_TAKE_RESPONSES,
)
def take_ratio_candidate(
    candidate_id: Annotated[str, Path(alias="candidateId", description="the candidate of the last pass")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RatioRunQueuedModel:
    """Ask the take of one candidate.

    Args:
        candidate_id: The candidate.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The queued request's uid.
    """
    return RatioRunQueuedModel(run_uid=app_services.trackers.ratio.take(signed_in, candidate_id))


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

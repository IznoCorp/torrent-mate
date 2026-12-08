"""The ``trackers`` tag's cross-seed gestures: cut a pair, search one by hand, exclude it or its title, undo.

§ 19, § 18, NE-DOIT-PAS-3, NE-DOIT-PAS-5, NE-DOIT-PAS-6: a cut removes the cross-seed's own entry and never a
file, a search is queued and said queued, and every refusal is its code. Each route makes ONE call to
:class:`~personalscraper.app.trackers.cross_seed.CrossSeedService`, which calls no tracker.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Body, Depends, Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.cross_seed import (
    CrossSeedCutModel,
    CrossSeedExclusionModel,
    CrossSeedSearchQueuedModel,
    CrossSeedTrackerBody,
)

router = APIRouter()

#: The gestures' refusals: 404 for no such origin in the client.
_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

OriginParam = Annotated[str, Path(alias="infoHash", description="the ORIGIN entry's hash")]


@router.post(
    "/torrents/{infoHash}/cross-seed/{tracker}/cut",
    operation_id="cutCrossSeed",
    response_model=CrossSeedCutModel,
    status_code=200,
    responses=_RESPONSES,
)
def cut_cross_seed(
    info_hash: OriginParam,
    tracker: Annotated[str, Path(description="the other tracker the pair names")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CrossSeedCutModel:
    """« Couper »: the cross-seed's own entry leaves without its files, and the pair is excluded.

    Args:
        info_hash: The origin's hash.
        tracker: The pair's tracker.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The entries that left and those whose obligation was released.

    Raises:
        AppNotFound: ``download.not_found``, the client holds no such origin.
        AppConflict: ``cross_seed.not_running``, the pair does not run.
        AppUnavailable: ``download.client_unavailable``, no download client answers.
    """
    return CrossSeedCutModel.from_cut(app_services.trackers.cross_seed.cut(signed_in, info_hash, tracker))


@router.post(
    "/torrents/{infoHash}/cross-seed/search",
    operation_id="searchCrossSeed",
    response_model=CrossSeedSearchQueuedModel,
    status_code=202,
    responses=_RESPONSES,
)
def search_cross_seed(
    info_hash: OriginParam,
    body: Annotated[CrossSeedTrackerBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CrossSeedSearchQueuedModel:
    """« Chercher un cross-seed »: queue one search, on one pair or on every one that may be searched.

    Args:
        info_hash: The origin's hash.
        body: The pair's tracker, or ``null`` for every pair.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The pairs the search covers and when it may start.

    Raises:
        AppBadRequest: ``request.invalid``, a tracker nothing names.
        AppNotFound: ``download.not_found``, the client holds no such origin.
        AppConflict: ``cross_seed.engine_off``, ``cross_seed.not_searchable`` or ``cross_seed.duplicate``.
        AppUnavailable: ``download.client_unavailable``, no download client answers.
    """
    return CrossSeedSearchQueuedModel.from_asked(
        app_services.trackers.cross_seed.search(signed_in, info_hash, body.tracker)
    )


@router.put(
    "/torrents/{infoHash}/cross-seed/exclusions",
    operation_id="writeCrossSeedExclusion",
    response_model=CrossSeedExclusionModel,
    status_code=200,
    responses=_RESPONSES,
)
def write_cross_seed_exclusion(
    info_hash: OriginParam,
    body: Annotated[CrossSeedTrackerBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CrossSeedExclusionModel:
    """Exclude one pair from the engine's passes, or, with ``null``, the whole title.

    Args:
        info_hash: The origin's hash.
        body: The pair's tracker, or ``null`` for the title, whose running pairs are then cut.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The exclusion as it now reads.

    Raises:
        AppBadRequest: ``request.invalid``, a tracker nothing names.
        AppNotFound: ``download.not_found``, the client holds no such origin.
        AppUnavailable: ``download.client_unavailable``, no download client answers.
    """
    return CrossSeedExclusionModel.from_exclusion(
        app_services.trackers.cross_seed.exclude(signed_in, info_hash, body.tracker)
    )


@router.delete(
    "/torrents/{infoHash}/cross-seed/exclusions",
    operation_id="undoCrossSeedExclusion",
    response_model=CrossSeedExclusionModel,
    status_code=200,
    responses=_RESPONSES,
)
def undo_cross_seed_exclusion(
    info_hash: OriginParam,
    body: Annotated[CrossSeedTrackerBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CrossSeedExclusionModel:
    """Lift an exclusion, of one pair or of the whole title; no pair's state moves.

    Args:
        info_hash: The origin's hash.
        body: The pair's tracker, or ``null`` for the title.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The exclusion as it now reads.

    Raises:
        AppNotFound: ``download.not_found``, the client holds no such origin.
        AppUnavailable: ``download.client_unavailable``, no download client answers.
    """
    return CrossSeedExclusionModel.from_exclusion(
        app_services.trackers.cross_seed.undo(signed_in, info_hash, body.tracker)
    )

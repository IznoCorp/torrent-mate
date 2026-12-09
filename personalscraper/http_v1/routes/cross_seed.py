"""The ``trackers`` tag's cross-seed gestures: cut, search, exclude and undo, and the upload's four operations.

§ 19, § 18, NE-DOIT-PAS-3, NE-DOIT-PAS-5, NE-DOIT-PAS-6: a cut removes the cross-seed's own entry and never a
file, a search or a publication is queued and said queued, and every refusal is its code. Each route makes ONE
call, to :class:`~personalscraper.app.trackers.cross_seed.CrossSeedService`, which calls no tracker, or to
:class:`~personalscraper.app.trackers.publication.UploadService`, which sends nothing: of a tracker it reads
the options and a draft's list, and deletes a draft the person asked it to.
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
    CrossSeedDraftDiscardedModel,
    CrossSeedExclusionModel,
    CrossSeedSearchQueuedModel,
    CrossSeedTrackerBody,
    CrossSeedUploadQueuedModel,
    CrossSeedUploadSettledModel,
    PublicationSheetModel,
    SettleCrossSeedUploadBody,
    UploadCrossSeedBody,
)

router = APIRouter()

#: The gestures' refusals: 404 for no such origin in the client.
_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

#: The sheet's refusals: a read answers no 409.
_READ_RESPONSES: Final = {status: answer for status, answer in _RESPONSES.items() if status != 409}

OriginParam = Annotated[str, Path(alias="infoHash", description="the ORIGIN entry's hash")]
TrackerParam = Annotated[str, Path(description="the tracker the torrent is published on — one of the pair's")]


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


@router.get(
    "/torrents/{infoHash}/cross-seed/{tracker}/upload",
    operation_id="readCrossSeedUpload",
    response_model=PublicationSheetModel,
    status_code=200,
    responses=_READ_RESPONSES,
)
def read_cross_seed_upload(
    info_hash: OriginParam,
    tracker: TrackerParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> PublicationSheetModel:
    """What publishing one origin on one tracker would send, whatever the switches say.

    Args:
        info_hash: The origin's hash.
        tracker: Where it would be published.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The sheet, its digest and its issues.

    Raises:
        AppBadRequest: ``request.invalid``, a tracker nothing names.
        AppNotFound: ``download.not_found``, the client holds no such origin.
        AppUnavailable: ``download.client_unavailable`` or ``library.unavailable``.
    """
    return PublicationSheetModel.from_sheet(app_services.trackers.uploads.sheet(signed_in, info_hash, tracker))


@router.post(
    "/torrents/{infoHash}/cross-seed/{tracker}/upload",
    operation_id="uploadCrossSeed",
    response_model=CrossSeedUploadQueuedModel,
    status_code=202,
    responses=_RESPONSES,
)
def upload_cross_seed(
    info_hash: OriginParam,
    tracker: TrackerParam,
    body: Annotated[UploadCrossSeedBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CrossSeedUploadQueuedModel:
    """« Créer et publier un torrent », or its draft: queue one ask of the sheet the person read.

    Args:
        info_hash: The origin's hash.
        tracker: Where it is published.
        body: The sheet's digest and the act asked.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The queued ask.

    Raises:
        AppBadRequest: ``request.invalid``, a tracker nothing names.
        AppNotFound: ``download.not_found``, the client holds no such origin.
        AppConflict: ``cross_seed.duplicate``, ``.engine_off``, ``.not_uploadable``,
            ``.already_published``, ``.unanswered``, ``.draft_exists`` or ``.sheet_changed``.
        AppUnavailable: ``download.client_unavailable`` or ``library.unavailable``.
    """
    return CrossSeedUploadQueuedModel.from_queued(
        app_services.trackers.uploads.upload(signed_in, info_hash, tracker, sheet=body.sheet, act=body.act)
    )


@router.put(
    "/torrents/{infoHash}/cross-seed/{tracker}/upload/outcome",
    operation_id="settleCrossSeedUpload",
    response_model=CrossSeedUploadSettledModel,
    status_code=200,
    responses=_RESPONSES,
)
def settle_cross_seed_upload(
    info_hash: OriginParam,
    tracker: TrackerParam,
    body: Annotated[SettleCrossSeedUploadBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CrossSeedUploadSettledModel:
    """The person's word about an unanswered publication, or a draft; nothing is sent.

    Args:
        info_hash: The origin's hash.
        tracker: The pair's tracker.
        body: Whether it is on the tracker's site.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What was recorded.

    Raises:
        AppBadRequest: ``request.invalid``, a tracker nothing names.
        AppNotFound: ``download.not_found``, the client holds no such origin.
        AppConflict: ``cross_seed.not_uploadable``, nothing of the pair waits for that word.
        AppUnavailable: ``download.client_unavailable``.
    """
    return CrossSeedUploadSettledModel.from_settled(
        app_services.trackers.uploads.settle(signed_in, info_hash, tracker, published=body.published)
    )


@router.delete(
    "/torrents/{infoHash}/cross-seed/{tracker}/upload/draft",
    operation_id="discardCrossSeedDraft",
    response_model=CrossSeedDraftDiscardedModel,
    status_code=200,
    responses=_RESPONSES,
)
def discard_cross_seed_draft(
    info_hash: OriginParam,
    tracker: TrackerParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CrossSeedDraftDiscardedModel:
    """« Supprimer le brouillon »: delete it from its tracker now, and take its entry back without its files.

    Args:
        info_hash: The origin's hash.
        tracker: The draft's tracker.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The deletion.

    Raises:
        AppBadRequest: ``request.invalid``, a tracker nothing names.
        AppNotFound: ``download.not_found``, the client holds no such origin.
        AppConflict: ``cross_seed.no_draft``, ``.draft_missing`` or ``.duplicate``.
        AppUnavailable: ``cross_seed.tracker_unavailable`` or ``download.client_unavailable``.
    """
    return CrossSeedDraftDiscardedModel.from_discarded(
        app_services.trackers.uploads.discard(signed_in, info_hash, tracker)
    )

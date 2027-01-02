"""The ``trackers`` tag's torrent routes: the client's entries, the seed obligations, and a removal.

§ 18, NE-DOIT-PAS-5, NE-DOIT-PAS-6: each entry and each obligation says what the engine holds and nothing it
computes in the client's stead; a removal is the operator's own gesture, and it releases what it ends. Each
route makes ONE call to :class:`~personalscraper.app.trackers.service.DownloadService`.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Body, Depends, Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.downloads import (
    DownloadsModel,
    ObligationModel,
    ObligationsModel,
    RemovedDownloadModel,
    RemoveDownloadBody,
)

router = APIRouter()

#: ``removeDownload``'s refusals: 404 for no such entry.
_REMOVE_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}


@router.get(
    "/acquisition/downloads",
    operation_id="readDownloads",
    response_model=DownloadsModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_downloads(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DownloadsModel:
    """Every entry the download client holds, one per tracker it is active on.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The entries; ``clientAvailable`` false and none when no client answers.
    """
    return DownloadsModel.from_downloads(app_services.trackers.downloads.read(signed_in))


@router.get(
    "/acquisition/obligations",
    operation_id="readObligations",
    response_model=ObligationsModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_obligations(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ObligationsModel:
    """Every seeding obligation, open or ended, newest first.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The obligations.
    """
    obligations = app_services.trackers.downloads.read_obligations(signed_in)
    return ObligationsModel(items=[ObligationModel.from_obligation(one) for one in obligations])


@router.delete(
    "/acquisition/downloads/{infoHash}",
    operation_id="removeDownload",
    response_model=RemovedDownloadModel,
    status_code=200,
    responses=_REMOVE_RESPONSES,
)
def remove_download(
    info_hash: Annotated[str, Path(alias="infoHash", description="the entry's own hash")],
    body: Annotated[RemoveDownloadBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RemovedDownloadModel:
    """« Retirer de qBittorrent »: an entry and every entry sharing its files leave the client.

    Args:
        info_hash: The entry's own hash.
        body: Whether the files leave the disk with it.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The entries that left, the trackers whose obligation was released, the entries whose files stayed.

    Raises:
        AppNotFound: ``download.not_found``, no entry of this instance holds that hash.
        AppUnavailable: ``download.client_unavailable``, no download client answers;
            ``library.obligations_unreadable``, what the torrents owe is not known yet.
    """
    return RemovedDownloadModel.from_removal(
        app_services.trackers.downloads.remove(signed_in, info_hash, body.delete_files)
    )

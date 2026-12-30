"""The routes of the episodes the catalogue does not know: the queue, « it is right », a correction, its undo.

The contract files them under its ``library`` tag. Each route makes one service call, the queue's read two.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.acts.service import QueuedAct
from personalscraper.app.library.episode_correction import EpisodeTarget
from personalscraper.app.library.identity import Provider
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.off_catalogue import (
    AcceptedOffCatalogue,
    AcceptOffCatalogueBody,
    CorrectEpisodeBody,
    CorrectionBody,
    CorrectionClosed,
    EpisodeCorrected,
    EpisodeCorrectionPreview,
    OffCatalogueAnswer,
)

router = APIRouter()

_RESPONSES = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

_FileId = Annotated[int, Path(alias="fileId", description="the file, by its `id` in the queue")]
_Number = Annotated[int, Query(ge=0, le=9999)]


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
    """The episode files the provider's catalogue does not know, by show, and the corrections made lately.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The queue.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return OffCatalogueAnswer.of(app_services.off_catalogue.read(signed_in), app_services.corrections.lately(signed_in))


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


@router.get(
    "/library/off-catalogue/{fileId}/correction",
    operation_id="previewEpisodeCorrection",
    response_model=EpisodeCorrectionPreview,
    status_code=200,
    responses=_RESPONSES,
)
def preview_episode_correction(
    file_id: _FileId,
    season: _Number,
    episode: _Number,
    last_episode: Annotated[_Number, Query(alias="lastEpisode")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    to_provider: Annotated[
        Provider | None, Query(alias="toProvider", description="the other show's provider, with `toProviderId`")
    ] = None,
    to_provider_id: Annotated[
        str | None, Query(alias="toProviderId", description="its id there; absent, the file stays in its show")
    ] = None,
) -> EpisodeCorrectionPreview:
    """Every name a correction would write, or why it cannot be done; nothing is touched.

    Args:
        file_id: The file.
        season: The season it is said to be of, 0 for a special.
        episode: Its first episode.
        last_episode: Its last one.
        signed_in: The signed-in actor.
        app_services: The application services.
        to_provider: The provider of the show the file belongs to, when it is another.
        to_provider_id: That show's id there.

    Returns:
        The preview.

    Raises:
        AppNotFound: ``library.file_not_waiting`` when the file does not wait any more.
        AppUnavailable: ``library.unavailable``.
    """
    show = None if to_provider is None or to_provider_id is None else (to_provider.value, to_provider_id)
    target = EpisodeTarget(season, episode, last_episode, show)
    return EpisodeCorrectionPreview.of(app_services.corrections.preview(signed_in, file_id, target))


@router.post(
    "/library/off-catalogue/{fileId}/correct",
    operation_id="correctEpisode",
    response_model=EpisodeCorrected,
    status_code=200,
    responses=_RESPONSES,
)
def correct_episode(
    file_id: _FileId,
    body: CorrectEpisodeBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> EpisodeCorrected:
    """Rename a file and its companions as another episode, of its show or of another; nothing is overwritten.

    Args:
        file_id: The file.
        body: What it is, and the preview confirmed.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What was done, or that it waits its turn.

    Raises:
        AppNotFound: ``library.file_not_waiting`` when the file does not wait any more; nothing is touched.
        AppConflict: ``library.folders_changed`` or ``library.correction_refused``; everything is where it was.
        AppUnavailable: ``library.unavailable``.
    """
    answer = app_services.acts.correct_episode(signed_in, file_id, body.target(), seen=body.seen)
    return EpisodeCorrected.of(answer.uid if isinstance(answer, QueuedAct) else answer)


@router.post(
    "/library/off-catalogue/corrections/{correctionId}/undo",
    operation_id="undoEpisodeCorrection",
    response_model=EpisodeCorrected,
    status_code=200,
    responses=_RESPONSES,
)
def undo_episode_correction(
    correction_id: Annotated[int, Path(alias="correctionId", description="the correction")],
    body: CorrectionBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> EpisodeCorrected:
    """Put a corrected file, its companions and its NFO back where they were.

    Args:
        correction_id: The correction.
        body: Which one the page showed.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What was put back, or that it waits its turn.

    Raises:
        AppNotFound: ``library.correction_gone`` when no such correction stands.
        AppConflict: ``library.correction_refused``; everything is as it was.
    """
    answer = app_services.acts.undo_correction(signed_in, correction_id, seen=body.seen)
    return EpisodeCorrected.of(answer.uid if isinstance(answer, QueuedAct) else answer)


@router.post(
    "/library/off-catalogue/corrections/{correctionId}/dismiss",
    operation_id="dismissEpisodeCorrection",
    response_model=CorrectionClosed,
    status_code=200,
    responses=_RESPONSES,
)
def dismiss_episode_correction(
    correction_id: Annotated[int, Path(alias="correctionId", description="the correction")],
    body: CorrectionBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CorrectionClosed:
    """Close a correction whose undo will not go: every file stays where it is, and can be corrected again.

    Args:
        correction_id: The correction.
        body: Which one the page showed.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What was closed, or that it waits its turn.

    Raises:
        AppNotFound: ``library.correction_gone`` when no such correction stands.
        AppConflict: ``library.folders_changed`` when it can be undone, or may be later;
            ``library.correction_refused`` when the seeding records could not follow; it stands then.
    """
    act = app_services.acts.close_correction(signed_in, correction_id, seen=body.seen)
    return CorrectionClosed(
        status="done" if act is None else "queued", act=None if act is None else act.uid, correction=correction_id
    )

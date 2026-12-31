"""The ``staging`` routes: the staging's buckets, the staged medium's verbs, its destinations and its copies.

Each route makes ONE call to the tunnels' services (``StagedMedia``, ``CardReads``) and answers the
contract's body. The verbs' domain refusals are answered here, each under the code that says it
(product-intent § 14.3, NE-DOIT-PAS-3): a ``mediaId`` no staged folder has is 404
``media.not_found`` on every verb; the state a verb cannot act from is a 409 of its own code; the
read-only instance's ceiling refuses every write before the verb runs (the perimeter), so a staging
clone never deletes a folder.
"""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Body, Depends, Path, Query
from fastapi.responses import JSONResponse

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acts.service import QueuedAct
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.model import ActVerb
from personalscraper.app.tunnels.refusals import staged_answers
from personalscraper.app.tunnels.staging import (
    StagedMediumNotFound,
)
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.acts import ActQueued
from personalscraper.http_v1.models.staging import (
    Acknowledged,
    ContinueAsk,
    CopiesModel,
    DeletedModel,
    DeleteQuarantinedAsk,
    DeleteQuarantinedResult,
    DiscardedModel,
    EnqueueAsk,
    EnqueuedModel,
    QuarantinedChoice,
    QuarantinedDeletion,
    QuarantinedModel,
    QuarantineModel,
    ReclassifiedModel,
    ReclassifyAsk,
    RemovalAsk,
    RestoredModel,
    ReturnQuarantinedResult,
    StagingBucketsModel,
    StagingDestinationModel,
)
from personalscraper.logger import get_logger

router = APIRouter()

log = get_logger("http_v1.routes.staging")

#: The verbs' refusals: the contract declares 404 for a ``mediaId`` no staged folder has.
_VERB_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

#: The answers of a verb its tunnel, or a writer of the staging, may hold: 202 when it waits its turn.
_QUEUED_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    202: {"model": ActQueued, "description": "Something holds the medium: the act waits its turn."},
    **_VERB_RESPONSES,
}

#: ``readStagedMediaCopies``'s refusals: it changes nothing (no 409).
_COPIES_RESPONSES: Final = {status: answer for status, answer in _VERB_RESPONSES.items() if status != 409}

MediaIdParam = Annotated[str, Path(alias="mediaId", description="the staged item")]


def _waits(queued: QueuedAct) -> JSONResponse:
    """Answer an act that waits its turn.

    Args:
        queued: The act.

    Returns:
        202, naming it.
    """
    return JSONResponse(ActQueued.of(queued).model_dump(by_alias=True), status_code=202)


@router.get(
    "/staging/media",
    operation_id="readStaging",
    response_model=StagingBucketsModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_staging(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    scenario: Annotated[
        Literal["real", "loaded"] | None,
        Query(
            description=(
                "THE MAQUETTE'S DATA DIAL, not a parameter of the operation: v1 ignores it and answers the one "
                "body of data it holds."
            )
        ),
    ] = None,
) -> StagingBucketsModel:
    """The staging's three buckets, as the actor may see them.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        scenario: The maquette's data dial; ignored.

    Returns:
        ``stuck``, ``moving`` and ``settled``, each a list of cards.
    """
    del scenario  # the maquette's dial: v1 has one world
    return StagingBucketsModel.from_buckets(app_services.tunnels.cards().staging(signed_in))


@router.post(
    "/staging/media/{mediaId}/continue",
    operation_id="continueStagedMedia",
    response_model=Acknowledged,
    status_code=200,
    responses=_VERB_RESPONSES,
)
def continue_staged_media(
    media_id: MediaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    ask: Annotated[ContinueAsk | None, Body()] = None,
) -> Acknowledged:
    """Resume the tunnel carrying a staged medium (« Continuer »).

    ``left`` leaves the folder as it is: the decision waiting on it is dismissed, and nothing asks again
    until the person does. Any other outcome resumes, a folder left as it is taken up again, and so does
    ``left`` where no decision waits; ``resolved`` agrees with a candidate. A title is no identity:
    ``choice`` is logged, not applied, and a pick is applied by ``resolveDecision``, which the interface
    calls where a decision waits or was left.

    Args:
        media_id: The staged medium.
        signed_in: The signed-in actor.
        app_services: The application services.
        ask: The outcome agreed with, and the title picked.

    Returns:
        The acknowledgement.

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``staging.not_in_tunnel``, or ``library.locked``.
    """
    if ask is not None and ask.choice is not None:
        log.warning("http_v1.staging.choice_not_applied", media_id=media_id, outcome=ask.outcome)
    with staged_answers():
        if ask is not None and ask.outcome == "left":
            app_services.tunnels.staged.leave(signed_in, media_id, app_services.tunnels.decisions.dismiss_waiting_on)
        else:
            app_services.tunnels.staged.continue_(signed_in, media_id, app_services.tunnels.decisions.take_up_folder)
    return Acknowledged(ok=True)


@router.post(
    "/staging/media/{mediaId}/discard",
    operation_id="discardStagedMedia",
    response_model=DiscardedModel,
    status_code=200,
    responses=_QUEUED_RESPONSES,
)
def discard_staged_media(
    media_id: MediaIdParam,
    ask: RemovalAsk,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Any:
    """Move a staged medium into the quarantine, journaled (« Abandonner »).

    Args:
        media_id: The staged medium.
        ask: The videos shown as going.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Where it was put, and whether the journal holds the move (``quarantine_path`` on the wire); 202 while its
        tunnel runs, which stops at its next step.

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``library.folders_changed`` when the videos are not those shown; nothing is touched.
        AppForbidden: ``right.missing`` for a folder holding files of requesters the actor does not see.
        AppUnavailable: ``library.unavailable`` when the journal does not answer.
    """
    discarded = app_services.acts.discard_staged(signed_in, media_id, ask.confirmed(), ask.journey_id)
    if isinstance(discarded, QueuedAct):
        return _waits(discarded)
    return DiscardedModel.from_discarded(discarded).model_dump(by_alias=True)


@router.post(
    "/staging/media/{mediaId}/enqueue",
    operation_id="enqueueForResolution",
    response_model=EnqueuedModel,
    status_code=200,
    responses=_QUEUED_RESPONSES,
)
def enqueue_for_resolution(
    media_id: MediaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    ask: Annotated[EnqueueAsk | None, Body()] = None,
) -> EnqueuedModel | JSONResponse:
    """File a pending decision for a staged medium, seeded with the providers' candidates.

    Args:
        media_id: The staged medium.
        signed_in: The signed-in actor.
        app_services: The application services.
        ask: The kind an unsorted item is enqueued under.

    Returns:
        The decision filed, or the one already pending; ``candidatesSeeded`` false when no
        provider answered. 202 while its tunnel runs, or a writer of the staging is alive and an unsorted item
        would be reclassed.

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``staging.not_enqueueable`` or ``staging.place_taken``.
        AppBadRequest: ``request.invalid`` naming ``mediaKind`` for an unsorted item with none.
        AppUnavailable: ``library.unavailable``.
    """
    media_kind = ask.media_kind if ask is not None else None
    enqueued = app_services.acts.enqueue_staged(signed_in, media_id, media_kind)
    if isinstance(enqueued, QueuedAct):
        return _waits(enqueued)
    return EnqueuedModel.from_enqueued(enqueued)


@router.delete(
    "/staging/media/{mediaId}",
    operation_id="deleteStagedMedia",
    response_model=DeletedModel,
    status_code=200,
    responses=_QUEUED_RESPONSES,
)
def delete_staged_media(
    media_id: MediaIdParam,
    ask: Annotated[RemovalAsk, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DeletedModel | JSONResponse:
    """Remove a staged medium from the disk, journaled (« Supprimer »).

    Args:
        media_id: The staged medium.
        ask: The videos shown as going.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether the journal holds the deletion; 202 while its tunnel runs, which stops at its next step.

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``library.folders_changed`` when the videos are not those shown; nothing is touched.
        AppForbidden: ``right.missing`` for a folder holding files of requesters the actor does not see.
        AppUnavailable: ``library.unavailable`` when the journal does not answer.
        AppForbidden: ``instance.forbidden_write`` on the staging clone, from the perimeter.
    """
    deleted = app_services.acts.delete_staged(signed_in, media_id, ask.confirmed(), ask.journey_id)
    if isinstance(deleted, QueuedAct):
        return _waits(deleted)
    return DeletedModel(ok=True, journaled=deleted.journaled)


@router.get(
    "/staging/quarantine",
    operation_id="readQuarantine",
    response_model=QuarantineModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_quarantine(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> QuarantineModel:
    """What the staging's quarantine holds.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Each entry, its size, where it came from, why it would be kept if anything needs it, and whether an act on it
        already waits its turn; and the disks that could not be read.

    Raises:
        AppUnavailable: ``staging.quarantine_unreadable`` when what it holds is not known.
    """
    with staged_answers():
        entries = app_services.tunnels.quarantine.read(signed_in)
        away = app_services.tunnels.quarantine.disks_away(signed_in)
    going = app_services.acts.quarantined_waiting(signed_in, ActVerb.DELETE_QUARANTINED)
    returning = app_services.acts.quarantined_waiting(signed_in, ActVerb.RETURN_QUARANTINED)
    return QuarantineModel(
        entries=[
            QuarantinedModel.from_entry(one, deletion_queued=one.id in going, return_queued=one.id in returning)
            for one in entries
        ],
        disks_away=list(away),
    )


@router.delete(
    "/staging/quarantine",
    operation_id="deleteQuarantined",
    response_model=DeleteQuarantinedResult,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def delete_quarantined(
    ask: DeleteQuarantinedAsk,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DeleteQuarantinedResult:
    """Delete entries of the staging's quarantine for good, journaled.

    Args:
        ask: The entries chosen, each as it was shown.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What became of each: deleted, gone already, kept and why, waiting its turn while a writer holds the staging,
        or not tried once something stopped the request after its first entry.

    Raises:
        AppUnavailable: ``library.unavailable`` when the journal does not answer, or
            ``staging.quarantine_unreadable`` when what the quarantine holds is not known; nothing was deleted.
        AppForbidden: ``instance.forbidden_write`` for a quarantine outside a sandbox's roots; ``right.missing`` when
            one is a library folder's, without ``library.delete``.
    """
    answers = app_services.acts.delete_quarantined(signed_in, [(one.id, one.state) for one in ask.entries])
    return DeleteQuarantinedResult(entries=[QuarantinedDeletion.from_answer(one) for one in answers])


@router.post(
    "/staging/quarantine/return",
    operation_id="returnQuarantined",
    response_model=ReturnQuarantinedResult,
    status_code=200,
    responses=_VERB_RESPONSES,
)
def return_quarantined(
    ask: QuarantinedChoice,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ReturnQuarantinedResult:
    """Give a library folder back the files its correction moved out of it.

    Args:
        ask: The entry, as it was shown.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What became of each file, or the act that waits while something holds the folder.

    Raises:
        AppNotFound: ``media.not_found`` when nothing of that name is kept.
        AppConflict: ``quarantine.not_returnable``, ``quarantine.folder_gone``, ``library.folders_changed``
            or ``library.folder_unreadable``.
        AppUnavailable: ``library.unavailable`` when the journal does not answer, or
            ``staging.quarantine_unreadable`` when what is kept is not known.
    """
    given = app_services.acts.return_quarantined(signed_in, ask.id, seen=ask.state)
    return ReturnQuarantinedResult.from_given(given)


@router.post(
    "/staging/media/{mediaId}/reclassify",
    operation_id="reclassifyStagedMedia",
    response_model=ReclassifiedModel,
    status_code=200,
    responses=_QUEUED_RESPONSES,
)
def reclassify_staged_media(
    media_id: MediaIdParam,
    ask: ReclassifyAsk,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ReclassifiedModel | JSONResponse:
    """File a staged medium into a non-medium directory (« Ce n'est pas un média »).

    The journey waiting on it ends, its request searched again without that release, and its decision is dismissed.
    While several journeys use the folder, the files of the one named go alone.

    Args:
        media_id: The staged medium.
        ask: The destination, and the journey said to be no medium.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Where it was filed, and the medium's ``mediaId`` there: its restore's address. 202 while a run or another
        writer is at work: the act waits its turn.

    Raises:
        AppNotFound: ``media.not_found``.
        AppBadRequest: ``request.invalid`` naming ``destination``.
        AppConflict: ``staging.place_taken``, ``staging.in_tunnel`` while a tunnel carrying it runs, or
            ``library.folders_changed`` when several journeys use the folder and neither one nor all of them are named.
        AppForbidden: ``right.missing`` for a folder holding files of requesters the actor does not see.
    """
    reclassified = app_services.acts.reclassify_staged(
        signed_in, media_id, ask.destination, ask.journey_id, ask.journeys
    )
    if isinstance(reclassified, QueuedAct):
        return _waits(reclassified)
    return ReclassifiedModel(ok=True, destination=reclassified.destination, media_id=reclassified.media_id)


@router.delete(
    "/staging/media/{mediaId}/reclassify",
    operation_id="restoreReclassifiedMedia",
    response_model=RestoredModel,
    status_code=200,
    responses=_QUEUED_RESPONSES,
)
def restore_reclassified_media(
    media_id: MediaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RestoredModel | JSONResponse:
    """Put a reclassified medium back where it came from, its journeys, their requests and its question as they were.

    Args:
        media_id: The medium, where it was reclassified to.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The files that stay where they were filed, another having their place in the folder; 202 while a run or another
        writer is at work: the act waits its turn.

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``staging.not_reclassified``, ``staging.place_taken``, or ``staging.in_tunnel`` while a
            tunnel on its way carries it where it is.
        AppForbidden: ``right.missing`` for a folder holding files of requesters the actor does not see.
    """
    restored = app_services.acts.restore_reclassified(signed_in, media_id)
    if isinstance(restored, QueuedAct):
        return _waits(restored)
    return RestoredModel(ok=True, left=list(restored.left))


@router.get(
    "/staging/destinations",
    operation_id="readStagingDestinations",
    response_model=list[StagingDestinationModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_staging_destinations(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[StagingDestinationModel]:
    """The directories a non-medium folder is filed into, as the configuration declares them.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Them, in the configuration's order.
    """
    return [
        StagingDestinationModel.from_destination(one) for one in app_services.tunnels.staged.destinations(signed_in)
    ]


@router.get(
    "/staging/media/{mediaId}/copies",
    operation_id="readStagedMediaCopies",
    response_model=CopiesModel,
    status_code=200,
    responses=_COPIES_RESPONSES,
)
def read_staged_media_copies(
    media_id: MediaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    journey_id: Annotated[str | None, Query(alias="journeyId")] = None,
) -> CopiesModel:
    """What a staged folder holds, and whether the staging holds the only copy of it.

    Args:
        media_id: The staged medium.
        signed_in: The signed-in actor.
        app_services: The application services.
        journey_id: The journey whose card asks: while others use the folder, its own files alone are answered.

    Returns:
        Its videos, and ``keeps_files``, ``only_copy`` or ``unknown``.

    Raises:
        AppNotFound: ``media.not_found``, for a medium whose card the actor does not read too: the answer
            tells nothing of it.
    """
    with staged_answers():
        if not signed_in.holds(Right.ACQUISITION_SEE_OTHERS):
            staging = app_services.tunnels.cards().staging(signed_in)
            cards = (*staging.stuck, *staging.moving, *staging.settled)
            if media_id not in {one for card in cards for one in (card.media_id, card.removal_media_id)}:
                raise StagedMediumNotFound(media_id)
        contents = app_services.tunnels.staged.contents(signed_in, media_id, journey_id)
    return CopiesModel.from_contents(contents)

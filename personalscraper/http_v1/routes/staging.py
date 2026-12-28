"""The ``staging`` routes: the staging's buckets, the staged medium's verbs, its destinations and its copies.

Each route makes ONE call to the tunnels' services (``StagedMedia``, ``CardReads``) and answers the
contract's body. The verbs' domain refusals are answered here, each under the code that says it
(product-intent § 14.3, NE-DOIT-PAS-3): a ``mediaId`` no staged folder has is 404
``media.not_found`` on every verb; the state a verb cannot act from is a 409 of its own code; the
read-only instance's ceiling refuses every write before the verb runs (the perimeter), so a staging
clone never deletes a folder.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Body, Depends, Path, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppForbidden,
    AppInternalError,
    AppNotFound,
    AppRefusal,
    AppUnavailable,
    RefusalCode,
)
from personalscraper.app.services import AppServices
from personalscraper.app.tunnels.model import IllegalMove, MediumFiled
from personalscraper.app.tunnels.staging import (
    InTunnel,
    KindRequired,
    LibraryUnavailable,
    NotEnqueueable,
    NotInTunnel,
    NotReclassified,
    OutsideSandbox,
    PlaceTaken,
    StagedMediumNotFound,
    StagingMoveFailed,
    UnknownDestination,
)
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.staging import (
    Acknowledged,
    ContinueAsk,
    CopiesModel,
    DeletedModel,
    DiscardedModel,
    EnqueueAsk,
    EnqueuedModel,
    ReclassifiedModel,
    ReclassifyAsk,
    StagingBucketsModel,
    StagingDestinationModel,
)
from personalscraper.logger import get_logger

router = APIRouter()

log = get_logger("http_v1.routes.staging")

#: The verbs' refusals: the contract declares 404 for a ``mediaId`` no staged folder has.
_VERB_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

#: ``readStagedMediaCopies``'s refusals: it changes nothing (no 409).
_COPIES_RESPONSES: Final = {status: answer for status, answer in _VERB_RESPONSES.items() if status != 409}

MediaIdParam = Annotated[str, Path(alias="mediaId", description="the staged item")]


#: Each domain refusal of the staged verbs, in the order they are matched (a subclass before its base),
#: and the refusal answering it: ``NotEnqueueable`` is a ``StagedMediumNotFound``; ``InTunnel`` and ``MediumFiled`` are
#: ``IllegalMove`` that are not a lock (row 119).
_REFUSALS: Final[tuple[tuple[type[Exception], Callable[[], AppRefusal]], ...]] = (
    (
        NotEnqueueable,
        lambda: AppConflict(
            "The staged medium is not one a decision resolves.", code=RefusalCode.STAGING_NOT_ENQUEUEABLE
        ),
    ),
    (StagedMediumNotFound, lambda: AppNotFound("No staged folder has this id.", code=RefusalCode.MEDIA_NOT_FOUND)),
    (
        NotInTunnel,
        lambda: AppConflict("No tunnel carries the staged medium.", code=RefusalCode.STAGING_NOT_IN_TUNNEL),
    ),
    (
        NotReclassified,
        lambda: AppConflict("The staged medium was never reclassified.", code=RefusalCode.STAGING_NOT_RECLASSIFIED),
    ),
    (PlaceTaken, lambda: AppConflict("A folder of that name holds the place.", code=RefusalCode.STAGING_PLACE_TAKEN)),
    (
        InTunnel,
        lambda: AppConflict(
            "A tunnel that does not run carries the staged medium.", code=RefusalCode.STAGING_IN_TUNNEL
        ),
    ),
    (
        MediumFiled,
        lambda: AppConflict("The tunnel's medium is filed: it left the staging.", code=RefusalCode.TUNNEL_MEDIUM_FILED),
    ),
    (
        IllegalMove,
        lambda: AppConflict("The tunnel carrying the staged medium runs.", code=RefusalCode.LIBRARY_LOCKED),
    ),
    (
        UnknownDestination,
        lambda: AppBadRequest(
            "Unknown destination.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["destination"]}
        ),
    ),
    (
        KindRequired,
        lambda: AppBadRequest(
            "An unsorted item needs its kind.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["mediaKind"]}
        ),
    ),
    (
        OutsideSandbox,
        lambda: AppForbidden(
            "The sandbox forbids a write outside its roots.", code=RefusalCode.INSTANCE_FORBIDDEN_WRITE
        ),
    ),
    (
        LibraryUnavailable,
        lambda: AppUnavailable("The library cannot be read or written.", code=RefusalCode.LIBRARY_UNAVAILABLE),
    ),
    (
        StagingMoveFailed,
        lambda: AppInternalError("The staged folder could not be moved.", code=RefusalCode.INTERNAL),
    ),
)


@contextmanager
def _answered() -> Iterator[None]:
    """Answer a staged verb's domain refusal under the code that says it (:data:`_REFUSALS`).

    Yields:
        Nothing; the verb runs inside.

    Raises:
        AppNotFound: ``media.not_found``, no staged folder has the ``mediaId``.
        AppConflict: ``staging.not_enqueueable``, ``staging.not_in_tunnel``,
            ``staging.not_reclassified``, ``staging.place_taken``, ``staging.in_tunnel`` under a
            tunnel that does not run, ``tunnel.medium_filed`` for a move a tunnel refuses because its
            medium is filed, or ``library.locked`` while the tunnel carrying the folder runs.
        AppBadRequest: ``request.invalid`` naming ``destination`` or ``mediaKind``.
        AppForbidden: ``instance.forbidden_write``, a sandbox path outside its roots.
        AppUnavailable: ``library.unavailable``, the library or its deletion journal does not answer.
        AppInternalError: ``internal``, the move or the removal failed on the disk.
    """
    try:
        yield
    except tuple(kind for kind, _ in _REFUSALS) as exc:
        if isinstance(exc, StagingMoveFailed):
            log.error("http_v1.staging.move_failed", error=str(exc))
        refusal = next(answer for kind, answer in _REFUSALS if isinstance(exc, kind))
        raise refusal() from exc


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
    with _answered():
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
    responses=_VERB_RESPONSES,
)
def discard_staged_media(
    media_id: MediaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Any:
    """Move a staged medium into the quarantine, journaled (« Abandonner »).

    Args:
        media_id: The staged medium.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Where it was put, and whether the journal holds the move (``quarantine_path`` on the wire).

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``library.locked`` while its tunnel runs.
        AppUnavailable: ``library.unavailable`` when the journal does not answer.
    """
    with _answered():
        discarded = app_services.tunnels.staged.discard(signed_in, media_id)
    return DiscardedModel.from_discarded(discarded).model_dump(by_alias=True)


@router.post(
    "/staging/media/{mediaId}/enqueue",
    operation_id="enqueueForResolution",
    response_model=EnqueuedModel,
    status_code=200,
    responses=_VERB_RESPONSES,
)
def enqueue_for_resolution(
    media_id: MediaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    ask: Annotated[EnqueueAsk | None, Body()] = None,
) -> EnqueuedModel:
    """File a pending decision for a staged medium, seeded with the providers' candidates.

    Args:
        media_id: The staged medium.
        signed_in: The signed-in actor.
        app_services: The application services.
        ask: The kind an unsorted item is enqueued under.

    Returns:
        The decision filed, or the one already pending; ``candidatesSeeded`` false when no
        provider answered.

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``staging.not_enqueueable``, ``staging.place_taken`` or ``library.locked`` (the item's
            tunnel runs, or a writer of the staging is alive and an unsorted item would be reclassed).
        AppBadRequest: ``request.invalid`` naming ``mediaKind`` for an unsorted item with none.
        AppUnavailable: ``library.unavailable``.
    """
    media_kind = ask.media_kind if ask is not None else None
    with _answered():
        enqueued = app_services.tunnels.staged.enqueue(signed_in, media_id, media_kind)
    return EnqueuedModel.from_enqueued(enqueued)


@router.delete(
    "/staging/media/{mediaId}",
    operation_id="deleteStagedMedia",
    response_model=DeletedModel,
    status_code=200,
    responses=_VERB_RESPONSES,
)
def delete_staged_media(
    media_id: MediaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DeletedModel:
    """Remove a staged medium from the disk, journaled (« Supprimer »).

    Args:
        media_id: The staged medium.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether the journal holds the deletion.

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``library.locked`` while its tunnel runs.
        AppUnavailable: ``library.unavailable`` when the journal does not answer.
        AppForbidden: ``instance.forbidden_write`` on the staging clone, from the perimeter.
    """
    with _answered():
        deleted = app_services.tunnels.staged.delete(signed_in, media_id)
    return DeletedModel(ok=True, journaled=deleted.journaled)


@router.post(
    "/staging/media/{mediaId}/reclassify",
    operation_id="reclassifyStagedMedia",
    response_model=ReclassifiedModel,
    status_code=200,
    responses=_VERB_RESPONSES,
)
def reclassify_staged_media(
    media_id: MediaIdParam,
    ask: ReclassifyAsk,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ReclassifiedModel:
    """File a staged medium into a non-medium directory (« Ce n'est pas un média »).

    Args:
        media_id: The staged medium.
        ask: The destination.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Where it was filed, and the medium's ``mediaId`` there: its restore's address.

    Raises:
        AppNotFound: ``media.not_found``.
        AppBadRequest: ``request.invalid`` naming ``destination``.
        AppConflict: ``staging.place_taken``, ``staging.in_tunnel`` while a queued or blocked tunnel
            carries it, or ``library.locked`` while that tunnel runs.
    """
    with _answered():
        reclassified = app_services.tunnels.staged.reclassify(signed_in, media_id, ask.destination)
    return ReclassifiedModel(ok=True, destination=reclassified.destination, media_id=reclassified.media_id)


@router.delete(
    "/staging/media/{mediaId}/reclassify",
    operation_id="restoreReclassifiedMedia",
    response_model=Acknowledged,
    status_code=200,
    responses=_VERB_RESPONSES,
)
def restore_reclassified_media(
    media_id: MediaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledged:
    """Put a reclassified medium back where it came from.

    Args:
        media_id: The medium, where it was reclassified to.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppNotFound: ``media.not_found``.
        AppConflict: ``staging.not_reclassified``, ``staging.place_taken``, ``staging.in_tunnel``
            while a queued or blocked tunnel carries it where it is, or ``library.locked`` while
            that tunnel runs.
    """
    with _answered():
        app_services.tunnels.staged.restore(signed_in, media_id)
    return Acknowledged(ok=True)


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
) -> CopiesModel:
    """Whether the staging holds the only copy of a staged medium's files.

    Args:
        media_id: The staged medium.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        ``keeps_files``, ``only_copy`` or ``unknown``.

    Raises:
        AppNotFound: ``media.not_found``, for a medium whose card the actor does not read too: the answer
            tells nothing of it.
    """
    with _answered():
        if not signed_in.holds(Right.ACQUISITION_SEE_OTHERS):
            staging = app_services.tunnels.cards().staging(signed_in)
            if media_id not in {card.media_id for card in (*staging.stuck, *staging.moving, *staging.settled)}:
                raise StagedMediumNotFound(media_id)
        copies = app_services.tunnels.staged.copies(signed_in, media_id)
    return CopiesModel.from_copies(copies)

"""The queue and the journeys: « En cours », « À traiter » and the journey sheet's verbs (K4b P18).

Each route makes ONE call to the tunnels' services (``CardReads`` for the reads, ``TunnelService`` for
the verbs) and answers the contract's body. A journey is addressed by the tunnel's opaque id its card
serves (O-1 A). Product-intent § 4 (one card per acquisition, its ladder), § 6 (what waits on the
operator), § 20 (a blocked tunnel resumes where it stopped, by the operator), DOIT-2/5, NE-DOIT-PAS-2.

The domain refusals are answered here, each under the code that says it (NE-DOIT-PAS-3):

* a journey no tunnel has, or one the reader may not see, is 400 ``request.invalid`` naming
  ``journeyId``, as the maquette answers it: ``readJourney``, ``resolvePlexMatch`` and
  ``dismissClosure`` declare no 404. A relaunch asked under ``acquisition.pilot.own`` alone is the
  exception: its target is checked before it is looked up, so an unknown journey is refused as one
  not the actor's own, 403 ``right.missing``, and tells nothing of which journeys exist;
* a journey that ended is 409 ``journey.ended``; a rescrape of a filed medium ``journey.filed``; a
  Plex answer to a journey waiting on no match ``journey.not_at_plex``; a confirmation of a folder Plex
  showed no item for ``journey.nothing_to_confirm``; a closure marked seen on a journey not closed
  ``journey.not_closed``; an abandon of a journey that runs ``journey.running``, of one whose medium
  is not filed ``journey.not_filed``.

A relaunch of a journey already queued or running is never refused: it joins that request (202, the
same ``runUid``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Path, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest, AppConflict, AppRefusal, RefusalCode
from personalscraper.app.services import AppServices
from personalscraper.app.tunnels.model import TunnelId
from personalscraper.app.tunnels.service import (
    ClosureNotDue,
    JourneyEnded,
    JourneyFiled,
    JourneyNotFiled,
    JourneyRunning,
    NotAtPlexMatch,
    NothingToConfirm,
    PlexCorrectionRefused,
    TunnelNotFound,
)
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.acquisition_queue import (
    AcquisitionQueueModel,
    JourneyAsked,
    PlexMatchAnswered,
    PlexMatchAsk,
)
from personalscraper.http_v1.models.cards import JourneyStageModel
from personalscraper.http_v1.models.staging import Acknowledged

router = APIRouter()

#: The relaunches' and the abandon's refusals: the contract declares a 404 beside them.
_RELAUNCH_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

#: The providers a correction's identity is tried by, in order: the held key is one of them.
_CORRECTION_PROVIDERS: Final = ("tvdb", "tmdb", "imdb")

JourneyIdParam = Annotated[str, Path(alias="journeyId", description="the journey: the tunnel's opaque id")]


def _unknown_journey() -> AppRefusal:
    """The refusal of a journey no tunnel has, or one the reader may not see.

    Returns:
        400 ``request.invalid`` naming ``journeyId``.
    """
    return AppBadRequest("No journey has this id.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["journeyId"]})


#: Each domain refusal of the journey verbs, and the refusal answering it.
_REFUSALS: Final[tuple[tuple[type[Exception], Callable[[], AppRefusal]], ...]] = (
    (TunnelNotFound, _unknown_journey),
    (JourneyEnded, lambda: AppConflict("This journey has ended.", code=RefusalCode.JOURNEY_ENDED)),
    (JourneyFiled, lambda: AppConflict("This journey's medium is filed.", code=RefusalCode.JOURNEY_FILED)),
    (NotAtPlexMatch, lambda: AppConflict("This journey waits on no Plex match.", code=RefusalCode.JOURNEY_NOT_AT_PLEX)),
    (
        NothingToConfirm,
        lambda: AppConflict("Plex showed no item to confirm.", code=RefusalCode.JOURNEY_NOTHING_TO_CONFIRM),
    ),
    (ClosureNotDue, lambda: AppConflict("This journey is not closed.", code=RefusalCode.JOURNEY_NOT_CLOSED)),
    (JourneyRunning, lambda: AppConflict("This journey is running.", code=RefusalCode.JOURNEY_RUNNING)),
    (JourneyNotFiled, lambda: AppConflict("This journey's medium is not filed.", code=RefusalCode.JOURNEY_NOT_FILED)),
)


@contextmanager
def _answered() -> Iterator[None]:
    """Answer a journey verb's domain refusal under the code that says it (:data:`_REFUSALS`).

    Yields:
        Nothing; the verb runs inside.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``, no tunnel has it.
        AppConflict: ``journey.ended``, ``journey.filed``, ``journey.not_at_plex``,
            ``journey.nothing_to_confirm``, ``journey.not_closed``, ``journey.running`` or
            ``journey.not_filed``.
    """
    try:
        yield
    except tuple(kind for kind, _ in _REFUSALS) as exc:
        refusal = next(answer for kind, answer in _REFUSALS if isinstance(exc, kind))
        raise refusal() from exc


@router.get(
    "/acquisition/to-handle",
    operation_id="readAcquisitionQueue",
    response_model=AcquisitionQueueModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_acquisition_queue(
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
) -> AcquisitionQueueModel:
    """What the acquisition side holds, by bucket, and every arrival as a card.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        scenario: The maquette's data dial; ignored.

    Returns:
        ``takeable``, ``blocked``, ``inFlight`` and ``arrivals``, as the actor may see them.
    """
    del scenario  # the maquette's dial: v1 has one world
    return AcquisitionQueueModel.from_queue(app_services.tunnels.cards().queue(signed_in))


@router.get(
    "/acquisition/journeys/{journeyId}",
    operation_id="readJourney",
    response_model=list[JourneyStageModel],
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_journey(
    journey_id: JourneyIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[JourneyStageModel]:
    """One journey's ladder, rung by rung: the list its card carries.

    Args:
        journey_id: The journey.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The rungs.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``, no journey the actor may see has it.
    """
    ladder = app_services.tunnels.cards().journey(signed_in, TunnelId(journey_id))
    if ladder is None:
        raise _unknown_journey()
    return [JourneyStageModel.from_stage(stage) for stage in ladder]


@router.post(
    "/acquisition/journeys/{journeyId}/requeue",
    operation_id="requeueJourney",
    response_model=JourneyAsked,
    status_code=202,
    responses=_RELAUNCH_RESPONSES,
)
def requeue_journey(
    journey_id: JourneyIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> JourneyAsked:
    """Put one journey back in the queue, from the rung it stopped on (§ 20).

    Args:
        journey_id: The journey.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether the request answering waits, and its uid: a new one, or the one joined.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``, under ``acquisition.pilot.any``.
        AppConflict: ``journey.ended``.
        AppForbidden: ``right.missing`` for a journey not the actor's own without ``acquisition.pilot.any``,
            an unknown one included.
    """
    with _answered():
        asked = app_services.tunnels.tunnels.requeue(
            signed_in, TunnelId(journey_id), app_services.tunnels.decisions.take_up
        )
    return JourneyAsked.from_asked(asked)


@router.post(
    "/acquisition/journeys/{journeyId}/rescrape",
    operation_id="rescrapeJourney",
    response_model=JourneyAsked,
    status_code=202,
    responses=_RELAUNCH_RESPONSES,
)
def rescrape_journey(
    journey_id: JourneyIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> JourneyAsked:
    """Relaunch one journey back from its scrape.

    Args:
        journey_id: The journey.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether the request answering waits, and its uid.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``, under ``acquisition.pilot.any``.
        AppConflict: ``journey.ended`` or ``journey.filed``.
        AppForbidden: ``right.missing`` for a journey not the actor's own without ``acquisition.pilot.any``,
            an unknown one included.
    """
    with _answered():
        asked = app_services.tunnels.tunnels.rescrape(signed_in, TunnelId(journey_id))
    return JourneyAsked.from_asked(asked)


@router.post(
    "/acquisition/journeys/{journeyId}/plex-match",
    operation_id="resolvePlexMatch",
    response_model=PlexMatchAnswered,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def resolve_plex_match(
    journey_id: JourneyIdParam,
    ask: PlexMatchAsk,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> PlexMatchAnswered:
    """Confirm the match Plex made for a filed medium, or correct it with the identity held.

    A correction names the identity by its provider ids; each is tried in turn (tvdb, tmdb, imdb) for as
    long as the refusal is ``identity_not_held``, which the service answers before Plex is asked.

    Args:
        journey_id: The journey.
        ask: The outcome, and the identity a correction carries.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The outcome answered.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``, or ``identity`` for a correction
            carrying no provider id that parses.
        AppConflict: ``journey.ended``, ``journey.not_at_plex``, or a ``plex_correction.*`` cause.
    """
    tunnel_id = TunnelId(journey_id)
    with _answered():
        if ask.outcome == "confirm":
            app_services.tunnels.tunnels.resolve_plex(signed_in, tunnel_id)
        else:
            _correct(app_services, signed_in, tunnel_id, _correction_keys(ask))
    return PlexMatchAnswered(ok=True, outcome=ask.outcome)


def _correction_keys(ask: PlexMatchAsk) -> list[AcquisitionKey]:
    """The keys a correction's identity names, in the order they are tried.

    An id its provider cannot hold is passed over, as an id not held is: the held one may follow it.

    Args:
        ask: The body.

    Returns:
        One key per provider id it carries that parses.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``identity``: no identity, or none of its provider ids
            parses.
    """
    ids = ask.identity.ids if ask.identity is not None else None
    keys: list[AcquisitionKey] = []
    for provider in _CORRECTION_PROVIDERS:
        if not ids or provider not in ids:
            continue
        try:
            keys.append(AcquisitionKey.parse(f"{provider}:{ids[provider]}"))
        except AppBadRequest:
            continue  # malformed for its provider: never the held key
    if not keys:
        raise AppBadRequest(
            "A correction carries the identity held.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["identity"]}
        )
    return keys


def _correct(app_services: AppServices, signed_in: Actor, tunnel_id: TunnelId, keys: list[AcquisitionKey]) -> None:
    """Send the correction under the first key the tunnel holds.

    Args:
        app_services: The application services.
        signed_in: The signed-in actor.
        tunnel_id: The tunnel.
        keys: The identity's keys, in order.

    Raises:
        PlexCorrectionRefused: ``identity_not_held`` when no key is the held one, else the cause Plex
            refused the correction for.
    """
    refused: PlexCorrectionRefused | None = None
    for key in keys:
        try:
            app_services.tunnels.tunnels.resolve_plex(signed_in, tunnel_id, correction=key)
            return
        except PlexCorrectionRefused as exc:
            if exc.reason != "identity_not_held":
                raise
            refused = exc
    assert refused is not None  # keys is never empty
    raise refused


@router.post(
    "/acquisition/journeys/{journeyId}/closure/seen",
    operation_id="dismissClosure",
    response_model=Acknowledged,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def dismiss_closure(
    journey_id: JourneyIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledged:
    """Mark one closed journey seen, for the signed-in account (BK5).

    Args:
        journey_id: The journey.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement; a closure already seen answers the same.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``, for a journey whose card the actor does not
            read too: the answer tells nothing of it.
        AppConflict: ``journey.not_closed``.
    """
    with _answered():
        if app_services.tunnels.cards().journey(signed_in, TunnelId(journey_id)) is None:
            raise TunnelNotFound(f"no tunnel {journey_id} the account reads")
        app_services.tunnels.tunnels.dismiss_closure(signed_in, TunnelId(journey_id))
    return Acknowledged(ok=True)


@router.post(
    "/acquisition/journeys/{journeyId}/abandon",
    operation_id="abandonJourney",
    response_model=Acknowledged,
    status_code=200,
    responses=_RELAUNCH_RESPONSES,
)
def abandon_journey(
    journey_id: JourneyIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledged:
    """Abandon one journey whose medium is filed: its tunnel ends, nothing on disk moves (DOIT-7).

    Args:
        journey_id: The journey.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``.
        AppConflict: ``journey.ended``, ``journey.running`` or ``journey.not_filed``.
        AppForbidden: ``right.missing`` without ``pipeline.control``.
    """
    with _answered():
        app_services.tunnels.tunnels.abandon_filed(signed_in, TunnelId(journey_id))
    return Acknowledged(ok=True)

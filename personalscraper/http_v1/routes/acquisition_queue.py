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
  is not filed ``journey.not_filed``; a year typed for a journey that waits on none
  ``journey.year_not_awaited``, an answer about an audio nothing is asked of ``journey.audio_not_awaited``.

A relaunch of a journey already queued or running is never refused: it joins that request (202, the
same ``runUid``).
"""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest, RefusalCode
from personalscraper.app.services import AppServices
from personalscraper.app.tunnels.model import TunnelId
from personalscraper.app.tunnels.real_audio import AudioAnswer
from personalscraper.app.tunnels.refusals import journey_answers, unknown_journey
from personalscraper.app.tunnels.service import (
    PlexCorrectionRefused,
    TunnelNotFound,
)
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.acquisition_queue import (
    AcquisitionQueueModel,
    JourneyAsked,
    JourneyAudio,
    JourneyYear,
    PlexMatchAnswered,
    PlexMatchAsk,
)
from personalscraper.http_v1.models.acts import ActQueued
from personalscraper.http_v1.models.cards import JourneyStageModel
from personalscraper.http_v1.models.staging import Acknowledged

router = APIRouter()

#: The relaunches' and the abandon's refusals: the contract declares a 404 beside them.
_RELAUNCH_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

#: The providers a correction's identity is tried by, in order: the held key is one of them.
_CORRECTION_PROVIDERS: Final = ("tvdb", "tmdb", "imdb")

#: ``abandonJourney``'s answers: 202 when its check runs and the act waits its turn.
_ABANDON_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    202: {"model": ActQueued, "description": "The journey is running: the act waits its turn."},
    **_RELAUNCH_RESPONSES,
}

JourneyIdParam = Annotated[str, Path(alias="journeyId", description="the journey: the tunnel's opaque id")]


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
        raise unknown_journey()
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
    with journey_answers():
        asked = app_services.tunnels.tunnels.requeue(
            signed_in, TunnelId(journey_id), app_services.tunnels.decisions.take_up
        )
    return JourneyAsked.from_asked(asked, waits=app_services.runs.tunnel_held_back(asked.uid))


@router.post(
    "/acquisition/journeys/{journeyId}/year",
    operation_id="setJourneyYear",
    response_model=JourneyAsked,
    status_code=202,
    responses=_RELAUNCH_RESPONSES,
)
def set_journey_year(
    journey_id: JourneyIdParam,
    body: JourneyYear,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> JourneyAsked:
    """Date a film no source dates, and send its journey on from its verification (§ 6).

    Args:
        journey_id: The journey.
        body: The year typed.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether the request answering waits, and its uid.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``year``, or ``journeyId`` under ``acquisition.pilot.any``.
        AppConflict: ``journey.ended`` or ``journey.year_not_awaited``.
        AppForbidden: ``right.missing`` for a journey not the actor's own without ``acquisition.pilot.any``,
            an unknown one included.
    """
    with journey_answers():
        asked = app_services.tunnels.tunnels.set_year(signed_in, TunnelId(journey_id), body.year)
    return JourneyAsked.from_asked(asked, waits=app_services.runs.tunnel_held_back(asked.uid))


@router.post(
    "/acquisition/journeys/{journeyId}/audio",
    operation_id="answerJourneyAudio",
    response_model=JourneyAsked,
    status_code=202,
    responses=_RELAUNCH_RESPONSES,
)
def answer_journey_audio(
    journey_id: JourneyIdParam,
    body: JourneyAudio,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> JourneyAsked:
    """Answer a journey whose files hold none of the audio asked: keep them, or look for another release (§ 6).

    Args:
        journey_id: The journey.
        body: The answer.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether the request answering waits, and its uid.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId`` under ``acquisition.pilot.any``.
        AppConflict: ``journey.ended`` or ``journey.audio_not_awaited``.
        AppForbidden: ``right.missing`` for a journey not the actor's own without ``acquisition.pilot.any``,
            an unknown one included.
    """
    with journey_answers():
        asked = app_services.tunnels.tunnels.answer_audio(signed_in, TunnelId(journey_id), AudioAnswer(body.answer))
    return JourneyAsked.from_asked(asked, waits=app_services.runs.tunnel_held_back(asked.uid))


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
    with journey_answers():
        asked = app_services.tunnels.tunnels.rescrape(signed_in, TunnelId(journey_id))
    return JourneyAsked.from_asked(asked, waits=app_services.runs.tunnel_held_back(asked.uid))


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
    with journey_answers():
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
    """Mark one closed journey seen, for everybody (BK5; the operator, 2026-12-30).

    Args:
        journey_id: The journey.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement; a closure already seen answers the same.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``, for a journey whose card the actor does not
            read too: the answer tells nothing of it.
        AppForbidden: ``right.missing``, for an account that neither asked for the medium nor pilots everything.
        AppConflict: ``journey.not_closed``.
    """
    with journey_answers():
        cards = app_services.tunnels.cards()
        if cards.journey(signed_in, TunnelId(journey_id)) is None:
            raise TunnelNotFound(f"no tunnel {journey_id} the account reads")
        app_services.tunnels.tunnels.dismiss_closure(
            signed_in, TunnelId(journey_id), cards.asked_by(TunnelId(journey_id))
        )
    return Acknowledged(ok=True)


@router.post(
    "/acquisition/journeys/{journeyId}/abandon",
    operation_id="abandonJourney",
    response_model=Acknowledged,
    status_code=200,
    responses=_ABANDON_RESPONSES,
)
def abandon_journey(
    journey_id: JourneyIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledged | JSONResponse:
    """Abandon one journey whose medium is filed, or whose folder is not found: nothing on disk moves (DOIT-7).

    Args:
        journey_id: The journey.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement; 202 while its Plex check runs: the act waits its turn.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``.
        AppConflict: ``journey.ended`` or ``journey.not_filed``.
        AppForbidden: ``right.missing`` without ``pipeline.control``.
    """
    queued = app_services.acts.abandon_journey(signed_in, journey_id)
    if queued is not None:
        return JSONResponse(ActQueued.of(queued).model_dump(by_alias=True), status_code=202)
    return Acknowledged(ok=True)

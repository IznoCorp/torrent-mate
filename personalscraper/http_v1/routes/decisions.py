"""The decisions: « Résoudre », « Corriger », the resolve's inverse, the dismiss and the search by hand (K4b P19).

Each route makes ONE call to the decisions' service (``DecisionService``) and answers the contract's
body; the read adds the staged medium each decision's folder is and the journey on it, read once for
the whole answer (``DecisionMedia``, rows 126 and 141), so a decision and its folder's card name the
same ``mediaId`` and the same ``journeyId``.
Product-intent § 6 (what waits on the operator), § 20 (a blocked tunnel resumes where it stopped, by
the operator), DOIT-4; DESIGN § 2.10, rulings O-11 A and O-14 A.

The service answers its own refusals under their codes (``decision.not_pending``,
``decision.not_settled``, ``decision.started``, ``decision.folder_taken``, ``decision.medium_gone``,
``request.invalid``, ``provider.unavailable``, ``library.unavailable``). One is answered here: a
decision no row has is 404 ``decision.not_found`` on ``reopenDecision``, the one operation declaring a
404; the others declare none, and answer it 400 ``request.invalid`` naming ``decisionId``, as the
journeys' verbs do (NE-DOIT-PAS-3).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Final

from fastapi import APIRouter, Body, Depends, Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.decisions.staged_medium import DecisionPlaces
from personalscraper.app.errors import AppBadRequest, RefusalCode
from personalscraper.app.services import AppServices
from personalscraper.app.tunnels.decisions import DecisionNotFound, Decisions
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.decisions import (
    DecisionCandidateModel,
    DecisionResolved,
    DecisionsModel,
    DecisionStateModel,
    ReopenedModel,
    ResolveAsk,
    SearchAsk,
)
from personalscraper.http_v1.models.staging import Acknowledged

router = APIRouter()

#: ``reopenDecision``'s refusals: the contract declares a 404 beside them.
_REOPEN_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

DecisionIdParam = Annotated[str, Path(alias="decisionId", description="the decision")]


@contextmanager
def _named() -> Iterator[None]:
    """Answer a decision no row has as an invalid request naming ``decisionId`` (no 404 declared).

    Yields:
        Nothing; the verb runs inside.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``decisionId``.
    """
    try:
        yield
    except DecisionNotFound as exc:
        raise AppBadRequest(
            "No decision has this id.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["decisionId"]}
        ) from exc


@router.get(
    "/decisions/",
    operation_id="readDecisions",
    response_model=DecisionsModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_decisions(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DecisionsModel:
    """The decisions awaiting arbitration and those settled, each naming its folder's staged medium and journey.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        ``pending`` and ``settled``: every decision for ``acquisition.see.others``, else those of the media
        whose staging card the actor reads.
    """
    decisions = app_services.tunnels.decisions.read(signed_in)
    folders = [one.folder for one in decisions.pending] + [one.folder for one in decisions.settled]
    places = (
        app_services.tunnels.decision_media().places(folders)
        if folders
        else DecisionPlaces(media_ids={}, journey_ids={})
    )
    if folders and not signed_in.holds(Right.ACQUISITION_SEE_OTHERS):
        # SCOPED AS THE STAGING CARDS ARE: a decision carries its folder's path and its candidates, and a
        # requester read every one of them, whoever the medium was for. It reads those of the media whose
        # staging card it reads — its own, the owner's for a folder nobody asked for.
        staging = app_services.tunnels.cards().staging(signed_in)
        own = {card.media_id for card in (*staging.stuck, *staging.moving, *staging.settled)} - {None}
        decisions = Decisions(
            pending=[one for one in decisions.pending if places.media_ids.get(one.folder) in own],
            settled=[one for one in decisions.settled if places.media_ids.get(one.folder) in own],
        )
    return DecisionsModel.from_decisions(decisions, places, located=signed_in.holds(Right.PIPELINE_CONTROL))


@router.post(
    "/decisions/{decisionId}/resolve",
    operation_id="resolveDecision",
    response_model=DecisionResolved,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def resolve_decision(
    decision_id: DecisionIdParam,
    ask: Annotated[ResolveAsk, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DecisionResolved:
    """Resolve a pending decision with the candidate chosen: its folder's tunnel resumes from its scrape.

    Args:
        decision_id: The decision.
        ask: The provider and its id of the chosen medium, and the route it was reached by.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The decision's new state, ``resolved``, and whether its scrape waits its turn.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``decisionId``.
    """
    with _named():
        asked = app_services.tunnels.decisions.resolve(
            signed_in, decision_id, ask.provider, ask.provider_id, via=ask.via, title=ask.title
        )
    waits = asked is not None and app_services.runs.tunnel_held_back(asked.uid)
    return DecisionResolved(state="resolved", queued=waits)


@router.post(
    "/decisions/{decisionId}/dismiss",
    operation_id="dismissDecision",
    response_model=DecisionStateModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def dismiss_decision(
    decision_id: DecisionIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DecisionStateModel:
    """Leave the folder as it is: the pending decision dismissed, nothing re-scraped.

    Args:
        decision_id: The decision.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The decision's new state: ``dismissed``, or ``resolved`` for a filed medium that kept its choice.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``decisionId``.
    """
    with _named():
        state = app_services.tunnels.decisions.dismiss(signed_in, decision_id)
    return DecisionStateModel(state=state)


@router.post(
    "/decisions/{decisionId}/search",
    operation_id="searchForDecision",
    response_model=list[DecisionCandidateModel],
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def search_for_decision(
    decision_id: DecisionIdParam,
    ask: Annotated[SearchAsk, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[DecisionCandidateModel]:
    """Search the providers by hand for one decision.

    Args:
        decision_id: The decision.
        ask: The title searched.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The candidates found, scored.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``decisionId``.
    """
    with _named():
        found = app_services.tunnels.decisions.search(signed_in, decision_id, ask.query)
    return [DecisionCandidateModel.from_candidate(one) for one in found]


@router.post(
    "/decisions/{decisionId}/reopen",
    operation_id="reopenDecision",
    response_model=ReopenedModel,
    status_code=200,
    responses=_REOPEN_RESPONSES,
)
def reopen_decision(
    decision_id: Annotated[str, Path(alias="decisionId", description="the settled decision")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ReopenedModel:
    """« Corriger »: a settled decision pending again, with fresh candidates, its choice kept (O-11 A).

    Args:
        decision_id: The settled decision.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The decision pending again, the folder it settles now and how many candidates it offers.
    """
    return ReopenedModel.from_reopened(app_services.tunnels.decisions.reopen(signed_in, decision_id))


@router.post(
    "/decisions/{decisionId}/unresolve",
    operation_id="unresolveDecision",
    response_model=Acknowledged,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def unresolve_decision(
    decision_id: Annotated[
        str, Path(alias="decisionId", description="the settled decision, as `SettledDecision.id` names it")
    ],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledged:
    """Undo a resolve (O-14 A): the decision waits again, its tunnel back at ``identity_pending``.

    Args:
        decision_id: The settled decision.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``decisionId``.
    """
    with _named():
        app_services.tunnels.decisions.unresolve(signed_in, decision_id)
    return Acknowledged(ok=True)

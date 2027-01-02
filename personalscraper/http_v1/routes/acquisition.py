"""The acquisition routes of the follows (list, follow, pause, leave, restore, quality, reassign, completeness).

With them, the deck's two writes: « Rejeter » a suggestion and its « Annuler ».

The contract files them under its ``acquisition`` tag. Each route parses the wire key
(``<provider>:<providerId>``, a medium followed or not, removed or not — never its title) with
:meth:`~personalscraper.app.acquisition.model.AcquisitionKey.parse` and makes ONE call on the follow
service; the rules (requesters, what is in force, soft removal, the prime) are the service's.

A wire key carries no kind, and an item route learns it from the rows (DESIGN § 2.2): the parsed key
is looked up as a show's when it is a TVDB id, then as a film's when no show holds it, so a film named
only by its TVDB id answers on every item route. Two rows of the one kind answering the key are
``follow.ambiguous``. The create body states its kind, which the lookup it makes then knows.
"""

from __future__ import annotations

import time
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Path, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.acquisition.refusals import refuse_film_only
from personalscraper.app.errors import AppBadRequest, RefusalCode
from personalscraper.app.library.identity import parse_media_ref
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.acquisition import (
    Acknowledgement,
    AskReplacementBody,
    ChosenProfileModel,
    CreateFollowBody,
    FollowCompletenessModel,
    FollowModel,
    GeneralProfileModel,
    JoinedProfileModel,
    ProfileOverrideModel,
    ReassignBody,
    Requesters,
    SetEpisodeAsideBody,
    SetPauseBody,
    UpdateFollowBody,
    floor_of,
)
from personalscraper.http_v1.models.acquisition_reads import SuggestionsShownModel, SuggestionsTurnModel

router = APIRouter()

#: The refusals of an act on one follow: the contract declares 404 for a key no follow answers to.
_FOLLOW_RESPONSES = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

_KEY_PARAM_DESCRIPTION = (
    "the medium's key, `<provider>:<providerId>` — TVDB first for a show, TMDB first for a film "
    "(the operator's ruling O-1 A): it names a medium followed or not, and a removed follow, never its title"
)
FollowedIdParam = Annotated[str, Path(alias="followedId", description=_KEY_PARAM_DESCRIPTION)]

#: A season's number as a path parameter (0 is the specials).
SeasonParam = Annotated[int, Path(ge=0, description="the season's number; 0 is the specials")]

#: A card's handle as a path parameter. The pattern is documented, never enforced by the framework:
#: the service refuses a malformed one ``request.invalid`` naming ``suggestionId``.
SuggestionIdParam = Annotated[
    str,
    Path(
        alias="suggestionId",
        description="the card's handle, its `Suggestion.id` as it came",
        json_schema_extra={"pattern": "^(movie|show):[^:]+:.+$"},
    ),
]

#: The kinds a follow is of (the engine's ``FollowKind``, which http_v1 never imports).
FollowKind = Literal["movie", "show"]
_KINDS: tuple[FollowKind, ...] = ("movie", "show")


def _now() -> float:
    """The epoch the answer is made at.

    Returns:
        Seconds since the epoch.
    """
    return time.time()


def _identity(body: CreateFollowBody) -> tuple[AcquisitionKey, FollowKind]:
    """The key and the kind a create names, refused when it names no medium.

    A follow with no identity has no sheet to open: the body's provider pair is optional in the
    contract and required in fact.

    Args:
        body: The create body.

    Returns:
        The medium's key and its kind.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``kind``, ``provider`` or ``providerId``.
    """
    kind = next((one for one in _KINDS if one == body.kind), None)
    if kind is None:
        raise AppBadRequest("Unknown kind.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["kind"]})
    if body.provider is None or body.provider_id is None:
        named = (("provider", body.provider), ("providerId", body.provider_id))
        missing = [name for name, value in named if value is None]
        raise AppBadRequest(
            "A follow names the medium it follows.", code=RefusalCode.REQUEST_INVALID, params={"fields": missing}
        )
    return AcquisitionKey.of(parse_media_ref(body.provider, str(body.provider_id)), kind), kind


@router.get(
    "/acquisition/followed",
    operation_id="readFollows",
    response_model=list[FollowModel],
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_follows(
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
    request_of: Annotated[
        str | None,
        Query(
            alias="requestOf",
            description=(
                "a show's key: answers its standing one-off request (a season asked once) in place of the follows, "
                "for its quality page; empty when none stands"
            ),
        ),
    ] = None,
) -> list[FollowModel]:
    """Everything the signed-in account may read of what is followed.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        scenario: The maquette's data dial; ignored.
        request_of: The show whose one-off request is read in place of the follows.

    Returns:
        The standing follows the account asked for, or every one with ``acquisition.see.others``; with
        ``requestOf``, that show's standing one-off request alone.

    Raises:
        AppBadRequest: ``request.invalid`` for a malformed ``requestOf`` key.
    """
    del scenario  # the maquette's dial: v1 has one world
    now = _now()
    asked = None if request_of is None else AcquisitionKey.parse(request_of)
    views = app_services.acquisition.follows.read_follows(signed_in, request_of=asked)
    return [FollowModel.from_view(view, now) for view in views]


@router.post(
    "/acquisition/followed",
    operation_id="createFollow",
    response_model=FollowModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def create_follow(
    body: Annotated[CreateFollowBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowModel:
    """Follow a medium: a new follow, or the signed-in account joining the one that exists.

    Args:
        body: The medium: its title, kind, year and one provider pair, and the profile chosen for it, if any.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The follow as it now stands.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``kind``, ``provider`` or ``providerId``.
        AppForbidden: ``right.missing`` for a ``profile`` sent without the right to set one.
        AppConflict: ``follow.ambiguous`` when two rows hold the key; ``follow.complete`` for a show that is over
            and held whole, with nothing to follow of it; ``acquisition.held`` for a film the library holds.
    """
    key, kind = _identity(body)
    view = app_services.acquisition.follows.create(
        signed_in,
        key,
        title=body.title,
        kind=kind,
        year=body.year,
        profile=None if body.profile is None else body.profile.chosen(),
    )
    return FollowModel.from_view(view, _now())


@router.post(
    "/acquisition/replacements",
    operation_id="askReplacement",
    response_model=FollowModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def ask_replacement(
    body: Annotated[AskReplacementBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowModel:
    """Replace a film the library holds: its follow asks it again, the copy held excluded (row 1012).

    Args:
        body: The film: its title, kind, year and its provider pair.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The film's follow as it now stands, ``replacing`` true.

    Raises:
        AppBadRequest: ``replacement.film_only`` naming ``kind`` for any kind but a film, nothing written.
        AppConflict: ``replacement.not_held`` when the library holds no live film under the ids;
            ``replacement.already_asked`` when the actor already asks its replacement and nothing higher;
            ``replacement.not_better`` and ``replacement.quality_unknown`` for a quality not above the copy's, or
            that nothing compares;
            ``follow.ambiguous`` when two rows hold the key.
        AppUnavailable: ``replacement.ownership_unknown`` when ``library.db`` cannot say whether it is held.
    """
    if body.kind != "movie":
        raise refuse_film_only()
    key = AcquisitionKey.of(parse_media_ref(body.provider, str(body.provider_id)), "movie")
    view = app_services.acquisition.follows.ask_replacement(
        signed_in, key, title=body.title, year=body.year, asked=floor_of(body.resolution)
    )
    return FollowModel.from_view(view, _now())


@router.patch(
    "/acquisition/followed/{followedId}",
    operation_id="updateFollow",
    response_model=FollowModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def update_follow(
    followed_id: FollowedIdParam,
    body: Annotated[UpdateFollowBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowModel:
    """Pause or resume a follow.

    Args:
        followed_id: The medium's key.
        body: The status: ``disabled`` pauses, any other resumes.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The follow as it now stands.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key.
        AppNotFound: ``acquisition.not_found`` when no follow the caller may see holds the key.
        AppForbidden: ``acquisition.follow_shared`` on a follow others asked for too,
            ``acquisition.not_requester`` on one the caller did not ask for.
    """
    view = app_services.acquisition.follows.set_status(signed_in, AcquisitionKey.parse(followed_id), body.status)
    return FollowModel.from_view(view, _now())


@router.delete(
    "/acquisition/followed/{followedId}",
    operation_id="deleteFollow",
    response_model=Acknowledgement,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def delete_follow(
    followed_id: FollowedIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    request_only: Annotated[
        Literal["1"] | None,
        Query(
            alias="requestOnly",
            description="the caller drops a one-off request: refused `acquisition.now_followed` where a follow stands",
        ),
    ] = None,
) -> Acknowledgement:
    """Stop following: the caller leaves the follow, which ends with its last requester.

    Args:
        followed_id: The medium's key.
        signed_in: The signed-in actor.
        app_services: The application services.
        request_only: Whether the caller drops a one-off request, which never ends a follow.

    Returns:
        The acknowledgement.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key.
        AppNotFound: ``acquisition.not_found`` when no follow the caller may see holds the key.
        AppForbidden: ``acquisition.not_requester`` when the caller did not ask for it.
        AppConflict: ``acquisition.now_followed`` when a request is dropped where a follow stands.
    """
    app_services.acquisition.follows.remove(
        signed_in, AcquisitionKey.parse(followed_id), request_only=request_only is not None
    )
    return Acknowledgement(ok=True)


@router.post(
    "/acquisition/followed/{followedId}/keep",
    operation_id="keepFollow",
    response_model=Acknowledgement,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def keep_follow(
    followed_id: FollowedIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledgement:
    """Keep a show nothing has come of for two years: it is no longer proposed to leave, to the caller.

    Args:
        followed_id: The show's key.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key, ``kind`` for a film.
        AppNotFound: ``acquisition.not_found`` when no follow the caller may see holds the key.
        AppForbidden: ``acquisition.not_requester`` when the caller did not ask for it.
    """
    app_services.acquisition.follows.keep(signed_in, AcquisitionKey.parse(followed_id))
    return Acknowledgement(ok=True)


@router.post(
    "/acquisition/followed/{followedId}/restore",
    operation_id="restoreFollow",
    response_model=FollowModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def restore_follow(
    followed_id: FollowedIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowModel:
    """Put a removed follow back as it was.

    Args:
        followed_id: The medium's key.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The follow, with its year, its date and its searches as they were.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key.
        AppNotFound: ``follow.not_restorable`` when nothing removed under the key can be put back.
    """
    view = app_services.acquisition.follows.restore(signed_in, AcquisitionKey.parse(followed_id))
    return FollowModel.from_view(view, _now())


@router.post(
    "/acquisition/followed/{followedId}/seasons/{season}/set-aside",
    operation_id="setEpisodeAside",
    response_model=FollowModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def set_episode_aside(
    followed_id: FollowedIdParam,
    season: SeasonParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    body: Annotated[SetEpisodeAsideBody | None, Body()] = None,
) -> FollowModel:
    """Stop waiting for one episode, or one whole season, of a followed show.

    Args:
        followed_id: The show's key.
        season: The season's number.
        signed_in: The signed-in actor.
        app_services: The application services.
        body: The episode; absent, or its ``episode`` ``null``, sets the whole season aside.

    Returns:
        The follow as the actor reads it.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key, ``kind`` for a film.
        AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds
            the key.
        AppForbidden: ``acquisition.not_requester`` when the actor did not ask for it.
    """
    view = app_services.acquisition.follows.set_episode_aside(
        signed_in, AcquisitionKey.parse(followed_id), season, body.episode if body is not None else None
    )
    return FollowModel.from_view(view, _now())


@router.delete(
    "/acquisition/followed/{followedId}/seasons/{season}/set-aside",
    operation_id="resumeSeason",
    response_model=FollowModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def resume_season(
    followed_id: FollowedIdParam,
    season: SeasonParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowModel:
    """Wait again for everything set aside in one season of a followed show.

    Args:
        followed_id: The show's key.
        season: The season's number.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The follow as the actor reads it.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key, ``kind`` for a film.
        AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds
            the key.
        AppForbidden: ``acquisition.not_requester`` when the actor did not ask for it.
    """
    view = app_services.acquisition.follows.resume_season(signed_in, AcquisitionKey.parse(followed_id), season)
    return FollowModel.from_view(view, _now())


@router.get(
    "/acquisition/general-profile",
    operation_id="readGeneralProfile",
    response_model=GeneralProfileModel,
    status_code=200,
    responses={code: said for code, said in PROBLEM_RESPONSES.items() if code not in (400, 409)},
)
def read_general_profile(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> GeneralProfileModel:
    """The general quality profile, which every acquisition starts from and may change for itself alone.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        It, as the settings hold it now.
    """
    return GeneralProfileModel.from_config(app_services.acquisition.follows.read_general_profile(signed_in))


@router.get(
    "/acquisition/followed/{followedId}/profile",
    operation_id="readJoinedProfile",
    response_model=JoinedProfileModel,
    status_code=200,
    responses={code: said for code, said in PROBLEM_RESPONSES.items() if code != 409},
)
def read_joined_profile(
    followed_id: FollowedIdParam,
    kind: Annotated[Literal["show", "movie"], Query(description="the medium's kind")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> JoinedProfileModel:
    """What an add with a profile would join: the choices in force for the medium, and nothing of who asked.

    Args:
        followed_id: The medium's key.
        kind: Its kind.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether the add joins a standing follow or request, and then its VOSTFR exception and override.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key.
    """
    joined = app_services.acquisition.follows.read_joined_profile(signed_in, AcquisitionKey.parse(followed_id), kind)
    return JoinedProfileModel(
        joins=joined.joins,
        subtitles_accepted=joined.subtitles_accepted,
        override=ProfileOverrideModel(**joined.override.to_dict()),
    )


@router.put(
    "/acquisition/followed/{followedId}/profile",
    operation_id="setAcquisitionProfile",
    response_model=FollowModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def set_acquisition_profile(
    followed_id: FollowedIdParam,
    body: Annotated[ChosenProfileModel, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowModel:
    """Write what one acquisition changes in the quality profile, never the profile itself, in one write.

    Args:
        followed_id: The medium's key.
        body: The parts written: the caller's floor, the VOSTFR exception, the whole override. One left out
            is left as it is.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The follow as it now stands.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key.
        AppNotFound: ``acquisition.not_found`` when no follow the caller may see holds the key.
        AppForbidden: ``acquisition.not_requester`` when the caller neither asked for it nor pilots every one,
            or sends a floor for an acquisition it did not ask for.
    """
    view = app_services.acquisition.follows.set_profile(signed_in, AcquisitionKey.parse(followed_id), body.chosen())
    return FollowModel.from_view(view, _now())


@router.put(
    "/acquisition/followed/{followedId}/pause",
    operation_id="setAcquisitionPause",
    response_model=FollowModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def set_acquisition_pause(
    followed_id: FollowedIdParam,
    body: Annotated[SetPauseBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowModel:
    """Set the caller's pause on one acquisition.

    Args:
        followed_id: The medium's key.
        body: Whether the caller pauses its own ask.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The follow, its pause recomputed.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key.
        AppNotFound: ``acquisition.not_found`` when no follow the caller may see holds the key.
        AppForbidden: ``acquisition.not_requester`` when the caller did not ask for it.
    """
    view = app_services.acquisition.follows.set_pause(signed_in, AcquisitionKey.parse(followed_id), body.paused)
    return FollowModel.from_view(view, _now())


@router.post(
    "/acquisition/requesters/reassign",
    operation_id="reassignRequester",
    response_model=Requesters,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def reassign_requester(
    body: Annotated[ReassignBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Requesters:
    """Move one requester of an acquisition to another account.

    Args:
        body: What the key names, the key, the requester moved off and the account moved on.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acquisition's requesters after the move.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``acquisition`` for a malformed key.
        AppNotFound: ``account.unknown`` when the target is no account of the roster,
            ``acquisition.not_found`` when no such subject the caller may see holds the key.
        AppForbidden: ``acquisition.not_requester`` when the source did not ask for it.
    """
    try:
        key = AcquisitionKey.parse(body.acquisition)
    except AppBadRequest:
        raise AppBadRequest(
            "Malformed acquisition key.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["acquisition"]}
        ) from None
    refs = app_services.acquisition.follows.reassign(
        signed_in, body.kind, key, AccountId(body.source), AccountId(body.target)
    )
    return Requesters.from_refs(refs)


@router.get(
    "/acquisition/followed/{followedId}/completeness",
    operation_id="readFollowCompleteness",
    response_model=FollowCompletenessModel,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def read_follow_completeness(
    followed_id: FollowedIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowCompletenessModel:
    """What has aired against what the library holds, season by season, for one follow.

    Args:
        followed_id: The medium's key.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The follow's completeness.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``followedId`` for a malformed key.
        AppNotFound: ``acquisition.not_found`` when no follow the caller may read holds the key.
    """
    return FollowCompletenessModel.from_completeness(
        app_services.acquisition.completeness.read(signed_in, AcquisitionKey.parse(followed_id))
    )


@router.post(
    "/acquisition/suggestions/others",
    operation_id="showOtherSuggestions",
    response_model=SuggestionsTurnModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def show_other_suggestions(
    body: SuggestionsShownModel,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> SuggestionsTurnModel:
    """Put the cards the reader was shown behind those they were not, for their account alone.

    Args:
        body: The cards in front of the reader, and the kind read alone.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether every card had been shown, so the deck starts again.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``suggestionId`` for a malformed handle.
    """
    restarted = app_services.acquisition.suggestions.show_others(signed_in, body.shown, body.kind)
    return SuggestionsTurnModel(restarted=restarted)


@router.post(
    "/acquisition/suggestions/{suggestionId}/rejection",
    operation_id="rejectSuggestion",
    response_model=Acknowledgement,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def reject_suggestion(
    suggestion_id: SuggestionIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledgement:
    """Reject a suggestion for the signed-in account alone: its deck no longer holds the title.

    Args:
        suggestion_id: The card's handle.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``suggestionId`` for a malformed id.
        AppNotFound: ``suggestion.not_found`` when no card of the deck bears it.
    """
    app_services.acquisition.suggestions.reject(signed_in, suggestion_id)
    return Acknowledgement(ok=True)


@router.delete(
    "/acquisition/suggestions/{suggestionId}/rejection",
    operation_id="undoSuggestionRejection",
    response_model=Acknowledgement,
    status_code=200,
    responses=_FOLLOW_RESPONSES,
)
def undo_suggestion_rejection(
    suggestion_id: SuggestionIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledgement:
    """Undo the signed-in account's rejection of a suggestion.

    Args:
        suggestion_id: The card's handle.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``suggestionId`` for a malformed id.
        AppNotFound: ``suggestion.not_found`` when the account holds no rejection of it.
    """
    app_services.acquisition.suggestions.undo_rejection(signed_in, suggestion_id)
    return Acknowledgement(ok=True)

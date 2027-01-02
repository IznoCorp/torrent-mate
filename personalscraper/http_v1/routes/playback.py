"""PlexRemote's reads: what plays, the history, its filters, its pictures, and who saw a medium."""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Path, Query, Response

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.errors import AppBadRequest, AppRefusal, RefusalCode
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.app.services import AppServices
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.contract import PROBLEM_RESPONSES, SQLITE_MAX_INTEGER
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.playback import (
    MediumPersonModel,
    MediumViewingsAnswer,
    PersonModel,
    PlaybackDeviceModel,
    PlaybackModel,
    PlaybacksAnswer,
    ViewingChoicesAnswer,
    ViewingKind,
    ViewingModel,
    ViewingsAnswer,
)
from personalscraper.http_v1.models.text import SearchText
from personalscraper.logger import get_logger

router = APIRouter()
log = get_logger("http_v1.playback")

_WITH_404: Final[dict[int | str, dict[str, Any]]] = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}
_IMAGE: Final[dict[str, Any]] = {"schema": {"type": "string", "format": "binary"}}
_Number = Annotated[int, Path(alias="viewingId", ge=1, le=SQLITE_MAX_INTEGER, description="the viewing")]
_Id = Annotated[int | None, Query(ge=1, le=SQLITE_MAX_INTEGER)]
_Instant = Annotated[float | None, Query(ge=0, description="epoch seconds")]


@router.get(
    "/playback/now",
    operation_id="readPlaybacks",
    response_model=PlaybacksAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_playbacks(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> PlaybacksAnswer:
    """What plays on the Plex server now, as far as the reader may see.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The playbacks, and whether the server is heard.
    """
    heard_at, plex, playbacks = app_services.playback.read_now(signed_in)
    return PlaybacksAnswer(heard_at=heard_at, plex=plex, playbacks=[PlaybackModel.of(one) for one in playbacks])


@router.get(
    "/playback/viewings",
    operation_id="readViewings",
    response_model=ViewingsAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_viewings(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    person: _Id = None,
    kind: Annotated[ViewingKind | None, Query()] = None,
    since: Annotated[float | None, Query(alias="from", ge=0, description="epoch seconds")] = None,
    until: Annotated[float | None, Query(alias="to", ge=0, description="epoch seconds")] = None,
    device: _Id = None,
    typed: Annotated[SearchText | None, Query(alias="q", max_length=200)] = None,
    provider: Annotated[Provider | None, Query()] = None,
    provider_id: Annotated[str | None, Query(alias="providerId", min_length=1, max_length=32)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=SQLITE_MAX_INTEGER)] = 0,
) -> ViewingsAnswer:
    """The viewings the reader may see, newest first.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        person: One person alone.
        kind: Films or episodes alone.
        since: Ended after.
        until: Ended before.
        device: One device alone.
        typed: Words of a title.
        provider: One film or show alone: its provider, with ``providerId`` and ``kind``.
        provider_id: Its id there.
        limit: How many.
        offset: How many to skip.

    Returns:
        The page, and how many match.

    Raises:
        AppBadRequest: ``request.invalid`` for a medium named in part: a provider, an id and a kind go together.
    """
    medium = None
    if provider is not None or provider_id is not None:
        if provider is None or provider_id is None or kind is None:
            named = (("provider", provider), ("providerId", provider_id), ("kind", kind))
            missing = [name for name, value in named if not value]
            raise AppBadRequest(
                "A medium is asked by provider, id and kind.",
                code=RefusalCode.REQUEST_INVALID,
                params={"fields": missing},
            )
        medium = (provider.value, provider_id)
    total, viewings = app_services.playback.read_viewings(
        signed_in,
        person=person,
        kind=kind,
        since=since,
        until=until,
        device=device,
        typed=typed,
        medium=medium,
        limit=limit,
        offset=offset,
    )
    return ViewingsAnswer(total=total, viewings=[ViewingModel.of(one) for one in viewings])


@router.get(
    "/playback/viewings/choices",
    operation_id="readViewingChoices",
    response_model=ViewingChoicesAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_viewing_choices(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ViewingChoicesAnswer:
    """What the history's filters may offer this reader.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The people, the devices and since when.
    """
    people, devices, since = app_services.playback.read_choices(signed_in)
    return ViewingChoicesAnswer(
        people=[PersonModel.of(one) for one in people],
        devices=[PlaybackDeviceModel.of(one) for one in devices],
        since=since,
    )


@router.get(
    "/playback/viewings/{viewingId}/poster",
    operation_id="readViewingPoster",
    response_class=Response,
    status_code=200,
    responses={
        **_WITH_404,
        200: {"description": "the picture", "content": {"image/jpeg": _IMAGE, "image/png": _IMAGE}},
    },
)
def read_viewing_poster(
    viewing_id: _Number,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Response:
    """Plex's picture of what a viewing is of, relayed, for a medium the library holds no poster of.

    Args:
        viewing_id: The viewing.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The image.

    Raises:
        AppNotFound: ``media.not_found`` for a viewing the reader may not see, or one without a picture.
    """
    content, media_type = app_services.playback.read_poster(signed_in, viewing_id)
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@router.get(
    "/media/{provider}/{providerId}/episodes/{season}/{episode}/still",
    operation_id="readEpisodeStill",
    response_class=Response,
    status_code=200,
    responses={
        **_WITH_404,
        200: {"description": "the picture", "content": {"image/jpeg": _IMAGE, "image/png": _IMAGE}},
    },
)
def read_episode_still(
    provider: Annotated[Provider, Path()],
    provider_id: Annotated[str, Path(alias="providerId")],
    season: Annotated[int, Path(ge=0, le=SQLITE_MAX_INTEGER)],
    episode: Annotated[int, Path(ge=0, le=SQLITE_MAX_INTEGER)],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Response:
    """Plex's picture of an episode, relayed, the show matched by its provider id.

    Args:
        provider: The provider the id belongs to.
        provider_id: The show's id at that provider.
        season: Season number.
        episode: Episode number.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The image.

    Raises:
        AppNotFound: ``media.not_found`` when Plex holds no picture of it.
    """
    ref = parse_media_ref(provider.value, provider_id)
    content, media_type = app_services.playback.read_still(signed_in, ref, season, episode)
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@router.get(
    "/media/{provider}/{providerId}/viewings",
    operation_id="readMediumViewings",
    response_model=MediumViewingsAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_medium_viewings(
    provider: Annotated[Provider, Path()],
    provider_id: Annotated[str, Path(alias="providerId")],
    kind: Annotated[Literal["movie", "show"], Query()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> MediumViewingsAnswer:
    """Who saw a film or a show, as far as the reader may see.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        kind: Which of the two the id names.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        One entry per person.
    """
    people = app_services.playback.read_medium(signed_in, provider.value, provider_id, kind)
    episodes = None
    if kind == "show" and people:
        # THE SHOW'S OWN FIGURE, the seasons read's: one total on the sheet, never a second count of it.
        ref = (
            MediaRef(imdb_id=provider_id)
            if provider is Provider.IMDB
            else MediaRef(tvdb_id=int(provider_id))
            if provider is Provider.TVDB and provider_id.isdigit()
            else MediaRef(tmdb_id=int(provider_id))
            if provider_id.isdigit()
            else None
        )
        try:
            tally = None if ref is None else app_services.library.read_seasons(signed_in, ref, "show").tally
            episodes = None if tally is None else tally.aired
        except AppRefusal:
            # Not said rather than guessed: a reader without the library, a show it cannot read.
            log.info("http_v1.playback.episodes_unsaid", provider=provider.value)
    return MediumViewingsAnswer(people=[MediumPersonModel.of(one) for one in people], episodes=episodes)

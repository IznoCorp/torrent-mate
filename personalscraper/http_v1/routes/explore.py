"""The exploration routes: a person's titles, a studio's and a saga's, each ONE call on the exploration service.

The contract files them under its ``media`` tag.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES, SQLITE_MAX_INTEGER
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.explore import (
    CompanyOf,
    ExplorePersonModel,
    ExploreStudioModel,
    PersonJob,
    PersonSectionName,
    PersonTitlesModel,
    SagaTitlesModel,
    StudioSectionName,
    StudioTitlesModel,
    TitleKind,
)

router = APIRouter()

_RESPONSES = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

#: TMDB stops a list at this page.
_LAST_PAGE: Final = 500

PersonIdParam = Annotated[int, Path(alias="personId", ge=1, le=SQLITE_MAX_INTEGER, description="the person's TMDB id")]
StudioIdParam = Annotated[
    int,
    Path(alias="studioId", ge=1, le=SQLITE_MAX_INTEGER, description="the TMDB id of the studio, or of the network"),
]
SagaIdParam = Annotated[int, Path(alias="sagaId", ge=1, le=SQLITE_MAX_INTEGER, description="the saga's TMDB id")]
OfParam = Annotated[
    CompanyOf, Query(description="a studio, or a show's broadcaster (`network`): TMDB numbers them apart")
]
KindParam = Annotated[TitleKind | None, Query(description="films or shows; the first that has titles when absent")]
PageParam = Annotated[int, Query(ge=1, le=_LAST_PAGE, description="the page, from 1")]


@router.get(
    "/people/{personId}",
    operation_id="readPerson",
    response_model=ExplorePersonModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_RESPONSES,
)
def read_person(
    person_id: PersonIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ExplorePersonModel:
    """A person's page header: who they are, and the jobs they have titles in.

    Args:
        person_id: The person.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The header.

    Raises:
        AppNotFound: ``media.not_found``.
        AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
    """
    return ExplorePersonModel.from_view(app_services.exploration.read_person(signed_in, person_id))


@router.get(
    "/people/{personId}/titles",
    operation_id="readPersonTitles",
    response_model=PersonTitlesModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_RESPONSES,
)
def read_person_titles(
    person_id: PersonIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    kind: KindParam = None,
    job: Annotated[PersonJob | None, Query(description="the job; the one the person is known for when absent")] = None,
    section: Annotated[PersonSectionName, Query(description="the section")] = "released",
    page: PageParam = 1,
) -> PersonTitlesModel:
    """One page of one section of a person's titles, each saying where it stands.

    Args:
        person_id: The person.
        signed_in: The signed-in actor.
        app_services: The application services.
        kind: Films or shows.
        job: The job.
        section: The section.
        page: The page.

    Returns:
        The page.

    Raises:
        AppNotFound: ``media.not_found``.
        AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
    """
    return PersonTitlesModel.from_read(
        app_services.exploration.person_titles(signed_in, person_id, kind=kind, job=job, section=section, page=page)
    )


@router.get(
    "/studios/{studioId}",
    operation_id="readStudio",
    response_model=ExploreStudioModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_RESPONSES,
)
def read_studio(
    studio_id: StudioIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    of: OfParam = "studio",
) -> ExploreStudioModel:
    """A studio's or a network's page header, with how many titles it has.

    Args:
        studio_id: The studio or the network.
        signed_in: The signed-in actor.
        app_services: The application services.
        of: Which.

    Returns:
        The header.

    Raises:
        AppNotFound: ``media.not_found``.
        AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
    """
    return ExploreStudioModel.from_view(app_services.exploration.read_studio(signed_in, studio_id, of))


@router.get(
    "/studios/{studioId}/titles",
    operation_id="readStudioTitles",
    response_model=StudioTitlesModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_RESPONSES,
)
def read_studio_titles(
    studio_id: StudioIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    of: OfParam = "studio",
    kind: KindParam = None,
    section: Annotated[StudioSectionName, Query(description="the section")] = "released",
    everything: Annotated[
        bool, Query(alias="all", description="the released list with its two floors (votes, length) lifted")
    ] = False,
    year: Annotated[int | None, Query(ge=1888, le=2100, description="only that year's titles")] = None,
    page: PageParam = 1,
) -> StudioTitlesModel:
    """One page of a studio's or a network's titles, each saying where it stands.

    Args:
        studio_id: The studio or the network.
        signed_in: The signed-in actor.
        app_services: The application services.
        of: Which.
        kind: Films or shows.
        section: The section.
        everything: Lift the released list's floors.
        year: Only that year.
        page: The page.

    Returns:
        The page.

    Raises:
        AppNotFound: ``media.not_found``.
        AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
    """
    return StudioTitlesModel.from_read(
        app_services.exploration.studio_titles(
            signed_in,
            studio_id,
            of=of,
            kind=kind,
            section=section,
            everything=everything,
            year=year,
            page=page,
        )
    )


@router.get(
    "/sagas/{sagaId}/titles",
    operation_id="readSagaTitles",
    response_model=SagaTitlesModel,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_RESPONSES,
)
def read_saga_titles(
    saga_id: SagaIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> SagaTitlesModel:
    """A saga's films, each saying where it stands.

    Args:
        saga_id: The saga.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The films.

    Raises:
        AppNotFound: ``media.not_found``.
        AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
    """
    return SagaTitlesModel.from_read(app_services.exploration.saga_titles(signed_in, saga_id))

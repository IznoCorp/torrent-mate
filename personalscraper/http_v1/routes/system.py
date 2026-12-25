"""The ``system`` tag's routes: what the running process is, and the system screen's reads (K8 DESIGN § 2.5, § 2.6).

Each system screen's read makes ONE call to :class:`~personalscraper.app.system.service.SystemService`;
none looks at a service or a dependency itself.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.system import CodeErrors, DependencyFact, Health, ServiceFact, Version

router = APIRouter()


@router.get(
    "/health",
    operation_id="readHealth",
    response_model=Health,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_health(app_services: Annotated[AppServices, Depends(services)]) -> Health:
    """That the process answers, and the commit it serves; public, and it opens no store.

    Args:
        app_services: The application services.

    Returns:
        The commit read once at boot, so a deploy catches a process that did not restart.
    """
    return Health(status="ok", build_commit=app_services.build_info.commit)


@router.get(
    "/version",
    operation_id="readVersion",
    response_model=Version,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_version(app_services: Annotated[AppServices, Depends(services)]) -> Version:
    """The version and the commit the running process serves.

    Args:
        app_services: The application services.

    Returns:
        The build read once at boot, so a stale process never claims a newer stamp.
    """
    build = app_services.build_info
    return Version(version=build.version, commit=build.commit)


@router.get(
    "/system/services",
    operation_id="readServices",
    response_model=list[ServiceFact],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_services(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[ServiceFact]:
    """This site's services, and whether each answers.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The services; what the engine watched is ``unknown`` while it is down.
    """
    return [ServiceFact.from_fact(fact) for fact in app_services.system.reads.services(signed_in)]


@router.get(
    "/system/dependencies",
    operation_id="readDependencies",
    response_model=list[DependencyFact],
    # ``restriction`` is set only where there is one (Plex under ``web.plex_sign_in_only``, a switched-off torrent
    # client): the rest read as before.
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_dependencies(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[DependencyFact]:
    """What the engine depends on, and whether each answers.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The dependencies; each is ``unknown`` while the engine is down, and Plex says ``restriction`` when it serves
        the sign-in alone, and so does a torrent client the configuration switches off.
    """
    return [DependencyFact.from_fact(fact) for fact in app_services.system.reads.dependencies(signed_in)]


@router.get(
    "/system/errors",
    operation_id="readErrors",
    response_model=CodeErrors,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_errors(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> CodeErrors:
    """How many runs failed over the last seven days, out of how many, and the latest.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The tally.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return CodeErrors.from_errors(app_services.system.reads.errors(signed_in))

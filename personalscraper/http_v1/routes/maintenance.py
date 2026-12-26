"""Maintenance's reads: disks, index health, locks, schedulers and the journal of deletions (K8 DESIGN § 2.6).

Each makes ONE call to :class:`~personalscraper.app.system.service.SystemService`; none changes anything.
The actions are another module's.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.services import AppServices
from personalscraper.app.system.reads import DEFAULT_JOURNAL_PAGE
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.maintenance import DeletionJournal, DiskFact, IndexFact, Locks, SchedulerFact

router = APIRouter()


@router.get(
    "/maintenance/disks",
    operation_id="readDisks",
    response_model=list[DiskFact],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_disks(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[DiskFact]:
    """The disks, and how full each is.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        One per configured disk, the staging disk last.
    """
    return [DiskFact.from_fact(fact) for fact in app_services.system.reads.disks(signed_in)]


@router.get(
    "/maintenance/index-health",
    operation_id="readIndexHealth",
    response_model=list[IndexFact],
    # A freeze is left out, never null, on every figure but a last scan the guard stopped.
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_index_health(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[IndexFact]:
    """The indexer's own figures.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The figures; no ``last_scan`` before the first scan.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return [IndexFact.from_fact(fact) for fact in app_services.system.reads.index_health(signed_in)]


@router.get(
    "/maintenance/locks",
    operation_id="readLocks",
    response_model=Locks,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_locks(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Locks:
    """What holds the pipeline, the two pauses, and what temporary entries a crash left behind.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The locks; the walk for temporary entries is ``pending`` until it has ended once.
    """
    return Locks.from_locks(app_services.system.reads.locks(signed_in))


@router.get(
    "/maintenance/schedulers",
    operation_id="readSchedulers",
    response_model=list[SchedulerFact],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_schedulers(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[SchedulerFact]:
    """The scheduled jobs, their cadence and their last pass.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        One per job.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return [SchedulerFact.from_fact(fact) for fact in app_services.system.reads.schedulers(signed_in)]


@router.get(
    "/maintenance/destructive-log",
    operation_id="readDeletionJournal",
    response_model=DeletionJournal,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_deletion_journal(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    limit: Annotated[int, Query(description="how many rows, at most; newest first")] = DEFAULT_JOURNAL_PAGE,
    offset: Annotated[int, Query(description="how many to skip")] = 0,
) -> DeletionJournal:
    """What has been deleted, and when.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        limit: The most rows.
        offset: How many to skip.

    Returns:
        The page, newest first, and the journal's total.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return DeletionJournal.from_page(app_services.system.reads.deletion_journal(signed_in, limit=limit, offset=offset))

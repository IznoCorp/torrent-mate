"""The ``pipeline`` tag's routes: asking a run, reading the pipeline, its levers (K4b P21, § 20, L20), its history.

The levers act over every lane (O-6 A): the pause stops admission and each tunnel at its next rung
boundary, the kill signals every running tunnel and pipeline-lane worker (each tunnel left
``step_error``, resumable), the automatic trigger is the watcher half's sentinel.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.app.history import reads
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.model import RunOptions, RunTrigger
from personalscraper.app.tunnels.levers import PipelineView
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.pipeline import (
    Pipeline,
    PipelineFact,
    PipelineRunSummary,
    PipelineStateAnswer,
    PipelineStep,
    RunAnswer,
    RunDetail,
    RunHistory,
    RunSummary,
    WatcherAnswer,
    WatcherBody,
)

router = APIRouter()


def _summary(view: PipelineView) -> PipelineRunSummary | None:
    """The wire's ``last`` from the newest settled run: facts, not copy (D-L08-5).

    Args:
        view: The pipeline's view; its ``last`` is the run, or ``None`` before any.

    Returns:
        Its summary: the start and the duration in seconds, one fact per step it recorded; ``None``
        before any run.
    """
    run = view.last
    if run is None:
        return None
    return PipelineRunSummary(
        uid=run.run_uid,
        when=run.started_at,
        duration=max(0.0, run.ended_at - run.started_at),
        trigger=run.trigger,
        outcome=run.outcome,
        facts=[
            PipelineFact(
                name=step.name,
                status=step.status,
                success_count=step.success_count,
                skip_count=step.skip_count,
                error_count=step.error_count,
                unmatched_count=step.unmatched_count,
                counts=step.counts,
            )
            for step in run.steps
        ],
    )


@router.get(
    "/pipeline/status",
    operation_id="readPipeline",
    response_model=Pipeline,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_pipeline(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Pipeline:
    """The pipeline: its state over every lane, its automatic trigger, its steps and its last run.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The pipeline; its steps by their codes, its last run as facts, which the interface words.

    Raises:
        AppForbidden: ``right.missing`` (``system.view``).
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    view = app_services.tunnels.levers.read(signed_in)
    return Pipeline(
        steps=[PipelineStep(name=name) for name in view.steps],
        last=_summary(view),
        watcher_enabled=view.watcher_enabled,
        watcher_configured=view.watcher_configured,
        watcher_down=view.watcher_down,
        state=view.state,
    )


@router.post(
    "/pipeline/pause",
    operation_id="pausePipeline",
    response_model=PipelineStateAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def pause_pipeline(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> PipelineStateAnswer:
    """Pause: no tunnel admitted, the running ones stopped at their next rung boundary.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The state it leaves the pipeline in.

    Raises:
        AppForbidden: ``right.missing``, ``instance.forbidden_write`` before the sentinel is written.
    """
    return PipelineStateAnswer(state=app_services.tunnels.levers.pause(signed_in))


@router.post(
    "/pipeline/resume",
    operation_id="resumePipeline",
    response_model=PipelineStateAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def resume_pipeline(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> PipelineStateAnswer:
    """Resume: tunnels admitted again, the paused ones climbing on.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The state it leaves the pipeline in.

    Raises:
        AppForbidden: ``right.missing``, ``instance.forbidden_write`` before the sentinel is lifted.
    """
    return PipelineStateAnswer(state=app_services.tunnels.levers.resume(signed_in))


@router.post(
    "/pipeline/kill",
    operation_id="killPipeline",
    response_model=PipelineStateAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def kill_pipeline(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> PipelineStateAnswer:
    """Stop every running tunnel and pipeline-lane worker; the queued ones stay queued.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        ``stopping`` when a worker was signalled, else the state the pipeline stands in.

    Raises:
        AppForbidden: ``right.missing``, ``instance.forbidden_write`` before any signal.
    """
    return PipelineStateAnswer(state=app_services.tunnels.levers.kill(signed_in))


@router.post(
    "/pipeline/watcher",
    operation_id="setWatcher",
    response_model=WatcherAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def set_watcher(
    body: WatcherBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> WatcherAnswer:
    """Turn the automatic trigger on or off, and say which it now is.

    Args:
        body: Whether it is to be on.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether it is now on.

    Raises:
        AppForbidden: ``right.missing``, ``instance.forbidden_write`` before the sentinel moves.
    """
    return WatcherAnswer(watcher_enabled=app_services.tunnels.levers.set_watcher(signed_in, enabled=body.enabled))


@router.post(
    "/pipeline/run",
    operation_id="runPipeline",
    response_model=RunAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def run_pipeline(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RunAnswer:
    """Ask a pipeline run: queued visibly, or joined to the equal one already waiting.

    The process starts nothing: the supervisor's lease is the only authority that admits
    a queued request, so the answer is ``queued`` (or ``running`` for a request already
    admitted), never ``idle``.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The state of the request answering the ask, and its uid.

    Raises:
        AppForbidden: ``right.missing``, ``instance.forbidden_write`` before anything is queued.
    """
    asked = app_services.runs.ask_run(signed_in, trigger=RunTrigger.WEB, options=RunOptions())
    return RunAnswer(state=asked.state, uid=asked.uid)


@router.get(
    "/pipeline/history",
    operation_id="readPipelineHistory",
    response_model=RunHistory,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_pipeline_history(
    app_services: Annotated[AppServices, Depends(services)],
    limit: Annotated[int, Query(description="how many runs, at most")] = reads.DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(description="how many to skip")] = 0,
    sort: Annotated[
        Literal["started_at", "-started_at"], Query(description="oldest or newest first; newest by default")
    ] = "-started_at",
    kind: Annotated[reads.RunKindFilter, Query(description="which runs; all by default")] = reads.RunKindFilter.ALL,
) -> RunHistory:
    """The recent runs, a page at a time, and whether the list can be trusted.

    Args:
        app_services: The application services.
        limit: The most runs.
        offset: How many to skip.
        sort: Oldest or newest first.
        kind: Which runs.

    Returns:
        The page; ``degraded`` when the history cannot be read.

    Raises:
        AppForbidden: ``right.missing`` (``system.view``), from the perimeter.
    """
    page = app_services.system.history.page(limit=limit, offset=offset, ascending=sort == "started_at", kind=kind)
    return RunHistory(runs=[RunSummary.of(run) for run in page.runs], total=page.total, degraded=page.degraded)


@router.get(
    "/pipeline/history/{runUid}",
    operation_id="readRun",
    response_model=RunDetail,
    # Every field of the run is set; what is left out is what a check's ``notTaken`` does not say.
    response_model_exclude_unset=True,
    status_code=200,
    responses={**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]},
)
def read_run(
    run_uid: Annotated[str, Path(alias="runUid", description="the run")],
    app_services: Annotated[AppServices, Depends(services)],
) -> RunDetail:
    """One passage: what triggered it, how it ended, its steps and its raw output.

    Args:
        run_uid: The run.
        app_services: The application services.

    Returns:
        The run.

    Raises:
        AppForbidden: ``right.missing`` (``system.view``), from the perimeter.
        AppNotFound: ``run.not_found`` when no run, nor request waiting to become one, has that uid.
        AppUnavailable: ``library.unavailable`` when the history cannot be read.
    """
    run = app_services.system.history.run(run_uid)
    if run is None:
        raise AppNotFound("No run carries that identifier.", code=RefusalCode.RUN_NOT_FOUND)
    return RunDetail.of(run)

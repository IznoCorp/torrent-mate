"""The ``pipeline`` tag's routes: asking a run, reading the pipeline and moving its levers (K4b P21, § 20, L20).

The levers act over every lane (O-6 A): the pause stops admission and each tunnel at its next rung
boundary, the kill signals every running tunnel and pipeline-lane worker (each tunnel left
``step_error``, resumable), the automatic trigger is the watcher half's sentinel.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends

from personalscraper.app.accounts.actor import Actor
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
    WatcherAnswer,
    WatcherBody,
)

router = APIRouter()

#: The run-less ``last``: the contract requires it, so before any run every slot is empty.
_NO_RUN: Final = PipelineRunSummary(uid="", when="", duration="", trigger="", outcome="", facts=[])


def _summary(view: PipelineView) -> PipelineRunSummary:
    """The wire's ``last`` from the newest settled run: facts, not copy.

    Args:
        view: The pipeline's view; its ``last`` is the run, or ``None`` before any.

    Returns:
        Its summary: the start ISO-8601 UTC, the duration in seconds, one fact per step it recorded.
    """
    run = view.last
    if run is None:
        return _NO_RUN
    return PipelineRunSummary(
        uid=run.run_uid,
        when=datetime.fromtimestamp(run.started_at, tz=UTC).isoformat(),
        duration=f"{max(0.0, run.ended_at - run.started_at):.0f}",
        trigger=run.trigger,
        outcome=run.outcome,
        facts=[PipelineFact(name=name) for name in run.step_names],
    )


@router.get(
    "/pipeline/status",
    operation_id="readPipeline",
    response_model=Pipeline,
    response_model_exclude_none=True,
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
        The pipeline; the steps' words come from the backend's ``pipeline`` catalogue.

    Raises:
        AppForbidden: ``right.missing`` (``system.view``).
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    view = app_services.tunnels.levers.read(signed_in)
    return Pipeline(
        steps=[PipelineStep(name=step.name, label=step.label, description=step.description) for step in view.steps],
        last=_summary(view),
        watcher_enabled=view.watcher_enabled,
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

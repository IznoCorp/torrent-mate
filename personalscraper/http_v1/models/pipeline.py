"""The ``pipeline`` tag's bodies."""

from __future__ import annotations

from typing import Literal

from personalscraper.http_v1.contract import ContractModel


class RunAnswer(ContractModel):
    """The answer to an asked run: ``runPipeline``'s, and ``runMaintenanceAction``'s.

    Attributes:
        state: The contract's ``PipelineState``: what the request answering the ask stands at.
        uid: The request's uid, which becomes the run's ``pipeline_run.run_uid`` once admitted.
    """

    state: Literal["idle", "running", "queued", "paused", "stopping"]
    uid: str


#: The contract's ``PipelineState``.
PipelineStateWire = Literal["idle", "running", "queued", "paused", "stopping"]


class PipelineStep(ContractModel):
    """One step of the pipeline (the contract's ``PipelineStep``): its code, which the interface words.

    Attributes:
        name: The step's code.
    """

    name: str


class PipelineFact(ContractModel):
    """What one step of the last run recorded (the contract's ``PipelineFact``): its outcome and counts.

    Facts, not copy (D-L08-5): the interface composes the step's line from them.

    Attributes:
        name: The step's code.
        status: How it ended, as the run recorded it (``success``, ``error``…).
        success_count: What it did.
        skip_count: What it skipped.
        error_count: What failed.
        unmatched_count: What the scraper could not match.
        counts: Its own tally, keyed by what it counted.
    """

    name: str
    status: str | None = None
    success_count: int | None = None
    skip_count: int | None = None
    error_count: int | None = None
    unmatched_count: int | None = None
    counts: dict[str, int] | None = None


class PipelineRunSummary(ContractModel):
    """The newest settled pipeline run (the contract's ``PipelineRunSummary``), as facts (D-L08-5).

    Attributes:
        uid: The run's uid.
        when: When it started, epoch seconds.
        duration: How long it lasted, in seconds.
        trigger: What started it, as a token.
        outcome: How it ended, as a code.
        facts: One per step it recorded.
    """

    uid: str
    when: float
    duration: float
    trigger: str
    outcome: str
    facts: list[PipelineFact]


class Pipeline(ContractModel):
    """``readPipeline``'s answer (the contract's ``Pipeline``).

    Attributes:
        steps: The nine engine steps.
        last: The newest settled run; ``None`` before any.
        watcher_enabled: Whether the automatic trigger is on.
        watcher_down: Whether it is on while no supervisor holds a live lease.
        state: What the pipeline does right now, over every lane.
    """

    steps: list[PipelineStep]
    last: PipelineRunSummary | None
    watcher_enabled: bool | None = None
    watcher_down: bool | None = None
    state: PipelineStateWire | None = None


class PipelineStateAnswer(ContractModel):
    """A lever's answer: the state it leaves the pipeline in.

    Attributes:
        state: The contract's ``PipelineState``.
    """

    state: PipelineStateWire


class WatcherBody(ContractModel):
    """``setWatcher``'s body.

    Attributes:
        enabled: Whether the automatic trigger is to be on.
    """

    enabled: bool


class WatcherAnswer(ContractModel):
    """``setWatcher``'s answer.

    Attributes:
        watcher_enabled: Whether the automatic trigger is now on.
    """

    watcher_enabled: bool

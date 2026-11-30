"""The ``pipeline`` tag's bodies."""

from __future__ import annotations

from typing import Literal

from personalscraper.http_v1.contract import ContractModel


class RunAnswer(ContractModel):
    """``runPipeline``'s answer (the contract's ``POST /pipeline/run`` 200).

    Attributes:
        state: The contract's ``PipelineState``: what the request answering the ask stands at.
        uid: The request's uid, which becomes the run's ``pipeline_run.run_uid`` once admitted.
    """

    state: Literal["idle", "running", "queued", "paused", "stopping"]
    uid: str


#: The contract's ``PipelineState``.
PipelineStateWire = Literal["idle", "running", "queued", "paused", "stopping"]


class PipelineStep(ContractModel):
    """One step of the pipeline (the contract's ``PipelineStep``).

    Attributes:
        name: The step's identifier.
        label: Its name, from the backend's ``pipeline`` catalogue (the contract still asks for words here).
        description: What it does, from the same catalogue.
    """

    name: str
    label: str
    description: str


class PipelineFact(ContractModel):
    """What one step of the last run reports (the contract's ``PipelineFact``): its name alone.

    The contract's pre-formatted ``result`` and ``secondaryLine`` are not sent (D-L08-5), nor
    ``blockedCount``, which ``pipeline_run`` does not hold.

    Attributes:
        name: The step this fact reports on.
        result: Never sent.
        secondary_line: Never sent.
        blocked_count: Never sent.
    """

    name: str
    result: str | None = None
    secondary_line: str | None = None
    blocked_count: int | None = None


class PipelineRunSummary(ContractModel):
    """The newest settled pipeline run (the contract's ``PipelineRunSummary``).

    Its slots are facts, not copy: ``when`` the start as ISO-8601 UTC, ``duration`` its seconds. Before
    any run every slot is empty (the contract makes ``last`` required; row 106 makes it nullable).

    Attributes:
        uid: The run's uid.
        when: When it started, ISO-8601.
        duration: How long it lasted, in seconds.
        trigger: What started it.
        outcome: How it ended.
        facts: One per step it recorded.
    """

    uid: str
    when: str
    duration: str
    trigger: str
    outcome: str
    facts: list[PipelineFact]


class Pipeline(ContractModel):
    """``readPipeline``'s answer (the contract's ``Pipeline``).

    Attributes:
        steps: The nine engine steps.
        last: The newest settled run.
        watcher_enabled: Whether the automatic trigger is on.
        watcher_down: Whether it is on while no supervisor holds a live lease.
        state: What the pipeline does right now, over every lane.
    """

    steps: list[PipelineStep]
    last: PipelineRunSummary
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

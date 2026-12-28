"""The ``pipeline`` tag's bodies. The history's times go out in ISO 8601 UTC, read as epoch seconds."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

from pydantic import WithJsonSchema

from personalscraper.app.acquisition.follows import RefusedSearch
from personalscraper.app.history import reads
from personalscraper.app.history.run_reader import NotTaken as NotTakenRecord
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.acquisition import GrabFailure, SearchRefusalsModel
from personalscraper.http_v1.models.filing import FilingProgressModel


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
        watcher_configured: Whether the configuration lets it run; off, no lever turns it on.
        watcher_down: Whether it is on while no supervisor holds a live lease.
        state: What the pipeline does right now, over every lane.
    """

    steps: list[PipelineStep]
    last: PipelineRunSummary | None
    watcher_enabled: bool | None = None
    watcher_configured: bool | None = None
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


#: The tally keys the contract names on a history step: what a detection found, and what became of it (DOIT-6).
_NAMED_COUNTS: Final = ("detected", "available", "grabbed", "unsearched")

#: A history step's own tally: any key it counted, those above declared.
StepTally = Annotated[
    dict[str, int],
    WithJsonSchema(
        {
            "type": "object",
            "additionalProperties": {"type": "integer"},
            "properties": {name: {"type": "integer"} for name in _NAMED_COUNTS},
        }
    ),
]


#: A reason's fact. The contract's ``number`` covers an integer, which the union keeps as one on the wire.
ReasonFact = Annotated[
    reads.ReasonParam,
    WithJsonSchema({"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "array", "items": {"type": "string"}}]}),
]


def _iso(moment: float | None) -> str | None:
    """An instant as the wire carries it.

    Args:
        moment: Epoch seconds, or ``None`` when there is none.

    Returns:
        ISO 8601, UTC; ``None`` for no instant.
    """
    return None if moment is None else datetime.fromtimestamp(moment, tz=UTC).isoformat()


class StepCounts(ContractModel):
    """One step of a run, as a list row needs it (the contract's ``StepCounts``).

    Attributes:
        name: The step's code.
        status: How it ended, as the run recorded it; empty when its entry names none.
        success_count: What it did.
        skip_count: What it skipped.
        error_count: What failed.
        unmatched_count: What the scraper could not match.
        counts: Its own tally, keyed by what it counted.
        ended_after_run: It ended after the run was recorded as ended: one medium's Plex check that
            settled after its passage, its status and end read from its tunnel.
        ended_at: When it ended; ``None`` when the step recorded no end. Served on the list too, so its line
            says the hour of a step that ended after the run (row 906).
    """

    name: str
    status: str
    success_count: int | None = None
    skip_count: int | None = None
    error_count: int | None = None
    unmatched_count: int | None = None
    counts: StepTally | None = None
    ended_after_run: bool = False
    ended_at: str | None = None

    @classmethod
    def of(cls, step: reads.PipelineStepRecord) -> StepCounts:
        """The wire of one recorded step.

        Args:
            step: The step.

        Returns:
            The body.
        """
        return cls(
            name=step.name,
            status=step.status or "",
            success_count=step.success_count,
            skip_count=step.skip_count,
            error_count=step.error_count,
            unmatched_count=step.unmatched_count,
            counts=step.counts,
            ended_after_run=step.ended_after_run,
            ended_at=_iso(step.ended_at),
        )


class RunSummary(ContractModel):
    """One passage, as the history lists it (the contract's ``RunSummary``).

    Attributes:
        run_uid: Its uid.
        trigger: What started it, as a token.
        dry_run: Whether it only previewed.
        started_at: When it started.
        ended_at: When it ended; ``None`` while it runs.
        outcome: How it ended; ``None`` when the run says nothing known.
        duration_s: How long it lasted, in seconds.
        kind: ``pipeline`` or ``maintenance``.
        command: A maintenance run's command.
        steps: Each step's name, status and counts.
        failed_step: The first step in error.
        blocked_count: How many media the run blocked.
        subject: For one medium's passage, its title.
        season: For one medium's passage, the season its release carries.
        release: For one medium's passage, its release's name.
        filing: While it runs and files a medium, where the copy stands; ``None`` otherwise.
    """

    run_uid: str
    trigger: str
    dry_run: bool
    started_at: str
    ended_at: str | None = None
    outcome: reads.RunOutcome | None = None
    duration_s: float | None = None
    kind: Literal["pipeline", "maintenance"]
    command: str | None = None
    steps: list[StepCounts]
    failed_step: str | None
    blocked_count: int
    subject: str | None
    season: int | None = None
    release: str | None = None
    filing: FilingProgressModel | None = None

    @classmethod
    def of(cls, run: reads.RunSummary) -> RunSummary:
        """The wire of one listed run.

        Args:
            run: The run.

        Returns:
            The body.
        """
        return cls.model_validate(
            {
                "run_uid": run.run_uid,
                "trigger": run.trigger,
                "dry_run": run.dry_run,
                "started_at": _iso(run.started_at),
                "ended_at": _iso(run.ended_at),
                "outcome": run.outcome,
                "duration_s": run.duration_s,
                "kind": run.kind,
                "command": run.command,
                "steps": [StepCounts.of(step) for step in run.steps],
                "failed_step": run.failed_step,
                "blocked_count": run.blocked_count,
                "subject": run.subject,
                "season": run.season,
                "release": run.release,
                "filing": None if run.filing is None else FilingProgressModel.of(run.filing),
            }
        )


class RunHistory(ContractModel):
    """``readPipelineHistory``'s answer (the contract's ``RunHistory``).

    Attributes:
        runs: The page's runs.
        total: How many runs match, before paging.
        degraded: The history could not be read: the page is not what it holds.
    """

    runs: list[RunSummary]
    total: int
    degraded: bool


class StepReason(ContractModel):
    """One reason of a step (the contract's ``StepReason``): a code and its facts.

    Attributes:
        code: What happened.
        params: The facts the code's words name.
    """

    code: reads.StepReasonCode
    params: dict[str, ReasonFact]


class NotTaken(ContractModel):
    """Why some of what a detection opened was searched and is not taken (the contract's ``NotTaken``).

    Attributes:
        count: How many media this holds back.
        refusals: What their searches found and refused, summed; left out when that is not the cause.
        grab_failed: Why their grab took nothing; left out when none was tried.
        inconclusive: Their search concluded nothing, the trackers did not answer; left out otherwise.
    """

    count: int
    refusals: SearchRefusalsModel | None = None
    grab_failed: GrabFailure | None = None
    inconclusive: bool | None = None

    @classmethod
    def of(cls, cause: NotTakenRecord) -> NotTaken:
        """The wire of one cause.

        Args:
            cause: The cause.

        Returns:
            The body.
        """
        held: dict[str, Any] = {"count": cause.count}
        if cause.refusals is not None:
            # Of several media at once: the sentence names no row and no hour.
            held["refusals"] = SearchRefusalsModel.from_refusals(RefusedSearch(cause.refusals, None, None, None))
        if cause.grab_failure is not None:
            held["grab_failed"] = cause.grab_failure
        if cause.inconclusive:
            held["inconclusive"] = True
        return cls(**held)


class StepTiming(StepCounts):
    """One step of a run, in full (the contract's ``StepTiming``): its counts, its times, its reasons.

    Attributes:
        started_at: When it started.
        elapsed_s: How long it lasted, in seconds.
        reasons: Why it did what it did; ``None`` for a run that kept no code.
        not_taken: On a detection's step, why media it opened were searched and are not taken; left out when
            nothing is held back.
    """

    started_at: str | None = None
    elapsed_s: float | None = None
    reasons: list[StepReason] | None = None
    not_taken: list[NotTaken] | None = None

    @classmethod
    def of(cls, step: reads.PipelineStepRecord) -> StepTiming:
        """The wire of one recorded step.

        Args:
            step: The step.

        Returns:
            The body.
        """
        elapsed = None if step.started_at is None or step.ended_at is None else step.ended_at - step.started_at
        reasons = (
            None
            if step.reasons is None
            else [StepReason(code=reason.code, params=reason.params) for reason in step.reasons]
        )
        held_back: dict[str, Any] = {}
        if step.not_taken:
            held_back["not_taken"] = [NotTaken.of(cause) for cause in step.not_taken]
        return cls(
            **StepCounts.of(step).model_dump(),
            started_at=_iso(step.started_at),
            elapsed_s=elapsed,
            reasons=reasons,
            **held_back,
        )


class RunDetail(ContractModel):
    """``readRun``'s answer (the contract's ``RunDetail``): one passage in full.

    Attributes:
        run_uid: Its uid.
        trigger: What started it, as a token.
        dry_run: Whether it only previewed.
        started_at: When it started.
        ended_at: When it ended; ``None`` while it runs.
        outcome: How it ended; ``None`` when the run says nothing known.
        duration_s: How long it lasted, in seconds.
        kind: ``pipeline`` or ``maintenance``.
        command: A maintenance run's command.
        steps: The steps as far as the run got.
        error: The error as the run recorded it: an exception's text, a child's output, or the
            English line of the log for a failure the engine composed.
        error_code: The code of a failure the engine composed (a timeout), which the interface
            words in the reader's language; ``None`` for an exception.
        error_params: The facts that code's words name; ``None`` without a code.
        options_json: What it was asked, as recorded.
        output_tail: The tail of its raw output.
        subject: For one medium's passage, its title.
        failed_reason: The step's own reason for the failure, when the step said one; left out otherwise.
        journey_id: For one medium's passage, the journey it climbed: the id its card serves in ``journeyId``;
            ``None`` for any other run, and for a passage whose request is gone.
        filing: While it runs and files a medium, where the copy stands; ``None`` otherwise.
    """

    run_uid: str
    trigger: str
    dry_run: bool
    started_at: str
    ended_at: str | None = None
    outcome: reads.RunOutcome | None = None
    duration_s: float | None = None
    kind: Literal["pipeline", "maintenance"]
    command: str | None = None
    steps: list[StepTiming]
    error: str | None = None
    error_code: reads.RunErrorCode | None = None
    error_params: dict[str, ReasonFact] | None = None
    options_json: str | None = None
    output_tail: str | None = None
    subject: str | None = None
    failed_reason: StepReason | None = None
    journey_id: str | None = None
    filing: FilingProgressModel | None = None

    @classmethod
    def of(cls, run: reads.RunDetail) -> RunDetail:
        """The wire of one run.

        Args:
            run: The run.

        Returns:
            The body.
        """
        return cls.model_validate(
            {
                "run_uid": run.run_uid,
                "trigger": run.trigger,
                "dry_run": run.dry_run,
                "started_at": _iso(run.started_at),
                "ended_at": _iso(run.ended_at),
                "outcome": run.outcome,
                "duration_s": run.duration_s,
                "kind": run.kind,
                "command": run.command,
                "steps": [StepTiming.of(step) for step in run.steps],
                "error": run.error,
                "error_code": run.error_code,
                "error_params": run.error_params,
                "options_json": run.options_json,
                "output_tail": run.output_tail,
                "subject": run.subject,
                "failed_reason": (
                    None
                    if run.failed_reason is None
                    else {"code": run.failed_reason.code, "params": run.failed_reason.params}
                ),
                "journey_id": run.journey_id,
                "filing": None if run.filing is None else FilingProgressModel.of(run.filing),
            }
        )

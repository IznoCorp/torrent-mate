"""The history's read model (K8 DESIGN § 2.3): a page of runs, and one run with its reason codes.

``pipeline_run`` of ``library.db`` stays the record until K9 (T-1), read through the indexer's view.
A page costs one statement, whatever its length. The quiet jobs' successful passes are left out of the
list (O-5) and stay readable as the last pass of their schedule.

A list that cannot be read answers ``degraded``, never a short list passing for a whole one; one run
that cannot be read is refused, never « not found ».
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from personalscraper.app.library.listing import library_unavailable, open_reader
from personalscraper.app.schedulers.jobs import JOBS
from personalscraper.app.supervisor.job_execution import SCHEDULED_JOBS
from personalscraper.indexer.library_view import IndexUnavailable, LibraryIndex, RunRow

# Re-exported: a read answers these, and the v1 interface reaches the engine through the application only.
from personalscraper.indexer.library_view import PipelineStepRecord as PipelineStepRecord
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import ReasonParam as ReasonParam
from personalscraper.reports.reasons import StepReasonCode as StepReasonCode

log = get_logger("app.history.reads")

#: The commands whose successful runs the list leaves out: those of the quiet jobs.
QUIET_COMMANDS: Final[frozenset[str]] = frozenset(
    SCHEDULED_JOBS[job].command for job, spec in JOBS.items() if spec.quiet
)

#: The most runs a page holds when the caller names no number.
DEFAULT_PAGE_SIZE: Final = 50

#: The largest number SQLite binds.
_SQLITE_MAX: Final = 2**63 - 1

_PIPELINE: Final = "pipeline"
_MAINTENANCE: Final = "maintenance"


class RunOutcome(StrEnum):
    """How a run ended, or that it has not (the contract's ``RunOutcome``)."""

    SUCCESS = "success"
    ERROR = "error"
    KILLED = "killed"
    RUNNING = "running"
    PAUSED = "paused"


class RunKindFilter(StrEnum):
    """Which runs a page keeps."""

    ALL = "all"
    PIPELINE = _PIPELINE
    MAINTENANCE = _MAINTENANCE


@dataclass(frozen=True)
class RunSummary:
    """One run, as the history lists it.

    Attributes:
        run_uid: Its uid.
        trigger: What started it, as a token.
        dry_run: Whether it only previewed.
        started_at: When it started, epoch seconds.
        ended_at: When it ended; ``None`` while it runs.
        outcome: How it ended; ``None`` when the row says nothing known.
        duration_s: How long it lasted; ``None`` while it runs.
        kind: ``pipeline`` or ``maintenance``.
        command: A maintenance run's command; ``None`` for a pipeline run.
        steps: Each step's name, status and counts.
        failed_step: The first step in error; ``None`` when none failed.
        blocked_count: How many media the run blocked.
        subject: For one medium's passage, its title; ``None`` otherwise.
    """

    run_uid: str
    trigger: str
    dry_run: bool
    started_at: float
    ended_at: float | None
    outcome: RunOutcome | None
    duration_s: float | None
    kind: str
    command: str | None
    steps: tuple[PipelineStepRecord, ...]
    failed_step: str | None
    blocked_count: int
    subject: str | None


@dataclass(frozen=True)
class HistoryPage:
    """A page of the history.

    Attributes:
        runs: The page's runs.
        total: How many runs are listed, before paging.
        degraded: The history could not be read: the page is not what it holds.
    """

    runs: tuple[RunSummary, ...]
    total: int
    degraded: bool = False


@dataclass(frozen=True)
class RunDetail:
    """One run in full.

    Attributes:
        run_uid: Its uid.
        trigger: What started it, as a token.
        dry_run: Whether it only previewed.
        started_at: When it started, epoch seconds.
        ended_at: When it ended; ``None`` while it runs.
        outcome: How it ended; ``None`` when the row says nothing known.
        duration_s: How long it lasted; ``None`` while it runs.
        kind: ``pipeline`` or ``maintenance``.
        command: A maintenance run's command; ``None`` for a pipeline run.
        steps: Each step with its counts, times and reason codes.
        error: The error as the run recorded it.
        options_json: What it was asked, as recorded.
        output_tail: The tail of its output.
        subject: For one medium's passage, its title; ``None`` otherwise.
    """

    run_uid: str
    trigger: str
    dry_run: bool
    started_at: float
    ended_at: float | None
    outcome: RunOutcome | None
    duration_s: float | None
    kind: str
    command: str | None
    steps: tuple[PipelineStepRecord, ...]
    error: str | None
    options_json: str | None
    output_tail: str | None
    subject: str | None


def outcome_of(value: str | None) -> RunOutcome | None:
    """A stored outcome as one the reads answer.

    Args:
        value: The column's value.

    Returns:
        The outcome; ``None`` for a value nothing names.
    """
    return RunOutcome(value) if value is not None and value in RunOutcome else None


def failed_step(steps: tuple[PipelineStepRecord, ...]) -> str | None:
    """The first step in error.

    Args:
        steps: A run's steps, in order.

    Returns:
        Its name; ``None`` when none failed.
    """
    return next((step.name for step in steps if step.status == RunOutcome.ERROR), None)


def command_of(row: RunRow) -> str | None:
    """The command a read says of a run: a maintenance run's; a pipeline run names none.

    Args:
        row: The run.

    Returns:
        The command, or ``None``.
    """
    return row.command if row.kind == _MAINTENANCE else None


def _subject(options_json: str | None) -> str | None:
    """The title of one medium's passage, from the options its row was written with.

    Args:
        options_json: The column.

    Returns:
        The title; ``None`` when the options name none.
    """
    try:
        options = json.loads(options_json or "null")
    except ValueError:
        return None
    subject = options.get("subject") if isinstance(options, dict) else None
    return subject if isinstance(subject, str) else None


def _duration(row: RunRow) -> float | None:
    """How long a run lasted.

    Args:
        row: The run.

    Returns:
        Seconds; ``None`` while it runs.
    """
    return None if row.ended_at is None else row.ended_at - row.started_at


def _summary(row: RunRow) -> RunSummary:
    """One row as the list answers it.

    Args:
        row: The run.

    Returns:
        The summary.
    """
    return RunSummary(
        run_uid=row.run_uid,
        trigger=row.trigger,
        dry_run=row.dry_run,
        started_at=row.started_at,
        ended_at=row.ended_at,
        outcome=outcome_of(row.outcome),
        duration_s=_duration(row),
        kind=row.kind,
        command=command_of(row),
        steps=row.steps,
        failed_step=failed_step(row.steps),
        blocked_count=sum((step.counts or {}).get("blocked", 0) for step in row.steps),
        subject=_subject(row.options_json),
    )


class RunHistory:
    """The history of one environment's runs, read-only."""

    def __init__(self, library_db: Path) -> None:
        """Name the index; nothing is opened yet.

        Args:
            library_db: Path of ``library.db``.
        """
        self._index = LibraryIndex(library_db)

    def page(
        self,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        ascending: bool = False,
        kind: RunKindFilter = RunKindFilter.ALL,
    ) -> HistoryPage:
        """Read one page of the history.

        Args:
            limit: The most runs.
            offset: How many to skip.
            ascending: Oldest first instead of newest first.
            kind: Which runs.

        Returns:
            The page and the total of the listed runs; empty and ``degraded`` when the history cannot be read.
        """
        try:
            with self._index.reader() as reader:
                rows, total = reader.history_page(
                    kind=None if kind == RunKindFilter.ALL else str(kind),
                    ascending=ascending,
                    limit=min(max(limit, 0), _SQLITE_MAX),
                    offset=min(max(offset, 0), _SQLITE_MAX),
                    quiet_commands=QUIET_COMMANDS,
                )
        except (IndexUnavailable, sqlite3.Error) as exc:
            log.error("app.history.unreadable", error=type(exc).__name__, reason=str(exc))
            return HistoryPage(runs=(), total=0, degraded=True)
        return HistoryPage(runs=tuple(_summary(row) for row in rows), total=total)

    def run(self, run_uid: str) -> RunDetail | None:
        """Read one run in full.

        Args:
            run_uid: Its uid.

        Returns:
            The run; ``None`` when no run has that uid.

        Raises:
            AppUnavailable: ``library.unavailable`` when the history cannot be read.
        """
        with open_reader(self._index) as reader:
            try:
                row = reader.run(run_uid)
            except sqlite3.Error as exc:
                raise library_unavailable(IndexUnavailable(str(exc))) from exc
        if row is None:
            return None
        return RunDetail(
            run_uid=row.run_uid,
            trigger=row.trigger,
            dry_run=row.dry_run,
            started_at=row.started_at,
            ended_at=row.ended_at,
            outcome=outcome_of(row.outcome),
            duration_s=_duration(row),
            kind=row.kind,
            command=command_of(row),
            steps=row.steps,
            error=row.error,
            options_json=row.options_json,
            output_tail=row.output_tail,
            subject=_subject(row.options_json),
        )

"""The history's read model (K8 DESIGN § 2.3): a page of runs, and one run with its reason codes.

``pipeline_run`` of ``app.db`` is the record (k9 P17a, T-1), read through
:mod:`~personalscraper.app.history.run_reader`; ``library.db`` is read only for the display titles
of the media the runs name.
A page costs one statement, whatever its length. The quiet jobs' successful passes are left out of the
list (O-5), save the latest of each: it is the pass the schedulers name as the job's last, and a list
that did not hold it disagreed with them.

A list that cannot be read answers ``degraded``, never a short list passing for a whole one; one run
that cannot be read is refused, never « not found ».

A run asked and not yet taken by a worker has no row either: one run read by its uid is told ``queued``
(row 536 D18), the list never holds it.

A tunnel request still climbing has no row yet: its running line comes from ``app.db`` and is listed as
the newest (row 414 D22). A tunnel's passage is dated by its filing and lasts its rungs, never the wait
between them on a sibling's medium lock (D21).
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.errors import AppUnavailable, RefusalCode
from personalscraper.app.history.passages import TUNNEL_COMMAND
from personalscraper.app.history.printed_text import text_left
from personalscraper.app.history.run_reader import PipelineStepRecord as PipelineStepRecord
from personalscraper.app.history.run_reader import RunHistoryIndex, RunRow
from personalscraper.app.library.listing import library_unavailable
from personalscraper.app.schedulers.jobs import JOBS
from personalscraper.app.supervisor.job_execution import SCHEDULED_JOBS
from personalscraper.app.tunnels.blocks import lift_step_reason
from personalscraper.core.run_history_port import RunErrorCode as RunErrorCode
from personalscraper.core.run_history_port import RunHistoryUnavailable
from personalscraper.core.terminal_text import strip_ansi
from personalscraper.indexer.library_view import IndexUnavailable, LibraryIndex
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import ReasonParam as ReasonParam
from personalscraper.reports.reasons import StepReason as StepReason
from personalscraper.reports.reasons import StepReasonCode as StepReasonCode

if TYPE_CHECKING:
    from personalscraper.dispatch.filing_progress import FilingProgress

log = get_logger("app.history.reads")

#: The commands whose successful runs the list leaves out, save the latest: those of the quiet jobs.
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
    """How a run ended, or that it has not (the contract's ``RunOutcome``).

    ``incomplete`` is a run that did not fail and did not do all it was asked: it deferred items, could not
    read a disk, or is a batch whose steps counted items in error. ``warned`` is a check that ran to its end
    and found something to look at.
    """

    SUCCESS = "success"
    ERROR = "error"
    KILLED = "killed"
    INCOMPLETE = "incomplete"
    WARNED = "warned"
    RUNNING = "running"
    PAUSED = "paused"
    QUEUED = "queued"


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
        subject: For one medium's passage, its title; for an acquisition pass asked for one follow,
            that follow's title; ``None`` otherwise.
        season: For one medium's passage, the season its release carries; ``None`` otherwise.
        release: For one medium's passage, its release's name; ``None`` otherwise.
        filing: While it runs and files a medium, where the copy stands; ``None`` otherwise.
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
    season: int | None = None
    release: str | None = None
    filing: FilingProgress | None = None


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
        error_code: The code of a failure the engine composed (a timeout), the interface words it;
            ``None`` for an exception, whose text is ``error``.
        error_params: The facts that code's words name; ``None`` without a code.
        options_json: What it was asked, as recorded.
        output_tail: The tail of its output.
        output_removed: Its text was there and left: a successful pass keeps it 90 days.
        subject: For one medium's passage, its title; ``None`` otherwise.
        failed_reason: The step's own reason for the failure, when the step said one (a passage's skipped dispatch);
            ``None`` otherwise.
        journey_id: For one medium's passage, the journey it climbed, the id its card serves; ``None`` otherwise.
        filing: While it runs and files a medium, where the copy stands; ``None`` otherwise.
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
    error_code: RunErrorCode | None
    error_params: Mapping[str, ReasonParam] | None
    options_json: str | None
    output_tail: str | None
    subject: str | None
    failed_reason: StepReason | None = None
    journey_id: str | None = None
    filing: FilingProgress | None = None
    output_removed: bool = False


def error_code_of(value: str | None) -> RunErrorCode | None:
    """A stored error code as one the reads answer.

    Args:
        value: The column's value.

    Returns:
        The code; ``None`` for no value and for one nothing names (a row written by a newer build).
    """
    return RunErrorCode(value) if value is not None and value in RunErrorCode else None


def error_params_of(value: str | None) -> Mapping[str, ReasonParam] | None:
    """A stored error's facts as the reads answer them.

    Args:
        value: The column's JSON text.

    Returns:
        The facts; ``None`` for no value and for a text that is not a JSON object.
    """
    if value is None:
        return None
    try:
        facts = json.loads(value)
    except ValueError:
        return None
    return facts if isinstance(facts, dict) else None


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


def _option(options_json: str | None, key: str, kind: type[str] | type[int]) -> str | int | None:
    """One fact of one medium's passage, from the options its row was written with.

    Args:
        options_json: The column.
        key: The fact: ``subject``, ``season`` or ``release``.
        kind: The type it holds.

    Returns:
        It; ``None`` when the options name none.
    """
    try:
        options = json.loads(options_json or "null")
    except ValueError:
        return None
    value = options.get(key) if isinstance(options, dict) else None
    return value if isinstance(value, kind) and not isinstance(value, bool) else None


def _subject(options_json: str | None) -> str | None:
    """The title of one medium's passage, from the options its row was written with.

    Args:
        options_json: The column.

    Returns:
        The title; ``None`` when the options name none.
    """
    subject = _option(options_json, "subject", str)
    return subject if isinstance(subject, str) else None


def _followed_id(options_json: str | None) -> int | None:
    """The follow an acquisition pass was asked for, from the options its row was written with.

    Args:
        options_json: The column.

    Returns:
        The follow's id; ``None`` for a pass over the whole queue, and for any other run.
    """
    followed = _option(options_json, "followed_id", int)
    return followed if isinstance(followed, int) else None


def _release(options_json: str | None) -> str | None:
    """The release name of one medium's passage.

    Args:
        options_json: The column.

    Returns:
        The name; ``None`` when the options name none.
    """
    release = _option(options_json, "release", str)
    return release if isinstance(release, str) else None


def _season(options_json: str | None) -> int | None:
    """The season one medium's passage carries.

    Args:
        options_json: The column.

    Returns:
        The season; ``None`` when the options name none.
    """
    season = _option(options_json, "season", int)
    return season if isinstance(season, int) else None


def _titled(subject: str | None, titles: Mapping[str, str]) -> str | None:
    """A subject in the title every screen says: a passage records the folder it was filed in.

    Args:
        subject: The subject as the run recorded it.
        titles: The display title of each folder name (:func:`_display_titles`).

    Returns:
        The medium's display title when the subject is the name of its folder, else the subject.
    """
    return titles.get(subject, subject) if subject is not None else None


def _duration(row: RunRow) -> float | None:
    """How long a run lasted: a tunnel's passage, the time spent on its rungs.

    Between two rungs a tunnel waits, on its sibling's medium lock or in the queue: that wait is not
    its work, so a passage whose every step holds its times lasts their sum (row 414 D21). A step read
    as it ended after the passage (row 882) counts up to the passage's recorded end: what happened after
    the run never rewrites it (row 904).

    Args:
        row: The run.

    Returns:
        Seconds; ``None`` while it runs.
    """
    if row.ended_at is None:
        return None
    stays = [(step.started_at, step.ended_at) for step in row.steps]
    if row.command == TUNNEL_COMMAND and stays and all(start is not None and end is not None for start, end in stays):
        return sum(min(end, row.ended_at) - start for start, end in stays if start is not None and end is not None)
    return row.ended_at - row.started_at


def _subject_of(row: RunRow, titles: Mapping[str, str], follows: Mapping[int, str]) -> str | None:
    """What a run was about: the medium of a passage, or the follow an acquisition pass was asked for.

    Args:
        row: The run.
        titles: The display title of each folder name a subject may be (:func:`_display_titles`).
        follows: The title of each follow a run names.

    Returns:
        The title; ``None`` for a run about no one medium.
    """
    subject = _titled(_subject(row.options_json), titles)
    if subject is not None:
        return subject
    followed = _followed_id(row.options_json)
    return None if followed is None else follows.get(followed)


def _summary(
    row: RunRow, titles: Mapping[str, str], follows: Mapping[int, str], filing: FilingProgress | None
) -> RunSummary:
    """One row as the list answers it.

    Args:
        row: The run.
        titles: The display title of each folder name a subject may be (:func:`_display_titles`).
        follows: The title of each follow a run names.
        filing: Where the copy it makes stands; ``None`` when it makes none.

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
        subject=_subject_of(row, titles, follows),
        season=_season(row.options_json),
        release=_release(row.options_json),
        filing=filing,
    )


def _no_follow_titles(ids: frozenset[int]) -> dict[int, str]:
    """No follow's title: the source of a history read with no ``acquire.db``.

    Args:
        ids: The follows asked.

    Returns:
        Nothing.
    """
    return {}


def _nothing_waiting(run_uid: str) -> RunRow | None:
    """No request waiting outside ``library.db``: the source of a history read with no ``app.db``.

    Args:
        run_uid: The uid asked.

    Returns:
        None.
    """
    return None


def _no_journey(row: RunRow) -> str | None:
    """No journey outside ``library.db``: the source of a history read with no ``app.db``.

    Args:
        row: The run.

    Returns:
        None.
    """
    return None


def _no_filing(row: RunRow) -> FilingProgress | None:
    """No copy in progress known: the source of a history read with no ``app.db``.

    Args:
        row: The run.

    Returns:
        None.
    """
    return None


def _no_running() -> tuple[RunRow, ...]:
    """No run climbing outside ``library.db``: the source of a history read with no ``app.db``.

    Returns:
        None.
    """
    return ()


def _as_stored(row: RunRow) -> RunRow:
    """A row as ``pipeline_run`` holds it: the source of a history read with no ``app.db``.

    Args:
        row: The run.

    Returns:
        *row*.
    """
    return row


class RunHistory:
    """The history of one environment's runs, read-only."""

    def __init__(
        self,
        app_db: Path,
        library_db: Path | None = None,
        running: Callable[[], tuple[RunRow, ...]] = _no_running,
        waiting: Callable[[str], RunRow | None] = _nothing_waiting,
        completed: Callable[[RunRow], RunRow] = _as_stored,
        journey: Callable[[RunRow], str | None] = _no_journey,
        follow_titles: Callable[[frozenset[int]], Mapping[int, str]] = _no_follow_titles,
        filing: Callable[[RunRow], FilingProgress | None] = _no_filing,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Name the stores; nothing is opened yet.

        Args:
            app_db: Path of ``app.db``, which holds ``pipeline_run``.
            library_db: Path of ``library.db``, read for the display titles; ``None`` leaves every subject as recorded.
            running: The runs climbing that ``pipeline_run`` holds no row of yet: the tunnel requests.
            waiting: The line of one request that no row names yet (queued, or admitted and not yet recorded),
                by its uid; read for one run only, never listed.
            completed: A row with the steps it recorded unfinished read from how they ended since (row 882):
                the list and one run read through it alike.
            journey: The journey one medium's passage climbed (row 906); read for one run only.
            follow_titles: The title of each follow, by id: an acquisition pass asked for one follow
                records the follow's id, never a title.
            filing: Where the copy a running run makes stands; the list and one run read it alike.
            clock: The epoch clock.
        """
        self._runs = RunHistoryIndex(app_db)
        self._index = None if library_db is None else LibraryIndex(library_db)
        self._running = running
        self._waiting = waiting
        self._completed = completed
        self._journey = journey
        self._follow_titles = follow_titles
        self._filing = filing
        self._clock = clock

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
        limit = min(max(limit, 0), _SQLITE_MAX)
        offset = min(max(offset, 0), _SQLITE_MAX)
        try:
            climbing = self._running() if kind != RunKindFilter.MAINTENANCE else ()
        except Exception:  # ``app.db`` unread: the rows are listed, the page said possibly short
            log.error("app.history.running_unreadable", exc_info=True)
            climbing, degraded = (), True
        else:
            degraded = False
        # The running lines are the newest: they head the list newest first, and end it oldest first.
        running = sorted(climbing, key=lambda row: row.started_at, reverse=not ascending)
        head = [] if ascending else running[offset : offset + limit]
        try:
            with self._runs.reader() as reader:
                rows, total = reader.history_page(
                    kind=None if kind == RunKindFilter.ALL else str(kind),
                    ascending=ascending,
                    limit=limit - len(head),
                    offset=offset - min(offset, len(running)) if not ascending else offset,
                    quiet_commands=QUIET_COMMANDS,
                )
        except (RunHistoryUnavailable, sqlite3.Error) as exc:
            log.error("app.history.unreadable", error=type(exc).__name__, reason=str(exc))
            return HistoryPage(runs=(), total=0, degraded=True)
        tail: list[RunRow] = []
        if ascending:
            start = max(0, offset - total)
            tail = running[start : start + limit - len(rows)]
        listed = (*head, *(self._complete(row) for row in rows), *tail)
        titles = self._display_titles({_subject(row.options_json) for row in listed})
        follows = self._follows_of(listed)
        return HistoryPage(
            runs=tuple(_summary(row, titles, follows, self._filing_of(row)) for row in listed),
            total=total + len(running),
            degraded=degraded,
        )

    def _follows_of(self, rows: tuple[RunRow, ...]) -> Mapping[int, str]:
        """Read the title of the follows the runs name; none when they cannot be read.

        A run is never refused for its subject: an unreadable ``acquire.db`` leaves the pass with none.

        Args:
            rows: The runs read.

        Returns:
            ``{follow id: title}`` for the follows that still exist.
        """
        ids = frozenset(followed for row in rows if (followed := _followed_id(row.options_json)) is not None)
        if not ids:
            return {}
        try:
            return self._follow_titles(ids)
        except Exception:  # ``acquire.db`` unread: the passes are listed without their subject
            log.warning("app.history.follow_titles_unreadable", exc_info=True)
            return {}

    def _complete(self, row: RunRow) -> RunRow:
        """A recorded row with its unfinished steps read from how they ended; as recorded when that cannot be read.

        Args:
            row: The run as ``pipeline_run`` holds it.

        Returns:
            The row to answer.
        """
        try:
            return self._completed(row)
        except Exception:  # ``app.db`` unread: the run is answered as it was recorded, never refused for it
            log.warning("app.history.steps_uncompleted", run_uid=row.run_uid, exc_info=True)
            return row

    def _display_titles(self, subjects: set[str | None]) -> dict[str, str]:
        """Read the display title of the media whose folder a run recorded as its subject.

        The library says a medium by the title its NFO spells whole; a passage's subject is the folder it was
        filed in, which cannot spell a colon, so the history would name the medium otherwise than every
        other screen (row 426). A subject that is no folder of the library stays as recorded, and so does
        every subject when the index cannot be read: the list is never refused for its titles.

        Args:
            subjects: The subjects of the runs read; ``None`` for a run with none.

        Returns:
            ``{folder name: title}`` for the subjects naming the folder of exactly one medium.
        """
        names = {subject for subject in subjects if subject}
        if not names or self._index is None:
            return {}
        try:
            with self._index.reader() as reader:
                return reader.titles_of_folder_names(names)
        except (IndexUnavailable, sqlite3.Error) as exc:
            log.warning("app.history.titles_unreadable", error=type(exc).__name__, reason=str(exc))
            return {}

    def run(self, run_uid: str) -> RunDetail | None:
        """Read one run in full.

        Args:
            run_uid: Its uid.

        Returns:
            The run; ``None`` when no run has that uid.

        Raises:
            AppUnavailable: ``library.unavailable`` when the history cannot be read, ``pipeline_run`` or,
                for a run it holds no row of, the tunnel requests and the queue.
        """
        try:
            with self._runs.reader() as reader:
                row = reader.run(run_uid)
        except RunHistoryUnavailable as exc:
            raise library_unavailable(exc) from exc
        except sqlite3.Error as exc:
            raise library_unavailable(RunHistoryUnavailable(str(exc))) from exc
        if row is not None:
            row = self._complete(row)
        if row is None:
            try:
                climbing = self._running()
            except Exception as exc:  # ``app.db`` unread: the run may be climbing, so never « not found »
                log.error("app.history.running_unreadable", exc_info=True)
                raise AppUnavailable("The run history cannot be read.", code=RefusalCode.LIBRARY_UNAVAILABLE) from exc
            row = next((line for line in climbing if line.run_uid == run_uid), None)
        if row is None:
            try:
                row = self._waiting(run_uid)
            except Exception as exc:  # ``app.db`` unread: the run may be waiting, so never « not found »
                log.error("app.history.waiting_unreadable", exc_info=True)
                raise AppUnavailable("The run history cannot be read.", code=RefusalCode.LIBRARY_UNAVAILABLE) from exc
        if row is None:
            return None
        error_code = error_code_of(row.error_code)
        failed_reason, facts = lift_step_reason(error_params_of(row.error_params) if error_code else None)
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
            error=None if row.error is None else strip_ansi(row.error),
            error_code=error_code,
            error_params=facts,
            options_json=row.options_json,
            output_tail=None if row.output_tail is None else strip_ansi(row.output_tail),
            subject=_subject_of(row, self._display_titles({_subject(row.options_json)}), self._follows_of((row,))),
            failed_reason=failed_reason,
            journey_id=self._journey_of(row),
            filing=self._filing_of(row),
            output_removed=text_left(row.outcome, row.ended_at, row.output_tail, self._clock()),
        )

    def _filing_of(self, row: RunRow) -> FilingProgress | None:
        """The copy a running run makes; ``None`` when it cannot be read, the run never refused for it.

        Args:
            row: The run.

        Returns:
            Where it stands, or ``None``.
        """
        try:
            return self._filing(row)
        except Exception:  # ``app.db`` unread: the run is answered without its copy, never refused for it
            log.warning("app.history.filing_unread", run_uid=row.run_uid, exc_info=True)
            return None

    def _journey_of(self, row: RunRow) -> str | None:
        """The journey a passage climbed; ``None`` when it cannot be read, the run never refused for it.

        Args:
            row: The run.

        Returns:
            The journey's id, or ``None``.
        """
        try:
            return self._journey(row)
        except Exception:  # ``app.db`` unread: the run is answered without its card, never refused for it
            log.warning("app.history.journey_unread", run_uid=row.run_uid, exc_info=True)
            return None

"""The history of the runs, read from ``pipeline_run`` in ``app.db`` (k9 P17a, DESIGN § 2.6).

The runs are written by the engine through the run-history port (``core/run_history_port.py``) and read
here, read-only: :class:`RunHistoryIndex` opens a reader (read-only at the file and at the connection),
and :class:`RunHistoryReader` answers what the history, the system and the maintenance pages ask of the
table — a page of the runs, one run with its output, the failed runs of a window, the runs still open, the
newest settled pipeline run, the last run of a command.

The table lived in ``library.db`` until then, beside the index it is not part of.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Final

from personalscraper.app.history.uncoded import HEALTH_COMMAND, uncoded_failure
from personalscraper.core.run_history_port import RUN_SUCCESS, RunHistoryUnavailable, ended_as
from personalscraper.core.sqlite import connect_read_only
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.acquire.refusals import SearchRefusals

__all__ = [
    "NotTaken",
    "PipelineRunRecord",
    "PipelineStepRecord",
    "RunHistoryIndex",
    "RunHistoryReader",
    "RunRow",
]

_BUSY_TIMEOUT_MS: Final[int] = 5000

#: The figure a command counts its items in error under.
_ERRORS: Final = "errors"


# The columns of a run as a list reads it; its error and its output are read with one run only.
_RUN_COLUMNS: Final[str] = (
    "id, run_uid, trigger, dry_run, started_at, ended_at, outcome, kind, command, options_json, steps_json"
)


@dataclass(frozen=True)
class NotTaken:
    """Why some of what a detection opened was searched and is not taken: one cause, and how many it holds back.

    One of the three says why; all three are empty for a search that found nothing it can explain.

    Attributes:
        count: How many media.
        refusals: What the search refused, summed over them.
        grab_failure: Why their grab took nothing (:func:`~personalscraper.acquire.domain.grab_failure_of`).
        inconclusive: Their search concluded nothing: the trackers did not answer.
    """

    count: int
    refusals: SearchRefusals | None = None
    grab_failure: str | None = None
    inconclusive: bool = False


@dataclass(frozen=True)
class PipelineStepRecord:
    """What one step of a run recorded in ``steps_json``: its outcome, its counts, its times, its reasons.

    Attributes:
        name: The step.
        status: How it ended (``success``, ``error``…), ``None`` when the entry names none; ``incomplete`` for a
            success that counted items in error (:func:`ended_as`).
        success_count: What it did, ``None`` when the entry does not hold it.
        skip_count: What it skipped, likewise.
        error_count: What failed, likewise.
        unmatched_count: What the scraper could not match, likewise.
        counts: Its own tally keyed by what it counted, ``None`` when it holds none.
        started_at: When it started, epoch seconds, ``None`` when not recorded.
        ended_at: When it ended, likewise.
        reasons: Why it did what it did, as codes; ``None`` when the entry stores no code.
        ended_after_run: The step ended after its run was recorded as ended (a passage's Plex check that
            settled later, read from its tunnel); never stored.
        wanted_ids: The wanted rows a detection opened, in the order it did; empty for any other step.
        not_taken: Why media the detection opened were searched and are not taken, read with one run only;
            never stored.
    """

    name: str
    status: str | None = None
    success_count: int | None = None
    skip_count: int | None = None
    error_count: int | None = None
    unmatched_count: int | None = None
    counts: dict[str, int] | None = None
    started_at: float | None = None
    ended_at: float | None = None
    reasons: tuple[StepReason, ...] | None = None
    ended_after_run: bool = False
    wanted_ids: tuple[int, ...] = ()
    not_taken: tuple[NotTaken, ...] = ()


@dataclass(frozen=True)
class RunRow:
    """One ``pipeline_run`` row, whatever its kind and wherever it stands.

    Attributes:
        run_uid: The run's uid.
        trigger: What started it.
        dry_run: Whether it only previewed.
        started_at: When it started, epoch seconds.
        ended_at: When it ended; ``None`` while it runs.
        outcome: How it ended, or ``running``; ``None`` when the row says nothing.
        kind: ``pipeline`` or ``maintenance``.
        command: The command it ran; ``None`` for a pipeline run.
        options_json: What it was asked, as recorded.
        steps: The steps it recorded, in order.
        error: The error as recorded; read with one run only.
        output_tail: The tail of its output; read with one run only.
        error_code: The code of a failure the engine composed, as stored; read with one run only.
        error_params: The facts of that code, a JSON object as stored; read with one run only.
    """

    run_uid: str
    trigger: str
    dry_run: bool
    started_at: float
    ended_at: float | None
    outcome: str | None
    kind: str
    command: str | None
    options_json: str | None
    steps: tuple[PipelineStepRecord, ...]
    error: str | None = None
    output_tail: str | None = None
    error_code: str | None = None
    error_params: str | None = None


@dataclass(frozen=True)
class PipelineRunRecord:
    """One settled pipeline run, as ``pipeline_run`` holds it.

    Attributes:
        run_uid: The run's uid.
        trigger: What started it.
        started_at: When it started, epoch seconds.
        ended_at: When it ended, epoch seconds.
        outcome: How it ended (``success``, ``error``, ``killed``…).
        steps: The steps it recorded, in the order it ran them.
    """

    run_uid: str
    trigger: str
    started_at: float
    ended_at: float
    outcome: str
    steps: tuple[PipelineStepRecord, ...]


def _count(value: object) -> int | None:
    """A count of a ``steps_json`` entry; anything but an integer is no count.

    Args:
        value: The entry's value.

    Returns:
        The integer; ``None`` for a missing or malformed one.
    """
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _moment(value: object) -> float | None:
    """A time of a ``steps_json`` entry; anything but a number is no time.

    Args:
        value: The entry's value.

    Returns:
        The epoch seconds; ``None`` for a missing or malformed one.
    """
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _reasons(value: object) -> tuple[StepReason, ...] | None:
    """The reason codes of a ``steps_json`` entry; a code or a parameter of no known shape is left out.

    Args:
        value: The entry's ``reason_codes``.

    Returns:
        The reasons; ``None`` when the entry stores no list of them.
    """
    if not isinstance(value, list):
        return None
    reasons: list[StepReason] = []
    for stored in value:
        if not isinstance(stored, dict) or not isinstance(stored.get("params"), dict):
            continue
        try:
            reasons.append(StepReason(StepReasonCode(str(stored.get("code"))), stored["params"]))
        except (ValueError, TypeError):
            continue
    return tuple(reasons)


def _step_record(entry: dict[str, object], name: str) -> PipelineStepRecord:
    """One ``steps_json`` entry as a record; a malformed value is read as absent.

    Args:
        entry: The entry.
        name: Its step's name, already read.

    Returns:
        The record.
    """
    status = entry.get("status")
    raw_counts = entry.get("counts")
    opened = entry.get("wanted_ids")
    counts = (
        {key: value for key, value in raw_counts.items() if isinstance(key, str) and _count(value) is not None}
        if isinstance(raw_counts, dict)
        else None
    )
    # A command counts its items in error among its own figures, and has no ``error_count``.
    errors = _count(entry.get("error_count"))
    if errors is None and counts is not None:
        errors = counts.get(_ERRORS)
    return PipelineStepRecord(
        name=name,
        status=ended_as(status if isinstance(status, str) else None, errors),
        success_count=_count(entry.get("success_count")),
        skip_count=_count(entry.get("skip_count")),
        error_count=errors,
        unmatched_count=_count(entry.get("unmatched_count")),
        counts=counts or None,
        started_at=_moment(entry.get("started_at")),
        ended_at=_moment(entry.get("ended_at")),
        reasons=_reasons(entry.get("reason_codes")),
        wanted_ids=tuple(one for one in opened if _count(one) is not None) if isinstance(opened, list) else (),
    )


def _step_records(steps_json: str | None) -> tuple[PipelineStepRecord, ...]:
    """The steps of a ``steps_json`` array; a malformed one records none, an entry with no name is skipped.

    Args:
        steps_json: The column, ``None`` for a run that recorded no step.

    Returns:
        The records, in order.
    """
    if not steps_json:
        return ()
    try:
        steps = json.loads(steps_json)
    except ValueError:
        return ()
    if not isinstance(steps, list):
        return ()
    return tuple(
        _step_record(step, step["name"])
        for step in steps
        if isinstance(step, dict) and isinstance(step.get("name"), str)
    )


def _in_error(steps: tuple[PipelineStepRecord, ...]) -> int:
    """How many items a run's steps counted in error.

    Args:
        steps: Its steps.

    Returns:
        The sum.
    """
    return sum(step.error_count or 0 for step in steps)


def went_whole(outcome: str | None, steps_json: str | None) -> bool:
    """Say whether a run is shown as a success: recorded so, with no item in error in its steps.

    Args:
        outcome: The recorded outcome.
        steps_json: Its recorded steps.

    Returns:
        ``True`` for one that left nothing undone.
    """
    return ended_as(outcome, _in_error(_step_records(steps_json))) == RUN_SUCCESS


def _run_row(row: sqlite3.Row) -> RunRow:
    """A ``pipeline_run`` row selected with ``_RUN_COLUMNS``, with or without its error and output.

    Args:
        row: The row.

    Returns:
        The run.
    """
    columns = row.keys()
    kind = str(row["kind"])
    command = None if row["command"] is None else str(row["command"])
    steps = _step_records(row["steps_json"])
    error = row["error"] if "error" in columns else None
    error_code = row["error_code"] if "error_code" in columns else None
    error_params = row["error_params"] if "error_params" in columns else None
    if error_code is None:
        # A FAILURE RECORDED WITH ITS ENGLISH LINE ALONE (before the codes, or by a command that stores none)
        # answers the code its line names: no screen prints « the job exited 1 » to its reader.
        read = uncoded_failure(error, kind=kind, command=command, anomalies=_anomalies(command, steps))
        if read is not None:
            error_code, error_params = read[0].value, json.dumps(dict(read[1]))
    return RunRow(
        run_uid=str(row["run_uid"]),
        trigger=str(row["trigger"]),
        dry_run=bool(row["dry_run"]),
        started_at=float(row["started_at"]),
        ended_at=_moment(row["ended_at"]),
        outcome=ended_as(None if row["outcome"] is None else str(row["outcome"]), _in_error(steps)),
        kind=kind,
        command=command,
        options_json=None if row["options_json"] is None else str(row["options_json"]),
        steps=steps,
        error=error,
        output_tail=row["output_tail"] if "output_tail" in columns else None,
        error_code=error_code,
        error_params=error_params,
    )


def _anomalies(command: str | None, steps: tuple[PipelineStepRecord, ...]) -> int | None:
    """How many findings a health check counted in its step.

    Args:
        command: The run's command.
        steps: Its recorded steps.

    Returns:
        The count; ``None`` for another command and for a check that recorded none.
    """
    if command != HEALTH_COMMAND:
        return None
    return next((step.counts["anomalies"] for step in steps if step.counts and "anomalies" in step.counts), None)


class RunHistoryReader:
    """One read-only connection to ``app.db``, and the questions the run history asks of ``pipeline_run``.

    A context manager: leaving it closes the connection.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Take an open read-only connection.

        Args:
            conn: The connection, ``sqlite3.Row`` as its row factory.
        """
        self._conn = conn

    def __enter__(self) -> RunHistoryReader:
        """Enter the context; the connection is already open.

        Returns:
            This reader.
        """
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        """Close the connection.

        Args:
            exc_type: The exception's type, if the block raised.
            exc: The exception.
            tb: Its traceback.
        """
        self._conn.close()

    def run_outcome(self, run_uid: str) -> str | None:
        """The outcome of one run's ``pipeline_run`` row.

        Args:
            run_uid: The run's uid.

        Returns:
            Its ``outcome`` (``'running'`` while unfinished); ``None`` when no row has that uid.
        """
        row = self._conn.execute("SELECT outcome FROM pipeline_run WHERE run_uid = ?", (run_uid,)).fetchone()
        return None if row is None else str(row["outcome"])

    def dry_run_succeeded_since(self, command: str, options_json: str, since: float) -> bool:
        """Whether a maintenance dry run of *command* succeeded and ended at *since* or later.

        Args:
            command: The action's id.
            options_json: The canonical options it ran with.
            since: The earliest end that counts (epoch).

        Returns:
            ``True`` when a ``pipeline_run`` row says so.
        """
        row = self._conn.execute(
            "SELECT 1 FROM pipeline_run WHERE kind = 'maintenance' AND command = ? AND options_json = ? "
            "AND dry_run = 1 AND outcome = 'success' AND ended_at >= ? LIMIT 1",
            (command, options_json, since),
        ).fetchone()
        return row is not None

    def last_pipeline_run(self) -> PipelineRunRecord | None:
        """The newest settled pipeline run: its ``kind`` ``pipeline``, its outcome no longer ``running``.

        Returns:
            The run; ``None`` when none has ended yet.
        """
        row = self._conn.execute(
            "SELECT run_uid, trigger, started_at, ended_at, outcome, steps_json FROM pipeline_run "
            "WHERE kind = 'pipeline' AND outcome IS NOT NULL AND outcome != 'running' AND ended_at IS NOT NULL "
            "ORDER BY started_at DESC, id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        steps = _step_records(row["steps_json"])
        return PipelineRunRecord(
            run_uid=str(row["run_uid"]),
            trigger=str(row["trigger"]),
            started_at=float(row["started_at"]),
            ended_at=float(row["ended_at"]),
            outcome=ended_as(str(row["outcome"]), _in_error(steps)) or "",
            steps=steps,
        )

    def history_page(
        self, *, kind: str | None, ascending: bool, limit: int, offset: int, quiet_commands: frozenset[str]
    ) -> tuple[tuple[RunRow, ...], int]:
        """Read one page of the history and how many runs it is a page of, in one statement.

        A successful run of a quiet command is in neither, save the newest run of that command that wrote
        for real: it is the one the schedulers name as the job's last pass (:meth:`last_run_of`), so the
        list holds it. A quiet run that failed, or still runs, is in both.
        A run is placed by its start, a tunnel's passage by its filing.

        Args:
            kind: ``pipeline`` or ``maintenance``; ``None`` keeps both.
            ascending: Oldest first instead of newest first.
            limit: The most rows.
            offset: How many to skip.
            quiet_commands: The commands whose successful runs are left out, save the latest of each.

        Returns:
            The page's runs and the total of the listed ones.
        """
        quiet = sorted(quiet_commands)
        way = "ASC" if ascending else "DESC"
        # EVERY RUN IS DATED BY ITS END, as the list says it: one kind of hour, in order. Two seasons of one show
        # opened together are filed one after the other (row 414 D22).
        at = "COALESCE(ended_at, started_at)"
        marks = ", ".join("?" for _ in quiet)
        # The newest real run of each quiet command, as ``last_run_of`` orders them: one look in the index for each.
        newest = (
            "(SELECT id FROM pipeline_run WHERE command = ? AND dry_run = 0 ORDER BY started_at DESC, id DESC LIMIT 1)"
        )
        latest = ", ".join(newest for _ in quiet)
        # The count joins the page, so a page past the end still answers the total.
        rows = self._conn.execute(
            # THE ROWS ARE CHOSEN FROM THE INDEX ALONE: each holds kilobytes, and a year writes tens of thousands.
            f"WITH listed AS MATERIALIZED (SELECT id AS listed_id, {at} AS listed_at FROM pipeline_run"  # noqa: S608 — fixed column names
            f" WHERE (? IS NULL OR kind = ?)"
            f" AND NOT (outcome IS 'success' AND COALESCE(command, '') IN ({marks}) AND id NOT IN ({latest})))"
            f" SELECT counted.total, {_RUN_COLUMNS} FROM (SELECT COUNT(*) AS total FROM listed) counted"
            f" LEFT JOIN (SELECT * FROM listed ORDER BY listed_at {way}, listed_id {way} LIMIT ? OFFSET ?) page ON 1"
            " LEFT JOIN pipeline_run ON pipeline_run.id = page.listed_id"
            f" ORDER BY page.listed_at {way}, page.listed_id {way}",
            (kind, kind, *quiet, *quiet, limit, offset),
        ).fetchall()
        return tuple(_run_row(row) for row in rows if row["id"] is not None), int(rows[0]["total"])

    def run(self, run_uid: str) -> RunRow | None:
        """One run, with its error and its output.

        Args:
            run_uid: The run's uid.

        Returns:
            It; ``None`` when no row has that uid.
        """
        row = self._conn.execute(
            f"SELECT {_RUN_COLUMNS}, error, output_tail, error_code, error_params FROM pipeline_run WHERE run_uid = ?",  # noqa: S608 — fixed names
            (run_uid,),
        ).fetchone()
        return None if row is None else _run_row(row)

    def runs_since(self, since: float) -> tuple[int, int, RunRow | None]:
        """How many runs started since an instant failed, out of how many, and the latest that did.

        Args:
            since: The instant, epoch seconds.

        Returns:
            ``(failed, ran, latest failed run or None)``.
        """
        ran, failed = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(outcome IS 'error'), 0) FROM pipeline_run WHERE started_at >= ?", (since,)
        ).fetchone()
        row = self._conn.execute(
            f"SELECT {_RUN_COLUMNS}, error, error_code FROM pipeline_run WHERE started_at >= ? AND outcome = 'error'"  # noqa: S608 — fixed column names
            " ORDER BY started_at DESC, id DESC LIMIT 1",
            (since,),
        ).fetchone()
        return int(failed), int(ran), None if row is None else _run_row(row)

    def running_runs(self) -> list[tuple[str, int | None]]:
        """Every run still ``running``, with the process that wrote it.

        Returns:
            ``(run_uid, pid)`` per row, oldest first; ``pid`` is ``None`` when the row names none.
        """
        rows = self._conn.execute(
            "SELECT run_uid, pid FROM pipeline_run WHERE outcome = 'running' ORDER BY started_at, id"
        ).fetchall()
        return [(str(row["run_uid"]), None if row["pid"] is None else int(row["pid"])) for row in rows]

    def last_run_of(self, command: str) -> RunRow | None:
        """The newest run of a command that wrote for real, over the whole of what it works on.

        A dry run is not one, nor is a run whose options name a follow or a scope: it passed over that follow
        alone, or over one account's.

        Args:
            command: The command, exactly as recorded.

        Returns:
            The run; ``None`` when it never ran.
        """
        row = self._conn.execute(
            f"SELECT {_RUN_COLUMNS} FROM pipeline_run WHERE command = ? AND dry_run = 0"  # noqa: S608 — fixed column names
            # ``json_extract`` raises on a malformed text, hence the ``CASE``.
            " AND (CASE WHEN json_valid(options_json) THEN"
            " COALESCE(json_extract(options_json, '$.followed_id'), json_extract(options_json, '$.scope')) END) IS NULL"
            " ORDER BY started_at DESC, id DESC LIMIT 1",
            (command,),
        ).fetchone()
        return None if row is None else _run_row(row)


class RunHistoryIndex:
    """``pipeline_run`` in ``app.db``, opened read-only for each read (a WAL read takes no lock)."""

    def __init__(self, db_path: Path) -> None:
        """Name the store; nothing is opened yet.

        Args:
            db_path: Path of ``app.db`` (``Config.app_db_path``).
        """
        self._db_path = db_path

    def reader(self) -> AbstractContextManager[RunHistoryReader]:
        """Open a reader, at once, to be used as a context manager that closes it.

        Read-only at the file (``mode=ro``: an absent store is an error, never a new empty file) and at
        the connection (``query_only``), retried once ``mode=rw`` on a WAL store no process holds
        (:func:`~personalscraper.core.sqlite.connect_read_only`). The table is read once before the
        reader is handed out, so a file that is no ``app`` store is refused here rather than by the
        first query.

        Returns:
            The reader; its connection can take no writer lock.

        Raises:
            RunHistoryUnavailable: When ``app.db`` is not a path, is absent, cannot be opened, is not a
                database or holds no ``pipeline_run`` table; the ``sqlite3.Error`` is its cause.
        """
        if not isinstance(self._db_path, Path):  # a configuration double: no file is made out of its text
            raise RunHistoryUnavailable("the app store's file is not a path")
        try:
            conn = connect_read_only(self._db_path, isolation_level=None, check_same_thread=False)
        except sqlite3.Error as exc:
            raise RunHistoryUnavailable(str(exc)) from exc
        try:
            conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
            # The table list is read, not the table: a page then costs the one statement it is.
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "pipeline_run" not in tables:
                raise sqlite3.OperationalError("no such table: pipeline_run")
        except sqlite3.Error as exc:
            conn.close()
            raise RunHistoryUnavailable(str(exc)) from exc
        conn.row_factory = sqlite3.Row
        return RunHistoryReader(conn)

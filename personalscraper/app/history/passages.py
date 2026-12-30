"""A tunnel's passage in the history (K8 DESIGN § 2.3, O-4): one line per medium processed.

With the tunnels on no pipeline run is recorded, so each tunnel request that climbed a rung writes one
``pipeline_run`` row once it is settled: its steps from the tunnel's stays, its title, and the rung it
stopped on when it stayed blocked. The row is inserted already ended, never ``running``.

Which stays are a request's is told by a mark its worker leaves before it climbs: how many stays the
tunnel had then. Kept across a pause or an interrupted worker, so the request's one line holds all of
its executions. A request that only went back into a wait (a Plex re-check) added none: it writes a line
only when it ends that wait blocked.

The line is computed once, when the request is seen settled, and kept in its mark until ``app.db``
takes it: what a later request does to the tunnel changes nothing of it. A request given up from outside
the supervisor, or one the supervisor stopped before recording, is computed at a later tick.

A request still climbing has no row: :func:`running_passages` reads it from ``app.db`` as a running line,
on the rung it is on, for the history to list beside the rows (row 414 D22).
"""

from __future__ import annotations

import dataclasses
import json
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final, Literal

from personalscraper.app.history.run_reader import PipelineStepRecord, RunRow
from personalscraper.app.owed.model import DAY_S, HOUR_S, NAMED_BY, TAKEN_EARLY_S, TRAILER_LANE, Cause, medium_keys
from personalscraper.app.supervisor.acquisition_execution import PASS_COMMANDS
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import Lane, MaintenanceJob, RequestState, RunKind, RunRequest, Settlement
from personalscraper.app.tunnels.blocks import (
    DETAIL_ERROR_CODE,
    DETAIL_ERROR_PARAMS,
    DETAIL_STEP_REASON,
    PARAM_STEP_REASON,
    step_reason_kept,
)
from personalscraper.app.tunnels.model import (
    BlockDetails,
    BlockReason,
    Rung,
    RungEntry,
    RungState,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.app.tunnels.remarks import follow_remark_of, remarks_of, trailer_remark_of
from personalscraper.io_utils import atomic_write_json
from personalscraper.logger import get_logger
from personalscraper.owed import OwedKindId
from personalscraper.pipeline_history import PipelineRunWriter
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.app.store.owed_repository import OwedRow
    from personalscraper.app.store.store import AppStore
    from personalscraper.conf.models.config import Config
    from personalscraper.dispatch.filing_progress import FilingProgress

log = get_logger("app.history.passages")

#: What a run says of its missing trailer, by why the last retry gave nothing; a failure for any other.
_SAID: Final[dict[str, str]] = {
    Cause.NONE_FOUND: "none",
    Cause.UNANSWERED: "unanswered",
    Cause.BLOCKED: "disk",
}

#: The ``pipeline_run`` command a passage is recorded under.
TUNNEL_COMMAND: Final = "tunnel"

#: Where the marks of the requests not recorded yet are, under the data directory.
_MARKS_DIR: Final = "passage_marks"

#: The error of a block ``killPipeline`` asked: the rung was stopped, it did not fail.
_KILLED_ERROR: Final = "killed"

#: The kind a passage's row is, as ``insert_settled`` writes it.
_PIPELINE_KIND: Final = "pipeline"

#: The kind every other request's row is, as the workers write it.
_MAINTENANCE_KIND: Final = "maintenance"

#: The status of the rung a running line is on, and the outcome of that line.
_RUNNING: Final = "running"

#: The outcome of a request no worker has taken yet.
_QUEUED: Final = "queued"

#: The status of a trailers step the journey left without its trailer.
_SKIPPED: Final = "skipped"

#: The status of a step whose stay was still open when its passage was recorded.
_UNFINISHED: Final = "unfinished"


def mark_passage_start(data_dir: Path, uid: RunUid, stays: int) -> None:
    """Remember how many stays the tunnel had before *uid* climbed; the first execution's count stands.

    A mark that cannot be written is logged: that request gets no line, and runs all the same.

    Args:
        data_dir: The pipeline data directory.
        uid: The request about to climb.
        stays: How many stays its tunnel holds.
    """
    mark = data_dir / _MARKS_DIR / uid
    try:
        mark.parent.mkdir(parents=True, exist_ok=True)
        with mark.open("x") as handle:
            handle.write(str(stays))
    except FileExistsError:
        return
    except OSError:
        log.warning("app.history.passage_unmarked", uid=uid, exc_info=True)


def record_passage(config: Config, store: AppStore, request: RunRequest) -> None:
    """Write the line of a settled tunnel request, if one is owed.

    Nothing is written while the tunnels are off. Fail-soft: the supervisor's tick goes on whatever
    the line costs, and a line refused stays owed.

    Args:
        config: Loaded configuration.
        store: The environment's ``app.db``.
        request: The settled tunnel request.
    """
    line = _owed_line(config, store, request)
    if line is not None:
        _write(config, request.uid, line)


def record_left_passages(config: Config, store: AppStore) -> None:
    """Record the settled requests whose line is not written yet.

    Every line is computed first, then written until ``app.db`` refuses one: a held database costs
    one wait a tick, not one a line.

    Args:
        config: Loaded configuration.
        store: The environment's ``app.db``.
    """
    marks = config.paths.data_dir / _MARKS_DIR
    if not marks.is_dir():
        return
    owed: list[tuple[RunUid, dict[str, Any]]] = []
    for mark in marks.iterdir():
        request = store.runs.get(RunUid(mark.name))
        if request is not None and request.state is RequestState.SETTLED:
            line = _owed_line(config, store, request)
            if line is not None:
                owed.append((request.uid, line))
    for uid, line in owed:
        if not _write(config, uid, line):
            break


def _owed_line(config: Config, store: AppStore, request: RunRequest) -> dict[str, Any] | None:
    """The line a settled request still owes, as its mark keeps it.

    A mark still holding the worker's count of stays is computed here, and the line replaces the count.
    A mark that owes no line is removed.

    Args:
        config: Loaded configuration.
        store: The environment's ``app.db``.
        request: The settled tunnel request.

    Returns:
        The arguments of ``insert_settled``; ``None`` when no line is owed, or none could be computed.
    """
    mark = config.paths.data_dir / _MARKS_DIR / request.uid
    try:
        if not mark.exists():
            return None
        try:
            held = json.loads(mark.read_text(encoding="utf-8"))
        except ValueError:
            held = None
        if not isinstance(held, int | dict):
            # A torn mark says nothing of what was climbed: removed, so it is logged once.
            mark.unlink()
            log.warning("app.history.passage_mark_torn", uid=request.uid)
            return None
        line = None
        if config.pipeline.tunnels.enabled and config.indexer.db_path is not None:
            line = held if isinstance(held, dict) else _line(config, store, request, held)
        if line is None:
            mark.unlink()
        elif line is not held:
            atomic_write_json(mark, line, indent=None)
        return line
    except Exception:  # the history is a record of the run, never a condition of it
        log.warning("app.history.passage_failed", uid=request.uid, exc_info=True)
        return None


def _write(config: Config, uid: RunUid, line: dict[str, Any]) -> bool:
    """Insert a kept line, its mark removed with it.

    Args:
        config: Loaded configuration, naming ``app.db``.
        uid: The request's uid, the row's.
        line: The arguments of ``insert_settled``.

    Returns:
        ``False`` when ``app.db`` refused the line, which stays owed.
    """
    try:
        if not PipelineRunWriter(config.app_db_path).insert_settled(uid, **line):
            return False
        (config.paths.data_dir / _MARKS_DIR / uid).unlink()
    except Exception:  # the history is a record of the run, never a condition of it
        log.warning("app.history.passage_failed", uid=uid, exc_info=True)
    return True


def _line(config: Config, store: AppStore, request: RunRequest, before: int) -> dict[str, Any] | None:
    """The row of the stays *request* climbed, read from its tunnel as it stands.

    Args:
        config: Loaded configuration.
        store: The environment's ``app.db``.
        request: The settled request.
        before: How many stays the tunnel had before it climbed.

    Returns:
        The arguments of ``insert_settled``; ``None`` when the request owes no line.
    """
    tunnel = store.tunnels.get(TunnelId(request.tunnel_job.tunnel_id))
    if tunnel is None or request.settled_at is None:
        return None
    stays = _stays_of(tunnel, before, request.admitted_at)
    if not stays:
        return None
    # A rung entered twice (an interrupted worker) is one step: from its first entry to its last exit.
    by_rung: dict[str, list[RungEntry]] = {}
    for stay in stays:
        by_rung.setdefault(stay.rung.value, []).append(stay)
    steps: list[dict[str, object]] = []
    error: str | None = None
    code: str | None = None
    params: dict[str, Any] = {}
    for name, entries in by_rung.items():
        last = entries[-1]
        step: dict[str, object] = {
            "name": name,
            "started_at": entries[0].entered_at,
            "ended_at": request.settled_at if last.left_at is None else last.left_at,
            # An empty list says none, not that they were lost.
            "reason_codes": [dataclasses.asdict(one) for one in _said_by(config.paths.data_dir, tunnel.id, last)],
        }
        if last.state is RungState.DONE:
            step.update(status="success", success_count=1)
        elif last.state is RungState.BLOCKED:
            reason, details = _block_of(tunnel, last)
            failed = reason is BlockReason.STEP_ERROR and details.get("error") != _KILLED_ERROR
            if failed:
                error = str(details.get("error"))
                # Set when the engine composed the message: the row records the code its words are keyed by.
                code = str(details[DETAIL_ERROR_CODE]) if DETAIL_ERROR_CODE in details else None
                params = json.loads(str(details.get(DETAIL_ERROR_PARAMS) or "{}")) if code else {}
                # The step's own reason, when it said why: the same JSON text the block keeps, under the one reserved
                # key, which the reads lift into the run's typed ``failed_reason``.
                if code and step_reason_kept(details) is not None:
                    params[PARAM_STEP_REASON] = str(details[DETAIL_STEP_REASON])
            step.update(status="error" if failed else "blocked", counts={"blocked": 1})
        elif last.rung is Rung.TRAILERS and last.left_at is not None:
            # Left without the trailer, the journey climbing on: nothing was done, and nothing failed.
            step.update(
                status=_SKIPPED,
                skip_count=1,
                reason_codes=[dataclasses.asdict(one) for one in trailer_remark_of(config.paths.data_dir, tunnel.id)],
            )
        else:
            step.update(status=_UNFINISHED)
        steps.append(step)
    return {
        "trigger": request.trigger.value,
        "started_at": float(stays[0].entered_at),
        "ended_at": max(float(request.settled_at if stay.left_at is None else stay.left_at) for stay in stays),
        # Closed on its way (its release gone, or supplanted), its medium never filed: never a success.
        "outcome": "killed" if tunnel.state is TunnelState.CLOSED else _outcome(request.settlement, steps),
        "steps": steps,
        "command": TUNNEL_COMMAND,
        "options_json": _options(config, tunnel),
        "error": error,
        "error_code": code,
        "error_params": params,
    }


def _said_by(data_dir: Path, tunnel_id: TunnelId, stay: RungEntry) -> tuple[StepReason, ...]:
    """What a stay that passed left to say: a scrape its remarks, a Plex check the follow it ended.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.
        stay: The stay.

    Returns:
        The reasons; none for any other stay.
    """
    if stay.state is not RungState.DONE:
        return ()
    if stay.rung is Rung.SCRAPE:
        return remarks_of(data_dir, tunnel_id)
    return follow_remark_of(data_dir, tunnel_id) if stay.rung is Rung.PLEX else ()


def running_passages(config: Config, store: AppStore) -> tuple[RunRow, ...]:
    """The tunnel requests climbing now, each as a running line on the rung its tunnel is on.

    Nothing of them is in ``pipeline_run`` until they settle: the history lists these beside its rows,
    so a tunnel running is never a pipeline said busy with nothing named (row 414 D22).

    Args:
        config: Loaded configuration (``acquire.db`` titles a follow's medium).
        store: The environment's ``app.db``.

    Returns:
        One line per running tunnel request, its uid the request's, started when it was last admitted.
    """
    lines: list[RunRow] = []
    for request in store.runs.running(Lane.TUNNEL):
        if request.kind is not RunKind.TUNNEL:
            continue
        tunnel = store.tunnels.get(TunnelId(request.tunnel_job.tunnel_id))
        if tunnel is None:
            continue
        stay = tunnel.rungs[-1] if tunnel.rungs and tunnel.rungs[-1].left_at is None else None
        steps = () if stay is None else (PipelineStepRecord(stay.rung.value, _RUNNING, started_at=stay.entered_at),)
        lines.append(
            RunRow(
                run_uid=request.uid,
                trigger=request.trigger.value,
                dry_run=False,
                started_at=request.admitted_at or request.asked_at,
                ended_at=None,
                outcome=_RUNNING,
                kind=_PIPELINE_KIND,
                command=TUNNEL_COMMAND,
                options_json=_options(config, tunnel),
                steps=steps,
            )
        )
    return tuple(lines)


def completed_steps(
    store: AppStore,
    row: RunRow,
    *,
    now: float | None = None,
    data_dir: Path | None = None,
    next_pass: Callable[[float], float | None] | None = None,
) -> RunRow:
    """A passage's row with each step it recorded unfinished read from the stay that step was (row 882).

    So is a trailers step recorded without its trailer: it says why and when it is asked for again, and nothing any
    more once it came (:func:`_trailer_since`).

    A passage is recorded when its request settles, which may be while the Plex check still waits: that
    step is stored ``unfinished``, and the re-check that ends the wait writes no line. The stay is found in
    the tunnel by its rung and its entry instant, the one the line was computed from; ended since, the step
    reads as it ended, when it ended, and ``ended_after_run`` when that was after the passage. A step whose
    stay is not found exactly once, is still open, or was left without an end stays as stored: never a guess.

    Args:
        store: The environment's ``app.db``.
        row: A run as ``pipeline_run`` holds it.
        now: The present, epoch seconds; ``None`` reads the clock.
        data_dir: Where a journey keeps the follow its Plex check ended, which that step then says; ``None`` says none.
        next_pass: The first retry pass at or after an instant (:meth:`ScheduledPasses.first_from
            <personalscraper.app.acquisition.search_schedule.ScheduledPasses.first_from>`), ``None`` where none is
            scheduled; without it, a pass is taken to run at any time.

    Returns:
        The row, its unfinished steps completed where the tunnel tells how they ended.
    """
    if row.command != TUNNEL_COMMAND or not any(
        step.status == _UNFINISHED or _no_trailer(step) or _held_at_plex(step) for step in row.steps
    ):
        return row
    request = store.runs.get(RunUid(row.run_uid))
    tunnel = (
        store.tunnels.get(TunnelId(request.tunnel_job.tunnel_id))
        if request is not None and request.kind is RunKind.TUNNEL
        else None
    )
    if tunnel is None:
        return row
    read_at = time.time() if now is None else now
    steps = tuple(
        _trailer_since(store, tunnel, step, read_at, next_pass)
        if _no_trailer(step)
        else _completed(tunnel, step, row.ended_at)
        for step in row.steps
    )
    if data_dir is not None and (ended := follow_remark_of(data_dir, tunnel.id)):
        # The check passed after the passage was recorded, by itself or confirmed by hand: the follow ended then.
        steps = tuple(
            dataclasses.replace(step, reasons=(*(step.reasons or ()), *ended))
            if step.name == Rung.PLEX.value and not any(one in (step.reasons or ()) for one in ended)
            else step
            for step in steps
        )
    return dataclasses.replace(row, steps=steps)


def _held_at_plex(step: PipelineStepRecord) -> bool:
    """Whether a step is a Plex check recorded blocked: confirmed since, it may have ended a follow.

    Args:
        step: The recorded step.

    Returns:
        Whether it is.
    """
    return step.name == Rung.PLEX.value and step.status == "blocked"


def _no_trailer(step: PipelineStepRecord) -> bool:
    """Whether a step is a trailers step recorded without its trailer.

    Args:
        step: The recorded step.

    Returns:
        Whether it is.
    """
    return step.name == Rung.TRAILERS.value and step.status == _SKIPPED


def _tried_at(due: float, opens: float, now: float, next_pass: Callable[[float], float | None] | None) -> int:
    """When what falls due is really asked for: by the pass nearest to it, once its source is open.

    Args:
        due: When it falls due.
        opens: When its source answers again.
        now: The present: a time gone by is the next pass's.
        next_pass: The first retry pass at or after an instant.

    Returns:
        That pass's time. Where none is scheduled, the due time, or the hour that follows once it is gone by.
    """
    fires = next_pass(max(due - TAKEN_EARLY_S, opens, now)) if next_pass is not None else None
    if fires is not None:
        return int(fires)
    return int(due + max(0, (now - due) // HOUR_S + 1) * HOUR_S)


def _trailer_since(
    store: AppStore,
    tunnel: Tunnel,
    step: PipelineStepRecord,
    now: float,
    next_pass: Callable[[float], float | None] | None,
) -> PipelineStepRecord:
    """A trailers step recorded without its trailer, as it stands now.

    Args:
        store: The environment's ``app.db``.
        tunnel: The passage's tunnel.
        step: The recorded step.
        now: The present.
        next_pass: The first retry pass at or after an instant.

    Returns:
        The step done, with no reason, once the medium holds its trailer (:func:`say_trailers_came
        <personalscraper.app.owed.trailer.say_trailers_came>`); else why it does not, and when it is asked for again.
        One recorded for another reason (a state no one could read) keeps it.
    """
    if not tunnel.without_trailer:
        return dataclasses.replace(step, status="success", success_count=1, skip_count=0, reasons=())
    said = next(iter(step.reasons or ()), None)
    if said is not None and said.code is not StepReasonCode.TRAILERS_MISSING:
        return step
    params: dict[str, ReasonParam] = dict(said.params) if said is not None else {}
    if "name" not in params:
        params["name"] = PurePosixPath(tunnel.filed_path or tunnel.staging_path or tunnel.release_name or "").name
    lane = store.owed.lanes().get(TRAILER_LANE)
    opens = lane.closed_until if lane is not None else 0.0
    row, unowed = _owed_trailer(store, tunnel)
    if row is None or row.cause is None:
        next_try = max((step.ended_at or 0.0) + HOUR_S, opens, float(str(params.get("at", 0))))
        params["at"] = int(next_try)
        if unowed and now > next_try + DAY_S:
            # The library is looked at every day: a medium still not owed is gone from it, or asks for no trailer.
            params.pop("at")
            params["ended"] = 1
    elif row.next_try is None:
        params.pop("at", None)
        params["ended"] = 1
    else:
        params["at"] = int(max(row.next_try, opens))
    if "at" in params:
        params["at"] = _tried_at(float(str(params["at"])), opens, now, next_pass)
    if row is not None and row.cause is not None:
        params["cause"] = _SAID.get(row.cause, "failed")
    if lane is not None and "ended" not in params and params.get("cause") != "none":
        params["cause"] = "refused"
    return dataclasses.replace(step, reasons=(StepReason(StepReasonCode.TRAILERS_MISSING, params),))


def _owed_trailer(store: AppStore, tunnel: Tunnel) -> tuple[OwedRow | None, bool]:
    """The trailer a journey's medium is owed.

    A film and a show may bear one number: the kind the journey says tells them apart. Where it says none and both
    are owed, which of the two is not known, and neither is told.

    Args:
        store: The environment's ``app.db``.
        tunnel: The journey.

    Returns:
        Its row, ``None`` when it cannot be told; and whether nothing is owed for sure: no row bears the id, and that id
        is the one its medium would be owed under.
    """
    key = tunnel.media_key
    if key is None:
        return None, False
    kinds: tuple[Literal["movie", "show"], ...] = ("movie", "show")
    if tunnel.kind is TunnelKind.MOVIE:
        kinds = ("movie",)
    elif tunnel.kind is not None or tunnel.season is not None or tunnel.carried:
        kinds = ("show",)
    provider, _, number = key.partition(":")
    names = {name for one in kinds for name in medium_keys(one, {provider: number})}
    rows = [row for row in store.owed.rows(names) if row.kind == OwedKindId.TRAILER]
    return (rows[0] if len(rows) == 1 else None), not rows and any(provider == NAMED_BY[one][0] for one in kinds)


def passage_journey(store: AppStore, row: RunRow) -> str | None:
    """The journey one medium's passage climbed: the id its card serves in ``journeyId`` (row 906).

    Args:
        store: The environment's ``app.db``.
        row: A run, recorded or climbing.

    Returns:
        The tunnel's id; ``None`` for a run that is no passage, and for a passage whose request is gone.
    """
    if row.command != TUNNEL_COMMAND:
        return None
    request = store.runs.get(RunUid(row.run_uid))
    if request is None or request.kind is not RunKind.TUNNEL:
        return None
    return str(request.tunnel_job.tunnel_id)


def filing_of_run(store: AppStore, row: RunRow) -> FilingProgress | None:
    """Where the copy a running run makes stands: a passage's own, or the medium a pipeline run is filing.

    Args:
        store: The environment's ``app.db``.
        row: A run, recorded or climbing.

    Returns:
        It; ``None`` for a run that ended, one of another kind, and one that copies nothing now.
    """
    if row.ended_at is not None or row.outcome != _RUNNING or row.kind != _PIPELINE_KIND:
        return None
    if row.command is None:
        return store.filings.of_run(row.started_at)
    journey = passage_journey(store, row)
    return None if journey is None else store.filings.of_tunnels().get(journey)


def _completed(tunnel: Tunnel, step: PipelineStepRecord, run_ended_at: float | None) -> PipelineStepRecord:
    """One step as its stay ended, when it was recorded unfinished and its stay has ended since.

    Args:
        tunnel: The passage's tunnel.
        step: The recorded step.
        run_ended_at: When the passage was recorded as ended.

    Returns:
        The step completed; *step* itself when it is no unfinished step whose one stay ended.
    """
    if step.status != _UNFINISHED or step.started_at is None:
        return step
    stays = [stay for stay in tunnel.rungs if stay.rung.value == step.name and stay.entered_at == step.started_at]
    if len(stays) != 1:
        return step
    stay = stays[0]
    if stay.left_at is None or stay.state is RungState.RUNNING:
        return step
    after = run_ended_at is not None and stay.left_at > run_ended_at
    ended = dataclasses.replace(step, ended_at=float(stay.left_at), ended_after_run=after)
    if stay.state is RungState.DONE:
        return dataclasses.replace(ended, status="success", success_count=1)
    reason, details = _block_of(tunnel, stay)
    failed = reason is BlockReason.STEP_ERROR and details.get("error") != _KILLED_ERROR
    return dataclasses.replace(ended, status="error" if failed else "blocked", counts={"blocked": 1})


def waiting_request(store: AppStore, run_uid: str) -> RunRow | None:
    """A request the supervisor holds that no ``pipeline_run`` row names yet, as the line of the run it will be.

    An ask is answered with the uid of its request, and the run's row is written once a worker takes it
    (row 536 D18): a screen reading that uid in between is told the run waits, never that it does not exist.

    Args:
        store: The environment's ``app.db``.
        run_uid: The uid the ask answered.

    Returns:
        A ``queued`` line for a request still waiting, a ``running`` one for a request admitted whose worker has
        not written its row; ``None`` for no request, for one that settled without ever running, and for an act asked
        by hand, which is no run and is read among the acts.
    """
    request = store.runs.get(RunUid(run_uid))
    if request is None or request.kind is RunKind.ACT or request.state is RequestState.SETTLED:
        return None
    queued = request.state is RequestState.QUEUED
    command: str | None = None
    dry_run = False
    if request.kind is RunKind.ACQUISITION:
        command = PASS_COMMANDS[request.job.kind]
    elif request.kind in (RunKind.MAINTENANCE, RunKind.JOB):
        asked = request.asked_job
        if isinstance(asked, MaintenanceJob):
            command, dry_run = asked.action, asked.dry_run
    return RunRow(
        run_uid=request.uid,
        trigger=request.trigger.value,
        dry_run=dry_run,
        started_at=request.asked_at if queued else request.admitted_at or request.asked_at,
        ended_at=None,
        outcome=_QUEUED if queued else _RUNNING,
        kind=_PIPELINE_KIND if request.kind is RunKind.PIPELINE else _MAINTENANCE_KIND,
        command=command,
        options_json=None,
        steps=(),
    )


def _options(config: Config, tunnel: Tunnel) -> str:
    """The options a passage's line is written with: what tells it from a sibling of the same medium.

    Args:
        config: Loaded configuration.
        tunnel: The tunnel.

    Returns:
        Its title, the season it carries and its release's name, as JSON.
    """
    options = {"subject": _title(config, tunnel), "season": tunnel.season, "release": _release(config, tunnel)}
    return json.dumps(options, ensure_ascii=False)


def _stays_of(tunnel: Tunnel, before: int, admitted_at: float | None) -> list[RungEntry]:
    """The stays a request's line holds: those it added, else the wait it ended blocked.

    Args:
        tunnel: The tunnel.
        before: How many stays it had before the request climbed.
        admitted_at: When the request was last admitted; ``None`` for one given up while queued.

    Returns:
        The stays; none when the request owes no line.
    """
    added = tunnel.rungs[before:]
    if added or before == 0 or admitted_at is None:
        return added
    # A Plex re-check goes back into the open stay, and a block, a kill or a failure ends it in place.
    wait = tunnel.rungs[before - 1]
    if wait.state is RungState.BLOCKED and wait.left_at is not None and wait.left_at >= int(admitted_at):
        return [wait]
    return []


def _block_of(tunnel: Tunnel, stay: RungEntry) -> tuple[BlockReason | None, BlockDetails]:
    """The block a blocked stay ended on, standing or lifted since.

    Args:
        tunnel: The tunnel.
        stay: The blocked stay.

    Returns:
        Its reason and what it named; ``(None, {})`` when the tunnel keeps no trace of it.
    """
    if tunnel.block_reason is not None and tunnel.blocked_since == stay.left_at:
        return tunnel.block_reason, tunnel.block_details
    for lifted in reversed(tunnel.blocks):
        if lifted.rung is stay.rung and lifted.blocked_at == stay.left_at:
            return lifted.reason, lifted.details
    return None, {}


def _outcome(settlement: Settlement | None, steps: list[dict[str, object]]) -> str:
    """How the passage ended: as a run does, a block that is no failure leaving it a success.

    Args:
        settlement: How the request ended.
        steps: Its steps.

    Returns:
        ``killed``, ``error`` or ``success``.
    """
    if settlement is Settlement.KILLED:
        return "killed"
    if settlement is Settlement.ERROR or any(step["status"] == "error" for step in steps):
        return "error"
    return "success" if settlement is Settlement.SUCCESS else "killed"


def _release(config: Config, tunnel: Tunnel) -> str | None:
    """The release's name, as its card says it: the one its request took, else the torrent's own.

    Args:
        config: Loaded configuration (``acquire.db`` holds the grabs).
        tunnel: The tunnel.

    Returns:
        The name, if any.
    """
    if tunnel.wanted_id is None or tunnel.info_hash is None:
        return tunnel.release_name
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the acquisition tree loads here

    try:
        with closing(build_acquire_store(config.acquire)) as acquire:
            grab = acquire.provenance.by_hash(tunnel.info_hash)
    except Exception:  # the line is written all the same, with the name the torrent gives itself
        log.warning("app.history.passage_release_unread", tunnel_id=tunnel.id, exc_info=True)
        return tunnel.release_name
    return (None if grab is None else grab.release_name) or tunnel.release_name


def _title(config: Config, tunnel: Tunnel) -> str:
    """The medium's title: every screen's for a follow, else its folder's once identified, else its release's name.

    Args:
        config: Loaded configuration (``acquire.db`` holds the follows).
        tunnel: The tunnel.

    Returns:
        The title; the tunnel's id when nothing names the medium.
    """
    followed = tunnel.followed_id
    if followed is not None:
        from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the acquisition tree loads here
        from personalscraper.app.library.one_title import titles_of  # noqa: PLC0415 — idem

        try:
            with closing(build_acquire_store(config.acquire)) as acquire:
                follow = acquire.follow.get(followed)
        except Exception:  # the line is written all the same, titled by what the tunnel holds
            log.warning("app.history.passage_title_unread", tunnel_id=tunnel.id, exc_info=True)
        else:
            if follow is not None:
                return titles_of(config).of_follow(follow)
    path = tunnel.filed_path or tunnel.staging_path
    folder = PurePosixPath(path).name if path else None
    identified = folder if tunnel.media_key is not None else None
    return identified or tunnel.release_name or folder or tunnel.id

"""``personalscraper run`` and the acquisition commands under a live supervisor lease: ask, then follow.

While a supervisor's lease is live nothing but its worker starts a run, so the command asks the
run through the in-process :class:`~personalscraper.app.supervisor.service.RunService` and follows
the request the service answered (a uid-less ask may have joined another request, so the follower
never trusts the uid it brought). It polls the request and the run's ``pipeline_run`` row, prints
each step as it closes and exits with the run's code; when the lease lapses before the request
settles, it stops following and exits non-zero. With no live lease the command's direct path runs
instead: deciding reads the lease alone, read-only, and an unreadable store is « no live lease ».
An acquisition pass (``follow detect``, ``search``, ``grab``) is asked and followed the same way
(:func:`enqueue_and_follow_acquisition`); its row closes one entry per pass. So is the check of one
torrent (``cross-seed --hash``, :func:`enqueue_and_follow_cross_seed`), which writes no row: its end is
what is printed, and a request waiting for tomorrow's searches is not followed.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import typer
from rich.console import Console

from personalscraper.app.composition import build_app_services
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.lease_repository import LeaseRepository
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    CrossSeedJob,
    Lane,
    Lease,
    RequestState,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
    WaitReason,
)
from personalscraper.app.supervisor.sweeps import read_sweep
from personalscraper.app.tunnels.model import TunnelId
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import RunHistoryUnavailable, ended_as
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.core.sqlite._read_only import connect_read_only
from personalscraper.i18n import t, t_code
from personalscraper.logger import get_logger
from personalscraper.pipeline_history import PipelineRunWriter

if TYPE_CHECKING:
    from personalscraper.app.services import AppServices
    from personalscraper.app.supervisor.service import RunAsked
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

log = get_logger("commands.run_follow")

#: Seconds between two reads of the request and of the run's row.
POLL_INTERVAL_S: Final = 2.0

#: The environment variable a spawning caller (v0's web, the resolve continuation) promises its uid in.
RUN_UID_ENV: Final = "PERSONALSCRAPER_RUN_UID"

#: The exit code of a run the trailers step aborted (``execute_run``'s own).
TRAILER_ABORT_CODE: Final = 2

#: The exit code when the supervisor's lease lapses before the followed request settles.
LEASE_LOST_CODE: Final = 1

#: How long the lease read waits on a write lock, in milliseconds: longer than the supervisor's
#: write cadence, so a busy store is waited for rather than reported unreadable.
LEASE_READ_BUSY_TIMEOUT_MS: Final = 10_000


class SupervisorStateUnreadable(Exception):
    """``app.db`` exists but its lease cannot be read (locked, corrupt): no path may be chosen."""


_EXIT_CODES: Final[dict[Settlement, int]] = {
    Settlement.SUCCESS: 0,
    Settlement.ERROR: 1,
    Settlement.KILLED: 130,
    Settlement.INTERRUPTED: 1,
    Settlement.ABANDONED: 1,
}


def _trigger_of(reason: str) -> RunTrigger:
    """Map a ``--trigger-reason`` to the request's trigger.

    Args:
        reason: The validated option value; empty for a plain CLI run.

    Returns:
        ``RunTrigger.CLI`` for an empty reason, else the trigger of the same code.
    """
    return RunTrigger(reason) if reason else RunTrigger.CLI


def read_lease(config: Config) -> Lease | None:
    """The lease stored now, live or not, read on its own and read-only.

    The question decides between the queue and the direct path, so it builds nothing and writes
    nothing: ``app.db`` is never created nor migrated, and a corrupt one is left in place. With no
    file, or no ``run_lease`` table, there never was a supervisor. Any other failure fails closed:
    the lease alone authorises a run, so a store that cannot be read answers neither way.

    Args:
        config: The loaded configuration.

    Returns:
        The stored lease, whoever holds it; ``None`` when there is none.

    Raises:
        SupervisorStateUnreadable: ``app.db`` exists but its lease cannot be read.
    """
    app_db = store_path(config.paths.data_dir, StoreName.APP)
    # The path guard ``cli_run_row`` has: a mocked config would stringify to a '<MagicMock …>' path and
    # leak a junk file, and no supervisor runs behind one.
    if not isinstance(app_db, Path) or not app_db.exists():
        return None
    try:
        with closing(connect_read_only(app_db)) as conn:
            try:
                apply_pragmas(conn)
            except sqlite3.Error:
                pass  # Read-only connection — pragmas that require writes are harmless to skip.
            conn.execute(f"PRAGMA busy_timeout={LEASE_READ_BUSY_TIMEOUT_MS}")
            table = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'run_lease'").fetchone()
            return LeaseRepository(conn).read() if table is not None else None
    except sqlite3.Error as exc:
        log.warning("run_follow.lease_unreadable", db_path=str(app_db), exc_info=True)
        raise SupervisorStateUnreadable(str(app_db)) from exc


def lease_live(config: Config) -> bool:
    """Whether a supervisor's lease is live, read on its own and read-only (:func:`read_lease`).

    A hand command that holds the lease for its life is not a supervisor: nothing behind it starts a
    queued request, so the commands that ask and follow take their direct path beside it.

    Args:
        config: The loaded configuration.

    Returns:
        ``True`` when the stored lease is a supervisor's and has not expired.

    Raises:
        SupervisorStateUnreadable: ``app.db`` exists but its lease cannot be read.
    """
    lease = read_lease(config)
    return lease is not None and lease.supervised(time.time())


def open_services(config: Config, settings: Settings) -> AppServices:
    """Build the application services the enqueue and the follower use.

    Args:
        config: The loaded configuration.
        settings: The loaded settings.

    Returns:
        The services, which the caller closes.
    """
    return build_app_services(config, settings, event_bus=EventBus())


def enqueue_and_follow(
    services: AppServices,
    config: Config,
    console: Console,
    *,
    options: RunOptions,
    trigger_reason: str,
    detach: bool,
) -> int:
    """Ask the run, then follow it to its end.

    Args:
        services: The application services, with a live lease.
        config: The loaded configuration (the run's row lives in ``app_db_path``).
        console: Where the follower prints.
        options: What the run is asked to do.
        trigger_reason: The validated ``--trigger-reason``; empty for a plain CLI run.
        detach: Return once asked instead of following.

    Returns:
        The exit code: the run's, or ``0`` once detached.

    Raises:
        typer.Exit: Code 1 when the instance refuses the ask.
    """
    promised = os.environ.get(RUN_UID_ENV) or None
    actor = services.credentials.system_actor()
    uid = _ask(
        console,
        lambda: services.runs.ask_run(
            actor,
            trigger=_trigger_of(trigger_reason),
            options=options,
            uid=RunUid(promised) if promised else None,
        ),
        waiting=lambda: len(services.runs.queue_view().queued),
    )
    if detach:
        console.print(t("cli_core.run.detached", uid=uid), highlight=False)
        return 0
    console.print(t("cli_core.run.following", uid=uid), highlight=False)
    try:
        return _follow(services, config, console, uid, options)
    except KeyboardInterrupt:
        console.print(t("cli_core.run.detached", uid=uid), highlight=False)
        return 0


def enqueue_and_follow_acquisition(
    services: AppServices, config: Config, console: Console, jobs: Sequence[AcquisitionJob]
) -> tuple[int, tuple[RunUid, ...]]:
    """Ask one acquisition request per job, then follow each to its end, in the order asked.

    Every job is asked before any is followed. No uid is brought: a spawner's promised uid may cover
    several passes (v0's runner runs three under one), which one request each would then answer with the
    first's settlement. Ctrl-C leaves every request still followed to the supervisor.

    Args:
        services: The application services, with a live lease.
        config: The loaded configuration (the rows live in ``app_db_path``).
        console: Where it prints.
        jobs: What is asked.

    Returns:
        The first non-zero exit code among the followed requests (``0`` when none, also once
        detached), and the uids of the requests answering the asks.

    Raises:
        typer.Exit: Code 1 when the instance refuses an ask.
    """
    actor = services.credentials.system_actor()
    uids = tuple(
        _ask(
            console,
            partial(services.runs.ask_acquisition, actor, job, trigger=RunTrigger.CLI),
            waiting=lambda: len(services.runs.queue_view().acquisition_queued),
        )
        for job in jobs
    )
    code = 0
    settled = 0
    try:
        for uid in uids:
            console.print(t("cli_core.run.following", uid=uid), highlight=False)
            followed = _follow(services, config, console, uid, None)
            code = code or followed
            settled += 1
    except KeyboardInterrupt:
        for uid in uids[settled:]:
            console.print(t("cli_core.run.detached", uid=uid), highlight=False)
    return code, uids


def enqueue_and_follow_cross_seed(services: AppServices, config: Config, console: Console, info_hash: str) -> int:
    """Ask the cross-seed check of one torrent, then follow it to its end.

    Not by hand: the re-search window applies, as to the check run in place.

    Args:
        services: The application services, with a live lease.
        config: The loaded configuration.
        console: Where it prints.
        info_hash: The torrent.

    Returns:
        The request's exit code; ``0`` once detached, or when it waits for tomorrow's searches.

    Raises:
        typer.Exit: Code 1 when the instance refuses the ask.
    """
    actor = services.credentials.system_actor()
    job = CrossSeedJob(info_hash, tracker=None, by_hand=False)
    uid = _ask(
        console,
        partial(services.runs.ask_cross_seed, actor, job, trigger=RunTrigger.CLI),
        waiting=lambda: len(services.app_store.runs.queued(Lane.CROSS_SEED)),
    )
    console.print(t("cli_core.run.following", uid=uid), highlight=False)
    try:
        return _follow(services, config, console, uid, None)
    except KeyboardInterrupt:
        console.print(t("cli_core.run.detached", uid=uid), highlight=False)
        return 0


def enqueue_and_follow_maintenance(
    services: AppServices,
    config: Config,
    console: Console,
    action_id: str,
    *,
    options: Mapping[str, str | int | bool],
) -> int:
    """Ask one real run of a maintenance action with the options typed, then follow it to its end.

    The action's own guards apply as they do for the interface: a destructive action asked for real
    needs a successful whole-action dry run first, and the right to delete.

    Args:
        services: The application services, with a live lease.
        config: The loaded configuration.
        console: Where it prints.
        action_id: The catalogue action's id.
        options: The action's own options the command was typed with.

    Returns:
        The request's exit code; ``0`` once detached.

    Raises:
        typer.Exit: Code 1 when the instance refuses the ask.
    """
    actor = services.credentials.system_actor()
    uid = _ask(
        console,
        partial(
            services.system.maintenance.run,
            actor,
            action_id,
            dry_run=False,
            options=dict(options),
            trigger=RunTrigger.CLI,
        ),
        waiting=lambda: len(services.app_store.runs.queued(Lane.PIPELINE)),
    )
    console.print(t("cli_core.run.following", uid=uid), highlight=False)
    try:
        return _follow(services, config, console, uid, None)
    except KeyboardInterrupt:
        console.print(t("cli_core.run.detached", uid=uid), highlight=False)
        return 0


def _ask(console: Console, ask: Callable[[], RunAsked], *, waiting: Callable[[], int]) -> RunUid:
    """Ask, and say what answered: the request queued, with its position, or the one joined.

    Args:
        console: Where it prints.
        ask: The ask.
        waiting: How many requests wait in the lane asked, the new one included.

    Returns:
        The uid of the request answering the ask.

    Raises:
        typer.Exit: Code 1 when the instance refuses the ask.
    """
    try:
        asked = ask()
    except AppRefusal as exc:
        code = exc.code if exc.code is not None else RefusalCode.INTERNAL
        scalars: dict[str, Any] = {
            name: value for name, value in exc.params.items() if isinstance(value, (str, int, float))
        }
        console.print("[red]" + t_code("cli_refusals", code, **scalars) + "[/red]")
        raise typer.Exit(1) from None
    if asked.joined:
        console.print(t("cli_core.run.joined", uid=asked.uid), highlight=False)
    else:
        console.print(t("cli_core.run.queued", uid=asked.uid, position=waiting()), highlight=False)
    return asked.uid


def _follow(services: AppServices, config: Config, console: Console, uid: RunUid, options: RunOptions | None) -> int:
    """Poll a request until it settles, printing each step as it closes.

    The lease is read before the request at each poll, so a supervisor that settles the request
    then stops is seen settling it; a lease gone with the request still unsettled ends the follow.

    Args:
        services: The application services.
        config: The loaded configuration.
        console: Where it prints.
        uid: The request answering the ask.
        options: What the run was asked to do; ``None`` for an acquisition pass or a cross-seed.

    Returns:
        The run's exit code; :data:`LEASE_LOST_CODE` when the supervisor went away first; ``0`` for a
        cross-seed that waits for tomorrow's searches.
    """
    printed = 0
    while True:
        live = services.runs.queue_view().lease_live
        request = services.runs.request(uid)
        steps = _closed_steps(config.app_db_path, uid)
        for step in steps[printed:]:
            console.print(_step_line(step), highlight=False)
        printed = len(steps)
        if request is None:
            log.warning("run_follow.request_vanished", uid=uid)
            console.print(
                "[red]" + t("cli_core.run.finished", settlement=Settlement.ABANDONED.value, uid=uid) + "[/red]",
                highlight=False,
            )
            return _EXIT_CODES[Settlement.ABANDONED]
        if request.state is RequestState.SETTLED and request.settlement is not None:
            _print_sweep(services, config, console, uid)
            return _finish(console, config, request, request.settlement, steps, options)
        if request.wait_reason is WaitReason.QUOTA_SPENT:
            # It may not move before midnight: the command says so rather than wait it out.
            console.print(t("cli_acquisition.cross_seed.quota_waits", uid=uid), highlight=False)
            return 0
        if not live:
            return _lease_lost(console, request)
        time.sleep(POLL_INTERVAL_S)


def _print_sweep(services: AppServices, config: Config, console: Console, uid: RunUid) -> None:
    """Print one line per tunnel the arrival sweep that answered the request opened (O-7 A).

    With the tunnels on, a run asked is one sweep with no step to print: these lines are what it
    did. A request no sweep answered (a batch run) prints nothing here.

    Args:
        services: The application services (the tunnels' release names).
        config: The loaded configuration (the data directory the record is in).
        console: Where it prints.
        uid: The request.
    """
    opened = read_sweep(config.paths.data_dir, str(uid))
    if opened is None:
        return
    if not opened:
        console.print(t("cli_core.run.swept_none"), highlight=False)
        return
    for tunnel_id in opened:
        tunnel = services.app_store.tunnels.get(TunnelId(tunnel_id))
        release = tunnel.release_name if tunnel is not None and tunnel.release_name else tunnel_id
        console.print(t("cli_core.run.tunnel_opened", tunnel=tunnel_id, release=release), highlight=False)


def _lease_lost(console: Console, request: RunRequest) -> int:
    """Stop following a request whose supervisor went away before it settled.

    A clean stop leaves a queued request queued for the next supervisor; a crash leaves a running
    one to be settled as interrupted when a supervisor starts again. Either way nothing will move
    it while no supervisor runs, so waiting would never end.

    Args:
        console: Where it prints.
        request: The unsettled request.

    Returns:
        :data:`LEASE_LOST_CODE`.
    """
    log.warning("run_follow.lease_lost", uid=request.uid, state=request.state.value)
    if request.state is RequestState.QUEUED:
        line = t("cli_core.run.lease_lost_queued", uid=request.uid)
    else:
        line = t("cli_core.run.lease_lost_running", uid=request.uid)
    console.print(line, style="red", highlight=False)
    return LEASE_LOST_CODE


def _finish(
    console: Console,
    config: Config,
    request: RunRequest,
    settlement: Settlement,
    steps: list[dict[str, object]],
    options: RunOptions | None,
) -> int:
    """Print the end of a settled request and compute its exit code.

    Args:
        console: Where it prints.
        config: The loaded configuration.
        request: The settled request.
        settlement: How it ended.
        steps: The steps its row closed.
        options: What the run was asked to do; ``None`` for an acquisition pass, which runs no trailers.

    Returns:
        ``0``, ``1``, ``2`` (a trailer abort), or ``130``.
    """
    code = _EXIT_CODES[settlement]
    if settlement is Settlement.ERROR and options is not None and _trailers_aborted(steps, options, config):
        code = TRAILER_ABORT_CODE
    if settlement is Settlement.ERROR and (errors := _items_alone_in_error(config, request.uid, steps)):
        # The exit code stays the error's: a script reads it. The line says what the interface says.
        line = t("cli_core.run.finished_with_errors", uid=request.uid, number=errors)
        console.print(line, style="yellow", highlight=False)
        return code
    style = "green" if code == 0 else "red"
    console.print(
        t("cli_core.run.finished", settlement=settlement.value, uid=request.uid), style=style, highlight=False
    )
    return code


def _errors_of(step: Mapping[str, object]) -> int:
    """How many items a step that went to its end counted in error.

    Args:
        step: The step, as its row closed it.

    Returns:
        The count; ``0`` for a step that failed itself, whose status says so.
    """
    recorded, count = step.get("status"), step.get("error_count")
    errors = count if isinstance(count, int) else 0
    return errors if isinstance(recorded, str) and ended_as(recorded, errors) != recorded else 0


def _step_line(step: Mapping[str, object]) -> str:
    """The line of a step that closed.

    Args:
        step: The step, as its row closed it.

    Returns:
        Its name and how it ended, with how many items were in error when it did not fail itself.
    """
    name = str(step.get("name", "?"))
    if errors := _errors_of(step):
        return t("cli_core.run.step_with_errors", step=name, number=errors)
    return t("cli_core.run.step_done", step=name, status=str(step.get("status", "?")))


def _items_alone_in_error(config: Config, uid: RunUid, steps: Sequence[Mapping[str, object]]) -> int:
    """How many items were in error in a run that went to its end.

    Args:
        config: The loaded configuration (the run's row lives in ``app_db_path``).
        uid: The run's uid.
        steps: The steps its row closed.

    Returns:
        The count; ``0`` when the run itself failed, or its row cannot be read.
    """
    errors = sum(_errors_of(step) for step in steps)
    if errors == 0 or config.app_db_path is None:
        return 0
    try:
        outcome = PipelineRunWriter(config.app_db_path).outcome(uid)
    except RunHistoryUnavailable:
        log.warning("run_follow.outcome_unreadable", uid=uid, exc_info=True)
        return 0
    return errors if ended_as(outcome, errors) != outcome else 0


def _trailers_aborted(steps: list[dict[str, object]], options: RunOptions, config: Config) -> bool:
    """Whether the run's row says the trailers step aborted it.

    The pipeline stops on a failed trailers step unless it was told to continue on a trailer error —
    by the option or by ``trailers.pipeline.continue_on_error``, the rule ``execute_run`` applies —
    in which case the failure is an ordinary one.

    Args:
        steps: The steps the row closed.
        options: What the run was asked to do.
        config: The loaded configuration.

    Returns:
        ``True`` when ``trailers`` closed in error and the run was not told to carry on.
    """
    if options.continue_on_trailer_error or config.trailers.pipeline.continue_on_error:
        return False
    return any(step.get("name") == "trailers" and step.get("status") == "error" for step in steps)


def pass_counts(db_path: Path | None, uid: RunUid) -> list[dict[str, int]]:
    """Read the numbers each pass recorded on a request's ``pipeline_run`` row.

    Args:
        db_path: ``app.db``, or ``None`` when none is named.
        uid: The request's uid.

    Returns:
        The counts of each entry that has some, in the order recorded; empty while there is no row.
    """
    return [counts for step in _closed_steps(db_path, uid) if isinstance(counts := step.get("counts"), dict)]


@contextmanager
def _read_only(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open ``app.db`` read-only (``mode=ro``): the worker writes it, the follower only reads.

    Args:
        db_path: ``app.db``.

    Yields:
        The connection, closed afterwards.
    """
    with closing(connect_read_only(db_path, isolation_level=None)) as conn:
        try:
            apply_pragmas(conn)
        except sqlite3.Error:
            pass  # Read-only connection — pragmas that require writes are harmless to skip.
        yield conn


def _closed_steps(db_path: Path | None, uid: RunUid) -> list[dict[str, object]]:
    """Read the steps a run's ``pipeline_run`` row has closed so far.

    Fail-soft: the row appears once the worker's pipeline starts, so a missing database, table or
    row, or an unreadable ``steps_json``, is simply « no step yet ».

    Args:
        db_path: ``app.db``, or ``None`` when none is named.
        uid: The run's uid.

    Returns:
        The step entries in the order they closed.
    """
    if db_path is None or not db_path.exists():
        return []
    try:
        with _read_only(db_path) as conn:
            row = conn.execute("SELECT steps_json FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchone()
        steps = json.loads(row[0]) if row and row[0] else []
    except (sqlite3.Error, json.JSONDecodeError, TypeError):
        log.warning("run_follow.row_unreadable", uid=uid, exc_info=True)
        return []
    return [step for step in steps if isinstance(step, dict)]

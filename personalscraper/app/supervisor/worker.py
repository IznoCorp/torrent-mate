"""The worker: one asked run or rescrape, in a process of its own (``python -m``).

The supervisor starts it detached, with the request's uid in ``PERSONALSCRAPER_RUN_UID`` and nothing
in its argv. A request of the pipeline lane (a run, a rescrape, a maintenance write) takes no lock file: its
admission, saved before this process started, is the exclusion (DESIGN § 2.2). What it does once
started is the other half of claim-then-verify: it checks that no item lock is live (a resolve's, a
tunnel's, a deletion's library folder). One is: it exits :data:`HELD_EXIT` before anything is written (no
``pipeline_run`` row), and the supervisor puts the request back in the queue, waiting ``items_held``.

Past that check it runs today's body, unchanged: a pipeline run (:func:`execute_run`, the
``--no-console`` semantics) or the rescrape of one item (:func:`rescrape_item`); or a maintenance
action's command as its child (:func:`~personalscraper.app.maintenance.execution.run_action`), which
runs under this worker's request. A ``job`` request is no writer of its lane: a scheduled job's body
(:mod:`.job_execution`), or a dry or read-only maintenance action. A SIGTERM during a maintenance action
stops its child first. An acquisition request
checks no item (its lane is beside the pipeline's): it runs its pass in-process through the engine's
services (:func:`run_acquisition_job`), never as a CLI step, with what the commands ran around it (the
reconcile and reswitch, the Redis subscriber). A tunnel request checks none either (N tunnels run
at once): it runs the rung runner
(:func:`~personalscraper.app.tunnels.steps.run_tunnel`), which takes the tunnel's own lock — a lock
it cannot take exits :data:`HELD_EXIT` too, and a block exits 0; a pause at a rung boundary
exits :data:`PAUSED_EXIT`, and ``killPipeline``'s SIGTERM blocks the tunnel ``step_error`` on its rung
and exits :data:`KILLED_EXIT`. The lever writes the request's kill mark (:func:`kill_mark`) before it
signals: a SIGTERM with no mark is the machine's (the weekly reboot, PM2), and the worker dies of it as it
always did, its tunnel left on its way and its request queued again (one landing while a filed medium
leaves the staging waits until the filed folder is saved). A SIGTERM that lands while the
worker starts is held until its request's kind says what it means. The tunnel's moves go out on a
bus of their own, streamed to Redis (E4), opened before the kernels so a failure to open them still
announces the block it leaves. A cross-seed request checks no item and writes no row either: it settles what
a dead worker left of a publication, then searches, publishes, drafts or follows one torrent as its act says
(:mod:`.cross_seed_execution`). An act asked by hand runs through the services the web runs it with, judged
again on what is there now, and records what became of it (:func:`act_body`). A heartbeat thread
writes the request's ``heartbeat_at`` meanwhile; the body knows nothing of it. The worker only
exits: settling the request from its exit code is the supervisor's job.

The uid is also the ``pipeline_run`` row's: the pipeline reads it from the same variable, a maintenance
action writes its row under it, and a rescrape, an acquisition pass or a scheduled job records its
maintenance row under it (:func:`request_run_row`), so a
supervisor that adopts a silent worker can settle it from that row.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from types import FrameType, TracebackType
from typing import TYPE_CHECKING, Any, Final, Protocol

from rich.console import Console

from personalscraper.app._runner_engine import OUTCOME_INCOMPLETE, OUTCOME_WARNED
from personalscraper.app.acquisition.runner import grab_options_json, own_check_options_json, prime_options_json
from personalscraper.app.history.passages import mark_passage_start
from personalscraper.app.maintenance.execution import ActionKilled, run_action
from personalscraper.app.notifications.wiring import attach_push_relay, push_follows_ended, push_replaced
from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.acquisition_execution import (
    PASS_COMMANDS,
    AcquisitionEngine,
    AcquisitionUnavailable,
    EngineOpener,
    PassRefused,
    run_acquisition_job,
)
from personalscraper.app.supervisor.act_end import ActEnd, ActResult
from personalscraper.app.supervisor.cross_seed_execution import CrossSeedBody, cross_seed_body, open_cross_seed
from personalscraper.app.supervisor.events import RunProgressed
from personalscraper.app.supervisor.execution import execute_run, rescrape_item
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.job_execution import SCHEDULED_JOBS
from personalscraper.app.supervisor.launcher import (
    HELD_EXIT,
    KILLED_EXIT,
    NOT_RUN_EXIT,
    PAUSED_EXIT,
    RUN_UID_ENV,
    SETTINGS_EXIT,
    kill_mark,
    killed_by,
)
from personalscraper.app.supervisor.model import (
    HEARTBEAT_INTERVAL_S,
    AcquisitionJob,
    JobKind,
    Lane,
    MaintenanceJob,
    RequestState,
    RunKind,
    RunRequest,
    RunTrigger,
    ScheduledJob,
)
from personalscraper.conf.isolation import EnvironmentIsolationError, assert_prod_scoped
from personalscraper.conf.loader import load_config
from personalscraper.conf.models.schedules import JobId
from personalscraper.config import get_settings
from personalscraper.core.identity import ItemId
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.lock import release_tunnel_locks_of, tunnel_locks_dir_for
from personalscraper.logger import configure_logging, get_logger
from personalscraper.pipeline_history import PipelineRunWriter
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire._reswitch import SwitchedDownload
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.acquire.reconcile import ReconcileSummary
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.app.acts.service import HandActs
    from personalscraper.app.jobs.base import JobResult
    from personalscraper.app.tunnels.audio_check import AskSearch
    from personalscraper.app.tunnels.kernels import FilingRecords
    from personalscraper.app.tunnels.steps import RungKernels, TunnelRunContext
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.supervisor.worker")

#: The exit code of a worker that could not run its request (no uid, no request, a request that is
#: not running, a body that raised).
FAILED_EXIT: Final = 1

#: A body: runs one request and returns its exit code.
Body = Callable[["Config", "Settings", RunRequest], int]

#: A tunnel body: runs one tunnel request over the environment's ``app.db`` and returns its exit code.
TunnelBody = Callable[["Config", "Settings", RunRequest, AppStore], int]

#: What runs a maintenance write: the body, and the store its child's pid goes to.
MaintenanceBody = Callable[["Config", "Settings", RunRequest, AppStore], int]

#: What runs an act asked by hand: the body, and the store its outcome goes to.
ActBody = Callable[["Config", "Settings", RunRequest, AppStore], int]

#: Opens the services an act asked by hand is done with, and closes them after.
ActsOpener = Callable[["Config", "Settings"], "AbstractContextManager[HandActs]"]

#: Opens the engine's rung kernels for a tunnel's run, and closes what they hold after.
KernelOpener = Callable[["Config", "Settings"], "AbstractContextManager[RungKernels]"]

#: Opens the bus a tunnel's moves are announced on, and closes what it streams to after.
TunnelEventsOpener = Callable[["Config"], "AbstractContextManager[EventBus]"]

#: A SIGTERM handler as :func:`signal.signal` hands it back (``signal``'s own ``_HANDLER``).
type _SignalHandler = Callable[[int, FrameType | None], Any] | int | signal.Handlers | None

#: What a tunnel stopped by ``killPipeline`` is blocked with: the ``step_error`` it stands, by hand.
KILLED_ERROR: Final = "killed"


class WorkerKilled(BaseException):
    """``killPipeline``'s SIGTERM, raised in a tunnel worker wherever its climb stands.

    A ``BaseException``, so no kernel's ``except Exception`` swallows it: it unwinds the climb, whose
    ``finally`` releases the tunnel's locks, up to the tunnel body, which blocks the tunnel.
    """


class WorkerTerminated(BaseException):
    """A SIGTERM no kill asked (the machine's shutdown, PM2), raised in a tunnel worker wherever its climb stands.

    It unwinds the climb, its locks released, the tunnel left on its way; :func:`main` then dies of the
    signal, so the supervisor reads ``-15`` and queues the request again, the tunnel resuming from its rung.
    """


def _die_of_sigterm() -> None:
    """Die of SIGTERM by its default action, as a worker with no handler always did (exit ``-15``)."""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGTERM)


class _HeldSigterm:
    """A SIGTERM landing while the worker starts, held until its request's kind says what it means.

    The lever may signal a worker from its first instant (its pid and heartbeat are recorded at
    admission), long before the tunnel body installs its handler: by the default action the worker
    would die ``-15`` and its tunnel be queued again, the kill lost.
    """

    def __init__(self) -> None:
        """Hold nothing yet."""
        self._pending = False
        self._previous: _SignalHandler = None

    def hold(self) -> None:
        """Install the holding handler; a SIGTERM from here is only recorded."""
        self._pending = False
        self._previous = signal.signal(signal.SIGTERM, self._on_sigterm)

    def _on_sigterm(self, signum: int, frame: object) -> None:
        """Record the signal.

        Args:
            signum: The signal.
            frame: The frame it interrupted.
        """
        self._pending = True

    def take(self) -> bool:
        """Whether a SIGTERM was held, forgotten once read.

        Returns:
            ``True`` when one landed since :meth:`hold`.
        """
        pending, self._pending = self._pending, False
        return pending

    def restore(self) -> bool:
        """Put back the handler :meth:`hold` replaced, when the holding one still stands.

        Returns:
            ``True`` when it was put back.
        """
        if signal.getsignal(signal.SIGTERM) != self._on_sigterm:
            return False
        signal.signal(signal.SIGTERM, self._previous)
        return True

    def let_go(self) -> None:
        """End the hold as the worker ends: the handler before it back, a signal still held forgotten."""
        self.restore()
        self._pending = False

    def release(self) -> None:
        """For a request that is no tunnel's: SIGTERM's own handling back, a held one delivered now."""
        if self.restore() and self.take():
            _die_of_sigterm()


_HELD: Final = _HeldSigterm()


def hold_sigterm() -> None:
    """Hold any SIGTERM from now until the request's kind is known; the worker's first act."""
    _HELD.hold()


class _KillSwitch:
    """SIGTERM in a tunnel worker: :class:`WorkerKilled` under the request's kill mark, else :class:`WorkerTerminated`.

    Once, the previous handler restored after. Once the body writes a block (:meth:`hold`), a SIGTERM
    is ignored, so the block is never cut short: a second ``killPipeline`` re-signals the worker. Once
    the medium is filed (:meth:`filed`), the lever's SIGTERM no longer raises: its tunnel blocked on the
    dispatch would verify, on resume, a medium no longer in the staging. The machine's is held from there
    until the filed folder is saved on the tunnel (:meth:`filing_settled`), then raised: delivered at
    once, the staged folder would be gone or partly removed with nothing saying the medium is filed.
    """

    def __init__(self, marked: Callable[[], bool]) -> None:
        """Arm nothing yet.

        Args:
            marked: Whether the request's kill mark stands.
        """
        self._marked = marked
        self._fired = False
        self._holding = False
        self._filed = False
        self._deferring = False
        self._deferred = False
        self._previous: _SignalHandler = None

    def __enter__(self) -> _KillSwitch:
        """Install the handler.

        Returns:
            Itself.
        """
        self._previous = signal.signal(signal.SIGTERM, self._on_sigterm)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Restore the previous handler.

        Args:
            exc_type: What unwound the block, if anything.
            exc: Its value.
            traceback: Its traceback.
        """
        signal.signal(signal.SIGTERM, self._previous)

    def deliver_held(self) -> None:
        """Act now on a SIGTERM the worker held since its start (:func:`hold_sigterm`).

        Raises:
            WorkerKilled: The held signal was the lever's.
            WorkerTerminated: It was the machine's.
        """
        if _HELD.take():
            self._on_sigterm(signal.SIGTERM, None)

    def hold(self) -> None:
        """From here a SIGTERM is ignored: the body writes its tunnel's block."""
        self._holding = True

    def filed(self) -> None:
        """From here the lever's kill interrupts nothing: the medium is filed. Its mark stands.

        The first time, the machine's SIGTERM is held too, until :meth:`filing_settled`.
        """
        if not self._filed:
            self._filed = True
            self._deferring = True

    def filing_settled(self) -> None:
        """Raise a machine's SIGTERM held since the filing, and hold none after.

        Called once the filed folder is saved on the tunnel, and once the dispatch's outcome is (its
        pass, or its block), whatever was saved of the folder: the signal is never lost.

        Raises:
            WorkerTerminated: One was held.
        """
        self._deferring = False
        if self._deferred:
            self._deferred = False
            self._fired = True
            raise WorkerTerminated

    def _on_sigterm(self, signum: int, frame: object) -> None:
        """Raise the first time, unless the body writes a block, or the signal comes after the filing.

        The lever's is then dropped; the machine's is held while the filed folder is unsaved.

        Args:
            signum: The signal.
            frame: The frame it interrupted.

        Raises:
            WorkerKilled: The request's kill mark stands.
            WorkerTerminated: It does not.
        """
        if self._fired or self._holding:
            return
        marked = self._marked()
        if marked and self._filed:
            return
        if not marked and self._deferring:
            self._deferred = True
            return
        self._fired = True
        if marked:
            raise WorkerKilled(KILLED_ERROR)
        raise WorkerTerminated


def _run_pipeline(config: Config, settings: Settings, request: RunRequest) -> int:
    """Run today's pipeline body for *request*, printing nothing (the ``--no-console`` semantics).

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        request: The request; its options are the run's flags.

    Returns:
        The run's exit code.
    """
    # A plain CLI run carries no trigger reason (its row reads ``cli``); every other trigger is one.
    trigger = "" if request.trigger is RunTrigger.CLI else request.trigger.value
    return execute_run(config, settings, request.options, trigger=trigger, console=None, verbose=False, no_console=True)


#: The journal actor each surface's ask signs a rescrape's rows with; any other ask names none (the rescraper's own).
_REQUEST_ACTORS: Final[dict[RunTrigger, str]] = {RunTrigger.WEB: "web", RunTrigger.CLI: "cli"}


def _medium_options(index_db: Path, item_id: ItemId) -> str | None:
    """The ``options_json`` of a rescrape's row: the medium it is about, as a passage's line names its own.

    Args:
        index_db: Path of ``library.db``.
        item_id: The item.

    Returns:
        Its title, as JSON; ``None`` when the index holds no such item or cannot be read (logged): the rescrape
        then says why itself.
    """
    from personalscraper.indexer.library_view import IndexUnavailable, LibraryIndex  # noqa: PLC0415 — idem

    try:
        with LibraryIndex(index_db).reader() as reader:
            title = reader.title_of(item_id)
    except (IndexUnavailable, sqlite3.Error):
        log.warning("worker.rescrape_title_unread", item_id=item_id, exc_info=True)
        return None
    return None if title is None else json.dumps({"subject": title}, ensure_ascii=False)


def _run_rescrape(config: Config, settings: Settings, request: RunRequest) -> int:
    """Run today's rescrape body for *request*'s item, its row recorded under the request's uid.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        request: The request; its options carry the item.

    Returns:
        The rescrape's exit code; 1 when the request names no item or the index is missing.
    """
    from personalscraper.cli_helpers import (  # noqa: PLC0415 — the command layer loads only when a rescrape runs
        per_step_boundary,
    )

    item_id = request.options.item_id
    db_path = config.indexer.db_path
    if item_id is None or db_path is None or not Path(db_path).exists():
        log.error("worker.rescrape_unrunnable", uid=request.uid, item_id=item_id)
        return FAILED_EXIT
    return rescrape_item(
        config,
        settings,
        item_id,
        console=Console(),
        run_row=request_run_row(
            request.uid, trigger=request.trigger, options_json=_medium_options(Path(db_path), item_id)
        ),
        step_boundary=per_step_boundary,
        journal_actor=_REQUEST_ACTORS.get(request.trigger),
    )


@contextmanager
def _streaming(bus: EventBus, config: Config) -> Iterator[None]:
    """Stream *bus*'s events to Redis while the block runs, as the web's live feed reads them (fail-soft).

    Args:
        bus: The bus of an acquisition pass, of a cross-seed check or of a scheduled job.
        config: Loaded configuration (its ``web`` section names the stream).

    Yields:
        Nothing; the publisher is closed after.
    """
    from personalscraper.subscribers import redis_stream  # noqa: PLC0415 — only a worker that runs a body streams

    publisher = redis_stream.build_redis_publisher(bus, config.web, origin="worker")
    try:
        yield
    finally:
        if publisher is not None:
            publisher.close()


def _follows_of(store: AcquireStore, account: str) -> frozenset[int]:
    """The follows an account asked for and has not paused itself: what a check held to it looks at.

    Args:
        store: The open acquire store.
        account: The account.

    Returns:
        Their rows.
    """
    return frozenset(store.requesters.follows_of([account], unpaused=True))


def _follow_left(store: AcquireStore, followed_id: int) -> bool:
    """Whether a follow was paused or removed: its row stands and is at work no more.

    Args:
        store: The open acquire store.
        followed_id: The follow.

    Returns:
        Whether it left; ``False`` for one at work, and for one no row holds, which never existed.
    """
    follow = store.follow.get(followed_id)
    # A removal writes the row inactive too.
    return follow is not None and not follow.active


def _row_taken(store: AcquireStore, wanted_id: int) -> bool:
    """Whether a release was taken for a wanted row: its torrent is on its way, or its medium filed.

    Args:
        store: The open acquire store.
        wanted_id: The row.

    Returns:
        ``True`` for a row taken, by itself or with the season that covers it.
    """
    row = store.wanted.get(wanted_id)
    return row is not None and row.status in ("grabbed", "absorbed", "done")


def _announce_progress(bus: EventBus, uid: RunUid) -> None:
    """Announce that a running check's figures moved.

    Args:
        bus: The check's bus, streamed to the live feed.
        uid: The request's uid.
    """
    bus.emit(RunProgressed(uid=uid, kind=RunKind.ACQUISITION))


def _client_answers(client: TorrentLister | None) -> None:
    """Refuse a pass that grabs while its torrent client does not answer.

    Args:
        client: The client; ``None`` when there is none, which the pass says itself.

    Raises:
        PassRefused: It cannot be reached, or refuses its sign-in.
    """
    from personalscraper.api.torrent import TorrentClientError  # noqa: PLC0415 — the engine loads only when a pass runs

    if client is None:
        return
    try:
        client.get_all_hashes()
    except TorrentClientError as exc:
        raise PassRefused(f"the torrent client does not answer: {exc}", RunErrorCode.TORRENT_CLIENT_UNREAD) from exc


def _tell_switched(
    acquire: AcquireContext, config: Config, settings: Settings, switched: list[SwitchedDownload]
) -> list[StepReason]:
    """Tell of the dead downloads the reconcile before a grab switched, once.

    Args:
        acquire: The live acquisition context.
        config: Loaded configuration.
        settings: Loaded settings.
        switched: The switches not told yet; emptied.

    Returns:
        What the run says of them.
    """
    from personalscraper.commands.acquisition_surroundings import tell_replaced  # noqa: PLC0415 — the command layer

    told = switched[:]
    switched.clear()
    return tell_replaced(acquire, told, partial(push_replaced, config, settings))


@contextmanager
def open_engine(config: Config, settings: Settings, job: AcquisitionJob) -> Iterator[AcquisitionEngine]:
    """Open the engine services *job* needs over the CLI's per-invocation boundary, and close them after.

    A grab, a prime or a check is given the torrent client, which the grab adds torrents through; a detect or a
    search never is, as their commands never were. The client is not reached before the grab: while it does not
    answer, a prime or a check still detects and searches, and what it found waits for a later grab. The search
    service is built as the ``search`` command builds it (no client), the grab's from the boundary's grab core. Around
    the passes runs what the commands ran (:mod:`personalscraper.commands.acquisition_surroundings`): the Redis
    publisher for the whole job, the ownership reconcile before a search, and for a grab the reconcile and the reswitch.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        job: The pass asked.

    Yields:
        The engine, filled with what the job needs.

    Raises:
        AcquisitionUnavailable: If the acquisition store is not wired.
        PassRefused: If a job that grabs has no torrent client.
    """
    from personalscraper.acquire import build_search_service  # noqa: PLC0415 — the engine loads only when a pass runs
    from personalscraper.acquire.detect import DetectService  # noqa: PLC0415
    from personalscraper.app.acquisition.follows import reproject_before_detection  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.closures import VanishedTunnels  # noqa: PLC0415 — the tunnels, for the reconcile
    from personalscraper.app.tunnels.film_ending import FilmJourneys  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.show_ending import EndedShows  # noqa: PLC0415 — idem
    from personalscraper.cli_helpers import per_step_boundary  # noqa: PLC0415 — the command layer, likewise
    from personalscraper.commands import acquisition_surroundings as surroundings  # noqa: PLC0415

    with (
        per_step_boundary(config, settings, build_torrent_client=job.grabs, torrent_client_awaited=True) as context,
        # A tracker switched off during the pass is pushed to the accounts that receive it (K5).
        closing(
            attach_push_relay(
                config, settings, context.event_bus, torrent_client=getattr(context, "torrent_client", None)
            )
        ),
    ):
        acquire = context.acquire
        if acquire is None or acquire.store is None:
            raise AcquisitionUnavailable("the acquisition store is not wired")
        if job.kind in (JobKind.DETECT, JobKind.PRIME, JobKind.CHECK):
            reproject_before_detection(config, acquire.store)
        detect = (
            DetectService(
                store=acquire.store,
                ownership=acquire.ownership,
                registry=context.provider_registry,
                event_bus=context.event_bus,
                config=config,
                journeys=FilmJourneys(config.app_db_path),
                ended_shows=EndedShows.for_environment(config, settings),
                on_its_way=acquire.on_its_way,
            )
            if job.kind in (JobKind.DETECT, JobKind.PRIME, JobKind.CHECK)
            else None
        )
        core = acquire.grab if job.grabs else None
        if job.kind is JobKind.GRAB and core is None:
            raise PassRefused("no torrent client: the grab service is not wired", RunErrorCode.NO_TORRENT_CLIENT)
        # A prime, a check or a search by hand whose client is off, or does not answer, still searches: only its
        # grab needs the client.
        search = core.service if core is not None else None
        if search is None and job.kind in (JobKind.SEARCH, JobKind.PRIME, JobKind.CHECK):
            search = build_search_service(acquire, config, context.event_bus)
        console = Console()
        switched: list[SwitchedDownload] = []

        def _before_search() -> ReconcileSummary:
            """Close what the library already owns before searching.

            Returns:
                The sweep's numbers.
            """
            return surroundings.reconcile_before_search(acquire, context.event_bus, console)

        def _before_grab() -> ReconcileSummary:
            """Reconcile the open rows, then switch the dead-stalled grabs, before grabbing.

            Returns:
                The reconcile's numbers (a blind one is returned before the reswitch).

            Raises:
                PassRefused: The torrent client does not answer: what was found stays to grab, and no release of it
                    is tried.
            """
            _client_answers(getattr(context, "torrent_client", None))
            scope = config.torrent.active_scope()
            # With the tunnels on, a vanished torrent closes its tunnel before its row is requeued (K4b P10);
            # off, the sweep is called as before.
            with VanishedTunnels.for_environment(config, context.event_bus) as vanished:
                if vanished is None:
                    reconciled = surroundings.reconcile_before_run(acquire, context.event_bus, console, scope=scope)
                else:
                    reconciled = surroundings.reconcile_before_run(
                        acquire, context.event_bus, console, scope=scope, vanished=vanished
                    )
            if reconciled.blind:
                # The sweep closed no owned row and the pass is refused (``_reconciled_or_blind``): a reswitch
                # would requeue rows, burn a release and delete a torrent on a pass that touches nothing.
                return reconciled
            if job.kind is JobKind.CHECK or job.wanted_ids or job.asked_by_hand:
                # The reswitch replaces OLDER downloads that stalled: the scheduled grab's work. A check takes what
                # it has just detected, a pass held to rows takes those, a search by hand
                # what it found: none spends anything on the rest.
                return reconciled
            # AFTER the reconcile: it closes the owned rows first, so the reswitch acts on live downloads only.
            switched.extend(
                surroundings.reswitch_before_run(acquire, context.event_bus, console, config.app_db_path, scope=scope)
            )
            return reconciled

        with _streaming(context.event_bus, config):
            yield AcquisitionEngine(
                detect=detect,
                search=search if job.kind in (JobKind.SEARCH, JobKind.PRIME, JobKind.CHECK) else None,
                grab=core.service if core is not None else None,
                before_search=_before_search,
                before_grab=_before_grab,
                follows_of=partial(_follows_of, acquire.store),
                progressed=partial(_announce_progress, context.event_bus),
                follow_left=partial(_follow_left, acquire.store),
                row_taken=partial(_row_taken, acquire.store),
                follows_ended=partial(push_follows_ended, config, settings),
                replaced=partial(_tell_switched, acquire, config, settings, switched),
            )


class _JobFailed(Exception):
    """A job or a pass exited non-zero: raised inside its row so the row closes ``error``, with its code.

    Attributes:
        code: Why it failed, as the code the interface words.
        params: The facts that code's words name.
    """

    def __init__(
        self,
        message: str,
        *,
        code: RunErrorCode = RunErrorCode.JOB_FAILED,
        params: Mapping[str, str | int] | None = None,
    ) -> None:
        """Keep the failure's code beside its text.

        Args:
            message: The technical text, recorded in the row's ``error``.
            code: The code; a bare exit code is ``JOB_FAILED``.
            params: Its facts.
        """
        super().__init__(message)
        self.code = code
        self.params = dict(params or {})


class _PassFailed(_JobFailed):
    """A pass exited non-zero: raised inside its row so the row closes ``error``."""


class _JobReport(Exception):
    """A check ran to its end and says what it found: its row keeps that, whatever its outcome."""

    def __init__(self, result: JobResult) -> None:
        """Keep the check's result.

        Args:
            result: What the body answered, its code ``0``.
        """
        super().__init__(result.error_code)
        self.result = result


class _JobIncomplete(Exception):
    """A job ended without failing and without doing all it was asked: its row closes ``incomplete``."""


def _failure_code(exc: BaseException) -> tuple[RunErrorCode | None, Mapping[str, str | int] | None]:
    """The code a row's failure is recorded under, so that no screen prints an exception's raw text alone.

    Args:
        exc: What left the row's block.

    Returns:
        The code and its facts; ``(None, None)`` for what is no failure of the engine (a kill, an exit).
    """
    from personalscraper.api.metadata.registry import RegistryConfigError  # noqa: PLC0415

    if isinstance(exc, _JobFailed):
        return exc.code, exc.params
    if isinstance(exc, PassRefused):
        return exc.code, exc.params
    if isinstance(exc, RegistryConfigError):
        return RunErrorCode.CONFIG_INVALID, {}
    # A body that refused on purpose raises its exit code (the rescrape's ``_RescrapeFailed``): it said why in
    # its output, and it is a failed task, never an error the engine did not expect.
    exit_code = getattr(exc, "exit_code", None)
    if isinstance(exc, Exception) and isinstance(exit_code, int) and not isinstance(exit_code, bool):
        return RunErrorCode.JOB_FAILED, {"code": exit_code}
    if isinstance(exc, Exception):
        return RunErrorCode.ENGINE_ERROR, {"kind": type(exc).__name__}
    return None, None


def acquisition_body(opener: EngineOpener = open_engine) -> Body:
    """Make the body that runs an acquisition request's job through the engine *opener* opens.

    Args:
        opener: Opens the engine for a job; the CLI's boundary by default, a fake in a test.

    Returns:
        The body.
    """

    def run_acquisition(config: Config, settings: Settings, request: RunRequest) -> int:
        """Run *request*'s job in this process, on its row: no CLI step.

        The row carries each pass's counts and closes ``success`` on exit 0, else ``error``.

        Args:
            config: Loaded configuration.
            settings: Loaded settings.
            request: The request; its job is the pass.

        Returns:
            The job's exit code (see :func:`run_acquisition_job`).
        """
        job = request.job
        run_row = request_run_row(request.uid, trigger=request.trigger, options_json=_follow_options(job))
        code = FAILED_EXIT
        if job.kind is JobKind.RATIO:
            from personalscraper.app.supervisor.ratio_execution import run_ratio  # noqa: PLC0415 — a pass only

            with suppress(_PassFailed), run_row(config, PASS_COMMANDS[job.kind]) as recorder:
                by_hand = request.trigger is not RunTrigger.SCHEDULE
                code = run_ratio(
                    config,
                    settings,
                    run_uid=request.uid,
                    candidate=job.candidate,
                    by_hand=by_hand,
                    record=None if recorder is None else recorder.record_counts,
                )
                if code:
                    raise _PassFailed(f"the pass exited {code}", params={"code": code})
            return code
        # ``suppress`` is outermost: the row sees the failure and closes ``error`` before it is swallowed.
        with suppress(_PassFailed), run_row(config, PASS_COMMANDS[job.kind]) as recorder:

            def _record(
                command: str,
                counts: dict[str, int],
                status: str = "success",
                *,
                wanted_ids: Sequence[int] = (),
                reasons: Sequence[StepReason] = (),
            ) -> None:
                """Append one pass's numbers to the row, when there is one.

                Args:
                    command: The pass's command, the entry's name.
                    counts: Its numbers.
                    status: What became of the pass.
                    wanted_ids: The wanted rows a detection opened.
                    reasons: What the pass has to say beside its numbers.
                """
                if recorder is not None:
                    recorder.record_counts(counts, step=command, status=status, wanted_ids=wanted_ids, reasons=reasons)

            causes: list[RunErrorCode] = []
            with opener(config, settings, job) as engine:
                code = run_acquisition_job(job, engine, run_uid=request.uid, record=_record, on_failure=causes.append)
            if code and causes:
                # THE PASS SAID WHY: the row closes under that cause, never under a bare exit code.
                raise _PassFailed(f"the pass exited {code}: {causes[0].value}", code=causes[0])
            if code:
                raise _PassFailed(f"the pass exited {code}", params={"code": code})
        return code

    return run_acquisition


def _open_engine_kernels(
    config: Config,
    settings: Settings,
    *,
    filings: FilingRecords | None = None,
    ask_search: AskSearch | None = None,
) -> AbstractContextManager[RungKernels]:
    """Open the engine's kernels over the CLI's per-invocation boundary.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        filings: The records of what is in place, which the dispatch files by (K4b DESIGN § 2.8).
        ask_search: What asks the search of a request whose release a person set aside.

    Returns:
        The kernels' context.
    """
    from personalscraper.app.tunnels.kernels import open_engine_kernels  # noqa: PLC0415 — the engine loads only for a tunnel

    return open_engine_kernels(config, settings, filings=filings, ask_search=ask_search)


def _ask_search(config: Config, settings: Settings, account_id: str, followed_id: int) -> str:
    """Ask the search « Chercher maintenant » asks of a follow, by the very service the web asks it of.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        account_id: The account it is asked in the name of.
        followed_id: The follow's row.

    Returns:
        The uid of the request answering the ask.

    Raises:
        AppRefusal: ``right.missing`` for an account that is no more, or the search's own refusals.
    """
    from personalscraper.app.accounts.ids import AccountId  # noqa: PLC0415 — idem
    from personalscraper.app.composition import build_app_services  # noqa: PLC0415 — loads the whole application
    from personalscraper.app.errors import AppForbidden, RefusalCode  # noqa: PLC0415 — idem
    from personalscraper.core.event_bus import EventBus  # noqa: PLC0415 — only a worker that runs a body builds one

    services = build_app_services(config, settings, event_bus=EventBus())
    try:
        actor = services.sessions.current_actor(AccountId(account_id))
        if actor is None:
            raise AppForbidden("The account that answered may do nothing now.", code=RefusalCode.RIGHT_MISSING)
        return services.acquisition.triggers.search_follow(actor, followed_id)
    finally:
        services.close()


@contextmanager
def _open_tunnel_events(config: Config) -> Iterator[EventBus]:
    """Open the bus a tunnel's moves are announced on, streamed to Redis as every bus event is (E4).

    Args:
        config: Loaded configuration (its ``web`` section names the stream).

    Yields:
        The bus; its publisher is closed once the tunnel's execution ends.
    """
    from personalscraper.core.event_bus import EventBus  # noqa: PLC0415 — the tunnels load only for a tunnel
    from personalscraper.subscribers import redis_stream  # noqa: PLC0415

    bus = EventBus()
    publisher = redis_stream.build_redis_publisher(bus, config.web, origin="worker")
    try:
        yield bus
    finally:
        if publisher is not None:
            publisher.close()


def _block_failed(request: RunRequest, context: TunnelRunContext, failure: Exception) -> None:
    """Block the tunnel of a request that failed outside its kernels, unless a store was only busy.

    A busy store is nothing for a person to decide: the tunnel stays on its way, and the supervisor starts its
    request again, for a while, then blocks it itself.

    Args:
        request: The failed request.
        context: Its tunnel's store, data directory and bus (no kernel is run).
        failure: What it raised.
    """
    from personalscraper.app.tunnels.model import TunnelId  # noqa: PLC0415 — the tunnels load only for a tunnel
    from personalscraper.app.tunnels.steps import block_failed_execution  # noqa: PLC0415
    from personalscraper.core.sqlite import is_busy  # noqa: PLC0415

    job = request.tunnel_job
    if is_busy(failure):
        log.warning("worker.tunnel_store_busy", uid=request.uid, tunnel_id=job.tunnel_id, error=str(failure))
        return
    try:
        block_failed_execution(TunnelId(job.tunnel_id), context, action=job.action, error=failure)
    except Exception:
        log.exception("worker.tunnel_block_failed", uid=request.uid, tunnel_id=job.tunnel_id)


def tunnel_body(opener: KernelOpener | None = None, events: TunnelEventsOpener = _open_tunnel_events) -> TunnelBody:
    """Make the body that runs a tunnel request through the rung runner, over the kernels *opener* opens.

    Args:
        opener: Opens the rung kernels, fakes in a test; ``None`` opens the engine's, filing by the
            records of what is in place the environment's ``app.db`` holds.
        events: Opens the bus the tunnel's moves are announced on; streamed to Redis by default.

    Returns:
        The body.
    """

    def run_tunnel_request(config: Config, settings: Settings, request: RunRequest, store: AppStore) -> int:
        """Run *request*'s tunnel: the tunnel's own lock is taken by the runner.

        Args:
            config: Loaded configuration.
            settings: Loaded settings.
            request: The request; its tunnel job names the tunnel and the action.
            store: The environment's ``app.db``, where the tunnel is read and persisted.

        Returns:
            0 when the tunnel ran (done, blocked or waiting: each settles its request ``success``) or had
            nothing to run; :data:`HELD_EXIT` when a lock it needs is held, so it is queued again;
            :data:`NOT_RUN_EXIT` for a rescrape of a tunnel that ended or filed its medium before it ran;
            :data:`PAUSED_EXIT` when ``pipeline.pause`` stopped it at a rung boundary;
            :data:`KILLED_EXIT` when ``killPipeline`` stopped it (its SIGTERM, or its mark at a rung
            boundary), its tunnel blocked ``step_error`` « killed » on the rung it was on. A kill landing
            once the medium is filed interrupts nothing of the dispatch: the Plex check's boundary reads
            it, the tunnel blocked « killed » on that rung; with no Plex kernel it ends done, 0.

        Raises:
            WorkerTerminated: A SIGTERM no kill asked: the tunnel is left on its way, and :func:`main`
                dies of the signal. One landing while a filing is not yet saved on the tunnel is raised
                once it is, or once the dispatch's outcome is.
            Exception: What failed outside the kernels (the boundary, a save), after the tunnel was
                blocked ``step_error`` on the rung it was due to run, or left on its way when a store was
                only busy (the supervisor starts it again, for a while); the worker exits
                :data:`FAILED_EXIT`.
        """
        from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the tunnels load only for one
        from personalscraper.app.tunnels.decisions import DecisionRecords  # noqa: PLC0415
        from personalscraper.app.tunnels.filed_index import owe_again, tell_at_once  # noqa: PLC0415
        from personalscraper.app.tunnels.film_ending import FilmJourneys, FollowEnding  # noqa: PLC0415
        from personalscraper.app.tunnels.model import TunnelId  # noqa: PLC0415
        from personalscraper.app.tunnels.show_ending import EndedShows  # noqa: PLC0415
        from personalscraper.app.tunnels.steps import (  # noqa: PLC0415
            TunnelRunContext,
            TunnelRunOutcome,
            run_tunnel,
        )
        from personalscraper.dispatch.filing_signal import listening_for_filed  # noqa: PLC0415

        left_on_its_way = (TunnelRunOutcome.PAUSED, TunnelRunOutcome.LOCKED)
        job = request.tunnel_job
        tunnel_id = TunnelId(job.tunnel_id)
        data_dir = config.paths.data_dir
        open_kernels = opener or partial(
            _open_engine_kernels, filings=store.tunnels, ask_search=partial(_ask_search, config, settings)
        )
        mark = kill_mark(data_dir, request.uid)

        def killed() -> bool:
            return mark.exists()

        read_writer = hold.reader(store)

        def writer_running() -> bool:
            return hold.excludes(read_writer())

        with events(config) as bus, _KillSwitch(killed) as switch, listening_for_filed(switch.filed):
            # The passed Plex check ends the follow of its film, or of its ended show, never the filing.
            FollowEnding(
                store.tunnels,
                lambda: build_acquire_store(config.acquire),
                FilmJourneys(config.app_db_path).on_their_way,
                EndedShows.for_environment(config, settings),
                data_dir,
            ).subscribe(bus)
            blank = TunnelRunContext(
                tunnels=store.tunnels,
                kernels={},
                data_dir=data_dir,
                event_bus=bus,
                owe_filed=partial(owe_again, config),
                writer_running=writer_running,
            )
            try:
                before = store.tunnels.get(tunnel_id)
                # What it climbs from here is the passage the history records once it settles.
                mark_passage_start(data_dir, request.uid, 0 if before is None else len(before.rungs))
                switch.deliver_held()
                with open_kernels(config, settings) as kernels:
                    context = TunnelRunContext(
                        tunnels=store.tunnels,
                        kernels=kernels,
                        data_dir=data_dir,
                        event_bus=bus,
                        killed=killed,
                        filing_settled=switch.filing_settled,
                        asked_since=DecisionRecords(config.app_db_path).asked_since,
                        owe_filed=partial(tell_at_once, config, bus),
                        writer_running=writer_running,
                    )
                    outcome = run_tunnel(tunnel_id, context, action=job.action)
                # A climb that ended inside its dispatch (blocked there) still holds the machine's SIGTERM.
                switch.filing_settled()
                # The climb is over: from here a kill is read from its mark, never raised out of the body.
                switch.hold()
                if outcome is TunnelRunOutcome.KILLED or (outcome in left_on_its_way and killed()):
                    # Its signal taken by a handler a kernel installed for itself, or landed as the climb
                    # stopped: the mark stopped the climb. (After the filing, only the Plex check's boundary
                    # follows; with none the tunnel ends done.)
                    return _block_killed(request, blank, WorkerKilled(KILLED_ERROR))
            except WorkerKilled as stop:
                switch.hold()
                return _block_killed(request, blank, stop)
            except Exception as exc:
                # Failed outside a kernel (the boundary, a save): the tunnel is blocked, never left in limbo.
                switch.hold()
                _block_failed(request, blank, exc)
                switch.filing_settled()
                raise
        log.info("worker.tunnel_ran", uid=request.uid, tunnel_id=job.tunnel_id, outcome=outcome)
        if outcome is TunnelRunOutcome.LOCKED:
            return HELD_EXIT
        if outcome is TunnelRunOutcome.PAUSED:
            return PAUSED_EXIT
        return NOT_RUN_EXIT if outcome is TunnelRunOutcome.NOT_RUN else 0

    return run_tunnel_request


def _run_maintenance_action(
    config: Config, request: RunRequest, job: MaintenanceJob, *, on_child: Callable[[int], object] | None = None
) -> int:
    """Run *job*'s command as this worker's child, a SIGTERM stopping the child first.

    Args:
        config: Loaded configuration.
        request: The request; its uid and trigger are the row's, its moment the dry run is read against,
            its lane says whether it was admitted as a writer (a live write is refused otherwise).
        job: The action and its mode.
        on_child: Told the child's process id at spawn.

    Returns:
        0 when the command succeeded, else :data:`FAILED_EXIT`.

    Raises:
        WorkerTerminated: A SIGTERM stopped it: :func:`main` dies of the signal, so the supervisor
            settles the request ``killed``.
    """
    try:
        return run_action(
            config,
            run_uid=request.uid,
            action_id=job.action,
            dry_run=job.dry_run,
            trigger=request.trigger.value,
            lane=request.kind.lane,
            asked_at=request.asked_at,
            options=dict(job.options),
            on_child=on_child,
        )
    except ActionKilled:
        raise WorkerTerminated from None


def _run_maintenance(config: Config, settings: Settings, request: RunRequest, store: AppStore) -> int:
    """Run a maintenance write: the action's command, under the request this worker runs.

    The child's pid goes on the request at spawn, so a worker killed outright leaves the request
    knowing which process still writes.

    Args:
        config: Loaded configuration.
        settings: Loaded settings (the command loads its own).
        request: The request; its job is the action.
        store: The environment's ``app.db``, where the child's pid is recorded.

    Returns:
        The action's exit code; :data:`FAILED_EXIT` when the request names no action.
    """
    job = request.asked_job
    if not isinstance(job, MaintenanceJob):
        log.error("worker.maintenance_unrunnable", uid=request.uid)
        return FAILED_EXIT
    return _run_maintenance_action(config, request, job, on_child=lambda pid: store.runs.record_child(request.uid, pid))


def _run_job(config: Config, settings: Settings, request: RunRequest) -> int:
    """Run a ``job`` request: a scheduled job's body, or a dry or read-only maintenance action.

    A job's figures are recorded once its code is known, so its step never reads ``success`` on a row
    that ends ``error``.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        request: The request; its job says which.

    Returns:
        0 when it succeeded, else :data:`FAILED_EXIT` (a body's own code is never handed on: its 3
        would read as the lock lost).
    """
    from personalscraper.core.event_bus import EventBus  # noqa: PLC0415 — only a worker that runs a body builds one

    job = request.asked_job
    if isinstance(job, MaintenanceJob):
        return _run_maintenance_action(config, request, job)
    body = SCHEDULED_JOBS[JobId(job.job)]
    code = FAILED_EXIT
    run_row = request_run_row(request.uid, trigger=request.trigger)
    # ``suppress`` is outermost: the row sees the failure and closes ``error`` before it is swallowed.
    with suppress(_JobFailed, _JobIncomplete, _JobReport), run_row(config, body.command) as recorder:
        bus = EventBus()
        # AN OPEN APPLICATION HEARS THE JOB: what it says would otherwise stay in this process, and its screens stale.
        with nullcontext() if body.streams_itself else _streaming(bus, config):
            result = body.run(config, settings, bus)
        # A job that deferred did not fail: the request settles as done, its row says ``incomplete``.
        failed = bool(result.code) and not result.incomplete
        code = FAILED_EXIT if failed else 0
        if recorder is not None and result.counts:
            status = OUTCOME_INCOMPLETE if result.incomplete else "error" if failed else "success"
            recorder.record_counts(result.counts, status=status)
        if not failed and result.error_code is not None:
            raise _JobReport(result)
        if result.incomplete:
            raise _JobIncomplete
        if failed:
            if result.error_code is not None:
                raise _JobFailed(
                    result.error or f"the job exited {result.code}",
                    code=result.error_code,
                    params=result.error_params,
                )
            raise _JobFailed(f"the job exited {result.code}", params={"code": result.code})
    return code


def _block_killed(request: RunRequest, context: TunnelRunContext, stop: WorkerKilled) -> int:
    """Block a killed request's tunnel ``step_error`` « killed » on the rung it was on.

    The kill may land between the taking of a lock and its release: the lock then names this live
    worker, and the block is refused by its own lock. The worker's own tunnel locks are released and
    the block tried again; a tunnel still on its way after that is left to the supervisor, which reads
    it and queues the request again rather than settle it ``killed``.

    Args:
        request: The killed request.
        context: Its tunnel's store, data directory and bus (no kernel is run).
        stop: What stopped it.

    Returns:
        :data:`KILLED_EXIT`.
    """
    from personalscraper.app.tunnels.model import (  # noqa: PLC0415 — the tunnels load only for a tunnel
        MOVING_STATES,
        TunnelId,
    )
    from personalscraper.app.tunnels.steps import block_failed_execution  # noqa: PLC0415

    job = request.tunnel_job
    tunnel_id = TunnelId(job.tunnel_id)
    by = killed_by(context.data_dir, request.uid)
    reason = StepReason(StepReasonCode.STOPPED, {} if by is None else {"by": by})
    blocked = block_failed_execution(tunnel_id, context, action=job.action, error=stop, reason=reason)
    if not blocked and release_tunnel_locks_of(os.getpid(), tunnel_locks_dir_for(context.data_dir)):
        blocked = block_failed_execution(tunnel_id, context, action=job.action, error=stop, reason=reason)
    tunnel = context.tunnels.get(tunnel_id)
    if not blocked and tunnel is not None and tunnel.state in MOVING_STATES:
        log.error("worker.tunnel_kill_unblocked", uid=request.uid, tunnel_id=job.tunnel_id, state=tunnel.state)
    else:
        log.warning("worker.tunnel_killed", uid=request.uid, tunnel_id=job.tunnel_id, blocked=blocked)
    return KILLED_EXIT


@contextmanager
def _open_acts(config: Config, settings: Settings) -> Iterator[HandActs]:
    """Open the application services an act is done with, as the web builds them, their events streamed.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.

    Yields:
        The acts.
    """
    from personalscraper.app.composition import build_app_services  # noqa: PLC0415 — loads the whole application
    from personalscraper.core.event_bus import EventBus  # noqa: PLC0415 — only a worker that runs a body builds one

    bus = EventBus()
    services = build_app_services(config, settings, event_bus=bus)
    try:
        with _streaming(bus, config):
            yield services.acts
    finally:
        services.close()


def act_body(opener: ActsOpener = _open_acts) -> ActBody:
    """Build the body that runs an act asked by hand, once its turn came.

    IT FIRES ONCE. ``started`` is recorded before anything may be touched, and what became of it right after: a
    worker that dies in between leaves an act said interrupted, never one run again.

    Args:
        opener: Opens what does it.

    Returns:
        The body: 0 for an act done, :data:`FAILED_EXIT` for one kept or refused, :data:`HELD_EXIT` for one
        something still holds.
    """

    def run_act(config: Config, settings: Settings, request: RunRequest, store: AppStore) -> int:
        """Run one act request.

        Args:
            config: Loaded configuration.
            settings: Loaded settings.
            request: The request.
            store: The environment's ``app.db``.

        Returns:
            The exit code.

        Raises:
            RuntimeError: Its beginning could not be recorded: nothing is touched.
        """
        from personalscraper.app.acts.service import ActHeld  # noqa: PLC0415 — the acts load only for an act

        def begin() -> None:
            """Record that the act begins, before it touches anything."""
            if not store.runs.record_outcome(request.uid, ActEnd(ActResult.STARTED).to_json()):
                raise RuntimeError(f"act {request.uid} is no longer running")

        with opener(config, settings) as acts:
            try:
                end = acts.perform(request, begin)
            except ActHeld:
                store.runs.record_outcome(request.uid, None)
                return HELD_EXIT
            # SAID BEFORE PLEX IS WAITED FOR: what was asked is done, whatever its scan takes.
            store.runs.record_outcome(request.uid, replace(end, ended_at=time.time()).to_json())
            acts.say_ended(request)
            log.info("worker.act_ended", uid=request.uid, result=end.result, reason=end.code)
            acts.wait_for_plex()
        return 0 if end.result is ActResult.DONE else FAILED_EXIT

    return run_act


@dataclass(frozen=True)
class Bodies:
    """What the worker runs for each kind of request; today's bodies by default.

    Attributes:
        pipeline: Runs a pipeline request.
        rescrape: Runs an item rescrape request.
        acquisition: Runs an acquisition request's pass in-process.
        tunnel: Runs a tunnel request through the rung runner.
        maintenance: Runs a maintenance write's command.
        job: Runs a scheduled job, or a dry or read-only maintenance action.
        act: Runs an act asked by hand, once its turn came.
        cross_seed: Runs what a cross-seed request's act asks.
    """

    pipeline: Body = field(default=_run_pipeline)
    rescrape: Body = field(default=_run_rescrape)
    acquisition: Body = field(default_factory=acquisition_body)
    tunnel: TunnelBody = field(default_factory=tunnel_body)
    maintenance: MaintenanceBody = field(default=_run_maintenance)
    job: Body = field(default=_run_job)
    act: ActBody = field(default_factory=lambda: act_body())
    cross_seed: CrossSeedBody = field(
        default_factory=lambda: cross_seed_body(partial(open_cross_seed, streaming=_streaming))
    )


class _RequestRunRecorder:
    """Writes a numeric result on a request's ``pipeline_run`` row (fail-soft, like the writer)."""

    def __init__(self, writer: PipelineRunWriter, uid: RunUid, command: str) -> None:
        """Bind the recorder to the row.

        Args:
            writer: The library store's run writer.
            uid: The row's uid (the request's).
            command: The command the row is recorded under.
        """
        self._writer = writer
        self._uid = uid
        self._command = command
        self._started_at = time.time()

    def record_counts(
        self,
        counts: dict[str, int],
        *,
        step: str | None = None,
        status: str = "success",
        wanted_ids: Sequence[int] = (),
        reasons: Sequence[StepReason] = (),
    ) -> None:
        """Append the result as one ``steps_json`` entry, timed from the entry before it.

        Args:
            counts: The counters to record.
            step: The entry's name; the row's command when ``None``.
            status: The entry's outcome.
            wanted_ids: The wanted rows a detection opened.
            reasons: Why what failed did, or what the pass has to say; none is said by leaving them out.
        """
        started_at, self._started_at = self._started_at, time.time()
        self._writer.update_step(
            self._uid,
            step or self._command,
            started_at,
            self._started_at,
            status,
            counts=counts,
            reason_codes=list(reasons) or None,
            wanted_ids=wanted_ids,
        )


class _RequestRowFactory(Protocol):
    """A :class:`~personalscraper.app.supervisor.execution.RunRowFactory` whose recorder can name an entry."""

    def __call__(self, config: Config, command: str) -> AbstractContextManager[_RequestRunRecorder | None]:
        """Open the row of *command*.

        Args:
            config: Loaded configuration.
            command: The command the row is recorded under.

        Returns:
            The row's context.
        """
        ...


def _follow_options(job: AcquisitionJob) -> str | None:
    """The ``options_json`` of a pass's row: the follow it was asked for, as v0's runner writes it.

    A scheduled pass of the same command names none: that is how the two are told apart.

    Args:
        job: The pass.

    Returns:
        The follow's scope string; ``{"scope": "own"}`` for a check held to one account's follows, which is no
        check of every follow and names no account; ``None`` for a pass over the whole queue.
    """
    if job.account is not None:
        return own_check_options_json()
    if job.followed_id is None:
        return None
    scope = grab_options_json if job.kind is JobKind.GRAB else prime_options_json
    return scope(job.followed_id)


def request_run_row(
    uid: RunUid, *, trigger: RunTrigger = RunTrigger.WEB, options_json: str | None = None
) -> _RequestRowFactory:
    """The ``pipeline_run`` row factory of a rescrape or a pass run by the worker: its row, under the request's uid.

    The CLI's row factory cannot serve here: with ``PERSONALSCRAPER_RUN_UID`` set it believes a web
    runner reserved and finalizes the row, and writes neither. The worker has no such runner, so it
    owns the row: inserted ``maintenance`` under the uid, finalized ``success``, or ``error`` when an
    exception leaves the block (the rescrape raises one on failure precisely so), with the code the
    interface words it by (:func:`_failure_code`); a job that only deferred closes ``incomplete``.

    Args:
        uid: The request's uid, the row's.
        trigger: The request's trigger, the row's.
        options_json: What the row says it was asked; ``None`` when it says nothing.

    Returns:
        A factory with the shape ``rescrape_item`` expects (:data:`RunRowFactory`).
    """

    @contextmanager
    def run_row(config: Config, command: str) -> Iterator[_RequestRunRecorder | None]:
        """Open the row of *command* under the request's uid; finalize it on exit.

        Args:
            config: Loaded configuration (``app_db_path`` hosts the row).
            command: The command the row is recorded under.

        Yields:
            The recorder.

        Raises:
            BaseException: Whatever the block raised, after the row is finalized ``error``.
        """
        writer = PipelineRunWriter(config.app_db_path)
        writer.insert(
            uid,
            trigger=trigger.value,
            dry_run=False,
            pid=os.getpid(),
            kind="maintenance",
            command=command,
            options_json=options_json,
            if_absent=True,
        )
        try:
            yield _RequestRunRecorder(writer, uid, command)
        except _JobReport as report:
            said = report.result
            writer.finalize(
                uid,
                OUTCOME_WARNED if said.warned else OUTCOME_INCOMPLETE if said.incomplete else "success",
                error=said.error,
                error_code=said.error_code,
                error_params=said.error_params,
            )
            raise
        except _JobIncomplete:
            writer.finalize(uid, OUTCOME_INCOMPLETE)
            raise
        except BaseException as exc:
            error_code, error_params = _failure_code(exc)
            writer.finalize(
                uid,
                "error",
                error=str(exc) or type(exc).__name__,
                error_code=error_code,
                error_params=error_params,
            )
            raise
        writer.finalize(uid, "success")

    return run_row


class _Heartbeat:
    """A daemon thread writing the request's ``heartbeat_at`` every interval while the body runs."""

    def __init__(self, store: AppStore, uid: RunUid, interval_s: float, clock: Callable[[], float]) -> None:
        """Prepare the thread; nothing runs until the block is entered.

        Args:
            store: The environment's ``app.db``.
            uid: The request.
            interval_s: Seconds between two heartbeats.
            clock: The epoch clock.
        """
        self._store = store
        self._uid = uid
        self._interval_s = interval_s
        self._clock = clock
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._beat, name="worker-heartbeat", daemon=True)

    def _beat(self) -> None:
        """Write a heartbeat each interval until stopped; a failed write is logged, never fatal."""
        while not self._stopped.wait(self._interval_s):
            try:
                self._store.runs.touch_heartbeat(self._uid, self._clock())
            except Exception:  # a missed beat must never stop the run it reports on
                log.warning("worker.heartbeat_failed", uid=self._uid, exc_info=True)

    def __enter__(self) -> None:
        """Start beating."""
        self._thread.start()

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        """Stop beating and wait for the thread.

        Args:
            exc_type: The exception type leaving the block, if any.
            exc: The exception, if any.
            tb: Its traceback, if any.
        """
        self._stopped.set()
        self._thread.join()


def run_request(
    uid: RunUid,
    *,
    config: Config,
    settings: Settings,
    store: AppStore,
    bodies: Bodies | None = None,
    heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
    clock: Callable[[], float] = time.time,
) -> int:
    """Run request *uid*, beating its heartbeat, and return the exit code.

    A pipeline-lane request (a run, a rescrape, a maintenance write) runs under its admission, and checks
    the item locks once: an acquisition pass, a job and a cross-seed check none, a tunnel takes its own
    lock in the rung runner.

    Args:
        uid: The request.
        config: Loaded configuration.
        settings: Loaded settings.
        store: The environment's ``app.db``.
        bodies: What runs each kind; today's bodies when ``None``.
        heartbeat_interval_s: Seconds between two heartbeats.
        clock: The epoch clock of the heartbeats.

    Returns:
        The body's exit code; :data:`HELD_EXIT` when an item lock is live at the start of a pipeline-lane
        request (nothing ran; never for an acquisition request, a job or a cross-seed, which check none), or a
        tunnel's lock is held;
        :data:`FAILED_EXIT` when the request is unknown, not ``running`` (the supervisor saves
        the admission before it starts the worker, so any other state means it did not admit
        this run), or the body raised.
    """
    bodies = bodies if bodies is not None else Bodies()
    request = store.runs.get(uid)
    if request is None:
        log.error("worker.request_unknown", uid=uid)
        return FAILED_EXIT
    if request.state is not RequestState.RUNNING:
        log.error("worker.request_not_running", uid=uid, state=request.state)
        return FAILED_EXIT
    if request.kind is not RunKind.TUNNEL:
        # Only a tunnel worker tells a kill from the machine's SIGTERM: any other dies of it, as it always did.
        _HELD.release()
    data_dir = config.paths.data_dir
    if request.kind.lane is Lane.PIPELINE and (held := hold.held_item(data_dir)) is not None:
        log.warning("worker.items_held", uid=uid, held=held)
        return HELD_EXIT
    log.info("worker.started", uid=uid, kind=request.kind, pid=os.getpid())
    try:
        with _Heartbeat(store, uid, heartbeat_interval_s, clock):
            try:
                code = _run_body(bodies, config, settings, request, store)
            except PassRefused as refused:
                # A KNOWN OBSTACLE IS NO CRASH: named in the row and here, without the trace of a breakdown.
                log.error("worker.refused", uid=uid, kind=request.kind, code=refused.code, error=str(refused))
                code = FAILED_EXIT
            except Exception:
                log.exception("worker.failed", uid=uid, kind=request.kind)
                code = FAILED_EXIT
    finally:
        # The mark is this run's: a request queued again is never stopped by an old kill.
        kill_mark(data_dir, uid).unlink(missing_ok=True)
    log.info("worker.ended", uid=uid, kind=request.kind, code=code)
    _tell_scheduled_outcome(config, settings, request, code)
    return code


def _scheduled_job_id(request: RunRequest) -> str | None:
    """The schedule's job a request runs, when a cadence asked it.

    Args:
        request: The request.

    Returns:
        The job's id as the schedulers name it; ``None`` for a request a person or another act asked, and
        for a kind the schedule never asks.
    """
    if request.trigger is not RunTrigger.SCHEDULE:
        return None
    if request.kind is RunKind.ACQUISITION:
        return PASS_COMMANDS[request.job.kind]
    if request.kind is RunKind.JOB and isinstance(request.asked_job, ScheduledJob):
        return request.asked_job.job
    return None


def _tell_scheduled_outcome(config: Config, settings: Settings, request: RunRequest, code: int) -> None:
    """Push that a scheduled job failed, or let its next failure be pushed once it succeeded.

    A SCHEDULED JOB THAT FAILS SAYS SO (preprod reading of 2026-12-25): the pipeline-failed push was sent on a
    step error of the batch pipeline alone, so a search, a detection or a health check that died was said by
    no push. A run a person launched is watched on its own screen and pushes nothing. The health check that
    FOUND anomalies pushed its own findings and is no failure of the job: only a check that died is one.

    Never raises: the job's outcome is settled, and its push is a side signal.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        request: The request that ran.
        code: Its exit code.
    """
    if code == HELD_EXIT:
        return
    job: str | None = None
    try:
        # Inside the guard: naming the job parses the request's options, which a malformed request fails.
        job = _scheduled_job_id(request)
        if job is None:
            return
        from personalscraper.app.notifications.wiring import push_job_failed, rearm_job_failed  # noqa: PLC0415

        if code == 0:
            rearm_job_failed(config, job)
        elif (cause := _stored_error_code(config, request.uid)) != RunErrorCode.HEALTH_ANOMALIES.value:
            push_job_failed(config, settings, job, client_down=cause == RunErrorCode.TORRENT_CLIENT_UNREAD.value)
    except Exception:
        log.warning("worker.scheduled_outcome_not_told", uid=request.uid, job=job, exc_info=True)


def _stored_error_code(config: Config, uid: RunUid) -> str | None:
    """The code the run's row closed under.

    Args:
        config: Loaded configuration (``app_db_path`` hosts the row).
        uid: The run.

    Returns:
        The stored code; ``None`` for no row, no code, or a history that cannot be read.
    """
    from personalscraper.app.history.run_reader import RunHistoryIndex  # noqa: PLC0415

    try:
        with RunHistoryIndex(config.app_db_path).reader() as reader:
            row = reader.run(uid)
    except Exception:  # noqa: BLE001 — the history unread: the failure is pushed, a push too many beats a silence
        return None
    return None if row is None else row.error_code


def _run_body(bodies: Bodies, config: Config, settings: Settings, request: RunRequest, store: AppStore) -> int:
    """Run the body of *request*'s kind.

    Args:
        bodies: What runs each kind.
        config: Loaded configuration.
        settings: Loaded settings.
        request: The running request.
        store: The environment's ``app.db`` (a tunnel's state is there, and a cross-seed's title ids).

    Returns:
        The body's exit code.

    Raises:
        KeyError: A kind with no body: it is never run by another kind's.
    """
    if request.kind is RunKind.TUNNEL:
        return bodies.tunnel(config, settings, request, store)
    if request.kind is RunKind.CROSS_SEED:
        return bodies.cross_seed(config, settings, request, store)
    if request.kind is RunKind.ACT:
        return bodies.act(config, settings, request, store)
    if request.kind is RunKind.MAINTENANCE:
        return bodies.maintenance(config, settings, request, store)
    by_kind = {
        RunKind.PIPELINE: bodies.pipeline,
        RunKind.RESCRAPE: bodies.rescrape,
        RunKind.ACQUISITION: bodies.acquisition,
        RunKind.JOB: bodies.job,
    }
    return by_kind[request.kind](config, settings, request)


def main() -> int:
    """Run the request named by ``PERSONALSCRAPER_RUN_UID``; the entry point of ``python -m``.

    A SIGTERM is held from the first instant (:func:`hold_sigterm`); one no kill asked that unwound a
    tunnel's body ends the worker by the signal's default action, once its store is closed.

    Returns:
        The exit code (see :func:`_main`).
    """
    hold_sigterm()
    try:
        return _main()
    except WorkerTerminated:
        _die_of_sigterm()
        return FAILED_EXIT  # never reached by a real worker: the signal's default action ends it
    finally:
        _HELD.let_go()


def _main() -> int:
    """Run the request named by ``PERSONALSCRAPER_RUN_UID``, its SIGTERM held.

    Returns:
        The exit code (see :func:`run_request`); :data:`FAILED_EXIT` with no uid; :data:`SETTINGS_EXIT` with no
        configuration it can read, or a prod without its ``production_scope``.
    """
    raw_uid = os.environ.get(RUN_UID_ENV)
    if not raw_uid:
        log.error("worker.uid_missing", variable=RUN_UID_ENV)
        return FAILED_EXIT
    uid = RunUid(raw_uid)
    configure_logging()
    try:
        config = load_config()
        settings = get_settings()
    except Exception:
        log.exception("worker.config_load_failed", uid=uid)
        return SETTINGS_EXIT
    try:
        # The files are read again at each start: they may have lost the scope since the supervisor's.
        assert_prod_scoped(config)
    except EnvironmentIsolationError as exc:
        log.error("worker.unscoped_client", uid=uid, error=str(exc))
        return SETTINGS_EXIT
    store = build_app_store(config)
    try:
        return run_request(uid, config=config, settings=settings, store=store)
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())

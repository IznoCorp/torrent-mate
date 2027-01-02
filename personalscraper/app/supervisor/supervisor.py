"""The ``Supervisor``: the one process per environment that starts asked runs, under its lease.

One loop, two cadences (:meth:`Supervisor.run`):

- **Admission**, every :data:`ADMISSION_INTERVAL_S` (:meth:`Supervisor.tick_admission`): hold the
  lease (claim it, or renew it); settle the requests whose worker ended (its exit code, for a worker
  this process started), is gone (an adopted worker's pid no longer runs) or went silent (a stale
  heartbeat): the outcome of its ``pipeline_run`` row, else ``interrupted`` — or back to the queue
  for a gone worker that never beat and left no row (it found an item held and exited 3). A tunnel request
  writes no row: a gone or signal-killed tunnel worker is settled from its tunnel in ``app.db``,
  ``success`` once the tunnel is done, blocked or closed, back to the queue while it is still on its
  way (it resumes from its persisted rung); a tunnel worker the pause stopped at a rung boundary goes
  back to the queue ``paused``, one ``killPipeline`` stopped settles ``killed`` once its tunnel is blocked
  (still on its way, the block refused, it goes back to the queue, never lost); announce the
  requests seen for the first time; then, in each lane (``Lane``), while the lane has room, start its
  head — the pipeline lane's unless ``pipeline.pause`` is present or an item lock (a scrape resolve's,
  a tunnel's, a deletion's library folder) is live, the head then recording why it waits. The acquisition
  lane takes neither: one acquisition request runs beside the one pipeline
  request, so a grab never waits behind a whole run. The tunnel lane (K4b) admits up to
  ``pipeline.tunnels.max_parallel`` tunnels, and none while ``pipeline.tunnels.enabled`` is false; it
  pauses and waits on a running writer as the pipeline lane does, and the two lanes exclude each
  other: no tunnel starts while a pipeline-lane request waits or runs (O-13 A: the waiting one runs
  once the running tunnels end), and no pipeline-lane request starts while a tunnel runs (its worker
  would find the tunnel's lock held). The jobs lane (K8) takes no lock and does not
  pause: two requests at once, at most one heavy job, never two identical ones. The cross-seed lane
  (K6) takes no lock and does not pause either: one at a time, a hand search first, then a
  completion's, then the schedule's, and none while the day's searches are spent (every request still
  queued then waits ``quota_spent``; a worker that finds them spent after its admission goes back to the
  queue). The acts lane holds the acts asked by hand while something held what they touch: admitted before the
  pipeline lane's head so a waiting run never delays them, one at a time, never beside a writer nor before the
  tunnel or the folder it waits for is free. A maintenance write is
  a pipeline-lane request and follows its rules. The admission is saved BEFORE the worker is
  started, so a crash in between leaves a running request that goes stale, never a worker on a queued one.
  A worker that died without finishing (killed by a signal, or found gone) finalized nothing: its
  request settled, its ``pipeline_run`` row still ``running`` is closed ``killed``. A ``running`` row no
  running request holds, whose process is gone, is closed ``killed`` too, at its last sign of life: once
  a minute, the first sweep with the lease (P25 D-1).
- **The schedules**, after each admission (:meth:`Supervisor.tick_schedules`): the scheduler asks of
  the queue each job whose boundary passed (K8, ``app.schedulers.scheduler``); nothing while
  ``schedules.enabled`` is false.
- **The watcher**, every ``watch.poll_interval_s`` (:meth:`Supervisor.tick_watcher`): today's poll and
  decision engine, unchanged, behind the :class:`WatcherHalf` port; a ``FIRE_RUN`` becomes an ask of
  the run service instead of a spawned ``run``, and the input's « pipeline lock held » becomes « a
  request is queued or running », so a requeue keeps its meaning. An ask that is not taken (refused,
  or raising) restores the state the decision started from, so the trigger fires again. A
  ``FIRE_CROSS_SEED`` asks each completion of the cross-seed lane through the same port: the loop never
  waits for a check. The lease is renewed from a thread while the tick runs (a poll can outlast its TTL). With
  ``pipeline.tunnels.enabled`` the arrival watch (:class:`Arrivals`, K4b DESIGN § 2.4) replaces only
  the batch trigger: a tunnel per release on its own completion, under the same ``watch.enabled`` and
  ``watcher.paused``, while the watcher's cycle still asks its cross-seed and publishes what it waits
  for, its completion and safety-net runs never asked (a manual poke still is, and is swept); and a
  pipeline run asked (``runPipeline``, CLI ``run``) is answered at the next admission tick by one
  arrival sweep, settled at once, never a batch run (O-7 A) — a dry run stays the batch's preview,
  which moves nothing. The cycle's poll also leaves one batched ``DownloadRates`` event (K5 E10) when
  torrents are moving bytes, built from the listings it already made.
- **The components**, handed to a thread (:meth:`Supervisor.tick_components`): the other PM2 services
  of the site and the dependencies are looked at when due (K8 DESIGN § 2.5), never waited for.
- **The lifts**, on the watcher's cadence while ``pipeline.tunnels.enabled`` (:meth:`Supervisor.tick_lifts`):
  the lift watch probes each external cause blocking a tunnel once, and resumes the tunnels the
  lifted ones held (K4b P9) — the lease kept meanwhile, as for the watcher.

Only the lease's holder admits, schedules or watches: a second supervisor idles until the lease lapses, or
until its holder is gone from this machine. Workers are detached and outlive the supervisor; a
restarted one adopts the running requests and judges them by their heartbeat.
"""

from __future__ import annotations

import dataclasses
import errno
import json
import os
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.acquire.download_readings import READ_EVERY_S
from personalscraper.acquire.events import DownloadRates
from personalscraper.acquire.store import build_acquire_store
from personalscraper.acquire.watcher import WatcherDecision, WatcherInput, WatcherOutput, WatcherService, WatcherState
from personalscraper.app.configuration.switches import LiveSwitches
from personalscraper.app.errors import AppForbidden
from personalscraper.app.history.passages import record_left_passages, record_passage
from personalscraper.app.notifications.push_memory import component_entry, push_memory_of
from personalscraper.app.schedulers.jobs import JOBS, rwk_gates
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.acquisition_execution import PASS_COMMANDS
from personalscraper.app.supervisor.act_end import ActEnd, ActResult
from personalscraper.app.supervisor.admission import WritingLanes
from personalscraper.app.supervisor.events import RunAdmitted, RunQueued, RunSettled
from personalscraper.app.supervisor.launcher import (
    HELD_EXIT,
    KILLED_EXIT,
    NOT_RUN_EXIT,
    PAUSED_EXIT,
    QUOTA_SPENT_EXIT,
    SETTINGS_EXIT,
    WorkerLauncher,
)
from personalscraper.app.supervisor.model import (
    ANSWERS_PLEX,
    LEASE_TTL_S,
    ActVerb,
    JobKind,
    Lane,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    ScheduledJob,
    Settlement,
    WaitReason,
)
from personalscraper.app.supervisor.sweeps import record_sweep
from personalscraper.app.system.components import SUPERVISOR
from personalscraper.app.tunnels.model import MOVING_STATES, TunnelId
from personalscraper.conf.environment import current_environment
from personalscraper.core.run_history_port import RunHistoryUnavailable
from personalscraper.lock import (
    is_index_held,
    is_library_folder_held,
    is_tunnel_lock_held,
    tunnel_locks_dir_for,
)
from personalscraper.logger import get_logger
from personalscraper.pipeline_history import PipelineRunWriter
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.run_reaper import pid_alive

if TYPE_CHECKING:
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.services import AppServices
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.ids import RunUid
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.app.tunnels.lifts import LiftProbes, LiftWatch
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.supervisor.supervisor")

#: Seconds between two admission ticks.
ADMISSION_INTERVAL_S: Final = 2.0

#: Seconds between two sweeps of the history for the ``running`` rows a gone process left, no request
#: holding them (P25 D-1): the first comes with the lease, then one a minute.
ORPHAN_SWEEP_INTERVAL_S: Final = 60.0

#: Seconds between two renewals of the lease while a watcher tick runs: a third of its TTL, so two
#: renewals may fail before it lapses.
LEASE_KEEP_INTERVAL_S: Final = LEASE_TTL_S / 3

#: Consecutive unreadable reads of a silent request's ``pipeline_run`` row before it is settled
#: ``interrupted`` anyway: thirty admission ticks, each read waiting out the store's 5 s busy
#: timeout, are minutes — longer than any writer holds ``library.db``, so the store is broken, not
#: busy, and the one running request must not block the queue for good.
MAX_UNREADABLE_ROW_READS: Final = 30

#: Consecutive failures of one kind of tick after which the loop stops, so PM2 restarts the
#: process: thirty admission ticks are a minute (one lease TTL) — longer than any transient lock of
#: ``app.db`` (its busy timeout is seconds), short enough that a wedged queue is restarted, not
#: left silent.
MAX_CONSECUTIVE_TICK_FAILURES: Final = 30

#: Attempts to start a request's worker that fail for a transient cause before it is abandoned
#: (about ten seconds of admission ticks: an fd or memory shortage that lasts longer is not brief).
MAX_WORKER_START_ATTEMPTS: Final = 5

#: How long a tunnel whose worker starts and ends before its work is tried again by itself, before it is blocked by
#: hand with its reason: settings being edited or synchronised are whole again within minutes, broken ones are not.
FAILED_START_PATIENCE_S: Final = 3600.0

#: The wait before the next try: it doubles from the first to the last of these.
FAILED_START_WAITS_S: Final = (2.0, 300.0)

#: How many requests of the jobs lane run at once: a long index never delays the hourly passes.
JOBS_ROOM: Final = 2

#: The ``errno`` of a start failure that may pass (a resource shortage): the head is retried.
_TRANSIENT_START_ERRNOS: Final = frozenset({errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.EAGAIN})

#: A ``pipeline_run`` outcome that tells how a silent worker's run ended.
_ROW_SETTLEMENTS: Final[dict[str, Settlement]] = {
    "success": Settlement.SUCCESS,
    "error": Settlement.ERROR,
    "killed": Settlement.KILLED,
    # A run that deferred ended and did not fail: its request is done.
    "incomplete": Settlement.SUCCESS,
    # A check that found something ran to its end.
    "warned": Settlement.SUCCESS,
}


class SupervisorWedged(RuntimeError):
    """A tick failed :data:`MAX_CONSECUTIVE_TICK_FAILURES` times in a row: the process must restart."""


class _LeaseKeeper:
    """A daemon thread renewing the lease every interval while one long tick holds the loop."""

    def __init__(self, renew: Callable[[], bool], interval_s: float) -> None:
        """Prepare the thread; nothing runs until the block is entered.

        Args:
            renew: Renews the lease; ``False`` when it is no longer this supervisor's.
            interval_s: Seconds between two renewals.
        """
        self._renew = renew
        self._interval_s = interval_s
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._keep, name="supervisor-lease-keeper", daemon=True)

    def _keep(self) -> None:
        """Renew each interval until stopped; a lost lease ends the thread, a failed renewal is retried."""
        while not self._stopped.wait(self._interval_s):
            try:
                if not self._renew():
                    # Taken over: the next admission tick's renewal fails too and stops admitting.
                    log.warning("supervisor.lease_keep_lost")
                    return
            except Exception:  # a missed renewal is retried; two may fail within the TTL
                log.warning("supervisor.lease_keep_failed", exc_info=True)

    @contextmanager
    def running(self) -> Iterator[None]:
        """Renew from the thread for the block's duration, then stop it and wait for it.

        Yields:
            Nothing.
        """
        self._thread.start()
        try:
            yield
        finally:
            self._stopped.set()
            self._thread.join()


class WatcherHalf(Protocol):
    """What the supervisor asks of today's watcher: its poll, its cross-seed and its persisted state.

    Implemented by the CLI, the poll and the state over :mod:`~personalscraper.app.supervisor.watching`,
    so the supervisor never imports the command layer. ``cross_seed`` is the seam where the cross-seed
    leaves the watcher for its own queue: it asks and returns.
    """

    def restore(self, state: WatcherState) -> None:
        """Write the stored last successful run into a fresh state.

        Args:
            state: The state, mutated in place.
        """
        ...

    def poll(self) -> WatcherInput | None:
        """Gather one cycle's input from the disk and the torrent client.

        Returns:
            The input, or ``None`` when the cycle must be skipped (unreadable tracker, client error).
        """
        ...

    def cross_seed(self, out: WatcherOutput, state: WatcherState) -> WatcherState:
        """Ask the cross-seed of each hash of a ``FIRE_CROSS_SEED`` decision, without waiting for it.

        Args:
            out: The decision.
            state: The current state.

        Returns:
            The state, a hash whose ask was not taken left to the next cycle.
        """
        ...

    def record_success(self, now: float) -> None:
        """Store the epoch of a successful run (the safety net paces on it).

        Args:
            now: The epoch.
        """
        ...


class Arrivals(Protocol):
    """The arrival watch (``app.tunnels.arrivals.ArrivalWatch``): a tunnel per release arrived."""

    def tick(self, client: TorrentLister | None, now: float) -> tuple[TunnelId, ...]:
        """Open a tunnel for each release arrived, and ask its start.

        Args:
            client: The torrent client; ``None`` when there is none.
            now: The tick's epoch.

        Returns:
            The tunnels opened.
        """
        ...


class Schedules(Protocol):
    """The scheduler (``app.schedulers.scheduler.Scheduler``): the scheduled jobs asked at their times."""

    def tick(self, now: float) -> None:
        """Ask every job whose boundary passed.

        Args:
            now: The tick's epoch.
        """
        ...


class Looks(Protocol):
    """The component looks (``app.system.components.SupervisorLooks``)."""

    def tick(self, now: float) -> None:
        """Start the looks that are due, without waiting for them.

        Args:
            now: The tick's epoch.
        """
        ...

    def close(self) -> None:
        """Wait a moment for the looks in flight."""
        ...


class DecisionEngine(Protocol):
    """The watcher's decision engine (:class:`WatcherService`)."""

    def evaluate(self, inp: WatcherInput, state: WatcherState) -> WatcherOutput:
        """Decide one cycle.

        Args:
            inp: The cycle's input.
            state: The state carried forward.

        Returns:
            The decision and the new state.
        """
        ...


def _heavy(request: RunRequest) -> bool:
    """Whether a jobs-lane request writes the index for a long time.

    Args:
        request: The request.

    Returns:
        ``True`` for a scheduled job the catalogue marks heavy.
    """
    job = request.asked_job
    return isinstance(job, ScheduledJob) and any(spec.heavy and spec.id == job.job for spec in JOBS.values())


def _settlement_of(code: int) -> Settlement:
    """How a worker's exit code settles its request (``HELD_EXIT`` excepted: it is re-queued).

    Args:
        code: The exit code; negative when a signal killed the worker.

    Returns:
        ``success`` for 0, ``killed`` for a signal, ``error`` otherwise (1, and 2: the trailers abort).
    """
    if code == 0:
        return Settlement.SUCCESS
    if code < 0:
        return Settlement.KILLED
    return Settlement.ERROR


@dataclass(frozen=True)
class _FailedStart:
    """The tries of a tunnel's request whose workers ended before their work.

    Attributes:
        since: When the first one ended.
        attempts: How many did.
        next_at: When the next one may start.
    """

    since: float
    attempts: int
    next_at: float


class Supervisor:
    """Holds the lease, admits each lane within its bound, settles its workers, and watches."""

    def __init__(
        self,
        *,
        store: AppStore,
        runs: RunService,
        system_actor: Callable[[], Actor],
        event_bus: EventBus,
        config: Config,
        launcher: WorkerLauncher,
        watcher: WatcherHalf | None = None,
        watcher_service: DecisionEngine | None = None,
        arrivals: Arrivals | None = None,
        torrent_client: TorrentLister | None = None,
        clock: Callable[[], float] = time.time,
        pid: int | None = None,
        host: str | None = None,
        pid_alive: Callable[[int], bool] = pid_alive,
        lifts: LiftWatch | None = None,
        lift_probes: LiftProbes | None = None,
        scheduler: Schedules | None = None,
    ) -> None:
        """Build the supervisor; nothing is claimed until the first tick.

        Args:
            store: The environment's ``app.db``.
            runs: The run service the watcher asks through.
            system_actor: The actor the watcher's asks are made as.
            event_bus: Where the supervisor's events are published.
            config: Loaded configuration (data directory, library store, watch settings).
            launcher: Starts the workers.
            watcher: The watcher half; ``None`` when there is no torrent client (admission alone).
            watcher_service: The decision engine; :class:`WatcherService` over ``config.watch`` when ``None``.
            arrivals: The arrival watch, ticked in place of the watcher's batch trigger when the tunnels
                are on; ``None`` keeps the batch path whatever the configuration.
            torrent_client: The client the arrival watch reads; ``None`` when there is none.
            clock: The epoch clock.
            pid: This process's id, the lease's holder; ``os.getpid()`` when ``None``.
            host: This machine; ``socket.gethostname()`` when ``None``.
            pid_alive: Whether a process id names a live process of this machine.
            lifts: The lift watch of the blocked tunnels; ``None`` probes nothing.
            lift_probes: The probes it is handed each cycle; ``None`` probes nothing.
            scheduler: The scheduled jobs' scheduler; ``None`` schedules nothing.
        """
        self._store = store
        self._runs = runs
        self._system_actor = system_actor
        self._bus = event_bus
        self._config = config
        self._launcher = launcher
        self._watcher = watcher
        self._arrivals = arrivals
        self._tunnel_ended = False
        # True as it starts: what the process before it said may stand on a screen.
        self._rates_said = True
        self._torrent_client = torrent_client
        self._engine: DecisionEngine = (
            watcher_service
            if watcher_service is not None
            else WatcherService(config.watch, scoped=config.torrent.active_scope() is not None)
        )
        self._clock = clock
        self._pid = pid if pid is not None else os.getpid()
        self._host = host if host is not None else socket.gethostname()
        self._pid_alive = pid_alive
        self._lanes = WritingLanes(
            store=store,
            data_dir=config.paths.data_dir,
            tunnels=config.pipeline.tunnels,
            clock=clock,
            pid_alive=pid_alive,
            host=self._host,
        )
        self._lifts = lifts
        self._lift_probes = lift_probes
        self._connection_watch: Callable[[float], None] | None = None
        self._download_reader: Callable[[float], None] | None = None
        self._to_handle_watch: Callable[[float], None] | None = None
        self._tell_arrivals: Callable[[float], None] | None = None
        self._tell_morning: Callable[[float], None] | None = None
        self._end_left_asks: Callable[[], object] | None = None
        self._tell_index: Callable[[], object] | None = None
        self._scheduler = scheduler
        self._cross_seed_quota_spent: Callable[[], bool] | None = None
        self._components: Looks | None = None
        self._holding = False
        self._held_logged = False
        self._seen: set[str] = set()
        self._start_failures: dict[str, int] = {}
        self._failed_starts: dict[str, _FailedStart] = {}
        self._unreadable_reads: dict[str, int] = {}
        self._child_outlives_logged: set[str] = set()
        self._next_orphan_sweep = 0.0
        self.watcher_state = WatcherState()
        if watcher is not None:
            watcher.restore(self.watcher_state)

    @classmethod
    def from_services(
        cls,
        services: AppServices,
        config: Config,
        launcher: WorkerLauncher,
        *,
        watcher: WatcherHalf | None,
        torrent_client: TorrentLister | None = None,
        lifts: LiftWatch | None = None,
        lift_probes: LiftProbes | None = None,
    ) -> Supervisor:
        """Build the supervisor over a process's application services, its arrival watch and scheduler with it.

        Args:
            services: The process's services (its ``app.db``, run, tunnel services, credentials and bus).
            config: Loaded configuration.
            launcher: Starts the workers.
            watcher: The watcher half, or ``None``.
            torrent_client: The torrent client the arrival watch reads, or ``None``.
            lifts: The lift watch, or ``None``.
            lift_probes: Its probes, or ``None``.

        Returns:
            The supervisor.
        """
        from personalscraper.app.jobs.seed_sweep import awaits_comparison  # noqa: PLC0415 — as below
        from personalscraper.app.jobs.suggestions import lacks_first_fill  # noqa: PLC0415 — a job body, loaded late
        from personalscraper.app.schedulers.scheduler import LiveSchedules, Scheduler  # noqa: PLC0415
        from personalscraper.app.tunnels.arrivals import ArrivalWatch  # noqa: PLC0415 — the tunnels load here only
        from personalscraper.conf.loader import resolve_config_path  # noqa: PLC0415 — tests patch it at its source
        from personalscraper.conf.models.schedules import JobId  # noqa: PLC0415

        arrivals = ArrivalWatch.for_environment(
            config,
            store=services.app_store,
            service=services.tunnels.tunnels,
            actor=services.credentials.system_actor,
        )
        switches = LiveSwitches(resolve_config_path(), config)
        scheduler = Scheduler(
            store=services.app_store,
            runs=services.runs,
            system_actor=services.credentials.system_actor,
            schedules=LiveSchedules(resolve_config_path(), config.schedules),
            environment=current_environment(),
            # The library's lists read English until the job has run once, and a card whose title waits names its
            # medium otherwise than its sheet: a deployment asks the job at its start.
            first_fills={
                JobId.SUGGESTIONS_REFRESH: partial(lacks_first_fill, config),
                # A store put back from a backup refuses every deletion until the client was read against it.
                JobId.SEED_SWEEP: partial(awaits_comparison, config),
            },
            # RWK is not even asked while it is off: nothing is queued, nothing is recorded.
            gates=rwk_gates(switches.read),
        )
        return cls(
            store=services.app_store,
            runs=services.runs,
            system_actor=services.credentials.system_actor,
            event_bus=services.event_bus,
            config=config,
            launcher=launcher,
            watcher=watcher,
            arrivals=arrivals,
            torrent_client=torrent_client,
            lifts=lifts,
            lift_probes=lift_probes,
            scheduler=scheduler,
        )

    def attach_components(self, looks: Looks) -> None:
        """Give the supervisor the component looks its loop ticks; without them it watches nothing.

        Args:
            looks: The looks.
        """
        self._components = looks

    def attach_connection_watch(self, read: Callable[[float], None]) -> None:
        """Hand over the read of the torrent client's network connection, made on the watch cadence.

        The reswitch replaces a stalled download only when the connection was seen up for one whole
        deadline (row 732); its own passes are hours apart, this loop reads every minute.

        Args:
            read: Reads the connection once and records it, given the cycle's epoch.
        """
        self._connection_watch = read

    def tick_connection(self) -> None:
        """Read the torrent client's connection once, under the lease alone: one reader for everyone."""
        read = self._connection_watch
        if self._holding and read is not None:
            read(self._clock())

    def attach_download_reader(self, read: Callable[[float], None]) -> None:
        """Hand over the read of the downloads under way, made on its own cadence, that the queue says.

        Args:
            read: Reads them if it is time to, given the tick's epoch; it never raises.
        """
        self._download_reader = read

    def tick_downloads(self) -> None:
        """Read the downloads under way, under the lease alone, renewed only while a slow client holds the loop."""
        read = self._download_reader
        if not self._holding or read is None:
            return
        keeper = _LeaseKeeper(
            lambda: self._store.lease.renew(self._pid, self._host, self._clock(), LEASE_TTL_S), LEASE_KEEP_INTERVAL_S
        )
        with keeper.running():
            read(self._clock())

    def attach_to_handle_watch(self, tick: Callable[[float], None]) -> None:
        """Hand over the watch that pushes what enters « À traiter », ticked on the watch cadence.

        Args:
            tick: Reads the list once and pushes what is new, given the cycle's epoch; it never raises.
        """
        self._to_handle_watch = tick

    def tick_to_handle(self) -> None:
        """Push what entered « À traiter », under the lease alone: one watch for everyone.

        The list reads the torrent client, which can wait out a timeout: a thread renews the lease meanwhile.
        """
        tick = self._to_handle_watch
        if not self._holding or tick is None:
            return
        keeper = _LeaseKeeper(
            lambda: self._store.lease.renew(self._pid, self._host, self._clock(), LEASE_TTL_S), LEASE_KEEP_INTERVAL_S
        )
        with keeper.running():
            tick(self._clock())

    def attach_arrivals(self, tell: Callable[[float], None]) -> None:
        """Hand over what tells the filed media once Plex shows them, on the watch cadence.

        Args:
            tell: Tells those whose wait is over, given the cycle's epoch; it never raises.
        """
        self._tell_arrivals = tell

    def tick_arrivals(self) -> None:
        """Tell what Plex shows by now, under the lease alone: one teller for everyone."""
        tell = self._tell_arrivals
        if self._holding and tell is not None:
            tell(self._clock())

    def attach_morning(self, tell: Callable[[float], None]) -> None:
        """Hand over what tells at 8:30 what waited through the night, on the watch cadence.

        Args:
            tell: Tells what waits if it is day, given the cycle's epoch; it never raises.
        """
        self._tell_morning = tell

    def tick_morning(self) -> None:
        """Tell the night's things, under the lease alone: one teller for everyone.

        A send can wait out a timeout: a thread renews the lease meanwhile.
        """
        tell = self._tell_morning
        if not self._holding or tell is None:
            return
        keeper = _LeaseKeeper(
            lambda: self._store.lease.renew(self._pid, self._host, self._clock(), LEASE_TTL_S), LEASE_KEEP_INTERVAL_S
        )
        with keeper.running():
            tell(self._clock())

    def attach_left_asks(self, end: Callable[[], object]) -> None:
        """Hand over the look that ends what was left on its way, made on the watch cadence.

        Args:
            end: Closes the asks whose complete download will never be filed, settles the deletions cut short; it
                never raises.
        """
        self._end_left_asks = end

    def tick_left_asks(self) -> None:
        """End what was left on its way, under the lease alone; the torrent client can wait out a timeout."""
        end = self._end_left_asks
        if not self._holding or end is None:
            return
        keeper = _LeaseKeeper(
            lambda: self._store.lease.renew(self._pid, self._host, self._clock(), LEASE_TTL_S), LEASE_KEEP_INTERVAL_S
        )
        with keeper.running():
            end()

    def attach_owed_index(self, tell: Callable[[], object]) -> None:
        """Hand over what tells the index the corrections a scan kept it from hearing, on the watch cadence.

        Args:
            tell: Tells them, once the index is free; it never raises.
        """
        self._tell_index = tell

    def tick_owed_index(self) -> None:
        """Tell the index what it is owed, under the lease alone; a folder on a slow disk takes a while to read."""
        tell = self._tell_index
        if not self._holding or tell is None:
            return
        keeper = _LeaseKeeper(
            lambda: self._store.lease.renew(self._pid, self._host, self._clock(), LEASE_TTL_S), LEASE_KEEP_INTERVAL_S
        )
        with keeper.running():
            tell()

    def attach_cross_seed_quota(self, spent: Callable[[], bool]) -> None:
        """Give the supervisor the read of the day's cross-seed searches; without it the lane is never held.

        Args:
            spent: Whether today's searches are spent.
        """
        self._cross_seed_quota_spent = spent

    def run(self, should_stop: Callable[[], bool], sleep: Callable[[float], None] = time.sleep) -> None:
        """Tick until *should_stop* answers ``True``, then release the lease.

        A tick that raises is logged and the loop goes on: a transient store error must not stop the
        process that every run waits on. A kind of tick failing :data:`MAX_CONSECUTIVE_TICK_FAILURES`
        times in a row is no longer transient: the loop stops, so PM2 restarts the process.

        Args:
            should_stop: Asked before each tick.
            sleep: Waits between two ticks.

        Raises:
            SupervisorWedged: When one kind of tick failed that many times in a row.
        """
        next_watch = next_downloads = 0.0
        failures: dict[str, int] = {}
        try:
            while not should_stop():
                self._guarded(self.tick_admission, failures)
                self._guarded(self.tick_schedules, failures)
                self._guarded(self.tick_components, failures)
                if self._clock() >= next_downloads:
                    self._guarded(self.tick_downloads, failures)
                    next_downloads = self._clock() + READ_EVERY_S
                if self._clock() >= next_watch:
                    self._guarded(self.tick_watcher, failures)
                    self._guarded(self.tick_lifts, failures)
                    self._guarded(self.tick_connection, failures)
                    # Before « À traiter » is read, so that what ends here is never pushed.
                    self._guarded(self.tick_left_asks, failures)
                    self._guarded(self.tick_owed_index, failures)
                    self._guarded(self.tick_to_handle, failures)
                    self._guarded(self.tick_arrivals, failures)
                    self._guarded(self.tick_morning, failures)
                    next_watch = self._clock() + self._config.watch.poll_interval_s
                sleep(ADMISSION_INTERVAL_S)
        finally:
            if self._components is not None:
                self._components.close()
            self.stop()

    def stop(self) -> None:
        """Release the lease at once (a clean stop), so a successor need not wait out its TTL."""
        if not self._holding:
            return
        self._holding = False
        if self._store.lease.release(self._pid, self._host):
            log.info("supervisor.lease_released", pid=self._pid, host=self._host)

    def tick_admission(self) -> None:
        """Hold the lease, settle the ended, announce the new, and start the head when it may."""
        now = self._clock()
        if not self._hold_lease(now):
            return
        self._settle_ended(now)
        self._close_orphan_runs(now)
        # A request given up outside this process (an act on its tunnel) is recorded here.
        record_left_passages(self._config, self._store)
        self._announce()
        self._sweep_asked(now)
        self._open_what_was_left(now)
        self._admit(now)

    def tick_schedules(self) -> None:
        """Ask the scheduled jobs whose time came, under the lease only: two supervisors never both fire."""
        if not self._holding or self._scheduler is None:
            return
        self._scheduler.tick(self._clock())

    def _arrivals_on(self) -> Arrivals | None:
        """The arrival watch, when the tunnels are on and one was given.

        Returns:
            The watch; ``None`` keeps the batch path.
        """
        return self._arrivals if self._config.pipeline.tunnels.enabled else None

    def tick_watcher(self) -> None:
        """Run one watcher cycle — tunnels on, one arrival tick then the cycle — the lease kept meanwhile."""
        arrivals = self._arrivals_on()
        if not self._holding or (self._watcher is None and arrivals is None) or not self._config.watch.enabled:
            return
        if (self._config.paths.data_dir / "watcher.paused").exists():
            log.debug("supervisor.watcher_paused")
            return
        # A poll of a slow client can outlast the lease's TTL: renewing between steps would not hold
        # through one long call, so a thread renews for the whole tick.
        keeper = _LeaseKeeper(
            lambda: self._store.lease.renew(self._pid, self._host, self._clock(), LEASE_TTL_S), LEASE_KEEP_INTERVAL_S
        )
        with keeper.running():
            if arrivals is not None:
                # A tunnel per release on its own completion: the batch's quiescence gate is not read.
                arrivals.tick(self._torrent_client, self._clock())
            if self._watcher is not None:
                # Tunnels on, the cycle still asks its cross-seeds and publishes; only its batch trigger is gone.
                self._watch_cycle(self._watcher, batch=arrivals is None)

    def tick_components(self) -> None:
        """Hand the due component looks to their thread, under the lease alone: one look for everyone."""
        if self._holding and self._components is not None:
            self._components.tick(self._clock())

    def tick_lifts(self) -> None:
        """Run one lift cycle: each external cause probed once, the tunnels it lifted resumed — the lease kept.

        Only under the lease, and only while ``pipeline.tunnels.enabled``: with the tunnels off nothing
        is probed. A probe can wait out a dead service's timeout, so a thread renews the lease meanwhile.
        """
        if not self._holding or self._lifts is None or self._lift_probes is None:
            return
        if not self._config.pipeline.tunnels.enabled:
            return
        lifts, probes = self._lifts, self._lift_probes
        keeper = _LeaseKeeper(
            lambda: self._store.lease.renew(self._pid, self._host, self._clock(), LEASE_TTL_S), LEASE_KEEP_INTERVAL_S
        )
        with keeper.running():
            resumed = lifts.tick(probes, int(self._clock()))
        if resumed:
            log.info("supervisor.tunnels_lifted", count=len(resumed))

    def _open_what_was_left(self, now: float) -> None:
        """Read the staged folders once a tunnel's worker ended: a filing may have left some of its files there.

        The torrents wait for the watcher's own poll: the client is not asked. A read that fails is left to that
        poll too, which reads the folders again.

        Args:
            now: The tick's epoch.
        """
        if not self._tunnel_ended:
            return
        self._tunnel_ended = False
        arrivals = self._arrivals_on()
        if arrivals is None or not self._config.watch.enabled:
            return
        if (self._config.paths.data_dir / "watcher.paused").exists():
            return
        try:
            arrivals.tick(None, now)
        except Exception:  # the admission goes on; the watcher's poll reads the folders again
            log.exception("supervisor.left_folders_unread")

    def _sweep_asked(self, now: float) -> None:
        """Answer the pipeline runs asked while the tunnels are on with one arrival sweep, now (O-7 A).

        Every non-preview run queued is settled by the one sweep: ``success`` once it ran, the
        tunnels it opened recorded for the CLI follower first (:mod:`.sweeps`); ``error`` when it
        raised. No worker starts, no batch runs beside the tunnels.

        Args:
            now: The tick's epoch.
        """
        arrivals = self._arrivals_on()
        if arrivals is None:
            return
        asked = [
            request
            for request in self._store.runs.queued(Lane.PIPELINE)
            if request.kind is RunKind.PIPELINE and not request.options.dry_run
        ]
        if not asked:
            return
        try:
            opened = arrivals.tick(self._torrent_client, now)
        except Exception:  # the asks are answered either way; the next ask sweeps again
            log.exception("supervisor.sweep_failed", uids=[request.uid for request in asked])
            settlement = Settlement.ERROR
        else:
            log.info("supervisor.swept", uids=[request.uid for request in asked], opened=list(opened))
            settlement = Settlement.SUCCESS
            try:
                # Before the settlement: a follower that sees it settled finds what the sweep opened.
                record_sweep(self._config.paths.data_dir, [str(request.uid) for request in asked], list(opened))
            except OSError:  # advisory: the follower then prints the settlement alone
                log.warning("supervisor.sweep_unrecorded", uids=[request.uid for request in asked], exc_info=True)
        for request in asked:
            request.admit(None, now)
            request.settle(settlement, now)
            if self._store.runs.save(request):
                self._bus.emit(RunSettled(uid=request.uid, kind=request.kind, settlement=settlement))

    def _watch_cycle(self, watcher: WatcherHalf, *, batch: bool = True) -> None:
        """Poll, decide, publish, and act on the decision; a FIRE_RUN not taken leaves the state as it was.

        The poll's moving torrents leave first, as one ``DownloadRates`` event (K5 E10, DESIGN O-16 A):
        read from the listings the poll made, they cost the client no call.

        Args:
            watcher: The watcher half.
            batch: Whether the cycle triggers the batch; ``False`` (tunnels on) asks no completion or
                safety-net run, since the arrivals start each release.
                A manual poke is still asked: the admission answers it with one arrival sweep (O-7 A),
                and it consumes the sentinel that would otherwise shadow the cross-seed for ever.

        Raises:
            Exception: Whatever the ask raised, after the state was restored.
        """
        polled = watcher.poll()
        if polled is None:
            return
        if polled.download_rates or self._rates_said:
            # E10: what the poll already read, in one batched event. THE FIRST POLL THAT SEES NOTHING MOVING SAYS SO,
            # then they are silent: the last speed said stood on the rows of torrents that had stopped.
            self._bus.emit(DownloadRates(entries=polled.download_rates))
            self._rates_said = bool(polled.download_rates)
        view = self._runs.queue_view()
        busy = view.running is not None or bool(view.queued)
        inp = dataclasses.replace(polled, pipeline_lock_held=busy)
        # ``evaluate`` arms the debounce window and the backoff of the run it fires: an ask that is
        # not taken must not lose the trigger until that window ends.
        before = dataclasses.replace(self.watcher_state)
        out = self._engine.evaluate(inp, self.watcher_state)
        self.watcher_state = out.new_state
        if out.decision is WatcherDecision.FIRE_RUN and not batch and out.run_reason != RunTrigger.MANUAL.value:
            # The arrivals replaced the batch trigger: the window is not kept, as for an ask not taken.
            self.watcher_state = before
        elif out.decision is WatcherDecision.FIRE_RUN:
            try:
                taken = self._ask(out.run_reason)
            except Exception:
                self.watcher_state = before
                raise
            if not taken:
                self.watcher_state = before
        elif out.decision is WatcherDecision.FIRE_CROSS_SEED:
            self.watcher_state = watcher.cross_seed(out, self.watcher_state)
        elif out.decision is WatcherDecision.REQUEUE:
            log.debug("supervisor.watcher_requeue", reason="run_queued")

    def _guarded(self, tick: Callable[[], None], failures: dict[str, int]) -> None:
        """Run one tick; log what it raises instead of stopping the loop, until it keeps failing.

        Args:
            tick: The tick.
            failures: The consecutive failures of each kind of tick, by name; a success resets its count.

        Raises:
            SupervisorWedged: When this kind of tick has now failed :data:`MAX_CONSECUTIVE_TICK_FAILURES`
                times in a row.
        """
        name = getattr(tick, "__name__", "tick")
        try:
            tick()
        except Exception as exc:  # the loop outlives a failed tick; the next one retries
            count = failures.get(name, 0) + 1
            failures[name] = count
            log.exception("supervisor.tick_failed", tick=name, consecutive=count)
            if count >= MAX_CONSECUTIVE_TICK_FAILURES:
                log.error("supervisor.ticks_failing", tick=name, consecutive=count)
                raise SupervisorWedged(f"{name} failed {count} times in a row") from exc
            return
        failures[name] = 0

    def _hold_lease(self, now: float) -> bool:
        """Renew the lease this supervisor holds, or claim it; log the transitions.

        Args:
            now: The tick's epoch.

        Returns:
            ``True`` when this supervisor holds the lease for this tick.
        """
        leases = self._store.lease
        if self._holding:
            if leases.renew(self._pid, self._host, now, LEASE_TTL_S):
                return True
            self._holding = False
            log.warning("supervisor.lease_renew_failed", pid=self._pid, host=self._host)
            return False
        claimed = leases.claim(self._pid, self._host, now, LEASE_TTL_S, self._pid_alive)
        if claimed is None:
            if not self._held_logged:
                held = leases.read()
                log.info(
                    "supervisor.lease_held",
                    holder_pid=None if held is None else held.holder_pid,
                    holder_host=None if held is None else held.holder_host,
                )
                self._held_logged = True
            return False
        self._holding = True
        self._held_logged = False
        self._next_orphan_sweep = 0.0
        log.info("supervisor.lease_taken", pid=self._pid, host=self._host, expires_at=claimed.expires_at)
        # The engine is back, whether or not the web's watch saw it down: its next outage is pushed again.
        push_memory_of(self._config).forget(component_entry(SUPERVISOR))
        for request in self._store.runs.running():
            log.info(
                "supervisor.adopted", uid=request.uid, worker_pid=request.worker_pid, heartbeat_at=request.heartbeat_at
            )
        return True

    def _settle_ended(self, now: float) -> None:
        """Settle every running request whose worker exited, is gone, or went silent; then reap the children.

        A child's exit code is read again at each tick until its request has left ``running`` (a
        save that raised loses nothing); only then does the reap forget the child.

        Args:
            now: The tick's epoch.
        """
        for request in self._store.runs.running():
            pid = request.worker_pid
            code = None if pid is None else self._launcher.exit_code(pid)
            if (
                self._requeue_nothing_ran(request, code)
                or self._judged_by_child(request, code, now)
                or self._judged_act(request, code, now)
                or self._judged_not_started(request, code, now)
            ):
                continue
            if code == NOT_RUN_EXIT and request.kind is RunKind.TUNNEL:
                # A rescrape whose tunnel ended before it ran: nothing ran, so never ``success``.
                self._settle(request, Settlement.ABANDONED, now, exit_code=code)
            elif code == PAUSED_EXIT and request.kind is RunKind.TUNNEL:
                self._requeue_paused_tunnel(request)
            elif code == KILLED_EXIT and request.kind is RunKind.TUNNEL and not self._tunnel_left_on_its_way(request):
                # killPipeline: the worker blocked its tunnel; it waits for a hand, never run again from here.
                self._settle(request, Settlement.KILLED, now, exit_code=code)
            elif code is not None and (code < 0 or code == KILLED_EXIT) and self._tunnel_left_on_its_way(request):
                # Signalled mid-climb, or killed with its block refused: the tunnel resumes from its rung.
                self._requeue_interrupted_tunnel(request)
            elif code is not None:
                # A signal kills before anything is finalized; a worker that exits has run its own cleanup.
                self._settle(request, _settlement_of(code), now, exit_code=code, dead_pid=pid if code < 0 else None)
            else:
                # Not a child of this process (adopted), or a pid never recorded: its pid tells it is
                # gone at once; its heartbeat tells it went silent.
                gone = pid is not None and not self._pid_alive(pid)
                if gone and request.kind is RunKind.TUNNEL:
                    self._settle_gone_tunnel(request, now)
                elif gone or request.stale(now):
                    self._settle_silent(request, now, gone=gone)
        self._launcher.reap(
            keep={request.worker_pid for request in self._store.runs.running() if request.worker_pid is not None}
        )

    def _judged_by_child(self, request: RunRequest, code: int | None, now: float) -> bool:
        """Judge a request whose worker is gone by the command it spawned, when it spawned one.

        A maintenance worker killed outright does not stop its child, which goes on writing with no
        heartbeat of its own. While the child runs the request stays ``running`` (the lane stays full,
        the next write waits). Once it is gone too, a worker that was adopted (no exit code) and left
        its row unfinished is settled ``killed``, its row closed; one that finalized its row is
        settled from it, and one the supervisor spawned by its exit code.

        Args:
            request: The running request.
            code: Its worker's exit code, if one was read.
            now: The tick's epoch.

        Returns:
            ``True`` when the request was left ``running`` or settled here; ``False`` when the usual
            judgment of the worker applies (no child recorded, its worker not gone, or its row
            finalized or unreadable).
        """
        child = request.child_pid
        pid = request.worker_pid
        worker_gone = code is not None or (pid is not None and not self._pid_alive(pid))
        if child is None or not worker_gone:
            return False
        if self._pid_alive(child):
            if request.uid not in self._child_outlives_logged:
                self._child_outlives_logged.add(request.uid)
                log.info("supervisor.child_outlives_worker", uid=request.uid, worker_pid=pid, child_pid=child)
            return True
        self._child_outlives_logged.discard(request.uid)
        if code is not None:
            return False
        try:
            outcome = self._row_outcome(request)
        except RunHistoryUnavailable:
            # Not read now: the usual judgment reads it again, and bounds its retries.
            return False
        if outcome in _ROW_SETTLEMENTS:
            # The worker finished its command and finalized its row before it went: the row tells how.
            return False
        self._settle(request, Settlement.KILLED, now, exit_code=None, dead_pid=pid)
        return True

    def _judged_act(self, request: RunRequest, code: int | None, now: float) -> bool:
        """Judge an act whose worker ended without exiting by itself, from what the worker recorded of it.

        AN ACT FIRES ONCE: its worker records that it begins before it touches anything. One that recorded
        nothing began nothing and is queued again; one that began and never ended is settled ``interrupted``
        and never run a second time.

        Args:
            request: The running request.
            code: Its worker's exit code, if one was read.
            now: The tick's epoch.

        Returns:
            ``True`` when it was judged here; ``False`` for any other kind, a worker still there, and one that
            exited by itself.
        """
        if request.kind is not RunKind.ACT:
            return False
        pid = request.worker_pid
        killed = code is not None and code < 0
        if not killed and (code is not None or pid is None or self._pid_alive(pid)):
            return False
        # Read again: the worker may have said it began after this tick read the request, before it died.
        end = ActEnd.of(self._store.runs.get(request.uid) or request)
        if end is None:
            self._requeue_items_held(request)
        elif end.result is ActResult.STARTED:
            self._settle(request, Settlement.INTERRUPTED, now, exit_code=code)
        else:
            self._settle(request, end.settlement, now, exit_code=code)
        return True

    def _requeue_nothing_ran(self, request: RunRequest, code: int | None) -> bool:
        """Put back in the queue a request whose worker's exit code says it ran nothing.

        Args:
            request: The running request.
            code: Its worker's exit code, if one was read.

        Returns:
            ``True`` for a worker that found an item held, or a cross-seed worker that
            found the day's searches spent.
        """
        if code == HELD_EXIT:
            self._requeue_items_held(request)
            return True
        if code == QUOTA_SPENT_EXIT and request.kind is RunKind.CROSS_SEED:
            request.back_to_queue(WaitReason.QUOTA_SPENT)
            if self._store.runs.save(request):
                log.info("supervisor.cross_seed_quota_spent", uid=request.uid)
            return True
        return False

    def _requeue_items_held(self, request: RunRequest) -> None:
        """Put back in the queue a request whose worker found an item held once started.

        Args:
            request: The running request.
        """
        if request.kind is RunKind.ACT:
            # Its worker wrote the tunnels it stopped on it, maybe after this tick read it.
            request = self._store.runs.get(request.uid) or request
        request.back_to_queue(WaitReason.ITEMS_HELD)
        if self._store.runs.save(request):
            log.info("supervisor.worker_items_held", uid=request.uid, kind=request.kind)

    def _requeue_paused_tunnel(self, request: RunRequest) -> None:
        """Put back in the queue a tunnel request whose worker stopped at a rung boundary under the pause.

        It waits ``paused`` (admission does not start it while ``pipeline.pause`` stands) and climbs on
        from the rung after its boundary once the pause is lifted.

        Args:
            request: The running request.
        """
        request.back_to_queue(WaitReason.PAUSED)
        if self._store.runs.save(request):
            log.info("supervisor.tunnel_paused_requeued", uid=request.uid, tunnel_id=request.tunnel_job.tunnel_id)

    def _tunnel_left_on_its_way(self, request: RunRequest) -> bool:
        """Whether *request* is a tunnel's whose worker stopped with the tunnel still queued or running.

        Args:
            request: The running request.

        Returns:
            ``True`` for a tunnel request whose tunnel is queued or running in ``app.db``.
        """
        if request.kind is not RunKind.TUNNEL:
            return False
        tunnel = self._store.tunnels.get(TunnelId(request.tunnel_job.tunnel_id))
        return tunnel is not None and tunnel.state in MOVING_STATES

    def _requeue_interrupted_tunnel(self, request: RunRequest) -> None:
        """Put back in the queue a tunnel request whose worker stopped mid-climb: it resumes from its persisted rung.

        Args:
            request: The running request.
        """
        request.back_to_queue(WaitReason.BEHIND_RUN)
        if self._store.runs.save(request):
            log.info("supervisor.tunnel_interrupted_requeued", uid=request.uid, tunnel_id=request.tunnel_job.tunnel_id)

    def _judged_not_started(self, request: RunRequest, code: int | None, now: float) -> bool:
        """Judge a tunnel's worker that ended by itself and left the tunnel on its way: it never did its work.

        A worker that climbed leaves its tunnel done, waiting, closed or blocked, and says a lock or a pause by an exit
        code of its own. Put back in the queue, each try waiting longer than the last, for
        :data:`FAILED_START_PATIENCE_S`; then the tunnel is blocked by hand with its reason, once. Never settled over
        a tunnel on its way: nothing would start it.

        Args:
            request: The running request.
            code: Its worker's exit code, if one was read.
            now: The tick's epoch.

        Returns:
            Whether it was judged here; ``False`` for any other end of a worker.
        """
        if code is None or code <= 0 or code in (NOT_RUN_EXIT, PAUSED_EXIT, KILLED_EXIT):
            return False
        if not self._tunnel_left_on_its_way(request):
            return False
        log.error(
            "supervisor.tunnel_worker_failed",
            uid=request.uid,
            tunnel_id=request.tunnel_job.tunnel_id,
            exit_code=code,
        )
        if not self._tried_again_later(request, now, unread=code == SETTINGS_EXIT):
            self._settle(request, _settlement_of(code), now, exit_code=code)
        return True

    def _tried_again_later(self, request: RunRequest, now: float, *, unread: bool) -> bool:
        """Put back in the queue a tunnel's request whose worker did not start, or block its tunnel once it lasted.

        Its next try waits longer than the last. A block that fails or is refused gives nothing up: the request stays
        in the queue, and the next try asks the block again.

        Args:
            request: The running request.
            now: The tick's epoch.
            unread: Whether its worker said that the settings could not be read.

        Returns:
            Whether it is in the queue again; ``False`` once its tunnel is blocked, for the caller to settle it.
        """
        before = self._failed_starts.get(request.uid)
        attempt = 1 if before is None else before.attempts + 1
        since = now if before is None else before.since
        if now - since >= FAILED_START_PATIENCE_S:
            try:
                blocked = self._block_not_started(request, attempt, unread=unread)
            except Exception:  # what kept the worker from starting may keep the block from being written
                log.exception("supervisor.tunnel_not_blocked", uid=request.uid)
                blocked = False
            if blocked:
                self._failed_starts.pop(request.uid, None)
                return False
        first, longest = FAILED_START_WAITS_S
        request.back_to_queue(WaitReason.WORKER_START_FAILED)
        if self._store.runs.save(request):
            self._failed_starts[request.uid] = _FailedStart(
                since, attempt, now + min(longest, first * 2 ** (attempt - 1))
            )
        return True

    def _block_not_started(self, request: RunRequest, attempts: int, *, unread: bool) -> bool:
        """Block by hand the tunnel of a request whose worker never did its work.

        Args:
            request: The request.
            attempts: How many times it was started.
            unread: Whether its worker said that the settings could not be read.

        Returns:
            Whether the tunnel is on its way no more; ``False`` when its lock is held: the next tick tries again.
        """
        from personalscraper.app.supervisor import hold  # noqa: PLC0415 — idem :meth:`from_services`
        from personalscraper.app.tunnels.filed_index import owe_again  # noqa: PLC0415 — idem
        from personalscraper.app.tunnels.steps import TunnelRunContext, block_failed_execution  # noqa: PLC0415

        read_writer = hold.reader(self._store)
        context = TunnelRunContext(
            tunnels=self._store.tunnels,
            kernels={},
            data_dir=self._config.paths.data_dir,
            event_bus=self._bus,
            clock=self._clock,
            owe_filed=partial(owe_again, self._config),
            writer_running=lambda: hold.excludes(read_writer()),
        )
        job = request.tunnel_job
        block_failed_execution(
            TunnelId(job.tunnel_id),
            context,
            action=job.action,
            error=RuntimeError(f"the worker ended before its work, {attempts} times in a row"),
            reason=StepReason(StepReasonCode.SETTINGS_UNREAD if unread else StepReasonCode.NOT_STARTED, {}),
        )
        return not self._tunnel_left_on_its_way(request)

    def _settle_gone_tunnel(self, request: RunRequest, now: float) -> None:
        """Settle a tunnel request whose worker is gone, from its tunnel's state (a tunnel writes no run row).

        Its tunnel done, blocked or closed: the worker ended its execution, the request settles
        ``success`` (a block ends an execution, DESIGN § 2.2). Still queued or running: the worker
        stopped mid-climb (killed, or it found a lock held unseen), so the request is queued again and the
        tunnel resumes from its last persisted rung (§ 2.3).

        Args:
            request: The running request.
            now: The tick's epoch.
        """
        if self._tunnel_left_on_its_way(request):
            self._requeue_interrupted_tunnel(request)
        else:
            self._settle(request, Settlement.SUCCESS, now, exit_code=None)

    def _settle_silent(self, request: RunRequest, now: float, *, gone: bool) -> None:
        """Settle a request whose worker is gone or silent, from its ``pipeline_run`` row.

        A gone worker that left no row and never beat its heartbeat ran nothing: it found an item held
        (exit 3, unseen by a supervisor that is not its parent), so its request is queued again. A
        row that cannot be read now is retried at the next tick, never taken for a missing one —
        up to :data:`MAX_UNREADABLE_ROW_READS` reads in a row, then the request is ``interrupted``.

        Args:
            request: The running request.
            now: The tick's epoch.
            gone: Whether its worker's pid no longer runs (else its heartbeat is stale).
        """
        # A silent worker still alive owns its row.
        dead_pid = request.worker_pid if gone else None
        try:
            outcome = self._row_outcome(request)
        except RunHistoryUnavailable:
            reads = self._unreadable_reads.get(request.uid, 0) + 1
            self._unreadable_reads[request.uid] = reads
            log.warning("supervisor.run_row_unreadable", uid=request.uid, reads=reads, exc_info=True)
            if reads >= MAX_UNREADABLE_ROW_READS:
                self._unreadable_reads.pop(request.uid, None)
                log.error("supervisor.run_row_unreadable_settled", uid=request.uid, reads=reads)
                self._settle(request, Settlement.INTERRUPTED, now, exit_code=None, dead_pid=dead_pid)
            return
        self._unreadable_reads.pop(request.uid, None)
        # Only the pipeline lane checks the items before it writes: an acquisition or job worker that vanished
        # unseen may have run (it writes as it goes), so it is settled, never run a second time.
        # A gone tunnel worker is settled from its tunnel (``_settle_gone_tunnel``); one here is silent
        # but alive, and its run is not started twice beside it.
        if (
            gone
            and outcome is None
            and request.heartbeat_at == request.admitted_at
            and request.kind.lane is Lane.PIPELINE
        ):
            self._requeue_items_held(request)
            return
        settlement = (
            Settlement.INTERRUPTED if outcome is None else _ROW_SETTLEMENTS.get(outcome, Settlement.INTERRUPTED)
        )
        self._settle(request, settlement, now, exit_code=None, dead_pid=dead_pid)

    def _row_outcome(self, request: RunRequest) -> str | None:
        """The outcome of *request*'s ``pipeline_run`` row, read through the row's owner.

        Args:
            request: The request; its uid is the row's.

        Returns:
            The row's outcome; ``None`` when there is no row (or no ``app.db``).

        Raises:
            RunHistoryUnavailable: If ``app.db`` cannot be read now.
        """
        return PipelineRunWriter(self._config.app_db_path).outcome(request.uid)

    def _close_dead_run(self, request: RunRequest, pid: int) -> None:
        """Close what a dead worker left open: its ``running`` row.

        The row is closed ``killed`` (what it never finalized was cut short, however its request
        settled). The worker took no file: there is none to remove.

        Args:
            request: The settled request; its uid is the row's.
            pid: Its worker's process id.
        """
        if PipelineRunWriter(self._config.app_db_path).close_abandoned(request.uid, "killed"):
            log.info("supervisor.run_row_closed", uid=request.uid, worker_pid=pid)

    def _give_back_claims(self, request: RunRequest) -> None:
        """Give back the rows a dead acquisition pass was searching, so the next pass takes them; never raises.

        Only its own: claimed since its admission, of its follow when it names one, and of no follow that another
        live pass searches (one typed in a terminal runs beside the queue). A live pass naming no follow may hold
        any of them: then none is given back, and the stale sweep takes them.

        Args:
            request: The settled request, whose worker is gone.
        """
        if request.kind is not RunKind.ACQUISITION or request.job.kind in (JobKind.DETECT, JobKind.RATIO):
            return
        db_path = self._config.acquire.db_path
        if db_path is None or request.admitted_at is None:
            return
        try:
            searched = self._follows_searched_live(request.uid)
            if searched is None:
                return
            with closing(build_acquire_store(self._config.acquire)) as store:
                released = store.wanted.release_cut_claims(
                    int(request.admitted_at), followed_id=request.job.followed_id, excluded_follows=searched
                )
        except Exception:  # the stale sweep takes them; a settlement never fails for it
            log.warning("supervisor.cut_claims_kept", uid=request.uid, exc_info=True)
            return
        if released:
            log.info("supervisor.cut_claims_given_back", uid=request.uid, rows=released)

    def _follows_searched_live(self, uid: RunUid) -> set[int] | None:
        """The follows the passes alive beside the run *uid* search.

        Args:
            uid: The run left out.

        Returns:
            Their ids; ``None`` when one names no follow, so it may hold any row.

        Raises:
            RunHistoryUnavailable: If the run rows cannot be read.
        """
        follows: set[int] = set()
        for run_uid, command, pid, options in PipelineRunWriter(self._config.app_db_path).running_commands():
            if run_uid == uid or command not in PASS_COMMANDS.values() or pid is None or not self._pid_alive(pid):
                continue
            followed = json.loads(options).get("followed_id") if options else None
            if followed is None:
                return None
            follows.add(int(followed))
        return follows

    def _close_orphan_runs(self, now: float) -> None:
        """Close the ``running`` rows whose process is gone and that no running request holds (P25 D-1).

        A row with no request (a v0 run, a CLI run, or one whose request settled before its row
        could be closed) has no settlement to close it: the history would list it running for
        ever. It is closed ``killed``, ended at its last sign of life. A request's row is left to
        its settlement, a row naming no pid or a live one to its process. Once per
        :data:`ORPHAN_SWEEP_INTERVAL_S`, the first with the lease; a store unreadable now costs this
        sweep alone.

        Args:
            now: The tick's epoch.
        """
        if now < self._next_orphan_sweep:
            return
        self._next_orphan_sweep = now + ORPHAN_SWEEP_INTERVAL_S
        writer = PipelineRunWriter(self._config.app_db_path)
        try:
            open_rows = writer.running_runs()
        except RunHistoryUnavailable:
            log.warning("supervisor.orphan_sweep_unread", exc_info=True)
            return
        held = {request.uid for request in self._store.runs.running()}
        for run_uid, pid in open_rows:
            if run_uid in held or pid is None or self._pid_alive(pid):
                continue
            if writer.close_abandoned(run_uid, "killed", at_last_sign=True):
                log.info("supervisor.orphan_run_closed", uid=run_uid, pid=pid)

    def _settle(
        self,
        request: RunRequest,
        settlement: Settlement,
        now: float,
        *,
        exit_code: int | None,
        dead_pid: int | None = None,
    ) -> None:
        """Settle *request*, publish it, and feed a successful pipeline run to the watcher's safety net.

        Args:
            request: The running request.
            settlement: How it ended.
            now: The tick's epoch.
            exit_code: The worker's exit code; ``None`` when it was judged by its pid or heartbeat.
            dead_pid: The pid of a worker that died without finishing; ``None`` otherwise.
        """
        request.settle(settlement, now)
        self._save_settled(request, settlement, now, exit_code=exit_code, dead_pid=dead_pid)
        self._tunnel_ended = self._tunnel_ended or request.kind is RunKind.TUNNEL

    def _save_settled(
        self,
        request: RunRequest,
        settlement: Settlement,
        now: float,
        *,
        exit_code: int | None,
        dead_pid: int | None = None,
    ) -> None:
        """Save a request just settled, publish it, and feed a successful pipeline run to the safety net.

        Args:
            request: The settled request.
            settlement: How it ended (its ``settlement``).
            now: The tick's epoch.
            exit_code: The worker's exit code, if one was read.
            dead_pid: The pid of a worker that died without finishing; its row and lock are closed
                once the settlement is saved, before it is published.
        """
        if not self._store.runs.save(request):
            return
        if dead_pid is not None:
            self._close_dead_run(request, dead_pid)
            # Before it is published: the pages the settlement refreshes read the rows as given back.
            self._give_back_claims(request)
        if request.kind is RunKind.TUNNEL:
            # Before it is published: whoever reads the history on the settlement finds its line.
            record_passage(self._config, self._store, request)
        log.info("supervisor.settled", uid=request.uid, kind=request.kind, settlement=settlement, exit_code=exit_code)
        self._bus.emit(RunSettled(uid=request.uid, kind=request.kind, settlement=settlement))
        if (
            settlement is Settlement.SUCCESS
            and request.kind is RunKind.PIPELINE
            and not request.options.dry_run
            and self._watcher is not None
        ):
            self.watcher_state = dataclasses.replace(self.watcher_state, last_successful_run_at=now)
            try:
                self._watcher.record_success(now)
            except Exception:  # the in-memory state still paces this process
                log.warning("supervisor.success_persist_failed", exc_info=True)

    def _announce(self) -> None:
        """Publish ``RunQueued`` for each queued request this process sees for the first time."""
        queued = self._store.runs.queued()
        for request in queued:
            if request.uid in self._seen:
                continue
            self._seen.add(request.uid)
            self._bus.emit(RunQueued(uid=request.uid, kind=request.kind, trigger=request.trigger, joined=False))
        # Forget what left the queue for good, so the set does not grow with the history.
        live = {request.uid for request in queued} | {request.uid for request in self._store.runs.running()}
        self._seen &= live
        self._start_failures = {uid: count for uid, count in self._start_failures.items() if uid in live}
        self._failed_starts = {uid: count for uid, count in self._failed_starts.items() if uid in live}
        self._unreadable_reads = {uid: count for uid, count in self._unreadable_reads.items() if uid in live}
        self._child_outlives_logged &= live

    def _admit(self, now: float) -> None:
        """Admit each lane: start its heads while the lane has room and nothing blocks it.

        Args:
            now: The tick's epoch.
        """
        # The acts first: one waited for the run that just ended, and the next run would hold it again.
        for lane in (Lane.ACTS, *(lane for lane in Lane if lane is not Lane.ACTS)):
            if lane is Lane.TUNNEL and not self._lanes.tunnels_admitted:
                # Tunnels off (production's default): the lane admits nothing; nothing asks one either.
                continue
            self._admit_lane(lane, now)

    def _room(self, lane: Lane) -> int:
        """How many requests of *lane* may run at once.

        Args:
            lane: The lane.

        Returns:
            ``pipeline.tunnels.max_parallel`` for the tunnel lane, :data:`JOBS_ROOM` for the jobs lane,
            one for the others.
        """
        if lane is Lane.JOBS:
            return JOBS_ROOM
        return self._lanes.tunnel_room if lane is Lane.TUNNEL else 1

    def _admit_lane(self, lane: Lane, now: float) -> None:
        """Start the heads of *lane* while it has room and nothing blocks it; else record why they wait.

        The pipeline and acquisition lanes record the reason on their head; the tunnel lane on every
        tunnel still queued, so each card reads its wait (DESIGN § 2.3, « the others wait visibly »);
        the jobs, cross-seed and acts lanes on every request still queued, since the one that starts next
        is not always the oldest.

        Args:
            lane: The lane.
            now: The tick's epoch.
        """
        runs = self._store.runs
        held = self._medium_held(lane)
        # One whose worker ended before its work waits for its next try, and takes nobody's place meanwhile.
        later = {uid for uid, failed in self._failed_starts.items() if failed.next_at > now}
        passed = held | later
        head = self._head(lane, passed)
        reason = WaitReason.BEHIND_RUN
        while head is not None and len(runs.running(lane)) < self._room(lane):
            blocker = self._blocker(lane)
            if blocker is not None:
                reason = blocker
                break
            if not self._start(head, now):
                return
            head = self._head(lane, passed)
        if lane in (Lane.TUNNEL, Lane.JOBS, Lane.CROSS_SEED, Lane.ACTS):
            # One waiting on a held folder waits behind the run that holds it, whatever stops the lane.
            on_held = WaitReason.ITEMS_HELD if lane is Lane.ACTS else WaitReason.BEHIND_RUN
            for waiting in runs.queued(lane):
                other = WaitReason.WORKER_START_FAILED if waiting.uid in later else reason
                self._wait(waiting, on_held if waiting.uid in held else other)
        elif head is not None:
            self._wait(head, reason)

    def _medium_held(self, lane: Lane) -> frozenset[str]:
        """The queued tunnel requests that wait on a held folder, and the acts held.

        Args:
            lane: The lane.

        Returns:
            Their uids; in the acts lane, those of the acts whose folder is held or whose tunnel still runs;
            none in the other lanes.
        """
        if lane is Lane.ACTS:
            return self._acts_held()
        return self._lanes.tunnels_on_held() if lane is Lane.TUNNEL else frozenset()

    def _acts_held(self) -> frozenset[str]:
        """The queued acts that something other than a writer keeps from running now.

        Returns:
            The uids of the acts whose tunnel has a request admitted, or one of whose folders a tunnel, a
            dispatch or another deletion holds; and, while a scan writes the index, of those that rename a file of
            the library, or close a correction, which are its other writers.
        """
        data_dir = self._config.paths.data_dir
        tunnel_locks = tunnel_locks_dir_for(data_dir)
        climbing = {request.tunnel_job.tunnel_id for request in self._store.runs.running(Lane.TUNNEL)}
        index_db = self._config.indexer.db_path
        scanned = index_db is not None and is_index_held(index_db)
        held: set[str] = set()
        for request in self._store.runs.queued(Lane.ACTS):
            act = request.hand_act
            folders = [Path(path) for path in act.paths]
            writes_index = act.verb in (ActVerb.CORRECT_EPISODE, ActVerb.UNDO_CORRECTION, ActVerb.CLOSE_CORRECTION)
            if (
                (scanned and writes_index)
                or act.tunnel_id in climbing
                or (act.verb in ANSWERS_PLEX and self._checks_match_again(act.tunnel_id))
                or any(
                    is_library_folder_held(folder, data_dir) or is_tunnel_lock_held(folder, tunnel_locks)
                    for folder in folders
                )
            ):
                held.add(request.uid)
        return frozenset(held)

    def _checks_match_again(self, tunnel_id: str | None) -> bool:
        """Whether the Plex match an act answers is being checked again: a check that waits for Plex has no worker.

        Args:
            tunnel_id: The journey.

        Returns:
            Whether it is; the act would only go back to the queue.
        """
        tunnel = None if tunnel_id is None else self._store.tunnels.get(TunnelId(tunnel_id))
        return tunnel is not None and tunnel.checks_match_again

    def _head(self, lane: Lane, held: frozenset[str] = frozenset()) -> RunRequest | None:
        """The request *lane* starts next.

        Args:
            lane: The lane.
            held: The tunnel requests and the acts waiting on something held, passed over.

        Returns:
            The oldest queued request — in the tunnel lane, the first of its turns
            (:meth:`WritingLanes.tunnel_turns`); in the jobs lane, the
            oldest identical to none running, and not heavy while a heavy one runs; in the cross-seed
            lane, the oldest of the highest rank (:attr:`RunRequest.cross_seed_rank`); in the acts lane, the
            oldest that nothing holds; ``None`` when
            there is none.
        """
        runs = self._store.runs
        if lane is Lane.JOBS:
            return self._head_job()
        if lane is Lane.CROSS_SEED:
            # ``min`` keeps the first of equals, and the queue is read oldest first.
            return min(runs.queued(lane), key=lambda request: request.cross_seed_rank, default=None)
        if lane is Lane.ACTS:
            return next((request for request in runs.queued(lane) if request.uid not in held), None)
        if lane is Lane.ACQUISITION:
            # RWK's pass waits for every ordinary one: what a person follows comes before the ratio.
            queued = runs.queued(lane)
            return next((one for one in queued if one.job.kind is not JobKind.RATIO), next(iter(queued), None))
        if lane is not Lane.TUNNEL:
            return runs.first_queued(lane)
        return next(iter(self._lanes.tunnel_turns(held)), None)

    def _head_job(self) -> RunRequest | None:
        """The request the jobs lane starts next.

        Returns:
            The oldest queued request that may run beside those running; ``None`` when there is none.
        """
        runs = self._store.runs
        running = runs.running(Lane.JOBS)
        asked = {request.options_json for request in running}
        heavy_running = any(_heavy(request) for request in running)
        return next(
            (
                request
                for request in runs.queued(Lane.JOBS)
                if request.options_json not in asked and not (heavy_running and _heavy(request))
            ),
            None,
        )

    def _blocker(self, lane: Lane) -> WaitReason | None:
        """Why the head of *lane* may not start now, if anything stops it.

        Args:
            lane: The lane.

        Returns:
            For the pipeline and tunnel lanes, what :meth:`WritingLanes.blocker` answers. The acquisition, jobs and
            cross-seed lanes neither pause nor lock: ``None`` for them, save ``quota_spent`` for the
            cross-seed lane while today's searches are spent. An act waits ``behind_run`` while a writer runs
            and never for the pause, which stops no act that runs at once.
        """
        if lane is Lane.CROSS_SEED:
            spent = self._cross_seed_quota_spent is not None and self._cross_seed_quota_spent()
            return WaitReason.QUOTA_SPENT if spent else None
        if lane in (Lane.ACQUISITION, Lane.JOBS):
            return None
        if lane is Lane.ACTS:
            writer = hold.writer(self._store, self._clock(), pid_alive=self._pid_alive, this_host=self._host)
            return WaitReason.BEHIND_RUN if hold.excludes(writer) else None
        return self._lanes.blocker(lane)

    def _wait(self, request: RunRequest, reason: WaitReason) -> None:
        """Record why *request* waits, when that changed.

        Args:
            request: The queued request.
            reason: Why it waits.
        """
        if request.wait_reason is reason:
            return
        request.wait(reason)
        self._store.runs.save(request)

    def _start(self, request: RunRequest, now: float) -> bool:
        """Admit *request* durably, then start its worker, then record the worker's pid.

        The order is the guarantee: a worker exists only for a request already saved ``running``
        (it refuses any other), so a crash between the two leaves a running request whose
        heartbeat goes stale (``interrupted``), never a queued one started a second time.

        Args:
            request: The head of the queue.
            now: The tick's epoch.

        Returns:
            ``True`` when its worker started.
        """
        request.admit(None, now)
        if not self._store.runs.save(request):
            log.error("supervisor.admit_lost", uid=request.uid)
            return False
        try:
            pid = self._launcher.start(request.uid)
        except Exception as exc:  # noqa: BLE001 — any failure to start is the request's, never the loop's
            self._start_failed(request, now, exc)
            return False
        self._start_failures.pop(request.uid, None)
        request.record_worker(pid)
        if not self._store.runs.save(request):
            log.error("supervisor.worker_pid_lost", uid=request.uid, worker_pid=pid)
        log.info("supervisor.admitted", uid=request.uid, kind=request.kind, worker_pid=pid)
        self._bus.emit(RunAdmitted(uid=request.uid, kind=request.kind))
        return True

    def _start_failed(self, request: RunRequest, now: float, exc: Exception) -> None:
        """Undo the admission of a request whose worker did not start: retry a transient cause, else abandon.

        Args:
            request: The request, saved ``running`` with no worker.
            now: The tick's epoch.
            exc: Why the start failed.
        """
        if self._tunnel_left_on_its_way(request):
            log.error("supervisor.worker_start_failed", uid=request.uid, kind=request.kind, error=str(exc))
            if self._tried_again_later(request, now, unread=False):
                return
            request.back_to_queue(WaitReason.WORKER_START_FAILED)
            request.abandon(now)
            self._save_settled(request, Settlement.ABANDONED, now, exit_code=None)
            return
        transient = isinstance(exc, OSError) and exc.errno in _TRANSIENT_START_ERRNOS
        attempt = self._start_failures.get(request.uid, 0) + 1
        log.error(
            "supervisor.worker_start_failed",
            uid=request.uid,
            kind=request.kind,
            error=str(exc) or type(exc).__name__,
            attempt=attempt,
            transient=transient,
        )
        request.back_to_queue(WaitReason.WORKER_START_FAILED)
        if transient and attempt < MAX_WORKER_START_ATTEMPTS:
            self._start_failures[request.uid] = attempt
            self._store.runs.save(request)
            return
        self._start_failures.pop(request.uid, None)
        request.abandon(now)
        self._save_settled(request, Settlement.ABANDONED, now, exit_code=None)

    def _ask(self, reason: str) -> bool:
        """Ask the run a ``FIRE_RUN`` decided, as the system actor; a manual poke consumes its sentinel.

        Args:
            reason: The decision's reason (``completion``, ``safety_net`` or ``manual``).

        Returns:
            ``True`` when the ask was taken (queued or joined); ``False`` when it was refused.
        """
        # ``manual`` is the ``watch.trigger`` sentinel, which only ``watch-now`` writes, however long
        # before: a command-line ask, recorded as one rather than as a hand request (row 411).
        poke = reason == RunTrigger.MANUAL.value
        try:
            trigger = RunTrigger.CLI if poke else RunTrigger(reason)
        except ValueError:
            log.error("supervisor.watcher_reason_unknown", reason=reason)
            return False
        try:
            asked = self._runs.ask_run(self._system_actor(), trigger=trigger, options=RunOptions())
        except AppForbidden as exc:
            log.warning("supervisor.watcher_ask_refused", trigger=trigger, code=exc.code)
            return False
        log.info("supervisor.watcher_asked", uid=asked.uid, trigger=trigger, joined=asked.joined)
        # Only an operator poke (``watch-now``) eats the sentinel, as the watch daemon always did.
        if poke:
            (self._config.paths.data_dir / "watch.trigger").unlink(missing_ok=True)
        return True

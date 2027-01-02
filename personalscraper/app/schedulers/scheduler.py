"""The scheduler's tick: each scheduled job asked of the supervisor's queue at its boundaries (K8, DESIGN § 2.2).

The supervisor ticks :class:`Scheduler` under its lease. Inert while ``schedules.enabled`` is false:
nothing is asked and nothing written. A job's last boundary is kept in ``app.db``
(``schedule_state``) and written in the same transaction as its ask, so a crash neither repeats a pass
nor loses it. :class:`LiveSchedules` reads the ``schedules`` file again when it changes, so a cadence
saved in the settings needs no restart.

A job whose data a first deployment lacks (``first_fills``) is asked soon after the process starts, through the same
queue, instead of leaving the screens without it until its next boundary; a run bounds its provider calls, so the job is
asked once more a few minutes later when some is still missing.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.configuration.files import load_files
from personalscraper.app.errors import AppForbidden
from personalscraper.app.schedulers.jobs import PASS_JOBS, cadence
from personalscraper.app.store.schedule_repository import ScheduleState
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind, RunTrigger, ScheduledJob
from personalscraper.conf.models.schedules import JobId, SchedulesConfig
from personalscraper.logger import get_logger
from personalscraper.scheduler import next_fire

if TYPE_CHECKING:
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.ids import RunUid
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.conf.environment import Environment

log = get_logger("app.schedulers.scheduler")

#: The bytes of the ``schedules`` files are read again at least this often, and at once when a file was written.
OVERLAY_CHECK_S: Final = 60.0

#: A boundary this recent is on time, not missed: the supervisor's loop may be held up by a long tick.
ON_TIME_S: Final = 900.0

#: A missed boundary of a job that fires less than hourly is caught up while younger than this (O-1 A).
CATCH_UP_S: Final = 86_400.0

#: The same for a job that fires once a week or less: a machine off from Sunday to Tuesday otherwise goes two weeks
#: without its full index. Less than half a week, so that it never runs beside its next time.
WEEKLY_CATCH_UP_S: Final = 3 * 86_400.0

#: From this long between two times on, a job is a weekly one: a week, less the hour the spring change takes.
_WEEKLY: Final = timedelta(days=6, hours=12)

#: A job's first fill is looked at this long after the first tick, once the start is over.
FIRST_FILL_AFTER_S: Final = 60.0

#: Asked for its first fill, a job is looked at again this long after, for what its bounded run left.
FIRST_FILL_AGAIN_S: Final = 600.0

#: The most a process asks one first fill: the second run ends what the first one's bound left (806 synopses of 1,034 on
#: 2026-12-30). What a provider still refuses then waits for the job's own boundary.
FIRST_FILL_ASKS: Final = 2

#: The configuration key the scheduler reads.
_KEY: Final = "schedules"

#: The pass each job of :data:`PASS_JOBS` asks.
_PASS_KINDS: Final = {
    JobId.FOLLOW_DETECT: JobKind.DETECT,
    JobId.SEARCH: JobKind.SEARCH,
    JobId.GRAB: JobKind.GRAB,
    JobId.RWK: JobKind.RATIO,
}


class LiveSchedules:
    """The ``schedules`` configuration as its files say it now."""

    def __init__(self, config_dir: Path, loaded: SchedulesConfig, *, clock: Callable[[], float] = time.time) -> None:
        """Start from what the process loaded; no file is read until the first call.

        Args:
            config_dir: The configuration directory.
            loaded: The ``schedules`` configuration the process booted with.
            clock: The epoch clock.
        """
        self._config_dir = config_dir
        self._current = loaded
        self._clock = clock
        self._checked_at: float | None = None
        self._digest: str | None = None
        self._written: tuple[tuple[str, int, int], ...] = ()
        # The web's threadpool reads it from several threads.
        self._lock = threading.Lock()

    def read(self) -> SchedulesConfig:
        """Answer the configuration, reading the files again when they changed.

        A cadence just saved is answered at once: looked at once a minute only, the system page went on drawing the
        former one for up to a minute after it was saved. The bytes are read again each minute all the same, for a
        write that left the file its date and its size.

        Returns:
            The files' ``schedules``; the last one read when they cannot be read or are refused.
        """
        with self._lock:
            now = self._clock()
            written = self._writes()
            recent = self._checked_at is not None and 0 <= now - self._checked_at < OVERLAY_CHECK_S
            if recent and written == self._written:
                return self._current
            self._checked_at, self._written = now, written
            try:
                digest = self._digest_of()
                if digest != self._digest:
                    # Kept before the parse: a refused file is logged once, not once a minute.
                    self._digest = digest
                    self._current = self._parse()
            except Exception as exc:  # noqa: BLE001 — whatever is wrong with a file, the last cadences stand
                log.warning("scheduler.schedules_unreadable", error=str(exc) or type(exc).__name__)
            return self._current

    def _writes(self) -> tuple[tuple[str, int, int], ...]:
        """When each configuration file was last written, and its size then.

        Returns:
            Them, by name; none when they cannot be looked at, which reading them says.
        """
        try:
            looked = [(path.name, path.stat()) for path in sorted(self._config_dir.glob("*.json5"))]
        except OSError:
            return ()
        return tuple((name, stat.st_mtime_ns, stat.st_size) for name, stat in looked)

    def _digest_of(self) -> str:
        """Digest every configuration file: reading their bytes is cheap, parsing them is not.

        Returns:
            The SHA-256 over their names and bytes.

        Raises:
            OSError: A file cannot be read.
        """
        digest = hashlib.sha256()
        for path in sorted(self._config_dir.glob("*.json5")):
            digest.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def _parse(self) -> SchedulesConfig:
        """Read the ``schedules`` key as the loader merges it.

        Returns:
            The configuration; the default (the scheduler off) when no file holds the key.

        Raises:
            Exception: A file is missing or refused, or the key holds what the model refuses.
        """
        value: object = {}
        # In the loader's order, so ``local.json5``, read last, wins.
        for loaded in load_files(self._config_dir).values():
            value = loaded.values.get(_KEY, value)
        return SchedulesConfig.model_validate(value)


class Scheduler:
    """Asks each enabled job of the queue once per boundary of its cadence."""

    def __init__(
        self,
        *,
        store: AppStore,
        runs: RunService,
        system_actor: Callable[[], Actor],
        schedules: LiveSchedules,
        environment: Environment,
        first_fills: Mapping[JobId, Callable[[], bool]] | None = None,
        gates: Mapping[JobId, Callable[[], bool]] | None = None,
    ) -> None:
        """Build the scheduler; nothing is opened until the first tick that fires.

        Args:
            store: The environment's ``app.db`` (``schedule_state`` and the queue).
            runs: The supervisor's queue.
            system_actor: The actor the asks are made as.
            schedules: The ``schedules`` configuration.
            environment: The environment whose default cadences apply.
            first_fills: By job, whether what it fills is still missing: asked soon after the start, and the job with
                it when it answers so, then again :data:`FIRST_FILL_AGAIN_S` later while some is missing, the job
                being asked :data:`FIRST_FILL_ASKS` times at most.
            gates: By job, what it needs beside its schedule: answering ``False``, the job is off and nothing of it is
                asked.
        """
        self._store = store
        self._runs = runs
        self._system_actor = system_actor
        self._schedules = schedules
        self._environment = environment
        self._gates = dict(gates or {})
        #: The cron each job was fired on at the last tick, ``None`` for a job off; empty before it.
        self._crons: dict[JobId, str | None] = {}
        #: The first fills this process may still ask, and how many times each was asked.
        self._first_fills = dict(first_fills or {})
        self._fill_asks = dict.fromkeys(self._first_fills, 0)
        self._started_at: float | None = None

    def tick(self, now: float) -> None:
        """Ask every job whose boundary passed.

        A job met for the first time is only remembered, as of *now*: switching the scheduler on fires
        nothing at once. A job switched on or given another cadence while this process ran keeps only
        the boundaries of the last minute: what passed before was not due then.

        Args:
            now: The tick's epoch.
        """
        schedules = self._schedules.read()
        crons = {job: self._cron(job, schedules) for job in JobId}
        for job, cron in crons.items():
            if cron is None:
                continue
            state = self._store.schedules.get(job)
            if state is None:
                self._store.schedules.save(ScheduleState(job.value, now))
                continue
            if job in self._crons and self._crons[job] != cron and state.last_boundary < now - OVERLAY_CHECK_S:
                state = replace(state, last_boundary=now - OVERLAY_CHECK_S)
                self._store.schedules.save(state)
            self._fire(job, cron, state, now)
        self._crons = crons
        self._fill_first(crons, now)

    def _fill_first(self, crons: Mapping[JobId, str | None], now: float) -> None:
        """Ask each job whose data is still missing; a job that is off is left alone.

        A job asked less than :data:`FIRST_FILL_AGAIN_S` ago, here or at its own boundary, is filling it already. The
        ask joins an equal one waiting.

        Args:
            crons: The cron each job is fired on, ``None`` for a job off.
            now: The tick's epoch.
        """
        if self._started_at is None:
            self._started_at = now
        if now - self._started_at < FIRST_FILL_AFTER_S:
            return
        for job in [one for one in self._first_fills if crons[one] is not None]:
            state = self._store.schedules.get(job) or ScheduleState(job.value, now)
            asked = state.last_asked_at
            if asked is not None and asked >= self._started_at and now - asked < FIRST_FILL_AGAIN_S:
                continue
            # Out of the list whatever stops it below: only what is asked, and may be again, is put back.
            lacks = self._first_fills.pop(job)
            try:
                if lacks():
                    self._ask(job, partial(self._remember, state, now))
                    self._fill_asks[job] += 1
                    if self._fill_asks[job] < FIRST_FILL_ASKS:
                        self._first_fills[job] = lacks
            except AppForbidden as exc:
                log.warning("scheduler.ask_refused", job=job, code=exc.code)
            except Exception as exc:  # noqa: BLE001 — nothing is known of what is missing: the job's boundary stands
                log.warning("scheduler.first_fill_unread", job=job, error=str(exc) or type(exc).__name__)

    def _remember(self, state: ScheduleState, now: float, uid: RunUid) -> None:
        """Write that a job was asked outside its boundaries, which stay as they were.

        Args:
            state: Where the job stands.
            now: The tick's epoch.
            uid: The request that answers the ask.
        """
        self._store.schedules.save(replace(state, last_asked_at=now, last_uid=uid))

    def _cron(self, job: JobId, schedules: SchedulesConfig) -> str | None:
        """The cron *job* is fired on.

        Args:
            job: The job.
            schedules: The configuration.

        Returns:
            Its cron; ``None`` when the scheduler or the job is off.
        """
        if not schedules.enabled or not self._gates.get(job, lambda: True)():
            return None
        asked = cadence(job, self._environment, schedules)
        return asked.cron if asked.enabled else None

    def _fire(self, job: JobId, cron: str, state: ScheduleState, now: float) -> None:
        """Ask *job* once if a boundary passed since the last one handled, whatever the number missed.

        The latest boundary passed is the one judged: on time, it is asked; missed, it is asked while
        under a day old (three for a job that fires weekly or less), never for a job that fires hourly or
        more often, which waits for its next time; else it is written as passed.

        Args:
            job: The job.
            cron: Its cadence.
            state: Where it stands.
            now: The tick's epoch.
        """
        boundary = _latest_boundary(cron, state.last_boundary, now)
        if boundary is None:
            return
        at = boundary.timestamp()
        late = now - at
        apart = next_fire(cron, boundary) - boundary
        hourly = apart <= timedelta(hours=1)
        kept = WEEKLY_CATCH_UP_S if apart >= _WEEKLY else CATCH_UP_S
        passed = replace(state, last_boundary=at)
        if late > ON_TIME_S and (hourly or late >= kept):
            self._store.schedules.save(passed)
            log.info("scheduler.missed", job=job, boundary=boundary.isoformat())
            return
        try:
            self._ask(job, lambda uid: self._store.schedules.save(replace(passed, last_asked_at=now, last_uid=uid)))
        except AppForbidden as exc:
            # The instance refuses the write: asking again at every tick would change nothing.
            self._store.schedules.save(passed)
            log.warning("scheduler.ask_refused", job=job, code=exc.code)

    def _ask(self, job: JobId, remember: Callable[[RunUid], None]) -> None:
        """Ask one pass of *job* as the system.

        Args:
            job: The job.
            remember: Writes its boundary, inside the ask's transaction.

        Raises:
            AppForbidden: The instance refuses the write.
        """
        actor = self._system_actor()
        if job in PASS_JOBS:
            asked = self._runs.ask_acquisition(
                actor, AcquisitionJob(_PASS_KINDS[job]), trigger=RunTrigger.SCHEDULE, recording=remember
            )
        else:
            asked = self._runs.ask_job(actor, ScheduledJob(job.value), recording=remember)
        log.info("scheduler.asked", job=job, uid=asked.uid, joined=asked.joined)


def _latest_boundary(cron: str, after: float, now: float) -> datetime | None:
    """The last boundary of *cron* in ``]after, now]``, in the machine's local time.

    A time the spring change skips is read an hour later, and one the autumn change repeats is read
    once, at its first occurrence.

    Args:
        cron: A 5-field cron expression.
        after: The epoch of the last boundary handled.
        now: The tick's epoch.

    Returns:
        The boundary; ``None`` when none passed.
    """
    latest = None
    fire = next_fire(cron, datetime.fromtimestamp(after))
    while (at := fire.timestamp()) <= now:
        # In the repeated autumn hour a local time after ``after`` may name an earlier instant.
        if at > after:
            latest = fire
        fire = next_fire(cron, fire)
    return latest

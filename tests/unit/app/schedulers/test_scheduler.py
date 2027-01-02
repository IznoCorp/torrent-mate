"""Tests of the scheduler's tick (K8 P10, DESIGN § 2.2).

A ``tmp_path`` ``app.db`` and configuration directory, a clock the test moves, and the machine's
local time pinned to Europe/Paris, whose two clock changes the week tests walk through.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS
from personalscraper.app.schedulers.scheduler import LiveSchedules, Scheduler
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    JobKind,
    RunKind,
    RunRequest,
    RunTrigger,
    ScheduledJob,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.schedules import JobId, SchedulesConfig

_ACCOUNT = AccountId("account-admin")
_ADMIN = Actor.system(InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=_ACCOUNT, name="admin")
_READ_ONLY = Actor.system(InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True), account_id=_ACCOUNT, name="admin")

#: The acquisition passes, by the job's id.
_PASSES = {
    JobKind.DETECT: JobId.FOLLOW_DETECT,
    JobKind.SEARCH: JobId.SEARCH,
    JobKind.GRAB: JobId.GRAB,
    JobKind.RATIO: JobId.RWK,
}


@pytest.fixture(autouse=True)
def local_time_with_clock_changes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Read local time as Europe/Paris, whatever machine runs the test.

    Args:
        monkeypatch: Pytest's patcher.

    Yields:
        Nothing; the process's zone is restored afterwards.
    """
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _at(*moment: int) -> float:
    """The epoch of a local date and time.

    Args:
        *moment: Year, month, day, hour, minute, second.

    Returns:
        The epoch.
    """
    return datetime(*moment).timestamp()  # type: ignore[arg-type]


class _World:
    """One scheduler over a real queue, its files and its clock.

    Attributes:
        config_dir: The configuration directory.
        store: The ``app.db``.
        now: The epoch the clock reads.
        actor: Who the scheduler asks as.
        runs: The run service.
    """

    def __init__(self, root: Path) -> None:
        """Build the directory with a master that declares the ``schedules`` file.

        Args:
            root: The test's temporary directory.
        """
        self.config_dir = root / "config"
        self.config_dir.mkdir()
        (self.config_dir / "config.json5").write_text('{overlays: ["schedules.json5"]}', encoding="utf-8")
        self.write({"enabled": True})
        self.store = AppStore(root / "app.db")
        self.now = 0.0
        self.actor = _ADMIN
        self.runs = RunService(store=self.store, data_dir=root, clock=lambda: self.now)
        self.scheduler = self.restarted()

    def write(self, schedules: dict[str, object]) -> None:
        """Save the ``schedules`` file.

        Args:
            schedules: The value of its ``schedules`` key.
        """
        (self.config_dir / "schedules.json5").write_text(json.dumps({"schedules": schedules}), encoding="utf-8")

    def restarted(
        self, environment: Environment = Environment.STAGING, first_fills: dict[JobId, Callable[[], bool]] | None = None
    ) -> Scheduler:
        """A scheduler as a process just started builds it.

        Args:
            environment: The environment whose catalogue it reads.
            first_fills: What tells whether a job's data is still missing.

        Returns:
            The scheduler, which also becomes this world's.
        """
        self.scheduler = Scheduler(
            store=self.store,
            runs=self.runs,
            system_actor=lambda: self.actor,
            schedules=LiveSchedules(self.config_dir, SchedulesConfig(), clock=lambda: self.now),
            environment=environment,
            first_fills=first_fills,
            # RWK arrives off: its gate is tried on its own below.
            gates={JobId.RWK: lambda: False},
        )
        return self.scheduler

    def tick(self, now: float) -> list[RunRequest]:
        """Move the clock, tick once, and empty the queue so the next ask joins none.

        Args:
            now: The tick's epoch.

        Returns:
            What the tick asked, in the queue's order.
        """
        self.now = now
        self.scheduler.tick(now)
        asked = list(self.store.runs.queued())
        for request in asked:
            request.abandon(now)
            self.store.runs.save(request)
        return asked

    def jobs(self, now: float) -> list[JobId]:
        """Tick once.

        Args:
            now: The tick's epoch.

        Returns:
            The jobs it asked.
        """
        return [_job_of(request) for request in self.tick(now)]


def _job_of(request: RunRequest) -> JobId:
    """The scheduled job a request is the pass of.

    Args:
        request: An acquisition or a job request.

    Returns:
        The job.
    """
    if request.kind is RunKind.ACQUISITION:
        return _PASSES[request.job.kind]
    asked = request.asked_job
    assert isinstance(asked, ScheduledJob)
    return JobId(asked.job)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """A scheduler switched on, in the preprod's catalogue.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The world.
    """
    built = _World(tmp_path)
    try:
        yield built
    finally:
        built.store.close()


def _daily(days: list[date], *times: tuple[int, int]) -> list[datetime]:
    """Wall-clock times on each of *days*.

    Args:
        days: The days.
        *times: ``(hour, minute)`` pairs.

    Returns:
        The local datetimes.
    """
    return [datetime(day.year, day.month, day.day, hour, minute) for day in days for hour, minute in times]


def _expected(monday: date) -> dict[JobId, list[float]]:
    """The preprod's boundaries of one week, written out: each wall-clock time once.

    A time the spring change skips has the epoch of the hour after it, and one the autumn change
    repeats has the epoch of its first occurrence: both are what ``datetime.timestamp`` answers.

    Args:
        monday: The week's Monday.

    Returns:
        Each job's fire epochs.
    """
    week = [monday + timedelta(days=offset) for offset in range(7)]
    wednesday, sunday = [week[2]], [week[6]]
    hours = range(24)
    local = {
        JobId.INDEX_FULL: _daily(wednesday, (1, 0)),
        JobId.INDEX_ENRICH: _daily(sunday, (5, 0)),
        JobId.BACKFILL_IDS: _daily(sunday, (5, 30)),
        JobId.SUGGESTIONS_REFRESH: _daily(week, (6, 0)),
        JobId.FOLLOW_DETECT: _daily(week, (3, 30)),
        JobId.SEARCH: _daily(week, (3, 40), (15, 40)),
        JobId.GRAB: _daily(week, (3, 50), (15, 50)),
        JobId.HEALTH_CHECK: _daily(week, *[(hour, 20) for hour in hours]),
        JobId.SEED_SWEEP: _daily(week, *[(hour, 50) for hour in hours]),
        JobId.SEED_PURGE: _daily(week, (2, 0)),
        JobId.CATALOGUE_REFRESH: _daily(week, (6, 30)),
        JobId.CROSS_SEED_SWEEP: _daily(week, *[(hour, 55) for hour in hours]),
        JobId.OWED_RETRY: _daily(week, *[(hour, 55) for hour in hours]),
        JobId.PLEX_WATCHLIST: _daily(week, *[(hour, 55) for hour in hours]),
        JobId.OLD_TRACES: _daily(week, (2, 15)),
        JobId.COHERENCE_CHECK: _daily(week, (5, 20)),
    }
    return {job: sorted({moment.timestamp() for moment in moments}) for job, moments in local.items()}


@pytest.mark.parametrize(
    ("monday", "hourly_fires"),
    [(date(2026, 10, 19), 168), (date(2027, 3, 22), 167)],
    ids=["clock-goes-back", "clock-goes-forward"],
)
def test_a_week_fires_each_job_at_its_boundaries_and_only_there(world: _World, monday: date, hourly_fires: int) -> None:
    """A tick every five minutes of a week asks each job once per boundary, the clock-change day included."""
    start = datetime(monday.year, monday.month, monday.day).timestamp()
    end = datetime.combine(monday + timedelta(days=7), datetime.min.time()).timestamp()
    world.tick(start - 60)

    fired: dict[JobId, list[float]] = {job: [] for job in JobId}
    now = start
    while now < end:
        for job in world.jobs(now):
            fired[job].append(now)
        now += 300

    assert fired == {**_expected(monday), JobId.RWK: []}
    assert len(fired[JobId.HEALTH_CHECK]) == hourly_fires


def test_a_pass_is_an_acquisition_request_and_every_other_job_a_job_one(world: _World) -> None:
    """Detect, search and grab go to the acquisition lane, the rest to the jobs lane, all as the schedule."""
    world.tick(_at(2026, 11, 27, 3, 25))

    detect = world.tick(_at(2026, 11, 27, 3, 30))
    health = world.tick(_at(2026, 11, 27, 4, 20))

    assert [(request.kind, request.job) for request in detect] == [
        (RunKind.ACQUISITION, AcquisitionJob(JobKind.DETECT))
    ]
    jobs = [request for request in health if request.kind is RunKind.JOB]
    assert [request.asked_job for request in jobs] == [ScheduledJob(JobId.HEALTH_CHECK)]
    assert {(request.trigger, request.asked_by) for request in [*detect, *health]} == {(RunTrigger.SCHEDULE, _ACCOUNT)}


def test_the_boundary_and_the_ask_are_remembered_together(world: _World) -> None:
    """The row holds the boundary fired, when it was asked and the request that answered."""
    world.tick(_at(2026, 11, 27, 3, 0))

    [request] = world.tick(_at(2026, 11, 27, 3, 20, 30))

    state = world.store.schedules.get(JobId.HEALTH_CHECK)
    assert state is not None
    assert (state.last_boundary, state.last_asked_at, state.last_uid) == (
        _at(2026, 11, 27, 3, 20),
        _at(2026, 11, 27, 3, 20, 30),
        request.uid,
    )


def test_an_ask_still_waiting_is_joined(world: _World) -> None:
    """A pass asked by hand and not started yet answers the schedule's: nothing is queued twice."""
    world.tick(_at(2026, 11, 27, 3, 25))
    world.now = _at(2026, 11, 27, 3, 29)
    waiting = world.runs.ask_acquisition(_ADMIN, AcquisitionJob(JobKind.DETECT)).uid

    world.now = _at(2026, 11, 27, 3, 30)
    world.scheduler.tick(world.now)

    state = world.store.schedules.get(JobId.FOLLOW_DETECT)
    assert [request.uid for request in world.store.runs.queued()] == [waiting]
    assert state is not None and state.last_uid == waiting


def test_switched_off_it_fires_nothing_and_writes_nothing(world: _World) -> None:
    """``schedules.enabled: false``: a day of ticks leaves the queue and ``schedule_state`` empty."""
    world.write({"enabled": False})

    asked = [job for minute in range(0, 24 * 60, 10) for job in world.jobs(_at(2026, 11, 27, 0, 0) + minute * 60)]

    assert asked == []
    assert world.store.schedules.all() == ()


def test_a_job_switched_off_is_not_fired(world: _World) -> None:
    """One job off: the others keep their boundaries."""
    world.write({"enabled": True, "jobs": {"health-check": {"enabled": False}}})
    world.tick(_at(2026, 11, 27, 4, 0))

    assert JobId.HEALTH_CHECK not in world.jobs(_at(2026, 11, 27, 4, 20))
    assert world.jobs(_at(2026, 11, 27, 4, 50)) == [JobId.SEED_SWEEP]


def test_a_first_start_fires_nothing_and_remembers_now(world: _World) -> None:
    """Switched on at any time, no job is due: each one's last boundary is that instant."""
    now = _at(2026, 11, 27, 3, 40)

    assert world.jobs(now) == []
    assert {(state.job, state.last_boundary) for state in world.store.schedules.all()} == {
        (job.value, now) for job in JobId if job is not JobId.RWK
    }


def test_a_first_start_in_the_repeated_hour_fires_nothing(world: _World) -> None:
    """A time that passed before the first start stays passed, the autumn change included."""
    world.write({"enabled": True, "jobs": {"seed-purge": {"cron": "30 2 * * *"}}})
    start = datetime(2026, 10, 25, 2, 10, fold=1).timestamp()
    world.tick(start)

    assert JobId.SEED_PURGE not in world.jobs(start + 2)


def test_switched_on_again_it_fires_none_of_what_passed_meanwhile(world: _World) -> None:
    """Off then on: what passed while it was off was another scheduler's, and is not caught up."""
    world.tick(_at(2026, 11, 27, 1, 0))
    world.write({"enabled": False})
    world.tick(_at(2026, 11, 27, 1, 2))

    world.write({"enabled": True})

    assert world.jobs(_at(2026, 11, 27, 12, 0)) == []
    assert world.jobs(_at(2026, 11, 27, 12, 20)) == [JobId.HEALTH_CHECK]


def test_a_crash_before_the_commit_loses_nothing(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The boundary and the ask are one transaction: neither survives alone, and the next tick asks once."""
    world.tick(_at(2026, 11, 27, 4, 0))
    saved = world.store.schedules.save

    def crash(*_args: object) -> None:
        """Stand for the process dying as it writes the boundary."""
        raise RuntimeError("died")

    monkeypatch.setattr(world.store.schedules, "save", crash)
    with pytest.raises(RuntimeError):
        world.tick(_at(2026, 11, 27, 4, 20))
    assert world.store.runs.queued() == ()
    monkeypatch.setattr(world.store.schedules, "save", saved)

    assert world.jobs(_at(2026, 11, 27, 4, 20, 2)) == [JobId.HEALTH_CHECK]


def test_a_crash_inside_the_ask_keeps_the_boundary_owed(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """No boundary is written without its ask: the pass is not lost, and the next tick asks it once."""
    world.tick(_at(2026, 11, 27, 4, 0))
    before = world.store.schedules.get(JobId.HEALTH_CHECK)
    inserted = world.store.runs.insert

    def crash(*_args: object) -> None:
        """Stand for the process dying as it queues the request."""
        raise RuntimeError("died")

    monkeypatch.setattr(world.store.runs, "insert", crash)
    with pytest.raises(RuntimeError):
        world.tick(_at(2026, 11, 27, 4, 20))
    assert world.store.schedules.get(JobId.HEALTH_CHECK) == before
    monkeypatch.setattr(world.store.runs, "insert", inserted)

    assert world.jobs(_at(2026, 11, 27, 4, 20, 2)) == [JobId.HEALTH_CHECK]


def test_a_restart_after_the_ask_repeats_nothing(world: _World) -> None:
    """A scheduler started again just after an ask reads the boundary and stays quiet."""
    world.tick(_at(2026, 11, 27, 4, 0))
    assert world.jobs(_at(2026, 11, 27, 4, 20)) == [JobId.HEALTH_CHECK]
    world.restarted()

    assert world.jobs(_at(2026, 11, 27, 4, 20, 2)) == []


def test_a_stop_of_three_hours_over_a_daily_boundary_fires_it_once(world: _World) -> None:
    """The detect missed while the supervisor was down runs once when it is back."""
    world.tick(_at(2026, 11, 27, 2, 55))
    world.restarted()

    caught_up = world.jobs(_at(2026, 11, 27, 5, 55))

    assert caught_up.count(JobId.FOLLOW_DETECT) == 1
    assert JobId.FOLLOW_DETECT not in world.jobs(_at(2026, 11, 27, 5, 56))


def test_a_weekly_job_missed_for_up_to_three_days_runs_once(world: _World) -> None:
    """The machine off from the night of its time: two weeks without a full index otherwise."""
    world.tick(_at(2026, 12, 2, 0, 0))
    world.restarted()

    back = _at(2026, 12, 5, 0, 30)
    assert world.jobs(back).count(JobId.INDEX_FULL) == 1
    assert all(JobId.INDEX_FULL not in world.jobs(back + 3600 * hour) for hour in range(1, 96))
    assert world.jobs(_at(2026, 12, 9, 1, 0)).count(JobId.INDEX_FULL) == 1


def test_a_weekly_job_missed_for_longer_waits_for_its_next_week(world: _World) -> None:
    """Three days ago or more, its boundary is written as passed."""
    # Wednesday 2 December 2026, 01:00 is the preprod's full index.
    world.tick(_at(2026, 12, 2, 0, 0))
    world.restarted()

    assert JobId.INDEX_FULL not in world.jobs(_at(2026, 12, 5, 1, 0))
    state = world.store.schedules.get(JobId.INDEX_FULL)
    assert state is not None
    assert (state.last_boundary, state.last_asked_at) == (_at(2026, 12, 2, 1, 0), None)


def test_a_daily_job_stopped_for_thirty_hours_runs_once_for_its_latest_boundary(world: _World) -> None:
    """Two detects missed, the later one under a day old: one pass, not two."""
    world.tick(_at(2026, 11, 27, 2, 55))
    world.restarted()

    caught_up = world.jobs(_at(2026, 11, 28, 8, 55))

    assert caught_up.count(JobId.FOLLOW_DETECT) == 1
    state = world.store.schedules.get(JobId.FOLLOW_DETECT)
    assert state is not None and state.last_boundary == _at(2026, 11, 28, 3, 30)


def test_an_hourly_job_never_catches_up(world: _World) -> None:
    """A missed health check waits for its next hour, however recent its boundary."""
    world.tick(_at(2026, 11, 27, 4, 0))
    world.restarted()

    assert world.jobs(_at(2026, 11, 27, 4, 40)) == []
    assert world.jobs(_at(2026, 11, 27, 4, 50)) == [JobId.SEED_SWEEP]


def test_a_tick_held_up_for_a_few_minutes_still_fires(world: _World) -> None:
    """A loop busy over a boundary asks it late: that is no missed pass."""
    world.tick(_at(2026, 11, 27, 4, 0))

    assert world.jobs(_at(2026, 11, 27, 4, 30)) == [JobId.HEALTH_CHECK]


def test_a_job_whose_data_is_missing_is_asked_soon_after_the_start(world: _World) -> None:
    """A first deployment at 10:00 does not wait for 06:00 the next day, nor delays the start; its boundary stands."""
    looked: list[float] = []

    def lacks() -> bool:
        looked.append(world.now)
        return True

    world.restarted(first_fills={JobId.SUGGESTIONS_REFRESH: lacks})
    assert world.jobs(_at(2026, 11, 27, 10, 0)) == []
    assert looked == []

    assert world.jobs(_at(2026, 11, 27, 10, 1)) == [JobId.SUGGESTIONS_REFRESH]
    assert world.jobs(_at(2026, 11, 27, 10, 2)) == []
    assert len(looked) == 1
    assert JobId.SUGGESTIONS_REFRESH in world.jobs(_at(2026, 11, 28, 6, 0))


def test_what_a_first_fill_left_is_asked_again_within_the_hour(world: _World) -> None:
    """The job's calls are bounded: 806 synopses waited for the next day after the first run (2026-12-30)."""
    left = [True, True]
    world.restarted(first_fills={JobId.SUGGESTIONS_REFRESH: lambda: left.pop(0)})
    asked = [
        minute
        for minute in range(60)
        if JobId.SUGGESTIONS_REFRESH in world.jobs(_at(2026, 11, 27, 10, 0) + 60 * minute)
    ]

    assert asked == [1, 11]
    assert left == []


def test_a_first_fill_no_run_ends_is_left_to_its_boundary(world: _World) -> None:
    """A provider that refuses is not asked all day long."""
    world.restarted(first_fills={JobId.SUGGESTIONS_REFRESH: lambda: True})
    asked = [
        minute
        for minute in range(180)
        if JobId.SUGGESTIONS_REFRESH in world.jobs(_at(2026, 11, 27, 10, 0) + 60 * minute)
    ]

    assert asked == [1, 11]


def _unreadable() -> bool:
    """A look whose store cannot be read."""
    raise OSError("unreadable")


@pytest.mark.parametrize("lacks", [lambda: False, _unreadable], ids=["filled", "unreadable"])
def test_a_job_whose_data_is_there_or_unknown_waits_for_its_time(world: _World, lacks: Callable[[], bool]) -> None:
    """Nothing is asked outside the boundaries unless the data is known to be missing."""
    world.restarted(first_fills={JobId.SUGGESTIONS_REFRESH: lacks})
    world.tick(_at(2026, 11, 27, 10, 0))

    assert world.jobs(_at(2026, 11, 27, 10, 1)) == []


def test_a_job_switched_off_is_not_filled(world: _World) -> None:
    """The scheduler or the job off: its data stays missing, as it was asked."""
    world.write({"enabled": True, "jobs": {"suggestions-refresh": {"enabled": False}}})
    world.restarted(first_fills={JobId.SUGGESTIONS_REFRESH: lambda: True})
    world.tick(_at(2026, 11, 27, 10, 0))

    assert world.jobs(_at(2026, 11, 27, 10, 1)) == []


def test_a_job_just_asked_at_its_boundary_is_not_asked_twice(world: _World) -> None:
    """Started a minute before its time, the job's own pass fills what is missing."""
    world.tick(_at(2026, 11, 27, 5, 0))
    world.restarted(first_fills={JobId.SUGGESTIONS_REFRESH: lambda: True})
    world.tick(_at(2026, 11, 27, 5, 59, 30))

    assert world.jobs(_at(2026, 11, 27, 6, 0)) == [JobId.SUGGESTIONS_REFRESH]
    assert world.jobs(_at(2026, 11, 27, 6, 1)) == []


def test_a_saved_cadence_is_followed_within_a_minute(world: _World) -> None:
    """The file is read again when it changes, with no restart."""
    world.tick(_at(2026, 11, 27, 10, 0))
    world.write({"enabled": True, "jobs": {"index-full": {"cron": "5 10 * * *"}}})

    assert world.jobs(_at(2026, 11, 27, 10, 1)) == []
    assert world.jobs(_at(2026, 11, 27, 10, 5)) == [JobId.INDEX_FULL]


def test_a_saved_cadence_is_answered_at_once(world: _World) -> None:
    """Système drew the former cadence for up to a minute after the setting was saved."""
    schedules = LiveSchedules(world.config_dir, SchedulesConfig(), clock=lambda: world.now)
    schedules.read()
    world.write({"enabled": True, "jobs": {"index-full": {"cron": "5 10 * * *"}}})

    assert schedules.read().jobs[JobId.INDEX_FULL].cron == "5 10 * * *"


def test_a_cadence_saved_over_a_time_already_gone_fires_nothing(world: _World) -> None:
    """Moving a job to an earlier hour of the day does not run it at once: nothing was missed."""
    world.tick(_at(2026, 11, 27, 10, 0))
    world.write({"enabled": True, "jobs": {"library-catalogue-refresh": {"cron": "0 8 * * *"}}})

    assert world.jobs(_at(2026, 11, 27, 10, 2)) == []


def test_a_cadence_saved_just_before_its_time_still_fires(world: _World) -> None:
    """A time that passes between the save and the next read of the file is not lost."""
    world.tick(_at(2026, 11, 27, 10, 4, 5))
    world.write({"enabled": True, "jobs": {"index-full": {"cron": "5 10 * * *"}}})

    assert world.jobs(_at(2026, 11, 27, 10, 5, 8)) == [JobId.INDEX_FULL]


@pytest.mark.parametrize(
    "broken",
    ["{schedules: ", '{schedules: {enabled: true, jobs: {"health-check": {cron: "nope"}}}}'],
    ids=["not-json5", "refused-cron"],
)
def test_an_unreadable_file_keeps_the_last_cadences(world: _World, broken: str) -> None:
    """A file half written or refused changes nothing."""
    world.tick(_at(2026, 11, 27, 4, 0))
    (world.config_dir / "schedules.json5").write_text(broken, encoding="utf-8")

    assert world.jobs(_at(2026, 11, 27, 4, 20)) == [JobId.HEALTH_CHECK]


def test_a_refused_ask_is_not_retried_at_every_tick(world: _World) -> None:
    """A read-only instance refuses the ask: the boundary is passed, nothing is queued, the tick goes on."""
    world.tick(_at(2026, 11, 27, 4, 0))
    world.actor = _READ_ONLY

    assert world.jobs(_at(2026, 11, 27, 4, 20)) == []
    state = world.store.schedules.get(JobId.HEALTH_CHECK)
    assert state is not None
    assert (state.last_boundary, state.last_asked_at) == (_at(2026, 11, 27, 4, 20), None)


def test_a_gated_job_is_asked_only_while_its_gate_is_open(world: _World) -> None:
    """RWK's pass is not even asked while it is off; turned on, what passed while it was off is not asked."""
    open_ = [False]
    world.write({"enabled": True})
    scheduler = Scheduler(
        store=world.store,
        runs=world.runs,
        system_actor=lambda: world.actor,
        schedules=LiveSchedules(world.config_dir, SchedulesConfig(), clock=lambda: world.now),
        environment=Environment.PROD,
        gates={JobId.RWK: lambda: open_[0]},
    )
    world.scheduler = scheduler
    start = datetime(2027, 1, 4, 0, 0).timestamp()

    asked = [job for hour in range(9) for job in world.jobs(start + hour * 3600)]
    assert JobId.RWK not in asked

    open_[0] = True
    asked = [job for hour in range(9, 14) for job in world.jobs(start + hour * 3600 + 2700)]
    assert asked.count(JobId.RWK) == 1

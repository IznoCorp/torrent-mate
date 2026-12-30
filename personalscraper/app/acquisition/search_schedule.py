"""When the search pass runs here, and so when a waiting row is really searched next.

A row's cadence tier says from when a pass MAY take it; the scheduler says when a pass runs. The date
a person is promised is neither alone: it is the first pass whose own gate lets the row through, at the
row's age THEN. Read in one place, by « Suivis » and by the queue's cards (:func:`next_search`), so one
film never carries two next searches.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Final

from personalscraper.acquire.cadence import Cadence, is_due_by_cadence, next_search_at
from personalscraper.acquire.domain import WantedItem
from personalscraper.app.schedulers.jobs import cadence
from personalscraper.conf.environment import Environment, current_environment
from personalscraper.conf.models.schedules import JobId, SchedulesConfig
from personalscraper.scheduler import next_fire

#: How long after its minute a pass reads its clock: the supervisor's tick, then the runner's start, 3 to 5 s.
#: A row searched in the first seconds of a pass is due at the same pass a whole number of days later.
PASS_START_SECONDS: Final = 4


def search_crons(environment: Environment, schedules: SchedulesConfig) -> tuple[str, str | None]:
    """The search's cadence, and whether the scheduler fires it here.

    Args:
        environment: The environment whose schedule is read.
        schedules: Its ``schedules`` configuration.

    Returns:
        ``(cadence, scheduled cron)``: the search's cron, and the same cron when something schedules
        it here, else ``None``.
    """
    search = cadence(JobId.SEARCH, environment, schedules)
    return search.cron, scheduled_cron(JobId.SEARCH, environment, schedules)


def scheduled_cron(job: JobId, environment: Environment, schedules: SchedulesConfig) -> str | None:
    """The cron the scheduler fires a job by here.

    Args:
        job: The job.
        environment: The environment whose schedule is read.
        schedules: Its ``schedules`` configuration.

    Returns:
        The expression; ``None`` when nothing fires the job here.
    """
    asked = cadence(job, environment, schedules)
    return asked.cron if schedules.enabled and asked.enabled else None


class ScheduledPasses:
    """The passes of a job to come, as the scheduler of this environment fires them."""

    def __init__(
        self,
        schedules: Callable[[], SchedulesConfig],
        job: JobId = JobId.SEARCH,
        *,
        environment: Callable[[], Environment] = current_environment,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind the passes to the configuration they are read from.

        Args:
            schedules: Reads the ``schedules`` configuration in force now.
            job: The job.
            environment: The environment whose schedule is read.
            clock: The epoch clock.
        """
        self._schedules = schedules
        self._job = job
        self._environment = environment
        self._clock = clock

    def first_from(self, due: float) -> int | None:
        """The first pass to come whose clock reads *due* or later.

        A due time already passed waits for the next pass. A pass reads its clock
        :data:`PASS_START_SECONDS` after its minute: a row due within them is that pass's.

        Args:
            due: When the row's own cadence makes it due, epoch seconds.

        Returns:
            The pass's minute, epoch seconds; ``None`` where the job is not scheduled.
        """
        cron = scheduled_cron(self._job, self._environment(), self._schedules())
        if cron is None:
            return None
        # ``next_fire`` is strict and drops the seconds: a second earlier, a boundary at that very second counts.
        after = max(self._clock(), due - PASS_START_SECONDS - 1)
        return int(next_fire(cron, datetime.fromtimestamp(after)).timestamp())


def next_search(
    rows: Sequence[WantedItem],
    cadence: Cadence,
    *,
    now: int,
    search_fire: Callable[[float], int | None] | None,
    released_at: int | None = None,
) -> int | None:
    """When a search pass takes the first of some waiting rows: the pass whose own gate lets one through.

    THE GATE IS ASKED AT THE PASS'S TIME, never now: a row ages while it waits, and one that leaves its tier
    before the pass (72 h, 14 days) keeps the next tier's gap, a day or a week longer.

    Args:
        rows: The rows waiting on a search, each already searched once; at least one.
        cadence: The cadence that governs them.
        now: The instant the date is asked at, epoch seconds.
        search_fire: The first pass at or after a due time (:meth:`ScheduledPasses.first_from`); ``None`` to answer
            the due time itself, read without a schedule.
        released_at: The release of the film the rows ask for, epoch seconds; ``None`` for a show's rows.

    Returns:
        The instant, epoch seconds; ``None`` where the job is not scheduled.
    """
    at = now
    # A pass that takes none of them met a row that had just left its tier, or its film's first months: once each.
    for _ in range(len(rows) * (len(cadence.tiers) + 1) + 1):
        due = min(
            next_search_at(
                cadence,
                now=at,
                enqueued_at=row.enqueued_at,
                last_search_at=row.last_search_at,
                last_outcome=row.last_search_outcome,
                outage_streak=row.outage_streak,
                released_at=released_at,
            )
            for row in rows
        )
        if search_fire is None:
            return due
        fire = search_fire(due)
        if fire is None:
            return None
        at = fire + PASS_START_SECONDS
        if any(
            is_due_by_cadence(
                cadence,
                now=at,
                enqueued_at=row.enqueued_at,
                last_search_at=row.last_search_at,
                last_outcome=row.last_search_outcome,
                outage_streak=row.outage_streak,
                released_at=released_at,
            )
            for row in rows
        ):
            return fire
    return None

"""When the search pass runs here, and so when a waiting row is really searched next.

A row's cadence tier says from when a pass MAY take it; the scheduler says when a pass runs. The date
a person is promised is neither alone: it is the first pass at or after the row's due time. Read in
one place, by « Suivis » and by the queue's cards, so one film never carries two next searches.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime

from personalscraper.app.schedulers.jobs import cadence
from personalscraper.conf.environment import Environment, current_environment
from personalscraper.conf.models.schedules import JobId, SchedulesConfig
from personalscraper.scheduler import next_fire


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
    return search.cron, search.cron if schedules.enabled and search.enabled else None


class SearchFires:
    """The search passes to come, as the scheduler of this environment fires them."""

    def __init__(
        self,
        schedules: Callable[[], SchedulesConfig],
        *,
        environment: Callable[[], Environment] = current_environment,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind the passes to the configuration they are read from.

        Args:
            schedules: Reads the ``schedules`` configuration in force now.
            environment: The environment whose schedule is read.
            clock: The epoch clock.
        """
        self._schedules = schedules
        self._environment = environment
        self._clock = clock

    def first_from(self, due: float) -> int | None:
        """The first pass that finds a row due at *due*.

        A due time already passed waits for the next pass. A pass that fires at the very minute the row
        becomes due takes it; one that fires a second before does not (the pass gates each row by its
        own tier), so the row waits for the one after.

        Args:
            due: When the row's own cadence makes it due, epoch seconds.

        Returns:
            The pass's instant, epoch seconds; ``None`` where no search is scheduled.
        """
        _, cron = search_crons(self._environment(), self._schedules())
        if cron is None:
            return None
        now = self._clock()
        if due <= now:
            return int(next_fire(cron, datetime.fromtimestamp(now)).timestamp())
        # ``next_fire`` is strict and drops the seconds: a second earlier, a boundary at the due minute counts.
        return int(next_fire(cron, datetime.fromtimestamp(due - 1)).timestamp())

"""``ScheduledPasses``: the search pass that really takes a row, from its due time and the job's cron.

One film said « le 26 décembre » in « À traiter » (its due time) and « à 3 h 40 » the 27th in « Suivis »
(the job's next fire). The date a person is promised is the first pass at or after the due time.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

import pytest

from personalscraper.acquire.cadence import Cadence, CadenceTier, is_due_by_cadence
from personalscraper.acquire.domain import WantedItem
from personalscraper.app.acquisition.search_schedule import (
    PASS_START_SECONDS,
    ScheduledPasses,
    next_search,
    scheduled_cron,
)
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.schedules import JobId, JobScheduleConfig, SchedulesConfig
from personalscraper.core.identity import MediaRef

#: The search runs twice a day, at 03:40 and 15:40, the machine's local time.
CRON = "40 3,15 * * *"
#: The read is made on the evening of 26 December.
NOW = datetime(2026, 12, 26, 18, 0)


def _fires(*, enabled: bool = True, searched: bool = True) -> Callable[[float], int | None]:
    """The passes of an environment whose search runs on ``CRON``."""
    schedules = SchedulesConfig(enabled=enabled, jobs={JobId.SEARCH: JobScheduleConfig(enabled=searched, cron=CRON)})
    return ScheduledPasses(lambda: schedules, environment=lambda: Environment.PROD, clock=NOW.timestamp).first_from


@pytest.mark.parametrize(
    ("due", "expected"),
    [
        # Due earlier the same day, no pass left before the night's.
        (datetime(2026, 12, 26, 16, 5), datetime(2026, 12, 27, 3, 40)),
        # Due in the evening: the night's pass too.
        (datetime(2026, 12, 26, 21, 0), datetime(2026, 12, 27, 3, 40)),
        # Due between the two passes of the next day.
        (datetime(2026, 12, 27, 4, 0), datetime(2026, 12, 27, 15, 40)),
        # Due at the very minute a pass fires: that pass takes it.
        (datetime(2026, 12, 27, 15, 40), datetime(2026, 12, 27, 15, 40)),
        # Due in the seconds the pass takes to start: it reads its clock after them, and takes it.
        (datetime(2026, 12, 27, 15, 40, 3), datetime(2026, 12, 27, 15, 40)),
        # Due once it has started: the next one does.
        (datetime(2026, 12, 27, 15, 40, 5), datetime(2026, 12, 28, 3, 40)),
    ],
)
def test_the_pass_said_is_the_first_that_finds_the_row_due(due: datetime, expected: datetime) -> None:
    """The first boundary of the cron at or after the due time, never one already passed."""
    fire = _fires()(due.timestamp())

    assert fire is not None
    assert datetime.fromtimestamp(fire) == expected


@pytest.mark.parametrize("off", [{"enabled": False}, {"searched": False}])
def test_no_date_is_said_where_no_search_is_scheduled(off: dict[str, bool]) -> None:
    """The scheduler off, or the search job off: nothing will search the row, so no date is promised."""
    assert _fires(**off)(NOW.timestamp()) is None


def _row(created: datetime, searched: datetime) -> WantedItem:
    """A film waiting on a search, already searched once."""
    return WantedItem(
        media_ref=MediaRef(tmdb_id=1),
        followed_id=1,
        kind="movie",
        status="pending",
        enqueued_at=int(created.timestamp()),
        last_search_at=int(searched.timestamp()),
    )


def test_the_date_of_several_rows_is_the_first_pass_whose_gate_lets_one_through() -> None:
    """Whatever the rows' ages, it is the pass a walk of every pass finds: the first at which one row is due."""
    hour = 3_600
    cadence = Cadence(
        tiers=(
            CadenceTier(72 * hour, 2 * hour),
            CadenceTier(336 * hour, 24 * hour),
            CadenceTier(720 * hour, 168 * hour),
        ),
        cutoff_s=720 * hour,
    )
    passes = [datetime(2026, 12, 27) + timedelta(days=day, hours=at, minutes=40) for day in range(16) for at in (3, 15)]
    searched = [NOW - timedelta(minutes=step) for step in (5, 140, 1_300, 7_000)]
    ages = [timedelta(hours=age) for age in (1, 60, 70, 71.9, 73, 320, 330, 335.5, 340, 800)]
    rows = [_row(NOW - age, max(at, NOW - age)) for age in ages for at in searched]

    def walked(waiting: list[WantedItem]) -> datetime:
        """The first pass at which one of the rows is due, every pass asked in turn."""
        return next(
            one
            for one in passes
            if any(
                is_due_by_cadence(
                    cadence,
                    now=int(one.timestamp()) + PASS_START_SECONDS,
                    enqueued_at=row.enqueued_at,
                    last_search_at=row.last_search_at,
                )
                for row in waiting
            )
        )

    for waiting in [[row] for row in rows] + [list(pair) for pair in zip(rows, rows[7:], strict=False)]:
        said = next_search(waiting, cadence, now=int(NOW.timestamp()), search_fire=_fires())
        assert said is not None
        assert datetime.fromtimestamp(said) == walked(waiting)


@pytest.mark.parametrize(
    ("enabled", "job_enabled", "said"), [(True, True, CRON), (False, True, None), (True, False, None)]
)
def test_a_job_s_cron_is_said_only_where_something_fires_it(enabled: bool, job_enabled: bool, said: str | None) -> None:
    """The scheduler off, or the job: a frequency announced there would be a lie."""
    job = JobId.SUGGESTIONS_REFRESH
    schedules = SchedulesConfig(enabled=enabled, jobs={job: JobScheduleConfig(enabled=job_enabled, cron=CRON)})
    assert scheduled_cron(job, Environment.PROD, schedules) == said


def test_the_retry_of_what_is_owed_runs_at_its_own_minute() -> None:
    """Due at 22:17, tried by the pass of 22:55; what is due already waits for that pass too."""
    now = datetime(2026, 12, 29, 21, 20)
    schedules = SchedulesConfig(enabled=True)
    fires = ScheduledPasses(
        lambda: schedules, JobId.OWED_RETRY, environment=lambda: Environment.DEV, clock=now.timestamp
    ).first_from

    said = [fires(due.timestamp()) for due in (datetime(2026, 12, 29, 22, 17), datetime(2026, 12, 29, 20, 0))]

    minutes = {datetime.fromtimestamp(one).minute for one in said if one is not None}
    assert len(minutes) == 1 and None not in said
    assert datetime.fromtimestamp(said[0] or 0).hour in (22, 23) and datetime.fromtimestamp(said[1] or 0).hour == 21

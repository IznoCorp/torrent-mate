"""``SearchFires``: the search pass that really takes a row, from its due time and the job's cron.

One film said « le 26 décembre » in « À traiter » (its due time) and « à 3 h 40 » the 27th in « Suivis »
(the job's next fire). The date a person is promised is the first pass at or after the due time.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import pytest

from personalscraper.app.acquisition.search_schedule import SearchFires
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.schedules import JobId, JobScheduleConfig, SchedulesConfig

#: The search runs twice a day, at 03:40 and 15:40, the machine's local time.
CRON = "40 3,15 * * *"
#: The read is made on the evening of 26 December.
NOW = datetime(2026, 12, 26, 18, 0)


def _fires(*, enabled: bool = True, searched: bool = True) -> Callable[[float], int | None]:
    """The passes of an environment whose search runs on ``CRON``."""
    schedules = SchedulesConfig(enabled=enabled, jobs={JobId.SEARCH: JobScheduleConfig(enabled=searched, cron=CRON)})
    return SearchFires(lambda: schedules, environment=lambda: Environment.PROD, clock=NOW.timestamp).first_from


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
        # Due seconds after it fired: the next one does.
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

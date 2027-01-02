"""A whole year of schedules on a clock the test moves: each pass at its hour, once, whatever the calendar does.

2028 is a leap year. The machine reboots every Monday at 05:00 and stays off a week in July.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta

from personalscraper.conf.models.schedules import JobId
from tests.unit.app.schedulers.test_scheduler import (  # noqa: F401 — fixtures
    _World,
    local_time_with_clock_changes,
    world,
)

_HALF_HOUR = 1800
_BOOT_S = 240
_OFF, _ON = datetime(2028, 7, 10, 12), datetime(2028, 7, 17, 12)

#: Each job followed, its cron, and the days it runs on with its hour, written apart from any cron library.
_CALENDAR: dict[JobId, tuple[str, Callable[[date], bool], tuple[int, int]]] = {
    JobId.INDEX_FULL: ("0 1 31 * *", lambda day: day.day == 31, (1, 0)),
    JobId.INDEX_ENRICH: ("0 4 29 2 *", lambda day: (day.month, day.day) == (2, 29), (4, 0)),
    JobId.BACKFILL_IDS: ("30 5 * * 0", lambda day: day.weekday() == 6, (5, 30)),
    JobId.SUGGESTIONS_REFRESH: ("0 0 * * *", lambda day: True, (0, 0)),
    JobId.SEED_PURGE: ("30 2 * * *", lambda day: True, (2, 30)),
    JobId.CATALOGUE_REFRESH: ("0 5 * * *", lambda day: True, (5, 0)),
}


def test_a_leap_year_runs_each_pass_at_its_hour_and_once(world: _World) -> None:  # noqa: F811 — the fixture
    """The 31st, 29 February, the new year, both clock changes, a reboot each Monday at 05:00, a week off."""
    crons = {job.value: {"enabled": job in _CALENDAR} for job in JobId}
    for job, (cron, _, _) in _CALENDAR.items():
        crons[job.value] = {"enabled": True, "cron": cron}
    world.write({"enabled": True, "jobs": crons})
    start, end = datetime(2027, 12, 30), datetime(2029, 1, 3)
    world.tick(start.timestamp() - 60)

    ran: dict[JobId, list[datetime]] = {job: [] for job in _CALENDAR}
    now, off = start.timestamp(), False
    while now < end.timestamp():
        moment = datetime.fromtimestamp(now)
        at = now
        if _OFF <= moment < _ON:
            off = True
            now += _HALF_HOUR
            continue
        if off or (moment.weekday(), moment.hour, moment.minute) == (0, 5, 0):
            world.restarted()
            off, at = False, now + _BOOT_S
        for job in world.jobs(at):
            state = world.store.schedules.get(job)
            assert state is not None
            ran[job].append(datetime.fromtimestamp(state.last_boundary))
        now += _HALF_HOUR

    days = [start.date() + timedelta(days=offset) for offset in range((end - start).days)]
    for job, (_, runs_on, (hour, minute)) in _CALENDAR.items():
        due = [datetime(day.year, day.month, day.day, hour, minute) for day in days if runs_on(day)]
        # Of the week off, the last time alone is caught up: within the day, within three for a weekly pass or a rarer.
        late = timedelta(days=1 if len(due) > 60 else 3)
        kept = [at for at in due if not _OFF <= at < _ON or _ON - at < late]
        # The hour the spring change skips is run at the hour after it.
        assert ran[job] == [datetime.fromtimestamp(at.timestamp()) for at in kept], job
    assert len(ran[JobId.INDEX_FULL]) == 8
    assert ran[JobId.INDEX_ENRICH] == [datetime(2028, 2, 29, 4)]

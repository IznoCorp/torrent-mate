"""How often a waiting request is really searched, pass after pass, and that the date said is that pass's.

Production's passes run at 03:10 and 15:10. A request searched a few seconds after its pass began was, a day or a week
later to the minute, those seconds short: a daily tier ran every 36 hours, a weekly one every seven days and a half.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from personalscraper.acquire.cadence import Cadence, is_due_by_cadence
from personalscraper.acquire.desired import cadence_from_config
from personalscraper.acquire.domain import WantedItem
from personalscraper.app.acquisition.search_schedule import PASS_START_SECONDS, ScheduledPasses, next_search
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.acquire import CadenceConfig
from personalscraper.conf.models.schedules import JobId, JobScheduleConfig, SchedulesConfig
from personalscraper.core.identity import MediaRef

#: Production's own cadence, the shipped default: 2 h for three days, a day until the fourteenth, then a week.
_CADENCE: Cadence = cadence_from_config(CadenceConfig())
#: How long after its pass's minute a request late in the queue is stamped.
_IN_THE_PASS = timedelta(minutes=2, seconds=30)


def _searches(asked: datetime, start: datetime, days: int, **facts: int | None) -> list[datetime]:
    """Walk every pass from *start*, searching the request whenever its gate lets it through; check each date said."""
    schedules = SchedulesConfig(enabled=True, jobs={JobId.SEARCH: JobScheduleConfig(cron="10 3,15 * * *")})
    searched: list[datetime] = []
    last: int | None = None
    said: int | None = None
    for day in range(days):
        for hour in (3, 15):
            fire = start.replace(hour=hour, minute=10, second=0) + timedelta(days=day)
            if fire < start:
                continue
            now = int(fire.timestamp()) + PASS_START_SECONDS
            enqueued = int(asked.timestamp())
            if not is_due_by_cadence(_CADENCE, now=now, enqueued_at=enqueued, last_search_at=last, **facts):
                assert said is None or fire.timestamp() < said, f"{fire}: announced, and not searched"
                continue
            assert said is None or said == fire.timestamp(), f"{fire}: searched, announced for {said}"
            searched.append(fire)
            last = int((fire + _IN_THE_PASS).timestamp())
            row = WantedItem(
                media_ref=MediaRef(tmdb_id=1),
                kind="movie",
                status="pending",
                enqueued_at=enqueued,
                followed_id=1,
                last_search_at=last,
            )
            clock = float(last)
            fires = ScheduledPasses(lambda: schedules, environment=lambda: Environment.PROD, clock=lambda: clock)
            said = next_search((row,), _CADENCE, now=last, search_fire=fires.first_from, **facts)
    return searched


def _gaps(searched: list[datetime]) -> list[float]:
    """The hours between each search and the next."""
    return [(after - before).total_seconds() / 3600 for before, after in zip(searched, searched[1:], strict=False)]


@pytest.mark.parametrize(("age", "gap"), [(1, 12.0), (5, 24.0), (20, 168.0), (60, 168.0)])
def test_a_request_is_searched_at_its_tier_s_own_rhythm(age: int, gap: float) -> None:
    """Twice a day the first days (no more passes run), then every day, then every week: never half a day late."""
    start = datetime(2027, 1, 10)

    gaps = _gaps(_searches(start - timedelta(days=age), start, days=2 if age == 1 else 8 if age == 5 else 40))

    assert gaps and set(gaps) == {gap}

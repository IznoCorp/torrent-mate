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
            fires = ScheduledPasses(lambda: schedules, environment=lambda: Environment.PROD, clock=lambda at=last: at)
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


def test_a_film_asked_months_ahead_is_searched_every_day_once_out_then_at_its_age_s_rhythm() -> None:
    """« Spaceballs: The New One », asked in December for the 22nd of April: weekly the very day it came out."""
    out = datetime(2027, 4, 22)

    searched = _searches(datetime(2026, 12, 12), out, days=200, released_at=int(out.timestamp()))

    window_end = out + timedelta(days=180)
    inside = [one for one in searched if one < window_end]
    after = [one for one in searched if one >= window_end]
    assert len(inside) == 180 and set(_gaps(inside)) == {24.0}
    assert set(_gaps(after)) == {168.0}


def test_a_film_just_asked_keeps_the_rhythm_of_its_first_days() -> None:
    """Every day AT LEAST: a new request of a film just out is still searched at both passes."""
    start = datetime(2027, 4, 25)

    searched = _searches(start - timedelta(hours=1), start, days=2, released_at=int(datetime(2027, 4, 22).timestamp()))

    assert set(_gaps(searched)) == {12.0}


@pytest.mark.parametrize("released", [None, datetime(2023, 4, 7), datetime(2027, 6, 1)], ids=["none", "old", "ahead"])
def test_a_film_with_no_recent_release_keeps_its_tier(released: datetime | None) -> None:
    """Before its date, long after it, or with none kept, a film is searched at its request's age."""
    start = datetime(2027, 1, 10)
    at = None if released is None else int(released.timestamp())

    assert set(_gaps(_searches(start - timedelta(days=60), start, days=30, released_at=at))) == {168.0}

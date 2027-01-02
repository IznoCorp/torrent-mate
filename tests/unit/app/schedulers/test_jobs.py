"""Tests for the catalogue of scheduled jobs (K8 P7, DESIGN § 1.4 and § 2.2).

The move from PM2 to the application's scheduler changes no time: prod's and the preprod's retired
apps are gone, so the times they ran at are pinned here by values of their own.
"""

from datetime import datetime

import pytest

from personalscraper.app.schedulers.jobs import JOBS, Cadence, cadence
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.schedules import JobId, SchedulesConfig
from personalscraper.scheduler import _parse as scheduler_parse
from personalscraper.scheduler import next_fire

#: The jobs prod's PM2 ``schedule`` apps ran, at the crons they ran them on (deleted with v0, K9 P16).
_PROD_PM2_CRONS: dict[JobId, str] = {
    JobId.INDEX_FULL: "0 1 * * 1",
    JobId.INDEX_ENRICH: "30 4 * * 0",
    JobId.BACKFILL_IDS: "0 5 * * 0",
    JobId.SUGGESTIONS_REFRESH: "30 5 * * *",
    JobId.FOLLOW_DETECT: "0 3 * * *",
    JobId.SEARCH: "10 3,15 * * *",
    JobId.GRAB: "20 3,15 * * *",
    JobId.HEALTH_CHECK: "15 * * * *",
    JobId.SEED_SWEEP: "45 * * * *",
}


def test_the_catalogue_holds_the_seventeen_jobs() -> None:
    """One entry per job id, under its own id."""
    assert len(JOBS) == 17
    assert set(JOBS) == set(JobId)
    assert [job for job, spec in JOBS.items() if spec.id is not job] == []


def test_each_default_is_the_cron_pm2_ran() -> None:
    """Where PM2 scheduled a job on prod, the default is its cron and it is on."""
    defaults = {job: JOBS[job].default(Environment.PROD) for job in _PROD_PM2_CRONS}
    assert defaults == {job: Cadence(enabled=True, cron=cron) for job, cron in _PROD_PM2_CRONS.items()}


@pytest.mark.parametrize(
    ("job", "cron"),
    [
        (JobId.INDEX_FULL, "0 1 * * 3"),
        (JobId.FOLLOW_DETECT, "30 3 * * *"),
        (JobId.SEARCH, "40 3,15 * * *"),
        (JobId.GRAB, "50 3,15 * * *"),
        (JobId.HEALTH_CHECK, "20 * * * *"),
        (JobId.SEED_SWEEP, "50 * * * *"),
        (JobId.SEED_PURGE, "0 2 * * *"),
    ],
)
def test_the_jobs_pm2_ran_on_preprod_keep_their_times(job: JobId, cron: str) -> None:
    """Retiring the preprod's apps moves no time (k2-prep DESIGN § 3.5).

    Args:
        job: The job.
        cron: The cron its preprod app ran it on.
    """
    assert JOBS[job].default(Environment.STAGING) == Cadence(enabled=True, cron=cron)


@pytest.mark.parametrize(
    ("job", "prod", "preprod"),
    [
        (JobId.INDEX_ENRICH, "30 4 * * 0", "0 5 * * 0"),
        (JobId.BACKFILL_IDS, "0 5 * * 0", "30 5 * * 0"),
        (JobId.SUGGESTIONS_REFRESH, "30 5 * * *", "0 6 * * *"),
        (JobId.CATALOGUE_REFRESH, "0 6 * * *", "30 6 * * *"),
    ],
)
def test_the_four_jobs_new_to_preprod_run_half_an_hour_after_prod(job: JobId, prod: str, preprod: str) -> None:
    """O-10 A: the preprod runs them all, half an hour off prod's times.

    Args:
        job: The job.
        prod: Its prod cron.
        preprod: Its preprod cron.
    """
    assert JOBS[job].default(Environment.PROD) == Cadence(enabled=True, cron=prod)
    assert JOBS[job].default(Environment.STAGING) == Cadence(enabled=True, cron=preprod)


def test_the_purge_is_on_in_every_sandbox_and_off_in_prod() -> None:
    """``seed purge`` is refused in prod: on in the preprod and dev, off in prod."""
    enabled = {environment for environment in Environment if JOBS[JobId.SEED_PURGE].default(environment).enabled}
    assert enabled == {Environment.STAGING, Environment.DEV}


def test_dev_runs_every_job_as_the_preprod_does() -> None:
    """Dev is on by default like the preprod, at the preprod's times."""
    for job, spec in JOBS.items():
        assert spec.default(Environment.DEV) == spec.default(Environment.STAGING), job
        assert next_fire(spec.default(Environment.DEV).cron, datetime(2026, 1, 1))


def test_every_default_cron_is_valid() -> None:
    """Each default passes the scheduler's own arithmetic."""
    for spec in JOBS.values():
        for environment in Environment:
            assert next_fire(spec.default(environment).cron, datetime(2026, 1, 1))


def test_the_heavy_and_the_quiet_jobs() -> None:
    """Heavy: the index writers (DESIGN § 2.2). Quiet: the hourly passes (O-5), and the daily one that clears."""
    assert {job for job, spec in JOBS.items() if spec.heavy} == {
        JobId.INDEX_FULL,
        JobId.INDEX_ENRICH,
        JobId.BACKFILL_IDS,
    }
    assert {job for job, spec in JOBS.items() if spec.quiet} == {
        JobId.SEED_SWEEP,
        JobId.HEALTH_CHECK,
        JobId.CROSS_SEED_SWEEP,
        JobId.OWED_RETRY,
        JobId.PLEX_WATCHLIST,
        JobId.OLD_TRACES,
    }


def test_a_job_the_file_does_not_name_follows_the_default() -> None:
    """Absent means the environment's default."""
    assert cadence(JobId.SEARCH, Environment.STAGING, SchedulesConfig()) == Cadence(enabled=True, cron="40 3,15 * * *")


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"enabled": False}, Cadence(enabled=False, cron="10 3,15 * * *")),
        ({"cron": "5 * * * *"}, Cadence(enabled=True, cron="5 * * * *")),
    ],
)
def test_a_key_the_file_sets_replaces_that_default_alone(override: dict[str, object], expected: Cadence) -> None:
    """The other key keeps the environment's default.

    Args:
        override: What the file says of the job.
        expected: The cadence that results.
    """
    schedules = SchedulesConfig.model_validate({"jobs": {"search": override}})
    assert cadence(JobId.SEARCH, Environment.PROD, schedules) == expected


def _week_minutes(cron: str) -> set[tuple[int, int, int]]:
    """List the minutes of a week a cron fires at, expanded by the scheduler's own parser.

    Wildcards, ranges and steps are expanded, so ``15 * * * *`` and ``15 3 * * *`` share
    03:15. Day of month and month are not judged: every job leaves them ``*`` (asserted), so a
    clash is a weekday, an hour and a minute in common.

    Args:
        cron: A five-field cron expression.

    Returns:
        Its ``(weekday, hour, minute)`` firings, Sunday = 0.
    """
    minutes, hours, days, months, weekdays = scheduler_parse(cron)
    assert (days, months) == scheduler_parse("* * * * *")[2:4], f"{cron!r}: a day of month or month is set"
    return {(w, h, m) for w in weekdays for h in hours for m in minutes}


@pytest.mark.parametrize(
    ("prod", "preprod"),
    [("15 * * * *", "15 3 * * *"), ("0 1 * * 1", "0 1 * * *"), ("*/15 * * * *", "45 2 * * 3")],
)
def test_a_wildcard_clash_is_seen(prod: str, preprod: str) -> None:
    """Two crons that fire in the same minute clash, whatever wildcard or step either writes.

    Args:
        prod: A prod job's cron.
        preprod: A preprod job's cron firing at one of its minutes.
    """
    assert _week_minutes(prod) & _week_minutes(preprod)


# The jobs whose preprod times k2-prep DESIGN § 3.5 set. The four the preprod gained with the
# application's scheduler run half an hour after prod's (K8, O-10 A) and are not judged here.
_PREPROD_OFFSET_JOBS = (
    JobId.INDEX_FULL,
    JobId.FOLLOW_DETECT,
    JobId.SEARCH,
    JobId.GRAB,
    JobId.HEALTH_CHECK,
    JobId.SEED_SWEEP,
    JobId.SEED_PURGE,
)

# The one preprod/prod coincidence the preprod's schedule (k2-prep DESIGN § 3.5) gives:
# its health check at :20 meets prod's grab at 03:20 and 15:20. A light read-only job,
# accepted as written; any other clash is refused.
_ACCEPTED_CLASHES = {(JobId.HEALTH_CHECK, JobId.GRAB)}


def test_no_preprod_cron_fires_with_a_prod_cron() -> None:
    """No preprod job shares a firing minute with a prod job — the offsets are the load bound.

    Prod's times are the catalogue's prod defaults for the jobs PM2 ran there, the preprod's its
    preprod defaults. Save the clashes ``_ACCEPTED_CLASHES`` names, which must still occur: an
    allowance that no longer matches is stale and fails too.
    """
    prod_fires = {job: _week_minutes(JOBS[job].prod_cron) for job in _PROD_PM2_CRONS}
    preprod_fires = {job: _week_minutes(JOBS[job].staging_cron) for job in _PREPROD_OFFSET_JOBS}

    clashes = {
        (preprod, prod): sorted(minutes & prod_fires[prod])
        for preprod, minutes in preprod_fires.items()
        for prod in prod_fires
        if minutes & prod_fires[prod]
    }
    unaccepted = {pair: minutes for pair, minutes in clashes.items() if pair not in _ACCEPTED_CLASHES}
    assert unaccepted == {}, f"preprod jobs firing with a prod job: {unaccepted}"
    stale = _ACCEPTED_CLASHES - set(clashes)
    assert stale == set(), f"accepted clashes that no longer occur: {stale}"

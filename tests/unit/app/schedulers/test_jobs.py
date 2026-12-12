"""Tests for the catalogue of scheduled jobs (K8 P7, DESIGN § 1.4 and § 2.2).

Where ``ecosystem.config.js`` still schedules a job (prod), the catalogue's default is that cron: the
move from PM2 to the application's scheduler changes no time. The preprod's apps are retired, so
the times they ran at are pinned here by values of their own.
"""

from datetime import datetime

import pytest

from personalscraper.app.schedulers.jobs import JOBS, PM2_JOBS, Cadence, cadence
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.schedules import JobId, SchedulesConfig
from personalscraper.scheduler import next_fire
from tests.indexer.test_ecosystem import _ECOSYSTEM_PATH, _job_schedule, _parse_ecosystem_apps

#: The command a PM2 ``schedule`` app runs (its first words), as the job it is.
_JOB_OF_COMMAND: dict[tuple[str, ...], JobId] = {
    ("library-index", "--mode", "full"): JobId.INDEX_FULL,
    ("library-index", "--mode", "enrich"): JobId.INDEX_ENRICH,
    ("library-backfill-ids",): JobId.BACKFILL_IDS,
    ("acquisition-suggestions-refresh",): JobId.SUGGESTIONS_REFRESH,
    ("follow", "detect"): JobId.FOLLOW_DETECT,
    ("search",): JobId.SEARCH,
    ("grab",): JobId.GRAB,
    ("health-check",): JobId.HEALTH_CHECK,
    ("seed", "sweep"): JobId.SEED_SWEEP,
    ("seed", "purge"): JobId.SEED_PURGE,
}


def _pm2_crons() -> dict[tuple[Environment, JobId], str]:
    """Read the cron of every scheduled app of the ecosystem file.

    Returns:
        The cron of each (environment, job) PM2 schedules.
    """
    crons: dict[tuple[Environment, JobId], str] = {}
    for app in _parse_ecosystem_apps(_ECOSYSTEM_PATH):
        if not str(app.get("args", "")).startswith("schedule "):
            continue
        cron, argv = _job_schedule(app)
        (job,) = [job for words, job in _JOB_OF_COMMAND.items() if tuple(argv[: len(words)]) == words]
        crons[(Environment(str(app["PERSONALSCRAPER_ENV"])), job)] = cron
    return crons


def test_the_catalogue_holds_the_twelve_jobs() -> None:
    """One entry per job id, under its own id."""
    assert len(JOBS) == 12
    assert set(JOBS) == set(JobId)
    assert [job for job, spec in JOBS.items() if spec.id is not job] == []


def test_each_default_is_the_cron_pm2_runs() -> None:
    """Where PM2 schedules a job, on prod alone, the default is its cron and it is on."""
    crons = _pm2_crons()
    assert {environment for environment, _ in crons} == {Environment.PROD}
    defaults = {(environment, job): JOBS[job].default(environment) for environment, job in crons}
    assert defaults == {key: Cadence(enabled=True, cron=cron) for key, cron in crons.items()}


def test_the_jobs_said_to_run_under_pm2_are_the_files_schedule_apps() -> None:
    """``PM2_JOBS`` mirrors ``ecosystem.config.js``: none on preprod, none on dev."""
    crons = _pm2_crons()
    scheduled = {env: frozenset(job for runs_in, job in crons if runs_in is env) for env in Environment}
    assert dict(PM2_JOBS) == scheduled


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
        (JobId.SUGGESTIONS_REFRESH, "30 5 * * 0", "0 6 * * 0"),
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
    """Heavy: the index writers (DESIGN § 2.2). Quiet: the hourly passes (O-5)."""
    assert {job for job, spec in JOBS.items() if spec.heavy} == {
        JobId.INDEX_FULL,
        JobId.INDEX_ENRICH,
        JobId.BACKFILL_IDS,
    }
    assert {job for job, spec in JOBS.items() if spec.quiet} == {
        JobId.SEED_SWEEP,
        JobId.HEALTH_CHECK,
        JobId.CROSS_SEED_SWEEP,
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

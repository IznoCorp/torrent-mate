"""The catalogue of the scheduled jobs: each one's default cadence and nature (K8, DESIGN § 2.2).

The supervisor's JOBS lane reads which jobs are heavy; its scheduler (``scheduler.py``) reads
the cadences while ``schedules.enabled``. Prod's and preprod's crons are the ones
``ecosystem.config.js`` runs; the jobs PM2 does not run there run half an hour later on the
preprod than on prod. Dev takes the preprod's times and fires none by itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from personalscraper.conf.environment import Environment
from personalscraper.conf.models.schedules import JobId, SchedulesConfig


@dataclass(frozen=True)
class Cadence:
    """Whether a job is fired, and when.

    Attributes:
        enabled: The job is fired.
        cron: Its 5-field cron expression, in the machine's local time.
    """

    enabled: bool
    cron: str


@dataclass(frozen=True)
class JobSpec:
    """One scheduled job.

    Attributes:
        id: Its id.
        prod_cron: Its default cron on prod.
        staging_cron: Its default cron on the preprod, and on dev.
        enabled_in: The environments where it is on by default.
        heavy: It writes the index for a long time: never two such jobs at once.
        quiet: Its successful passes are left out of the history's list.
    """

    id: JobId
    prod_cron: str
    staging_cron: str
    enabled_in: frozenset[Environment] = frozenset({Environment.PROD, Environment.STAGING})
    heavy: bool = False
    quiet: bool = False

    def default(self, environment: Environment) -> Cadence:
        """Answer the cadence the job has where the configuration says nothing.

        Args:
            environment: The environment.

        Returns:
            The default cadence there.
        """
        cron = self.prod_cron if environment is Environment.PROD else self.staging_cron
        return Cadence(enabled=environment in self.enabled_in, cron=cron)


_SPECS: Final = (
    JobSpec(JobId.INDEX_FULL, "0 1 * * 1", "0 1 * * 3", heavy=True),
    JobSpec(JobId.INDEX_ENRICH, "30 4 * * 0", "0 5 * * 0", heavy=True),
    JobSpec(JobId.BACKFILL_IDS, "0 5 * * 0", "30 5 * * 0", heavy=True),
    JobSpec(JobId.SUGGESTIONS_REFRESH, "30 5 * * 0", "0 6 * * 0"),
    JobSpec(JobId.FOLLOW_DETECT, "0 3 * * *", "30 3 * * *"),
    JobSpec(JobId.SEARCH, "10 3,15 * * *", "40 3,15 * * *"),
    JobSpec(JobId.GRAB, "20 3,15 * * *", "50 3,15 * * *"),
    JobSpec(JobId.HEALTH_CHECK, "15 * * * *", "20 * * * *", quiet=True),
    JobSpec(JobId.SEED_SWEEP, "45 * * * *", "50 * * * *", quiet=True),
    # The command is refused outside staging (commands/seed.py).
    JobSpec(JobId.SEED_PURGE, "0 2 * * *", "0 2 * * *", enabled_in=frozenset({Environment.STAGING})),
    # Daily: a run reads a bounded number of the shows due only, so a weekly one takes weeks to fill.
    JobSpec(JobId.CATALOGUE_REFRESH, "0 6 * * *", "30 6 * * *"),
)

#: Every scheduled job, by id.
JOBS: Final[Mapping[JobId, JobSpec]] = MappingProxyType({spec.id: spec for spec in _SPECS})


#: The jobs ``ecosystem.config.js`` still runs under PM2, by environment (pinned by a test): they are
#: fired whatever ``schedules.enabled``. Dev has no schedule app.
PM2_JOBS: Final[Mapping[Environment, frozenset[JobId]]] = MappingProxyType(
    {
        Environment.PROD: frozenset(
            {
                JobId.INDEX_FULL,
                JobId.INDEX_ENRICH,
                JobId.BACKFILL_IDS,
                JobId.SUGGESTIONS_REFRESH,
                JobId.FOLLOW_DETECT,
                JobId.SEARCH,
                JobId.GRAB,
                JobId.HEALTH_CHECK,
                JobId.SEED_SWEEP,
            }
        ),
        Environment.STAGING: frozenset(
            {
                JobId.INDEX_FULL,
                JobId.FOLLOW_DETECT,
                JobId.SEARCH,
                JobId.GRAB,
                JobId.HEALTH_CHECK,
                JobId.SEED_SWEEP,
                JobId.SEED_PURGE,
            }
        ),
        Environment.DEV: frozenset(),
    }
)

#: The jobs asked as acquisition passes: they have no job body.
PASS_JOBS: Final = frozenset({JobId.FOLLOW_DETECT, JobId.SEARCH, JobId.GRAB})


def cadence(job: JobId, environment: Environment, schedules: SchedulesConfig) -> Cadence:
    """Answer a job's cadence: the configuration's keys, the catalogue's default for the rest.

    ``schedules.enabled``, the switch of the whole scheduler, is not read here.

    Args:
        job: The job.
        environment: The environment.
        schedules: That environment's ``schedules`` configuration.

    Returns:
        The job's cadence there.
    """
    default = JOBS[job].default(environment)
    override = schedules.jobs.get(job)
    if override is None:
        return default
    return Cadence(
        enabled=default.enabled if override.enabled is None else override.enabled,
        cron=default.cron if override.cron is None else override.cron,
    )

"""The catalogue of the scheduled jobs: each one's default cadence and nature (K8, DESIGN § 2.2).

The supervisor's JOBS lane reads which jobs are heavy; its scheduler (``scheduler.py``) reads
the cadences while ``schedules.enabled``: it alone fires the jobs, in every environment. The
preprod's seven are at the times its retired PM2 apps ran them, the others half an hour after
prod's. Dev runs like the preprod, at its times (operator, 2026-12-12: every environment at 100%).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from personalscraper.conf.environment import Environment
from personalscraper.conf.models.schedules import JobId, SchedulesConfig

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config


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
    enabled_in: frozenset[Environment] = frozenset(Environment)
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
    # Daily, though the deck is rebuilt once a week (the command's own interval): a fresh deck's run only completes
    # the cards TMDB has not answered for. Weekly, a card with no poster and an English title waited a week.
    JobSpec(JobId.SUGGESTIONS_REFRESH, "30 5 * * *", "0 6 * * *"),
    JobSpec(JobId.FOLLOW_DETECT, "0 3 * * *", "30 3 * * *"),
    JobSpec(JobId.SEARCH, "10 3,15 * * *", "40 3,15 * * *"),
    JobSpec(JobId.GRAB, "20 3,15 * * *", "50 3,15 * * *"),
    JobSpec(JobId.HEALTH_CHECK, "15 * * * *", "20 * * * *", quiet=True),
    JobSpec(JobId.SEED_SWEEP, "45 * * * *", "50 * * * *", quiet=True),
    # The command is refused in prod (commands/seed.py): every sandbox purges its own torrents.
    JobSpec(JobId.SEED_PURGE, "0 2 * * *", "0 2 * * *", enabled_in=frozenset({Environment.STAGING, Environment.DEV})),
    # Daily: a run reads a bounded number of the shows due only, so a weekly one takes weeks to fill.
    JobSpec(JobId.CATALOGUE_REFRESH, "0 6 * * *", "30 6 * * *"),
    # Hourly: each pass asks a 24th of the day's cross-seed searches (K6 DESIGN § 2.6).
    JobSpec(JobId.CROSS_SEED_SWEEP, "25 * * * *", "55 * * * *", quiet=True),
    # Hourly: a few tries a pass, each thing at its own dates (app/owed).
    JobSpec(JobId.OWED_RETRY, "35 * * * *", "55 * * * *", quiet=True),
    # Hourly: one read per account and hundred titles of its Plex watchlist, which publishes no limit.
    JobSpec(JobId.PLEX_WATCHLIST, "5 * * * *", "55 * * * *", quiet=True),
    JobSpec(JobId.OLD_TRACES, "45 1 * * *", "15 2 * * *", quiet=True),
    # RWK's pass: every four hours, and asked only while ``rwk.mode`` is not off and a tracker is on.
    JobSpec(JobId.RWK, "30 */4 * * *", "45 */4 * * *"),
    # Nightly, after the night's searches and grabs: what the screens say against what the stores hold.
    JobSpec(JobId.COHERENCE_CHECK, "50 4 * * *", "20 5 * * *"),
)

#: Every scheduled job, by id.
JOBS: Final[Mapping[JobId, JobSpec]] = MappingProxyType({spec.id: spec for spec in _SPECS})


#: The jobs asked as acquisition passes: they have no job body.
PASS_JOBS: Final = frozenset({JobId.FOLLOW_DETECT, JobId.SEARCH, JobId.GRAB, JobId.RWK})


def rwk_gates(switches: Callable[[], Config]) -> dict[JobId, Callable[[], bool]]:
    """Say what RWK's pass needs beside its schedule: a mode that is not off and a tracker switched on.

    Args:
        switches: The settings as the files say them now.

    Returns:
        The gate, by job.
    """
    return {JobId.RWK: lambda: bool(switches().rwk.active_trackers())}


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

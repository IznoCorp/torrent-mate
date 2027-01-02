"""The scheduled jobs' configuration: the ``schedules`` file (K8, DESIGN § 2.2).

The supervisor's scheduler reads it: with ``enabled`` false (the default) the application fires
nothing, so no job runs twice where PM2 still schedules.
Each job's default cadence is the catalogue's (``app/schedulers/jobs.py``).
"""

from datetime import datetime
from enum import StrEnum

from pydantic import Field, field_validator

from personalscraper.conf.models._base import _StrictModel
from personalscraper.conf.models._refusals import refused_value
from personalscraper.scheduler import next_fire


class JobId(StrEnum):
    """The scheduled jobs, by the id the configuration names them with."""

    INDEX_FULL = "index-full"
    INDEX_ENRICH = "index-enrich"
    BACKFILL_IDS = "backfill-ids"
    SUGGESTIONS_REFRESH = "suggestions-refresh"
    FOLLOW_DETECT = "follow-detect"
    SEARCH = "search"
    GRAB = "grab"
    HEALTH_CHECK = "health-check"
    SEED_SWEEP = "seed-sweep"
    SEED_PURGE = "seed-purge"
    CATALOGUE_REFRESH = "library-catalogue-refresh"
    CROSS_SEED_SWEEP = "cross-seed-sweep"
    OWED_RETRY = "owed-retry"
    PLEX_WATCHLIST = "plex-watchlist-refresh"
    OLD_TRACES = "old-traces"
    RWK = "rwk"
    COHERENCE_CHECK = "coherence-check"


class JobScheduleConfig(_StrictModel):
    """What the environment says of one job; a key left unset follows the catalogue's default.

    Attributes:
        enabled: Whether the job is fired.
        cron: Its 5-field cron expression, in the machine's local time. Marked ``schedule``,
            the setting type the Settings screen reads.
    """

    enabled: bool | None = None
    cron: str | None = Field(default=None, json_schema_extra={"schedule": True})

    @field_validator("cron")
    @classmethod
    def _check_cron(cls, value: str | None) -> str | None:
        """Refuse an expression the scheduler's arithmetic refuses.

        Args:
            value: The expression, or ``None``.

        Returns:
            The expression unchanged.

        Raises:
            ValueError: The expression is malformed or never matches.
        """
        if value is not None:
            # Any starting instant does: only whether a next minute exists is read.
            try:
                next_fire(value, datetime(2000, 1, 1))
            except ValueError as error:
                raise refused_value("schedule_unread", str(error)) from error
        return value


class SchedulesConfig(_StrictModel):
    """The ``schedules`` file.

    Attributes:
        enabled: The application's scheduler fires the jobs. Off by default: production keeps
            its PM2 apps.
        jobs: The jobs this environment sets otherwise than the catalogue does.
    """

    enabled: bool = False
    jobs: dict[JobId, JobScheduleConfig] = Field(default_factory=dict)

"""A scheduled job run by the worker: which ``app/jobs`` body each one calls, and its row's command.

Each body is given the parameters PM2's app gives the command today, and the bus the worker streams to
the open applications while it runs; a body attaches its own push relay. It is handed no row: the
worker records its figures once it knows how the job ended.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from personalscraper.app.jobs.base import JobResult
from personalscraper.conf.models.schedules import JobId

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus


@dataclass(frozen=True)
class ScheduledBody:
    """How the worker runs one scheduled job.

    Attributes:
        command: The ``pipeline_run`` command its pass is recorded under, as the CLI records it.
        run: Calls the job's body, over the bus given.
        streams_itself: The body publishes its own bus to the live stream: published by the worker too, each of its
            events would reach the applications twice.
    """

    command: str
    run: Callable[[Config, Settings, EventBus], JobResult]
    streams_itself: bool = False


def _index_full(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run the full index scan, with no wall-clock cap, waiting ten minutes for the writer lock.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The scan's result.
    """
    from personalscraper.app.jobs import index  # noqa: PLC0415 — a body loads only when its job runs

    return index.run(config, settings, event_bus=event_bus, row=None, mode="full", no_budget=True, wait_for_lock=600)


def _index_enrich(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run one enrichment pass of half an hour at most, skipped when the writer lock is held.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The scan's result.
    """
    from personalscraper.app.jobs import index  # noqa: PLC0415

    return index.run(config, settings, event_bus=event_bus, row=None, mode="enrich", budget=1800, wait_for_lock=0)


def _backfill_ids(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run one id backfill.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The pass's result.
    """
    from personalscraper.app.jobs import backfill_ids  # noqa: PLC0415

    return backfill_ids.run(config, settings, event_bus=event_bus, row=None)


def _suggestions(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run one suggestions refresh.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The refresh's result.
    """
    from personalscraper.app.jobs import suggestions  # noqa: PLC0415

    return suggestions.run(config, settings, event_bus=event_bus, row=None)


def _health_check(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run one health check.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The check's result.
    """
    from personalscraper.app.jobs import health_check  # noqa: PLC0415

    return health_check.run(config, settings, event_bus=event_bus, row=None)


def _seed_sweep(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run one seed-obligation sweep.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The sweep's result.
    """
    from personalscraper.app.jobs import seed_sweep  # noqa: PLC0415

    return seed_sweep.run(config, settings, event_bus=event_bus, row=None)


def _seed_purge(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run one preprod purge; its body refuses any other environment.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The purge's result.
    """
    from personalscraper.app.jobs import seed_purge  # noqa: PLC0415

    return seed_purge.run(config, settings, event_bus=event_bus, row=None)


def _catalogue(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run one aired-catalogue refresh.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The refresh's result.
    """
    from personalscraper.app.jobs import catalogue  # noqa: PLC0415

    return catalogue.run(config, settings, event_bus=event_bus, row=None)


def _cross_seed_sweep(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Ask the publications' follow-ups and the back-catalogue's next torrents of the cross-seed lane.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The pass's result.
    """
    from personalscraper.app.jobs import cross_seed_sweep  # noqa: PLC0415

    return cross_seed_sweep.run(config, settings, event_bus=event_bus, row=None)


def _owed_retry(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Try again what the library's filed media still miss.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The pass's result.
    """
    from personalscraper.app.jobs import owed_retry  # noqa: PLC0415

    return owed_retry.run(config, settings, event_bus=event_bus, row=None)


def _plex_watchlist(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Read the accounts' Plex watchlists.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The reading's result.
    """
    from personalscraper.app.jobs import plex_watchlist  # noqa: PLC0415

    return plex_watchlist.run(config, settings, event_bus=event_bus, row=None)


def _old_traces(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Remove what nobody reads any more: old printed texts, old copies of the stores.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        The pass's result.
    """
    from personalscraper.app.jobs import old_traces  # noqa: PLC0415

    return old_traces.run(config, settings, event_bus=event_bus, row=None)


def _coherence(config: Config, settings: Settings, event_bus: EventBus) -> JobResult:
    """Run the two checks of what the screens say.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.

    Returns:
        What was found.
    """
    from personalscraper.app.jobs import coherence  # noqa: PLC0415

    return coherence.run(config, settings, event_bus=event_bus, row=None)


#: Every job the worker runs, by id: all but the acquisition passes.
SCHEDULED_JOBS: Final[Mapping[JobId, ScheduledBody]] = MappingProxyType(
    {
        JobId.INDEX_FULL: ScheduledBody("library-index", _index_full),
        JobId.INDEX_ENRICH: ScheduledBody("library-index", _index_enrich),
        JobId.BACKFILL_IDS: ScheduledBody("library-backfill-ids", _backfill_ids),
        JobId.SUGGESTIONS_REFRESH: ScheduledBody("acquisition-suggestions-refresh", _suggestions),
        JobId.HEALTH_CHECK: ScheduledBody("health-check", _health_check),
        JobId.SEED_SWEEP: ScheduledBody("seed-sweep", _seed_sweep, streams_itself=True),
        JobId.SEED_PURGE: ScheduledBody("seed-purge", _seed_purge),
        JobId.CATALOGUE_REFRESH: ScheduledBody("library-catalogue-refresh", _catalogue),
        JobId.CROSS_SEED_SWEEP: ScheduledBody("cross-seed-sweep", _cross_seed_sweep),
        JobId.OWED_RETRY: ScheduledBody("owed-retry", _owed_retry),
        JobId.PLEX_WATCHLIST: ScheduledBody("plex-watchlist-refresh", _plex_watchlist),
        JobId.OLD_TRACES: ScheduledBody("old-traces", _old_traces),
        JobId.COHERENCE_CHECK: ScheduledBody("coherence-check", _coherence),
    }
)

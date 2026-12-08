"""The ``cross-seed-sweep`` job: the back-catalogue asked of the cross-seed lane, a little each hour.

It searches nothing (K6 DESIGN § 2.6). It chooses the completed torrents a check would search
(:meth:`~personalscraper.acquire.cross_seed.CrossSeedService.backlog`) and asks the supervisor's
cross-seed lane for them, within a bound (``NE-DOIT-PAS-8``: no burst towards a tracker): a 24th of
the daily quota a pass, nothing past 80 % of it, which is left to the completions and the hand
searches, and nothing while an earlier pass's request still waits.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.app.supervisor.model import CrossSeedJob, Lane, RunTrigger
from personalscraper.app.trackers.title_ids import TunnelTitleIds
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.services import AppServices
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.jobs.cross_seed_sweep")

#: The passes of a day: one asks at most this share of the daily quota.
_PASSES_PER_DAY: Final = 24

#: The part of the daily quota past which a pass asks nothing, in fifths.
_SWEEP_FIFTHS: Final = 4


def room(max_per_day: int, remaining: int) -> int:
    """How many torrents one pass may ask.

    Args:
        max_per_day: ``cross_seed.max_searches_per_day``.
        remaining: The searches left today.

    Returns:
        A 24th of the quota, rounded up, and never past 80 % of it; ``0`` once that much is used.
    """
    # Floor division of the negation rounds up.
    per_pass = -(-max_per_day // _PASSES_PER_DAY)
    share = -(-max_per_day * _SWEEP_FIFTHS // 5)
    return max(0, min(per_pass, share - (max_per_day - remaining)))


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    step_boundary: JobBoundary | None = None,
) -> JobResult:
    """Ask the cross-seed lane for the back-catalogue's next torrents.

    With ``cross_seed.enabled`` false nothing is opened: no client is read and nothing is asked, so no
    check's worker starts. The worker loads the configuration afresh, so the switch read here is the one
    the files hold now.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.
        row: The caller's run row, or ``None``.
        step_boundary: Opens the engine's context; ``None`` opens ``per_step_boundary``.

    Returns:
        Code 0 with the number ``asked``; 1 with none when no torrent client able to inject or no
        acquisition store is configured. A client that fails raises.
    """
    if not config.cross_seed.enabled:
        log.info("cross_seed_sweep_skipped", reason="disabled")
        return _asked(row, 0)

    from personalscraper.app.composition import build_app_services  # noqa: PLC0415 — loads only when the job runs

    services = build_app_services(config, settings, event_bus=event_bus)
    try:
        return _sweep(config, settings, services, event_bus=event_bus, row=row, step_boundary=step_boundary)
    finally:
        services.close()


def _sweep(
    config: Config,
    settings: Settings,
    services: AppServices,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    step_boundary: JobBoundary | None,
) -> JobResult:
    """Run one pass over the environment's queue, the engine being on.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        services: The application services (the queue, the tunnels, the system actor).
        event_bus: Hears what the job emits.
        row: The caller's run row, or ``None``.
        step_boundary: Opens the engine's context.

    Returns:
        The pass's result (:func:`run`).
    """
    runs = services.app_store.runs
    queued = runs.queued(Lane.CROSS_SEED)
    if any(request.trigger is RunTrigger.SCHEDULE for request in queued):
        log.info("cross_seed_sweep_skipped", reason="earlier_pass_waiting")
        return _asked(row, 0)
    # A torrent already waiting or being checked takes no place of this pass.
    open_hashes = {request.cross_seed_job.info_hash for request in (*runs.running(Lane.CROSS_SEED), *queued)}

    with job_boundary(step_boundary, config, settings, event_bus=event_bus, build_torrent_client=True) as app_context:
        acquire = app_context.acquire
        if acquire is None or acquire.store is None or acquire.cross_seed is None:
            log.error("cross_seed_sweep_not_configured")
            return JobResult(1)
        quota = config.cross_seed.max_searches_per_day
        limit = room(quota, acquire.store.cross_seed.daily_searches_remaining(quota))
        if limit == 0:
            log.info("cross_seed_sweep_skipped", reason="quota_share_used")
            return _asked(row, 0)
        engine = acquire.cross_seed
        engine.use_title_ids(TunnelTitleIds(AcquireTitleIds(acquire.store), services.app_store.tunnels))
        chosen = engine.backlog(limit, asked=open_hashes)

    actor = services.credentials.system_actor()
    for info_hash in chosen:
        services.runs.ask_cross_seed(actor, CrossSeedJob(info_hash, None, False), trigger=RunTrigger.SCHEDULE)
    log.info("cross_seed_sweep_done", asked=len(chosen))
    return _asked(row, len(chosen))


def _asked(row: RunRecorder | None, number: int) -> JobResult:
    """Record how many torrents the pass asked.

    Args:
        row: The caller's run row, or ``None``.
        number: How many.

    Returns:
        The successful result carrying the count.
    """
    counts = {"asked": number}
    if row is not None:
        row.record_counts(counts)
    return JobResult(0, counts)

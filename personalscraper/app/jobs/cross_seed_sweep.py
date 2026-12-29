"""The ``cross-seed-sweep`` job: the back-catalogue and the follow-ups asked of the cross-seed lane, hourly.

It searches nothing (K6 DESIGN § 2.6). It chooses the completed torrents a check would search
(:meth:`~personalscraper.acquire.cross_seed.CrossSeedService.backlog`) and asks the supervisor's
cross-seed lane for them, within a bound (``NE-DOIT-PAS-8``: no burst towards a tracker): a 24th of
the daily quota a pass, nothing past 80 % of it, which is left to the completions and the hand
searches, and nothing while an earlier pass's search still waits.

It also asks the lane what the publications and the drafts need (K7 DESIGN § 2.9 and § 2.13), one
follow-up a tracker at a time: a publication the tracker has yet to list is searched for once a day,
thirty days at most, with the engine on; a tracker holding a draft has its list read, and a publication
a dead worker left is settled, the engine on or off. With no publication it asks nothing of this.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.publication import FOLLOW_WINDOW_S
from personalscraper.acquire.store import build_acquire_store
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.app.supervisor.model import CrossSeedAct, CrossSeedJob, Lane, RunTrigger
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.title_ids import TunnelTitleIds
from personalscraper.app.tunnels.plex import held_key
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.store import ConcreteAcquireStore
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

#: How often a publication the tracker has yet to list is searched for.
_FOLLOW_EVERY_S: Final = 86_400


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
    clock: Callable[[], float] = time.time,
) -> JobResult:
    """Ask the cross-seed lane for the follow-ups due and the back-catalogue's next torrents.

    With ``cross_seed.enabled`` false no client is read and no search is asked: only what a publication
    or a draft left to settle or to read. The worker loads the configuration afresh, so the switch read
    here is the one the files hold now.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.
        row: The caller's run row, or ``None``.
        step_boundary: Opens the engine's context; ``None`` opens ``per_step_boundary``.
        clock: Epoch clock the publications' dates are read against.

    Returns:
        Code 0 with the number ``asked``; 1 with none when no torrent client able to inject or no
        acquisition store is configured. A client that fails raises.
    """
    from personalscraper.app.composition import build_app_services  # noqa: PLC0415 — loads only when the job runs

    services = build_app_services(config, settings, event_bus=event_bus)
    try:
        followed = _follow_up(config, services, now=clock())
        if not config.cross_seed.enabled:
            log.info("cross_seed_sweep_skipped", reason="disabled")
            return _asked(row, followed)
        return _sweep(
            config,
            settings,
            services,
            followed=followed,
            event_bus=event_bus,
            row=row,
            step_boundary=step_boundary,
        )
    finally:
        services.close()


def _follow_up(config: Config, services: AppServices, *, now: float) -> int:
    """Ask the lane what the publications and the drafts need, one follow-up a tracker at a time.

    Args:
        config: Loaded configuration.
        services: The application services (the queue, the system actor).
        now: The wall clock's reading.

    Returns:
        How many follow-ups were asked.
    """
    runs = services.app_store.runs
    held = [request.cross_seed_job for request in (*runs.running(Lane.CROSS_SEED), *runs.queued(Lane.CROSS_SEED))]
    following = {job.tracker for job in held if job.act is CrossSeedAct.FOLLOW}
    store = build_acquire_store(config.acquire)
    try:
        wanted = _wanted_follows(config, store, {(job.info_hash, job.tracker) for job in held}, now=now)
    finally:
        store.close()

    jobs = [
        CrossSeedJob(info_hash, tracker, False, CrossSeedAct.FOLLOW)
        for tracker, info_hash in wanted.items()
        if tracker not in following
    ]
    if jobs:
        actor = services.credentials.system_actor()
        for job in jobs:
            services.runs.ask_cross_seed(actor, job, trigger=RunTrigger.SCHEDULE)
    return len(jobs)


def _wanted_follows(
    config: Config, store: ConcreteAcquireStore, worked_on: set[tuple[str, str | None]], *, now: float
) -> dict[str, str]:
    """Name the one follow-up each tracker needs now.

    A search for a publication due comes first, the longest unasked of them: its worker also settles and
    reads the tracker's list, as every follow-up does.

    Args:
        config: Loaded configuration.
        store: The acquire store.
        worked_on: The ``(origin, tracker)`` of the requests waiting or running.
        now: The wall clock's reading.

    Returns:
        Tracker → the origin to search for, ``""`` when only a settlement or the list's read is owed.
    """
    publications = store.publications
    wanted: dict[str, str] = {}
    if config.cross_seed.enabled:
        due = [
            one
            for one in publications.waiting(now - _FOLLOW_EVERY_S)
            if one.sent_at is not None
            and now - one.sent_at <= FOLLOW_WINDOW_S
            and (provider := config.tracker.providers.get(one.tracker)) is not None
            and provider.enabled
        ]
        for one in sorted(due, key=lambda found: (found.followed_at or 0.0, found.sent_at or 0.0)):
            wanted.setdefault(one.tracker, one.source_hash)
    for one in publications.open_drafts():
        wanted.setdefault(one.tracker, "")
    for one in (*publications.open_ones(), *publications.unfinished()):
        # One still at work is its own request's: only a dead worker's is settled over.
        if (one.source_hash, one.tracker) not in worked_on:
            wanted.setdefault(one.tracker, "")
    return wanted


def _sweep(
    config: Config,
    settings: Settings,
    services: AppServices,
    *,
    followed: int,
    event_bus: EventBus,
    row: RunRecorder | None,
    step_boundary: JobBoundary | None,
) -> JobResult:
    """Ask for the back-catalogue's next torrents, the engine being on.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        services: The application services (the queue, the tunnels, the system actor).
        followed: How many follow-ups this pass already asked.
        event_bus: Hears what the job emits.
        row: The caller's run row, or ``None``.
        step_boundary: Opens the engine's context.

    Returns:
        The pass's result (:func:`run`).
    """
    runs = services.app_store.runs
    queued = runs.queued(Lane.CROSS_SEED)
    if any(
        request.trigger is RunTrigger.SCHEDULE and request.cross_seed_job.act is CrossSeedAct.SEARCH
        for request in queued
    ):
        log.info("cross_seed_sweep_skipped", reason="earlier_pass_waiting")
        return _asked(row, followed)
    # A torrent already waiting or being checked takes no place of this pass.
    open_hashes = {
        request.cross_seed_job.info_hash
        for request in (*runs.running(Lane.CROSS_SEED), *queued)
        if request.cross_seed_job.act is not CrossSeedAct.FOLLOW
    }

    with job_boundary(step_boundary, config, settings, event_bus=event_bus, build_torrent_client=True) as app_context:
        acquire = app_context.acquire
        if acquire is None or acquire.store is None or acquire.cross_seed is None:
            log.error("cross_seed_sweep_not_configured")
            return JobResult(1)
        quota = config.cross_seed.max_searches_per_day
        limit = room(quota, acquire.store.cross_seed.daily_searches_remaining(quota))
        if limit == 0:
            log.info("cross_seed_sweep_skipped", reason="quota_share_used")
            return _asked(row, followed)
        engine = acquire.cross_seed
        tunnels = services.app_store.tunnels
        corrected = CorrectedMediaRead(tunnels, held_key).read(acquire.store)  # one read for the whole backlog
        engine.use_title_ids(TunnelTitleIds(AcquireTitleIds(acquire.store), tunnels, lambda _info_hash: corrected))
        chosen = engine.backlog(limit, asked=open_hashes)

    actor = services.credentials.system_actor()
    for info_hash in chosen:
        services.runs.ask_cross_seed(actor, CrossSeedJob(info_hash, None, False), trigger=RunTrigger.SCHEDULE)
    log.info("cross_seed_sweep_done", asked=len(chosen), followed=followed)
    return _asked(row, followed + len(chosen))


def _asked(row: RunRecorder | None, number: int) -> JobResult:
    """Record how many requests the pass asked of the lane.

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

"""The body of a cross-seed request: the engine's check of one origin torrent (K6 DESIGN § 2.5).

The worker opens the engine as ``personalscraper cross-seed`` does and calls
:meth:`~personalscraper.acquire.cross_seed.CrossSeedService.check`. It takes no ``pipeline.lock`` and
writes no history run: the pair in ``acquire.db`` is the record. Holding ``app.db``, it adds the
tunnel's ids to the title keys the exclusions are read by.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.app.supervisor.launcher import QUOTA_SPENT_EXIT
from personalscraper.app.trackers.title_ids import TunnelTitleIds
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

    from personalscraper.acquire.cross_seed import CrossSeedService
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.model import RunRequest
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.supervisor.cross_seed_execution")

#: Streams a bus's events to the web's live feed while its block runs (the worker's own publisher).
type EventStreaming = Callable[[EventBus, Config], AbstractContextManager[None]]

#: Opens the cross-seed engine over the environment's ``app.db``, and closes what it holds after.
type CrossSeedOpener = Callable[[Config, Settings, AppStore], AbstractContextManager[CrossSeedService]]

#: A cross-seed body: runs one request over the environment's ``app.db`` and returns its exit code.
type CrossSeedBody = Callable[[Config, Settings, RunRequest, AppStore], int]


class CrossSeedUnavailable(Exception):
    """The cross-seed engine is not wired: no torrent client able to inject, or no acquisition store."""


@contextmanager
def open_cross_seed(
    config: Config, settings: Settings, store: AppStore, *, streaming: EventStreaming
) -> Iterator[CrossSeedService]:
    """Open the engine over the CLI's per-invocation boundary, its events streamed, and close it after.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        store: The environment's ``app.db``, whose tunnels name the titles.
        streaming: Streams the engine's events while it is open.

    Yields:
        The engine.

    Raises:
        CrossSeedUnavailable: If the acquisition store or the engine is not wired.
    """
    from personalscraper.cli_helpers import per_step_boundary  # noqa: PLC0415 — the command layer loads when a check runs

    with per_step_boundary(config, settings, build_torrent_client=True) as context:
        acquire = context.acquire
        if acquire is None or acquire.store is None or acquire.cross_seed is None:
            raise CrossSeedUnavailable("no torrent client able to inject: the cross-seed engine is not wired")
        engine = acquire.cross_seed
        engine.use_title_ids(TunnelTitleIds(AcquireTitleIds(acquire.store), store.tunnels))
        with streaming(context.event_bus, config):
            yield engine


def cross_seed_body(opener: CrossSeedOpener) -> CrossSeedBody:
    """Make the body that runs a cross-seed request through the engine *opener* opens.

    Args:
        opener: Opens the engine: :func:`open_cross_seed` with the worker's streaming, a fake in a test.

    Returns:
        The body.
    """

    def run_cross_seed(config: Config, settings: Settings, request: RunRequest, store: AppStore) -> int:
        """Check *request*'s origin torrent.

        Args:
            config: Loaded configuration.
            settings: Loaded settings.
            request: The request; its job names the torrent, the one tracker if any, and who asks.
            store: The environment's ``app.db``.

        Returns:
            :data:`~personalscraper.app.supervisor.launcher.QUOTA_SPENT_EXIT` when the day's searches
            were spent before this one, so the request waits for them; 0 otherwise.
        """
        job = request.cross_seed_job
        with opener(config, settings, store) as engine:
            result = engine.check(
                job.info_hash,
                trackers=None if job.tracker is None else (job.tracker,),
                by_hand=job.by_hand,
            )
        log.info("worker.cross_seed_checked", uid=request.uid, info_hash=job.info_hash, skip_reason=result.skip_reason)
        return QUOTA_SPENT_EXIT if result.skip_reason == "quota_spent" else 0

    return run_cross_seed

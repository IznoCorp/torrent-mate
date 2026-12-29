"""The body of a cross-seed request: what its act asks of one origin torrent (K6 DESIGN § 2.5, K7 § 2.8).

The worker opens the engine as ``personalscraper cross-seed`` does and composes the publication
service over it. Every request first settles what a dead worker left of a publication (K7 DESIGN
§ 2.9); then a search calls :meth:`~personalscraper.acquire.cross_seed.CrossSeedService.check`, an
upload or a draft publishes, and a follow-up asks the tracker what became of what it holds. It takes
no lock of the pipeline and writes no history run: ``acquire.db`` is the record. Holding ``app.db``, it
adds the tunnel's ids to the title keys the exclusions are read by.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api.tracker.c411_publish import C411Publisher
from personalscraper.api.tracker.digitalcore_publish import DigitalCorePublisher
from personalscraper.api.tracker.draupnirr_publish import DraupnirrPublisher
from personalscraper.api.tracker.v3x_publish import V3xPublisher
from personalscraper.app.supervisor.launcher import QUOTA_SPENT_EXIT
from personalscraper.app.supervisor.model import CrossSeedAct
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.sheet_medium import TmdbPosters, library_medium_factory
from personalscraper.app.trackers.title_ids import TunnelTitleIds
from personalscraper.app.tunnels.plex import held_key
from personalscraper.conf.loader import load_config
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.indexer.mediainfo import MediaInfoWrapper
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

    from personalscraper.acquire.cross_seed import CrossSeedService
    from personalscraper.acquire.publication import PublicationService
    from personalscraper.api.tracker._publish import TorrentPublisher
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.model import CrossSeedJob, RunRequest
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

#: Composes the publication service over an open engine and the environment's ``app.db``.
type PublicationsOf = Callable[[Config, AppStore, CrossSeedService], PublicationService]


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
        acquired, corrected = acquire.store, CorrectedMediaRead(store.tunnels, held_key)
        # Read at each question: a correction may come while the act runs.
        engine.use_title_ids(
            TunnelTitleIds(
                AcquireTitleIds(acquired),
                store.tunnels,
                lambda info_hash: corrected.read(acquired, [info_hash]),
            )
        )
        with streaming(context.event_bus, config):
            yield engine


def publishers_of(event_bus: EventBus) -> dict[str, TorrentPublisher]:
    """Build the publisher of each tracker TorrentMate can publish on.

    One table for the sheet the person reads and the one the worker builds again, so that their digests
    are equal.

    Args:
        event_bus: Event bus of the publishers' HTTP transports.

    Returns:
        The publishers, by tracker name.
    """
    return {
        "c411": C411Publisher.from_env(os.environ, event_bus=event_bus),
        "v3x": V3xPublisher.from_env(os.environ, event_bus=event_bus),
        "digitalcore": DigitalCorePublisher.from_env(os.environ, event_bus=event_bus),
        "draupnirr": DraupnirrPublisher.from_env(os.environ, event_bus=event_bus),
    }


def publications_of(config: Config, store: AppStore, engine: CrossSeedService) -> PublicationService:
    """Compose the publication service over *engine*, with the trackers TorrentMate can publish on.

    A publisher that can keep drafts is its own draft keeper. A switch turned off while a publication
    waited or hashed is seen: the configuration is read from the files again at each of its gates.

    Args:
        config: Loaded configuration; ``indexer.db_path`` names the library.
        store: The environment's ``app.db``, whose tunnels name the media.
        engine: The open engine.

    Returns:
        The service.
    """
    from personalscraper.app.composition import (  # noqa: PLC0415 — the composition loads the whole application
        LazyProviders,
        _build_library_registry,
    )
    from personalscraper.config import get_settings  # noqa: PLC0415 — the settings are read when a sheet is built
    from personalscraper.core.event_bus import EventBus  # noqa: PLC0415 — idem

    index_db = config.indexer.db_path
    index = None if index_db is None else LibraryIndex(index_db)
    # The sheet the person reads resolves its TMDB poster through the web's registry; this worker reads it the same
    # way, so that the two digests are equal. The registry is built on the first TMDB call only.
    providers = LazyProviders(lambda: _build_library_registry(config, get_settings(), event_bus=EventBus()))
    # One poster reader for the worker: its memo serves every sheet built, not one build.
    posters = TmdbPosters(providers)
    return engine.publication_service(
        publishers=publishers_of,
        medium=library_medium_factory(
            store.tunnels, lambda: index, posters, CorrectedMediaRead(store.tunnels, held_key)
        ),
        streams=MediaInfoWrapper(min_size_mb=0),
        read_config=load_config,
    )


def cross_seed_body(opener: CrossSeedOpener, publications: PublicationsOf = publications_of) -> CrossSeedBody:
    """Make the body that runs a cross-seed request through the engine *opener* opens.

    Args:
        opener: Opens the engine: :func:`open_cross_seed` with the worker's streaming, a fake in a test.
        publications: Composes the publication service over it.

    Returns:
        The body.
    """

    def run_cross_seed(config: Config, settings: Settings, request: RunRequest, store: AppStore) -> int:
        """Do what *request* asks of its origin torrent.

        Args:
            config: Loaded configuration.
            settings: Loaded settings.
            request: The request; its job names the act, the torrent, the one tracker if any, and who asks.
            store: The environment's ``app.db``.

        Returns:
            :data:`~personalscraper.app.supervisor.launcher.QUOTA_SPENT_EXIT` when the day's searches
            were spent before a search or a publication, so the request waits for them; 0 otherwise.
        """
        job = request.cross_seed_job
        with opener(config, settings, store) as engine:
            service = publications(config, store, engine)
            # What a dead worker left comes first: it never sends, and the act may read its pair.
            service.settle_publications()
            waiting = _act(request.uid, job, engine, service)
        return QUOTA_SPENT_EXIT if waiting else 0

    return run_cross_seed


def _act(uid: str, job: CrossSeedJob, engine: CrossSeedService, publications: PublicationService) -> bool:
    """Do what the job's act asks.

    Args:
        uid: The request's, for the log.
        job: What is asked.
        engine: The open engine.
        publications: The publication service over it.

    Returns:
        ``True`` when nothing was done because the day's searches are spent.
    """
    if job.act is CrossSeedAct.SEARCH:
        result = engine.check(
            job.info_hash,
            trackers=None if job.tracker is None else (job.tracker,),
            by_hand=job.by_hand,
        )
        log.info("worker.cross_seed_checked", uid=uid, info_hash=job.info_hash, skip_reason=result.skip_reason)
        return result.skip_reason == "quota_spent"
    # The job refuses to be built without what its act needs.
    assert job.tracker is not None
    if job.act is CrossSeedAct.FOLLOW:
        publications.follow_drafts(job.tracker)
        publications.follow(job.info_hash, job.tracker)
        log.info("worker.cross_seed_followed", uid=uid, info_hash=job.info_hash, tracker=job.tracker)
        return False
    assert job.sheet_digest is not None and job.asked_by is not None
    outcome = publications.publish(
        job.info_hash,
        job.tracker,
        job.sheet_digest,
        job.asked_by,
        act="draft" if job.act is CrossSeedAct.DRAFT else "publication",
    )
    log.info("worker.cross_seed_published", uid=uid, info_hash=job.info_hash, act=job.act, result=outcome)
    return outcome == "waiting"

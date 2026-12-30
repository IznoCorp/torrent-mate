"""The ``owed-retry`` job: what the library's filed media still miss, tried again, a few at a time, hourly.

It also tells Plex again what left the disks and it still lists (:mod:`~personalscraper.app.library.plex_gone`).

The pass is :class:`~personalscraper.app.owed.work.OwedWork`'s. What failed, or exists nowhere, never fails the job:
the sheet, the maintenance list and the health check say it.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.app.supervisor import hold
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.jobs.owed_retry")


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    step_boundary: JobBoundary | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> JobResult:
    """Make one pass over what is owed.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the job emits.
        row: The caller's run row, or ``None``.
        step_boundary: Opens the engine's context; ``None`` opens ``per_step_boundary``.
        clock: The epoch clock.
        sleep: Waits between two tries.

    Returns:
        Code 0 with the pass's figures; no figure before the library has an index.
    """
    from personalscraper.api.plex_images import PlexImages  # noqa: PLC0415 — loads only when the job runs
    from personalscraper.app.composition import build_app_services, build_engine_ports  # noqa: PLC0415 — idem
    from personalscraper.app.library.plex_gone import PlexGone  # noqa: PLC0415 — idem
    from personalscraper.app.owed.episode_images import EpisodeImages  # noqa: PLC0415 — idem
    from personalscraper.app.owed.kinds import KINDS  # noqa: PLC0415 — idem
    from personalscraper.app.owed.model import OwedContext  # noqa: PLC0415 — idem
    from personalscraper.app.owed.trailer import say_trailers_came  # noqa: PLC0415 — idem
    from personalscraper.app.owed.work import OwedWork  # noqa: PLC0415 — idem
    from personalscraper.app.supervisor.model import RunTrigger  # noqa: PLC0415 — idem
    from personalscraper.app.tunnels.filed_index import owe_written  # noqa: PLC0415 — idem
    from personalscraper.conf.plex_scope import library_settings  # noqa: PLC0415 — idem
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415 — idem
    from personalscraper.owed import OwedKindId  # noqa: PLC0415 — idem

    index_db = config.indexer.db_path
    if index_db is None or not index_db.exists():
        log.info("owed.no_index")
        return JobResult(0)
    server = library_settings(config, settings)
    plex = PlexImages(server.plex_url, server.plex_token) if server.plex_token else None
    changed: list[Path] = []

    def _told_plex(folder: Path) -> bool:
        """Tell Plex that a folder changed, owe it to the index, and keep it for the pages.

        Args:
            folder: The media folder.

        Returns:
            Whether Plex took it.
        """
        changed.append(folder)
        owe_written(config, [folder])
        return plex is not None and plex.changed(folder)

    services = build_app_services(config, settings, event_bus=event_bus)
    try:
        with job_boundary(
            step_boundary, config, settings, event_bus=event_bus, build_torrent_client=False
        ) as app_context:
            writer = hold.reader(services.app_store)
            index = LibraryIndex(index_db)
            started = clock()
            counts = OwedWork(
                owed=services.app_store.owed,
                index=index,
                kinds=KINDS,
                context=OwedContext(
                    config=config,
                    registry=app_context.provider_registry,
                    event_bus=app_context.event_bus,
                    ask_rescrape=lambda item: services.runs.ask_rescrape(
                        services.credentials.system_actor(), item_id=item, trigger=RunTrigger.SYSTEM
                    ),
                    journal=build_engine_ports(config).destruction,
                ),
                writer_runs=lambda: hold.excludes(writer()),
                told_plex=_told_plex,
                episode_images=EpisodeImages(plex, services.app_store.owed, config, clock=clock, sleep=sleep)
                if plex is not None
                else None,
                plex_answers=lambda: plex is not None and bool(plex.sections()),
                clock=clock,
                sleep=sleep,
            ).run()
            _tell_the_pages(config, app_context.event_bus, len(changed))
            looked = services.app_store.owed.looked_at(OwedKindId.TRAILER)
            if counts["obtained"] or (looked is not None and looked >= started):
                say_trailers_came(services.app_store.tunnels)
            # A filing under way may hold a folder aside: what it moves is not judged gone.
            if plex is not None and not hold.excludes(writer()):
                gone = PlexGone(plex, index, store=services.app_store, config=config, sleep=sleep, clock=clock)
                counts |= gone.run(started)
    finally:
        services.close()
    if row is not None:
        row.record_counts(counts)
    return JobResult(0, counts)


def _tell_the_pages(config: Config, event_bus: EventBus, changed: int) -> None:
    """Have the index hold what the pass put in the folders, then tell the pages that show it.

    A poster obtained is drawn at once; the supervisor's next cycle reads each folder whole (``owe_written``).

    Args:
        config: Loaded configuration.
        event_bus: Hears what the job emits.
        changed: How many folders the pass changed.
    """
    from personalscraper.dispatch.post_maintenance import drain_outbox  # noqa: PLC0415 — loads only when the job runs

    try:
        changed += drain_outbox(config)
    except sqlite3.Error as exc:  # a scan holds the index: the supervisor applies them, and tells
        log.info("owed.index_told_later", error=str(exc))
    if changed:
        event_bus.emit(LibraryEpisodesCorrected(source="app.jobs.owed_retry", files=changed))

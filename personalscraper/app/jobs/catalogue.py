"""The ``library-catalogue-refresh`` job: fill the aired catalogue of the shows that are due."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

from personalscraper.acquire.catalogue import (
    CatalogueRefreshReport,
    CatalogueStore,
    ProviderClients,
    TvCatalogueClient,
    refresh_catalogue,
)
from personalscraper.api.metadata.registry import ProviderRegistry, UnknownProviderError
from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import apply_pragmas

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

DEFAULT_MAX_SHOWS = 50


def _client_of(registry: ProviderRegistry, name: str) -> TvCatalogueClient | None:
    """Return the registered provider ``name`` as a catalogue client, or ``None``.

    An unconfigured provider is not an error here: its shows are reported skipped.

    Args:
        registry: The provider registry.
        name: ``"tvdb"`` or ``"tmdb"``.

    Returns:
        The provider, or ``None`` when the registry does not hold it.
    """
    try:
        return cast(TvCatalogueClient, registry.get(name))
    except UnknownProviderError:
        return None


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    max_shows: int = DEFAULT_MAX_SHOWS,
    step_boundary: JobBoundary | None = None,
    refresh: Callable[..., CatalogueRefreshReport] = refresh_catalogue,
) -> JobResult:
    """Refresh the aired catalogue of the shows that are due, at most *max_shows*.

    A provider failure on one show keeps that show's previous rows and the run goes on.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the refresh emits.
        row: The caller's run row, or ``None``.
        max_shows: The most shows attempted in this run.
        step_boundary: Opens the context; ``None`` opens ``per_step_boundary``.
        refresh: The catalogue refresh.

    Returns:
        Code 0 with the report's figures; 1 when ``acquire.db_path`` or ``indexer.db_path`` is
        not configured.
    """
    if config.acquire.db_path is None or config.indexer.db_path is None:
        return JobResult(1)

    with job_boundary(step_boundary, config, settings, event_bus=event_bus, build_torrent_client=False) as app_context:
        registry = app_context.provider_registry
        clients = ProviderClients(tvdb=_client_of(registry, "tvdb"), tmdb=_client_of(registry, "tmdb"))
        store = CatalogueStore(Path(config.acquire.db_path))
        index = sqlite3.connect(f"file:{config.indexer.db_path}?mode=ro", uri=True)
        try:
            apply_pragmas(index)
        except sqlite3.Error:
            pass  # Read-only connection — pragmas that require writes are harmless to skip.
        try:
            report = refresh(store, index, clients, now=time.time(), max_shows=max_shows)
        finally:
            index.close()
            store.close()

    counts = {
        "refreshed": report.refreshed,
        "failed": report.failed,
        "skipped": report.skipped,
        "remaining": report.remaining,
    }
    if row is not None:
        row.record_counts(counts)
    return JobResult(0, counts)

"""The catalogue jobs: the daily refresh of the shows that are due, and the fill of the shows a filing brings."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, cast

from personalscraper.acquire.catalogue import (
    CatalogueRefreshReport,
    CatalogueStore,
    ProviderClients,
    TvCatalogueClient,
    fill_missing_catalogue,
    learn_library_ids,
    refresh_catalogue,
)
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.metadata.registry import ProviderRegistry, UnknownProviderError
from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import apply_pragmas
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.dispatch._types import DispatchResult

log = get_logger("app.jobs.catalogue")

DEFAULT_MAX_SHOWS = 50

# A filing waits on the providers (one ``get_tv`` and one ``get_episodes`` per season, per show): it takes
# the few shows it just brought, the daily refresh takes the rest.
FILING_MAX_SHOWS = 5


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


def fill_after_dispatch(
    config: Config,
    registry: ProviderRegistry,
    results: Sequence[DispatchResult],
    *,
    dry_run: bool,
    max_shows: int = FILING_MAX_SHOWS,
    fill: Callable[..., CatalogueRefreshReport] = fill_missing_catalogue,
) -> CatalogueRefreshReport | None:
    """Give the library shows that have no catalogue yet theirs, once a dispatch has filed something.

    A show filed after the day's ``library-catalogue-refresh`` has no ``catalogue_show`` row, so its
    sheet would read « unknown » until the next run. Called after the post-dispatch maintenance, whose
    scan put the show in ``library.db``. Fail-soft: any error is logged and nothing is raised, a provider
    failure leaves the show to the daily refresh, and the filing is never failed by it.

    Args:
        config: Loaded configuration.
        registry: The process's metadata provider registry.
        results: The dispatch's per-item results; nothing is done unless one filed on a disk.
        dry_run: A preview writes nothing.
        max_shows: The most shows attempted.
        fill: The catalogue fill.

    Returns:
        The fill's report, which counts one failure when it could not run; ``None`` when nothing was filed or the
        databases are not configured.
    """
    from personalscraper.dispatch.post_maintenance import (  # noqa: PLC0415 — the dispatch tree loads only when a filing asks
        collect_touched_destinations,
    )

    filed = sorted(str(path) for paths in collect_touched_destinations(list(results)).values() for path in paths)
    if dry_run or not filed:
        return None
    if config.acquire.db_path is None or config.indexer.db_path is None:
        return None
    store: CatalogueStore | None = None
    index: sqlite3.Connection | None = None
    try:
        store = CatalogueStore(Path(config.acquire.db_path))
        clients = ProviderClients(tvdb=_client_of(registry, "tvdb"), tmdb=_client_of(registry, "tmdb"))
        index = _open_index(config)
        _learn_ids(config, index)
        return fill(store, index, clients, now=time.time(), max_shows=max_shows, filed=filed)
    except Exception as exc:  # noqa: BLE001 — fail-soft: the catalogue never fails a filing
        log.warning("app.jobs.catalogue.fill_after_dispatch_failed", error=str(exc))
        return CatalogueRefreshReport(failed=1)
    finally:
        if index is not None:
            index.close()
        if store is not None:
            store.close()


def _learn_ids(config: Config, index: sqlite3.Connection) -> None:
    """Complete the follows of the shows the library has just learnt. Fail-soft.

    Args:
        config: Loaded configuration.
        index: An open connection to ``library.db``.
    """
    try:
        with closing(build_acquire_store(config.acquire)) as store:
            learn_library_ids(store.follow, index)
    except Exception as exc:  # noqa: BLE001 — the next detection pass completes them
        log.warning("app.jobs.catalogue.learn_ids_failed", error=str(exc))


def _open_index(config: Config) -> sqlite3.Connection:
    """Open ``library.db`` read-only.

    Args:
        config: Loaded configuration, ``indexer.db_path`` set.

    Returns:
        The read-only connection.
    """
    index = sqlite3.connect(f"file:{config.indexer.db_path}?mode=ro", uri=True)
    try:
        apply_pragmas(index)
    except sqlite3.Error:
        pass  # Read-only connection — pragmas that require writes are harmless to skip.
    return index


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
        Code 0 with the report's figures; 1 with the same figures when every show tried failed, or
        when ``acquire.db_path`` or ``indexer.db_path`` is not configured.
    """
    if config.acquire.db_path is None or config.indexer.db_path is None:
        return JobResult(1)

    with job_boundary(step_boundary, config, settings, event_bus=event_bus, build_torrent_client=False) as app_context:
        registry = app_context.provider_registry
        clients = ProviderClients(tvdb=_client_of(registry, "tvdb"), tmdb=_client_of(registry, "tmdb"))
        store = CatalogueStore(Path(config.acquire.db_path))
        index = _open_index(config)
        try:
            report = refresh(store, index, clients, now=time.time(), max_shows=max_shows)
        finally:
            index.close()
            store.close()
        if report.refreshed:  # an episode aired since is missing, or no longer
            app_context.event_bus.emit(LibraryEpisodesCorrected(source="app.jobs.catalogue", files=report.refreshed))

    counts = {
        "refreshed": report.refreshed,
        "failed": report.failed,
        "skipped": report.skipped,
        "remaining": report.remaining,
    }
    if row is not None:
        row.record_counts(counts)
    # « Every show tried failed » is an outage (a provider down, a key refused), not a quiet run: code 1 closes the
    # row ``error``. A skipped show (no client) was never tried, and one show refreshed is a run that worked.
    return JobResult(1 if report.failed and not report.refreshed else 0, counts)

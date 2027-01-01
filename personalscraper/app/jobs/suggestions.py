"""The ``suggestions-refresh`` job: rebuild the suggestions deck from the providers' recommendations.

What it has left of its bound on provider calls, once the deck's cards are complete, fills the library's synopses
in the metadata language (``acquire.library_synopses``). The follow rules are matched again by the same run.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

from personalscraper.acquire.library_synopses import SynopsisClient, complete_synopses, lacks_synopses
from personalscraper.acquire.store import build_acquire_store
from personalscraper.acquire.suggestion_popular import PopularReader
from personalscraper.acquire.suggestions_refresh import (
    DEFAULT_MAX_DETAILS,
    DEFAULT_MAX_SEEDS,
    CardReader,
    Recommender,
    SheetTitleReader,
    awaits_card_titles,
    refresh_suggestions,
)
from personalscraper.acquire.viewed_suggestions import VIEWED_PER_RUN, refresh_viewed
from personalscraper.api.metadata.registry import ProviderRegistry, RecommendationProvider, UnknownProviderError
from personalscraper.app.acquisition.follow_rules import MIN_INTERVAL_S
from personalscraper.app.acquisition.held_titles import held_titles
from personalscraper.app.acquisition.viewed_titles import watched_by_accounts
from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.app.store.store import build_app_store
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import t
from personalscraper.indexer.library_view import LibraryIndex

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.viewed_suggestions import ViewedSeed
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    max_seeds: int = DEFAULT_MAX_SEEDS,
    max_details: int = DEFAULT_MAX_DETAILS,
    force: bool = False,
    step_boundary: JobBoundary | None = None,
    index_factory: Callable[[Path], LibraryIndex] = LibraryIndex,
    on_warning: Callable[[str], None] | None = None,
    on_report: Callable[[dict[str, int | bool]], None] | None = None,
) -> JobResult:
    """Rebuild the suggestions deck, asking at most *max_seeds* seeds.

    A provider failure on one seed is counted and the run goes on; a run in which no provider
    answered leaves the previous deck as it was. A run in which every call failed (refused or
    unreachable) is a failed run; a run with no provider listed is a state of the configuration and
    succeeds (row 916).

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the refresh emits.
        row: The caller's run row, or ``None``.
        max_seeds: The most seeds asked in this run.
        max_details: The most provider calls the run spends completing the deck's cards (rows 941, 942), then the
            library's synopses.
        force: Ask even when the deck was refreshed less than six days ago.
        step_boundary: Opens the context; ``None`` opens ``per_step_boundary``.
        index_factory: Opens the library index the seeds are read through.
        on_warning: Told that no recommendation provider is configured, in words.
        on_report: Told the run's summary (asked, failed, stored, remaining, fresh, withdrawn, details_remaining,
            viewed_asked, viewed_failed, viewed_stored, viewed_remaining,
            synopses_stored, synopses_remaining; rules_matched, rules_failed, rules_requested and rules_unread
            when a follow rule was due).

    Returns:
        Code 0 with the summary's figures; 1 with them when calls were made and none answered; 1
        with no figure when ``acquire.db_path`` or ``indexer.db_path`` is not configured.
    """
    if config.acquire.db_path is None or config.indexer.db_path is None:
        return JobResult(1)

    with job_boundary(step_boundary, config, settings, event_bus=event_bus, build_torrent_client=False) as app_context:
        # The registry's unfiltered list: a provider whose circuit is open fails its ask, which
        # the refresh counts and goes on from.
        providers = cast("list[Recommender]", list(app_context.provider_registry.providers_for(RecommendationProvider)))
        if not providers and on_warning is not None:
            on_warning(t("cli_acquisition.suggestions_refresh.no_provider"))
        index = index_factory(Path(config.indexer.db_path))
        store = build_acquire_store(config.acquire)
        now = int(time.time())
        try:
            report = refresh_suggestions(
                store,
                lambda: held_titles(index),
                providers,
                now=now,
                max_seeds=max_seeds,
                force=force,
                cards=card_reader(app_context.provider_registry),
                show_titles=show_titles(app_context.provider_registry),
                max_details=max_details,
                popular=popular_titles(app_context.provider_registry),
                rejected=_rejections(config),
            )
            viewed = refresh_viewed(
                store,
                _watched(config, store, now),
                providers,
                now=now,
                calls=report.calls_left,
                cards=card_reader(app_context.provider_registry),
                show_titles=show_titles(app_context.provider_registry),
                max_seeds=min(max_seeds, VIEWED_PER_RUN),
                held=held_titles(index),
            )
            synopses_stored, synopses_remaining = complete_synopses(
                store,
                held_titles(index),
                _synopsis_clients(app_context.provider_registry),
                language=config.scraper.language,
                now=now,
                calls=viewed.calls_left,
            )
        finally:
            store.close()
        rules = _match_rules(config, settings, app_context.event_bus, app_context.provider_registry)

        summary: dict[str, int | bool] = {
            "asked": report.asked,
            "failed": report.failed,
            "stored": report.stored,
            "remaining": report.remaining,
            "fresh": report.fresh,
            "withdrawn": report.withdrawn,
            "details_remaining": report.details_remaining,
            "viewed_asked": viewed.asked,
            "viewed_failed": viewed.failed,
            "viewed_stored": viewed.stored,
            "viewed_remaining": viewed.remaining,
            "synopses_stored": synopses_stored,
            "synopses_remaining": synopses_remaining,
            **rules,
        }
        if on_report is not None:
            on_report(summary)
        counts = {k: int(v) for k, v in summary.items()}
        if row is not None:
            row.record_counts(counts)
    # Every call refused or unreachable: the run settles "error" with its counts (row 916).
    return JobResult(1 if report.asked + viewed.asked == 0 and report.failed + viewed.failed > 0 else 0, counts)


def _watched(config: Config, store: AcquireStore, now: float) -> list[list[ViewedSeed]]:
    """Read what each account watched, its seeds.

    Args:
        config: The typed configuration.
        store: The acquire store (the aired catalogue).
        now: Unix time.

    Returns:
        Each account's seeds.
    """
    app = build_app_store(config)
    try:
        return watched_by_accounts(app, store.catalogue, now=now)
    finally:
        app.close()


def _match_rules(
    config: Config, settings: Settings, event_bus: EventBus, providers: ProviderRegistry
) -> dict[str, int | bool]:
    """Match the follow rules due again, and ask for what those allowed to may ask for.

    The run costs nothing where no rule is due: the application's services are built only for one.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: The bus the screens hear.
        providers: The job's provider registry.

    Returns:
        ``rules_matched``, ``rules_failed``, ``rules_requested``, and ``rules_unread``, the shows left out for want
        of their record; empty where no rule is due.
    """
    store = build_acquire_store(config.acquire)
    now = int(time.time())
    try:
        if not store.rules.any_due(now - MIN_INTERVAL_S, now=now):
            return {}
    finally:
        store.close()
    from personalscraper.app.composition import build_app_services  # noqa: PLC0415 — loads only when a rule is due

    services = build_app_services(config, settings, event_bus=event_bus, providers=providers)
    try:
        done = services.acquisition.rules.refresh()
    finally:
        services.close()
    return {
        "rules_matched": done.matched,
        "rules_failed": done.failed,
        "rules_requested": done.requested,
        "rules_unread": done.unread,
    }


def lacks_first_fill(config: Config) -> bool:
    """Say whether a screen still waits for this job: a suggested title to read, or a synopsis never asked for.

    After a migration that has the deck's titles read again, a card names its medium otherwise than its sheet;
    after a first deployment, or a change of the metadata language, the lists read English; both until the job's
    next boundary. The scheduler asks this once after its start (``Scheduler``'s ``first_fills``).

    Args:
        config: Loaded configuration.

    Returns:
        ``True`` when a run would ask for one; ``False`` where a store's path is not configured.

    Raises:
        IndexUnavailable: The library index cannot be read.
        sqlite3.Error: ``acquire.db`` cannot be read.
    """
    if config.acquire.db_path is None or config.indexer.db_path is None:
        return False
    return awaits_card_titles(Path(config.acquire.db_path)) or lacks_synopses(
        Path(config.acquire.db_path),
        held_titles(LibraryIndex(Path(config.indexer.db_path))),
        language=config.scraper.language,
        now=int(time.time()),
    )


def card_reader(registry: ProviderRegistry) -> CardReader | None:
    """Return the client a card's title and poster are read from: the registry's TMDB (rows 941, 942).

    Args:
        registry: The provider registry.

    Returns:
        The TMDB client; ``None`` when TMDB is not built (no key), and the cards keep the source's title.
    """
    try:
        tmdb = registry.get("tmdb")
    except UnknownProviderError:
        return None
    return cast("CardReader", tmdb) if callable(getattr(tmdb, "get_title_card", None)) else None


def popular_titles(registry: ProviderRegistry) -> PopularReader | None:
    """Return the client that says what is popular now: the registry's TMDB.

    Args:
        registry: The provider registry.

    Returns:
        The TMDB client; ``None`` when TMDB is not built (no key), and nothing completes the deck.
    """
    try:
        tmdb = registry.get("tmdb")
    except UnknownProviderError:
        return None
    return cast("PopularReader", tmdb) if callable(getattr(tmdb, "get_popular", None)) else None


def _rejections(config: Config) -> list[set[tuple[str, str, str]]]:
    """Read what each account rejected, so the deck keeps enough cards for each.

    Args:
        config: The typed configuration.

    Returns:
        One set of keys per account that rejected anything.
    """
    store = build_app_store(config)
    try:
        return store.suggestion_rejections.by_account()
    finally:
        store.close()


def show_titles(registry: ProviderRegistry) -> SheetTitleReader | None:
    """Return the client a suggested show's title is read from, as its sheet reads it: the registry's TVDB.

    Args:
        registry: The provider registry.

    Returns:
        The TVDB client; ``None`` when TVDB is not built (no key), and the cards keep TMDB's title.
    """
    try:
        tvdb = registry.get("tvdb")
    except UnknownProviderError:
        return None
    return cast("SheetTitleReader", tvdb) if callable(getattr(tvdb, "get_series", None)) else None


def _synopsis_clients(registry: ProviderRegistry) -> dict[str, SynopsisClient]:
    """Return the clients a library medium's synopsis is asked of: TVDB and TMDB, those this instance built.

    Args:
        registry: The provider registry.

    Returns:
        The clients by provider name; one with no key is left out.
    """
    clients: dict[str, SynopsisClient] = {}
    for name in ("tvdb", "tmdb"):
        try:
            client = registry.get(name)
        except UnknownProviderError:
            continue
        if callable(getattr(client, "get_synopsis", None)):
            clients[name] = cast("SynopsisClient", client)
    return clients

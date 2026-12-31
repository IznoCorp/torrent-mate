"""The ``plex-watchlist-refresh`` job: read each account's Plex watchlist, hourly.

It has no command. It reads plex.tv and TMDB, writes ``app.db`` alone, and follows nor downloads
nothing (:mod:`personalscraper.app.acquisition.plex_watchlist`).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from contextlib import closing
from typing import TYPE_CHECKING

from personalscraper.api.plex_account import PlexAccountClient
from personalscraper.app.accounts.plex_sign_in import CLIENT_IDENTIFIER_SETTING, PRODUCTS
from personalscraper.app.accounts.token_vault import MalformedTokenKey, TokenVault
from personalscraper.app.acquisition.plex_watchlist import WatchlistClient, refresh_watchlists
from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.app.jobs.suggestions import card_reader, show_titles
from personalscraper.app.store.store import build_app_store
from personalscraper.conf.environment import current_environment
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.jobs.plex_watchlist")


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    step_boundary: JobBoundary | None = None,
    client: WatchlistClient | None = None,
    clock: Callable[[], float] = time.time,
) -> JobResult:
    """Read the watchlist of every account that kept a Plex token.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears which accounts' lists changed.
        row: The caller's run row, or ``None``.
        step_boundary: Opens the context; ``None`` opens ``per_step_boundary``.
        client: Reads plex.tv; ``None`` builds the account client.
        clock: The epoch clock.

    Returns:
        Code 0 with the reading's figures, and no figure where no token key is set (none is kept);
        1 when a key is malformed, or plex.tv answered for no account asked.
    """
    try:
        vault = TokenVault.from_settings(settings)
    except MalformedTokenKey as exc:
        log.error("plex_token.keys_malformed", error=str(exc))
        return JobResult(1)
    if vault is None:
        return JobResult(0)
    with (
        job_boundary(step_boundary, config, settings, event_bus=event_bus, build_torrent_client=False) as app_context,
        closing(build_app_store(config)) as store,
    ):
        if client is None:
            identifier = store.settings.setting(CLIENT_IDENTIFIER_SETTING) or uuid.uuid4().hex
            client = PlexAccountClient(product=PRODUCTS[current_environment()], client_identifier=identifier)
        counts = refresh_watchlists(
            store,
            vault,
            client,
            card_reader(app_context.provider_registry),
            show_titles(app_context.provider_registry),
            bus=app_context.event_bus,
            now=int(clock()),
        )
    if row is not None:
        row.record_counts(counts)
    failed = counts["unreachable"] > 0 and counts["unreachable"] == counts["accounts"]
    return JobResult(1 if failed else 0, counts)

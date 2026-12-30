"""The ``backfill-ids`` job: fill the library's missing cross-provider ids and ratings."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.jobs.base import JobResult, repeat_events
from personalscraper.core.closing import close_each
from personalscraper.core.event_bus import EventBus

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    show: str | None = None,
    ids_only: bool = False,
    ratings_only: bool = False,
    dry_run: bool = False,
) -> JobResult:
    """Run one backfill pass over the library.

    A provider's breaker opening during the pass is pushed to the accounts that receive it.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the pass emits.
        row: The caller's run row, or ``None``.
        show: Restrict the pass to one show.
        ids_only: Fill the ids only.
        ratings_only: Fill the ratings only.
        dry_run: Ask no provider and commit nothing.

    Returns:
        Code 0 with the pass's figures; 1 when ``indexer.db_path`` is not configured.
    """
    from personalscraper.app.composition import build_app_context  # noqa: PLC0415 — loads only when a pass runs
    from personalscraper.app.notifications.wiring import AttachedRelay, attach_push_relay  # noqa: PLC0415
    from personalscraper.indexer import migrations as _migrations_pkg  # noqa: PLC0415
    from personalscraper.indexer.db import apply_migrations, open_db  # noqa: PLC0415
    from personalscraper.indexer.scanner import run_backfill_ids  # noqa: PLC0415

    if config.indexer.db_path is None:
        return JobResult(1)

    # The driver consumes the registry directly: it handles chain/fan_out itself.
    app_context = build_app_context(config, settings)
    repeat_events(app_context.event_bus, event_bus)
    registry = app_context.provider_registry if not dry_run else None

    # Open DB in writer mode, apply migrations, then run the backfill pass.
    conn = open_db(Path(config.indexer.db_path), event_bus=app_context.event_bus)
    apply_migrations(conn, Path(_migrations_pkg.__file__).parent)
    push_relay = AttachedRelay(None) if dry_run else attach_push_relay(config, settings, app_context.event_bus)

    try:
        stats = run_backfill_ids(
            conn,
            event_bus=app_context.event_bus,
            registry=registry,
            show_filter=show,
            ids_only=ids_only,
            ratings_only=ratings_only,
            dry_run=dry_run,
        )
        if not dry_run:
            conn.commit()
    finally:
        close_each(push_relay.close, conn.close)

    counts = {
        "items_scanned": stats.items_scanned,
        "items_updated": stats.items_updated,
        "items_skipped": stats.items_skipped,
        "items_failed": stats.items_failed,
        "ids_added_count": stats.ids_added_count,
        "ratings_added_count": stats.ratings_added_count,
    }
    if row is not None:
        row.record_counts(counts)
    return JobResult(0, counts)

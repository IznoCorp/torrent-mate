"""The index jobs (``index-full``, ``index-enrich``): one library scan, as ``library-index`` runs it."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from personalscraper.app.jobs.base import JobResult
from personalscraper.core.closing import close_each
from personalscraper.core.event_bus import EventBus, current_correlation_id
from personalscraper.core.run_history_port import INCOMPLETE_EXIT

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings


def run(
    config: Config | None,
    settings: Settings | None,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    mode: str = "full",
    disk: str | None = None,
    budget: int | None = None,
    no_budget: bool = False,
    backfill_streams: bool = False,
    dry_run: bool = False,
    wait_for_lock: int = 0,
    config_path: Path | None = None,
    confirm_bulk_change: bool = False,
    rebuild: bool = False,
    replaced: bool = False,
) -> JobResult:
    """Run one indexer scan; the scan prints its own JSON summary.

    A disk's breaker opening during the scan is pushed to the accounts that receive it.

    Args:
        config: Loaded configuration; ``None`` attaches no push relay (the scan loads its own).
        settings: Loaded settings; ``None`` attaches no push relay.
        event_bus: The scan's bus.
        row: The caller's run row; a scan states no counts on it.
        mode: The scan mode (``full``, ``quick``, ``incremental``, ``enrich``).
        disk: Restrict the scan to this disk label.
        budget: Wall-clock cap in seconds; ``None`` keeps the configured one.
        no_budget: Run with no wall-clock cap.
        backfill_streams: With ``enrich``, re-extract the streams missing columns.
        dry_run: Roll every write back, and push nothing.
        wait_for_lock: Seconds to wait for the writer lock.
        config_path: The configuration the scan loads; ``None`` resolves the standard one.
        confirm_bulk_change: Bypass the bulk-change freeze guard.
        rebuild: Quarantine a corrupt database and rebuild it.
        replaced: *disk* is a new volume in the place of one that will not come back.

    Returns:
        The scan's code, with no counts; ``incomplete`` when the scan says it did not read all it was
        asked to, which is no failure.
    """
    from personalscraper.app.notifications.wiring import (  # noqa: PLC0415 — loads only when a scan runs
        AttachedRelay,
        attach_push_relay,
    )
    from personalscraper.indexer.cli import library_index_command  # noqa: PLC0415

    push_relay = (
        attach_push_relay(config, settings, event_bus)
        if config is not None and settings is not None and not dry_run
        else AttachedRelay(None)
    )
    # Bind a fresh ``run_id`` for the duration of the scan — every Event
    # constructed downstream captures it as ``correlation_id``.
    token = current_correlation_id.set(str(uuid4()))
    try:
        code = library_index_command(
            mode=mode,
            disk=disk,
            budget_seconds=budget,
            no_budget=no_budget,
            backfill_streams=backfill_streams,
            dry_run=dry_run,
            wait_for_lock_seconds=wait_for_lock,
            config_path=config_path,
            confirm_bulk_change=confirm_bulk_change,
            rebuild=rebuild,
            replaced=replaced,
            event_bus=event_bus,
        )
    finally:
        close_each(push_relay.close, lambda: current_correlation_id.reset(token))
    return JobResult(code, incomplete=code == INCOMPLETE_EXIT)

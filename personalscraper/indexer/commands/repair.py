"""Repair indexer command functions."""

from __future__ import annotations

from pathlib import Path

import typer

from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import t
from personalscraper.logger import get_logger

log = get_logger("indexer.cli")


def library_repair_command(
    *,
    budget_seconds: float = 60.0,
    dry_run: bool = False,
    config_path: Path | None = None,
    event_bus: EventBus,
) -> int:
    """Drain the repair queue within a wall-clock time budget.

    Delegates to :func:`~personalscraper.indexer.repair.drain`.  The noop
    processor is used by default (real handlers wired in later phases).

    With ``dry_run=True`` the command opens the DB read-only, inspects the
    queue depth, and prints a preview JSON without modifying any rows.

    Args:
        budget_seconds: Maximum wall-clock seconds to spend draining.
            Default ``60.0`` seconds.
        dry_run: When ``True``, report queue depth without draining (no writes).
        config_path: Optional explicit path to config.json5 or config directory.
        event_bus: Required :class:`EventBus` forwarded to ``open_db`` so the
            pre-open free-space guard emits ``DiskFullWarning`` on the run's
            subscriber-wired bus.

    Returns:
        ``0`` on completion (budget exhausted or queue empty), ``1`` on error,
        :data:`~personalscraper.indexer.commands.scan.INCOMPLETE_EXIT` (``4``) when the
        drain deferred a row: what it needed could not be read (a disk off its volume, a
        file that cannot be stat'd), so the work it was asked to do is not done. An
        all-deferred drain read ``succeeded=0, failed=0`` and exited ``0``.
    """
    import json  # noqa: PLC0415

    from personalscraper.conf.loader import (  # noqa: PLC0415
        ConfigNotFoundError,
        ConfigValidationError,
        load_config,
        resolve_config_path,
    )
    from personalscraper.indexer.commands._ceremony import (  # noqa: PLC0415
        IndexerCeremonyError,
        open_indexer_db,
    )
    from personalscraper.indexer.commands.scan import INCOMPLETE_EXIT  # noqa: PLC0415
    from personalscraper.indexer.repair import drain, repair_processor  # noqa: PLC0415

    log.info("indexer.cli.repair", budget_seconds=budget_seconds, dry_run=dry_run)

    # --- Load config ---
    try:
        cfg = load_config(resolve_config_path(config_path))
    except (ConfigNotFoundError, ConfigValidationError) as exc:
        typer.echo(t("cli_library.indexer_repair.config_error", error=str(exc)), err=True)
        return 1

    db_path = cfg.indexer.db_path
    assert db_path is not None, "indexer.db_path must be resolved"

    try:
        with open_indexer_db(db_path, event_bus=event_bus) as conn:
            if dry_run:
                # Read-only preview: count pending rows without draining any.
                from personalscraper.indexer.repair import get_queue_health  # noqa: PLC0415

                oldest, depth = get_queue_health(conn)
                summary = {
                    "dry_run": True,
                    "repair_would_drain": depth,
                    "oldest_pending_age_seconds": oldest,
                    "budget_seconds": budget_seconds,
                }
                log.info("indexer.cli.repair_would_drain", pending_depth=depth, budget_seconds=budget_seconds)
                typer.echo(json.dumps(summary))
                return 0

            stats = drain(conn, budget_seconds=budget_seconds, processor=repair_processor)

            summary = {
                "processed": stats.processed,
                "succeeded": stats.succeeded,
                "failed": stats.failed,
                # Left pending because what they need could not be read; the next drain
                # retries them. Without it a drain that could not do its work read 0/0.
                "deferred": stats.deferred,
                "budget_exhausted": stats.budget_exhausted,
                "pending_depth": stats.pending_depth,
            }
            typer.echo(json.dumps(summary))
            return INCOMPLETE_EXIT if stats.deferred else 0
    except IndexerCeremonyError:
        return 1


# ---------------------------------------------------------------------------
# library-show
# ---------------------------------------------------------------------------

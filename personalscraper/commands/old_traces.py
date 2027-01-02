"""``personalscraper old-traces``: the daily clearing by hand, and what it would remove.

The pass is :mod:`personalscraper.app.jobs.old_traces`'s: the printed text of old successful passes, and the old copies
the migrations made of the stores.
"""

from __future__ import annotations

import time

import typer

from personalscraper import cli_helpers
from personalscraper.app.jobs import old_traces as old_traces_job
from personalscraper.cli_app import command_with_telemetry
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import t


@command_with_telemetry("old-traces", help=t("cli_maintenance.old_traces.help"))
@cli_helpers.handle_cli_errors
def old_traces(
    ctx: typer.Context,
    dry_run: bool = typer.Option(False, "--dry-run", help=t("cli_maintenance.old_traces.dry_run_help")),
) -> None:
    """Remove the old printed texts and the old copies of the stores, or say which.

    Args:
        ctx: Typer context carrying the loaded configuration.
        dry_run: Name what would leave, and remove nothing.

    Raises:
        typer.Exit: Exit code 1 when a copy could not be removed.
    """
    config = ctx.obj.config
    assert config is not None
    found = old_traces_job.find(config, now=time.time(), config_dir=ctx.obj.config_override)
    typer.echo(t("cli_maintenance.old_traces.texts", texts=found.texts))
    for copy in found.copies:
        typer.echo(t("cli_maintenance.old_traces.copy", path=str(copy)))
    if found.held_by is not None:
        typer.echo(t("cli_maintenance.old_traces.held", path=str(found.held_by)))
    elif not found.copies:
        typer.echo(t("cli_maintenance.old_traces.no_copy"))
    if dry_run:
        typer.echo(t("cli_maintenance.old_traces.nothing_removed"))
        return
    result = old_traces_job.run(
        config, cli_helpers.get_settings(), event_bus=EventBus(), row=None, config_dir=ctx.obj.config_override
    )
    typer.echo(
        t(
            "cli_maintenance.old_traces.done",
            texts=result.counts["texts_removed"],
            copies=result.counts["copies_removed"],
        )
    )
    if result.code:
        typer.echo(t("cli_maintenance.old_traces.left", copies=result.counts["copies_not_removed"]), err=True)
        raise typer.Exit(result.code)

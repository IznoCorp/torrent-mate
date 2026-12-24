"""``personalscraper library-catalogue-refresh`` — fill the aired catalogue.

Reads the shows of the library index (read only), asks the TVDB / TMDB clients
for what the politeness rule makes due (a continuing show once a week, an ended
show once) and writes ``acquire.db``'s catalogue. ``--max`` bounds the shows
attempted in one run (each costs one ``get_tv`` and one ``get_episodes`` per
season); the rest waits for the next one. The PM2 cron is the operator's to add.
"""

from __future__ import annotations

import json

import typer

from personalscraper import cli_helpers
from personalscraper.acquire.catalogue import refresh_catalogue
from personalscraper.app.jobs import catalogue as catalogue_job
from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors, per_step_boundary
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import t


@app.command("library-catalogue-refresh", help=t("cli_library.catalogue.library_catalogue_refresh_help"))
@handle_cli_errors
def library_catalogue_refresh(
    ctx: typer.Context,
    max_shows: int = typer.Option(
        catalogue_job.DEFAULT_MAX_SHOWS,
        "--max",
        min=1,
        help=t("cli_library.catalogue.library_catalogue_refresh_max_shows_help"),
    ),
) -> None:
    """Refresh the aired catalogue of the shows that are due, at most ``--max``.

    Prints a JSON summary (refreshed, failed, skipped, remaining). A provider
    failure on one show keeps that show's previous rows and the run goes on.

    Examples:
        personalscraper library-catalogue-refresh --max 20
    """
    config = ctx.obj.config
    assert config is not None  # set by the CLI root callback
    if config.acquire.db_path is None or config.indexer.db_path is None:
        typer.echo(t("cli_library.catalogue.db_paths_not_configured"), err=True)
        raise typer.Exit(code=1)

    result = catalogue_job.run(
        config,
        cli_helpers.get_settings(),
        event_bus=EventBus(),
        row=None,
        max_shows=max_shows,
        step_boundary=per_step_boundary,
        refresh=refresh_catalogue,
    )
    typer.echo(json.dumps(result.counts))
    if result.code:
        raise typer.Exit(code=result.code)

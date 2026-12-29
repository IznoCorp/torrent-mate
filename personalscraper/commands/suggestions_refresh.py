"""``personalscraper acquisition-suggestions-refresh`` — rebuild the suggestions deck.

Seeds the configured recommendation providers with the titles the follows and the library hold
(the library read through the index, never ``library.db`` by SQL) and replaces the deck in
``acquire.db``. Polite, as ``library-catalogue-refresh`` is: a deck younger than six days is not
asked again (``--force`` lifts it) and ``--max`` bounds the seeds asked in one run, the least
recently asked first. Meant to run under ``personalscraper schedule`` (daily; the deck itself is rebuilt once a week).

Examples:
    personalscraper acquisition-suggestions-refresh --max 10
"""

from __future__ import annotations

import json

import typer

from personalscraper import cli_helpers
from personalscraper.acquire.suggestions_refresh import DEFAULT_MAX_DETAILS, DEFAULT_MAX_SEEDS
from personalscraper.app.jobs import suggestions as suggestions_job
from personalscraper.cli_app import command_with_telemetry
from personalscraper.cli_helpers import handle_cli_errors, per_step_boundary
from personalscraper.commands._cli_run_row import cli_run_row
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import t
from personalscraper.indexer.library_view import LibraryIndex


@command_with_telemetry("acquisition-suggestions-refresh", help=t("cli_acquisition.suggestions_refresh.command_help"))
@handle_cli_errors
def acquisition_suggestions_refresh(
    ctx: typer.Context,
    max_seeds: int = typer.Option(
        DEFAULT_MAX_SEEDS,
        "--max",
        min=1,
        help=t("cli_acquisition.suggestions_refresh.max_help"),
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help=t("cli_acquisition.suggestions_refresh.force_help"),
    ),
    max_details: int = typer.Option(
        DEFAULT_MAX_DETAILS,
        "--max-details",
        min=0,
        help=t("cli_acquisition.suggestions_refresh.max_details_help"),
    ),
) -> None:
    """Rebuild the suggestions deck from the providers' recommendations, at most ``--max`` seeds.

    Prints a JSON summary (asked, failed, stored, remaining, fresh, withdrawn, details_remaining,
    synopses_stored, synopses_remaining). A provider failure on one seed is counted and the run goes on; a run
    in which no provider answered leaves the previous deck as it was.

    Args:
        ctx: Typer context carrying the loaded configuration.
        max_seeds: The most seeds asked in this run.
        force: Ask even when the deck was refreshed less than six days ago.
        max_details: The most provider calls spent giving the cards their title and poster (rows 941, 942), then the
            library its synopses in the metadata language.

    Raises:
        typer.Exit: Code 1 when ``acquire.db_path`` or ``indexer.db_path`` is not configured, or when calls
            were made and none answered (every one refused or unreachable): the counts are printed first and
            the run's row closes ``error``.
    """
    config = ctx.obj.config
    assert config is not None  # set by the CLI root callback
    if config.acquire.db_path is None or config.indexer.db_path is None:
        typer.echo(t("cli_acquisition.suggestions_refresh.db_paths_not_configured"), err=True)
        raise typer.Exit(code=1)

    settings = cli_helpers.get_settings()
    with cli_run_row(config, "acquisition-suggestions-refresh") as run_rec:
        result = suggestions_job.run(
            config,
            settings,
            event_bus=EventBus(),
            row=run_rec,
            max_seeds=max_seeds,
            max_details=max_details,
            force=force,
            step_boundary=per_step_boundary,
            index_factory=LibraryIndex,
            on_warning=lambda message: typer.echo(message, err=True),
            on_report=lambda summary: typer.echo(json.dumps(summary)),
        )
        # Raised inside the row's context: the row ends in error, as the scheduler's run of the same refresh does.
        if result.code:
            raise typer.Exit(code=result.code)

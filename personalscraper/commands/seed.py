"""CLI command group: ``personalscraper seed`` — manual seed-pure tagger (O1).

Sub-commands:
- ``seed mark <info_hash>``   — apply the ``seed-pure`` tag to a torrent.
- ``seed unmark <info_hash>`` — remove the ``seed-pure`` tag from a torrent.
- ``seed list``               — list all completed torrents tagged ``seed-pure``.
- ``seed sweep [--dry-run]``  — stamp met obligations, release those whose torrent left.

Registered as a Typer sub-group (``seed_app = typer.Typer(...)`` mounted via
``_root_app.add_typer``). Sub-commands use ``@seed_app.command("name")``
(NOT ``@command_with_telemetry`` which is root-app-only).
Uses ``@handle_cli_errors``, ``per_step_boundary``,
``build_torrent_client=True`` (all three sub-commands touch the torrent client;
the guard ``torrent_client is not None`` is checked at command entry and exits 1
with a clear message otherwise).

Import direction: commands/ imports core/, acquire/, api/torrent/, cli_app, cli_helpers only.
"""

from __future__ import annotations

import dataclasses
import json
import time
from contextlib import nullcontext

import typer
from rich.console import Console
from rich.table import Table

from personalscraper import cli_helpers
from personalscraper.acquire.obligations import DEFAULT_CONFIRM_ABSENT_AFTER_S, sweep_obligations
from personalscraper.cli_app import app as _root_app
from personalscraper.cli_helpers import handle_cli_errors, per_step_boundary
from personalscraper.commands._cli_run_row import cli_run_row
from personalscraper.core.tags import SEED_PURE
from personalscraper.logger import get_logger

log = get_logger("cli.seed")


class _SweepFailedError(RuntimeError):
    """A sweep that wrote nothing: its message closes the run row ``error``, then exit 1."""


# Typer sub-group for the ``seed`` command.
seed_app = typer.Typer(help="Tag torrents as seed-only (seed-pure) or inspect the list.")

console = Console()


@seed_app.command("mark")
@handle_cli_errors
def seed_mark(
    ctx: typer.Context,
    info_hash: str = typer.Argument(..., help="Lowercase-hex info hash of the torrent to tag."),
) -> None:
    """Apply the ``seed-pure`` tag to a torrent already in the client.

    Idempotent: tagging a torrent that already carries ``seed-pure`` is a
    no-op at the client level.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        info_hash: Lowercase-hex info hash of the torrent to tag.

    Raises:
        typer.Exit: Exit code 1 when no torrent client is configured.
    """
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    with per_step_boundary(config, settings, build_torrent_client=True) as app_context:
        if app_context.torrent_client is None:
            log.error("seed_mark_no_client", info_hash=info_hash)
            console.print("[red]Error:[/red] No torrent client configured. Check config/torrent.json5.")
            raise typer.Exit(code=1)
        app_context.torrent_client.add_tags(info_hash, [SEED_PURE])
        log.info("seed_marked", info_hash=info_hash, tag=SEED_PURE)
        console.print(f"[green]Marked[/green] {info_hash} as [bold]{SEED_PURE}[/bold].")


@seed_app.command("unmark")
@handle_cli_errors
def seed_unmark(
    ctx: typer.Context,
    info_hash: str = typer.Argument(..., help="Lowercase-hex info hash of the torrent to untag."),
) -> None:
    """Remove the ``seed-pure`` tag from a torrent in the client.

    Idempotent: removing the tag from a torrent that does not carry it is a
    no-op at the client level.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        info_hash: Lowercase-hex info hash of the torrent to untag.

    Raises:
        typer.Exit: Exit code 1 when no torrent client is configured.
    """
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    with per_step_boundary(config, settings, build_torrent_client=True) as app_context:
        if app_context.torrent_client is None:
            log.error("seed_unmark_no_client", info_hash=info_hash)
            console.print("[red]Error:[/red] No torrent client configured. Check config/torrent.json5.")
            raise typer.Exit(code=1)
        app_context.torrent_client.remove_tags(info_hash, [SEED_PURE])
        log.info("seed_unmarked", info_hash=info_hash, tag=SEED_PURE)
        console.print(f"[green]Unmarked[/green] {info_hash} — [bold]{SEED_PURE}[/bold] tag removed.")


@seed_app.command("list")
@handle_cli_errors
def seed_list(ctx: typer.Context) -> None:
    """List all completed torrents currently tagged ``seed-pure``.

    Queries the torrent client for completed torrents and filters those
    whose ``tags`` list contains ``SEED_PURE``. Output is a Rich table
    with columns: Hash, Name, Tags, State.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.

    Raises:
        typer.Exit: Exit code 1 when no torrent client is configured.
    """
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    with per_step_boundary(config, settings, build_torrent_client=True) as app_context:
        if app_context.torrent_client is None:
            log.error("seed_list_no_client")
            console.print("[red]Error:[/red] No torrent client configured. Check config/torrent.json5.")
            raise typer.Exit(code=1)
        torrents = app_context.torrent_client.get_completed()
        seed_pure_torrents = [t for t in torrents if SEED_PURE in (getattr(t, "tags", None) or [])]
        log.info("seed_list", total=len(torrents), seed_pure=len(seed_pure_torrents))
        if not seed_pure_torrents:
            console.print(f"No completed torrents tagged [bold]{SEED_PURE}[/bold].")
            return
        table = Table(title=f"Torrents tagged '{SEED_PURE}'", show_lines=True)
        table.add_column("Hash", style="dim", no_wrap=True)
        table.add_column("Name")
        table.add_column("Tags")
        table.add_column("State")
        for t in seed_pure_torrents:
            table.add_row(
                t.hash,
                t.name,
                ", ".join(t.tags),
                t.state,
            )
        console.print(table)


@seed_app.command("sweep")
@handle_cli_errors
def seed_sweep(
    ctx: typer.Context,
    dry_run: bool = typer.Option(False, "--dry-run", help="Read and count, write nothing."),
    confirm_absent_after: int = typer.Option(
        DEFAULT_CONFIRM_ABSENT_AFTER_S,
        "--confirm-absent-after",
        help="Seconds a torrent must stay absent from the client before its obligation is released.",
    ),
) -> None:
    """Run one seed-obligation sweep and print its report as one JSON line.

    Asks the torrent client once about every unreleased obligation, stamps
    ``satisfied_at`` on those whose floor is reached and ``released_at`` on those
    whose torrent stayed gone for the confirmation delay. Meant to run hourly
    under PM2 (``personalscraper-seed-sweep``).

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        dry_run: Read and count, write nothing.
        confirm_absent_after: Seconds a torrent must stay absent before release.

    Raises:
        typer.Exit: Exit code 1 when no torrent client or no acquire store is
            configured, or when the client failed (nothing was written).
    """
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    # §1/§5: the cron's run is a pipeline_run row with its counts, like grab/search/follow, so a
    # failing sweep is visible outside the PM2 log. A dry run stays silent (library/analyze.py).
    run_row_cm = cli_run_row(config, "seed-sweep") if not dry_run else nullcontext(None)
    try:
        with run_row_cm as run_rec, per_step_boundary(config, settings, build_torrent_client=True) as app_context:
            store = app_context.acquire.store if app_context.acquire is not None else None
            if app_context.torrent_client is None or store is None:
                log.error(
                    "seed_sweep_not_configured",
                    has_client=app_context.torrent_client is not None,
                    has_store=store is not None,
                )
                console.print("[red]Error:[/red] No torrent client or acquire store configured.")
                raise _SweepFailedError("no torrent client or acquire store configured")
            report = sweep_obligations(
                store,
                app_context.torrent_client,
                now=int(time.time()),
                confirm_absent_after_s=confirm_absent_after,
                dry_run=dry_run,
            )
            typer.echo(json.dumps(dataclasses.asdict(report)))
            if report.client_error:
                # Raised inside the run row so it closes ``error`` with this message.
                raise _SweepFailedError("torrent client error, nothing written")
            if run_rec is not None:
                run_rec.record_counts(
                    {
                        "open": report.open,
                        "satisfied": report.satisfied,
                        "marked_absent": report.marked_absent,
                        "released": report.released,
                    }
                )
    except _SweepFailedError:
        raise typer.Exit(code=1) from None


# Register the seed sub-group on the root Typer app (import side-effect, called by cli.py).
_root_app.add_typer(seed_app, name="seed")

__all__ = ["seed_app", "seed_list", "seed_mark", "seed_sweep", "seed_unmark"]

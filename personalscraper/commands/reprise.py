"""``personalscraper reprise`` — what v0 knows, read and judged before the switchover writes it.

A dry run only: no store is written, the report is printed and left in v1's data folder.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import typer

from personalscraper.app.reprise.plan import plan_reprise
from personalscraper.app.reprise.refusals import RepriseRefused
from personalscraper.app.reprise.report import build_report, render, write_report
from personalscraper.cli_app import command_with_telemetry
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.i18n import t, t_code


@command_with_telemetry("reprise", help=t("cli_reprise.help"))
@handle_cli_errors
def reprise(
    ctx: typer.Context,
    source_dir: Path = typer.Option(
        ..., "--from", help=t("cli_reprise.from_help"), exists=True, file_okay=False, resolve_path=True
    ),
) -> None:
    """Report what the reprise would carry from v0's data folder.

    Args:
        ctx: Typer context carrying the loaded ``Config``.
        source_dir: v0's data folder.

    Raises:
        typer.Exit: Code 1 when the reprise refuses to start, when a table's counts do not add up,
            or when an obligation cannot be carried.
    """
    config = ctx.obj.config
    assert config is not None
    try:
        plan = plan_reprise(config, source_dir)
    except RepriseRefused as refused:
        # ``language`` is named so that mypy does not read the sentence's values as it.
        typer.echo(t_code("cli_reprise.refusal", refused.code, language=None, **refused.params), err=True)
        raise typer.Exit(1) from refused
    report = build_report(plan)
    written = write_report(report, config.paths.data_dir, now=datetime.now().astimezone())
    typer.echo(render(report))
    for path in written:
        typer.echo(t("cli_reprise.written", path=str(path)))
    if not report.adds_up or report.blocking_obligations:
        raise typer.Exit(1)

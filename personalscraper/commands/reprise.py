"""``personalscraper reprise`` — what v0 knows, carried into v1 for the switchover.

Without ``--apply`` no store is written: the lines are written into private copies, and the report is
printed and left in v1's data folder. ``--verify`` ends the day's run: it compares both versions' stores
row by row, writes nothing and prints rules and counts. ``--undo`` puts v1's stores back as a run found
them. ``--back`` is the way back: it adds to v0's ingest tracker what v1 ingested since a date, and
writes nothing else of v0's.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import typer

from personalscraper.app.reprise.aside import undo_reprise
from personalscraper.app.reprise.back import Back, carry_back
from personalscraper.app.reprise.plan import plan_reprise
from personalscraper.app.reprise.refusals import RepriseRefused
from personalscraper.app.reprise.report import build_report, render, write_report
from personalscraper.app.reprise.verify import Verdict, verify_reprise
from personalscraper.app.reprise.write import apply_reprise, rehearse_reprise
from personalscraper.cli_app import command_with_telemetry
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.i18n import t, t_code


def _went_back(back: Back) -> None:
    """Print what going back added to v0's tracker.

    Args:
        back: What it did.
    """
    typer.echo(t("cli_reprise.back.added", total=len(back.added)))
    for name in back.added:
        typer.echo(t("cli_reprise.back.item", name=name))
    typer.echo(t("cli_reprise.back.already_there", total=back.already_there))
    if back.copy is not None:
        typer.echo(t("cli_reprise.back.copy", path=str(back.copy)))


def _verified(verdicts: tuple[Verdict, ...]) -> bool:
    """Print each rule's counts.

    Args:
        verdicts: One per rule.

    Returns:
        Whether every rule holds.
    """
    for one in verdicts:
        key = "cli_reprise.verify.broken" if one.broken else "cli_reprise.verify.holds"
        rule = t_code("cli_reprise.rule", one.rule)
        typer.echo(t(key, code=one.rule.value, rule=rule, checked=one.checked, broken=one.broken))
    broken = sum(bool(one.broken) for one in verdicts)
    typer.echo(t("cli_reprise.verify.failed", total=broken) if broken else t("cli_reprise.verify.passed"))
    return not broken


@command_with_telemetry("reprise", help=t("cli_reprise.help"))
@handle_cli_errors
def reprise(
    ctx: typer.Context,
    source_dir: Path = typer.Option(
        ..., "--from", help=t("cli_reprise.from_help"), exists=True, file_okay=False, resolve_path=True
    ),
    apply: bool = typer.Option(False, "--apply", help=t("cli_reprise.apply_help")),
    verify: bool = typer.Option(False, "--verify", help=t("cli_reprise.verify_help")),
    undo: Path | None = typer.Option(
        None, "--undo", help=t("cli_reprise.undo_help"), exists=True, file_okay=False, resolve_path=True
    ),
    back: bool = typer.Option(False, "--back", help=t("cli_reprise.back_help")),
    since: str | None = typer.Option(None, "--since", help=t("cli_reprise.since_help")),
) -> None:
    """Carry v0's data folder into v1, say what it would carry, or go back.

    Args:
        ctx: Typer context carrying the loaded ``Config``.
        source_dir: v0's data folder.
        apply: Write v1's stores.
        verify: Compare both versions' stores, and only count.
        undo: The folder an ``--apply`` set v1's stores aside in, to put them back from.
        back: Add to v0's ingest tracker what v1 ingested since ``since``.
        since: ISO 8601 date, local time unless it names its zone.

    Raises:
        typer.BadParameter: Options that do not go together, or ``--since`` that is no date.
        typer.Exit: Code 1 when the reprise refuses to start, when a table's counts do not add up,
            when an obligation cannot be carried (after every other line, with ``--apply``), or
            when ``--verify`` finds a rule broken.
    """
    config = ctx.obj.config
    assert config is not None
    if sum((apply, back, verify, undo is not None)) > 1:
        raise typer.BadParameter(t("cli_reprise.usage.one_mode"))
    if back != (since is not None):
        raise typer.BadParameter(t("cli_reprise.usage.back_with_since"))
    try:
        moment = None if since is None else datetime.fromisoformat(since)
    except ValueError as exc:
        raise typer.BadParameter(t("cli_reprise.usage.since_invalid")) from exc
    now = datetime.now().astimezone()
    try:
        if moment is not None:
            _went_back(carry_back(config, source_dir, since=moment, now=now))
            return
        if undo is not None:
            for name in undo_reprise(config, undo):
                typer.echo(t("cli_reprise.undone", name=name))
            return
        if verify:
            if not _verified(verify_reprise(config, source_dir)):
                raise typer.Exit(1)
            return
        run = apply_reprise if apply else rehearse_reprise
        plan = run(config, source_dir, planner=plan_reprise)
    except RepriseRefused as refused:
        # ``language`` is named so that mypy does not read the sentence's values as it.
        typer.echo(t_code("cli_reprise.refusal", refused.code, language=None, **refused.params), err=True)
        raise typer.Exit(1) from refused
    report = build_report(plan, applied=apply)
    written = write_report(report, config.paths.data_dir, now=now)
    typer.echo(render(report))
    if plan.aside is not None:
        typer.echo(t("cli_reprise.aside", path=str(plan.aside)))
    for path in written:
        typer.echo(t("cli_reprise.written", path=str(path)))
    if not report.adds_up or report.blocking_obligations:
        raise typer.Exit(1)

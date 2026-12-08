"""The report's counts add up table by table; ``personalscraper reprise`` prints it and writes it."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.app.reprise import plan as plan_module
from personalscraper.app.reprise.plan import Plan, Table, plan_reprise
from personalscraper.app.reprise.report import build_report, render
from personalscraper.cli import app as cli_app
from personalscraper.i18n import Language, use_language
from tests.conftest import make_cli_runner
from tests.unit.app.reprise.conftest import World
from tests.unit.app.reprise.world import media_ref


def _reports(folder: Path) -> list[Path]:
    """The report files of a folder.

    Args:
        folder: The data folder.

    Returns:
        The files, sorted.
    """
    return sorted(folder.glob("reprise-*"))


def test_the_four_counts_add_up_table_by_table(filled: World) -> None:
    """Lines read = carried + already there + left + cannot be carried, for every table."""
    report = build_report(plan_reprise(filled.config, filled.v0.root))

    counts = {t.table: (t.read, t.carried, t.already_there, t.left, t.cannot) for t in report.tallies}
    assert counts == {
        Table.FOLLOWS: (3, 2, 0, 0, 1),
        Table.REQUESTERS: (3, 2, 0, 0, 1),
        Table.WANTED: (10, 5, 0, 3, 2),
        Table.OBLIGATIONS: (2, 1, 0, 0, 1),
        Table.RATIO: (1, 0, 0, 1, 0),
        Table.CROSS_SEED: (2, 2, 0, 0, 0),
        Table.JOURNAL: (1, 1, 0, 0, 0),
        Table.INGESTED: (2, 1, 0, 0, 1),
        Table.IN_FLIGHT: (2, 1, 0, 1, 0),
        Table.ENTRY_DATES: (2, 1, 0, 1, 0),
    }
    assert report.adds_up
    assert report.blocking_obligations == 1


def test_a_line_lost_between_the_read_and_the_report_is_said(filled: World) -> None:
    """A table whose ends do not sum to the lines read is named, and the report does not add up."""
    plan = plan_reprise(filled.config, filled.v0.root)
    short = replace(plan, lines=tuple(line for line in plan.lines if line.table is not Table.JOURNAL))

    report = build_report(short)

    assert not report.adds_up
    assert [t.table for t in report.tallies if not t.adds_up] == [Table.JOURNAL]


@pytest.mark.parametrize("language", list(Language))
def test_the_readable_report(filled: World, language: Language) -> None:
    """Every code is worded in both languages; the lines it cannot carry are named with their reason."""
    report = build_report(plan_reprise(filled.config, filled.v0.root))

    with use_language(language):
        text = render(report)

    assert "No Id" in text
    assert "gonetracker aa02" in text
    assert "gonetracker bb01" in text
    assert "cli_reprise." not in text


def test_the_command_prints_and_writes_the_report(filled: World) -> None:
    """Both files go to v1's data folder, none to v0's; an obligation left aside exits in error."""
    v0_before = sorted(path.name for path in filled.v0.root.iterdir())

    result = make_cli_runner().invoke(cli_app, ["reprise", "--from", str(filled.v0.root)])

    assert result.exit_code == 1, result.output
    json_file, md_file = _reports(filled.config.paths.data_dir)
    assert (json_file.suffix, md_file.suffix) == (".json", ".md")
    written = json.loads(json_file.read_text(encoding="utf-8"))
    assert written["mode"] == "dry-run"
    assert written["addsUp"] is True
    assert written["blockingObligations"] == 1
    assert md_file.read_text(encoding="utf-8").strip() in result.output
    assert sorted(path.name for path in filled.v0.root.iterdir()) == v0_before


def test_the_command_succeeds_when_no_obligation_is_left_aside(ready: World) -> None:
    """A follow that cannot be carried is listed and does not fail the run."""
    ready.v0.follow("No Id", media_ref())

    result = make_cli_runner().invoke(cli_app, ["reprise", "--from", str(ready.v0.root)])

    assert result.exit_code == 0, result.output
    assert "No Id" in result.output


def test_the_command_exits_in_error_when_the_counts_do_not_add_up(
    ready: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run says so and fails."""
    ready.v0.journal("/invented/old-folder")
    whole = plan_module.plan_reprise

    def losing_a_line(*args: object, **kwargs: object) -> Plan:
        return replace(whole(*args, **kwargs), lines=())  # type: ignore[arg-type]

    monkeypatch.setattr("personalscraper.commands.reprise.plan_reprise", losing_a_line)

    result = make_cli_runner().invoke(cli_app, ["reprise", "--from", str(ready.v0.root)])

    assert result.exit_code == 1, result.output
    assert "do not add up" in result.output


def test_a_refused_start_writes_no_report(ready: World) -> None:
    """The refusal is said, nothing is written."""
    (ready.config.paths.data_dir / ".tm-environment").unlink()

    result = make_cli_runner().invoke(cli_app, ["reprise", "--from", str(ready.v0.root)])

    assert result.exit_code == 1, result.output
    assert ".tm-environment" in result.output
    assert _reports(ready.config.paths.data_dir) == []


def test_the_command_has_no_apply_yet(ready: World) -> None:
    """The command only reports: it has no option that writes."""
    result = make_cli_runner().invoke(cli_app, ["reprise", "--from", str(ready.v0.root), "--apply"])

    assert result.exit_code == 2

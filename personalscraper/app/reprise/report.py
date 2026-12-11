"""The reprise's report: the four counts table by table, the lines to read, printed and written.

The words are in the CLI's language. A table whose ends do not sum to the lines read is said, and the
run fails.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from personalscraper.app.reprise.plan import End, Line, Plan, Reason, Table
from personalscraper.app.reprise.source import LeftBehind
from personalscraper.i18n import t, t_code


@dataclass(frozen=True)
class Tally:
    """One table's counts.

    Attributes:
        table: The table.
        read: Lines read.
        carried: Lines that would be carried.
        already_there: Lines v1 already holds.
        left: Lines left, with a reason.
        cannot: Lines that cannot be carried.
    """

    table: Table
    read: int
    carried: int
    already_there: int
    left: int
    cannot: int

    @property
    def adds_up(self) -> bool:
        """Whether the four ends account for every line read.

        Returns:
            Whether they sum to ``read``.
        """
        return self.carried + self.already_there + self.left + self.cannot == self.read


@dataclass(frozen=True)
class Report:
    """The plan, counted.

    Attributes:
        plan: What it counts.
        tallies: One per table.
        applied: Whether the lines were written, or only rehearsed.
    """

    plan: Plan
    tallies: tuple[Tally, ...]
    applied: bool = False

    @property
    def adds_up(self) -> bool:
        """Whether every table adds up.

        Returns:
            Whether none lost or gained a line.
        """
        return all(tally.adds_up for tally in self.tallies)

    @property
    def blocking(self) -> tuple[Line, ...]:
        """The obligations that stop the day: they are debts.

        Those that cannot be carried, and those still owed that v0 holds with other values too, of
        which only one debt is held.

        Returns:
            Their lines.
        """
        return tuple(
            line
            for line in self.plan.lines
            if line.table is Table.OBLIGATIONS and (line.end is End.CANNOT or (line.differs and line.contested))
        )

    @property
    def blocking_obligations(self) -> int:
        """How many obligations stop the day.

        Returns:
            Their count.
        """
        return len(self.blocking)


def build_report(plan: Plan, *, applied: bool = False) -> Report:
    """Count a plan's ends, table by table.

    Args:
        plan: The plan.
        applied: Whether its lines were written.

    Returns:
        The report.
    """
    ends = Counter((line.table, line.end) for line in plan.lines)
    tallies = tuple(
        Tally(
            table=table,
            read=plan.read[table],
            carried=ends[table, End.CARRIED],
            already_there=ends[table, End.ALREADY_THERE],
            left=ends[table, End.LEFT],
            cannot=ends[table, End.CANNOT],
        )
        for table in Table
    )
    return Report(plan=plan, tallies=tallies, applied=applied)


def _listed(title: str, lines: Iterable[Line]) -> list[str]:
    """A section naming its lines one by one, absent when it has none.

    Args:
        title: The section's heading.
        lines: Its lines.

    Returns:
        The section's text lines.
    """
    rows = [
        f"- {t_code('cli_reprise.table', line.table)} — {line.label}"
        + (f" — {t_code('cli_reprise.reason', line.reason)}" if line.reason is not None else "")
        for line in lines
    ]
    return ["", f"## {title}", "", *rows] if rows else []


def render(report: Report) -> str:
    """Write the readable report (Markdown), in the current language.

    Args:
        report: The report.

    Returns:
        The text.
    """
    plan = report.plan
    columns = (
        t("cli_reprise.column.table"),
        t("cli_reprise.column.read"),
        *(t_code("cli_reprise.end", end) for end in End),
    )
    text = [
        f"# {t('cli_reprise.title_applied' if report.applied else 'cli_reprise.title')}",
        "",
        t("cli_reprise.source", path=str(plan.source)),
        "",
        f"| {' | '.join(columns)} |",
        "|" + " --- |" * len(columns),
    ]
    for tally in report.tallies:
        counts = (tally.read, tally.carried, tally.already_there, tally.left, tally.cannot)
        text.append(f"| {t_code('cli_reprise.table', tally.table)} | {' | '.join(map(str, counts))} |")
    for tally in report.tallies:
        if not tally.adds_up:
            text += ["", t("cli_reprise.does_not_add_up", table=t_code("cli_reprise.table", tally.table))]
    if report.blocking_obligations:
        text += ["", t("cli_reprise.blocking", total=report.blocking_obligations)]

    text += _listed(t("cli_reprise.section.blocking"), report.blocking)
    text += _listed(t("cli_reprise.section.cannot"), (line for line in plan.lines if line.end is End.CANNOT))
    text += _listed(t("cli_reprise.section.differs"), (line for line in plan.lines if line.differs))
    text += _listed(
        t("cli_reprise.section.removed_tracker"),
        (line for line in plan.lines if line.reason is Reason.TRACKER_REMOVED),
    )

    reasons = Counter((line.table, line.reason) for line in plan.lines if line.end is End.LEFT and line.reason)
    if reasons:
        text += ["", f"## {t('cli_reprise.section.left')}", ""]
        text += [
            t(
                "cli_reprise.counted",
                what=f"{t_code('cli_reprise.table', table)} — {t_code('cli_reprise.reason', reason)}",
                total=total,
            )
            for (table, reason), total in reasons.items()
        ]

    text += ["", f"## {t('cli_reprise.section.left_behind')}", ""]
    text += [
        t("cli_reprise.counted", what=t_code("cli_reprise.left_behind", item), total=plan.left_behind[item])
        for item in LeftBehind
    ]
    text += [f"- {t('cli_reprise.old_credentials')}"]
    return "\n".join(text) + "\n"


def _document(report: Report, generated_at: str) -> dict[str, Any]:
    """The report as data, every line included.

    Args:
        report: The report.
        generated_at: When, ISO 8601.

    Returns:
        A JSON-ready object.
    """
    return {
        "mode": "apply" if report.applied else "dry-run",
        "generatedAt": generated_at,
        "source": str(report.plan.source),
        "addsUp": report.adds_up,
        "blockingObligations": report.blocking_obligations,
        "tables": [
            {
                "table": tally.table.value,
                "read": tally.read,
                End.CARRIED.value: tally.carried,
                End.ALREADY_THERE.value: tally.already_there,
                End.LEFT.value: tally.left,
                End.CANNOT.value: tally.cannot,
            }
            for tally in report.tallies
        ],
        "leftBehind": {item.value: total for item, total in report.plan.left_behind.items()},
        "lines": [
            {
                "table": line.table.value,
                "label": line.label,
                "end": line.end.value,
                "reason": line.reason.value if line.reason is not None else None,
                "differs": line.differs,
            }
            for line in report.plan.lines
        ],
    }


def write_report(report: Report, data_dir: Path, *, now: datetime) -> tuple[Path, Path]:
    """Write ``reprise-<date>.json`` and its readable ``.md`` in v1's data folder.

    The name carries the time to the second, so a run never overwrites the report of an earlier one.

    Args:
        report: The report.
        data_dir: v1's data folder.
        now: The instant of the run, local time.

    Returns:
        The two files.
    """
    stem = f"reprise-{now:%Y-%m-%dT%H-%M-%S}"
    json_path, md_path = data_dir / f"{stem}.json", data_dir / f"{stem}.md"
    document = _document(report, now.isoformat(timespec="seconds"))
    json_path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render(report), encoding="utf-8")
    return json_path, md_path

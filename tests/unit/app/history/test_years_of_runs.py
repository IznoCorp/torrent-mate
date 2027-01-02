"""The reads of the passes stay quick once the schedulers have run for a year: none goes through every row.

A row holds the end of what its command printed, several kilobytes: reading them all to list fifty of them, or to find
the last pass of one job, took longer each month.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.history.run_reader import RunHistoryIndex, RunHistoryReader
from personalscraper.app.store.store import AppStore

_QUIET = frozenset({"health-check", "seed-sweep"})


@pytest.fixture
def history(tmp_path: Path) -> RunHistoryIndex:
    """A store where two hourly jobs and a daily one ran, one failed and one still runs.

    Args:
        tmp_path: The test's folder.

    Returns:
        Its history.
    """
    path = tmp_path / "app.db"
    store = AppStore(path)
    store.runs.queued()
    store.close()
    rows = [(f"quiet-{hour}", 100 * hour, "success", "health-check") for hour in range(200)]
    rows += [
        ("failed", 5_050, "error", "seed-sweep"),
        ("grab", 7_050, "success", "grab"),
        ("now", 30_000, "running", "grab"),
    ]
    with sqlite3.connect(path) as conn:
        conn.executemany(
            "INSERT INTO pipeline_run (run_uid, trigger, started_at, ended_at, outcome, dry_run, kind, command,"
            " steps_json, output_tail) VALUES (?, 'schedule', ?, ?, ?, 0, 'maintenance', ?, '[]', ?)",
            [(uid, at, None if said == "running" else at + 9, said, job, "x" * 4096) for uid, at, said, job in rows],
        )
    conn.close()
    return RunHistoryIndex(path)


def _page(reader: RunHistoryReader) -> object:
    """The first page of the history."""
    return reader.history_page(kind=None, ascending=False, limit=50, offset=0, quiet_commands=_QUIET)


@pytest.mark.parametrize(
    "read",
    [_page, lambda reader: reader.last_run_of("grab"), lambda reader: reader.running_runs()],
    ids=["the history's first page", "the last pass of a job", "the passes that run"],
)
def test_no_read_goes_through_every_row(history: RunHistoryIndex, read: Callable[[RunHistoryReader], object]) -> None:
    """The plan of each statement scans no table: it reads an index, then the rows it answers."""
    said: list[str] = []
    with history.reader() as reader:
        reader._conn.set_trace_callback(said.append)
        read(reader)
        reader._conn.set_trace_callback(None)
        plan = [row["detail"] for one in said for row in reader._conn.execute(f"EXPLAIN QUERY PLAN {one}")]

    through_rows = [step for step in plan if step.startswith("SCAN pipeline_run") and "COVERING INDEX" not in step]
    # The index of the passes that run holds them alone.
    assert [step for step in through_rows if "idx_pipeline_run_running" not in step] == []


def test_the_page_is_the_same(history: RunHistoryIndex) -> None:
    """The newest quiet pass alone, what failed, what runs, by the hour each ended; the total counts them."""
    with history.reader() as reader:
        newest, total = reader.history_page(kind=None, ascending=False, limit=2, offset=0, quiet_commands=_QUIET)
        oldest, _ = reader.history_page(kind=None, ascending=True, limit=3, offset=1, quiet_commands=_QUIET)
        beyond = reader.history_page(kind="maintenance", ascending=True, limit=3, offset=9, quiet_commands=_QUIET)

    assert ([one.run_uid for one in newest], total) == (["now", "quiet-199"], 4)
    assert [one.run_uid for one in oldest] == ["grab", "quiet-199", "now"]
    assert beyond == ((), 4)

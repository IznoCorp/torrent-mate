"""The stale-run reaper: a ``running`` row whose process is gone is closed ``killed``.

Prod's journal had 8 rows stuck ``running`` for good (every Sunday 04:29:5x, pids dead): the
PM2 cron's second fire SIGKILLed the instance the first fire had started, and a SIGKILLed
process finalizes nothing. This is the rule torrent-mate#1204 gave v1's supervisor — a
``running`` row whose pid is gone is closed ``killed`` at its last sign of life — hosted here by
prod's hourly ``health-check``, since prod runs no supervisor.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.pipeline_history import PipelineRunWriter
from personalscraper.run_reaper import ReapedRun, reap_stale_runs

DDL = """
CREATE TABLE pipeline_run (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_uid      TEXT    UNIQUE NOT NULL,
    trigger      TEXT    NOT NULL,
    dry_run      INTEGER NOT NULL DEFAULT 0,
    started_at   REAL    NOT NULL,
    ended_at     REAL,
    outcome      TEXT,
    steps_json   TEXT,
    error        TEXT,
    pid          INTEGER,
    kind         TEXT    NOT NULL DEFAULT 'pipeline',
    command      TEXT    NULL,
    options_json TEXT    NULL,
    output_tail  TEXT    NULL
)
"""

DEAD_PID = 111
LIVE_PID = 222


@pytest.fixture
def db(tmp_path: Path) -> Path:
    """An empty ``pipeline_run`` store."""
    path = tmp_path / "library.db"
    conn = sqlite3.connect(str(path), isolation_level=None)
    apply_pragmas(conn)
    conn.executescript(DDL)
    conn.close()
    return path


def _add(
    db: Path,
    run_uid: str,
    *,
    pid: int | None,
    outcome: str = "running",
    started_at: float = 1000.0,
    steps: list[dict] | None = None,
    ended_at: float | None = None,
    command: str = "library-index",
) -> None:
    """Insert one row as the writers would have left it."""
    conn = sqlite3.connect(str(db), isolation_level=None)
    conn.execute(
        "INSERT INTO pipeline_run (run_uid, trigger, started_at, ended_at, outcome, steps_json, pid, kind, command) "
        "VALUES (?, 'cron', ?, ?, ?, ?, ?, 'maintenance', ?)",
        (run_uid, started_at, ended_at, outcome, json.dumps(steps or []), pid, command),
    )
    conn.close()


def _row(db: Path, run_uid: str) -> dict:
    """The row, as a dict."""
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM pipeline_run WHERE run_uid = ?", (run_uid,)).fetchone()
    conn.close()
    return dict(row)


def _alive(live: set[int]):
    """A pid probe that knows only ``live``."""
    return lambda pid: pid in live


class TestReapStaleRuns:
    """What the sweep closes, and what it leaves."""

    def test_a_running_row_whose_process_is_gone_is_closed_killed_at_its_start(self, db: Path) -> None:
        """The orphan of the Sunday 04:29:58 SIGKILL: closed ``killed``, ended where it started."""
        _add(db, "orphan", pid=DEAD_PID, started_at=1000.0)

        reaped = reap_stale_runs(db, pid_alive=_alive({LIVE_PID}))

        assert reaped == [ReapedRun(run_uid="orphan", pid=DEAD_PID)]
        row = _row(db, "orphan")
        assert row["outcome"] == "killed"
        assert row["ended_at"] == 1000.0
        assert "reaper" in row["error"]

    def test_the_row_ends_at_the_last_step_that_finished_not_at_now(self, db: Path) -> None:
        """A run found days later must not read as lasting days (#1204's « last sign of life »)."""
        steps = [{"name": "scan", "ended_at": 1500.0}, {"name": "enrich", "ended_at": 1800.0}]
        _add(db, "found-late", pid=DEAD_PID, started_at=1000.0, steps=steps)

        reap_stale_runs(db, pid_alive=_alive(set()))

        assert _row(db, "found-late")["ended_at"] == 1800.0

    def test_a_row_whose_process_is_alive_is_left_running(self, db: Path) -> None:
        """A run in flight is not touched."""
        _add(db, "in-flight", pid=LIVE_PID)

        assert reap_stale_runs(db, pid_alive=_alive({LIVE_PID})) == []
        assert _row(db, "in-flight")["outcome"] == "running"

    def test_a_row_naming_no_pid_is_left_to_its_owner(self, db: Path) -> None:
        """A web-reserved row not yet claimed by a runner names no pid: not ours to close."""
        _add(db, "reserved", pid=None)

        assert reap_stale_runs(db, pid_alive=_alive(set())) == []
        assert _row(db, "reserved")["outcome"] == "running"

    def test_a_finished_row_is_never_rewritten(self, db: Path) -> None:
        """What the process recorded itself stands, dead pid or not."""
        _add(db, "done", pid=DEAD_PID, outcome="success", ended_at=1200.0)

        assert reap_stale_runs(db, pid_alive=_alive(set())) == []
        row = _row(db, "done")
        assert (row["outcome"], row["ended_at"]) == ("success", 1200.0)

    def test_several_orphans_are_all_closed_and_the_live_one_kept(self, db: Path) -> None:
        """The audit's 8 library-index rows, in one sweep."""
        for index in range(3):
            _add(db, f"orphan-{index}", pid=DEAD_PID + index)
        _add(db, "alive", pid=LIVE_PID)

        reaped = reap_stale_runs(db, pid_alive=_alive({LIVE_PID}))

        assert [r.run_uid for r in reaped] == ["orphan-0", "orphan-1", "orphan-2"]
        assert _row(db, "alive")["outcome"] == "running"

    def test_a_second_sweep_has_nothing_left_to_close(self, db: Path) -> None:
        """Idempotent."""
        _add(db, "orphan", pid=DEAD_PID)
        reap_stale_runs(db, pid_alive=_alive(set()))

        assert reap_stale_runs(db, pid_alive=_alive(set())) == []

    def test_a_missing_store_is_not_created_nor_raised_on(self, tmp_path: Path) -> None:
        """No library.db (fresh clone, tests): nothing to do, no empty file left behind."""
        missing = tmp_path / "nope.db"

        assert reap_stale_runs(missing, pid_alive=_alive(set())) == []
        assert not missing.exists()

    def test_a_store_without_the_table_is_fail_soft(self, tmp_path: Path) -> None:
        """An unmigrated store costs this sweep alone."""
        bare = tmp_path / "bare.db"
        sqlite3.connect(str(bare)).close()

        assert reap_stale_runs(bare, pid_alive=_alive(set())) == []

    def test_the_default_probe_sees_this_very_process_as_alive(self, db: Path) -> None:
        """``os.kill(pid, 0)`` on the test process: alive, so its row stays."""
        import os

        _add(db, "mine", pid=os.getpid())

        assert reap_stale_runs(db) == []
        assert _row(db, "mine")["outcome"] == "running"


class TestWriterPrimitives:
    """The two writer methods the sweep stands on (names as #1204's, so the backport merges)."""

    def test_running_runs_lists_run_uid_and_pid_oldest_first(self, db: Path) -> None:
        """Only ``running`` rows, oldest first."""
        _add(db, "late", pid=2, started_at=2000.0)
        _add(db, "early", pid=1, started_at=1000.0)
        _add(db, "done", pid=3, outcome="success")

        assert PipelineRunWriter(db).running_runs() == [("early", 1), ("late", 2)]

    def test_close_abandoned_only_closes_a_row_still_running(self, db: Path) -> None:
        """A row the process finalized itself is not overwritten."""
        _add(db, "done", pid=1, outcome="success", ended_at=1200.0)

        assert PipelineRunWriter(db).close_abandoned("done", "killed") is False
        assert _row(db, "done")["outcome"] == "success"

    def test_close_abandoned_now_stamps_the_time_it_was_closed(self, db: Path) -> None:
        """Without ``at_last_sign`` the end is now."""
        _add(db, "orphan", pid=1, started_at=1000.0)

        assert PipelineRunWriter(db).close_abandoned("orphan", "killed") is True
        assert _row(db, "orphan")["ended_at"] > 1_000_000.0

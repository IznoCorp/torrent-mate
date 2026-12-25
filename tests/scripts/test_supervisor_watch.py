"""Tests for `scripts/supervisor_watch.py`: what a deploy waits for around the supervisor's restart.

Before the restart, until the supervisor runs no work; after it, until a NEW process of the PM2
app holds the lease in `app.db`. Each test writes a real `app.db` in `tmp_path` and injects what
PM2 would answer and the clock: nothing reaches the machine's PM2.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from personalscraper.app.store.store import AppStore

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "supervisor_watch.py"
NOW = 1_000_000.0


def _load() -> ModuleType:
    """Import the script as a module.

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("supervisor_watch", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Clock:
    """A clock that moves only when something sleeps."""

    def __init__(self) -> None:
        """Start at `NOW`."""
        self.now = NOW

    def time(self) -> float:
        """The present moment.

        Returns:
            The epoch.
        """
        return self.now

    def sleep(self, seconds: float) -> None:
        """Move the clock.

        Args:
            seconds: How far.
        """
        self.now += seconds


@pytest.fixture
def app_db(tmp_path: Path) -> Path:
    """A migrated, empty `app.db`.

    Args:
        tmp_path: The test's directory.

    Returns:
        Its path.
    """
    path = tmp_path / "app.db"
    store = AppStore(path)
    with store.immediate():
        pass
    store.close()
    return path


def _lease(app_db: Path, pid: int, *, expires_at: float = NOW + 3600) -> None:
    """Give the lease to a process.

    Args:
        app_db: The store.
        pid: The holder.
        expires_at: When it lapses.
    """
    with sqlite3.connect(app_db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO run_lease (id, holder_pid, holder_host, taken_at, renewed_at, expires_at)"
            " VALUES (1, ?, 'host', ?, ?, ?)",
            (pid, NOW, NOW, expires_at),
        )


def _running_work(app_db: Path) -> None:
    """Put one work being run in the queue.

    Args:
        app_db: The store.
    """
    with sqlite3.connect(app_db) as conn:
        columns = conn.execute("PRAGMA table_info(run_request)").fetchall()
        # Every column the schema demands, whatever it grows: the state alone decides here.
        values: dict[str, object] = {
            name: 0 if "INT" in kind or "REAL" in kind else "x"
            for _, name, kind, notnull, default, _ in columns
            if notnull and default is None
        }
        values.update(uid="work-1", state="running")
        conn.execute("PRAGMA ignore_check_constraints = ON")
        names = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        conn.execute(f"INSERT INTO run_request ({names}) VALUES ({marks})", tuple(values.values()))  # noqa: S608


def test_no_store_yet_is_idle(tmp_path: Path) -> None:
    """A first deploy has no `app.db`: there is nothing to wait for."""
    clock = Clock()
    assert _load().wait_idle(tmp_path / "app.db", 60, clock=clock.time, sleep=clock.sleep) is True
    assert clock.now == NOW


def test_a_running_work_is_waited_for(app_db: Path) -> None:
    """The restart waits while a work runs, and says it is idle once the work has ended."""
    _lease(app_db, 42)
    _running_work(app_db)
    clock = Clock()

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if clock.now >= NOW + 5:
            with sqlite3.connect(app_db) as conn:
                conn.execute("UPDATE run_request SET state = 'settled'")

    assert _load().wait_idle(app_db, 60, clock=clock.time, sleep=sleep) is True
    assert NOW + 5 <= clock.now < NOW + 60


def test_a_work_that_outlasts_the_wait_is_said(app_db: Path) -> None:
    """The wait is bounded: past it the answer is « still busy »."""
    _lease(app_db, 42)
    _running_work(app_db)
    clock = Clock()
    assert _load().wait_idle(app_db, 30, clock=clock.time, sleep=clock.sleep) is False
    assert clock.now >= NOW + 30


def test_a_supervisor_that_is_not_there_is_not_waited_for(app_db: Path) -> None:
    """No live lease: no supervisor will ever settle the row, so nothing is waited for."""
    _lease(app_db, 42, expires_at=NOW - 1)
    _running_work(app_db)
    clock = Clock()
    assert _load().wait_idle(app_db, 60, clock=clock.time, sleep=clock.sleep) is True
    assert clock.now == NOW


def _pids(*answers: int | None) -> Callable[[], int | None]:
    """What PM2 answers, call after call, the last one for ever.

    Args:
        *answers: The app's pid at each call.

    Returns:
        The reader.
    """
    left = list(answers)
    return lambda: left.pop(0) if len(left) > 1 else left[0]


def test_a_new_process_holding_the_lease_is_back(app_db: Path) -> None:
    """PM2 runs a new process and the lease is its: the supervisor came back."""
    _lease(app_db, 43)
    clock = Clock()
    assert _load().wait_back(app_db, _pids(None, 43), 42, 30, clock=clock.time, sleep=clock.sleep) is True


@pytest.mark.parametrize(
    ("pid", "holder"),
    [
        (None, 43),  # PM2 runs nothing (a refused library leaves the app stopped)
        (42, 42),  # the former process, never restarted
        (43, 42),  # a new process that has not taken the lease
        (43, None),  # a new process and no lease at all
    ],
)
def test_a_supervisor_that_does_not_come_back_is_said(app_db: Path, pid: int | None, holder: int | None) -> None:
    """Anything short of a new process holding a live lease is « did not come back »."""
    if holder is not None:
        _lease(app_db, holder)
    clock = Clock()
    assert _load().wait_back(app_db, _pids(pid), 42, 10, clock=clock.time, sleep=clock.sleep) is False
    assert clock.now >= NOW + 10


def test_pm2s_pid_of_an_app_is_read_only_while_it_runs() -> None:
    """The pid counts when PM2 says the app is online; a stopped or unknown app has none."""
    watch = _load()
    listing = (
        '[{"name": "a", "pid": 7, "pm2_env": {"status": "online"}},'
        ' {"name": "b", "pid": 8, "pm2_env": {"status": "stopped"}}]'
    )
    assert watch.pid_in(listing, "a") == 7
    assert watch.pid_in(listing, "b") is None
    assert watch.pid_in(listing, "c") is None
    assert watch.pid_in("not json", "a") is None


@pytest.mark.parametrize(
    ("status", "folder", "said"),
    [
        ("online", "clone", "running"),
        ("launching", "clone", "running"),
        ("waiting restart", "clone", "running"),  # between two of PM2's own restarts
        ("stopped", "clone", "stopped"),
        ("errored", "clone", "errored"),
        ("online", "other", "running from"),
    ],
)
def test_pm2_keeps_an_app_running_from_a_clone_or_not(tmp_path: Path, status: str, folder: str, said: str) -> None:
    """Only an app PM2 keeps running, from this clone, is a deploy's to restart."""
    for name in ("clone", "other"):
        (tmp_path / name).mkdir()
    listing = json.dumps([{"name": "a", "pm2_env": {"status": status, "pm_cwd": str(tmp_path / folder)}}])
    assert _load().standing(listing, "a", tmp_path / "clone").startswith(said)


def test_an_app_pm2_does_not_hold_and_a_listing_that_is_none(tmp_path: Path) -> None:
    """Absent is said; what cannot be read is not taken for absent."""
    watch = _load()
    assert watch.standing("[]", "a", tmp_path) == "not held"
    assert watch.standing("[PM2][ERROR] connect EPERM", "a", tmp_path) is None
    assert watch.standing("", "a", tmp_path) is None


_ECOSYSTEM = json.dumps(
    {
        "apps": [
            {"name": "web", "env": {"PERSONALSCRAPER_ENV": "staging"}},
            {"name": "watch", "args": "supervise", "env": {"PERSONALSCRAPER_ENV": "staging"}},
            {"name": "other", "args": "supervise", "env": {"PERSONALSCRAPER_ENV": "prod"}},
        ]
    }
)


def test_the_declared_apps_name_the_supervisor_first_and_may_leave_it_out() -> None:
    """The hold excuses the supervisor alone: the other apps of the environment stay declared."""
    watch = _load()
    assert watch.declared_apps(_ECOSYSTEM, "staging") == ["watch", "web"]
    assert watch.declared_apps(_ECOSYSTEM, "staging", without_supervisor=True) == ["web"]


def test_the_data_dir_is_the_overlays_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`data-dir` prints the ``paths.data_dir`` the overlay's loader resolves, nothing more."""
    from tests.scripts.test_deploy_scripts import Deploy

    layout = Deploy(tmp_path, branch="staging", environment="staging", supervisor="personalscraper-preprod-watch")
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(layout.home / ".torrentmate" / "config-staging"))
    assert _load().main(["data-dir"]) == 0
    # The loader logs on stdout: the path is the last line.
    assert capsys.readouterr().out.strip().splitlines()[-1] == str(layout.data)

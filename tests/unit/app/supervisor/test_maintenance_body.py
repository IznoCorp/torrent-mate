"""The worker's maintenance body (K8 P9, T-2): the action's command as a child of the worker.

The worker holds ``pipeline.lock`` for the child's life on a ``maintenance`` request, none on a dry or
read-only ``job``; the row is written under the request's uid; a killed request kills its child. The
child is a small Python script standing for the command, save for ``library-clean --apply``, run for
real over a configuration of ``tmp_path``.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.maintenance import execution
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold, worker
from personalscraper.app.supervisor.model import MaintenanceJob, RequestState, RunKind, RunRequest, RunTrigger
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.conf.loader import load_config
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import RunHistoryUnavailable
from personalscraper.lock import is_lock_held
from personalscraper.pipeline_history import PipelineRunWriter
from personalscraper.run_reaper import pid_alive
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_EXAMPLE_CONFIG = Path(__file__).resolve().parents[4] / "config.example"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def config(test_config: Config) -> Config:
    """The synthetic configuration, its library store migrated.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The configuration.
    """
    _migrate(test_config)
    return test_config


@pytest.fixture
def sigterms() -> Iterator[list[int]]:
    """Catch SIGTERM for the test, so a signal nothing handles never ends the test process.

    Yields:
        The signals that reached this handler.
    """
    received: list[int] = []
    previous = signal.signal(signal.SIGTERM, lambda signum, _frame: received.append(signum))
    try:
        yield received
    finally:
        signal.signal(signal.SIGTERM, previous)


def _migrate(config: Config) -> None:
    """Create the ``app.db``, where ``pipeline_run`` lives, and the data directory.

    Args:
        config: The configuration.
    """
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(config.app_db_path)


def _lock(config: Config) -> Path:
    """The configuration's ``pipeline.lock``.

    Args:
        config: The configuration.

    Returns:
        Its path.
    """
    return config.paths.data_dir / "pipeline.lock"


def _running(store: AppStore, action: str, *, dry_run: bool, kind: RunKind = RunKind.MAINTENANCE) -> RunRequest:
    """Store a maintenance ask and admit it, as the supervisor would.

    Args:
        store: The store.
        action: The action's id.
        dry_run: The mode.
        kind: ``maintenance`` or ``job``.

    Returns:
        The running request.
    """
    request = RunRequest.ask(kind, RunTrigger.WEB, MaintenanceJob(action, dry_run), AccountId("account-a"), 100.0)
    store.runs.insert(request)
    request.admit(os.getpid(), 100.0)
    store.runs.save(request)
    return request


def _run(store: AppStore, config: Config, request: RunRequest) -> int:
    """Run *request* with the worker's own bodies.

    Args:
        store: The store.
        config: The configuration.
        request: The running request.

    Returns:
        The worker's exit code.
    """
    return worker.run_request(
        request.uid,
        config=config,
        settings=None,  # type: ignore[arg-type] — a maintenance body reads no setting
        store=store,
    )


def _script(monkeypatch: pytest.MonkeyPatch, code: str) -> list[tuple[str, str, bool]]:
    """Put a Python script in the place of the action's command.

    Args:
        monkeypatch: The test's patcher.
        code: The script.

    Returns:
        What the argv builder was asked: action id, options and mode.
    """
    asked: list[tuple[str, str, bool]] = []

    def build(action: Any, options_json: str, dry_run: bool) -> list[str]:
        asked.append((action.id, options_json, dry_run))
        return [sys.executable, "-c", textwrap.dedent(code)]

    monkeypatch.setattr(execution, "_build_argv", build)
    return asked


def _row(config: Config, uid: str) -> dict[str, Any]:
    """The ``pipeline_run`` row of *uid*.

    Args:
        config: The configuration.
        uid: The run's uid.

    Returns:
        The row.
    """
    conn = sqlite3.connect(str(config.app_db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchone()
    finally:
        conn.close()
    assert row is not None
    return dict(row)


class TestTheLock:
    """The worker holds ``pipeline.lock`` for the child's life, and releases it on each exit."""

    @pytest.mark.parametrize(("child_exit", "code", "outcome"), [(0, 0, "success"), (2, 1, "error"), (3, 1, "error")])
    def test_the_lock_is_held_for_the_childs_life(
        self,
        store: AppStore,
        config: Config,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        child_exit: int,
        code: int,
        outcome: str,
    ) -> None:
        """The child reads its parent's pid in the lock; a child's exit 3 is never read as a lost lock."""
        seen = tmp_path / "seen"
        _script(
            monkeypatch,
            f"""
            import pathlib, sys
            pathlib.Path({str(seen)!r}).write_text(pathlib.Path({str(_lock(config))!r}).read_text())
            print("the command's output")
            sys.exit({child_exit})
            """,
        )
        request = _running(store, "library-gc", dry_run=False)

        assert _run(store, config, request) == code

        assert seen.read_text() == str(os.getpid())
        assert not _lock(config).exists()
        row = _row(config, request.uid)
        assert (row["outcome"], row["kind"], row["command"]) == (outcome, "maintenance", "library-gc")
        assert (row["trigger"], row["dry_run"], row["options_json"]) == ("web", 0, "{}")
        assert "the command's output" in row["output_tail"]

    def test_the_child_is_told_its_uid_and_who_holds_the_lock(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its counts go on the request's row, and its own lock claim is its parent's."""
        _script(
            monkeypatch,
            """
            import os
            print(os.environ["PERSONALSCRAPER_RUN_UID"])
            print(os.environ.get("PERSONALSCRAPER_PIPELINE_LOCK_PARENT", "none"), os.getppid())
            """,
        )
        request = _running(store, "library-gc", dry_run=False)

        _run(store, config, request)

        assert _row(config, request.uid)["output_tail"].splitlines() == [request.uid, f"{os.getpid()} {os.getpid()}"]

    def test_a_held_lock_runs_nothing(self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
        """A foreign holder: exit 3, no child, no row."""
        asked = _script(monkeypatch, "pass")
        _lock(config).write_text(str(os.getppid()))
        request = _running(store, "library-gc", dry_run=False)

        assert _run(store, config, request) == worker.LOST_LOCK_EXIT

        assert asked == []
        assert _lock(config).read_text() == str(os.getppid())

    def test_a_command_that_dies_holding_the_lock_never_costs_another_holder_its_own(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The command took the lock over and died: it reads free, is claimed, and the worker leaves it."""
        lock = _lock(config)
        monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(tmp_path / "no.env"))
        _script(
            monkeypatch,
            f"""
            import os, pathlib, signal
            from personalscraper.lock import acquire_pipeline_lock
            lock = pathlib.Path({str(lock)!r})
            assert acquire_pipeline_lock(lock, lock.parent / "locks" / "scrape")
            os.kill(os.getpid(), signal.SIGKILL)
            """,
        )
        finalize = PipelineRunWriter.finalize
        free: list[bool] = []

        def claimed_first(self: PipelineRunWriter, *args: Any, **kwargs: Any) -> None:
            """Another process claims after the command died and before the worker releases."""
            free.append(not is_lock_held(lock))
            lock.write_text(str(os.getppid()))
            finalize(self, *args, **kwargs)

        monkeypatch.setattr(PipelineRunWriter, "finalize", claimed_first)
        request = _running(store, "library-gc", dry_run=False)

        assert _run(store, config, request) == 1

        assert free == [True], "the dead command's lock did not read as free"
        assert lock.exists() and lock.read_text() == str(os.getppid()), "the worker removed another holder's lock"


class TestTheChildsPid:
    """The worker records its child's pid on the request at spawn, before the child writes anything."""

    def test_the_request_carries_its_childs_pid_before_the_childs_first_line(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The child waits on a gate opened right after the pid is recorded, and reads it back from ``app.db``."""
        gate = tmp_path / "gate"
        db_path = tmp_path / "app.db"
        record_child = store.runs.record_child

        def recorded(uid: str, pid: int) -> bool:
            done = record_child(uid, pid)
            gate.write_text("open")
            return done

        monkeypatch.setattr(store.runs, "record_child", recorded)
        _script(
            monkeypatch,
            f"""
            import os, pathlib, sqlite3, sys, time
            deadline = time.monotonic() + 10
            while not pathlib.Path({str(gate)!r}).exists():
                if time.monotonic() > deadline:
                    sys.exit(1)  # the pid was never recorded: fail, never hang
                time.sleep(0.01)
            conn = sqlite3.connect({str(db_path)!r})
            (child_pid,) = conn.execute("SELECT child_pid FROM run_request WHERE state = 'running'").fetchone()
            print(child_pid, os.getpid())
            """,
        )
        request = _running(store, "library-gc", dry_run=False)

        assert _run(store, config, request) == 0

        seen, own = _row(config, request.uid)["output_tail"].split()
        assert seen == own
        stored = store.runs.get(request.uid)
        assert stored is not None
        assert stored.child_pid == int(own)

    def test_the_pid_is_recorded_when_the_child_spawns(self) -> None:
        """The hook of the engine tells ``on_child`` the child's pid and raises nothing when no stop is pending."""
        told: list[int] = []
        switch = execution._KillSwitch({}, told.append)

        switch.spawned(SimpleNamespace(pid=4321))  # type: ignore[arg-type] — the hook reads only the pid

        assert told == [4321]

    def test_the_pid_is_recorded_before_a_stop_asked_before_the_spawn_is_raised(self) -> None:
        """A child stopped as it starts is still a spawned child: its pid is known before the stop is raised."""
        told: list[int] = []
        switch = execution._KillSwitch({}, told.append)
        switch._on_sigterm(signal.SIGTERM, None)  # no child yet: the stop is kept for the spawn

        with pytest.raises(execution.ActionKilled):
            switch.spawned(SimpleNamespace(pid=4321))  # type: ignore[arg-type] — the hook reads only the pid

        assert told == [4321]

    def test_a_job_runs_its_command_without_recording_a_child(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only a maintenance write is held by its child: a dry run's job leaves the request's child empty."""
        _script(monkeypatch, "pass")
        request = _running(store, "library-gc", dry_run=True, kind=RunKind.JOB)

        assert _run(store, config, request) == 0

        stored = store.runs.get(request.uid)
        assert stored is not None
        assert stored.child_pid is None


class TestADryRunOrReadOnlyJob:
    """A ``job`` request takes no lock."""

    def test_a_dry_run_runs_without_the_lock_beside_a_holder(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It runs while another holds ``pipeline.lock``, which it leaves alone."""
        asked = _script(
            monkeypatch,
            'import os; print(os.environ.get("PERSONALSCRAPER_PIPELINE_LOCK_PARENT", "none"))',
        )
        _lock(config).write_text(str(os.getppid()))
        request = _running(store, "library-clean", dry_run=True, kind=RunKind.JOB)

        assert _run(store, config, request) == 0

        assert asked == [("library-clean", "{}", True)]
        assert _lock(config).read_text() == str(os.getppid())
        row = _row(config, request.uid)
        assert (row["outcome"], row["dry_run"], row["output_tail"]) == ("success", 1, "none\n")

    def test_a_dry_runs_output_is_kept_whole(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The list the operator reads before a real deletion keeps its first line, past 64 KiB."""
        _script(monkeypatch, 'for number in range(2000): print(f"would remove {number:04d} " + "x" * 80)')
        request = _running(store, "library-clean", dry_run=True, kind=RunKind.JOB)

        assert _run(store, config, request) == 0

        kept = _row(config, request.uid)["output_tail"].splitlines()
        assert (len(kept), kept[0]) == (2000, "would remove 0000 " + "x" * 80)

    @pytest.mark.parametrize(
        ("action", "dry_run"),
        [
            ("library-clean", False),  # a live write with no lock
            ("library-verify", True),  # a dry run the command has no flag for
            ("library-search", False),  # an option no request carries
            ("no-such-action", True),
        ],
    )
    def test_what_must_not_run_is_refused_on_its_row(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, action: str, dry_run: bool
    ) -> None:
        """No child starts; the row says it failed."""
        asked = _script(monkeypatch, "pass")
        request = _running(store, action, dry_run=dry_run, kind=RunKind.JOB)

        assert _run(store, config, request) == 1

        assert asked == []
        row = _row(config, request.uid)
        assert row["outcome"] == "error" and row["error"]

    def test_an_unreadable_history_refuses_a_destructive_run_on_its_row(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The dry-run-first guard cannot read the history: no child starts, the row is closed ``error``."""
        asked = _script(monkeypatch, "pass")

        def unreadable(*_args: object, **_kwargs: object) -> bool:
            raise RunHistoryUnavailable("database is locked")

        monkeypatch.setattr(execution, "dry_run_succeeded", unreadable)
        request = _running(store, "library-clean", dry_run=False)

        assert _run(store, config, request) == 1

        assert asked == []
        row = _row(config, request.uid)
        assert (row["outcome"], row["error"]) == ("error", "the runs' history cannot be read")


class TestKill:
    """A killed request kills its child."""

    def _victim(self, monkeypatch: pytest.MonkeyPatch, pid_file: Path, *, ignores: bool) -> None:
        """A command that SIGTERMs its worker once up, then sleeps.

        Args:
            monkeypatch: The test's patcher.
            pid_file: Where it writes its pid.
            ignores: Whether it ignores SIGTERM itself.
        """
        _script(
            monkeypatch,
            f"""
            import os, pathlib, signal, time
            if {ignores}:
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
            pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))
            print("started", flush=True)
            time.sleep(0.5)  # let the worker read the line before it is stopped
            os.kill(os.getppid(), signal.SIGTERM)
            time.sleep(60)
            """,
        )

    @pytest.mark.parametrize("ignores", [False, True])
    def test_the_child_dies_and_the_lock_is_released(
        self,
        store: AppStore,
        config: Config,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        sigterms: list[int],
        ignores: bool,
    ) -> None:
        """The child is gone before the lock is released, even one that ignores SIGTERM."""
        monkeypatch.setattr(execution, "KILL_GRACE_S", 0.5)
        pid_file = tmp_path / "child.pid"
        self._victim(monkeypatch, pid_file, ignores=ignores)
        request = _running(store, "library-gc", dry_run=False)

        with pytest.raises(worker.WorkerTerminated):
            _run(store, config, request)

        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
        assert not _lock(config).exists()
        row = _row(config, request.uid)
        assert (row["outcome"], row["output_tail"]) == ("killed", "started\n")
        assert sigterms == [], "the body did not handle the signal itself"

    def test_a_kill_landing_before_the_child_exists_stops_it_as_it_starts(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, sigterms: list[int]
    ) -> None:
        """No child is orphaned by a signal that came between the row and the spawn."""
        _script(monkeypatch, "import time; time.sleep(60)")
        update_pid = PipelineRunWriter.update_pid

        def signalled(self: PipelineRunWriter, run_uid: str, pid: int) -> None:
            os.kill(os.getpid(), signal.SIGTERM)
            update_pid(self, run_uid, pid)

        monkeypatch.setattr(PipelineRunWriter, "update_pid", signalled)
        stopped: list[Any] = []
        stop_child = execution._stop_child

        def stop(proc: Any) -> None:
            stop_child(proc)
            stopped.append(proc.returncode)

        monkeypatch.setattr(execution, "_stop_child", stop)
        request = _running(store, "library-gc", dry_run=False)

        with pytest.raises(worker.WorkerTerminated):
            _run(store, config, request)

        assert stopped == [-signal.SIGTERM]
        assert _row(config, request.uid)["outcome"] == "killed"
        assert not _lock(config).exists()


def _real_config(root: Path) -> Path:
    """A configuration directory whose every path is under *root*, with no web stream.

    Args:
        root: The directory to write under.

    Returns:
        The configuration directory.
    """
    config_dir = root / "config"
    shutil.copytree(_EXAMPLE_CONFIG, config_dir)
    (root / "disk").mkdir()
    paths = {
        "torrent_complete_dir": str(root / "complete"),
        "staging_dir": str(root / "staging"),
        "data_dir": str(root / "data"),
    }
    categories = ["movies", "tv_shows", "anime", "audiobooks"]
    disks = [{"id": "drive_a", "path": str(root / "disk"), "categories": categories}]
    (config_dir / "paths.json5").write_text(json.dumps({"paths": paths}))
    (config_dir / "disks.json5").write_text(json.dumps({"disks": disks}))
    (config_dir / "web.json5").write_text(json.dumps({"web": {"enabled": False}}))
    return config_dir


def test_library_clean_apply_does_not_refuse_under_the_workers_lock(
    store: AppStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The command that takes the lock itself runs under its parent's, and leaves it to it."""
    root = tmp_path / "real"
    root.mkdir()
    config_dir = _real_config(root)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    # The child loads no secret: a named env file that does not exist loads nothing.
    monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(root / "no.env"))
    config = load_config(config_dir)
    _migrate(config)
    held_after_child: list[str] = []
    release = worker.release_lock

    def released(lock_file: Path) -> None:
        held_after_child.append(lock_file.read_text() if lock_file.exists() else "gone")
        release(lock_file)

    monkeypatch.setattr(worker, "release_lock", released)
    # A destructive real run starts only after its successful dry run.
    history = PipelineRunWriter(config.app_db_path)
    history.insert(
        "d" * 32,
        trigger="web",
        dry_run=True,
        pid=os.getpid(),
        kind="maintenance",
        command="library-clean",
        options_json="{}",
    )
    history.finalize("d" * 32, "success")
    request = _running(store, "library-clean", dry_run=False)

    code = _run(store, config, request)

    row = _row(config, request.uid)
    assert (code, row["outcome"]) == (0, "success"), row["output_tail"]
    assert held_after_child == [str(os.getpid())], "the child released its parent's lock"


#: A command of the real CLI entry that takes no lock itself: it appends to a file until told to stop.
_WRITING_COMMAND = """
import os, pathlib, runpy, sys, time
import personalscraper.cli
from personalscraper.cli_app import app

root = pathlib.Path(sys.argv[1])

@app.command("harmless-writer")
def writer() -> None:
    (root / "command.pid").write_text(str(os.getpid()))
    deadline = time.monotonic() + 60
    while not (root / "stop").exists() and time.monotonic() < deadline:
        with (root / "written").open("a") as out:
            out.write("x")
        time.sleep(0.02)

sys.argv = ["personalscraper", "harmless-writer"]
runpy.run_module("personalscraper", run_name="__main__", alter_sys=True)
"""

#: The real worker over one admitted request, the writing command put in the place of its action's.
_REAL_WORKER = """
import pathlib, sys, time
from personalscraper.app.maintenance import execution
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold, worker
from personalscraper.conf.loader import load_config

root, uid, command = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
execution._build_argv = lambda *_: [sys.executable, "-c", command, str(root)]
while not (root / "admitted").exists():
    time.sleep(0.02)
worker.run_request(uid, config=load_config(root / "config"), settings=None, store=AppStore(root / "app.db"))
"""


def _wait_until(done: Any, what: str) -> None:
    """Wait up to 60 seconds for another process to reach a state.

    Args:
        done: Whether it has.
        what: What is waited for, said when it never comes.
    """
    deadline = time.monotonic() + 60
    while not done():
        assert time.monotonic() < deadline, f"{what} never came"
        time.sleep(0.02)


def _gone(pid: int) -> bool:
    """Whether no process has *pid* any more.

    Args:
        pid: The process id.

    Returns:
        ``True`` once it is gone.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_a_killed_workers_command_stays_the_writer_until_it_ends(
    store: AppStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """SIGKILL of the worker, one supervisor pass: its request still names the writer while the command writes.

    The command takes nothing (DESIGN § 2.4): the request stays ``running`` while its recorded child lives, which
    keeps the lane full and the writer read (``hold.writer``) alive, where the file used to be taken over.
    """
    config_dir = _real_config(tmp_path)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(tmp_path / "no.env"))
    config = load_config(config_dir)
    _migrate(config)
    request = RunRequest.ask(
        RunKind.MAINTENANCE, RunTrigger.WEB, MaintenanceJob("library-gc", False), AccountId("account-a"), time.time()
    )
    store.runs.insert(request)
    admin = Actor.system(
        InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
    )
    supervisor = Supervisor(
        store=store,
        runs=RunService(store=store, data_dir=config.paths.data_dir),
        system_actor=lambda: admin,
        event_bus=EventBus(),
        config=config,
        launcher=FakeWorkerLauncher(),
        pid=os.getpid(),
        host="host-a",
    )
    pid_file, written = tmp_path / "command.pid", tmp_path / "written"
    holder = subprocess.Popen([sys.executable, "-c", _REAL_WORKER, str(tmp_path), request.uid, _WRITING_COMMAND])
    try:
        request.admit(holder.pid, time.time())
        store.runs.save(request)
        (tmp_path / "admitted").touch()
        _wait_until(written.exists, "the command's first write")

        holder.kill()
        holder.wait()
        supervisor.tick_admission()

        size = written.stat().st_size
        _wait_until(lambda: written.stat().st_size > size, "the orphaned command's next write")
        current = hold.writer(store, time.time(), pid_alive=pid_alive, this_host=socket.gethostname())
        assert current is not None and current.alive, "no writer read while the command still wrote"
        assert (current.kind, current.uid) == ("request", request.uid)
        stored = store.runs.get(request.uid)
        assert stored is not None and stored.state is RequestState.RUNNING
        assert stored.child_pid == int(pid_file.read_text())
    finally:
        holder.kill()
        (tmp_path / "stop").touch()
        if pid_file.exists():
            _wait_until(lambda: _gone(int(pid_file.read_text())), "the command's end")


def test_the_options_a_request_carries_reach_the_command_and_its_row(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hand command's options build the child's argv and are the row's canonical options."""
    asked = _script(monkeypatch, "pass")
    request = RunRequest.ask(
        RunKind.MAINTENANCE,
        RunTrigger.CLI,
        MaintenanceJob("library-gc", False, (("older_than", 7),)),
        AccountId("account-a"),
        100.0,
    )
    store.runs.insert(request)
    request.admit(os.getpid(), 100.0)
    store.runs.save(request)

    assert _run(store, config, request) == 0

    assert asked == [("library-gc", '{"older_than":7}', False)]
    assert json.loads(_row(config, request.uid)["options_json"]) == {"older_than": 7}


class TestTheAdmission:
    """A live write needs its admission: the pipeline lane's, the lane whose one request writes at a time."""

    def test_a_live_write_asked_in_the_jobs_lane_is_refused_on_its_row(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The jobs lane admits many at once and excludes nothing: its body never writes for real."""
        asked = _script(monkeypatch, "pass")
        request = _running(store, "library-gc", dry_run=False, kind=RunKind.JOB)

        assert _run(store, config, request) == worker.FAILED_EXIT

        assert asked == []
        row = _row(config, request.uid)
        assert (row["outcome"], row["error"]) == ("error", "a live write needs its admission")

    def test_a_live_write_admitted_in_the_pipeline_lane_runs(
        self, store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Admitted as a maintenance request: the command runs."""
        asked = _script(monkeypatch, "pass")
        request = _running(store, "library-gc", dry_run=False)

        assert _run(store, config, request) == 0

        assert asked == [("library-gc", "{}", False)]

"""The hand commands' guard (``cli_helpers.write_hold``): the four cases of DESIGN § 2.5, on a ``tmp_path`` ``app.db``.

Nothing is mocked but the process table the lease is judged against (a dead pid is a process that
ended, a live one is this process or its parent) and, for one case, what the kernel says of a lock file.
"""

from __future__ import annotations

import errno
import io
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typer
from rich.console import Console

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import (
    COMMAND_HOLDER,
    LEASE_TTL_S,
    SUPERVISOR_HOLDER,
    MaintenanceJob,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    TunnelAction,
    TunnelJob,
)
from personalscraper.cli_helpers import write_hold as write_hold_module
from personalscraper.cli_helpers.write_hold import write_hold
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.lock import PARENT_LOCK_ENV, library_folder_lock
from personalscraper.run_reaper import pid_alive

HOST = "this-host"
ASKER = AccountId("account-a")


@pytest.fixture(autouse=True)
def _this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Name the machine, so a lease written by hand is this host's.

    Args:
        monkeypatch: Pytest's patcher.
    """
    monkeypatch.setattr("socket.gethostname", lambda: HOST)
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)


@pytest.fixture
def config(tmp_path: Path) -> Any:
    """A configuration naming only the data folder, which is all the guard reads.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The configuration.
    """
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))


@pytest.fixture
def store(config: Any) -> Iterator[AppStore]:
    """The ``app.db`` of the configuration, to seed and to read.

    Args:
        config: The configuration.

    Yields:
        The store.
    """
    app_store = AppStore(store_path(config.paths.data_dir, StoreName.APP))
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def console() -> Console:
    """A console that records what is printed, without colour.

    Returns:
        The console.
    """
    return Console(file=io.StringIO(), width=200, no_color=True, highlight=False)


def _said(console: Console) -> str:
    """What the console printed.

    Args:
        console: The recording console.

    Returns:
        The text.
    """
    assert isinstance(console.file, io.StringIO)
    return console.file.getvalue()


def _dead_pid() -> int:
    """The pid of a process that has ended.

    Returns:
        A pid that names no process of this machine.
    """
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _lease(store: AppStore, *, pid: int, kind: str, command: str | None = None, age_s: float = 0.0) -> None:
    """Put a lease in the store as its holder wrote it, *age_s* seconds ago.

    Args:
        store: The store.
        pid: The holder's process id.
        kind: ``supervisor`` or ``command``.
        command: The command's name, for a command's lease.
        age_s: How long ago it was claimed and last renewed.
    """
    claimed = store.lease.claim(
        pid, HOST, time.time() - age_s, LEASE_TTL_S, pid_alive, holder_kind=kind, holder_command=command
    )
    assert claimed is not None


def _enter(config: Any, console: Console, **kwargs: Any) -> list[str]:
    """Enter the guard and say whether its block ran.

    Args:
        config: The configuration.
        console: Where it prints.
        **kwargs: The guard's own options.

    Returns:
        ``["ran"]`` when the block ran, empty when the guard ended the command first.
    """
    ran: list[str] = []
    with write_hold(config, kwargs.pop("command", "ingest"), console=console, **kwargs):
        ran.append("ran")
    return ran


@contextmanager
def _under_a_worker(store: AppStore, monkeypatch: pytest.MonkeyPatch, *, parent: int) -> Iterator[RunRequest]:
    """Admit a request whose worker is *parent*, and name it in the environment as a worker does.

    Args:
        store: The store.
        monkeypatch: Pytest's patcher.
        parent: The worker's process id, which is this process's parent.

    Yields:
        The running request.
    """
    request = RunRequest.ask(
        RunKind.MAINTENANCE,
        RunTrigger.WEB,
        MaintenanceJob(action="library-gc", dry_run=False),
        ASKER,
        time.time() - 1,
    )
    request.admit(parent, time.time())
    store.runs.insert(request)
    monkeypatch.setattr(os, "getppid", lambda: parent)
    monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", request.uid)
    yield request


# --- Case 1: run by a worker ----------------------------------------------------------------------------------------


def test_case_1_a_command_run_by_its_worker_proceeds_and_takes_nothing(
    config: Any, store: AppStore, console: Console, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request is held while its command lives: the command claims no lease."""
    with _under_a_worker(store, monkeypatch, parent=os.getpid()):
        assert _enter(config, console, command="library-gc") == ["ran"]

    assert store.lease.read() is None


def test_case_1_a_request_this_parent_does_not_run_is_an_ordinary_command(
    config: Any, store: AppStore, console: Console, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The uid names a request another process runs: the command is judged as any other, and that worker writes."""
    with _under_a_worker(store, monkeypatch, parent=os.getpid()):
        monkeypatch.setattr(os, "getppid", lambda: os.getpid() + 1)

        with pytest.raises(typer.Exit) as busy:
            _enter(config, console, command="library-gc", exit_busy=3)

    assert busy.value.exit_code == 3
    assert store.lease.read() is None


def test_case_1_a_parent_that_still_holds_pipeline_lock_for_the_command_holds_it_for_the_command(
    config: Any, store: AppStore, console: Console, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The transition: the worker names itself in the environment and the file names it, whatever its store holds."""
    (tmp_path / "pipeline.lock").write_text(str(os.getpid()))
    monkeypatch.setenv(PARENT_LOCK_ENV, str(os.getpid()))
    monkeypatch.setattr(os, "getppid", lambda: os.getpid())

    assert _enter(config, console, command="library-gc") == ["ran"]
    assert store.lease.read() is None


def test_case_1_a_uid_that_names_no_request_is_an_ordinary_command(
    config: Any, store: AppStore, console: Console, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A spawner may promise a uid no request carries: the command claims the lease like any other."""
    monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", "f" * 32)

    held: list[str | None] = []
    with write_hold(config, "ingest", console=console):
        lease = store.lease.read()
        held.append(None if lease is None else lease.holder_kind)

    assert held == [COMMAND_HOLDER]


# --- Case 2: a supervisor's lease is live ---------------------------------------------------------------------------


def test_case_2_a_step_is_refused_with_a_sentence_naming_run_and_the_interface(
    config: Any, store: AppStore, console: Console
) -> None:
    """A real step beside a supervisor is refused; the lease is the supervisor's, left as it was."""
    _lease(store, pid=os.getpid(), kind=SUPERVISOR_HOLDER)

    with pytest.raises(typer.Exit) as refused:
        _enter(config, console, command="dispatch")

    said = _said(console)
    assert refused.value.exit_code == 1
    assert "`dispatch`" in said and "personalscraper run" in said and "interface" in said and "--dry-run" in said
    lease = store.lease.read()
    assert lease is not None and lease.holder_kind == SUPERVISOR_HOLDER


@pytest.mark.parametrize("code", [0, 1, 130])
def test_case_2_an_action_asked_of_the_queue_ends_the_command_with_the_requests_code(
    config: Any, store: AppStore, console: Console, code: int
) -> None:
    """What the command does instead of writing returns the exit code the guard ends on; the block never runs."""
    _lease(store, pid=os.getpid(), kind=SUPERVISOR_HOLDER)
    asked: list[str] = []

    def queued() -> int:
        """Ask the queue and follow, as a catalogue action does."""
        asked.append("asked")
        return code

    ran: list[str] = []
    with pytest.raises(typer.Exit) as ended:
        with write_hold(config, "library-clean", console=console, queued=queued):
            ran.append("ran")

    assert (ended.value.exit_code, asked, ran) == (code, ["asked"], [])


def test_case_2_a_supervisor_that_was_killed_outright_does_not_refuse(
    config: Any, store: AppStore, console: Console
) -> None:
    """A lease still unexpired whose holder is gone from this machine is claimed at once."""
    _lease(store, pid=_dead_pid(), kind=SUPERVISOR_HOLDER)

    assert _enter(config, console) == ["ran"]


# --- Case 3: a lease held by another command ------------------------------------------------------------------------


@pytest.mark.parametrize("exit_busy", [1, 3])
def test_case_3_another_commands_lease_is_busy_with_the_commands_own_code(
    config: Any, store: AppStore, console: Console, exit_busy: int
) -> None:
    """1 for the steps and ``run``, 3 for ``library-*`` (the runner re-queues on it)."""
    _lease(store, pid=os.getpid(), kind=COMMAND_HOLDER, command="sort")

    with pytest.raises(typer.Exit) as busy:
        _enter(config, console, exit_busy=exit_busy)

    assert busy.value.exit_code == exit_busy
    assert "Another instance is running" in _said(console)
    lease = store.lease.read()
    assert lease is not None and lease.holder_command == "sort"


# --- Case 4: no live lease ------------------------------------------------------------------------------------------


def test_case_4_the_command_holds_the_lease_for_its_life_and_releases_it(config: Any, store: AppStore) -> None:
    """Claimed as a command's, under its own name; gone when the block ends."""
    seen: list[tuple[str, str | None, int]] = []

    with write_hold(config, "sort", console=Console(quiet=True)):
        lease = store.lease.read()
        assert lease is not None
        seen.append((lease.holder_kind, lease.holder_command, lease.holder_pid))

    assert seen == [(COMMAND_HOLDER, "sort", os.getpid())]
    assert store.lease.read() is None


@pytest.mark.parametrize("raised", [ValueError, typer.Exit, KeyboardInterrupt, SystemExit])
def test_case_4_the_lease_is_released_on_every_way_out(
    config: Any, store: AppStore, raised: type[BaseException]
) -> None:
    """An error, an exit, a Ctrl-C and a ``SystemExit`` all give the lease back."""
    with pytest.raises(raised):
        with write_hold(config, "sort", console=Console(quiet=True)):
            raise raised()

    assert store.lease.read() is None


def test_case_4_a_sigterm_gives_the_lease_back_then_dies_of_the_signal(config: Any, tmp_path: Path) -> None:
    """A command killed by SIGTERM leaves no lease behind, and still ends as the signal (a worker reads « killed »)."""
    script = (
        "import os, signal, sys, time\n"
        "from types import SimpleNamespace\n"
        "from pathlib import Path\n"
        "from rich.console import Console\n"
        "from personalscraper.cli_helpers.write_hold import write_hold\n"
        f"config = SimpleNamespace(paths=SimpleNamespace(data_dir=Path({str(tmp_path)!r})))\n"
        "with write_hold(config, 'sort', console=Console(quiet=True)):\n"
        "    print('held', flush=True)\n"
        "    time.sleep(60)\n"
    )
    proc = subprocess.Popen([sys.executable, "-I", "-c", script], stdout=subprocess.PIPE, text=True)
    assert proc.stdout is not None
    # The logger writes to the same stream: read up to the line the command prints once it holds.
    assert any(line.strip() == "held" for line in iter(proc.stdout.readline, ""))
    app_store = AppStore(store_path(tmp_path, StoreName.APP))
    try:
        lease = app_store.lease.read()
        assert lease is not None and lease.holder_pid == proc.pid

        proc.terminate()
        proc.wait(timeout=30)

        assert proc.returncode == -15
        assert app_store.lease.read() is None
    finally:
        app_store.close()


def test_case_4_two_guards_race_on_the_lease_one_runs_one_is_busy(config: Any, store: AppStore) -> None:
    """Both read no lease, both claim: the claim is one transaction, so exactly one holds it."""
    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    release = threading.Event()

    def attempt() -> None:
        """Enter the guard together with the other thread; the one that runs holds until the other has answered."""
        barrier.wait()
        try:
            with write_hold(config, "sort", console=Console(quiet=True)):
                outcomes.append("ran")
                release.wait(timeout=30)
        except typer.Exit as exit_:
            outcomes.append(f"busy:{exit_.exit_code}")
            release.set()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert sorted(outcomes) == ["busy:1", "ran"]
    assert store.lease.read() is None


def test_case_4_the_holder_killed_the_next_command_claims_at_once(
    config: Any, store: AppStore, console: Console
) -> None:
    """A command's lease whose process ended is not waited for until its time to live runs out."""
    _lease(store, pid=_dead_pid(), kind=COMMAND_HOLDER, command="sort")

    assert _enter(config, console) == ["ran"]


def test_case_4_a_reused_pid_is_waited_for_until_the_lease_lapses(
    config: Any, store: AppStore, console: Console
) -> None:
    """A pid that names a live process holds the lease while it lives; after the time to live the next claims."""
    _lease(store, pid=os.getpid(), kind=COMMAND_HOLDER, command="sort", age_s=LEASE_TTL_S / 2)
    with pytest.raises(typer.Exit):
        _enter(config, console)

    store.lease.release(os.getpid(), HOST)
    _lease(store, pid=os.getpid(), kind=COMMAND_HOLDER, command="sort", age_s=LEASE_TTL_S + 5)

    assert _enter(config, console) == ["ran"]


def test_case_4_the_lease_is_renewed_while_the_command_runs(
    config: Any, store: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A command longer than the lease's time to live keeps it: a thread renews it."""
    monkeypatch.setattr(write_hold_module, "RENEW_INTERVAL_S", 0.05)

    with write_hold(config, "sort", console=Console(quiet=True)):
        first = store.lease.read()
        assert first is not None
        time.sleep(0.4)
        later = store.lease.read()

    assert later is not None and later.renewed_at > first.renewed_at and later.expires_at > first.expires_at


def test_case_4_a_lease_taken_from_under_the_command_stops_it(
    config: Any, store: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lease is gone at a beat: another writer may run, so the command is interrupted as a Ctrl-C would."""
    monkeypatch.setattr(write_hold_module, "RENEW_INTERVAL_S", 0.05)

    with pytest.raises(KeyboardInterrupt):
        with write_hold(config, "sort", console=Console(quiet=True)):
            store.lease.release(os.getpid(), HOST)
            time.sleep(30)


# --- Case 4, after the claim: the verify ---------------------------------------------------------------------------


def _running_request(store: AppStore, kind: RunKind, asked: Any, *, worker_pid: int) -> None:
    """Insert a request a supervisor admitted, its worker *worker_pid* (alive when it is this process).

    Args:
        store: The store.
        kind: What it asks for.
        asked: What it carries.
        worker_pid: Its worker.
    """
    request = RunRequest.ask(kind, RunTrigger.WEB, asked, ASKER, time.time() - 1)
    request.admit(worker_pid, time.time())
    store.runs.insert(request)


@pytest.mark.parametrize(
    ("kind", "asked"),
    [
        (RunKind.PIPELINE, RunOptions()),
        (RunKind.MAINTENANCE, MaintenanceJob(action="library-gc", dry_run=False)),
        (RunKind.TUNNEL, TunnelJob(action=TunnelAction.START, tunnel_id="tunnel-1")),
    ],
)
def test_case_4_a_request_with_a_live_worker_makes_the_command_busy_and_gives_the_lease_back(
    config: Any, store: AppStore, console: Console, kind: RunKind, asked: Any
) -> None:
    """Claim, then verify: a pipeline-lane or tunnel request with a live worker holds what the command would write."""
    _running_request(store, kind, asked, worker_pid=os.getpid())

    with pytest.raises(typer.Exit) as busy:
        _enter(config, console)

    assert busy.value.exit_code == 1
    assert store.lease.read() is None


def test_case_4_a_request_whose_worker_is_gone_holds_nothing(config: Any, store: AppStore, console: Console) -> None:
    """As a dead pid in the old file excluded nothing."""
    _running_request(store, RunKind.PIPELINE, RunOptions(), worker_pid=_dead_pid())

    assert _enter(config, console) == ["ran"]


def test_case_4_a_live_pipeline_lock_file_makes_the_command_busy_while_it_lasts(
    config: Any, store: AppStore, console: Console, tmp_path: Path
) -> None:
    """The transition: a worker still takes the file, so the file is a writer after the claim."""
    (tmp_path / "pipeline.lock").write_text(str(os.getpid()))

    with pytest.raises(typer.Exit):
        _enter(config, console)

    assert store.lease.read() is None


def test_case_4_a_stale_pipeline_lock_file_holds_nothing(config: Any, console: Console, tmp_path: Path) -> None:
    """A file naming a dead process excludes nothing, and the command does not remove it."""
    (tmp_path / "pipeline.lock").write_text(str(_dead_pid()))

    assert _enter(config, console) == ["ran"]
    assert (tmp_path / "pipeline.lock").exists()


@pytest.mark.parametrize("family", ["scrape", "tunnel"])
def test_case_4_a_live_item_lock_makes_the_command_busy(
    config: Any, store: AppStore, console: Console, tmp_path: Path, family: str
) -> None:
    """A resolve or a tunnel holds its item: the command backs off, as ``acquire_pipeline_lock`` did."""
    locks = tmp_path / "locks" / family
    locks.mkdir(parents=True)
    (locks / "item.lock").write_text(str(os.getpid()))

    with pytest.raises(typer.Exit):
        _enter(config, console)

    assert store.lease.read() is None


def test_case_4_a_library_folder_held_by_a_deletion_makes_the_command_busy(
    config: Any, store: AppStore, console: Console, tmp_path: Path
) -> None:
    """A deletion holds its folders and takes no file: the command yields to it."""
    with library_folder_lock(Path("/library/Film (2020)"), tmp_path, timeout=0):
        with pytest.raises(typer.Exit):
            _enter(config, console)

    assert store.lease.read() is None
    assert _enter(config, console) == ["ran"]


@pytest.mark.parametrize("code", [errno.EMFILE, errno.EACCES])
def test_case_4_an_unreadable_folder_lock_never_reads_free(
    config: Any, store: AppStore, console: Console, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    """review-1286-r1: a lock file that cannot be opened may be held by anyone; the guard decides busy, not free."""
    with library_folder_lock(Path("/library/Film (2020)"), tmp_path, timeout=0):
        pass
    real_open = os.open

    def refuse(path: str | os.PathLike[str], *args: int, **kwargs: int) -> int:
        """Refuse the folder locks, and only them (the stores keep opening)."""
        if "locks/library" in str(path) and str(path).endswith(".lock"):
            raise OSError(code, os.strerror(code))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", refuse)

    with pytest.raises(typer.Exit) as busy:
        _enter(config, console)

    assert busy.value.exit_code == 1
    assert store.lease.read() is None


# --- The store cannot be read ---------------------------------------------------------------------------------------


def test_an_unreadable_store_starts_nothing(
    config: Any, store: AppStore, console: Console, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither a queue nor a claim can be chosen on a lease that cannot be read."""
    from personalscraper.commands import run_follow  # noqa: PLC0415

    def unreadable(_config: Any) -> None:
        """The lease cannot be read."""
        raise run_follow.SupervisorStateUnreadable("app.db")

    monkeypatch.setattr(run_follow, "read_lease", unreadable)

    with pytest.raises(typer.Exit) as stopped:
        _enter(config, console)

    assert stopped.value.exit_code == 1
    assert "cannot be read" in _said(console)
    assert store.lease.read() is None

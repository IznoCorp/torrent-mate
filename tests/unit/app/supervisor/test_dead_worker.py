"""A dead worker's ``pipeline_run`` row and ``pipeline.lock`` are closed when its request settles.

A worker killed outright finalizes nothing: its row stays ``running`` and the lock keeps its pid. One
tick at a time over a ``tmp_path`` ``app.db`` and library store: the launcher is a fake (no process
starts or is signalled), liveness is the set of process ids the test declares alive, the clock is the
test's.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import LOST_LOCK_EXIT
from personalscraper.app.supervisor.model import (
    STALE_AFTER_S,
    RequestState,
    RunOptions,
    RunTrigger,
    Settlement,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.pipeline_history import PipelineRunWriter
from tests.conftest import LoggedEvents
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

#: A process id that is not the worker's.
_OTHER_PID = 9999


class _Machine:
    """One supervisor over fakes, with the library store its workers write their rows in.

    Attributes:
        now: The epoch the clock reads.
        alive: The process ids the liveness probe answers ``True`` for.
        launcher: The fake launcher.
    """

    def __init__(self, store: AppStore, config: Config) -> None:
        """Migrate the library store and build the supervisor.

        Args:
            store: The ``app.db``.
            config: The configuration.
        """
        assert config.indexer.db_path is not None
        self.library = Path(config.indexer.db_path)
        self.library.parent.mkdir(parents=True, exist_ok=True)
        ensure_library_schema(self.library)
        self.lock = config.paths.data_dir / "pipeline.lock"
        self.now = 1000.0
        self.alive: set[int] = set()
        self.launcher = FakeWorkerLauncher()
        self._store = store
        self._runs = RunService(store=store, data_dir=config.paths.data_dir, clock=lambda: self.now)
        self.supervisor = Supervisor(
            store=store,
            runs=self._runs,
            system_actor=lambda: _ADMIN,
            event_bus=EventBus(),
            config=config,
            launcher=self.launcher,
            clock=lambda: self.now,
            pid=100,
            host="host-a",
            pid_alive=lambda pid: pid in self.alive,
        )

    def start_worker(self) -> tuple[RunUid, int]:
        """Ask a run and admit it; its worker is alive.

        Returns:
            The request's uid and its worker's process id.
        """
        uid = self._runs.ask_run(_ADMIN, trigger=RunTrigger.WEB, options=RunOptions()).uid
        self.supervisor.tick_admission()
        pid = self.launcher.pid_of(uid)
        self.alive.add(pid)
        return uid, pid

    def hold_lock(self, pid: int) -> None:
        """Write ``pipeline.lock`` naming *pid*.

        Args:
            pid: The holder.
        """
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text(str(pid))

    def open_row(self, uid: str, pid: int) -> None:
        """Insert *uid*'s row, ``running``, as its worker does.

        Args:
            uid: The run.
            pid: The worker.
        """
        PipelineRunWriter(self.library).insert(uid, "web", False, pid)

    def row(self, uid: str) -> tuple[str, float | None]:
        """Read *uid*'s outcome and end.

        Args:
            uid: The run.

        Returns:
            ``(outcome, ended_at)``.
        """
        conn = sqlite3.connect(self.library)
        try:
            found = conn.execute("SELECT outcome, ended_at FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchone()
        finally:
            conn.close()
        assert found is not None
        return found[0], found[1]

    def settlement(self, uid: RunUid) -> tuple[RequestState, Settlement | None]:
        """Read the request's state and settlement.

        Args:
            uid: The request.

        Returns:
            The pair.
        """
        request = self._store.runs.get(uid)
        assert request is not None
        return request.state, request.settlement


@pytest.fixture
def machine(tmp_path: Path, test_config: Config) -> Iterator[_Machine]:
    """A supervisor on ``tmp_path`` stores.

    Args:
        tmp_path: The test's temporary directory.
        test_config: The synthetic configuration.

    Yields:
        The machine.
    """
    store = AppStore(tmp_path / "app.db")
    try:
        yield _Machine(store, test_config)
    finally:
        store.close()


class TestAKilledWorker:
    """A worker that died without finalizing its run."""

    def test_a_child_killed_by_sigterm_has_its_row_and_lock_closed(self, machine: _Machine) -> None:
        """Exit ``-15``: the next tick settles ``killed``, closes the row ``killed`` and removes the lock."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.hold_lock(pid)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.KILLED)
        outcome, ended_at = machine.row(uid)
        assert outcome == "killed"
        assert ended_at is not None
        assert not machine.lock.exists()

    def test_an_adopted_worker_that_is_gone_has_its_row_and_lock_closed(self, machine: _Machine) -> None:
        """No exit code, its pid gone: the request is ``interrupted``, the row ``killed``, the lock removed."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.hold_lock(pid)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.INTERRUPTED)
        outcome, ended_at = machine.row(uid)
        assert outcome == "killed"
        assert ended_at is not None
        assert not machine.lock.exists()


class TestWhatIsLeftAlone:
    """Only the dead worker's own, unfinished things are closed."""

    @pytest.mark.parametrize("closed_as", ["success", "error"])
    def test_a_row_the_worker_closed_itself_is_untouched(self, machine: _Machine, closed_as: str) -> None:
        """The worker finalized, then was killed before it exited: its outcome and end stand."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        PipelineRunWriter(machine.library).finalize(uid, closed_as)
        before = machine.row(uid)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.row(uid) == before

    @pytest.mark.parametrize("holder_alive", [True, False])
    def test_a_lock_naming_another_pid_is_untouched(self, machine: _Machine, holder_alive: bool) -> None:
        """Another process's lock stays, live or stale: only the dead worker's own is removed."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.hold_lock(_OTHER_PID)
        if holder_alive:
            machine.alive.add(_OTHER_PID)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.lock.read_text() == str(_OTHER_PID)

    def test_a_lock_naming_the_workers_pid_alive_again_stands(self, machine: _Machine) -> None:
        """The dead worker's pid was reused: the lock names a live process, so it stays."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.hold_lock(pid)
        machine.launcher.exit(uid, -15)

        machine.supervisor.tick_admission()

        assert machine.lock.read_text() == str(pid)

    def test_another_runs_running_row_is_untouched_when_one_is_closed(self, machine: _Machine) -> None:
        """Closing the dead worker's row leaves a run still working ``running``."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.open_row("another-run", _OTHER_PID)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.row(uid)[0] == "killed"
        assert machine.row("another-run") == ("running", None)

    def test_a_silent_worker_still_alive_keeps_its_row_and_lock(self, machine: _Machine) -> None:
        """A stale heartbeat settles the request, but a live worker still owns its run."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.hold_lock(pid)
        machine.now += STALE_AFTER_S + 1

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.INTERRUPTED)
        assert machine.row(uid) == ("running", None)
        assert machine.lock.read_text() == str(pid)

    @pytest.mark.parametrize("adopted", [False, True])
    def test_a_requeued_lost_lock_request_closes_nothing(self, machine: _Machine, adopted: bool) -> None:
        """The worker never held the lock: the request is queued again; another's row and lock stand."""
        # This process: admission probes the real OS, so the foreign holder must truly live.
        holder = os.getpid()
        uid, pid = machine.start_worker()
        machine.open_row("another-run", holder)
        machine.hold_lock(holder)
        machine.alive.add(holder)
        if not adopted:
            machine.launcher.exit(uid, LOST_LOCK_EXIT)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.QUEUED, None)
        assert machine.row("another-run") == ("running", None)
        assert machine.lock.read_text() == str(holder)


class TestCloseAbandoned:
    """The writer's closing of a row nobody will finalize."""

    def test_a_failing_store_is_logged_and_does_not_stop_the_tick(
        self, machine: _Machine, logged_events: LoggedEvents
    ) -> None:
        """A store that cannot be written: the failure is logged, the lock removed, the request settled."""
        uid, pid = machine.start_worker()
        machine.hold_lock(pid)
        # Not a database: it fails at once, with no busy timeout to wait out.
        machine.library.write_bytes(b"not a database " * 100)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        with logged_events() as events:
            machine.supervisor.tick_admission()

        names = [event["event"] for event in events]
        assert "pipeline_history.close_abandoned_failed" in names
        assert "supervisor.settled" in names
        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.KILLED)
        assert not machine.lock.exists()

    def test_a_missing_store_is_not_created(self, tmp_path: Path) -> None:
        """No store, no row to close: nothing is written."""
        db_path = tmp_path / "absent.db"

        assert PipelineRunWriter(db_path).close_abandoned("uid", "killed") is False
        assert not db_path.exists()

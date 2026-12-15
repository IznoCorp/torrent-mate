"""A dead worker's ``pipeline_run`` row is closed when its request settles.

A ``running`` row no request holds, whose process is gone, is closed by the supervisor's sweep.

A worker killed outright finalizes nothing: its row stays ``running``; it took no file, so none is left. One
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
from personalscraper.app.maintenance.registry import REGISTRY
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import HELD_EXIT
from personalscraper.app.supervisor.model import (
    STALE_AFTER_S,
    RequestState,
    RunOptions,
    RunTrigger,
    Settlement,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import ORPHAN_SWEEP_INTERVAL_S, Supervisor
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import RunHistoryUnavailable
from personalscraper.pipeline_history import PipelineRunWriter
from tests.conftest import LoggedEvents
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

#: A process id that is not the worker's.
_OTHER_PID = 9999

#: The process a maintenance worker spawned to run its command.
_CHILD_PID = 8888


class _Machine:
    """One supervisor over fakes, with the ``app.db`` its workers write their run rows in.

    Attributes:
        now: The epoch the clock reads.
        alive: The process ids the liveness probe answers ``True`` for.
        launcher: The fake launcher.
    """

    def __init__(self, store: AppStore, config: Config) -> None:
        """Migrate the history store and build the supervisor.

        Args:
            store: The ``app.db``.
            config: The configuration.
        """
        self.history = config.app_db_path
        self.history.parent.mkdir(parents=True, exist_ok=True)
        ensure_app_schema(self.history)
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

    def start_maintenance(self, action: str, *, child: int | None) -> tuple[RunUid, int]:
        """Ask a live maintenance write and admit it; its worker is alive, its child recorded and alive.

        Args:
            action: The catalogue action's id.
            child: The process id its worker spawned (``None``: it spawned nothing yet).

        Returns:
            The request's uid and its worker's process id.
        """
        entry = next(candidate for candidate in REGISTRY if candidate.id == action)
        uid = self._runs.ask_maintenance(_ADMIN, entry, dry_run=False).uid
        self.supervisor.tick_admission()
        pid = self.launcher.pid_of(uid)
        self.alive.add(pid)
        if child is not None:
            assert self._store.runs.record_child(uid, child)
            self.alive.add(child)
        return uid, pid

    def beat(self, uid: RunUid) -> None:
        """Let *uid*'s worker beat its heartbeat once, a second after its admission.

        Args:
            uid: The request.
        """
        self.now += 1
        self._store.runs.touch_heartbeat(uid, self.now)

    def ask_maintenance(self, action: str) -> RunUid:
        """Ask a live maintenance write.

        Args:
            action: The catalogue action's id.

        Returns:
            The request's uid.
        """
        entry = next(candidate for candidate in REGISTRY if candidate.id == action)
        self.now += 1
        return self._runs.ask_maintenance(_ADMIN, entry, dry_run=False).uid

    def hold_lock(self, pid: int) -> None:
        """Write a ``pipeline.lock`` naming *pid*: a file nobody takes any more, which nobody must touch.

        Args:
            pid: The holder.
        """
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text(str(pid))

    def hold_item(self) -> Path:
        """Hold a scrape-resolve item as this very process, which truly lives (admission probes the real OS).

        Returns:
            The item lock.
        """
        item = self.lock.parent / "locks" / "scrape" / "item.lock"
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_text(str(os.getpid()))
        return item

    def open_row(self, uid: str, pid: int) -> None:
        """Insert *uid*'s row, ``running``, as its worker does.

        Args:
            uid: The run.
            pid: The worker.
        """
        PipelineRunWriter(self.history).insert(uid, "web", False, pid)

    def row(self, uid: str) -> tuple[str, float | None]:
        """Read *uid*'s outcome and end.

        Args:
            uid: The run.

        Returns:
            ``(outcome, ended_at)``.
        """
        conn = sqlite3.connect(self.history)
        try:
            found = conn.execute("SELECT outcome, ended_at FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchone()
        finally:
            conn.close()
        assert found is not None
        return found[0], found[1]

    def started_at(self, uid: str) -> float:
        """Read *uid*'s start.

        Args:
            uid: The run.

        Returns:
            Its ``started_at``.
        """
        conn = sqlite3.connect(self.history)
        try:
            found = conn.execute("SELECT started_at FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchone()
        finally:
            conn.close()
        assert found is not None
        return float(found[0])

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

    def test_a_child_killed_by_sigterm_has_its_row_closed(self, machine: _Machine) -> None:
        """Exit ``-15``: the next tick settles ``killed`` and closes the row ``killed``; no file is left."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.KILLED)
        outcome, ended_at = machine.row(uid)
        assert outcome == "killed"
        assert ended_at is not None
        assert not machine.lock.exists()

    def test_an_adopted_worker_that_is_gone_has_its_row_closed(self, machine: _Machine) -> None:
        """No exit code, its pid gone: the request is ``interrupted``, the row ``killed``, no file left."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.INTERRUPTED)
        outcome, ended_at = machine.row(uid)
        assert outcome == "killed"
        assert ended_at is not None
        assert not machine.lock.exists()


class TestAWorkerGoneWhileItsChildLives:
    """A maintenance worker killed outright leaves its command running: the request is held while it does."""

    @pytest.mark.parametrize("worker_exit", [None, -15], ids=["adopted", "child-of-the-supervisor"])
    def test_the_request_stays_running_and_a_second_write_stays_queued(
        self, machine: _Machine, logged_events: LoggedEvents, worker_exit: int | None
    ) -> None:
        """Worker gone, child alive: still ``running``, logged once, the next write waits behind it."""
        uid, pid = machine.start_maintenance("library-clean", child=_CHILD_PID)
        second = machine.ask_maintenance("library-gc")
        if worker_exit is not None:
            machine.launcher.exit(uid, worker_exit)
        machine.alive.discard(pid)

        with logged_events() as events:
            machine.supervisor.tick_admission()
            machine.now += 1
            machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.RUNNING, None)
        assert machine.settlement(second)[0] is RequestState.QUEUED
        held = [event for event in events if event["event"] == "supervisor.child_outlives_worker"]
        assert len(held) == 1
        assert held[0]["uid"] == uid

    @pytest.mark.parametrize("worker_exit", [None, -15], ids=["adopted", "child-of-the-supervisor"])
    def test_once_the_child_is_gone_the_request_is_killed_its_row_closed_and_the_next_admitted(
        self, machine: _Machine, worker_exit: int | None
    ) -> None:
        """Child gone too: ``killed``, the row closed ``killed``, the second write admitted."""
        uid, pid = machine.start_maintenance("library-clean", child=_CHILD_PID)
        machine.open_row(uid, pid)
        second = machine.ask_maintenance("library-gc")
        if worker_exit is not None:
            machine.launcher.exit(uid, worker_exit)
        machine.alive.discard(pid)
        machine.supervisor.tick_admission()
        assert machine.settlement(uid) == (RequestState.RUNNING, None)

        machine.alive.discard(_CHILD_PID)
        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.KILLED)
        assert machine.row(uid)[0] == "killed"
        assert machine.settlement(second)[0] is RequestState.RUNNING

    @pytest.mark.parametrize(
        ("closed_as", "settled"),
        [("success", Settlement.SUCCESS), ("error", Settlement.ERROR)],
    )
    def test_an_adopted_worker_that_finished_is_settled_from_its_row(
        self, machine: _Machine, closed_as: str, settled: Settlement
    ) -> None:
        """Adopted worker and child both gone, the row finalized: settled from the row, never ``killed``."""
        uid, pid = machine.start_maintenance("library-clean", child=_CHILD_PID)
        machine.open_row(uid, pid)
        PipelineRunWriter(machine.history).finalize(uid, closed_as)
        machine.alive.discard(pid)
        machine.alive.discard(_CHILD_PID)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, settled)
        assert machine.row(uid)[0] == closed_as

    def test_an_unreadable_history_leaves_the_adopted_request_to_the_usual_judgment(
        self, machine: _Machine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``app.db`` unreadable when the child is gone: the tick goes on and nothing is settled ``killed``."""
        uid, pid = machine.start_maintenance("library-clean", child=_CHILD_PID)
        machine.open_row(uid, pid)
        machine.alive.discard(pid)
        machine.alive.discard(_CHILD_PID)

        def _unreadable(_request: object) -> str | None:
            raise RunHistoryUnavailable("app.db is locked")

        monkeypatch.setattr(machine.supervisor, "_row_outcome", _unreadable)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) != (RequestState.SETTLED, Settlement.KILLED)

    def test_a_worker_gone_with_no_child_is_settled_as_before(self, machine: _Machine) -> None:
        """No child recorded: the gone worker's request is ``interrupted`` at once, as it always was."""
        uid, pid = machine.start_maintenance("library-clean", child=None)
        machine.beat(uid)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.INTERRUPTED)

    def test_a_worker_alive_keeps_its_request_whatever_its_child(self, machine: _Machine) -> None:
        """The worker runs: nothing is held back or settled on the child's account."""
        uid, _pid = machine.start_maintenance("library-clean", child=_CHILD_PID)
        machine.alive.discard(_CHILD_PID)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.RUNNING, None)


class TestWhatIsLeftAlone:
    """Only the dead worker's own, unfinished things are closed."""

    @pytest.mark.parametrize("closed_as", ["success", "error"])
    def test_a_row_the_worker_closed_itself_is_untouched(self, machine: _Machine, closed_as: str) -> None:
        """The worker finalized, then was killed before it exited: its outcome and end stand."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        PipelineRunWriter(machine.history).finalize(uid, closed_as)
        before = machine.row(uid)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.row(uid) == before

    @pytest.mark.parametrize("holder_alive", [True, False])
    def test_a_lock_naming_another_pid_is_untouched(self, machine: _Machine, holder_alive: bool) -> None:
        """Another process's lock stays, live or stale."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.hold_lock(_OTHER_PID)
        if holder_alive:
            machine.alive.add(_OTHER_PID)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.lock.read_text() == str(_OTHER_PID)

    @pytest.mark.parametrize("pid_reused", [True, False])
    def test_a_lock_naming_the_dead_worker_is_left_alone(self, machine: _Machine, pid_reused: bool) -> None:
        """The worker took no file: one that names its pid is nobody's to remove, its pid reused or not."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.hold_lock(pid)
        machine.launcher.exit(uid, -15)
        if not pid_reused:
            machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.row(uid)[0] == "killed"
        assert machine.lock.read_text() == str(pid)

    def test_another_runs_running_row_is_untouched_when_one_is_closed(self, machine: _Machine) -> None:
        """Closing the dead worker's row leaves a run still working ``running``."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.open_row("another-run", _OTHER_PID)
        machine.alive.add(_OTHER_PID)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.row(uid)[0] == "killed"
        assert machine.row("another-run") == ("running", None)

    def test_a_silent_worker_still_alive_keeps_its_row(self, machine: _Machine) -> None:
        """A stale heartbeat settles the request, but a live worker still owns its run."""
        uid, pid = machine.start_worker()
        machine.open_row(uid, pid)
        machine.now += STALE_AFTER_S + 1

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.INTERRUPTED)
        assert machine.row(uid) == ("running", None)

    @pytest.mark.parametrize("adopted", [False, True])
    def test_a_requeued_items_held_request_closes_nothing(self, machine: _Machine, adopted: bool) -> None:
        """The worker found an item held and wrote nothing: the request is queued again; another's row stands."""
        # This process: admission probes the real OS, so the foreign holder must truly live.
        holder = os.getpid()
        uid, pid = machine.start_worker()
        machine.open_row("another-run", holder)
        item = machine.hold_item()
        machine.alive.add(holder)
        if not adopted:
            machine.launcher.exit(uid, HELD_EXIT)
        machine.alive.discard(pid)

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.QUEUED, None)
        assert machine.row("another-run") == ("running", None)
        assert item.read_text() == str(holder)


class TestCloseAbandoned:
    """The writer's closing of a row nobody will finalize."""

    def test_a_failing_store_is_logged_and_does_not_stop_the_tick(
        self, machine: _Machine, logged_events: LoggedEvents
    ) -> None:
        """A store that cannot be written: the failure is logged, the request settled."""
        uid, pid = machine.start_worker()
        # Not a database: it fails at once, with no busy timeout to wait out.
        machine.history.write_bytes(b"not a database " * 100)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)

        with logged_events() as events:
            machine.supervisor.tick_admission()

        names = [event["event"] for event in events]
        assert "pipeline_history.close_abandoned_failed" in names
        assert "supervisor.settled" in names
        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.KILLED)

    def test_a_missing_store_is_not_created(self, tmp_path: Path) -> None:
        """No store, no row to close: nothing is written."""
        db_path = tmp_path / "absent.db"

        assert PipelineRunWriter(db_path).close_abandoned("uid", "killed") is False
        assert not db_path.exists()


class TestAnOrphanRow:
    """A ``running`` row no request holds, whose process is gone (P25 D-1): the supervisor settles it."""

    def test_a_dead_process_row_with_no_request_is_closed_killed_at_its_last_sign(self, machine: _Machine) -> None:
        """No request names it, its pid is dead: the next tick closes it ``killed``, ended at its last step."""
        machine.open_row("orphan", _OTHER_PID)
        started_at = machine.started_at("orphan")
        writer = PipelineRunWriter(machine.history)
        writer.update_step("orphan", "ingest", started_at, started_at + 100.0, "success")
        writer.update_step("orphan", "sort", started_at + 100.0, started_at + 160.0, "success")

        machine.supervisor.tick_admission()

        assert machine.row("orphan") == ("killed", started_at + 160.0)

    def test_a_dead_process_row_with_no_step_ends_where_it_started(self, machine: _Machine) -> None:
        """No step recorded: its end is its start, never the instant it was found (days later)."""
        machine.open_row("orphan", _OTHER_PID)

        machine.supervisor.tick_admission()

        assert machine.row("orphan") == ("killed", machine.started_at("orphan"))

    def test_a_live_process_row_stays_running(self, machine: _Machine) -> None:
        """A process that still runs (a CLI run, a v0 runner) owns its row."""
        machine.open_row("cli-run", _OTHER_PID)
        machine.alive.add(_OTHER_PID)

        machine.supervisor.tick_admission()

        assert machine.row("cli-run") == ("running", None)

    def test_a_row_with_no_pid_stays_running(self, machine: _Machine) -> None:
        """No pid, nothing tells it is gone: the row is left as it is."""
        machine.open_row("no-pid", _OTHER_PID)
        conn = sqlite3.connect(machine.history)
        try:
            conn.execute("UPDATE pipeline_run SET pid = NULL WHERE run_uid = 'no-pid'")
            conn.commit()
        finally:
            conn.close()

        machine.supervisor.tick_admission()

        assert machine.row("no-pid") == ("running", None)

    def test_a_running_requests_row_is_left_to_its_settlement(self, machine: _Machine) -> None:
        """A row a running request holds is the settlement's, even when the pid it names is dead.

        The row still names a placeholder (the reserving process's pid, gone before ``update_pid``)
        while the request's worker lives: the sweep, due again, must not close the request's run.
        """
        uid, pid = machine.start_worker()
        machine.open_row(uid, _OTHER_PID)
        machine.now += ORPHAN_SWEEP_INTERVAL_S
        assert machine.now - 1000.0 < STALE_AFTER_S  # its heartbeat is not stale: the request stays running

        machine.supervisor.tick_admission()

        assert machine.settlement(uid) == (RequestState.RUNNING, None)
        assert machine.row(uid) == ("running", None)

    def test_a_row_orphaned_later_is_closed_at_the_next_sweep(self, machine: _Machine) -> None:
        """The sweep comes back every interval, not on every admission tick."""
        machine.supervisor.tick_admission()
        machine.open_row("orphan", _OTHER_PID)

        machine.now += 2.0
        machine.supervisor.tick_admission()
        assert machine.row("orphan") == ("running", None)

        machine.now += ORPHAN_SWEEP_INTERVAL_S
        machine.supervisor.tick_admission()
        assert machine.row("orphan")[0] == "killed"

    def test_an_unreadable_store_is_logged_and_the_tick_goes_on(
        self, machine: _Machine, logged_events: LoggedEvents
    ) -> None:
        """A store that cannot be read costs the sweep alone: the request still settles."""
        uid, pid = machine.start_worker()
        machine.history.write_bytes(b"not a database " * 100)
        machine.launcher.exit(uid, -15)
        machine.alive.discard(pid)
        machine.now += ORPHAN_SWEEP_INTERVAL_S

        with logged_events() as events:
            machine.supervisor.tick_admission()

        assert "supervisor.orphan_sweep_unread" in [event["event"] for event in events]
        assert machine.settlement(uid) == (RequestState.SETTLED, Settlement.KILLED)

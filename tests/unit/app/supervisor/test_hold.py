"""Unit tests for ``hold.writer``: who writes the staging and the library, read from ``app.db``.

A pure read over a ``tmp_path`` store: requests are inserted by hand in the state a supervisor leaves
them in, process liveness is the set of ids the test declares alive, the clock is the test's.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.hold import Writer, writer
from personalscraper.app.supervisor.model import (
    LEASE_TTL_S,
    STALE_AFTER_S,
    AcquisitionJob,
    Asked,
    CrossSeedJob,
    JobKind,
    MaintenanceJob,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    ScheduledJob,
    TunnelAction,
    TunnelJob,
)

ASKER = AccountId("account-a")
HOST = "host-a"
NOW = 10_000.0
WORKER_PID = 4001

#: What each kind of the non-pipeline lanes is asked.
_ASKS: dict[RunKind, Asked] = {
    RunKind.ACQUISITION: AcquisitionJob(kind=JobKind.DETECT),
    RunKind.JOB: ScheduledJob(job="refresh"),
    RunKind.CROSS_SEED: CrossSeedJob(info_hash="abc", tracker=None, by_hand=False),
    RunKind.TUNNEL: TunnelJob(action=TunnelAction.START, tunnel_id="tunnel-1"),
}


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


def _running(
    store: AppStore,
    kind: RunKind = RunKind.PIPELINE,
    *,
    worker_pid: int | None = WORKER_PID,
    admitted_at: float = NOW - 10,
) -> RunRequest:
    """Insert a request of *kind* the supervisor admitted at *admitted_at*, its heartbeat that same instant.

    Args:
        store: The store.
        kind: What it asks for.
        worker_pid: Its worker's process id; ``None`` for a request admitted whose worker is not started yet.
        admitted_at: When it was admitted, and last heartbeat.

    Returns:
        The stored request.
    """
    if kind in (RunKind.PIPELINE, RunKind.RESCRAPE):
        asked: Asked = RunOptions()
    elif kind is RunKind.MAINTENANCE:
        asked = MaintenanceJob(action="library-gc", dry_run=False)
    else:
        asked = _ASKS[kind]
    request = RunRequest.ask(kind, RunTrigger.WEB, asked, ASKER, admitted_at - 1)
    request.admit(worker_pid, admitted_at)
    store.runs.insert(request)
    return request


def _write(*, alive: set[int], store: AppStore, now: float = NOW, but: str | None = None) -> Writer | None:
    """Read the writer with the test's process table.

    Args:
        alive: The process ids that run.
        store: The store.
        now: The epoch to judge at.
        but: The uid of the request the caller runs under.

    Returns:
        What ``writer`` answers.
    """
    return writer(store, now, pid_alive=lambda pid: pid in alive, this_host=HOST, but=but)  # type: ignore[arg-type]


def test_nothing_runs_no_writer(store: AppStore) -> None:
    """No request, no lease: nobody writes."""
    assert _write(alive=set(), store=store) is None


@pytest.mark.parametrize("kind", [RunKind.PIPELINE, RunKind.RESCRAPE, RunKind.MAINTENANCE])
def test_a_running_pipeline_lane_request_with_its_worker_alive_is_an_alive_writer(
    store: AppStore, kind: RunKind
) -> None:
    """A pipeline-lane request ``running`` whose worker runs is an alive writer, with its kind and uid."""
    request = _running(store, kind)

    found = _write(alive={WORKER_PID}, store=store)

    assert found == Writer(
        kind="request",
        uid=request.uid,
        request_kind=kind,
        command=None,
        pid=WORKER_PID,
        since=request.admitted_at,
        alive=True,
    )


def test_a_request_admitted_with_no_worker_yet_is_alive_while_not_stale(store: AppStore) -> None:
    """Admitted, its worker not started: the window the old file never covered; it writes already."""
    request = _running(store, worker_pid=None)

    found = _write(alive=set(), store=store, now=NOW)

    assert found is not None
    assert (found.uid, found.pid, found.alive) == (request.uid, None, True)


def test_a_request_admitted_with_no_worker_goes_not_alive_once_stale(store: AppStore) -> None:
    """A worker that never started and never beat leaves a request that excludes nothing once stale."""
    request = _running(store, worker_pid=None)

    found = _write(alive=set(), store=store, now=NOW - 10 + STALE_AFTER_S + 1)

    assert found is not None
    assert (found.uid, found.alive) == (request.uid, False)


def test_a_request_whose_worker_pid_is_dead_is_a_writer_not_alive(store: AppStore) -> None:
    """The worker is gone: the writer is still read (Système draws it stale), but it excludes nothing."""
    request = _running(store)

    found = _write(alive=set(), store=store)

    assert found is not None
    assert (found.uid, found.alive) == (request.uid, False)


def test_a_stale_heartbeat_with_a_live_pid_is_not_alive(store: AppStore) -> None:
    """A pid that answers but has not beaten for three heartbeats is a reused pid: not alive."""
    request = _running(store)

    found = _write(alive={WORKER_PID}, store=store, now=NOW - 10 + STALE_AFTER_S + 1)

    assert found is not None
    assert (found.uid, found.alive) == (request.uid, False)


def test_but_its_own_uid_is_not_its_writer(store: AppStore) -> None:
    """The request a command runs under is not that command's writer."""
    request = _running(store)

    assert _write(alive={WORKER_PID}, store=store, but=request.uid) is None


def test_but_another_uid_leaves_the_writer(store: AppStore) -> None:
    """``but`` excuses one request only."""
    request = _running(store)

    found = _write(alive={WORKER_PID}, store=store, but="another")

    assert found is not None
    assert found.uid == request.uid


@pytest.mark.parametrize("kind", [RunKind.ACQUISITION, RunKind.JOB, RunKind.CROSS_SEED, RunKind.TUNNEL])
def test_a_running_request_of_another_lane_is_no_writer(store: AppStore, kind: RunKind) -> None:
    """An acquisition, a job, a cross-seed or a tunnel takes no part in the pipeline lane's exclusion."""
    _running(store, kind)

    assert _write(alive={WORKER_PID}, store=store) is None


def test_a_queued_request_is_no_writer(store: AppStore) -> None:
    """A request still queued writes nothing."""
    store.runs.insert(RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), ASKER, NOW))

    assert _write(alive=set(), store=store) is None


def test_the_supervisors_lease_is_no_writer(store: AppStore) -> None:
    """The lease authorises starting a run; the supervisor holding it writes nothing."""
    assert store.lease.claim(100, HOST, NOW, LEASE_TTL_S, lambda pid: True) is not None

    assert _write(alive={100}, store=store) is None


def test_an_alive_writer_is_read_before_a_dead_one(store: AppStore) -> None:
    """Two running requests (a settle not yet done): the one that excludes is the one named."""
    _running(store, worker_pid=4001, admitted_at=NOW - 100)
    live = _running(store, RunKind.MAINTENANCE, worker_pid=4002, admitted_at=NOW - 10)

    found = _write(alive={4002}, store=store)

    assert found is not None
    assert (found.uid, found.alive) == (live.uid, True)


@pytest.mark.parametrize(
    ("holder_alive", "host", "expected"),
    [(True, HOST, True), (False, HOST, False), (False, "host-b", True)],
)
def test_a_lease_of_a_command_is_a_writer_while_its_holder_runs(
    store: AppStore, holder_alive: bool, host: str, expected: bool
) -> None:
    """A lease whose holder is a hand command is a writer: alive while live and its holder runs on this host."""
    claimed = store.lease.claim(
        777, host, NOW - 5, LEASE_TTL_S, lambda pid: True, holder_kind="command", holder_command="library-gc"
    )
    assert claimed is not None

    found = _write(alive={777} if holder_alive else set(), store=store)

    assert found is not None
    assert found == Writer(
        kind="command",
        uid=None,
        request_kind=None,
        command="library-gc",
        pid=777,
        since=NOW - 5,
        alive=expected,
    )


def test_the_lease_a_command_holds_is_not_a_writer_to_its_own_process(store: AppStore) -> None:
    """The command's own deletion runs under its lease: only another process reads that lease as a writer."""
    claimed = store.lease.claim(
        os.getpid(), HOST, NOW - 5, LEASE_TTL_S, lambda pid: True, holder_kind="command", holder_command="library-clean"
    )
    assert claimed is not None

    assert _write(alive={os.getpid()}, store=store) is None
    other = writer(store, NOW, pid_alive=lambda pid: True, this_host="host-b")
    assert other is not None and (other.kind, other.alive) == ("command", True)


def test_an_expired_lease_of_a_command_is_not_alive(store: AppStore) -> None:
    """A lapsed lease is read, but it holds nothing."""
    claimed = store.lease.claim(
        777, HOST, NOW - 1000, LEASE_TTL_S, lambda pid: True, holder_kind="command", holder_command="library-gc"
    )
    assert claimed is not None

    found = _write(alive={777}, store=store)

    assert found is not None
    assert found.alive is False


# --- the lock file, while it lasts -----------------------------------------------------------------


def _lock_file(tmp_path: Path, text: str, *, taken_at: float = NOW - 30) -> Path:
    """Write a ``pipeline.lock`` taken at *taken_at*.

    Args:
        tmp_path: The test's directory.
        text: What the file holds.
        taken_at: Its modification time.

    Returns:
        The file.
    """
    lock = tmp_path / "pipeline.lock"
    lock.write_text(text)
    os.utime(lock, (taken_at, taken_at))
    return lock


def test_a_lock_file_over_a_live_process_is_a_writer_of_kind_file(store: AppStore, tmp_path: Path) -> None:
    """The transition: the holders that still take the file are writers like the rest."""
    lock = _lock_file(tmp_path, str(os.getpid()))

    found = writer(store, NOW, pid_alive=lambda pid: False, this_host=HOST, lock_file=lock)

    assert found == Writer(
        kind="file", uid=None, request_kind=None, command=None, pid=os.getpid(), since=NOW - 30, alive=True
    )


@pytest.mark.parametrize("text", [str(2**22 + 12345), "not a pid", ""])
def test_a_lock_file_over_no_live_process_is_read_not_alive(store: AppStore, tmp_path: Path, text: str) -> None:
    """A dead or unreadable holder: the file is read (Système draws it stale) and excludes nothing."""
    found = writer(store, NOW, pid_alive=lambda pid: True, this_host=HOST, lock_file=_lock_file(tmp_path, text))

    assert found is not None
    assert (found.kind, found.alive, found.since) == ("file", False, NOW - 30)
    assert not hold.excludes(found)


def test_no_lock_file_no_writer(store: AppStore, tmp_path: Path) -> None:
    """A file that does not stand is nobody."""
    assert writer(store, NOW, pid_alive=lambda pid: True, this_host=HOST, lock_file=tmp_path / "pipeline.lock") is None


def test_a_lock_file_is_read_only_when_asked_for(store: AppStore, tmp_path: Path) -> None:
    """The file is the caller's to name: ``writer`` left without one reads the store alone."""
    _lock_file(tmp_path, str(os.getpid()))

    assert writer(store, NOW, pid_alive=lambda pid: True, this_host=HOST) is None


def test_the_request_that_holds_longest_is_named_before_the_file_of_its_worker(store: AppStore, tmp_path: Path) -> None:
    """A run and the file its worker took: two reads of one writer, the admission first."""
    request = _running(store, worker_pid=os.getpid(), admitted_at=NOW - 60)
    lock = _lock_file(tmp_path, str(os.getpid()), taken_at=NOW - 50)

    found = writer(store, NOW, pid_alive=lambda pid: pid == os.getpid(), this_host=HOST, lock_file=lock)

    assert found is not None
    assert (found.kind, found.uid, found.since) == ("request", request.uid, request.admitted_at)


def test_a_live_file_is_read_before_a_dead_request(store: AppStore, tmp_path: Path) -> None:
    """The one that excludes comes first, whoever began earlier."""
    _running(store, worker_pid=4001, admitted_at=NOW - 100)
    lock = _lock_file(tmp_path, str(os.getpid()), taken_at=NOW - 5)

    found = writer(store, NOW, pid_alive=lambda pid: False, this_host=HOST, lock_file=lock)

    assert found is not None
    assert (found.kind, found.alive) == ("file", True)


def test_writer_of_reads_the_rows_it_is_given(store: AppStore) -> None:
    """The reprise holds rows, not a store: the same answer from them."""
    request = _running(store)

    found = hold.writer_of(store.runs.running(), store.lease.read(), NOW, pid_alive=lambda pid: True, this_host=HOST)

    assert found is not None
    assert found.uid == request.uid


def test_a_reader_asks_again_each_time(store: AppStore, tmp_path: Path) -> None:
    """``reader`` binds the store and the clock: what it answers follows the rows."""
    moments = iter([NOW, NOW])
    read = hold.reader(
        store, tmp_path / "pipeline.lock", pid_alive=lambda pid: True, this_host=HOST, clock=lambda: next(moments)
    )
    assert read() is None

    _running(store)

    found = read()
    assert hold.excludes(found)


def test_excludes_is_false_for_nobody(store: AppStore) -> None:
    """No writer, no exclusion."""
    assert hold.excludes(None) is False


CHILD_PID = 4101


def test_a_lease_claimed_by_a_command_without_its_name_is_still_a_writer(store: AppStore) -> None:
    """A command not named yet holds the lease all the same: its name is read as absent."""
    assert store.lease.claim(777, HOST, NOW - 5, LEASE_TTL_S, lambda pid: True, holder_kind="command") is not None

    found = _write(alive={777}, store=store)

    assert found is not None
    assert (found.kind, found.command, found.alive) == ("command", None, True)


def test_a_dead_worker_whose_child_lives_is_an_alive_writer(store: AppStore) -> None:
    """The worker was killed outright: its command goes on writing, so the request still excludes."""
    request = _running(store, RunKind.MAINTENANCE)
    assert store.runs.record_child(request.uid, CHILD_PID)

    found = _write(alive={CHILD_PID}, store=store)

    assert found == Writer(
        kind="request",
        uid=request.uid,
        request_kind=RunKind.MAINTENANCE,
        command=None,
        pid=CHILD_PID,
        since=request.admitted_at,
        alive=True,
    )


def test_a_stale_heartbeat_with_a_live_child_is_an_alive_writer(store: AppStore) -> None:
    """A worker silent for three heartbeats, its pid answering: the child still runs, so the writer is alive."""
    request = _running(store, RunKind.MAINTENANCE)
    store.runs.record_child(request.uid, CHILD_PID)

    found = _write(alive={WORKER_PID, CHILD_PID}, store=store, now=NOW - 10 + STALE_AFTER_S + 1)

    assert found is not None
    assert (found.uid, found.pid, found.alive) == (request.uid, CHILD_PID, True)


def test_a_dead_worker_and_a_dead_child_is_a_writer_not_alive(store: AppStore) -> None:
    """Both gone: the writer is read for Système, and excludes nothing."""
    request = _running(store, RunKind.MAINTENANCE)
    store.runs.record_child(request.uid, CHILD_PID)

    found = _write(alive=set(), store=store)

    assert found is not None
    assert (found.uid, found.pid, found.alive) == (request.uid, WORKER_PID, False)


def test_a_live_worker_is_named_before_its_child(store: AppStore) -> None:
    """While the worker runs, it is the process that writes: the child is its own."""
    request = _running(store, RunKind.MAINTENANCE)
    store.runs.record_child(request.uid, CHILD_PID)

    found = _write(alive={WORKER_PID, CHILD_PID}, store=store)

    assert found is not None
    assert (found.pid, found.alive) == (WORKER_PID, True)


def test_the_child_of_the_request_a_command_runs_under_is_not_its_writer(store: AppStore) -> None:
    """``but`` excuses the request whole, its child with it."""
    request = _running(store, RunKind.MAINTENANCE)
    store.runs.record_child(request.uid, CHILD_PID)

    assert _write(alive={CHILD_PID}, store=store, but=request.uid) is None


class TestHeldItem:
    """What a pipeline-lane writer must not start beside: a live resolve, tunnel or library folder."""

    def test_nothing_held_reads_none(self, tmp_path: Path) -> None:
        """A data folder with no item lock holds nothing."""
        assert hold.held_item(tmp_path) is None

    @pytest.mark.parametrize(("subdir", "kind"), [("scrape", "scrape"), ("tunnel", "tunnel")])
    def test_a_live_item_lock_is_named_by_its_kind(self, tmp_path: Path, subdir: str, kind: str) -> None:
        """A lock naming this very live process holds its kind."""
        locks = tmp_path / "locks" / subdir
        locks.mkdir(parents=True)
        (locks / "item.lock").write_text(str(os.getpid()))

        assert hold.held_item(tmp_path) == kind

    def test_a_stale_item_lock_holds_nothing(self, tmp_path: Path) -> None:
        """A lock naming a process that is gone is free."""
        locks = tmp_path / "locks" / "scrape"
        locks.mkdir(parents=True)
        (locks / "gone.lock").write_text("999999999")

        assert hold.held_item(tmp_path) is None

    def test_a_held_library_folder_is_named(self, tmp_path: Path) -> None:
        """A deletion's folder lock holds ``library`` for as long as it lasts."""
        from personalscraper.lock import library_folder_lock

        with library_folder_lock(Path("/library/Film (2020)"), tmp_path, timeout=0):
            assert hold.held_item(tmp_path) == "library"

        assert hold.held_item(tmp_path) is None

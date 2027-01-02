"""Unit tests for the supervisor's ACTS lane: when an act asked by hand is admitted, and that it fires once.

One tick at a time over a ``tmp_path`` ``app.db``, a fake launcher and the test's clock. What an act does at its turn
is proved in ``tests/http_v1/test_acts_routes.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS
from personalscraper.app.errors import AppForbidden
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.act_end import ActEnd, ActResult
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import HELD_EXIT
from personalscraper.app.supervisor.model import (
    ActVerb,
    HandAct,
    RequestState,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
    TunnelAction,
    TunnelJob,
    WaitReason,
)
from personalscraper.app.supervisor.service import RunAsked, RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.supervisor.worker import FAILED_EXIT
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import indexer_lock
from personalscraper.lock import is_library_folder_held, library_folder_lock
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)
_FOLDER = Path("/disk/films/Heat (1995)")


class _Lanes:
    """One supervisor over a fake launcher, and the service the asks go through.

    Attributes:
        store: The ``app.db``.
        config: The configuration, the tunnels on.
        now: The clock.
        launcher: The fake launcher.
        service: The run service.
        supervisor: The supervisor under test.
        gone: The process ids that no longer run.
    """

    def __init__(self, store: AppStore, config: Config) -> None:
        """Build them.

        Args:
            store: The ``app.db``.
            config: The synthetic configuration.
        """
        self.store = store
        self.config = config.model_copy(
            update={"pipeline": PipelineConfig(tunnels=TunnelsConfig(enabled=True, max_parallel=2))}
        )
        self.config.paths.data_dir.mkdir(parents=True, exist_ok=True)
        self.now = 1000.0
        self.launcher = FakeWorkerLauncher()
        self.service = RunService(store=store, data_dir=self.config.paths.data_dir, clock=lambda: self.now)
        self.gone: set[int] = set()
        self.supervisor = self.boot()

    def boot(self) -> Supervisor:
        """A supervisor over the store as it stands: a restart.

        Returns:
            It.
        """
        self.supervisor = Supervisor(
            store=self.store,
            runs=self.service,
            system_actor=lambda: _ADMIN,
            event_bus=EventBus(),
            config=self.config,
            launcher=self.launcher,
            clock=lambda: self.now,
            pid=100,
            host="host-a",
            pid_alive=lambda pid: pid not in self.gone,
        )
        return self.supervisor

    def act(self, target: str = "7", *, tunnel: str | None = None, fingerprint: str = "seen-1") -> RunAsked:
        """Ask one deletion.

        Args:
            target: The library entry.
            tunnel: The tunnel that carries it, for a staged medium's act.
            fingerprint: The state confirmed.

        Returns:
            The answer.
        """
        self.now += 1
        verb = ActVerb.DELETE_LIBRARY if tunnel is None else ActVerb.DISCARD_STAGED
        act = HandAct(
            verb=verb,
            target=target,
            title="Heat",
            confirmed={"fingerprint": fingerprint},
            paths=(str(_FOLDER),) if tunnel is None else (),
            tunnel_id=tunnel,
        )
        return self.service.ask_act(_ADMIN, act)

    def insert(self, kind: RunKind, work: RunOptions | TunnelJob) -> RunUid:
        """Queue one request of another lane.

        Args:
            kind: Its kind.
            work: What it asks.

        Returns:
            Its uid.
        """
        self.now += 1
        request = RunRequest.ask(kind, RunTrigger.WEB, work, _ADMIN.account_id, self.now)
        self.store.runs.insert(request)
        return request.uid

    def tick(self) -> None:
        """One admission tick."""
        self.now += 1
        self.supervisor.tick_admission()

    def request(self, uid: RunUid) -> RunRequest:
        """Read one request.

        Args:
            uid: The request.

        Returns:
            It.
        """
        request = self.store.runs.get(uid)
        assert request is not None
        return request

    def ends(self, uid: RunUid, code: int | None) -> None:
        """End a request's worker.

        Args:
            uid: The request.
            code: Its exit code; ``None`` for a worker that vanished without one.
        """
        pid = self.request(uid).worker_pid
        assert pid is not None
        self.gone.add(pid)
        if code is not None:
            self.launcher.exit(uid, code)


@pytest.fixture
def lanes(tmp_path: Path, test_config: Config) -> Iterator[_Lanes]:
    """The supervisor over a fresh ``app.db``.

    Args:
        tmp_path: The test's temporary directory.
        test_config: The synthetic configuration.

    Yields:
        The harness.
    """
    store = AppStore(tmp_path / "app.db")
    try:
        yield _Lanes(store, test_config)
    finally:
        store.close()


class TestAdmission:
    """When an act's turn comes."""

    def test_nothing_in_its_way_it_starts(self, lanes: _Lanes) -> None:
        """At the next tick."""
        uid = lanes.act().uid
        lanes.tick()
        assert lanes.request(uid).state is RequestState.RUNNING

    def test_it_waits_behind_a_run_then_goes_before_the_next_one(self, lanes: _Lanes) -> None:
        """A run holds the library; the act goes at its end, before the run that also waits."""
        first = lanes.insert(RunKind.PIPELINE, RunOptions())
        lanes.tick()
        uid = lanes.act().uid
        second = lanes.insert(RunKind.PIPELINE, RunOptions(dry_run=True))
        lanes.tick()
        assert (lanes.request(uid).state, lanes.request(uid).wait_reason) == (
            RequestState.QUEUED,
            WaitReason.BEHIND_RUN,
        )

        lanes.ends(first, 0)
        lanes.tick()

        assert lanes.request(uid).state is RequestState.RUNNING
        assert lanes.request(second).state is RequestState.QUEUED

    def test_it_waits_for_a_held_folder_and_lets_the_others_pass(self, lanes: _Lanes) -> None:
        """A dispatch holds one medium's folder: its deletion waits, another medium's goes."""
        with library_folder_lock(_FOLDER, lanes.config.paths.data_dir, timeout=0):
            held = lanes.act("7").uid
            lanes.now += 1
            free = lanes.service.ask_act(
                _ADMIN, HandAct(ActVerb.DELETE_LIBRARY, "8", "Ronin", {}, ("/disk/films/Ronin (1998)",))
            ).uid
            lanes.tick()
            assert (lanes.request(held).state, lanes.request(held).wait_reason) == (
                RequestState.QUEUED,
                WaitReason.ITEMS_HELD,
            )
            assert lanes.request(free).state is RequestState.RUNNING
        lanes.ends(free, 0)
        lanes.tick()
        assert lanes.request(held).state is RequestState.RUNNING

    @pytest.mark.parametrize("verb", [ActVerb.CORRECT_EPISODE, ActVerb.UNDO_CORRECTION, ActVerb.CLOSE_CORRECTION])
    def test_a_correction_waits_for_a_scan_and_a_deletion_does_not(self, lanes: _Lanes, verb: ActVerb) -> None:
        """A scan writes the index: a correction, its undo and its closing wait for its end."""
        index_db = lanes.config.indexer.db_path
        assert index_db is not None
        index_db.parent.mkdir(parents=True, exist_ok=True)
        rename = HandAct(verb, "3", "Orbit", {}, ("/disk/series/Orbit (2020)",))
        with indexer_lock(index_db):
            held = lanes.service.ask_act(_ADMIN, rename).uid
            lanes.now += 1
            free = lanes.act().uid
            lanes.tick()
            assert (lanes.request(held).state, lanes.request(held).wait_reason) == (
                RequestState.QUEUED,
                WaitReason.ITEMS_HELD,
            )
            assert lanes.request(free).state is RequestState.RUNNING
        lanes.ends(free, 0)
        lanes.tick()
        assert lanes.request(held).state is RequestState.RUNNING

    def test_it_waits_for_its_tunnel(self, lanes: _Lanes) -> None:
        """An act on a medium whose tunnel runs waits until that tunnel stopped."""
        tunnel = lanes.insert(RunKind.TUNNEL, TunnelJob(TunnelAction.START, "tunnel-1"))
        lanes.tick()
        uid = lanes.act("tunnel-1", tunnel="tunnel-1").uid
        lanes.tick()
        assert lanes.request(uid).wait_reason is WaitReason.ITEMS_HELD

        lanes.ends(tunnel, 0)
        lanes.tick()
        assert lanes.request(uid).state is RequestState.RUNNING

    def test_an_answer_to_a_match_waits_while_it_is_checked_again(self, lanes: _Lanes) -> None:
        """A check that waits for Plex has no worker: the answer starts none either, until the match is asked again."""
        tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=1, updated_at=1)
        tunnel.advance(Rung.PLEX, 2)
        tunnel.block(BlockReason.PLEX_MATCH, {"match_key": "tmdb:604"}, 3)
        tunnel.resume(4)
        tunnel.advance(Rung.PLEX, 5)
        tunnel.block(BlockReason.PLEX_UNREACHABLE, {}, 6)
        lanes.store.tunnels.save(tunnel)
        act = HandAct(verb=ActVerb.CONFIRM_PLEX, target="tunnel-1", title="Heat", confirmed={}, tunnel_id="tunnel-1")
        uid = lanes.service.ask_act(_ADMIN, act).uid
        lanes.tick()
        assert lanes.request(uid).wait_reason is WaitReason.ITEMS_HELD

        tunnel.resume(7)
        tunnel.advance(Rung.PLEX, 8)
        tunnel.block(BlockReason.PLEX_MATCH, {"match_key": "tmdb:604"}, 9)
        lanes.store.tunnels.save(tunnel)
        lanes.tick()
        assert lanes.request(uid).state is RequestState.RUNNING

    def test_the_tunnels_its_worker_stopped_stay_written_on_it(
        self, lanes: _Lanes, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its worker wrote them after the tick read the act: put back in the queue from that copy, they were lost."""
        uid = lanes.act("tunnel-1", tunnel="tunnel-1").uid
        lanes.tick()
        read_exit = lanes.launcher.exit_code

        def exits_as_it_is_read(pid: int) -> int | None:
            """The worker writes its stops, then exits, between the tick's read of the act and that of its exit."""
            running = lanes.request(uid)
            if running.state is RequestState.RUNNING and not running.hand_act.confirmed.get("stopped"):
                running.stops_also(["tunnel-1"])
                lanes.store.runs.save(running)
            return read_exit(pid)

        monkeypatch.setattr(lanes.launcher, "exit_code", exits_as_it_is_read)
        lanes.ends(uid, HELD_EXIT)
        lanes.tick()

        assert lanes.request(uid).hand_act.confirmed["stopped"] == ["tunnel-1"]

    def test_a_run_waits_for_the_act_that_runs(self, lanes: _Lanes) -> None:
        """No writer starts beside a deletion."""
        lanes.act()
        lanes.tick()
        run = lanes.insert(RunKind.PIPELINE, RunOptions())
        lanes.tick()
        assert lanes.request(run).state is RequestState.QUEUED


class TestOneAct:
    """Several asks, one act; one act, one firing."""

    def test_the_same_act_on_the_same_medium_joins(self, lanes: _Lanes) -> None:
        """The last confirmation of its asker is the one its turn is judged against."""
        first = lanes.act(fingerprint="seen-1")
        second = lanes.act(fingerprint="seen-2")

        assert (second.uid, second.joined) == (first.uid, True)
        assert lanes.request(first.uid).hand_act.confirmed == {"fingerprint": "seen-2"}

    def test_it_survives_a_restart(self, lanes: _Lanes) -> None:
        """The queue is the store's: a supervisor that boots finds it and runs it."""
        uid = lanes.act().uid
        lanes.boot()
        lanes.tick()
        assert lanes.request(uid).state is RequestState.RUNNING
        assert lanes.launcher.started == [uid]

    def test_a_worker_that_vanished_before_it_began_runs_again(self, lanes: _Lanes) -> None:
        """It recorded nothing, so it touched nothing: the act is queued again, not lost."""
        uid = lanes.act().uid
        lanes.tick()
        lanes.ends(uid, None)
        lanes.now += 3600
        lanes.tick()
        assert lanes.request(uid).state in (RequestState.QUEUED, RequestState.RUNNING)
        lanes.tick()
        assert lanes.launcher.started == [uid, uid]

    def test_a_worker_that_vanished_after_it_began_is_never_run_again(self, lanes: _Lanes) -> None:
        """It said it began: interrupted, whatever it had time to do."""
        uid = lanes.act().uid
        lanes.tick()
        assert lanes.store.runs.record_outcome(uid, ActEnd(ActResult.STARTED).to_json())
        lanes.ends(uid, None)
        lanes.now += 3600
        lanes.tick()
        lanes.tick()

        request = lanes.request(uid)
        assert (request.state, request.settlement) == (RequestState.SETTLED, Settlement.INTERRUPTED)
        assert lanes.launcher.started == [uid]

    def test_an_act_held_at_its_turn_waits_again(self, lanes: _Lanes) -> None:
        """Its worker found the folder held: back to the queue, with nothing recorded of it."""
        uid = lanes.act().uid
        lanes.tick()
        with library_folder_lock(_FOLDER, lanes.config.paths.data_dir, timeout=0):
            lanes.ends(uid, HELD_EXIT)
            lanes.tick()
            assert lanes.request(uid).state is RequestState.QUEUED

    def test_an_act_refused_at_its_turn_is_settled_with_its_reason(self, lanes: _Lanes) -> None:
        """The request ends in error and keeps what its worker said."""
        uid = lanes.act().uid
        lanes.tick()
        end = ActEnd(ActResult.REFUSED, "library.folders_changed")
        lanes.store.runs.record_outcome(uid, end.to_json())
        lanes.ends(uid, FAILED_EXIT)
        lanes.tick()

        request = lanes.request(uid)
        assert (request.state, request.settlement) == (RequestState.SETTLED, Settlement.ERROR)
        assert ActEnd.of(request) == end


def test_an_act_asks_the_right_of_what_it_does(lanes: _Lanes) -> None:
    """Queueing is no way round: without ``library.delete`` nothing enters the queue."""
    nobody = Actor.system(
        InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True), account_id=AccountId("account-x"), name="x"
    )
    with pytest.raises(AppForbidden):
        lanes.service.ask_act(nobody, HandAct(ActVerb.DELETE_LIBRARY, "7", "Heat", {}))


def test_one_folder_held_says_nothing_of_the_others(tmp_path: Path) -> None:
    """``is_library_folder_held`` reads one folder's lock, whatever its spelling."""
    assert not is_library_folder_held(_FOLDER, tmp_path)
    with library_folder_lock(_FOLDER, tmp_path, timeout=0):
        assert is_library_folder_held(Path("/disk/FILMS/heat (1995)"), tmp_path)
        assert not is_library_folder_held(Path("/disk/films/Ronin (1998)"), tmp_path)
    assert not is_library_folder_held(_FOLDER, tmp_path)

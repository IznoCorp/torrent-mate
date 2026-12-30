"""Unit tests for the supervisor's TUNNEL lane (K4b P7, DESIGN § 2.3).

The lane admits up to ``pipeline.tunnels.max_parallel`` tunnels, the others waiting ``behind_run``; a
pipeline-lane request waiting stops new tunnel admissions until it has run (O-13 A), and a running
tunnel keeps the pipeline lane from starting (its worker would find the tunnel's lock live). With
``tunnels.enabled`` false the lane admits nothing and the watcher half fires its batch run as today.
One tick at a time over a ``tmp_path`` ``app.db``, a fake launcher and the test's clock.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path

import pytest

from personalscraper.acquire.watcher import WatcherDecision, WatcherInput, WatcherOutput, WatcherState
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import KILLED_EXIT, NOT_RUN_EXIT, PAUSED_EXIT, SETTINGS_EXIT
from personalscraper.app.supervisor.model import (
    LEASE_TTL_S,
    Lane,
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
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import FAILED_START_PATIENCE_S, FAILED_START_WAITS_S, Supervisor
from personalscraper.app.tunnels import steps
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.lock import (
    acquire_tunnel_lock,
    library_folder_lock,
    record_tunnel_wait,
    release_tunnel_lock,
    tunnel_locks_dir_for,
)
from personalscraper.reports.reasons import StepReasonCode
from tests.conftest import LoggedEvents
from tests.unit.app.supervisor.fakes import FakeWatcherHalf, FakeWorkerLauncher

_HOST = "host-a"
_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)


class _Clock:
    """A clock the test moves.

    Attributes:
        now: The epoch it reads.
    """

    def __init__(self, now: float = 1000.0) -> None:
        """Start at *now*.

        Args:
            now: The first epoch.
        """
        self.now = now

    def __call__(self) -> float:
        """Read it.

        Returns:
            The epoch.
        """
        return self.now


class _FireOnce:
    """A decision engine that fires one run, then idles; it records the inputs it saw.

    Attributes:
        seen: The inputs evaluated.
    """

    def __init__(self) -> None:
        """Arm the one fire."""
        self.seen: list[WatcherInput] = []
        self._fired = False

    def evaluate(self, inp: WatcherInput, state: WatcherState) -> WatcherOutput:
        """Fire a ``completion`` run the first time, idle after.

        Args:
            inp: The input.
            state: The state.

        Returns:
            The decision.
        """
        self.seen.append(inp)
        if self._fired:
            return WatcherOutput(decision=WatcherDecision.IDLE, new_state=state)
        self._fired = True
        return WatcherOutput(decision=WatcherDecision.FIRE_RUN, new_state=WatcherState(), run_reason="completion")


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
def clock() -> _Clock:
    """The test's clock.

    Returns:
        A clock at epoch 1000.
    """
    return _Clock()


@pytest.fixture
def launcher() -> FakeWorkerLauncher:
    """A launcher that starts nothing.

    Returns:
        The fake.
    """
    return FakeWorkerLauncher()


def _with_tunnels(config: Config, *, enabled: bool = True, max_parallel: int = 2, watch: bool = False) -> Config:
    """The configuration with the tunnels switched and bounded, and the watcher on or off.

    Args:
        config: The synthetic configuration.
        enabled: ``pipeline.tunnels.enabled``.
        max_parallel: ``pipeline.tunnels.max_parallel``.
        watch: ``watch.enabled``.

    Returns:
        A copy.
    """
    return config.model_copy(
        update={
            "pipeline": PipelineConfig(tunnels=TunnelsConfig(enabled=enabled, max_parallel=max_parallel)),
            "watch": config.watch.model_copy(update={"enabled": watch}),
        }
    )


@pytest.fixture
def tunnels_on(test_config: Config) -> Config:
    """The synthetic configuration with the tunnels on, two at once.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The copy.
    """
    return _with_tunnels(test_config)


def _supervisor(
    store: AppStore,
    config: Config,
    launcher: FakeWorkerLauncher,
    clock: _Clock,
    *,
    pid: int = 100,
    watcher: FakeWatcherHalf | None = None,
    watcher_service: _FireOnce | None = None,
    alive: bool = True,
) -> Supervisor:
    """Build a supervisor over the test's store, fakes and clock; every process id alive, or none.

    Args:
        store: The store.
        config: The configuration.
        launcher: The fake launcher.
        clock: The clock.
        pid: Its process id.
        watcher: The fake watcher half, or ``None``.
        watcher_service: The decision engine, or ``None`` for the real one.
        alive: Whether every process id is alive (else every one is gone).

    Returns:
        The supervisor.
    """
    return Supervisor(
        store=store,
        runs=RunService(store=store, data_dir=config.paths.data_dir, clock=clock),
        system_actor=lambda: _ADMIN,
        event_bus=EventBus(),
        config=config,
        launcher=launcher,
        watcher=watcher,
        watcher_service=watcher_service,
        clock=clock,
        pid=pid,
        host=_HOST,
        pid_alive=lambda _pid: alive,
    )


def _ask_tunnel(store: AppStore, clock: _Clock, tunnel_id: str) -> RunUid:
    """Queue the start of one tunnel, as the arrivals will.

    Args:
        store: The store.
        clock: The clock; moved one second on, so the asks keep their order.
        tunnel_id: The tunnel.

    Returns:
        The request's uid.
    """
    clock.now += 1
    request = RunRequest.ask(
        RunKind.TUNNEL,
        RunTrigger.SYSTEM,
        TunnelJob(TunnelAction.START, tunnel_id),
        AccountId("account-admin"),
        clock.now,
    )
    store.runs.insert(request)
    return request.uid


def _ask_run(store: AppStore, config: Config, clock: _Clock) -> RunUid:
    """Ask a pipeline run from the web.

    Args:
        store: The store.
        config: The configuration.
        clock: The clock; moved one second on.

    Returns:
        The request's uid.
    """
    clock.now += 1
    service = RunService(store=store, data_dir=config.paths.data_dir, clock=clock)
    return service.ask_run(_ADMIN, trigger=RunTrigger.WEB, options=RunOptions()).uid


def _state(store: AppStore, uid: RunUid) -> tuple[RequestState, Settlement | None, WaitReason | None]:
    """Read a request's state, settlement and wait reason.

    Args:
        store: The store.
        uid: The request.

    Returns:
        The triple.
    """
    request = store.runs.get(uid)
    assert request is not None
    return request.state, request.settlement, request.wait_reason


class TestTheLane:
    """A tunnel is a kind of its own, admitted in a lane of its own."""

    def test_a_tunnel_request_is_in_the_tunnel_lane(self) -> None:
        """``RunKind.TUNNEL`` → ``Lane.TUNNEL``, the only kind there."""
        assert RunKind.TUNNEL.lane is Lane.TUNNEL
        assert Lane.TUNNEL.kinds == (RunKind.TUNNEL,)


class TestAdmission:
    """``max_parallel`` tunnels run at once; the others wait their turn, visibly."""

    def test_max_parallel_two_of_four_admitted_two_behind_run(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Four tunnels asked, ``max_parallel`` 2: the two oldest start, the two others wait ``behind_run``."""
        uids = [_ask_tunnel(store, clock, f"tunnel-{n}") for n in range(4)]

        _supervisor(store, tunnels_on, launcher, clock).tick_admission()

        assert launcher.started == uids[:2]
        assert [_state(store, uid)[0] for uid in uids[:2]] == [RequestState.RUNNING] * 2
        assert [_state(store, uid) for uid in uids[2:]] == [(RequestState.QUEUED, None, WaitReason.BEHIND_RUN)] * 2

    @pytest.mark.parametrize("enabled", [True, False], ids=["on", "off"])
    @pytest.mark.parametrize("room", [1, 2, 3, 4])
    def test_what_a_relaunch_answers_is_what_the_next_admission_does(
        self,
        store: AppStore,
        test_config: Config,
        launcher: FakeWorkerLauncher,
        clock: _Clock,
        room: int,
        enabled: bool,
    ) -> None:
        """A journey runs with its re-scrape queued, three wait, one asked twice: the answer names who starts."""
        config = _with_tunnels(test_config, max_parallel=room)
        supervisor = _supervisor(store, config, launcher, clock)
        running = _ask_tunnel(store, clock, "tunnel-0")
        supervisor.tick_admission()
        assert launcher.started == [running]
        asked = [_ask_tunnel(store, clock, f"tunnel-{n}") for n in (0, 1, 1, 2, 3)]
        config.pipeline.tunnels.enabled = enabled
        service = RunService(store=store, data_dir=config.paths.data_dir, clock=clock, tunnels=config.pipeline.tunnels)
        said_to_start = [uid for uid in asked if not service.tunnel_held_back(uid)]
        assert len(said_to_start) == (room - 1 if enabled else 0)

        supervisor.tick_admission()

        assert launcher.started == [running, *said_to_start]

    def test_an_ended_tunnel_lets_the_next_one_in(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """A tunnel worker that exits frees its place: the next tunnel is admitted at the same tick."""
        uids = [_ask_tunnel(store, clock, f"tunnel-{n}") for n in range(3)]
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()

        launcher.exit(uids[0], 0)
        supervisor.tick_admission()

        assert _state(store, uids[0])[:2] == (RequestState.SETTLED, Settlement.SUCCESS)
        assert launcher.started == uids

    def test_a_waiting_pipeline_request_stops_new_tunnels_once_one_ends(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """O-13 A: a pipeline run asked while two tunnels run — when one ends, no third tunnel is admitted."""
        tunnels = [_ask_tunnel(store, clock, f"tunnel-{n}") for n in range(3)]
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        run = _ask_run(store, tunnels_on, clock)

        launcher.exit(tunnels[0], 0)
        supervisor.tick_admission()

        assert launcher.started == tunnels[:2], "a tunnel was admitted while a pipeline request waits"
        assert _state(store, tunnels[2]) == (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)
        assert _state(store, run) == (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)

        launcher.exit(tunnels[1], 0)
        supervisor.tick_admission()

        assert launcher.started == [*tunnels[:2], run], "the pipeline request did not run once the tunnels drained"
        assert _state(store, tunnels[2]) == (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)

        launcher.exit(run, 0)
        supervisor.tick_admission()

        assert launcher.started == [*tunnels[:2], run, tunnels[2]]

    def test_a_running_tunnel_keeps_the_pipeline_lane_from_starting(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """A pipeline run asked while a tunnel runs waits ``behind_run``: its worker would find a tunnel lock live."""
        tunnel = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        run = _ask_run(store, tunnels_on, clock)

        supervisor.tick_admission()

        assert launcher.started == [tunnel]
        assert _state(store, run) == (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)

    def test_a_running_pipeline_request_keeps_tunnels_from_starting(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """A pipeline run admitted first: a tunnel asked after it waits until it ends."""
        run = _ask_run(store, tunnels_on, clock)
        tunnel = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)

        supervisor.tick_admission()

        assert launcher.started == [run]
        assert _state(store, tunnel) == (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)

        launcher.exit(run, 0)
        supervisor.tick_admission()

        assert launcher.started == [run, tunnel]

    def test_a_live_scrape_resolve_keeps_the_tunnels_queued(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """A resolve holding its item: no tunnel starts, the head waits ``items_held``."""
        lock = tunnels_on.paths.data_dir / "locks" / "scrape" / "item.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(str(os.getpid()))
        uid = _ask_tunnel(store, clock, "tunnel-0")

        _supervisor(store, tunnels_on, launcher, clock).tick_admission()

        assert launcher.started == []
        assert _state(store, uid) == (RequestState.QUEUED, None, WaitReason.ITEMS_HELD)

    def test_a_library_folder_held_does_not_keep_a_tunnel_queued(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """A deletion's folder lock stops the batch, not a tunnel: its dispatch waits for the folder itself."""
        uid = _ask_tunnel(store, clock, "tunnel-0")

        with library_folder_lock(Path("/Volumes/Disk1/medias/films/Film (2020)"), tunnels_on.paths.data_dir, timeout=0):
            _supervisor(store, tunnels_on, launcher, clock).tick_admission()

        assert launcher.started == [uid]

    def test_a_pause_keeps_the_tunnels_queued(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """``pipeline.pause`` present: no tunnel starts, the head waits ``paused``."""
        tunnels_on.paths.data_dir.mkdir(parents=True, exist_ok=True)
        (tunnels_on.paths.data_dir / "pipeline.pause").write_text("")
        uid = _ask_tunnel(store, clock, "tunnel-0")

        _supervisor(store, tunnels_on, launcher, clock).tick_admission()

        assert launcher.started == []
        assert _state(store, uid) == (RequestState.QUEUED, None, WaitReason.PAUSED)

    def test_the_acquisition_lane_runs_beside_the_tunnels(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Tunnels at their bound do not hold an acquisition pass back."""
        from personalscraper.app.supervisor.model import AcquisitionJob, JobKind

        tunnels = [_ask_tunnel(store, clock, f"tunnel-{n}") for n in range(2)]
        clock.now += 1
        detect = RunRequest.ask(
            RunKind.ACQUISITION,
            RunTrigger.SYSTEM,
            AcquisitionJob(JobKind.DETECT),
            AccountId("account-admin"),
            clock.now,
        )
        store.runs.insert(detect)

        _supervisor(store, tunnels_on, launcher, clock).tick_admission()

        assert sorted(launcher.started) == sorted([*tunnels, detect.uid])


class TestTheSwitch:
    """``pipeline.tunnels.enabled`` false: production's batch path, untouched."""

    def test_disabled_the_lane_admits_nothing_and_the_watcher_fires_its_batch_run(
        self, store: AppStore, test_config: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Tunnels off: a queued tunnel never starts; the watcher's FIRE_RUN asks a pipeline run that starts."""
        config = _with_tunnels(test_config, enabled=False, watch=True)
        tunnel = _ask_tunnel(store, clock, "tunnel-0")
        watcher = FakeWatcherHalf()
        watcher.inputs = [
            WatcherInput(
                completed_hashes=frozenset({"a" * 40}),
                ingested_hashes=frozenset(),
                triage_skipped_hashes=frozenset(),
                sentinel_present=False,
                pipeline_lock_held=False,
                now=clock.now,
                downloading_count=0,
            )
        ]
        supervisor = _supervisor(store, config, launcher, clock, watcher=watcher, watcher_service=_FireOnce())
        supervisor.tick_admission()

        supervisor.tick_watcher()
        supervisor.tick_admission()

        runs = [request for request in store.runs.running() if request.kind is RunKind.PIPELINE]
        assert [request.trigger for request in runs] == [RunTrigger.COMPLETION]
        assert launcher.started == [runs[0].uid]
        assert _state(store, tunnel)[0] is RequestState.QUEUED

    def test_the_default_config_has_the_tunnels_off(self, test_config: Config) -> None:
        """The shipped default: no tunnel lane until the operator switches it on."""
        assert test_config.pipeline.tunnels.enabled is False


class TestRestart:
    """A tunnel worker outlives its supervisor (K4a P7's lesson): a successor adopts it."""

    def test_a_restarted_supervisor_adopts_a_running_tunnel(
        self,
        store: AppStore,
        tunnels_on: Config,
        launcher: FakeWorkerLauncher,
        clock: _Clock,
        logged_events: LoggedEvents,
    ) -> None:
        """A successor finds a running tunnel with a fresh heartbeat: no second start, it counts toward the bound."""
        uids = [_ask_tunnel(store, clock, f"tunnel-{n}") for n in range(3)]
        _supervisor(store, tunnels_on, launcher, clock, pid=100).tick_admission()
        clock.now += LEASE_TTL_S + 1
        for uid in uids[:2]:
            store.runs.touch_heartbeat(uid, clock.now)
        fresh = FakeWorkerLauncher(first_pid=9000)

        with logged_events() as events:
            _supervisor(store, tunnels_on, fresh, clock, pid=300).tick_admission()

        assert fresh.started == [], "an adopted tunnel was started a second time, or a third went past the bound"
        assert [_state(store, uid)[0] for uid in uids[:2]] == [RequestState.RUNNING] * 2
        adopted = [event["uid"] for event in events if event["event"] == "supervisor.adopted"]
        assert sorted(adopted) == sorted(uids[:2])


def _tunnel_on(store: AppStore, tunnel_id: str, state: TunnelState) -> None:
    """Store a tunnel as its worker left it: running on verify, or ended done, or blocked there.

    Args:
        store: The store.
        tunnel_id: Its id.
        state: ``running``, ``done`` or ``blocked``.
    """
    tunnel = Tunnel(id=TunnelId(tunnel_id), created_at=900, updated_at=900)
    tunnel.advance(Rung.VERIFY, 950)
    if state is TunnelState.DONE:
        tunnel.done(960)
    elif state is TunnelState.BLOCKED:
        tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 960)
    store.tunnels.save(tunnel)


class TestATunnelWorkerThatEnds:
    """A tunnel request settles from its tunnel's state (DESIGN § 2.2, § 2.3): its worker writes no run row."""

    def _adopted(self, store: AppStore, config: Config, clock: _Clock, launcher: FakeWorkerLauncher) -> RunUid:
        """A tunnel request admitted by a supervisor gone since, its worker having beaten once.

        Args:
            store: The store.
            config: The configuration.
            clock: The clock.
            launcher: The first supervisor's launcher.

        Returns:
            The request's uid.
        """
        uid = _ask_tunnel(store, clock, "tunnel-0")
        _supervisor(store, config, launcher, clock, pid=100).tick_admission()
        clock.now += 5
        store.runs.touch_heartbeat(uid, clock.now)
        clock.now += LEASE_TTL_S + 1
        return uid

    @pytest.mark.parametrize("state", [TunnelState.DONE, TunnelState.BLOCKED], ids=["done", "blocked"])
    def test_an_adopted_worker_that_ended_its_tunnel_settles_success(
        self,
        state: TunnelState,
        store: AppStore,
        tunnels_on: Config,
        launcher: FakeWorkerLauncher,
        clock: _Clock,
    ) -> None:
        """Its pid gone after a beat, its tunnel done or blocked: ``success``, the tunnel untouched, nothing restarted.

        Args:
            state: How the worker left its tunnel.
            store: The store.
            tunnels_on: The configuration.
            launcher: The launcher.
            clock: The clock.
        """
        uid = self._adopted(store, tunnels_on, clock, launcher)
        _tunnel_on(store, "tunnel-0", state)
        fresh = FakeWorkerLauncher(first_pid=9000)

        _supervisor(store, tunnels_on, fresh, clock, pid=300, alive=False).tick_admission()

        assert _state(store, uid)[:2] == (RequestState.SETTLED, Settlement.SUCCESS)
        assert fresh.started == []
        tunnel = store.tunnels.get(TunnelId("tunnel-0"))
        assert tunnel is not None and tunnel.state is state

    def test_an_adopted_worker_killed_mid_rung_is_run_again(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Its pid gone after a beat, its tunnel still running: the request is queued and started again."""
        uid = self._adopted(store, tunnels_on, clock, launcher)
        _tunnel_on(store, "tunnel-0", TunnelState.RUNNING)
        fresh = FakeWorkerLauncher(first_pid=9000)

        _supervisor(store, tunnels_on, fresh, clock, pid=300, alive=False).tick_admission()

        assert fresh.started == [uid], "the tunnel was left running with no request to resume it"
        assert _state(store, uid)[0] is RequestState.RUNNING

    def test_a_child_killed_by_a_signal_mid_rung_is_run_again(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """A child of this supervisor killed by a signal, its tunnel still running: started again."""
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        _tunnel_on(store, "tunnel-0", TunnelState.RUNNING)
        launcher.exit(uid, -9)

        supervisor.tick_admission()

        assert launcher.started == [uid, uid]
        assert _state(store, uid)[0] is RequestState.RUNNING

    def test_a_child_that_ended_its_tunnel_settles_success(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Exit 0, the tunnel done: ``success``, as for any request."""
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        _tunnel_on(store, "tunnel-0", TunnelState.DONE)
        launcher.exit(uid, 0)

        supervisor.tick_admission()

        assert _state(store, uid)[:2] == (RequestState.SETTLED, Settlement.SUCCESS)
        assert launcher.started == [uid]


class TestARelaunchWhileItsWorkerCloses:
    """« Relancer » tapped as the block shows, its worker not gone yet."""

    def test_it_runs_once_as_soon_as_that_worker_is_gone(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Not started over the tunnel's lock, not lost with the first request, not run twice for two taps."""
        first = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        _tunnel_on(store, "tunnel-0", TunnelState.BLOCKED)
        service = TunnelService(store=store, event_bus=EventBus(), clock=clock)
        taps = {service.requeue(_ADMIN, TunnelId("tunnel-0")).uid for _ in range(2)}

        supervisor.tick_admission()
        assert launcher.started == [first], "started while the first worker still holds the tunnel"
        launcher.exit(first, 0)
        supervisor.tick_admission()

        assert launcher.started == [first, *taps] and len(taps) == 1
        assert _state(store, first)[:2] == (RequestState.SETTLED, Settlement.SUCCESS)


class TestATunnelWorkerThatNeverStarts:
    """A worker that ends by itself before its work: tried again for an hour, then said, never a queue left for good."""

    @staticmethod
    def _queued(store: AppStore) -> None:
        """Store a tunnel as its arrival left it: queued, on no rung.

        Args:
            store: The store.
        """
        store.tunnels.save(Tunnel(id=TunnelId("tunnel-0"), created_at=900, updated_at=900, info_hash="a" * 40))

    @pytest.mark.parametrize(
        ("code", "said"), [(1, StepReasonCode.NOT_STARTED), (SETTINGS_EXIT, StepReasonCode.SETTINGS_UNREAD)]
    )
    def test_it_is_started_again_for_an_hour_then_blocked_once_with_its_reason(
        self,
        store: AppStore,
        tunnels_on: Config,
        launcher: FakeWorkerLauncher,
        clock: _Clock,
        code: int,
        said: StepReasonCode,
    ) -> None:
        """Each try waits longer than the last; the tunnel then waits for a hand on the step it was due to run."""
        self._queued(store)
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)

        began, tries = clock.now, []
        while clock.now < began + 2 * FAILED_START_PATIENCE_S:
            supervisor.tick_admission()
            if _state(store, uid)[0] is RequestState.RUNNING:
                tries.append(clock.now)
                launcher.exit(uid, code)
            clock.now += 2

        tunnel = store.tunnels.get(TunnelId("tunnel-0"))
        waits = [after - before for before, after in pairwise(tries)]
        assert waits == sorted(waits) and waits[-1] <= FAILED_START_WAITS_S[1] + 2 and len(tries) < 30
        assert FAILED_START_PATIENCE_S <= tries[-1] - began <= FAILED_START_PATIENCE_S + FAILED_START_WAITS_S[1] + 2
        assert _state(store, uid)[:2] == (RequestState.SETTLED, Settlement.ERROR)
        assert tunnel is not None and tunnel.state is TunnelState.BLOCKED
        assert tunnel.block_reason is BlockReason.STEP_ERROR and tunnel.failed_step is Rung.INGEST
        reason = step_reason_kept(tunnel.block_details)
        assert reason is not None and reason.code is said

    def test_one_that_starts_at_the_next_try_loses_nothing(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """The settings were read while they were written: the next worker does the work, and no hand is asked."""
        self._queued(store)
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        launcher.exit(uid, SETTINGS_EXIT)
        supervisor.tick_admission()
        assert _state(store, uid) == (RequestState.QUEUED, None, WaitReason.WORKER_START_FAILED)
        clock.now += 4
        supervisor.tick_admission()
        assert launcher.started == [uid, uid]
        _tunnel_on(store, "tunnel-0", TunnelState.DONE)
        launcher.exit(uid, 0)

        supervisor.tick_admission()

        assert _state(store, uid)[:2] == (RequestState.SETTLED, Settlement.SUCCESS)

    def test_one_waiting_for_its_next_try_lets_the_others_in(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """It takes no place in the lane, whose room is full of the others'."""
        self._queued(store)
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        launcher.exit(uid, SETTINGS_EXIT)
        other = _ask_tunnel(store, clock, "tunnel-c")

        supervisor.tick_admission()

        assert launcher.started == [uid, other]

    def test_one_left_queued_with_no_request_is_asked_again_once(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """An earlier version settled its request over it. One that ended, or that a request will run, is left alone."""
        self._queued(store)
        left = _ask_tunnel(store, clock, "tunnel-0")
        request = store.runs.get(left)
        assert request is not None
        request.abandon(clock.now)
        store.runs.save(request)
        _tunnel_on(store, "tunnel-done", TunnelState.DONE)
        _tunnel_on(store, "tunnel-asked", TunnelState.QUEUED)
        _ask_tunnel(store, clock, "tunnel-asked")
        service = TunnelService(store=store, event_bus=EventBus(), clock=clock)

        assert (service.ask_left_behind(_ADMIN), service.ask_left_behind(_ADMIN)) == (1, 0)

        [asked] = store.runs.open_for_tunnel("tunnel-0")
        assert (asked.uid != left, asked.state) == (True, RequestState.QUEUED)
        assert store.runs.open_for_tunnel("tunnel-done") == ()

    @pytest.mark.parametrize("refused", [False, True], ids=["said", "the-block-fails-first"])
    def test_one_the_system_never_starts_is_said_too(
        self,
        store: AppStore,
        tunnels_on: Config,
        launcher: FakeWorkerLauncher,
        clock: _Clock,
        monkeypatch: pytest.MonkeyPatch,
        refused: bool,
    ) -> None:
        """Tried again for an hour, then blocked; where even the block fails, it is not given up: it is tried again."""
        self._queued(store)
        uid = _ask_tunnel(store, clock, "tunnel-0")
        launcher.fail_with = OSError(errno.EMFILE, "too many open files")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        began, real, failures = clock.now, steps.block_failed_execution, []

        def block(*args: object, **kwargs: object) -> object:
            """Fail once, as the lock's own file cannot be opened either."""
            if refused and not failures:
                failures.append(clock.now)
                raise OSError(errno.EMFILE, "too many open files")
            return real(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(steps, "block_failed_execution", block)
        while clock.now < began + 2 * FAILED_START_PATIENCE_S:
            supervisor.tick_admission()
            tunnel = store.tunnels.get(TunnelId("tunnel-0"))
            assert tunnel is not None
            settled = _state(store, uid)[0] is RequestState.SETTLED
            assert settled is (tunnel.state is TunnelState.BLOCKED), "queued with nothing to start it"
            clock.now += 30

        assert settled and _state(store, uid)[1] is Settlement.ABANDONED
        assert len(failures) == int(refused)


class TestTheLevers:
    """A tunnel worker stopped by a lever (K4b P21): paused at a boundary it waits, killed it is settled."""

    def test_a_worker_paused_at_a_boundary_waits_paused_in_the_queue(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Exit ``PAUSED_EXIT``: back in the queue ``paused``, not started again while the pause stands."""
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        _tunnel_on(store, "tunnel-0", TunnelState.RUNNING)
        tunnels_on.paths.data_dir.mkdir(parents=True, exist_ok=True)
        (tunnels_on.paths.data_dir / "pipeline.pause").write_text("")
        launcher.exit(uid, PAUSED_EXIT)

        supervisor.tick_admission()

        assert launcher.started == [uid]
        assert _state(store, uid) == (RequestState.QUEUED, None, WaitReason.PAUSED)

    def test_a_paused_worker_runs_again_once_resumed(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """The pause lifted, the request waiting ``paused`` is started again: its tunnel climbs on."""
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        _tunnel_on(store, "tunnel-0", TunnelState.RUNNING)
        pause = tunnels_on.paths.data_dir / "pipeline.pause"
        tunnels_on.paths.data_dir.mkdir(parents=True, exist_ok=True)
        pause.write_text("")
        launcher.exit(uid, PAUSED_EXIT)
        supervisor.tick_admission()
        pause.unlink()

        supervisor.tick_admission()

        assert launcher.started == [uid, uid]
        assert _state(store, uid)[0] is RequestState.RUNNING

    def test_a_killed_worker_settles_killed_and_its_tunnel_waits_blocked(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Exit ``KILLED_EXIT``, its tunnel blocked ``step_error``: settled ``killed``, never started again."""
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        _tunnel_on(store, "tunnel-0", TunnelState.BLOCKED)
        launcher.exit(uid, KILLED_EXIT)

        supervisor.tick_admission()

        assert _state(store, uid)[:2] == (RequestState.SETTLED, Settlement.KILLED)
        assert launcher.started == [uid]
        tunnel = store.tunnels.get(TunnelId("tunnel-0"))
        assert tunnel is not None and tunnel.state is TunnelState.BLOCKED

    def test_a_killed_worker_whose_tunnel_is_still_on_its_way_is_queued_again(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Exit ``KILLED_EXIT`` but the block was never written: the request is queued again, the tunnel never lost."""
        uid = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        _tunnel_on(store, "tunnel-0", TunnelState.RUNNING)
        launcher.exit(uid, KILLED_EXIT)

        supervisor.tick_admission()

        assert launcher.started == [uid, uid]
        assert _state(store, uid)[0] is RequestState.RUNNING


class TestTwoRequestsOfOneTunnel:
    """A rescrape queued behind its tunnel's running request waits for it, never started beside it."""

    def test_a_rescrape_behind_its_tunnel_s_running_request_waits(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Room in the lane, but its tunnel runs: the rescrape waits ``behind_run`` (its worker would lose the lock)."""
        started = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        clock.now += 1
        rescrape = RunRequest.ask(
            RunKind.TUNNEL,
            RunTrigger.WEB,
            TunnelJob(TunnelAction.RESCRAPE, "tunnel-0"),
            AccountId("account-admin"),
            clock.now,
        )
        store.runs.insert(rescrape)
        other = _ask_tunnel(store, clock, "tunnel-1")

        supervisor.tick_admission()

        assert launcher.started == [started, other]
        assert _state(store, rescrape.uid) == (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)

        _tunnel_on(store, "tunnel-0", TunnelState.DONE)
        launcher.exit(started, 0)
        launcher.exit(other, 0)
        supervisor.tick_admission()

        assert launcher.started == [started, other, rescrape.uid]


class TestARescrapeBehindARunThatFiled:
    """A rescrape asked while its tunnel's start runs, the start ending ``done``: never ``success`` (P7 review, 3)."""

    def test_the_rescrape_settles_abandoned_not_success(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock
    ) -> None:
        """Answered ``queued`` behind the running start; the start files the medium; the rescrape ran nothing."""
        store.tunnels.save(Tunnel(id=TunnelId("tunnel-0"), created_at=900, updated_at=900, info_hash="a" * 40))
        started = _ask_tunnel(store, clock, "tunnel-0")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        clock.now += 1
        asked = TunnelService(store=store, event_bus=EventBus(), clock=clock).rescrape(_ADMIN, TunnelId("tunnel-0"))
        assert (asked.state, asked.joined) == ("queued", False)

        _tunnel_on(store, "tunnel-0", TunnelState.DONE)
        launcher.exit(started, 0)
        supervisor.tick_admission()
        assert launcher.started == [started, asked.uid]
        launcher.exit(asked.uid, NOT_RUN_EXIT)
        supervisor.tick_admission()

        assert _state(store, started)[:2] == (RequestState.SETTLED, Settlement.SUCCESS)
        assert _state(store, asked.uid)[:2] == (RequestState.SETTLED, Settlement.ABANDONED)


class TestATunnelWaitingOnAHeldFolder:
    """A tunnel refused at a folder another tunnel holds is not started again while it is held (P7 review, 2)."""

    def test_several_ticks_start_no_worker_while_the_folder_is_held(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock, tmp_path: Path
    ) -> None:
        """B's worker lost its folder to A: it waits ``behind_run``, no worker spawned, until A releases the folder."""
        data_dir = tunnels_on.paths.data_dir
        locks = tunnel_locks_dir_for(data_dir)
        show = tmp_path / "staging" / "002-TVSHOWS" / "Show"
        b = _ask_tunnel(store, clock, "tunnel-b")
        supervisor = _supervisor(store, tunnels_on, launcher, clock)
        supervisor.tick_admission()
        data_dir.mkdir(parents=True, exist_ok=True)
        held = acquire_tunnel_lock(show, lambda: False, locks)
        assert held is not None
        try:
            # B's worker found the show's folder held, recorded it and exited LOST_LOCK.
            record_tunnel_wait("tunnel-b", show, locks)
            launcher.exit(b, 3)
            for _ in range(5):
                clock.now += 2
                supervisor.tick_admission()

            assert launcher.started == [b], "a worker was spawned for a tunnel whose folder is held"
            assert _state(store, b) == (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)
        finally:
            release_tunnel_lock(held)

        supervisor.tick_admission()

        assert launcher.started == [b, b]

    def test_a_tunnel_waiting_on_a_held_folder_lets_the_next_one_in(
        self, store: AppStore, tunnels_on: Config, launcher: FakeWorkerLauncher, clock: _Clock, tmp_path: Path
    ) -> None:
        """The waiting tunnel does not take a place in the lane: the tunnel behind it starts."""
        data_dir = tunnels_on.paths.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        locks = tunnel_locks_dir_for(data_dir)
        show = tmp_path / "Show"
        held = acquire_tunnel_lock(show, lambda: False, locks)
        assert held is not None
        try:
            record_tunnel_wait("tunnel-b", show, locks)
            waiting = _ask_tunnel(store, clock, "tunnel-b")
            other = _ask_tunnel(store, clock, "tunnel-c")

            _supervisor(store, tunnels_on, launcher, clock).tick_admission()

            assert launcher.started == [other]
            assert _state(store, waiting) == (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)
        finally:
            release_tunnel_lock(held)

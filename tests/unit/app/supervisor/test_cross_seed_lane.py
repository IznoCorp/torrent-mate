"""Unit tests for the supervisor's CROSS_SEED lane (K6 P4, DESIGN § 2.5) and the request that fills it.

The lane runs one request at a time, a hand search first, then a completion, then the sweep's, the
oldest first within each; it takes no lock and does not pause, and it delays no other lane. Two asks
of one hash and one tracker are one request, which keeps the higher of their ranks. Nothing asks that
kind yet: the tests ask through the service's one enqueue. One tick at a time over a ``tmp_path``
``app.db``, a fake launcher and the test's clock.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    CrossSeedJob,
    JobKind,
    Lane,
    RequestState,
    RunKind,
    RunOptions,
    RunRequest,
    RunRequestStateError,
    RunTrigger,
    ScheduledJob,
    TunnelAction,
    TunnelJob,
    WaitReason,
)
from personalscraper.app.supervisor.service import RunAsked, RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig
from personalscraper.core.event_bus import EventBus
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

_WAITING = (RequestState.QUEUED, WaitReason.BEHIND_RUN)


class _Clock:
    """A clock the test moves.

    Attributes:
        now: The epoch it reads.
    """

    def __init__(self) -> None:
        """Start at epoch 1000."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Read it.

        Returns:
            The epoch.
        """
        return self.now


class _Lanes:
    """One supervisor over a fake launcher, and the service the asks go through.

    Attributes:
        store: The ``app.db``.
        config: The configuration, the tunnels on.
        clock: The clock.
        launcher: The fake launcher.
        service: The run service.
        supervisor: The supervisor under test.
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
        self.clock = _Clock()
        self.launcher = FakeWorkerLauncher()
        self.service = RunService(store=store, data_dir=self.config.paths.data_dir, clock=self.clock)
        self.supervisor = Supervisor(
            store=store,
            runs=self.service,
            system_actor=lambda: _ADMIN,
            event_bus=EventBus(),
            config=self.config,
            launcher=self.launcher,
            clock=self.clock,
            pid=100,
            host="host-a",
            pid_alive=lambda _pid: True,
        )

    def cross_seed(
        self,
        info_hash: str,
        tracker: str | None = None,
        *,
        by_hand: bool = False,
        trigger: RunTrigger = RunTrigger.SCHEDULE,
    ) -> RunAsked:
        """Ask one cross-seed check, through the service's one enqueue.

        Args:
            info_hash: The origin's hash.
            tracker: The tracker asked; ``None`` for every one.
            by_hand: Whether a person asks it.
            trigger: What the ask comes from.

        Returns:
            The answer.
        """
        self.clock.now += 1
        request = RunRequest.ask(
            RunKind.CROSS_SEED,
            trigger,
            CrossSeedJob(info_hash, tracker, by_hand),
            _ADMIN.account_id,
            self.clock.now,
        )
        return self.service._ask(request)

    def insert(self, kind: RunKind, work: AcquisitionJob | TunnelJob) -> RunUid:
        """Queue one request of another lane.

        Args:
            kind: Its kind.
            work: What it asks.

        Returns:
            The request's uid.
        """
        self.clock.now += 1
        request = RunRequest.ask(kind, RunTrigger.SYSTEM, work, _ADMIN.account_id, self.clock.now)
        self.store.runs.insert(request)
        return request.uid

    def tick(self) -> None:
        """One admission tick."""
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

    def state(self, uid: RunUid) -> tuple[RequestState, WaitReason | None]:
        """Read a request's state and wait reason.

        Args:
            uid: The request.

        Returns:
            The pair.
        """
        request = self.request(uid)
        return request.state, request.wait_reason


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


class TestTheKind:
    """The codes, the lane and what the request carries."""

    def test_the_values_are_the_stored_codes(self) -> None:
        """The codes the base and the events carry."""
        assert (RunKind.CROSS_SEED.value, Lane.CROSS_SEED.value) == ("cross_seed", "cross_seed")
        assert WaitReason.QUOTA_SPENT.value == "quota_spent"

    def test_the_kind_has_a_lane_of_its_own(self) -> None:
        """No other kind shares it."""
        assert RunKind.CROSS_SEED.lane is Lane.CROSS_SEED
        assert Lane.CROSS_SEED.kinds == (RunKind.CROSS_SEED,)

    @pytest.mark.parametrize(("tracker", "by_hand"), [("c411", True), (None, False)])
    def test_the_job_survives_the_store(self, lanes: _Lanes, tracker: str | None, by_hand: bool) -> None:
        """Hash, tracker and ``by_hand`` are read back as asked."""
        uid = lanes.cross_seed("aaaa", tracker, by_hand=by_hand).uid

        assert lanes.request(uid).cross_seed_job == CrossSeedJob("aaaa", tracker, by_hand)

    def test_it_carries_a_cross_seed_job_only(self) -> None:
        """Neither another job on it, nor its job on another kind."""
        with pytest.raises(ValueError, match="cannot carry"):
            RunRequest.ask(RunKind.CROSS_SEED, RunTrigger.WEB, RunOptions(), _ADMIN.account_id, 1.0)
        with pytest.raises(ValueError, match="cannot carry"):
            RunRequest.ask(RunKind.JOB, RunTrigger.WEB, CrossSeedJob("aaaa", None, False), _ADMIN.account_id, 1.0)

    def test_another_request_has_no_cross_seed_job(self) -> None:
        """Reading it there is a programming error."""
        request = RunRequest.ask(RunKind.JOB, RunTrigger.WEB, ScheduledJob("seed-sweep"), _ADMIN.account_id, 1.0)

        with pytest.raises(RunRequestStateError):
            _ = request.cross_seed_job


class TestJoining:
    """Two asks join when hash and tracker are equal."""

    @pytest.mark.parametrize("tracker", ["c411", None])
    def test_the_same_hash_and_tracker_join(self, lanes: _Lanes, tracker: str | None) -> None:
        """Whatever asked the second."""
        first = lanes.cross_seed("aaaa", tracker, trigger=RunTrigger.COMPLETION)
        second = lanes.cross_seed("aaaa", tracker)

        assert (second.uid, second.joined) == (first.uid, True)
        assert len(lanes.store.runs.queued(Lane.CROSS_SEED)) == 1

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (("aaaa", None), ("aaaa", "c411")),
            (("aaaa", "c411"), ("aaaa", None)),
            (("aaaa", "c411"), ("aaaa", "v3x")),
            (("aaaa", "c411"), ("bbbb", "c411")),
        ],
    )
    def test_another_hash_or_tracker_is_another_request(
        self, lanes: _Lanes, first: tuple[str, str | None], second: tuple[str, str | None]
    ) -> None:
        """An ask for every tracker does not join an ask for one, nor the reverse."""
        one = lanes.cross_seed(*first)
        two = lanes.cross_seed(*second)

        assert two.joined is False
        assert two.uid != one.uid

    def test_a_running_request_absorbs_nothing(self, lanes: _Lanes) -> None:
        """What it works on was read when it started."""
        first = lanes.cross_seed("aaaa")
        lanes.tick()

        second = lanes.cross_seed("aaaa", by_hand=True)

        assert second.joined is False
        assert lanes.request(first.uid).cross_seed_job.by_hand is False

    def test_a_hand_ask_joining_the_sweeps_is_by_hand(self, lanes: _Lanes) -> None:
        """The one request left is the person's: it is not lost behind the schedule's."""
        swept = lanes.cross_seed("aaaa", "c411")

        hand = lanes.cross_seed("aaaa", "c411", by_hand=True, trigger=RunTrigger.WEB)

        assert hand.uid == swept.uid
        request = lanes.request(swept.uid)
        assert (request.cross_seed_job.by_hand, request.trigger) == (True, RunTrigger.WEB)

    def test_a_completion_joining_the_sweeps_is_a_completion(self, lanes: _Lanes) -> None:
        """It takes the completion's place in the lane."""
        swept = lanes.cross_seed("aaaa")

        lanes.cross_seed("aaaa", trigger=RunTrigger.COMPLETION)

        assert lanes.request(swept.uid).trigger is RunTrigger.COMPLETION

    def test_a_lesser_ask_lowers_nothing(self, lanes: _Lanes) -> None:
        """A sweep's ask joining a hand one leaves it a hand one."""
        hand = lanes.cross_seed("aaaa", by_hand=True, trigger=RunTrigger.WEB)

        lanes.cross_seed("aaaa")

        request = lanes.request(hand.uid)
        assert (request.cross_seed_job.by_hand, request.trigger) == (True, RunTrigger.WEB)


class TestTheHead:
    """One at a time: hand, completion, schedule, then the oldest."""

    def test_a_hand_ask_passes_before_three_older_sweep_asks(self, lanes: _Lanes) -> None:
        """And the three wait."""
        swept = [lanes.cross_seed(info_hash).uid for info_hash in ("aaaa", "bbbb", "cccc")]
        hand = lanes.cross_seed("dddd", by_hand=True, trigger=RunTrigger.WEB).uid

        lanes.tick()

        assert lanes.launcher.started == [hand]
        assert [lanes.request(uid).state for uid in swept] == [RequestState.QUEUED] * 3

    def test_hand_then_completion_then_schedule_oldest_first(self, lanes: _Lanes) -> None:
        """The whole order, one admission at a time."""
        sweep_old = lanes.cross_seed("aaaa").uid
        completion_old = lanes.cross_seed("bbbb", trigger=RunTrigger.COMPLETION).uid
        sweep_new = lanes.cross_seed("cccc").uid
        completion_new = lanes.cross_seed("dddd", trigger=RunTrigger.COMPLETION).uid
        hand_old = lanes.cross_seed("eeee", by_hand=True, trigger=RunTrigger.WEB).uid
        hand_new = lanes.cross_seed("ffff", by_hand=True, trigger=RunTrigger.WEB).uid

        for done in range(6):
            lanes.tick()
            assert len(lanes.launcher.started) == done + 1
            lanes.launcher.exit(lanes.launcher.started[-1], 0)

        assert lanes.launcher.started == [hand_old, hand_new, completion_old, completion_new, sweep_old, sweep_new]

    def test_a_second_waits_behind_the_one_running(self, lanes: _Lanes) -> None:
        """The lane's room is one."""
        first = lanes.cross_seed("aaaa").uid
        second = lanes.cross_seed("bbbb").uid

        lanes.tick()

        assert lanes.launcher.started == [first]
        assert lanes.state(second) == _WAITING


class TestBesideTheOtherLanes:
    """It takes no lock, does not pause, and delays nobody."""

    def test_a_running_cross_seed_delays_no_other_request(self, lanes: _Lanes) -> None:
        """Pipeline, acquisition and job start beside it; then the tunnel."""
        cross_seed = lanes.cross_seed("aaaa").uid
        lanes.tick()
        lanes.clock.now += 1
        pipeline = lanes.service.ask_run(_ADMIN, trigger=RunTrigger.WEB, options=RunOptions()).uid
        acquisition = lanes.insert(RunKind.ACQUISITION, AcquisitionJob(JobKind.DETECT))
        job = lanes.service.ask_job(_ADMIN, ScheduledJob("seed-sweep")).uid

        lanes.tick()

        assert lanes.launcher.started == [cross_seed, pipeline, acquisition, job]

        lanes.launcher.exit(pipeline, 0)
        tunnel = lanes.insert(RunKind.TUNNEL, TunnelJob(TunnelAction.START, "tunnel-1"))
        lanes.tick()

        assert lanes.launcher.started[-1] == tunnel
        assert lanes.request(cross_seed).state is RequestState.RUNNING

    @pytest.mark.parametrize("stopper", ["pipeline.pause", "pipeline.lock"])
    def test_neither_the_pause_nor_the_lock_stops_it(self, lanes: _Lanes, stopper: str) -> None:
        """It neither pauses nor takes ``pipeline.lock``."""
        (lanes.config.paths.data_dir / stopper).write_text("1")
        uid = lanes.cross_seed("aaaa").uid

        lanes.tick()

        assert lanes.launcher.started == [uid]

    @pytest.mark.parametrize("busy", ["pipeline", "tunnel"])
    def test_neither_a_run_nor_a_tunnel_delays_it(self, lanes: _Lanes, busy: str) -> None:
        """The two lanes that exclude each other exclude not this one."""
        if busy == "pipeline":
            lanes.service.ask_run(_ADMIN, trigger=RunTrigger.WEB, options=RunOptions())
        else:
            lanes.insert(RunKind.TUNNEL, TunnelJob(TunnelAction.START, "tunnel-1"))
        lanes.tick()
        uid = lanes.cross_seed("aaaa").uid

        lanes.tick()

        assert lanes.launcher.started[-1] == uid

    def test_the_queue_view_does_not_show_it(self, lanes: _Lanes) -> None:
        """Running or waiting, it appears in neither half of the view."""
        lanes.cross_seed("aaaa")
        lanes.cross_seed("bbbb")
        lanes.tick()

        view = lanes.service.queue_view()

        assert (view.running, view.queued, view.acquisition_running, view.acquisition_queued) == (None, (), None, ())

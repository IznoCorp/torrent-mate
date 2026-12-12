"""Unit tests for the supervisor's CROSS_SEED lane (K6 P4, DESIGN § 2.5) and the request that fills it.

The lane runs one request at a time, a hand search first, then a completion, then the sweep's, the
oldest first within each; it takes no lock and does not pause, and it delays no other lane. Two asks
of one hash and one tracker are one request, which keeps the higher of their ranks. While the day's
searches are spent nothing starts, and the requests wait ``quota_spent`` (K6 P10). The lane's tests ask
through the service's one enqueue; ``ask_cross_seed`` has its own. One tick at a time over a ``tmp_path``
``app.db``, a fake launcher and the test's clock.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS
from personalscraper.app.errors import AppForbidden
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import QUOTA_SPENT_EXIT
from personalscraper.app.supervisor.model import (
    STALE_AFTER_S,
    AcquisitionJob,
    CrossSeedAct,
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
    Settlement,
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


def _job(act: CrossSeedAct, info_hash: str = "aaaa", tracker: str = "c411") -> CrossSeedJob:
    """A job of one pair for *act*, with what that act carries.

    Args:
        act: What is asked.
        info_hash: The origin's hash.
        tracker: The tracker.

    Returns:
        The job.
    """
    if act in (CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT):
        return CrossSeedJob(info_hash, tracker, True, act, sheet_digest="digest-1", asked_by="account-admin")
    return CrossSeedJob(info_hash, tracker, False, act)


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
        quota_spent: What the supervisor reads of the day's searches.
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
        self.clock = _Clock()
        self.launcher = FakeWorkerLauncher()
        self.service = RunService(store=store, data_dir=self.config.paths.data_dir, clock=self.clock)
        self.quota_spent = False
        self.gone: set[int] = set()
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
            pid_alive=lambda pid: pid not in self.gone,
        )
        self.supervisor.attach_cross_seed_quota(lambda: self.quota_spent)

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

    def ask(self, job: CrossSeedJob, *, trigger: RunTrigger = RunTrigger.WEB) -> RunAsked:
        """Ask one job as it is, through the service's one enqueue.

        Args:
            job: What is asked.
            trigger: What the ask comes from.

        Returns:
            The answer.
        """
        self.clock.now += 1
        request = RunRequest.ask(RunKind.CROSS_SEED, trigger, job, _ADMIN.account_id, self.clock.now)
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


class TestTheAct:
    """What a request asks of the pair: a search, a publication, a draft or a follow-up (K7 DESIGN § 2.8)."""

    @pytest.mark.parametrize("act", list(CrossSeedAct))
    def test_the_act_and_what_it_carries_survive_the_store(self, lanes: _Lanes, act: CrossSeedAct) -> None:
        """The digest and the account of a publication are read back as asked."""
        uid = lanes.ask(_job(act)).uid

        assert lanes.request(uid).cross_seed_job == _job(act)
        assert lanes.request(uid).cross_seed_job.act is act

    def test_a_request_written_before_the_act_is_read_as_a_search_and_still_joined(self, lanes: _Lanes) -> None:
        """What the queue holds at the deploy."""
        old = RunRequest(
            uid=RunUid("before-the-act"),
            kind=RunKind.CROSS_SEED,
            trigger=RunTrigger.COMPLETION,
            options_json='{"by_hand": false, "info_hash": "aaaa", "tracker": "c411"}',
            asked_by=_ADMIN.account_id,
            asked_at=1.0,
        )
        lanes.store.runs.insert(old)

        job = lanes.request(old.uid).cross_seed_job
        assert (job.act, job.sheet_digest, job.asked_by) == (CrossSeedAct.SEARCH, None, None)

        searched = lanes.ask(_job(CrossSeedAct.SEARCH))
        assert (searched.uid, searched.joined) == (old.uid, True)

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (CrossSeedAct.SEARCH, CrossSeedAct.UPLOAD),
            (CrossSeedAct.UPLOAD, CrossSeedAct.SEARCH),
            (CrossSeedAct.SEARCH, CrossSeedAct.DRAFT),
            (CrossSeedAct.DRAFT, CrossSeedAct.SEARCH),
            (CrossSeedAct.SEARCH, CrossSeedAct.FOLLOW),
            (CrossSeedAct.FOLLOW, CrossSeedAct.SEARCH),
            (CrossSeedAct.FOLLOW, CrossSeedAct.UPLOAD),
            (CrossSeedAct.UPLOAD, CrossSeedAct.FOLLOW),
            (CrossSeedAct.UPLOAD, CrossSeedAct.UPLOAD),
            (CrossSeedAct.DRAFT, CrossSeedAct.DRAFT),
            (CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT),
        ],
    )
    def test_an_ask_joins_no_other_act_and_a_publication_or_a_draft_joins_nothing(
        self, lanes: _Lanes, first: CrossSeedAct, second: CrossSeedAct
    ) -> None:
        """Else a publication would vanish into a search of its pair (F5)."""
        one = lanes.ask(_job(first))
        two = lanes.ask(_job(second))

        assert two.joined is False
        assert [lanes.request(uid).cross_seed_job.act for uid in (one.uid, two.uid)] == [first, second]
        assert len(lanes.store.runs.queued(Lane.CROSS_SEED)) == 2

    @pytest.mark.parametrize(
        ("asked", "queued"),
        [
            (CrossSeedAct.SEARCH, CrossSeedAct.UPLOAD),
            (CrossSeedAct.SEARCH, CrossSeedAct.FOLLOW),
            (CrossSeedAct.FOLLOW, CrossSeedAct.SEARCH),
            (CrossSeedAct.UPLOAD, CrossSeedAct.UPLOAD),
        ],
    )
    def test_the_rule_itself_compares_the_act(self, asked: CrossSeedAct, queued: CrossSeedAct) -> None:
        """The queue's read only narrows the rows the rule is asked about."""
        ask, waiting = (
            RunRequest.ask(RunKind.CROSS_SEED, RunTrigger.WEB, _job(act), _ADMIN.account_id, 1.0)
            for act in (asked, queued)
        )

        assert ask.joins(waiting) is False

    def test_a_queued_search_is_found_past_an_older_publication_of_the_pair(self, lanes: _Lanes) -> None:
        """The queue is read by act: an older request of another act hides nothing."""
        lanes.ask(_job(CrossSeedAct.UPLOAD))
        search = lanes.ask(_job(CrossSeedAct.SEARCH))

        again = lanes.ask(_job(CrossSeedAct.SEARCH))

        assert (again.uid, again.joined) == (search.uid, True)

    def test_two_follow_ups_of_a_pair_are_one(self, lanes: _Lanes) -> None:
        """The hourly job asks again while the first still waits."""
        first = lanes.ask(_job(CrossSeedAct.FOLLOW), trigger=RunTrigger.SCHEDULE)

        second = lanes.ask(_job(CrossSeedAct.FOLLOW), trigger=RunTrigger.SCHEDULE)

        assert (second.uid, second.joined) == (first.uid, True)

    @pytest.mark.parametrize("act", [CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT])
    @pytest.mark.parametrize("by_hand", [True, False])
    def test_a_publication_passes_before_an_older_sweeps_request(
        self, lanes: _Lanes, act: CrossSeedAct, by_hand: bool
    ) -> None:
        """It stands with the hand searches, whatever its asker says: a person always confirmed it."""
        swept = lanes.cross_seed("bbbb")
        asked = lanes.ask(replace(_job(act), by_hand=by_hand))

        lanes.tick()

        assert lanes.launcher.started == [asked.uid]
        assert lanes.request(swept.uid).state is RequestState.QUEUED

    @pytest.mark.parametrize("act", [CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT])
    def test_a_publication_stands_with_the_hand_searches_oldest_first(self, lanes: _Lanes, act: CrossSeedAct) -> None:
        """A hand search asked before it keeps its place."""
        hand = lanes.cross_seed("bbbb", by_hand=True, trigger=RunTrigger.WEB)
        lanes.ask(_job(act))

        lanes.tick()

        assert lanes.launcher.started == [hand.uid]

    @pytest.mark.parametrize("act", [CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT])
    @pytest.mark.parametrize(
        ("tracker", "digest", "account"),
        [(None, "digest-1", "account-admin"), ("c411", None, "account-admin"), ("c411", "digest-1", None)],
    )
    def test_a_publication_names_its_tracker_its_sheet_and_its_account(
        self, act: CrossSeedAct, tracker: str | None, digest: str | None, account: str | None
    ) -> None:
        """No worker is started on a publication it could not run."""
        with pytest.raises(ValueError, match="needs"):
            CrossSeedJob("aaaa", tracker, True, act, sheet_digest=digest, asked_by=account)

    def test_a_follow_up_names_its_tracker(self) -> None:
        """It reads one tracker's list."""
        with pytest.raises(ValueError, match="needs"):
            CrossSeedJob("aaaa", None, False, CrossSeedAct.FOLLOW)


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


class TestTheQuota:
    """With the day's searches spent the lane starts nothing, and its requests say why."""

    def test_every_request_waits_quota_spent_and_starts_once_it_reopens(self, lanes: _Lanes) -> None:
        """The next day the head starts; the one behind it then waits behind it."""
        lanes.quota_spent = True
        first = lanes.cross_seed("aaaa", trigger=RunTrigger.COMPLETION).uid
        second = lanes.cross_seed("bbbb", trigger=RunTrigger.COMPLETION).uid

        lanes.tick()

        assert lanes.launcher.started == []
        spent = (RequestState.QUEUED, WaitReason.QUOTA_SPENT)
        assert (lanes.state(first), lanes.state(second)) == (spent, spent)

        lanes.quota_spent = False
        lanes.tick()

        assert lanes.launcher.started == [first]
        assert lanes.state(second) == _WAITING

    def test_no_other_lane_waits_on_it(self, lanes: _Lanes) -> None:
        """The quota is the cross-seed's alone."""
        lanes.quota_spent = True
        lanes.cross_seed("aaaa")
        pipeline = lanes.service.ask_run(_ADMIN, trigger=RunTrigger.WEB, options=RunOptions()).uid

        lanes.tick()

        assert lanes.launcher.started == [pipeline]

    def test_a_worker_that_found_it_spent_goes_back_to_the_queue(self, lanes: _Lanes) -> None:
        """Another process took the last search between the admission and the worker's claim."""
        uid = lanes.cross_seed("aaaa", trigger=RunTrigger.COMPLETION).uid
        lanes.tick()
        lanes.launcher.exit(uid, QUOTA_SPENT_EXIT)
        lanes.quota_spent = True

        lanes.tick()

        assert lanes.state(uid) == (RequestState.QUEUED, WaitReason.QUOTA_SPENT)

        lanes.quota_spent = False
        lanes.tick()

        assert lanes.launcher.started == [uid, uid]


class TestADeadWorker:
    """A worker gone without an exit code ran what it ran: settled, never run again by itself."""

    def test_its_request_is_settled_and_the_next_one_starts(self, lanes: _Lanes) -> None:
        """No ``pipeline_run`` row tells how it ended: ``interrupted``."""
        first = lanes.cross_seed("aaaa").uid
        second = lanes.cross_seed("bbbb").uid
        lanes.tick()
        lanes.gone.add(lanes.launcher.pid_of(first))

        lanes.tick()

        assert lanes.request(first).settlement is Settlement.INTERRUPTED
        assert lanes.launcher.started == [first, second]

    @pytest.mark.parametrize("act", [CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT])
    @pytest.mark.parametrize("death", ["signal", "gone", "silent"])
    def test_a_publication_is_settled_and_never_queued_again(
        self, lanes: _Lanes, act: CrossSeedAct, death: str
    ) -> None:
        """It may have sent: a second worker could send a second time."""
        uid = lanes.ask(_job(act)).uid
        lanes.tick()
        if death == "signal":
            lanes.launcher.exit(uid, -9)
        elif death == "gone":
            lanes.gone.add(lanes.launcher.pid_of(uid))
        else:
            lanes.clock.now += STALE_AFTER_S + 1

        lanes.tick()
        lanes.tick()

        assert lanes.request(uid).state is RequestState.SETTLED
        assert lanes.launcher.started == [uid]


class TestAskCrossSeed:
    """The public way in."""

    def test_it_queues_the_hash_in_lower_case(self, lanes: _Lanes) -> None:
        """The join compares hashes as given: one case for every asker."""
        job = CrossSeedJob("AAaa", None, False)
        asked = lanes.service.ask_cross_seed(_ADMIN, job, trigger=RunTrigger.COMPLETION)
        again = lanes.service.ask_cross_seed(_ADMIN, CrossSeedJob("aaaa", None, False), trigger=RunTrigger.CLI)

        request = lanes.request(asked.uid)
        assert (request.kind, request.trigger) == (RunKind.CROSS_SEED, RunTrigger.COMPLETION)
        assert request.cross_seed_job == CrossSeedJob("aaaa", None, False)
        assert (again.uid, again.joined) == (asked.uid, True)

    def test_a_read_only_instance_queues_nothing(self, lanes: _Lanes) -> None:
        """``searchCrossSeed`` is a write."""
        actor = Actor.system(
            InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True), account_id=AccountId("account-admin"), name="a"
        )

        with pytest.raises(AppForbidden):
            lanes.service.ask_cross_seed(actor, CrossSeedJob("aaaa", None, False), trigger=RunTrigger.COMPLETION)

        assert lanes.store.runs.queued() == ()

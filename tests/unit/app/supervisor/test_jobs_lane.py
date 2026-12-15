"""Unit tests for the supervisor's JOBS lane (K8 P9, DESIGN § 2.2 and § 2.4) and the two asks that fill it.

The lane runs two requests at once, at most one heavy job, never two identical ones; it neither
pauses nor takes a lock, and neither the tunnels nor the pipeline stop it. A ``maintenance`` request
follows the pipeline lane's rules. One tick at a time over a ``tmp_path`` ``app.db``, a fake launcher
and the test's clock.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.errors import AppForbidden, AppValidationError
from personalscraper.app.maintenance.registry import REGISTRY, MaintenanceAction
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    STALE_AFTER_S,
    MaintenanceJob,
    RequestState,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    ScheduledJob,
    Settlement,
    TunnelAction,
    TunnelJob,
    WaitReason,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig
from personalscraper.core.event_bus import EventBus
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)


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
        alive: Whether every process id is alive.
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
        self.alive = True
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
            pid_alive=lambda _pid: self.alive,
        )

    def job(self, name: str) -> RunUid:
        """Ask one scheduled job.

        Args:
            name: The job's id.

        Returns:
            The request's uid.
        """
        self.clock.now += 1
        return self.service.ask_job(_ADMIN, ScheduledJob(name)).uid

    def action(self, name: str, *, dry_run: bool) -> RunUid:
        """Ask one maintenance action.

        Args:
            name: The action's id.
            dry_run: The mode.

        Returns:
            The request's uid.
        """
        self.clock.now += 1
        return self.service.ask_maintenance(_ADMIN, _action(name), dry_run=dry_run).uid

    def tunnel(self, tunnel_id: str) -> RunUid:
        """Queue the start of one tunnel.

        Args:
            tunnel_id: The tunnel.

        Returns:
            The request's uid.
        """
        self.clock.now += 1
        request = RunRequest.ask(
            RunKind.TUNNEL,
            RunTrigger.SYSTEM,
            TunnelJob(TunnelAction.START, tunnel_id),
            _ADMIN.account_id,
            self.clock.now,
        )
        self.store.runs.insert(request)
        return request.uid

    def run(self) -> RunUid:
        """Ask a pipeline run.

        Returns:
            The request's uid.
        """
        self.clock.now += 1
        return self.service.ask_run(_ADMIN, trigger=RunTrigger.WEB, options=RunOptions()).uid

    def tick(self) -> None:
        """One admission tick."""
        self.supervisor.tick_admission()

    def state(self, uid: RunUid) -> tuple[RequestState, Settlement | None, WaitReason | None]:
        """Read a request's state, settlement and wait reason.

        Args:
            uid: The request.

        Returns:
            The triple.
        """
        request = self.store.runs.get(uid)
        assert request is not None
        return request.state, request.settlement, request.wait_reason


def _action(name: str) -> MaintenanceAction:
    """The registry's action *name*.

    Args:
        name: Its id.

    Returns:
        The action.
    """
    return next(action for action in REGISTRY if action.id == name)


_RUNNING = (RequestState.RUNNING, None, None)
_WAITING = (RequestState.QUEUED, None, WaitReason.BEHIND_RUN)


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


class TestRoom:
    """Two requests at once, at most one heavy, never two identical ones."""

    def test_two_light_jobs_run_together_a_third_waits(self, lanes: _Lanes) -> None:
        """The lane has room for two."""
        first, second, third = lanes.job("seed-sweep"), lanes.job("health-check"), lanes.job("suggestions-refresh")

        lanes.tick()

        assert lanes.launcher.started == [first, second]
        assert lanes.state(third) == _WAITING

        lanes.launcher.exit(first, 0)
        lanes.tick()

        assert lanes.state(first)[:2] == (RequestState.SETTLED, Settlement.SUCCESS)
        assert lanes.launcher.started == [first, second, third]

    @pytest.mark.parametrize(
        ("running", "waiting"),
        [("index-full", "index-enrich"), ("index-enrich", "backfill-ids"), ("backfill-ids", "index-full")],
    )
    def test_two_heavy_jobs_never_run_together(self, lanes: _Lanes, running: str, waiting: str) -> None:
        """Two index writers never meet: the second heavy job waits, the lane's other place free."""
        first, second = lanes.job(running), lanes.job(waiting)

        lanes.tick()
        lanes.tick()

        assert lanes.launcher.started == [first]
        assert lanes.state(second) == _WAITING

        lanes.launcher.exit(first, 0)
        lanes.tick()

        assert lanes.launcher.started == [first, second]

    def test_a_light_job_passes_a_waiting_heavy_one(self, lanes: _Lanes) -> None:
        """A long index never delays the hourly passes."""
        heavy, other_heavy, light = lanes.job("index-full"), lanes.job("backfill-ids"), lanes.job("seed-sweep")

        lanes.tick()

        assert lanes.launcher.started == [heavy, light]
        assert lanes.state(other_heavy) == _WAITING

    def test_a_second_of_a_running_job_waits(self, lanes: _Lanes) -> None:
        """The same job asked while it runs is queued, and starts once the first ended."""
        first = lanes.job("seed-sweep")
        lanes.tick()
        second = lanes.job("seed-sweep")

        lanes.tick()

        assert second != first
        assert lanes.launcher.started == [first]
        assert lanes.state(second) == _WAITING

        lanes.launcher.exit(first, 0)
        lanes.tick()

        assert lanes.launcher.started == [first, second]

    def test_a_second_of_a_running_action_waits_its_other_mode_does_not(self, lanes: _Lanes) -> None:
        """An identical action is the same action in the same mode."""
        first = lanes.action("library-gc", dry_run=True)
        lanes.tick()
        again = lanes.action("library-gc", dry_run=True)
        other = lanes.action("library-clean", dry_run=True)

        lanes.tick()

        assert lanes.launcher.started == [first, other]
        assert lanes.state(again) == _WAITING


class TestNothingStopsTheLane:
    """No pause, no lock, and neither the pipeline nor the tunnels stop it."""

    def test_a_paused_pipeline_and_a_held_lock_do_not_stop_jobs(self, lanes: _Lanes) -> None:
        """A job takes no ``pipeline.lock`` and ignores the pause, as a cron does."""
        (lanes.config.paths.data_dir / "pipeline.pause").touch()
        (lanes.config.paths.data_dir / "pipeline.lock").write_text(str(os.getpid()))
        uid = lanes.job("seed-sweep")

        lanes.tick()

        assert lanes.state(uid) == _RUNNING

    def test_a_running_tunnel_does_not_stop_jobs(self, lanes: _Lanes) -> None:
        """The lane is beside the tunnels'."""
        tunnel = lanes.tunnel("tunnel-1")
        lanes.tick()
        uid = lanes.job("health-check")

        lanes.tick()

        assert lanes.launcher.started == [tunnel, uid]

    def test_a_running_pipeline_run_does_not_stop_jobs(self, lanes: _Lanes) -> None:
        """The lane is beside the pipeline's."""
        run = lanes.run()
        lanes.tick()
        uid = lanes.job("health-check")

        lanes.tick()

        assert lanes.launcher.started == [run, uid]


class TestMaintenance:
    """A live write follows the pipeline lane's rules as they are."""

    def test_a_maintenance_request_waits_for_a_running_tunnel(self, lanes: _Lanes) -> None:
        """Its worker would lose ``pipeline.lock`` to the tunnel's lock."""
        tunnel = lanes.tunnel("tunnel-1")
        lanes.tick()
        write = lanes.action("library-clean", dry_run=False)

        lanes.tick()

        assert lanes.launcher.started == [tunnel]
        assert lanes.state(write) == _WAITING

    def test_tunnels_wait_for_a_maintenance_request(self, lanes: _Lanes) -> None:
        """No tunnel starts while a maintenance write waits or runs."""
        write = lanes.action("library-clean", dry_run=False)
        tunnel = lanes.tunnel("tunnel-1")

        lanes.tick()
        lanes.tick()

        assert lanes.launcher.started == [write]
        assert lanes.state(tunnel) == _WAITING

        lanes.launcher.exit(write, 0)
        lanes.tick()

        assert lanes.launcher.started == [write, tunnel]

    def test_a_maintenance_request_waits_behind_a_run(self, lanes: _Lanes) -> None:
        """One request at a time in the pipeline lane."""
        run = lanes.run()
        write = lanes.action("library-clean", dry_run=False)

        lanes.tick()

        assert lanes.launcher.started == [run]
        assert lanes.state(write) == _WAITING

    @pytest.mark.parametrize(
        ("sentinel", "content", "reason"),
        [
            ("pipeline.pause", "", WaitReason.PAUSED),
            ("locks/scrape/item.lock", str(os.getpid()), WaitReason.ITEMS_HELD),
        ],
        ids=["paused", "item_held"],  # a pid in an id differs between xdist workers
    )
    def test_the_pause_and_a_held_item_stop_a_maintenance_request(
        self, lanes: _Lanes, sentinel: str, content: str, reason: WaitReason
    ) -> None:
        """It waits, never refused."""
        (lanes.config.paths.data_dir / sentinel).parent.mkdir(parents=True, exist_ok=True)
        (lanes.config.paths.data_dir / sentinel).write_text(content)
        write = lanes.action("library-clean", dry_run=False)

        lanes.tick()

        assert lanes.state(write) == (RequestState.QUEUED, None, reason)


class TestGoneWorker:
    """Only a request of the pipeline lane checks the items, so only it can have exited 3 unseen."""

    def _go(self, lanes: _Lanes) -> None:
        """Admit what is queued, then make every worker gone before its first heartbeat.

        Args:
            lanes: The harness.
        """
        lanes.tick()
        lanes.alive = False
        lanes.clock.now += STALE_AFTER_S + 1
        lanes.supervisor.stop()
        lanes.tick()

    def test_a_gone_job_with_no_row_is_never_run_a_second_time(self, lanes: _Lanes) -> None:
        """A job checks no item: gone, it is ``interrupted``, never queued again."""
        uid = lanes.job("seed-sweep")

        self._go(lanes)

        assert lanes.state(uid)[:2] == (RequestState.SETTLED, Settlement.INTERRUPTED)
        assert lanes.launcher.started == [uid]

    def test_a_gone_maintenance_worker_that_ran_nothing_is_queued_again(self, lanes: _Lanes) -> None:
        """No row and no heartbeat: it found an item held, so it runs again."""
        uid = lanes.action("library-clean", dry_run=False)

        self._go(lanes)

        assert lanes.launcher.started == [uid, uid]


class TestAsks:
    """``ask_job`` and ``ask_maintenance`` put each request in its lane."""

    @pytest.mark.parametrize(
        ("action", "dry_run", "kind"),
        [
            ("library-clean", False, RunKind.MAINTENANCE),
            ("library-clean", True, RunKind.JOB),
            ("library-search", False, None),
            ("library-gc", False, RunKind.MAINTENANCE),
        ],
    )
    def test_the_kind_follows_the_action_and_its_mode(
        self, lanes: _Lanes, action: str, dry_run: bool, kind: RunKind | None
    ) -> None:
        """A live write or destructive run is ``maintenance``; a dry run is a ``job``."""
        if kind is None:
            with pytest.raises(AppValidationError):
                lanes.action(action, dry_run=dry_run)
            assert lanes.store.runs.queued() == ()
            return
        request = lanes.store.runs.get(lanes.action(action, dry_run=dry_run))

        assert request is not None
        assert (request.kind, request.asked_job) == (kind, MaintenanceJob(action, dry_run))

    def test_a_read_only_action_is_a_job(self, lanes: _Lanes) -> None:
        """It writes nothing, so it takes no lock."""
        read_only = next(a for a in REGISTRY if a.risk == "ro" and not any(o.required for o in a.options))

        request = lanes.store.runs.get(lanes.action(read_only.id, dry_run=False))

        assert request is not None and request.kind is RunKind.JOB

    def test_a_dry_run_of_an_action_that_has_none_is_refused(self, lanes: _Lanes) -> None:
        """Run without a dry-run flag, the command would write for real."""
        action = next(a for a in REGISTRY if a.dry_run == "unsupported" and not any(o.required for o in a.options))

        with pytest.raises(AppValidationError):
            lanes.action(action.id, dry_run=True)

        assert lanes.store.runs.queued() == ()

    def test_the_options_a_hand_command_typed_are_carried_sorted_and_read_back(self, lanes: _Lanes) -> None:
        """Two asks with the same options in another order are equal; the job reads back with them."""
        lanes.clock.now += 1
        asked = lanes.service.ask_maintenance(
            _ADMIN, _action("library-clean"), dry_run=False, options={"only": "junk", "category": "movies"}
        )
        again = lanes.service.ask_maintenance(
            _ADMIN, _action("library-clean"), dry_run=False, options={"category": "movies", "only": "junk"}
        )

        request = lanes.store.runs.get(asked.uid)

        assert again.uid == asked.uid
        assert request is not None
        assert request.asked_job == MaintenanceJob("library-clean", False, (("category", "movies"), ("only", "junk")))
        # An ask with none is another request: the whole action.
        assert lanes.action("library-clean", dry_run=False) != asked.uid

    def test_an_option_the_action_does_not_declare_is_refused(self, lanes: _Lanes) -> None:
        """Nothing is queued for a flag the registry does not know."""
        with pytest.raises(AppValidationError):
            lanes.service.ask_maintenance(_ADMIN, _action("library-clean"), dry_run=False, options={"nope": 1})

        assert lanes.store.runs.queued() == ()

    def test_an_equal_waiting_ask_joins(self, lanes: _Lanes) -> None:
        """Two equal asks queued together are one request."""
        assert lanes.job("seed-sweep") == lanes.job("seed-sweep")
        assert lanes.action("library-clean", dry_run=False) == lanes.action("library-clean", dry_run=False)
        assert len(lanes.store.runs.queued()) == 2

    def test_a_scheduled_job_is_asked_by_the_schedule(self, lanes: _Lanes) -> None:
        """The trigger the scheduler leaves."""
        request = lanes.store.runs.get(lanes.job("seed-sweep"))

        assert request is not None
        assert (request.kind, request.trigger) == (RunKind.JOB, RunTrigger.SCHEDULE)

    @pytest.mark.parametrize("name", ["follow-detect", "search", "grab", "no-such-job"])
    def test_ask_job_refuses_what_has_no_job_body(self, lanes: _Lanes, name: str) -> None:
        """The three passes are asked of the acquisition lane."""
        with pytest.raises(ValueError):
            lanes.job(name)

        assert lanes.store.runs.queued() == ()

    def test_an_actor_without_the_pipeline_right_asks_nothing(self, lanes: _Lanes) -> None:
        """Refused before anything is written."""
        nobody = Actor(
            account_id=AccountId("account-a"),
            name="a",
            role_id=RoleId("role-a"),
            role_kind=RoleKind.ORDINARY,
            role_rights=frozenset(),
            ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
        )

        with pytest.raises(AppForbidden):
            lanes.service.ask_job(nobody, ScheduledJob("seed-sweep"))
        with pytest.raises(AppForbidden):
            lanes.service.ask_maintenance(nobody, _action("library-clean"), dry_run=True)

        assert lanes.store.runs.queued() == ()

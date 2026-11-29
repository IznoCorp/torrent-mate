"""Unit tests for the supervisor's arrivals (K4b P8, DESIGN § 2.3, § 2.4, O-7 A).

With ``pipeline.tunnels.enabled`` the watcher tick runs the arrival watch instead of the batch
watcher's cycle, gated by ``watch.enabled`` and ``watcher.paused`` as today; and a pipeline run asked
(``runPipeline``, CLI ``run``) is answered by one arrival sweep at once, never a batch run. Tunnels
off, nothing changes. One tick at a time over a ``tmp_path`` ``app.db``, fakes and the test's clock.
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
from personalscraper.app.supervisor.model import RequestState, RunOptions, RunTrigger, Settlement
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.tunnels.model import TunnelId
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig
from personalscraper.core.event_bus import EventBus
from tests.unit.app.supervisor.fakes import FakeWatcherHalf, FakeWorkerLauncher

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


class _Arrivals:
    """An arrival watch recording its ticks.

    Attributes:
        ticks: The ``(client, now)`` of each tick.
        raises: Raised by the next tick, if set.
    """

    def __init__(self) -> None:
        """No tick yet."""
        self.ticks: list[tuple[object, float]] = []
        self.raises: Exception | None = None

    def tick(self, client: object, now: float) -> tuple[TunnelId, ...]:
        """Record the tick.

        Args:
            client: The torrent client handed.
            now: The tick's epoch.

        Returns:
            One tunnel opened.

        Raises:
            Exception: :attr:`raises`, when set.
        """
        self.ticks.append((client, now))
        if self.raises is not None:
            raise self.raises
        return (TunnelId(f"tunnel-{len(self.ticks)}"),)


_CLIENT = object()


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


def _config(config: Config, *, tunnels: bool = True, watch: bool = True) -> Config:
    """The configuration with the tunnels and the watcher switched.

    Args:
        config: The synthetic configuration.
        tunnels: ``pipeline.tunnels.enabled``.
        watch: ``watch.enabled``.

    Returns:
        A copy.
    """
    return config.model_copy(
        update={
            "pipeline": PipelineConfig(tunnels=TunnelsConfig(enabled=tunnels, max_parallel=2)),
            "watch": config.watch.model_copy(update={"enabled": watch}),
        }
    )


class _World:
    """A supervisor holding its lease, with a watcher half and an arrival watch.

    Attributes:
        supervisor: The supervisor.
        watcher: Its watcher half.
        arrivals: Its arrival watch.
        launcher: Its launcher.
        clock: Its clock.
        config: Its configuration.
    """

    def __init__(self, store: AppStore, config: Config) -> None:
        """Build the supervisor and take the lease.

        Args:
            store: The store.
            config: The configuration.
        """
        self.config = config
        self.clock = _Clock()
        self.watcher = FakeWatcherHalf()
        self.arrivals = _Arrivals()
        self.launcher = FakeWorkerLauncher()
        self.supervisor = Supervisor(
            store=store,
            runs=RunService(store=store, data_dir=config.paths.data_dir, clock=self.clock),
            system_actor=lambda: _ADMIN,
            event_bus=EventBus(),
            config=config,
            launcher=self.launcher,
            watcher=self.watcher,
            arrivals=self.arrivals,
            torrent_client=_CLIENT,  # type: ignore[arg-type]  # the fake watch never reads it
            clock=self.clock,
            pid=100,
            host="host-a",
            pid_alive=lambda _pid: True,
        )
        self.supervisor.tick_admission()

    def ask_run(self, store: AppStore, *, dry_run: bool = False) -> RunUid:
        """Ask a pipeline run, as ``runPipeline`` or CLI ``run`` under a live lease.

        Args:
            store: The store.
            dry_run: Whether it is a preview.

        Returns:
            The request's uid.
        """
        self.clock.now += 1
        service = RunService(store=store, data_dir=self.config.paths.data_dir, clock=self.clock)
        return service.ask_run(_ADMIN, trigger=RunTrigger.CLI, options=RunOptions(dry_run=dry_run)).uid


def _state(store: AppStore, uid: RunUid) -> tuple[RequestState, Settlement | None]:
    """Read a request's state and settlement.

    Args:
        store: The store.
        uid: The request.

    Returns:
        The pair.
    """
    request = store.runs.get(uid)
    assert request is not None
    return request.state, request.settlement


class TestTheWatcherTick:
    """Tunnels on: the watcher tick is the arrival watch's, under the watcher's own gates."""

    def test_the_arrival_watch_ticks_instead_of_the_batch_cycle(self, store: AppStore, test_config: Config) -> None:
        """The arrivals tick over the client, now; the batch watcher is not polled."""
        world = _World(store, _config(test_config))

        world.supervisor.tick_watcher()

        assert world.arrivals.ticks == [(_CLIENT, 1000.0)]
        assert world.watcher.polls == 0

    def test_a_paused_watcher_asks_nothing(self, store: AppStore, test_config: Config) -> None:
        """``watcher.paused`` present: no arrival tick."""
        config = _config(test_config)
        config.paths.data_dir.mkdir(parents=True, exist_ok=True)
        (config.paths.data_dir / "watcher.paused").write_text("")
        world = _World(store, config)

        world.supervisor.tick_watcher()

        assert world.arrivals.ticks == []

    def test_a_disabled_watcher_asks_nothing(self, store: AppStore, test_config: Config) -> None:
        """``watch.enabled`` false: no arrival tick, as no batch cycle today."""
        world = _World(store, _config(test_config, watch=False))

        world.supervisor.tick_watcher()

        assert world.arrivals.ticks == []

    def test_tunnels_off_the_batch_cycle_runs_and_no_arrival(self, store: AppStore, test_config: Config) -> None:
        """``pipeline.tunnels.enabled`` false: the batch watcher is polled; the arrivals never tick."""
        world = _World(store, _config(test_config, tunnels=False))

        world.supervisor.tick_watcher()

        assert world.watcher.polls == 1
        assert world.arrivals.ticks == []


class TestARunAskedIsASweep:
    """O-7 A: tunnels on, a pipeline run asked is one arrival sweep at once, never a batch run."""

    def test_a_run_asked_sweeps_now_and_settles_with_no_worker(self, store: AppStore, test_config: Config) -> None:
        """The next admission tick sweeps once, the request settles ``success``, no batch worker starts."""
        world = _World(store, _config(test_config, watch=False))
        uid = world.ask_run(store)

        world.supervisor.tick_admission()

        assert world.arrivals.ticks == [(_CLIENT, world.clock.now)]
        assert _state(store, uid) == (RequestState.SETTLED, Settlement.SUCCESS)
        assert world.launcher.started == []

    def test_two_runs_asked_are_one_sweep(self, store: AppStore, test_config: Config) -> None:
        """Two asks waiting: one sweep answers both."""
        world = _World(store, _config(test_config))
        first = world.ask_run(store)
        # A second CLI run with other options does not join the first: both wait.
        world.clock.now += 1
        second = (
            RunService(store=store, data_dir=world.config.paths.data_dir, clock=world.clock)
            .ask_run(_ADMIN, trigger=RunTrigger.WEB, options=RunOptions(skip_trailers=True))
            .uid
        )

        world.supervisor.tick_admission()

        assert len(world.arrivals.ticks) == 1
        assert [_state(store, uid) for uid in (first, second)] == [(RequestState.SETTLED, Settlement.SUCCESS)] * 2

    def test_a_sweep_that_fails_settles_error(self, store: AppStore, test_config: Config) -> None:
        """The client unreachable: the request settles ``error``, the tick goes on."""
        world = _World(store, _config(test_config))
        world.arrivals.raises = ConnectionError("client down")
        uid = world.ask_run(store)

        world.supervisor.tick_admission()

        assert _state(store, uid) == (RequestState.SETTLED, Settlement.ERROR)

    def test_a_dry_run_stays_a_batch_preview(self, store: AppStore, test_config: Config) -> None:
        """A preview moves nothing: it is not a sweep; it runs as the batch's dry run."""
        world = _World(store, _config(test_config))
        uid = world.ask_run(store, dry_run=True)

        world.supervisor.tick_admission()

        assert world.arrivals.ticks == []
        assert world.launcher.started == [uid]

    def test_tunnels_off_a_run_asked_starts_the_batch(self, store: AppStore, test_config: Config) -> None:
        """Tunnels off: the run's worker starts, as today."""
        world = _World(store, _config(test_config, tunnels=False))
        uid = world.ask_run(store)

        world.supervisor.tick_admission()

        assert world.arrivals.ticks == []
        assert world.launcher.started == [uid]

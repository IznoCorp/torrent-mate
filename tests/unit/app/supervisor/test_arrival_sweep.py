"""Unit tests for the supervisor's arrivals (K4b P8, DESIGN § 2.3, § 2.4, O-7 A).

With ``pipeline.tunnels.enabled`` the watcher tick runs the arrival watch in place of the batch
trigger only — the watcher's cycle still cross-seeds and publishes — gated by ``watch.enabled`` and
``watcher.paused`` as today; and a pipeline run asked
(``runPipeline``, CLI ``run``) is answered by one arrival sweep at once, never a batch run. Tunnels
off, nothing changes. One tick at a time over a ``tmp_path`` ``app.db``, fakes and the test's clock.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path, PurePosixPath

import pytest

from personalscraper.acquire.watcher import WatcherInput
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    RequestState,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import MAX_CONSECUTIVE_TICK_FAILURES, Arrivals, Supervisor
from personalscraper.app.supervisor.sweeps import read_sweep
from personalscraper.app.tunnels.arrivals import ArrivalWatch
from personalscraper.app.tunnels.model import TunnelId, TunnelKind
from personalscraper.app.tunnels.read_model import StagedFolder
from personalscraper.app.tunnels.service import TunnelService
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


def _input(
    *, completed: frozenset[str] = frozenset(), downloading: int = 0, sentinel: bool = False, now: float = 1000.0
) -> WatcherInput:
    """A watcher input, the pipeline lock free.

    Args:
        completed: The completed hashes, none ingested.
        downloading: How many downloads still run.
        sentinel: Whether ``watch.trigger`` is present.
        now: The cycle's epoch.

    Returns:
        The input.
    """
    return WatcherInput(
        completed_hashes=completed,
        ingested_hashes=frozenset(),
        triage_skipped_hashes=frozenset(),
        sentinel_present=sentinel,
        pipeline_lock_held=False,
        now=now,
        downloading_count=downloading,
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

    def __init__(
        self, store: AppStore, config: Config, *, arrivals: Arrivals | None = None, client: object = None
    ) -> None:
        """Build the supervisor and take the lease.

        Args:
            store: The store.
            config: The configuration.
            arrivals: The arrival watch; a recording fake by default.
            client: The torrent client the watch reads; a token by default.
        """
        self.config = config
        self.clock = _Clock()
        self.watcher = FakeWatcherHalf()
        self.arrivals = arrivals if arrivals is not None else _Arrivals()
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
            torrent_client=_CLIENT if client is None else client,  # type: ignore[arg-type]  # fakes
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

    def test_the_arrival_watch_ticks_and_the_cycle_still_runs(self, store: AppStore, test_config: Config) -> None:
        """The arrivals tick over the client, now; the watcher is still polled for its other duties."""
        world = _World(store, _config(test_config))

        world.supervisor.tick_watcher()

        assert world.arrivals.ticks == [(_CLIENT, 1000.0)]
        assert world.watcher.polls == 1

    def test_the_cross_seed_keeps_running(self, store: AppStore, test_config: Config) -> None:
        """Tunnels on, a completed hash is still cross-seeded, once."""
        world = _World(store, _config(test_config))
        world.watcher.inputs = [_input(completed=frozenset({"h1"}), downloading=2), _input(downloading=1)]

        world.supervisor.tick_watcher()
        world.supervisor.tick_watcher()

        assert world.watcher.cross_seeded == [["h1"]]

    def test_the_batch_trigger_asks_no_run(self, store: AppStore, test_config: Config) -> None:
        """Tunnels on, a cycle the batch would fire on (completion, safety net) asks no pipeline run."""
        world = _World(store, _config(test_config))
        arrived = frozenset({"h1"})
        # Cross-seed, arm the grace window, fire past it (completion); then idle, no run ever (safety net).
        world.watcher.inputs = [
            _input(completed=arrived),
            _input(completed=arrived),
            _input(completed=arrived, now=5000.0),
            _input(now=5000.0),
        ]

        for _ in range(4):
            world.supervisor.tick_watcher()

        assert world.watcher.polls == 4
        assert store.runs.queued() == ()

    def test_a_manual_poke_is_still_asked_and_swept(self, store: AppStore, test_config: Config) -> None:
        """Tunnels on, ``watch-now`` asks its run, eats its sentinel, and the admission sweeps it."""
        config = _config(test_config)
        sentinel = config.paths.data_dir / "watch.trigger"
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.write_text("")
        world = _World(store, config)
        world.watcher.inputs = [_input(sentinel=True)]

        world.supervisor.tick_watcher()

        assert not sentinel.exists()
        (asked,) = store.runs.queued()
        world.supervisor.tick_admission()
        assert _state(store, asked.uid) == (RequestState.SETTLED, Settlement.SUCCESS)
        assert world.launcher.started == []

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

    def test_tunnels_off_with_the_watch_wired_the_batch_still_fires(self, store: AppStore, test_config: Config) -> None:
        """Wired as in production (an arrival watch given), tunnels off: the completion run and the debounce stay."""
        config = _config(test_config, tunnels=False)
        world = _World(store, config)
        arrived = frozenset({"h1"})
        # Cross-seed, arm the grace window, then fire past it (completion).
        world.watcher.inputs = [
            _input(completed=arrived),
            _input(completed=arrived),
            _input(completed=arrived, now=5000.0),
        ]

        for _ in range(2):
            world.supervisor.tick_watcher()
        assert store.runs.queued() == ()  # the debounce holds it
        world.supervisor.tick_watcher()

        (asked,) = store.runs.queued()
        assert asked.trigger is RunTrigger.COMPLETION
        assert world.arrivals.ticks == []

    def test_an_unreachable_client_never_fails_the_watcher_tick(self, store: AppStore, test_config: Config) -> None:
        """The client down, the real watch: no tick raises toward the wedge; the cycle polls; a folder is tunnelled."""
        watch = ArrivalWatch(
            tunnels=store.tunnels,
            service=TunnelService(store=store, event_bus=EventBus()),
            actor=lambda: _ADMIN,
            folders=_OneFolder(),
            ingested=lambda: _NothingIngested(),
            grabs=_NoGrabs(),
            scope=None,
            settle_s=60,
            staging_root=PurePosixPath("/staging"),
            quiet=lambda: True,
            footprint_of=lambda _path: (1, 1),
        )
        world = _World(store, _config(test_config), arrivals=watch, client=_DownClient())

        for _ in range(MAX_CONSECUTIVE_TICK_FAILURES):
            world.supervisor.tick_watcher()
            world.clock.now += 60  # one poll apart: the folder holds still for the settle

        assert world.watcher.polls == MAX_CONSECUTIVE_TICK_FAILURES
        assert [tunnel.release_name for tunnel in store.tunnels.listed()] == ["Dropped (2020)"]


class _OneFolder:
    """A staging holding one folder dropped by hand."""

    def staged_folders(self) -> list[StagedFolder]:
        """Read it.

        Returns:
            The one folder.
        """
        return [StagedFolder("/staging/001-MOVIES/Dropped (2020)", kind=TunnelKind.MOVIE)]


class _NoGrabs:
    """No grab on record."""

    def of_torrent(self, info_hash: str) -> int | None:
        """Read a torrent's grab date.

        Args:
            info_hash: Its hash.

        Returns:
            ``None``.
        """
        return None

    def of_folder(self, folder: str) -> int | None:
        """Read a folder's grab date.

        Args:
            folder: The folder.

        Returns:
            ``None``.
        """
        return None


class _NothingIngested:
    """An ingest record with nothing in it."""

    def is_ingested(self, torrent_hash: str) -> bool:
        """Nothing was ingested.

        Args:
            torrent_hash: The hash.

        Returns:
            False.
        """
        return False


class _DownClient:
    """A torrent client that cannot be reached."""

    def get_completed(self) -> list[object]:
        """Fail as qBittorrent down fails.

        Raises:
            TorrentUnreachableError: Always.
        """
        raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="connection refused")


class TestAWorkerThatEnds:
    """What a partly placed pack left in the staging gets its journey behind the pack's, not at the next poll."""

    @staticmethod
    def _run_one(store: AppStore, world: _World) -> None:
        """Start a tunnel's worker, and let it end.

        Args:
            store: The store.
            world: The world.
        """
        job = TunnelJob(TunnelAction.START, "tunnel-1")
        request = RunRequest.ask(RunKind.TUNNEL, RunTrigger.SYSTEM, job, _ADMIN.account_id, world.clock.now)
        store.runs.insert(request)
        world.supervisor.tick_admission()
        assert world.launcher.started == [request.uid]
        assert world.arrivals.ticks == []
        world.launcher.exit(request.uid, 0)

    def test_the_folders_alone_are_read_once(self, store: AppStore, test_config: Config) -> None:
        """At the tick that sees it end, without the client; the next ticks read nothing more."""
        world = _World(store, _config(test_config))
        self._run_one(store, world)

        for _ in range(3):
            world.supervisor.tick_admission()

        assert world.arrivals.ticks == [(None, world.clock.now)]

    def test_a_paused_or_disabled_watch_reads_nothing(self, store: AppStore, test_config: Config) -> None:
        """The watcher's own switches hold."""
        config = _config(test_config)
        world = _World(store, config)
        self._run_one(store, world)
        config.paths.data_dir.mkdir(parents=True, exist_ok=True)
        (config.paths.data_dir / "watcher.paused").write_text("")

        world.supervisor.tick_admission()

        assert world.arrivals.ticks == []

    def test_a_read_that_fails_stops_no_admission(self, store: AppStore, test_config: Config) -> None:
        """The staging not read, the tick still starts what waits."""
        world = _World(store, _config(test_config))
        self._run_one(store, world)
        world.arrivals.raises = OSError("away")
        uid = world.ask_run(store, dry_run=True)

        world.supervisor.tick_admission()

        assert world.launcher.started[-1] == uid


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

    def test_the_sweep_records_the_tunnels_it_opened_for_the_follower(
        self, store: AppStore, test_config: Config
    ) -> None:
        """O-7 A: what the sweep opened is kept under each request it answered, for the CLI ``run`` follower."""
        config = _config(test_config, watch=False)
        world = _World(store, config)
        first = world.ask_run(store)
        second = world.ask_run(store)

        world.supervisor.tick_admission()

        assert read_sweep(config.paths.data_dir, str(first)) == ["tunnel-1"]
        assert read_sweep(config.paths.data_dir, str(second)) == ["tunnel-1"]

    def test_a_sweep_that_failed_records_nothing(self, store: AppStore, test_config: Config) -> None:
        """A sweep that raised opened nothing to say: its request settles ``error`` with no record."""
        config = _config(test_config, watch=False)
        world = _World(store, config)
        world.arrivals.raises = ConnectionError("down")
        uid = world.ask_run(store)

        world.supervisor.tick_admission()

        assert read_sweep(config.paths.data_dir, str(uid)) is None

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

"""Unit tests for the supervisor's lift tick (K4b P9, DESIGN § 2.5).

The supervisor calls the lift watch on the watcher's cadence, under its lease, with its probes and
the tick's time, and only while ``pipeline.tunnels.enabled``: with the tunnels off nothing is probed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from itertools import count
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import MAX_CONSECUTIVE_TICK_FAILURES, Supervisor
from personalscraper.app.tunnels.lifts import LiftProbes, LiftWatch, SpaceReading
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig
from personalscraper.core.event_bus import EventBus
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

_NOW = 1000.0


class _Lifts:
    """A lift watch that records its ticks.

    Attributes:
        ticks: The probes and time of each tick.
    """

    def __init__(self) -> None:
        """Record nothing yet."""
        self.ticks: list[tuple[object, int]] = []

    def tick(self, probes: LiftProbes, now: int) -> list[TunnelId]:
        """Record the tick.

        Args:
            probes: The probes.
            now: The tick's time.

        Returns:
            Nothing resumed.
        """
        self.ticks.append((probes, now))
        return []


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


def _supervisor(
    store: AppStore,
    config: Config,
    lifts: object,
    probes: object,
    *,
    enabled: bool,
    clock: Callable[[], float] = lambda: _NOW,
) -> Supervisor:
    """A supervisor over the store with the tunnels on or off, the watcher off, and the given lifts.

    Args:
        store: The store.
        config: The synthetic configuration.
        lifts: The lift watch, a fake or the real one.
        probes: The probes handed to it.
        enabled: ``pipeline.tunnels.enabled``.
        clock: The supervisor's clock.

    Returns:
        The supervisor.
    """
    config = config.model_copy(
        update={
            "pipeline": PipelineConfig(tunnels=TunnelsConfig(enabled=enabled)),
            "watch": config.watch.model_copy(update={"enabled": False}),
        }
    )
    return Supervisor(
        store=store,
        runs=RunService(store=store, data_dir=config.paths.data_dir, clock=clock),
        system_actor=lambda: _ADMIN,
        event_bus=EventBus(),
        config=config,
        launcher=FakeWorkerLauncher(),
        clock=clock,
        pid=100,
        host="host-a",
        pid_alive=lambda _pid: True,
        lifts=lifts,  # type: ignore[arg-type]  # the fake records the ticks
        lift_probes=probes,  # type: ignore[arg-type]
    )


def test_the_lifts_tick_with_the_probes_once_the_lease_is_held(store: AppStore, test_config: Config) -> None:
    """Under the lease, with the tunnels on: one lift tick, handed the probes and the tick's second."""
    lifts, probes = _Lifts(), object()
    supervisor = _supervisor(store, test_config, lifts, probes, enabled=True)

    supervisor.tick_admission()
    supervisor.tick_lifts()

    assert lifts.ticks == [(probes, int(_NOW))]


def test_no_lift_tick_without_the_lease(store: AppStore, test_config: Config) -> None:
    """A supervisor that does not hold the lease probes nothing."""
    lifts = _Lifts()

    _supervisor(store, test_config, lifts, object(), enabled=True).tick_lifts()

    assert lifts.ticks == []


def test_no_lift_tick_with_the_tunnels_off(store: AppStore, test_config: Config) -> None:
    """With ``pipeline.tunnels.enabled`` false, the lift watch is never called."""
    lifts = _Lifts()
    supervisor = _supervisor(store, test_config, lifts, object(), enabled=False)

    supervisor.tick_admission()
    supervisor.tick_lifts()

    assert lifts.ticks == []


def test_the_loop_ticks_the_lifts_on_the_watchers_cadence(store: AppStore, test_config: Config) -> None:
    """One turn of the loop: the lifts tick once, beside the admission."""
    lifts = _Lifts()
    supervisor = _supervisor(store, test_config, lifts, object(), enabled=True)
    turns = iter([False])

    supervisor.run(lambda: next(turns, True), sleep=lambda _s: None)

    assert len(lifts.ticks) == 1


class _BrokenProbes:
    """Probes that all raise, every cycle: the client, the volumes, the room and the ratios unreadable.

    Attributes:
        calls: How many probe calls were made.
    """

    def __init__(self) -> None:
        """Count nothing yet."""
        self.calls = 0

    def _broken(self) -> None:
        """Count a call, then raise.

        Raises:
            OSError: Always.
        """
        self.calls += 1
        raise OSError("the probe broke")

    def answering(self, reason: BlockReason, subject: str | None) -> bool:
        """Raise.

        Args:
            reason: Ignored.
            subject: Ignored.

        Returns:
            Never.
        """
        self._broken()
        return False

    def mounted(self, volume: str) -> bool:
        """Raise.

        Args:
            volume: Ignored.

        Returns:
            Never.
        """
        self._broken()
        return False

    def receives(self, disk: str) -> bool:
        """Raise.

        Args:
            disk: Ignored.

        Returns:
            Never.
        """
        self._broken()
        return False

    def space(self) -> SpaceReading:
        """Raise.

        Returns:
            Never.
        """
        self._broken()
        return SpaceReading(staging_free_bytes=0)

    def ratios(self, hashes: frozenset[str]) -> Mapping[str, float]:
        """Raise.

        Args:
            hashes: Ignored.

        Returns:
            Never.
        """
        self._broken()
        return {}

    def ratio_floor(self, tracker: str | None) -> float | None:
        """Name no floor, so a block keeps the one it recorded.

        Args:
            tracker: Ignored.

        Returns:
            ``None``.
        """
        return None


def test_probes_raising_every_cycle_never_wedge_the_supervisor(store: AppStore, test_config: Config) -> None:
    """More watcher cycles than the wedge limit, every probe raising: the loop runs on, the blocks kept."""
    for n, (reason, details) in enumerate(
        [
            (BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"}),
            (BlockReason.CONTENT_MISSING, {"path": "/Volumes/A/x", "volume": "/Volumes/A"}),
            (BlockReason.INSUFFICIENT_SPACE, {"size_bytes": 1, "min_free_gb": 0}),
            (BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411", "threshold": 1.0, "ratio": 0.5}),
        ]
    ):
        tunnel = Tunnel(id=TunnelId(f"t-{n}"), created_at=900, updated_at=900, info_hash=str(n) * 40)
        tunnel.advance(Rung.INGEST, 900)
        tunnel.block(reason, details, 900)
        store.tunnels.save(tunnel)
    service = TunnelService(store=store, event_bus=EventBus(), clock=lambda: _NOW)
    lifts = LiftWatch(store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel))
    probes = _BrokenProbes()
    # Each read of the clock a watcher period later, so every turn of the loop is a lift cycle.
    ticks = count()
    supervisor = _supervisor(
        store,
        test_config,
        lifts,
        probes,
        enabled=True,
        clock=lambda: _NOW + next(ticks) * test_config.watch.poll_interval_s,
    )
    cycles = MAX_CONSECUTIVE_TICK_FAILURES + 5
    turns = iter([False] * cycles)

    supervisor.run(lambda: next(turns, True), sleep=lambda _s: None)

    assert probes.calls >= cycles * 4
    for n in range(4):
        stored = store.tunnels.get(TunnelId(f"t-{n}"))
        assert stored is not None
        assert stored.state is TunnelState.BLOCKED

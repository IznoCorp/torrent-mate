"""Unit tests for the supervisor's lift tick (K4b P9, DESIGN § 2.5).

The supervisor calls the lift watch on the watcher's cadence, under its lease, with its probes and
the tick's time, and only while ``pipeline.tunnels.enabled``: with the tunnels off nothing is probed.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.tunnels.lifts import LiftProbes
from personalscraper.app.tunnels.model import TunnelId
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


def _supervisor(store: AppStore, config: Config, lifts: _Lifts, probes: object, *, enabled: bool) -> Supervisor:
    """A supervisor over the store with the tunnels on or off, the watcher off, and the fake lifts.

    Args:
        store: The store.
        config: The synthetic configuration.
        lifts: The fake lift watch.
        probes: The probes handed to it.
        enabled: ``pipeline.tunnels.enabled``.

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
        runs=RunService(store=store, data_dir=config.paths.data_dir, clock=lambda: _NOW),
        system_actor=lambda: _ADMIN,
        event_bus=EventBus(),
        config=config,
        launcher=FakeWorkerLauncher(),
        clock=lambda: _NOW,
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

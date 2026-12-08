"""The supervisor ticks the scheduler only under its lease, guarded, in its loop (K8 P10).

A ``tmp_path`` ``app.db``, a fake launcher and a scheduler that records when it was ticked.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import count
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)


class _Ticks:
    """A scheduler that records its ticks.

    Attributes:
        at: The epochs it was ticked at.
        fail: Whether a tick raises.
    """

    def __init__(self) -> None:
        """Start with none."""
        self.at: list[float] = []
        self.fail = False

    def tick(self, now: float) -> None:
        """Record one tick.

        Args:
            now: Its epoch.

        Raises:
            RuntimeError: While ``fail`` is set.
        """
        self.at.append(now)
        if self.fail:
            raise RuntimeError("tick failed")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An empty ``app.db``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    built = AppStore(tmp_path / "app.db")
    try:
        yield built
    finally:
        built.close()


def _supervisor(store: AppStore, config: Config, ticks: _Ticks) -> Supervisor:
    """A supervisor over *store* with *ticks* as its scheduler.

    Args:
        store: The ``app.db``.
        config: The synthetic configuration.
        ticks: The scheduler.

    Returns:
        The supervisor, nothing claimed yet.
    """
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    return Supervisor(
        store=store,
        runs=RunService(store=store, data_dir=config.paths.data_dir),
        system_actor=lambda: _ADMIN,
        event_bus=EventBus(),
        config=config,
        launcher=FakeWorkerLauncher(),
        clock=lambda: 1000.0,
        pid=100,
        host="host-a",
        pid_alive=lambda _pid: True,
        scheduler=ticks,
    )


def test_without_the_lease_nothing_is_scheduled(store: AppStore, test_config: Config) -> None:
    """Another supervisor holds the lease: two never both fire."""
    store.lease.claim(4242, "host-b", 1000.0, 60.0, lambda _pid: True)
    ticks = _Ticks()
    supervisor = _supervisor(store, test_config, ticks)

    supervisor.tick_admission()
    supervisor.tick_schedules()

    assert ticks.at == []


def test_the_holder_ticks_the_scheduler_at_its_clock(store: AppStore, test_config: Config) -> None:
    """Under the lease, the scheduler is ticked with the supervisor's instant."""
    ticks = _Ticks()
    supervisor = _supervisor(store, test_config, ticks)

    supervisor.tick_admission()
    supervisor.tick_schedules()

    assert ticks.at == [1000.0]


def test_the_loop_ticks_it_and_outlives_its_failure(store: AppStore, test_config: Config) -> None:
    """Each turn of the loop ticks the scheduler, and one that raises does not stop it."""
    ticks = _Ticks()
    ticks.fail = True
    turns = count()

    _supervisor(store, test_config, ticks).run(lambda: next(turns) >= 3, sleep=lambda _seconds: None)

    assert ticks.at == [1000.0] * 3

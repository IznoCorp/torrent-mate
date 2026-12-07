"""The supervisor's component tick (K8 DESIGN § 2.5): handed the looks, only under its lease."""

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
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)


class _Looks:
    """Looks that record their ticks and their close."""

    def __init__(self) -> None:
        """Record nothing yet."""
        self.ticks: list[float] = []
        self.closed = False

    def tick(self, now: float) -> None:
        """Record the tick.

        Args:
            now: Its time.
        """
        self.ticks.append(now)

    def close(self) -> None:
        """Record the close."""
        self.closed = True


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db``.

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


def _supervisor(store: AppStore, config: Config, looks: _Looks) -> Supervisor:
    """A supervisor with the watcher off and the given looks.

    Args:
        store: The store.
        config: The synthetic configuration.
        looks: The looks.

    Returns:
        The supervisor.
    """
    config = config.model_copy(update={"watch": config.watch.model_copy(update={"enabled": False})})
    supervisor = Supervisor(
        store=store,
        runs=RunService(store=store, data_dir=config.paths.data_dir, clock=lambda: 1000.0),
        system_actor=lambda: _ADMIN,
        event_bus=EventBus(),
        config=config,
        launcher=FakeWorkerLauncher(),
        clock=lambda: 1000.0,
        pid=100,
        host="host-a",
        pid_alive=lambda _pid: True,
    )
    supervisor.attach_components(looks)
    return supervisor


def test_no_look_without_the_lease(store: AppStore, test_config: Config) -> None:
    """A second supervisor watches nothing: one look for everyone."""
    looks = _Looks()

    _supervisor(store, test_config, looks).tick_components()

    assert looks.ticks == []


def test_the_loop_ticks_the_looks_and_closes_them(store: AppStore, test_config: Config) -> None:
    """Each turn of the loop hands the looks its time; a stop waits for them."""
    looks = _Looks()
    turns = iter((False, False, True))

    _supervisor(store, test_config, looks).run(lambda: next(turns), sleep=lambda _s: None)

    assert (looks.ticks, looks.closed) == ([1000.0, 1000.0], True)

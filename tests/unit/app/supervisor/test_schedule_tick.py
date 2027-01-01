"""The supervisor ticks the scheduler only under its lease, guarded, in its loop (K8 P10).

A ``tmp_path`` ``app.db``, a fake launcher and a scheduler that records when it was ticked.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from itertools import count
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.composition import build_app_services
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import ScheduledJob
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import JobId
from personalscraper.config import Settings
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


def test_the_supervisor_built_over_the_services_schedules_the_configured_jobs(
    test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``from_services`` wires the scheduler to the configuration directory: switched on there, it remembers."""
    config_dir = tmp_path / "scheduled-config"
    config_dir.mkdir()
    (config_dir / "config.json5").write_text('{overlays: ["schedules.json5"]}', encoding="utf-8")
    (config_dir / "schedules.json5").write_text("{schedules: {enabled: true}}", encoding="utf-8")
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    monkeypatch.setattr("personalscraper.app.jobs.suggestions.lacks_first_fill", lambda _config: True)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    services = build_app_services(
        test_config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=EventBus(),
    )
    try:
        supervisor = Supervisor.from_services(services, test_config, FakeWorkerLauncher(), watcher=None)
        # Noon: no schedule falls in the two minutes the test lives, whatever the time the suite runs at.
        started = datetime(2026, 12, 1, 12, 0).timestamp()
        monkeypatch.setattr(supervisor, "_clock", lambda: started)
        supervisor.tick_admission()
        supervisor.tick_schedules()
        remembered = {state.job for state in services.app_store.schedules.all()}
        assert list(services.app_store.runs.queued()) == []
        # A MINUTE LATER the library's synopses, never filled, are asked for through the job's own queue.
        monkeypatch.setattr(supervisor, "_clock", lambda: started + 120.0)
        supervisor.tick_schedules()
        asked = [request.asked_job for request in services.app_store.runs.queued()]
        supervisor.stop()
    finally:
        services.close()

    # The suite runs as prod, where every job but the preprod's purge is on by default; RWK's waits for RWK to be on.
    assert remembered == {job.value for job in JobId} - {JobId.SEED_PURGE.value, JobId.RWK.value}
    assert JobId.SUGGESTIONS_REFRESH.value in {job.job for job in asked if isinstance(job, ScheduledJob)}

"""A scheduled job that fails is pushed once, from the schedule to the device (played on dev, 2026-12-27).

Nothing between the two is replaced: the real scheduler asks the job, the real supervisor admits it, the real
worker runs its body and hands the outcome to the push relay, over one ``app.db``. Only the ends are fakes: the
job's body, which fails, and the push transport, which records what it is given.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID, Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.model import Account
from personalscraper.app.jobs import seed_sweep
from personalscraper.app.jobs.base import JobResult
from personalscraper.app.notifications import wiring
from personalscraper.app.schedulers.scheduler import LiveSchedules, Scheduler
from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.acquisition_execution import PassRefused
from personalscraper.app.supervisor.model import RequestState
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import JobId, SchedulesConfig
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)
_HOUR = 3600.0
_START = datetime(2026, 12, 27, 10, 0).timestamp()


class _Transport:
    """A push transport one device answers.

    Attributes:
        sent: The code and the job of each message, in order.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record one message as delivered.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device reached.
        """
        self.sent.append((message.code, dict(message.params)))
        return DispatchReport(delivered=1)


class _Schedule:
    """An hourly job, asked, admitted, run and settled by the real parts, an hour at a time.

    Attributes:
        code: What the job's body answers at its next pass.
        passes: How many passes ran.
    """

    def __init__(self, root: Path, config: Config, store: AppStore) -> None:
        """Wire the scheduler, the supervisor and its launcher over one store.

        Args:
            root: The test's temporary directory.
            config: The synthetic configuration.
            store: The environment's ``app.db``.
        """
        directory = root / "schedules"
        directory.mkdir()
        (directory / "config.json5").write_text('{overlays: ["schedules.json5"]}', encoding="utf-8")
        jobs = ", ".join(
            f'"{job.value}": {{enabled: {str(job is JobId.SEED_SWEEP).lower()}}}'
            for job in JobId
            if job is not JobId.SEED_PURGE
        )
        (directory / "schedules.json5").write_text(
            f"{{schedules: {{enabled: true, jobs: {{{jobs}}}}}}}", encoding="utf-8"
        )
        self._config = config
        self._store = store
        self._now = _START
        self._launcher = FakeWorkerLauncher()
        self._settings = Settings(_env_file=None, fcm_service_account_file="account.json")  # type: ignore[call-arg]
        self.code = 1
        self.passes = 0
        runs = RunService(store=store, data_dir=config.paths.data_dir, clock=self._clock)
        scheduler = Scheduler(
            store=store,
            runs=runs,
            system_actor=lambda: _ADMIN,
            schedules=LiveSchedules(directory, SchedulesConfig(), clock=self._clock),
            environment=Environment.PROD,
        )
        self._supervisor = Supervisor(
            store=store,
            runs=runs,
            system_actor=lambda: _ADMIN,
            event_bus=EventBus(),
            config=config,
            launcher=self._launcher,
            clock=self._clock,
            pid=100,
            host="host-a",
            pid_alive=lambda _pid: True,
            scheduler=scheduler,
        )
        self._supervisor.tick_admission()
        self._supervisor.tick_schedules()

    def _clock(self) -> float:
        """Read the schedule's clock.

        Returns:
            The epoch.
        """
        return self._now

    def hour(self, code: int) -> None:
        """Let one hour pass, its job's body answering *code*, and settle what ran.

        Args:
            code: The body's answer.
        """
        self.code = code
        self._now += _HOUR
        self._supervisor.tick_schedules()
        before = len(self._launcher.started)
        self._supervisor.tick_admission()
        for uid in self._launcher.started[before:]:
            exit_code = worker.run_request(
                uid, config=self._config, settings=self._settings, store=self._store, clock=self._clock
            )
            self._launcher.exit(uid, exit_code)
            self.passes += 1
            self._supervisor.tick_admission()
            settled = self._store.runs.get(uid)
            assert settled is not None
            assert settled.state is not RequestState.RUNNING


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch) -> _Transport:
    """Put the fake transport where the FCM one is built.

    Args:
        monkeypatch: The test's patcher.

    Returns:
        It.
    """
    fake = _Transport()
    monkeypatch.setattr(wiring, "build_push_channel", lambda _subscriptions, _account_file: fake)
    return fake


@pytest.fixture
def schedule(
    tmp_path: Path, test_config: Config, transport: _Transport, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Schedule]:
    """An hourly job on an environment with one Admin.

    Args:
        tmp_path: The test's temporary directory.
        test_config: The synthetic configuration.
        transport: The fake transport, in place before anything is pushed.
        monkeypatch: The test's patcher.

    Yields:
        The schedule.
    """
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    store = build_app_store(test_config)
    store.accounts.insert_account(
        Account(
            id="account-admin",
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.EN,
        )
    )
    built = _Schedule(tmp_path, test_config, store)
    monkeypatch.setattr(seed_sweep, "run", lambda *_args, **_kwargs: JobResult(built.code))
    try:
        yield built
    finally:
        store.close()


def test_a_job_failing_at_every_cadence_is_pushed_once(schedule: _Schedule, transport: _Transport) -> None:
    """One push for the streak, which names the job; the next streak, after a success, has its own."""
    pushed = ("system.run_failed.job", {"job": "seed-sweep"})

    schedule.hour(1)
    assert transport.sent == [pushed]

    for _ in range(5):
        schedule.hour(1)
    assert (schedule.passes, transport.sent) == (6, [pushed])

    schedule.hour(0)
    assert transport.sent == [pushed]

    schedule.hour(1)
    schedule.hour(1)
    assert (schedule.passes, transport.sent) == (9, [pushed, pushed])


def test_a_job_the_torrent_client_did_not_answer_names_it(
    schedule: _Schedule, transport: _Transport, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare failure sent the person to the system page to learn that the torrent client was down."""

    def refused(*_args: object, **_kwargs: object) -> JobResult:
        raise PassRefused("the torrent client does not answer", RunErrorCode.TORRENT_CLIENT_UNREAD)

    monkeypatch.setattr(seed_sweep, "run", refused)
    monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")

    schedule.hour(1)
    schedule.hour(1)

    assert transport.sent == [("system.run_failed.client_down", {"job": "seed-sweep", "service": "qbittorrent"})]

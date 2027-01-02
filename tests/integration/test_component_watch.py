"""The component watch end to end: the supervisor's loop and the v1 web over one environment's ``app.db``.

Two sets of services, as two processes hold them: each its own bus and push relay, one store and one
push memory between them. PM2, the dependency probes and the push channel are fakes.
"""

from __future__ import annotations

import asyncio
import time
from functools import partial
from pathlib import Path

import pytest
from fastapi import FastAPI

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app import composition
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.composition import build_app_services
from personalscraper.app.store.component_repository import ComponentKind, ComponentState
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.system.components import ComponentWatch, LeaseWatch, Pm2App, SupervisorLooks, service_apps
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.conf.environment import current_environment
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1 import app as v1
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

pytestmark = pytest.mark.integration


#: How long the fake channel takes over the web's push: far longer than the supervisor takes to stop.
_SLOW_SEND_S = 0.2


class _Push:
    """Records each fan-out; the web's is slow, as a channel may be."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, dict[str, object]]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device took it.
        """
        # Still in flight when the supervisor stops: only a drained relay has recorded it.
        if message.params.get("service") == "web":
            time.sleep(_SLOW_SEND_S)
        self.sent.append((message.code, dict(message.params)))
        return DispatchReport(delivered=1)


def _admin(config: Config) -> None:
    """Give the environment's ``app.db`` one Admin account, which receives the system pushes.

    Args:
        config: The synthetic configuration.
    """
    store = build_app_store(config)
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
            language=Language.FR,
        )
    )
    store.close()


def test_each_process_watches_the_other_and_one_outage_is_one_push(
    test_config: Config, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The supervisor sees the web and Plex go down; stopped, the web sees it and pushes it once."""
    config = test_config.model_copy(update={"watch": test_config.watch.model_copy(update={"enabled": False})})
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    _admin(config)
    push = _Push()
    monkeypatch.setattr(composition, "push_channel_of", lambda store, service_account_file, memory: push)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    engine = build_app_services(config, settings, event_bus=EventBus())
    web = build_app_services(config, settings, event_bus=EventBus())
    engine_saw: list[ServiceStateChanged] = []
    web_saw: list[ServiceStateChanged] = []
    engine.event_bus.subscribe(ServiceStateChanged, engine_saw.append)
    web.event_bus.subscribe(ServiceStateChanged, web_saw.append)

    apps = service_apps(current_environment())
    listings = [True, False, False]
    looks = SupervisorLooks(
        ComponentWatch(engine.app_store, engine.event_bus),
        services=apps,
        dependencies={"plex": lambda: False, "redis": lambda: True},
        pm2=lambda: {app: Pm2App(listings[0] or component != "web") for component, app in apps.items()},
    )
    now = [time.time()]
    supervisor = Supervisor(
        store=engine.app_store,
        runs=engine.runs,
        system_actor=engine.credentials.system_actor,
        event_bus=engine.event_bus,
        config=config,
        launcher=FakeWorkerLauncher(),
        clock=lambda: now[0],
    )
    supervisor.attach_components(looks)

    def next_turn(_seconds: float) -> None:
        """Let the turn's looks end, then move past every cadence.

        Args:
            _seconds: The loop's own pause, not waited.
        """
        looks.join()
        listings.pop(0)
        now[0] += 301

    # Three turns, then the stop releases the lease.
    supervisor.run(lambda: not listings, sleep=next_turn)

    assert [(e.component, e.state) for e in engine_saw if e.component in ("web", "plex")] == [
        ("web", ServiceState.REACHABLE),
        ("plex", ServiceState.OFFLINE),
        ("web", ServiceState.OFFLINE),
    ]
    # The sends run on the relay's worker, which the loop does not wait for: drain it, as the stop does.
    assert engine.push_relay is not None
    engine.push_relay.close()
    assert push.sent == [("system.service_down", {"service": "plex"}), ("system.service_down", {"service": "web"})]
    assert engine.app_store.lease.read() is None

    monkeypatch.setattr(v1, "LeaseWatch", partial(LeaseWatch, interval_s=0.05))
    v1_app = FastAPI()
    v1_app.state.services = web

    async def serve_until_the_supervisor_is_down() -> None:
        """Serve v1 until its watch judges the supervisor, then a few looks more."""
        async with v1.v1_lifespan(v1_app):
            for _ in range(200):
                if any(event.component == "supervisor" for event in web_saw):
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)
            row = web.app_store.components.get(ComponentKind.SERVICE, "supervisor")
            assert row is not None and row.state is ComponentState.OFFLINE

    asyncio.run(serve_until_the_supervisor_is_down())
    engine.close()

    # The web, serving, sees itself answer again where the supervisor last saw it down (P25 D-4).
    assert [(e.component, e.state) for e in web_saw] == [
        ("web", ServiceState.REACHABLE),
        ("supervisor", ServiceState.OFFLINE),
    ]
    assert push.sent[2:] == [("system.supervisor_down", {})]

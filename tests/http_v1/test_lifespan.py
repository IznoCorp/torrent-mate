"""v1's lifespan: it watches the supervisor's lease while v1 serves, and closes v1's services last.

Turned from ``test_mount.py``'s lifespan tests when v0's ``create_app``, which mounted v1, was
deleted (K9 P16): the standalone v1 application enters the same lifespan.
"""

from __future__ import annotations

import asyncio
import dataclasses
import threading

import pytest
from fastapi import FastAPI

from personalscraper.app.composition import build_app_services
from personalscraper.app.library.deleting import LibraryDeletion
from personalscraper.app.services import AppServices
from personalscraper.app.store.begun_deletion_repository import BegunDeletion, BegunEntry
from personalscraper.app.system.components import LeaseWatch
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.app import v1_lifespan


def _settings() -> Settings:
    """Settings that never read the real ``.env``.

    Returns:
        The settings.
    """
    return Settings(_env_file=None)  # type: ignore[call-arg]


def _recording(services: AppServices, closed: list[bool]) -> AppServices:
    """The same services, recording their close instead of closing.

    Args:
        services: The services to copy.
        closed: Where each close is recorded.

    Returns:
        The recording copy.
    """

    class _Services(AppServices):
        """Services recording that they were closed."""

        def close(self) -> None:
            """Record the close."""
            closed.append(True)

    return _Services(**{field.name: getattr(services, field.name) for field in dataclasses.fields(services)})


def test_lifespan_closes_the_services(test_config: Config) -> None:
    """The lifespan closes v1's services; ``None`` is a no-op."""
    closed: list[bool] = []
    v1_app = FastAPI()
    v1_app.state.services = _recording(build_app_services(test_config, _settings(), event_bus=EventBus()), closed)

    async def enter_both() -> None:
        """Enter the lifespan with no sub-application, then with one, checking nothing closes early."""
        async with v1_lifespan(None):
            pass
        async with v1_lifespan(v1_app):
            assert closed == []

    asyncio.run(enter_both())

    assert closed == [True]


def test_lifespan_watches_the_supervisors_lease(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """While v1 serves, the web looks at the supervisor's lease; the watch stops before the services close."""
    order: list[str] = []
    monkeypatch.setattr(LeaseWatch, "start", lambda self: order.append("start"))
    monkeypatch.setattr(LeaseWatch, "stop", lambda self: order.append("stop"))
    v1_app = FastAPI()
    closed: list[bool] = []
    v1_app.state.services = _recording(build_app_services(test_config, _settings(), event_bus=EventBus()), closed)

    async def enter() -> None:
        """Enter the lifespan, noting what ran by then."""
        async with v1_lifespan(v1_app):
            assert (order, closed) == (["start"], [])

    asyncio.run(enter())

    assert (order, closed) == (["start", "stop"], [True])


def test_the_start_settles_the_deletions_cut_short(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A web process that died while it deleted looks at it as it starts; a failure stops nothing."""
    looked = threading.Event()

    def failing(_self: LibraryDeletion, _actor: object) -> int:
        looked.set()
        raise OSError("the disk")

    monkeypatch.setattr(LibraryDeletion, "settle_cut_short", failing)
    v1_app = FastAPI()
    services = build_app_services(test_config, _settings(), event_bus=EventBus())
    entry = BegunEntry(1, {"tmdb": "11"})
    services.app_store.begun_deletions.insert(
        BegunDeletion(None, 1.0, "tmdb", "11", "movie", (entry,), "Movie", "account", "web:account", ())
    )
    v1_app.state.services = _recording(services, [])

    async def enter() -> None:
        async with v1_lifespan(v1_app):
            assert await asyncio.to_thread(looked.wait, 5)

    asyncio.run(enter())


def test_a_start_with_nothing_cut_short_says_nothing(test_config: Config, caplog: pytest.LogCaptureFixture) -> None:
    """An instance with no account starts without a word: its missing owner is no matter when nothing is to settle."""
    v1_app = FastAPI()
    services = build_app_services(test_config, _settings(), event_bus=EventBus())
    v1_app.state.services = _recording(services, [])
    caplog.set_level("WARNING")

    async def enter() -> None:
        async with v1_lifespan(v1_app):
            for thread in threading.enumerate():
                if thread.name == "cut-deletions":
                    await asyncio.to_thread(thread.join, 5)

    asyncio.run(enter())

    assert [record.getMessage() for record in caplog.records if "system_actor" in record.getMessage()] == []

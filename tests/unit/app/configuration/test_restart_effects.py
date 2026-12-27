"""What a restart says it does to the work under way: PM2's own setting decides, never the committed file."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.restart import ConfigurationRestart, supervisor_takes_workers
from personalscraper.app.configuration.restart_effects import RestartFate
from personalscraper.app.errors import AppConflict, AppForbidden, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import (
    Asked,
    MaintenanceJob,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    ScheduledJob,
    TunnelAction,
    TunnelJob,
)

_NAMES = {"PERSONALSCRAPER_PM2_NAME": "a-web", "PERSONALSCRAPER_PM2_SUPERVISOR": "a-supervisor"}


def _asked(kind: RunKind, options: Asked) -> RunRequest:
    """Make a request.

    Args:
        kind: Its kind.
        options: What it asks.

    Returns:
        The request.
    """
    return RunRequest.ask(kind, RunTrigger.WEB, options, AccountId("a"), 1.0)


_EVERY = (
    _asked(RunKind.MAINTENANCE, MaintenanceJob("library-index", dry_run=False)),
    _asked(RunKind.JOB, MaintenanceJob("library-gc", dry_run=True)),
    _asked(RunKind.JOB, ScheduledJob("search")),
    _asked(RunKind.PIPELINE, RunOptions()),
    _asked(RunKind.TUNNEL, TunnelJob(TunnelAction.START, "t-1")),
)


@pytest.fixture
def writer(actor_with: Callable[..., Actor]) -> Actor:
    """Give an actor who may write the configuration.

    Args:
        actor_with: The actor builder.

    Returns:
        The actor.
    """
    return actor_with(Right.CONFIGURATION_WRITE)


@pytest.fixture
def build(config_dir: Path, tmp_path: Path) -> Callable[..., ConfigurationRestart]:
    """Give the builder of a restart over given running requests and a given PM2.

    Args:
        config_dir: The configuration directory.
        tmp_path: Pytest temp directory.

    Returns:
        A function of the running requests, of what PM2 says and of the process's environment.
    """

    def make(
        running: tuple[RunRequest, ...], takes_workers: bool | None, environ: dict[str, str] = _NAMES
    ) -> ConfigurationRestart:
        def asked(app: str) -> bool | None:
            assert app == "a-supervisor"
            return takes_workers

        return ConfigurationRestart(
            config_dir,
            env_path=tmp_path / ".env",
            boots=AppStore(tmp_path / "app.db").boots,
            environ=environ,
            running=lambda: running,
            takes_workers=asked,
        )

    return make


@pytest.mark.parametrize(
    ("takes_workers", "fates"),
    [
        (False, [RestartFate.CONTINUES] * 5),
        (True, [RestartFate.STOPPED] * 4 + [RestartFate.RESUMES]),
        (None, [RestartFate.UNKNOWN] * 5),
    ],
)
def test_each_run_under_way_is_named_with_what_becomes_of_it(
    build: Callable[..., ConfigurationRestart], writer: Actor, takes_workers: bool | None, fates: list[RestartFate]
) -> None:
    """A running ``library-index`` was killed by a restart whose question did not name it (dev, 2026-12-26)."""
    lines = build(_EVERY, takes_workers).effects(writer)

    assert [(line.kind, line.command, line.dry_run) for line in lines] == [
        (RunKind.MAINTENANCE, "library-index", False),
        (RunKind.JOB, "library-gc", True),
        (RunKind.JOB, "search", False),
        (RunKind.PIPELINE, None, False),
        (RunKind.TUNNEL, None, False),
    ]
    assert [line.fate for line in lines] == fates


def test_nothing_under_way_asks_pm2_nothing(config_dir: Path, tmp_path: Path, writer: Actor) -> None:
    """The listing takes a second or two: it is not waited for when there is nothing to say."""

    def asked(app: str) -> bool | None:
        raise AssertionError("PM2 was asked")

    restart = ConfigurationRestart(
        config_dir,
        env_path=tmp_path / ".env",
        boots=AppStore(tmp_path / "app.db").boots,
        environ=_NAMES,
        takes_workers=asked,
    )

    assert restart.effects(writer) == ()


def test_an_instance_that_names_no_app_and_an_actor_without_the_right_are_refused(
    build: Callable[..., ConfigurationRestart], writer: Actor, actor_with: Callable[..., Actor]
) -> None:
    """The refusals of the restart itself."""
    with pytest.raises(AppConflict) as refused:
        build((), None, {}).effects(writer)
    assert refused.value.code is RefusalCode.RESTART_NOT_CONFIGURED
    with pytest.raises(AppForbidden):
        build((), None).effects(actor_with(Right.CONFIGURATION_VIEW))


@pytest.mark.parametrize(("said", "takes"), [({"treekill": False}, False), ({"treekill": True}, True), ({}, True)])
def test_pm2_s_own_setting_is_read(monkeypatch: pytest.MonkeyPatch, said: dict[str, bool], takes: bool) -> None:
    """``treekill`` as PM2 has it now; PM2's default, on, where it says none. An app it does not list says nothing."""
    listed: list[dict[str, Any]] = [{"name": "a-supervisor", "pid": 1, "pm2_env": {"status": "online", **said}}]

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(listed), stderr="")

    monkeypatch.setattr("personalscraper.app.system.components.subprocess.run", run)

    assert supervisor_takes_workers("a-supervisor") is takes
    assert supervisor_takes_workers("another") is None

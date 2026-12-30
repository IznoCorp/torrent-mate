"""The restart: the web and the supervisor of this environment, and nothing else. No real PM2 call."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.composition import record_configuration_boot
from personalscraper.app.configuration import restart as restart_module
from personalscraper.app.configuration.events import ConfigurationChanged
from personalscraper.app.configuration.restart import (
    BootProcess,
    ConfigurationRestart,
    boot_digests,
    record_boot,
)
from personalscraper.app.errors import AppConflict, AppForbidden, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import Event, EventBus

_NAMES = {"PERSONALSCRAPER_PM2_NAME": "a-web", "PERSONALSCRAPER_PM2_SUPERVISOR": "a-supervisor"}


def test_a_process_that_starts_says_it(test_config: Config, config_dir: Path) -> None:
    """The screen that says a restart is owed hears that it was made, and by an event naming nothing."""
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    bus = EventBus()
    said: list[Event] = []
    bus.subscribe(Event, said.append)

    record_configuration_boot(test_config, BootProcess.WEB, config_dir=config_dir, event_bus=bus)

    (event,) = said
    assert isinstance(event, ConfigurationChanged)
    assert event.file is None


class _Child:
    """A spawned restart, running until the test says it ended."""

    def __init__(self) -> None:
        self.status: int | None = None

    def poll(self) -> int | None:
        return self.status


class _Spawner:
    """Records what would have been run."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.children: list[_Child] = []

    def __call__(self, command: list[str]) -> _Child:
        self.commands.append(command)
        self.children.append(_Child())
        return self.children[-1]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """Give a fresh ``app.db``.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def build(config_dir: Path, tmp_path: Path, store: AppStore) -> Callable[..., ConfigurationRestart]:
    """Give the builder of a restart over a given process environment.

    Args:
        config_dir: The configuration directory.
        tmp_path: Pytest temp directory.
        store: The store.

    Returns:
        A function of the environment and the spawner.
    """

    def make(environ: dict[str, str], spawn: _Spawner) -> ConfigurationRestart:
        return ConfigurationRestart(
            config_dir, env_path=tmp_path / ".env", boots=store.boots, environ=environ, spawn=spawn
        )

    return make


@pytest.fixture
def writer(actor_with: Callable[..., Actor]) -> Actor:
    """Give an actor who may write the configuration.

    Args:
        actor_with: The actor builder.

    Returns:
        The actor.
    """
    return actor_with(Right.CONFIGURATION_WRITE)


def test_the_two_names_of_this_environment_and_no_other_are_restarted(
    build: Callable[..., ConfigurationRestart], writer: Actor
) -> None:
    """The supervisor first: restarting the web ends the process that asked."""
    spawn = _Spawner()

    build(_NAMES, spawn).restart(writer)

    assert spawn.commands == [["sh", "-c", "sleep 0.5; pm2 restart a-supervisor; pm2 restart a-web"]]


@pytest.mark.parametrize("missing", ["PERSONALSCRAPER_PM2_NAME", "PERSONALSCRAPER_PM2_SUPERVISOR"])
def test_an_unset_name_refuses_the_restart(
    build: Callable[..., ConfigurationRestart], writer: Actor, missing: str
) -> None:
    """409 ``restart.not_configured``: neither process is restarted alone."""
    spawn = _Spawner()

    with pytest.raises(AppConflict) as refused:
        build({key: value for key, value in _NAMES.items() if key != missing}, spawn).restart(writer)

    assert refused.value.code is RefusalCode.RESTART_NOT_CONFIGURED
    assert spawn.commands == []


def test_a_second_press_while_one_is_scheduled_spawns_nothing(
    build: Callable[..., ConfigurationRestart], writer: Actor
) -> None:
    """The same answer, one restart; once it ended without taking the process, a press asks again."""
    spawn = _Spawner()
    restart = build(_NAMES, spawn)

    restart.restart(writer)
    restart.restart(writer)
    assert len(spawn.commands) == 1

    spawn.children[0].status = 1
    restart.restart(writer)
    assert len(spawn.commands) == 2


def test_a_reader_cannot_restart(build: Callable[..., ConfigurationRestart], actor_with: Callable[..., Actor]) -> None:
    """``configuration.view`` restarts nothing."""
    spawn = _Spawner()

    with pytest.raises(AppForbidden):
        build(_NAMES, spawn).restart(actor_with(Right.CONFIGURATION_VIEW))

    assert spawn.commands == []


def test_the_restart_is_detached_from_the_process_that_asks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A session of its own, its output appended to a log the next press does not erase."""
    seen: dict[str, Any] = {}

    def popen(command: list[str], **kwargs: Any) -> _Child:
        seen.update(kwargs, command=command)
        return _Child()

    monkeypatch.setattr(restart_module.subprocess, "Popen", popen)
    monkeypatch.setattr(restart_module.tempfile, "gettempdir", lambda: str(tmp_path))

    restart_module.spawn_detached(["sh", "-c", "true"])

    assert seen["start_new_session"] is True
    assert seen["command"] == ["sh", "-c", "true"]
    assert (tmp_path / "torrentmate-restart-web.log").stat().st_mode & 0o777 == 0o600


def test_a_process_records_what_it_loaded_at_its_start(config_dir: Path, tmp_path: Path, store: AppStore) -> None:
    """The row holds the digests of every file and of the env file."""
    env_path = tmp_path / ".env"
    env_path.write_text("TMDB_API_KEY=first\n", encoding="utf-8")

    record_boot(store.boots, BootProcess.WEB, config_dir=config_dir, env_path=env_path, clock=lambda: 100.0)

    boot = store.boots.get("web")
    assert boot is not None
    assert boot.booted_at == 100.0
    assert boot.digests == boot_digests(config_dir, env_path)


def test_a_restart_is_owed_once_a_file_read_at_boot_differs(
    build: Callable[..., ConfigurationRestart], config_dir: Path, tmp_path: Path, store: AppStore
) -> None:
    """What every write answers: nothing after the boots, owed after a change, never for the schedules."""
    restart = build(_NAMES, _Spawner())
    record_boot(store.boots, BootProcess.WEB, config_dir=config_dir, env_path=tmp_path / ".env")
    assert restart.owed() is False

    schedules = config_dir / "schedules.json5"
    schedules.write_text(schedules.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert restart.owed() is False

    paths = config_dir / "paths.json5"
    loaded = paths.read_text(encoding="utf-8")
    paths.write_text(loaded.replace("./.data", "./.other"), encoding="utf-8")
    assert restart.owed() is True
    paths.write_text(loaded, encoding="utf-8")
    assert restart.owed() is False


def test_a_value_put_back_owes_no_restart_however_it_is_written(
    build: Callable[..., ConfigurationRestart], config_dir: Path, tmp_path: Path, store: AppStore
) -> None:
    """The page writes ``4`` where the file said ``4.0``: the same value, the notice stayed (2026-12-27)."""
    restart = build(_NAMES, _Spawner())
    encoding = config_dir / "encoding.json5"
    loaded = encoding.read_text(encoding="utf-8")
    assert "max_size_movie_gb: 4.0" in loaded
    record_boot(store.boots, BootProcess.WEB, config_dir=config_dir, env_path=tmp_path / ".env")

    encoding.write_text(loaded.replace("max_size_movie_gb: 4.0", "max_size_movie_gb: 4.5"), encoding="utf-8")
    assert restart.owed() is True

    encoding.write_text(loaded.replace("max_size_movie_gb: 4.0", "max_size_movie_gb: 4"), encoding="utf-8")
    assert restart.owed() is False


def test_the_order_of_a_list_is_a_value(
    build: Callable[..., ConfigurationRestart], config_dir: Path, tmp_path: Path, store: AppStore
) -> None:
    """An order changed is a preference changed: the restart is owed."""
    restart = build(_NAMES, _Spawner())
    encoding = config_dir / "encoding.json5"
    encoding.write_text('{ library: { audio: { profile_priority: ["vf", "multi"] } } }', encoding="utf-8")
    record_boot(store.boots, BootProcess.WEB, config_dir=config_dir, env_path=tmp_path / ".env")

    encoding.write_text('{ library: { audio: { profile_priority: ["multi", "vf"] } } }', encoding="utf-8")
    assert restart.owed() is True

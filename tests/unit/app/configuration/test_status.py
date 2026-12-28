"""The restart owed: what a process loaded at its start against the files as they are now."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import json5
import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.restart import (
    BootProcess,
    ConfigurationRestart,
    RestartStatus,
    boot_digests,
)
from personalscraper.app.errors import AppForbidden
from personalscraper.app.store.boot_repository import ConfigurationBoot
from personalscraper.app.store.store import AppStore


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """Give a fresh ``app.db`` on ``tmp_path``.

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
def env_path(tmp_path: Path) -> Path:
    """Give an env file of the test's own.

    Args:
        tmp_path: Pytest temp directory.

    Returns:
        Its path.
    """
    path = tmp_path / ".env"
    path.write_text("TMDB_API_KEY=first\n", encoding="utf-8")
    return path


@pytest.fixture
def restart(config_dir: Path, env_path: Path, store: AppStore) -> ConfigurationRestart:
    """Give the reader over the test's directory, env file and store.

    Args:
        config_dir: The configuration directory.
        env_path: The env file.
        store: The app store.

    Returns:
        The reader.
    """
    return ConfigurationRestart(config_dir, env_path=env_path, boots=store.boots)


@pytest.fixture
def boot(config_dir: Path, env_path: Path, store: AppStore) -> Callable[[BootProcess], None]:
    """Give what records that a process started on the files as they are.

    Args:
        config_dir: The configuration directory.
        env_path: The env file.
        store: The app store.

    Returns:
        A function of the process.
    """

    def record(process: BootProcess) -> None:
        """Record one start.

        Args:
            process: The process that started.
        """
        digests = boot_digests(config_dir, env_path)
        store.boots.save(ConfigurationBoot(process=process, booted_at=1.0, digests=digests))

    return record


def _touch(path: Path) -> None:
    """Change what a file holds, creating it when absent.

    Args:
        path: The file.
    """
    held = json5.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    path.write_text(json.dumps({**held, "touched": True}), encoding="utf-8")


#: What the status answers while nothing is owed, on an instance that names no app.
_NOTHING_OWED = RestartStatus(restart_required=False, processes=(), files=(), restart_available=False)


def test_files_as_loaded_ask_for_nothing(
    restart: ConfigurationRestart, boot: Callable[[BootProcess], None], actor_with: Callable[..., Actor]
) -> None:
    """Both processes hold what is on disk."""
    boot(BootProcess.WEB)
    boot(BootProcess.SUPERVISOR)

    assert restart.status(actor_with(Right.CONFIGURATION_VIEW)) == _NOTHING_OWED


def test_a_changed_pipeline_file_asks_a_restart_of_the_supervisor(
    config_dir: Path,
    restart: ConfigurationRestart,
    boot: Callable[[BootProcess], None],
    actor_with: Callable[..., Actor],
) -> None:
    """The supervisor holds the bound it booted with; a process that recorded no start owes nothing."""
    boot(BootProcess.SUPERVISOR)
    _touch(config_dir / "pipeline.json5")

    assert restart.status(actor_with(Right.SYSTEM_VIEW)) == RestartStatus(
        restart_required=True, processes=("supervisor",), files=("pipeline",), restart_available=False
    )
    assert restart.stale_files() == {"pipeline"}


def test_a_changed_schedules_file_asks_for_none(
    config_dir: Path,
    restart: ConfigurationRestart,
    boot: Callable[[BootProcess], None],
    actor_with: Callable[..., Actor],
) -> None:
    """The scheduler reads its file again when it changes."""
    boot(BootProcess.SUPERVISOR)
    _touch(config_dir / "schedules.json5")

    assert restart.status(actor_with(Right.CONFIGURATION_VIEW)) == _NOTHING_OWED
    assert restart.stale_files() == frozenset()


@pytest.mark.parametrize(
    ("file", "key", "value", "owed"),
    [
        ("acquire", "max_release_size_gb", 12.0, False),
        ("acquire", "freeleech_only_trackers", ["c411"], False),
        ("acquire", "accepted_audio", ["VOSTFR"], False),
        ("acquire", "bandwidth", {"global_up": 1}, False),
        ("acquire", "cadence", {"cutoff_days": 12}, True),
        ("tracker", "max_per_tracker", 7, False),
        ("tracker", "priority", ["c411"], True),
    ],
)
def test_a_restart_is_owed_for_what_a_running_process_holds_alone(
    config_dir: Path,
    restart: ConfigurationRestart,
    boot: Callable[[BootProcess], None],
    file: str,
    key: str,
    value: object,
    owed: bool,
) -> None:
    """The size ceiling asked for a restart, while each search loads the files as it starts.

    Args:
        config_dir: The configuration directory.
        restart: The reader.
        boot: Records a process's start.
        file: The file saved, and its section.
        key: The setting changed.
        value: Its new value.
        owed: Whether a running process holds the old one.
    """
    boot(BootProcess.WEB)
    boot(BootProcess.SUPERVISOR)
    path = config_dir / f"{file}.json5"
    held = json5.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    path.write_text(json.dumps({**held, file: {**held.get(file, {}), key: value}}), encoding="utf-8")

    assert restart.owed() is owed


def test_only_the_process_started_before_the_change_owes_a_restart(
    config_dir: Path,
    restart: ConfigurationRestart,
    boot: Callable[[BootProcess], None],
    actor_with: Callable[..., Actor],
) -> None:
    """The one restarted since has loaded the new file."""
    boot(BootProcess.SUPERVISOR)
    _touch(config_dir / "web.json5")
    boot(BootProcess.WEB)

    assert restart.status(actor_with(Right.CONFIGURATION_VIEW)).processes == ("supervisor",)


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda config_dir, env_path: env_path.write_text("TMDB_API_KEY=second\n"), id="secret"),
        pytest.param(lambda config_dir, env_path: env_path.unlink(), id="env file removed"),
        pytest.param(lambda config_dir, env_path: _touch(config_dir / "local.json5"), id="local added"),
        pytest.param(lambda config_dir, env_path: _touch(config_dir / "config.json5"), id="master"),
        pytest.param(lambda config_dir, env_path: (config_dir / "web.json5").unlink(), id="overlay removed"),
    ],
)
def test_every_file_read_at_boot_counts(
    config_dir: Path,
    env_path: Path,
    restart: ConfigurationRestart,
    boot: Callable[[BootProcess], None],
    actor_with: Callable[..., Actor],
    change: Callable[[Path, Path], object],
) -> None:
    """A secret reaches a worker only once the supervisor restarts; a new or gone file counts too."""
    boot(BootProcess.SUPERVISOR)

    change(config_dir, env_path)

    assert restart.status(actor_with(Right.CONFIGURATION_VIEW)).restart_required is True


def test_the_status_asks_for_configuration_view_or_system_view(
    restart: ConfigurationRestart, actor_with: Callable[..., Actor]
) -> None:
    """The Trackers page's right does not open it."""
    with pytest.raises(AppForbidden):
        restart.status(actor_with(Right.TRACKERS_VIEW))

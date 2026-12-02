"""The web, watcher and grab processes subscribe the context's tracker health to their bus (K5 P11b).

``build_app_context`` hands every process a ``TrackerHealth`` wired into its tracker registry; what it hears from
the bus (a refused download, a tracker's breaker) is recorded only in the processes that attach it. Each test
runs one process's entry point over a context whose health is a mock, and reads that the health was attached to
the context's own bus; it fails when the process's ``attach_tracker_health`` call is removed.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from personalscraper.cli import app as cli_app
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_PATCH_RESOLVE_PATH = "personalscraper.conf.loader.resolve_config_path"


@pytest.fixture
def cli_runner() -> CliRunner:
    """Build the project's CLI runner.

    Returns:
        The runner.
    """
    from tests.conftest import make_cli_runner

    return make_cli_runner()


def _context() -> MagicMock:
    """Build an application context with no torrent client, no acquire handle and a mock tracker health.

    Returns:
        The context.
    """
    return MagicMock(event_bus=EventBus(), acquire=None, torrent_client=None)


def test_web_attaches_the_tracker_health(cli_runner: CliRunner, test_config: Config) -> None:
    """``web`` subscribes the health to the bus its services share, before serving."""
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"dev_mode": True})})
    context = _context()
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=config),
        patch("personalscraper.commands.web.build_app_context", return_value=context),
        patch("personalscraper.commands.web.create_app"),
        patch("personalscraper.commands.web.uvicorn.run"),
        patch("personalscraper.commands.web.build_redis_publisher", return_value=None),
    ):
        result = cli_runner.invoke(cli_app, ["web"])

    assert result.exit_code == 0, result.output
    context.tracker_health.attach.assert_called_once_with(context.event_bus)


def test_supervise_attaches_the_tracker_health(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``supervise`` (the watcher's host) subscribes the health to its bus, before it runs."""
    from personalscraper.app.supervisor.supervisor import Supervisor
    from tests.commands.test_supervise import _staging

    context = _context()
    config = _staging(test_config, monkeypatch, "staging")
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=config),
        patch("personalscraper.cli.configure_logging"),
        patch("personalscraper.commands.supervise.build_app_context", return_value=context),
        patch("personalscraper.commands.supervise.build_redis_publisher", return_value=None),
        patch("personalscraper.commands.supervise.signal.signal"),
        patch.object(Supervisor, "run", lambda self, should_stop, sleep=None: self.stop()),
    ):
        result = cli_runner.invoke(cli_app, ["supervise"])

    assert result.exit_code == 0, result.output
    context.tracker_health.attach.assert_called_once_with(context.event_bus)


def test_watch_attaches_the_tracker_health(cli_runner: CliRunner, test_config: Config) -> None:
    """``watch`` subscribes the health to its bus right after the context is built, before it polls."""
    config = test_config.model_copy(update={"watch": test_config.watch.model_copy(update={"enabled": True})})
    context = _context()
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=config),
        patch("personalscraper.cli.configure_logging"),
        patch("personalscraper.commands.watch.build_app_context", return_value=context),
        patch("personalscraper.commands.watch.build_redis_publisher", return_value=None),
        patch("personalscraper.commands.watch.signal.signal"),
    ):
        result = cli_runner.invoke(cli_app, ["watch"])

    assert result.exit_code == 1, result.output  # no torrent client: the daemon stops after the wiring
    context.tracker_health.attach.assert_called_once_with(context.event_bus)


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "run"])
def test_grab_attaches_the_tracker_health(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, dry_run: bool
) -> None:
    """``grab``, dry run or not, subscribes the health to its bus before it searches."""
    context = _context()

    @contextmanager
    def boundary(config: Config, settings: object, *, build_torrent_client: bool = False) -> Iterator[MagicMock]:
        yield context

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", boundary)
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=test_config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
        patch("personalscraper.cli.configure_logging"),
        patch("personalscraper.commands.grab.acquisition_queue.supervised", return_value=False),
        patch("personalscraper.commands.grab.cli_run_row"),
        patch("personalscraper.commands.grab.build_redis_publisher", return_value=None),
        patch("personalscraper.commands.grab._build_acq_telegram_subscriber", return_value=None),
    ):
        result = cli_runner.invoke(cli_app, ["grab", *(["--dry-run"] if dry_run else [])])

    assert result.exit_code == 1, result.output  # no acquire handle: the pass stops after the wiring
    context.tracker_health.attach.assert_called_once_with(context.event_bus)

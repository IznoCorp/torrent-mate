"""``personalscraper web`` — the daemon announces what a person does by hand on the event stream.

The supervisor and the workers stream their bus to Redis; the web process, where a resume, a
requeue or an abandon is asked, streams its own the same way and closes the publisher when it stops.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from personalscraper.cli import app as cli_app
from personalscraper.conf.models.config import Config


def test_the_daemon_streams_its_bus_and_closes_the_publisher_when_it_stops(test_config: Config) -> None:
    """The publisher is built over the app context's bus, and closed once uvicorn returns.

    Args:
        test_config: The synthetic configuration.
    """
    from tests.conftest import make_cli_runner

    runner: CliRunner = make_cli_runner()
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"dev_mode": True})})
    context = MagicMock()
    publisher = MagicMock()
    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=config.paths.data_dir / "fake.json5"),
        patch("personalscraper.conf.loader.load_config", return_value=config),
        patch("personalscraper.commands.web.build_app_context", return_value=context),
        patch("personalscraper.commands.web.create_app"),
        patch("personalscraper.commands.web.uvicorn.run") as run,
        patch("personalscraper.commands.web.build_redis_publisher", return_value=publisher) as build,
    ):
        result = runner.invoke(cli_app, ["web"])

    assert result.exit_code == 0, result.output
    build.assert_called_once_with(context.event_bus, config.web, origin="web")
    run.assert_called_once()
    publisher.close.assert_called_once_with()

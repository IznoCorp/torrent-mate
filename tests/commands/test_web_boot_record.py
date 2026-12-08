"""``personalscraper web`` — the preprod's web records what it loaded, a web without v1 writes nothing.

The preprod runs ``web``, not ``serve-v1``: this is its only boot record, and the restart status
compares the files with it. Prod runs the same command with v1 off.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from personalscraper.app.configuration.restart import BootProcess
from personalscraper.cli import app as cli_app
from personalscraper.conf.models.config import Config


@pytest.mark.parametrize(
    ("v1_enabled", "recorded"),
    [(True, [BootProcess.WEB]), (False, [])],
)
def test_only_a_web_serving_v1_records_its_boot(
    test_config: Config, v1_enabled: bool, recorded: list[BootProcess]
) -> None:
    """With v1 on, the web's boot is written; with v1 off, nothing is.

    Args:
        test_config: The synthetic configuration.
        v1_enabled: Whether v1 is mounted.
        recorded: The processes whose boot is written.
    """
    from tests.conftest import make_cli_runner

    web = test_config.web.model_copy(update={"dev_mode": True, "v1_enabled": v1_enabled})
    config = test_config.model_copy(update={"web": web})
    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=config.paths.data_dir / "fake.json5"),
        patch("personalscraper.conf.loader.load_config", return_value=config),
        patch("personalscraper.commands.web.build_app_context", return_value=MagicMock()),
        patch("personalscraper.commands.web.create_app"),
        patch("personalscraper.commands.web.uvicorn.run"),
        patch("personalscraper.commands.web.build_redis_publisher", return_value=None),
        patch("personalscraper.commands.web.record_configuration_boot") as record,
    ):
        result = make_cli_runner().invoke(cli_app, ["web"])

    assert result.exit_code == 0, result.output
    assert [call.args[1] for call in record.call_args_list] == recorded

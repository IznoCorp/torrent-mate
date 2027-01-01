"""``personalscraper remote-devices`` — the identifiers to write in ``playback.remote_devices``; it only reads."""

from __future__ import annotations

from unittest.mock import patch

from personalscraper.cli import app as cli_app
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from tests._doubles.plex_server import FakePlex, fake_plex
from tests.conftest import make_cli_runner

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_PATCH_RESOLVE_PATH = "personalscraper.conf.loader.resolve_config_path"


def _run(server: FakePlex, test_config: Config) -> str:
    """The command's output against the fake server."""
    settings = Settings(_env_file=None, plex_url=server.url, plex_token="owner-token")  # type: ignore[call-arg]
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=test_config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
        patch("personalscraper.conf.plex_scope.library_settings", return_value=settings),
    ):
        result = make_cli_runner().invoke(cli_app, ["remote-devices"])
    assert result.exit_code == 0, result.output
    return result.output


def test_the_devices_plex_lists_are_printed_with_their_identifiers(test_config: Config) -> None:
    """One line a device; nothing but a GET."""
    with fake_plex() as server:
        server.json(
            "/clients",
            {"Server": [{"machineIdentifier": "atv-1", "name": "Living room", "product": "Plex for Apple TV"}]},
        )

        output = _run(server, test_config)
        server.json("/clients", {"size": 0})
        empty = _run(server, test_config)

        assert {one.method for one in server.requests} == {"GET"}
    assert "atv-1" in output and "Living room" in output and "Plex for Apple TV" in output
    assert "owner-token" not in output
    assert "atv-1" not in empty

"""Which devices an environment may command: in a sandbox, only those listed."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.conf.models.playback import PlaybackConfig
from personalscraper.conf.remote_scope import may_command


def _config(devices: list[str] | None) -> Config:
    """A configuration whose playback settings list those devices."""
    return cast(Config, SimpleNamespace(playback=PlaybackConfig(remote_devices=devices)))


def test_the_remote_is_on_and_lists_no_device_unless_told() -> None:
    """The defaults."""
    assert (PlaybackConfig().remote, PlaybackConfig().remote_devices) == (True, None)


def test_development_commands_no_device_that_is_not_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Automated trials run there beside the real Plex server: an unlisted television is never acted on."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")

    assert not may_command(_config(None), "tv-1")
    assert not may_command(_config([]), "tv-1")
    assert not may_command(_config(["tv-2"]), "tv-1")
    assert may_command(_config(["tv-1"]), "tv-1")


@pytest.mark.parametrize("environment", ["prod", "staging"])
def test_every_announced_device_is_commanded_unless_a_list_is_written(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """A list narrows it."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)

    assert may_command(_config(None), "tv-1")
    assert not may_command(_config(["tv-2"]), "tv-1")
    assert not may_command(_config([]), "tv-1")


def test_a_device_without_an_identifier_is_never_commanded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing names it."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")

    assert not may_command(_config(None), "")

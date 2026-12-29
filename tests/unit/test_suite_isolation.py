"""What the suite's own ``conftest.py`` guarantees: a folder keeps its fixtures, no torrent client is reached."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent import build_active_torrent_client
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig

_ROOT = Path(__file__).resolve().parents[2]


def test_a_folder_left_and_come_back_to_keeps_its_fixtures() -> None:
    """The commands' tests given after a file of ``tests/`` read ``config.example`` and its torrent client."""
    given = ["tests/commands/test_sort_e2e.py", "tests/test_config.py", "tests/commands/test_pipeline_commands.py"]
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-k", "test_trailer_step_failed_exit_2"]

    run = subprocess.run([*command, *given], cwd=_ROOT, capture_output=True, text=True, timeout=120)

    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.parametrize("client", ["qbittorrent", "transmission"])
def test_no_test_holds_the_credentials_of_a_torrent_client(client: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """An enabled client is refused before any connection is tried."""
    monkeypatch.setattr("socket.socket.connect", lambda *_: pytest.fail("a connection was tried"))
    config = TorrentConfig(active=client, clients={client: TorrentClientEntry(enabled=True)})

    with pytest.raises(ApiError, match="Missing required credentials"):
        build_active_torrent_client(config)

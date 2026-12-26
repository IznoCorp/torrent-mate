"""A port is a TCP port: the model refuses what no socket can listen on."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from personalscraper.conf.models.api_config import TorrentClientEntry
from personalscraper.conf.models.web import WebConfig


@pytest.mark.parametrize("port", [0, -1, 65536, 99999])
def test_the_web_port_outside_the_tcp_range_is_refused(port: int) -> None:
    """Preprod reading of 2026-12-26: ``web.port`` was a bare ``int``, so 99999 and 0 were written to the file."""
    with pytest.raises(ValidationError):
        WebConfig(port=port)


@pytest.mark.parametrize("port", [0, 65536])
def test_a_torrent_client_port_outside_the_tcp_range_is_refused(port: int) -> None:
    """The client's WebUI port is held to the same range."""
    with pytest.raises(ValidationError):
        TorrentClientEntry(port=port)


@pytest.mark.parametrize("port", [1, 8710, 65535])
def test_a_port_inside_the_tcp_range_is_taken(port: int) -> None:
    """The bounds are inclusive."""
    assert WebConfig(port=port).port == port
    assert TorrentClientEntry(port=port).port == port

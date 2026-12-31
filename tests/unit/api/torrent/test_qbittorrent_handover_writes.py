"""The two writes the handover needs of qBittorrent, each kept inside the client's own scope."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api.torrent.qbittorrent import QBitClient
from personalscraper.conf.models.api_config import TorrentScope


def _client(category: str) -> tuple[QBitClient, Any]:
    """A scoped client over a double holding one torrent of a category.

    Args:
        category: The torrent's category.

    Returns:
        The client and the double.
    """
    client = QBitClient.__new__(QBitClient)
    raw = MagicMock()
    raw.torrents_info.return_value = [MagicMock(hash="aaaa", category=category)]
    client._client = raw
    client._scope = TorrentScope(category="tm-preprod", download_root=Path("/dl"), instance_tags=("tm-preprod",))
    return client, raw


def test_the_scopes_own_torrent_is_moved_and_loses_its_category() -> None:
    """Both writes reach qBittorrent with the hash."""
    client, raw = _client("tm-preprod")

    client.set_location(["aaaa"], Path("/complete"))
    client.set_category("aaaa", "")

    raw.torrents_setLocation.assert_called_once_with(torrent_hashes=["aaaa"], location="/complete")
    raw.torrents_setCategory.assert_called_once_with(torrent_hashes="aaaa", category="")


@pytest.mark.parametrize("category", ["", "tm-dev"])
def test_another_instances_torrent_is_neither_moved_nor_recategorised(category: str) -> None:
    """Production's and dev's torrents are left as they are."""
    client, raw = _client(category)

    client.set_location(["aaaa"], Path("/complete"))
    client.set_category("aaaa", "tm-preprod")

    raw.torrents_setLocation.assert_not_called()
    raw.torrents_setCategory.assert_not_called()

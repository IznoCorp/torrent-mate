"""A real sandbox-scoped ``QBitClient`` over a stubbed ``qbittorrentapi``, for the tests of what a scoped listing hides.

The client is built through ``build_client`` from a sandbox's scope, so its listings keep to the sandbox's own
category exactly as the real one's do (audit 12 RS-2, OR-3): a test that drives a fake listing every torrent
cannot show a guard reading the scoped listing where it means the whole client.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from personalscraper.api.torrent.qbittorrent import QBitClient, build_client
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentScope

SANDBOX_CATEGORY = "tm-dev"
SANDBOX_SCOPE = TorrentScope(category=SANDBOX_CATEGORY, download_root=Path("/sandbox"), instance_tags=("tm-dev",))


def raw_torrent(
    info_hash: str,
    category: str,
    *,
    content_path: str,
    state: str = "uploading",
    progress: float = 1.0,
) -> SimpleNamespace:
    """Build a raw qBittorrent record as ``torrents_info`` answers it.

    Args:
        info_hash: The torrent's hash.
        category: Its qBittorrent category (``""`` is production's).
        content_path: Where its files are.
        state: qBittorrent's state string.
        progress: Its progress, 0.0 to 1.0.

    Returns:
        A record carrying the fields ``_torrent_item`` reads.
    """
    return SimpleNamespace(
        hash=info_hash,
        name="Show.S01E01",
        total_size=1000,
        progress=progress,
        state=state,
        content_path=content_path,
        save_path="/",  # a folder that exists: the download volume is mounted
        download_path="/",  # the incomplete folder the shared client states (row 717 round 2)
        category=category,
        ratio=0.0,
        added_on=1_700_000_000,
        tags="",
        num_complete=0,
        tracker="udp://tracker.test",
    )


def sandbox_client(raws: list[SimpleNamespace]) -> tuple[QBitClient, MagicMock]:
    """Build the sandbox's client over a shared qBittorrent that holds *raws*.

    Args:
        raws: Every torrent of the shared client, whoever's.

    Returns:
        The scoped client, and the stubbed ``qbittorrentapi`` client behind it (``torrents_delete`` records deletes).
    """

    def torrents_info(**kwargs: object) -> list[SimpleNamespace]:
        wanted = kwargs.get("torrent_hashes")
        return [t for t in raws if wanted is None or t.hash in wanted]

    with (
        patch("personalscraper.api.torrent.qbittorrent.requests.get") as get,
        patch("personalscraper.api.torrent.qbittorrent.qbittorrentapi.Client") as api_cls,
    ):
        get.return_value.status_code = 200
        api_cls.return_value.torrents_info.side_effect = torrents_info
        api_cls.return_value.transfer_info.return_value = {
            "connection_status": "connected",
            "dl_info_speed": 1,  # the client transfers: its network works (row 717)
            "up_info_speed": 0,
        }
        client = build_client(
            "qbittorrent", TorrentClientEntry(scope=SANDBOX_SCOPE), {"QBIT_USERNAME": "a", "QBIT_PASSWORD": "b"}
        )
    return client, api_cls.return_value

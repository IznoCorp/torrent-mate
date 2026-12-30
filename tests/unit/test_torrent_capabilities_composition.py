"""Torrent client capability composition tests (phase 13).

The monolithic ``TorrentClient`` Protocol was retired in sub-phase
13.1 ; ``QBitClient`` satisfies all 7 atomic capabilities.
"""

from __future__ import annotations

from personalscraper.api.torrent._contracts import (
    AuthenticatedClient,
    TorrentAdder,
    TorrentController,
    TorrentInspector,
    TorrentLimiter,
    TorrentLister,
    TorrentStateInspector,
)
from personalscraper.api.torrent.qbittorrent import QBitClient


def _qbit() -> QBitClient:
    return QBitClient(host="http://localhost", port=8080, username="u", password="p")


def test_qbit_client_is_torrent_lister() -> None:
    """``QBitClient`` satisfies :class:`TorrentLister`."""
    assert isinstance(_qbit(), TorrentLister)


def test_qbit_client_is_torrent_inspector() -> None:
    """``QBitClient`` satisfies :class:`TorrentInspector`."""
    assert isinstance(_qbit(), TorrentInspector)


def test_qbit_client_is_authenticated_client() -> None:
    """QBittorrent requires an explicit login → satisfies AuthenticatedClient."""
    assert isinstance(_qbit(), AuthenticatedClient)


def test_qbit_client_is_torrent_state_inspector() -> None:
    """``QBitClient`` satisfies :class:`TorrentStateInspector`."""
    assert isinstance(_qbit(), TorrentStateInspector)


def test_qbit_client_is_torrent_controller() -> None:
    """``QBitClient`` satisfies :class:`TorrentController`."""
    assert isinstance(_qbit(), TorrentController)


def test_monolithic_torrent_client_protocol_dropped() -> None:
    """The legacy ``TorrentClient`` Protocol no longer exists in ``_base.py``."""
    import personalscraper.api.torrent._base as base_mod

    assert not hasattr(base_mod, "TorrentClient"), (
        "TorrentClient(Protocol) was supposed to be dropped in sub-phase 13.1"
    )


# ---------------------------------------------------------------------------
# TorrentAdder / TorrentLimiter — D1/D2
# ---------------------------------------------------------------------------


def test_qbit_client_is_torrent_adder() -> None:
    """``QBitClient`` satisfies :class:`TorrentAdder`."""
    assert isinstance(_qbit(), TorrentAdder)


def test_qbit_client_is_torrent_limiter() -> None:
    """``QBitClient`` satisfies :class:`TorrentLimiter`.

    Design: docs/reference/architecture.md#torrent-family--capability-table
    Contract: In the torrent capability table, QBitClient composes both
    TorrentAdder and TorrentLimiter.
    """
    assert isinstance(_qbit(), TorrentLimiter)

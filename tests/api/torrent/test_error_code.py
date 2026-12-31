"""A torrent the client refuses carries a closed code, never the client's words (i18n W-1).

The qBittorrent mapper used to hand the interface a French sentence or the
client's own text; the text can carry a tracker URL, so only a code is read from it.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem
from personalscraper.api.torrent.qbittorrent import _torrent_item as qbit_item


def _qbit(state: str) -> TorrentItem:
    """Map a qBittorrent torrent in ``state``.

    Args:
        state: The raw qBittorrent state string.

    Returns:
        The mapped item.
    """
    mock = MagicMock()
    mock.state = state
    mock.content_path = "/x"
    mock.category = ""
    mock.added_on = 0
    return qbit_item(mock)


def test_the_closed_set_is_the_five_codes() -> None:
    """The wire's set is closed: the interface words exactly these."""
    assert {code.value for code in TorrentErrorCode} == {
        "client_error",
        "missing_files",
        "local_error",
        "tracker_error",
        "other",
    }


@pytest.mark.parametrize(
    ("state", "code"),
    [("error", TorrentErrorCode.CLIENT_ERROR), ("missingFiles", TorrentErrorCode.MISSING_FILES)],
)
def test_a_qbittorrent_broken_state_maps_to_its_code(state: str, code: TorrentErrorCode) -> None:
    """``error`` and ``missingFiles`` are codes, not the French sentence they used to be."""
    assert _qbit(state).error_code is code


def test_a_healthy_qbittorrent_state_has_no_code() -> None:
    """A normal torrent carries no code."""
    assert _qbit("uploading").error_code is None

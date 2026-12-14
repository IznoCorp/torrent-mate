"""A torrent the client refuses carries a closed code, never the client's words (i18n W-1).

The qBittorrent and Transmission mappers used to hand the interface a French sentence or the
client's own text; the text can carry a tracker URL, so only a code is read from it.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem
from personalscraper.api.torrent.qbittorrent import _torrent_item as qbit_item
from personalscraper.api.torrent.transmission import _torrent_item as transmission_item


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


def _transmission(error: int, error_string: str = "") -> TorrentItem:
    """Map a Transmission torrent whose daemon reports ``error``.

    Args:
        error: The daemon's error number (0 none, 1 tracker warning, 2 tracker error, 3 local error).
        error_string: The daemon's own text.

    Returns:
        The mapped item.
    """
    t = MagicMock()
    t.hash_string = "h"
    t.name = "n"
    t.total_size = 0
    t.percent_done = 0.0
    t.status = "stopped"
    t.download_dir = None
    t.added_date = None
    t.get_files.return_value = []
    t.labels = None
    t.ratio = 0.0
    t.error = error
    t.error_string = error_string
    return transmission_item(t)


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


@pytest.mark.parametrize(
    ("error", "code"),
    [(2, TorrentErrorCode.TRACKER_ERROR), (3, TorrentErrorCode.LOCAL_ERROR), (4, TorrentErrorCode.OTHER)],
)
def test_a_transmission_error_maps_to_its_code(error: int, code: TorrentErrorCode) -> None:
    """Transmission's ``error`` number is the code; its ``errorString`` is not served."""
    assert _transmission(error, "http://tracker.example/announce?passkey=secret").error_code is code


@pytest.mark.parametrize("error", [0, 1])
def test_a_transmission_without_error_or_with_a_warning_has_no_code(error: int) -> None:
    """``error=1`` is a transient tracker warning, not a refusal."""
    assert _transmission(error, "warning").error_code is None

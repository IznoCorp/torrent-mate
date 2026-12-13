"""K5 P5 — the T3 fields of ``TorrentItem`` read from a recorded qBittorrent ``torrents/info`` row.

The row is the recorded capture ``docs/reference/_samples/qbittorrent/torrents-info-completed.json``
(its passkey is already redacted there).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent.qbittorrent import _torrent_item

_SAMPLE = Path(__file__).resolve().parents[4] / "docs/reference/_samples/qbittorrent/torrents-info-completed.json"

#: The qBittorrent keys the five T3 fields come from.
_T3_KEYS = ("uploaded", "downloaded", "upspeed", "num_incomplete", "tracker")


def _recorded_row() -> dict[str, Any]:
    """Return the first recorded ``torrents/info`` row.

    Returns:
        The row as the Web API served it.
    """
    rows = json.loads(_SAMPLE.read_text(encoding="utf-8"))
    return dict(rows[0])


def _torrent(row: dict[str, Any]) -> SimpleNamespace:
    """Wrap a row the way ``qbittorrentapi.TorrentDictionary`` serves it: attribute access.

    Args:
        row: A ``torrents/info`` row.

    Returns:
        An object whose attributes are the row's keys (an absent key is an absent attribute).
    """
    return SimpleNamespace(**row)


def test_t3_fields_default_to_none() -> None:
    """A ``TorrentItem`` built without them carries ``None`` for the five (additive)."""
    item = TorrentItem(hash="h", name="n", size_bytes=1, progress=1.0, state="uploading")

    assert item.uploaded_bytes is None
    assert item.downloaded_bytes is None
    assert item.upload_speed is None
    assert item.swarm_leechers is None
    assert item.tracker_url is None


def test_five_fields_from_a_recorded_row() -> None:
    """The recorded row's ``uploaded``, ``downloaded``, ``upspeed``, ``num_incomplete`` and ``tracker`` map."""
    row = _recorded_row()

    item = _torrent_item(_torrent(row))

    assert item.uploaded_bytes == row["uploaded"] == 5134152158
    assert item.downloaded_bytes == row["downloaded"] == 4719993448
    assert item.upload_speed == row["upspeed"] == 0
    assert item.swarm_leechers == row["num_incomplete"] == 0
    assert item.tracker_url == row["tracker"]
    assert item.tracker_url.startswith("https://c411.org/announce")


def test_live_values_are_kept() -> None:
    """A non-zero upload speed and leecher count come through unchanged."""
    row = _recorded_row() | {"upspeed": 2_500_000, "num_incomplete": 7}

    item = _torrent_item(_torrent(row))

    assert item.upload_speed == 2_500_000
    assert item.swarm_leechers == 7


def test_absent_fields_are_none() -> None:
    """A row without the five keys leaves the five fields ``None``."""
    row = {key: value for key, value in _recorded_row().items() if key not in _T3_KEYS}

    item = _torrent_item(_torrent(row))

    assert item.uploaded_bytes is None
    assert item.downloaded_bytes is None
    assert item.upload_speed is None
    assert item.swarm_leechers is None
    assert item.tracker_url is None


@pytest.mark.parametrize("key", ["uploaded", "downloaded", "upspeed", "num_incomplete"])
def test_negative_or_non_numeric_counts_are_none(key: str) -> None:
    """A negative (qBittorrent's « unknown ») or non-numeric count is an honest ``None``."""
    field = {
        "uploaded": "uploaded_bytes",
        "downloaded": "downloaded_bytes",
        "upspeed": "upload_speed",
        "num_incomplete": "swarm_leechers",
    }[key]

    assert getattr(_torrent_item(_torrent(_recorded_row() | {key: -1})), field) is None
    assert getattr(_torrent_item(_torrent(_recorded_row() | {key: "n/a"})), field) is None


def test_empty_tracker_is_none() -> None:
    """QBittorrent serves ``""`` for a torrent with no working tracker: ``None``, never ``""``."""
    item = _torrent_item(_torrent(_recorded_row() | {"tracker": ""}))

    assert item.tracker_url is None


def test_tracker_url_stays_out_of_the_repr() -> None:
    """The announce URL carries the account's passkey: the item's ``repr`` (logs, tracebacks) omits it."""
    item = _torrent_item(_torrent(_recorded_row()))

    assert item.tracker_url is not None
    assert item.tracker_url not in repr(item)

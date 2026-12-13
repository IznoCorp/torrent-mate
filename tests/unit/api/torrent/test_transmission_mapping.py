"""K5 P5 — the T3 fields Transmission has: its upload rate; the rest stay ``None``."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import transmission_rpc

from personalscraper.api.torrent.transmission import _torrent_item


def _torrent(rate_upload: object = 1_200_000) -> MagicMock:
    """Build a MagicMock that mimics a ``transmission_rpc.Torrent`` serving ``rateUpload``.

    Args:
        rate_upload: What ``rate_upload`` yields (an int, or a value to degrade to ``None``).

    Returns:
        The mock.
    """
    t = MagicMock(spec=transmission_rpc.Torrent)
    t.hash_string = "abc123"
    t.name = "Test"
    t.total_size = 1_000_000
    t.percent_done = 1.0
    t.status = transmission_rpc.Status.SEEDING
    t.ratio = 0.0
    t.download_dir = "/data"
    t.added_date = 1712345678
    t.labels = None
    t.seconds_seeding = None
    t.rate_upload = rate_upload
    t.get_files = MagicMock(return_value=[MagicMock()])
    return t


def test_rate_upload_maps_to_upload_speed() -> None:
    """``rateUpload`` (bytes/s, already requested by every listing) is the upload speed."""
    assert _torrent_item(_torrent(1_200_000)).upload_speed == 1_200_000
    assert _torrent_item(_torrent(0)).upload_speed == 0


@pytest.mark.parametrize("raw", [-1, "n/a", None, True])
def test_rate_upload_junk_is_none(raw: object) -> None:
    """A negative, non-numeric, absent or boolean rate is an honest ``None``."""
    assert _torrent_item(_torrent(raw)).upload_speed is None


def test_rate_upload_not_requested_is_none() -> None:
    """A reply that did not request ``rateUpload`` raises ``KeyError`` in transmission-rpc: ``None``."""
    t = _torrent()
    # A MagicMock gets its own subclass per instance, so the property cannot leak to another test.
    type(t).rate_upload = property(lambda self: (_ for _ in ()).throw(KeyError("rateUpload")))

    assert _torrent_item(t).upload_speed is None


def test_the_other_four_stay_none() -> None:
    """Uploaded and downloaded volumes, swarm leechers and the announce URL are not requested: ``None``."""
    item = _torrent_item(_torrent())

    assert item.uploaded_bytes is None
    assert item.downloaded_bytes is None
    assert item.swarm_leechers is None
    assert item.tracker_url is None

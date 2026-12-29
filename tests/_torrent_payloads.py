"""Small torrent payloads: a real source, whose hash is derived from its own bytes as in production."""

from __future__ import annotations

import re

from personalscraper.api.torrent._base import TorrentSource

__all__ = ["payload", "payload_name"]


def payload(name: str) -> TorrentSource:
    """Build the smallest torrent file holding one named item.

    Args:
        name: The item's name, which alone makes the hash.

    Returns:
        The source.
    """
    raw = name.encode()
    return TorrentSource(
        file_bytes=b"d4:infod6:lengthi1e4:name%d:%s12:piece lengthi16384e6:pieces0:ee" % (len(raw), raw)
    )


def payload_name(source: TorrentSource) -> str:
    """Read back the name a payload was built with.

    Args:
        source: A source of :func:`payload`.

    Returns:
        The name.
    """
    found = re.search(rb"4:name(\d+):", source.file_bytes or b"")
    assert found is not None and source.file_bytes is not None
    return source.file_bytes[found.end() : found.end() + int(found[1])].decode()

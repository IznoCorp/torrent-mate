"""Real images, small enough to write by hundreds, made without any imaging library."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

from personalscraper.core.image_file import marked_stand_in

#: Images of each format, written by a real encoder (Pillow 13), by their file name.
SAMPLES: dict[str, bytes] = {
    name: base64.b64decode(content)
    for name, content in json.loads(
        (Path(__file__).parent / "fixtures" / "image_samples.json").read_text(encoding="utf-8")
    ).items()
}


def _segment(marker: int, data: bytes) -> bytes:
    """A JPEG's segment.

    Args:
        marker: Its code.
        data: What it holds.

    Returns:
        Its bytes.
    """
    return bytes([0xFF, marker]) + struct.pack(">H", len(data) + 2) + data


def jpeg(shade: int = 90, size: tuple[int, int] = (60, 90), comment: bytes = b"") -> bytes:
    """A whole grey JPEG, which any decoder reads.

    Args:
        shade: Its grey, which tells it from another.
        size: Its width and height, a poster's by default.
        comment: What it says in a comment, right after its start; none when empty.

    Returns:
        Its bytes.
    """
    width, height = size
    level = shade - 128
    category = abs(level).bit_length()
    # Each block of 8 by 8 is its first coefficient's difference with the block before, then « nothing else » (0).
    value = f"{level if level > 0 else level + (1 << category) - 1:0{category}b}" if category else ""
    bits = f"{category:04b}{value}0" + "00000" * (((width + 7) // 8) * ((height + 7) // 8) - 1)
    bits += "1" * (-len(bits) % 8)
    scan = bytes(int(bits[at : at + 8], 2) for at in range(0, len(bits), 8)).replace(b"\xff", b"\xff\x00")
    return (
        b"\xff\xd8"
        + (_segment(0xFE, comment) if comment else b"")
        + _segment(0xDB, b"\x00" + b"\x08" * 64)
        + _segment(0xC0, struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00")
        + _segment(0xC4, b"\x00" + bytes([0, 0, 0, 12] + [0] * 12) + bytes(range(12)))
        + _segment(0xC4, b"\x10" + bytes([1] + [0] * 15) + b"\x00")
        + _segment(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + scan
        + b"\xff\xd9"
    )


def comment_of(content: bytes) -> bytes:
    """What a JPEG of :func:`jpeg` says in its comment.

    Args:
        content: Its bytes.

    Returns:
        The comment.
    """
    return content[6 : 4 + struct.unpack_from(">H", content, 4)[0]]


def stand_in(shade: int = 30) -> bytes:
    """A JPEG marked as taken from the video.

    Args:
        shade: Its grey.

    Returns:
        Its bytes.
    """
    return marked_stand_in(jpeg(shade))

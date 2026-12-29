"""Real images, small enough to write by hundreds: what the application decodes before it writes."""

from __future__ import annotations

import io

from PIL import Image

from personalscraper.core.image_file import marked_stand_in


def jpeg(shade: int = 90, size: tuple[int, int] = (60, 90)) -> bytes:
    """A whole JPEG.

    Args:
        shade: Its grey, which tells it from another.
        size: Its width and height, a poster's by default.

    Returns:
        Its bytes.
    """
    content = io.BytesIO()
    Image.new("RGB", size, (shade, shade, shade)).save(content, "JPEG")
    return content.getvalue()


def stand_in(shade: int = 30) -> bytes:
    """A JPEG marked as taken from the video.

    Args:
        shade: Its grey.

    Returns:
        Its bytes.
    """
    return marked_stand_in(jpeg(shade))

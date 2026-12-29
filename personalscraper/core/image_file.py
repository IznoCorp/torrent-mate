"""An image file of a media folder: whether it can be shown, whether it stands in for a real one, how it is written.

A poster half downloaded is worse than none: every reader takes it for the poster, and nothing ever fetches it again.
So an image is decoded before it takes its place, written beside it, and renamed onto it; and the one in place is
judged by its content, never by its name alone.

An image the application took from the video, for want of one at any provider, carries its mark inside the file: the
mark follows it through every move, so a real image can replace it later while a person's never is.
"""

from __future__ import annotations

import io
import struct
import warnings
from enum import StrEnum
from pathlib import Path
from typing import Final

from PIL import Image

from personalscraper.io_utils import atomic_write_bytes

__all__ = [
    "ImageState",
    "UndecodableImage",
    "decodes",
    "fits",
    "image_state",
    "marked_stand_in",
    "state_of_start",
    "write_image",
]

#: The comment segment an image taken from the video carries, right after the JPEG's start.
_STAND_IN_MARK: Final = b"torrentmate:taken-from-the-video"
_JPEG_START: Final = b"\xff\xd8"
#: A picture wider than this many times its height is a banner.
_WIDEST: Final = 3
#: Enough of a file to hold its mark.
_START_BYTES: Final = 64
_COMMENT_MARKER: Final = b"\xff\xfe"


class UndecodableImage(ValueError):
    """What was received as an image cannot be decoded whole."""


class ImageState(StrEnum):
    """What is at an image's place."""

    ABSENT = "absent"
    REAL = "real"
    STAND_IN = "stand_in"
    BROKEN = "broken"
    #: The disk did not give it: nothing is known of it, and it is not to be replaced.
    UNREAD = "unread"

    @property
    def replaceable(self) -> bool:
        """Whether a real image may take its place.

        Returns:
            ``False`` for a real image, and for one that could not be read.
        """
        return self in (ImageState.ABSENT, ImageState.STAND_IN, ImageState.BROKEN)


def decodes(content: bytes) -> bool:
    """Whether an image decodes to its last pixel.

    Args:
        content: The file's bytes.

    Returns:
        ``False`` for no image, or a truncated or corrupted one.
    """
    try:
        with warnings.catch_warnings():
            # A very large picture is no broken one: its size alone only warns.
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content)) as image:
                image.load()
    except Image.DecompressionBombError:
        return True
    except Exception:  # noqa: BLE001 — a decoder raises what it likes on corrupted bytes: all of them say « no image »
        return False
    return True


def fits(content: bytes, *, upright: bool) -> bool:
    """Whether an image has the shape of its place: a banner is no poster, whatever its provider calls it.

    Args:
        content: The file's bytes, which decode.
        upright: Whether the place is a poster's; else it is a picture's, wide and no strip.

    Returns:
        Whether it does.
    """
    with Image.open(io.BytesIO(content)) as image:
        width, height = image.size
    return width < height if upright else height < width <= _WIDEST * height


def marked_stand_in(jpeg: bytes) -> bytes:
    """Mark a JPEG as taken from the video by the application.

    Args:
        jpeg: The JPEG.

    Returns:
        It, with the mark in a comment segment, which no viewer shows.

    Raises:
        UndecodableImage: It is no JPEG.
    """
    if not jpeg.startswith(_JPEG_START):
        raise UndecodableImage("a stand-in is a JPEG")
    segment = _COMMENT_MARKER + struct.pack(">H", len(_STAND_IN_MARK) + 2) + _STAND_IN_MARK
    return _JPEG_START + segment + jpeg[len(_JPEG_START) :]


def state_of_start(start: bytes) -> ImageState:
    """Tell a real image from one taken from the video, by the start of a file known to be whole.

    Args:
        start: Its first 64 bytes, or more.

    Returns:
        ``STAND_IN`` when it carries the mark, else ``REAL``.
    """
    marked = start[len(_JPEG_START) + 4 :].startswith(_STAND_IN_MARK)
    return ImageState.STAND_IN if marked else ImageState.REAL


def image_state(path: Path, *, whole: bool = True) -> ImageState:
    """Judge what is at an image's place by its content.

    Args:
        path: Its place.
        whole: Decode it; ``False`` reads its start alone, for a reader of many images: one cut short is then
            taken for a real one.

    Returns:
        The state; a place holding something else than a file is ``UNREAD``.
    """
    try:
        with path.open("rb") as file:
            content = file.read() if whole else file.read(_START_BYTES)
    except (FileNotFoundError, NotADirectoryError):
        return ImageState.ABSENT
    except OSError:
        return ImageState.UNREAD
    if not (decodes(content) if whole else content):
        return ImageState.BROKEN
    return state_of_start(content)


def write_image(path: Path, content: bytes) -> None:
    """Put an image in its place, whole or not at all.

    It is decoded first, written beside its place, then renamed onto it: a full disk or a kill leaves what was there.

    Args:
        path: Its place; its folder is created.
        content: The image.

    Raises:
        UndecodableImage: It does not decode: nothing was written.
        OSError: The disk refused it: what was there stays.
    """
    if not decodes(content):
        raise UndecodableImage(f"{path.name}: {len(content)} bytes that are no whole image")
    atomic_write_bytes(path, content)

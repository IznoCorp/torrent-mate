"""An image file of a media folder: whether it can be shown, whether it stands in for a real one, how it is written.

A poster half downloaded is worse than none: every reader takes it for the poster, and nothing ever fetches it again.
So an image is judged before it takes its place, written beside it, and renamed onto it; and the one in place is
judged by its content, never by its name alone.

Two judges. The structure alone, read here: the format by its signature, the size in its header, the end where the
format puts it. It finds what really happens, a download cut short, a page of a server, an empty file, and costs no
process: it is the one for a reader of many images. Then ``ffmpeg``, which decodes the one file about to be written or
replaced; it shows an image cut short as well as it can, so it never judges alone. When it cannot run, nothing is known
of the image: it is never called broken.

An image the application took from the video, for want of one at any provider, carries its mark inside the file: the
mark follows it through every move, so a real image can replace it later while a person's never is.
"""

from __future__ import annotations

import re
import struct
import subprocess
from enum import StrEnum
from pathlib import Path
from typing import Final, NamedTuple

from personalscraper.io_utils import atomic_write_bytes
from personalscraper.logger import get_logger

__all__ = [
    "ImageState",
    "UndecodableImage",
    "UnjudgedImage",
    "fits",
    "image_state",
    "marked_stand_in",
    "state_of_start",
    "write_image",
]

log = get_logger("core.image_file")

#: The comment segment an image taken from the video carries, right after the JPEG's start.
_STAND_IN_MARK: Final = b"torrentmate:taken-from-the-video"
_JPEG_START: Final = b"\xff\xd8"
#: A picture wider than this many times its height is a banner.
_WIDEST: Final = 3
#: No poster is as heavy: a file beyond is not read, and nothing is known of it.
_MOST_BYTES: Final = 64 * 1024 * 1024
#: The pixels ``ffmpeg`` is asked to decode at most: a header can announce any size.
_MOST_PIXELS: Final = 200_000_000
_DECODE_TIMEOUT_S: Final = 30
_COMMENT_MARKER: Final = b"\xff\xfe"
#: The next marker of a JPEG: in a scan's data, a stuffed byte and a restart are none.
_JPEG_MARKER: Final = re.compile(rb"\xff([^\x00\x01\xd0-\xd7\xff])")
_JPEG_FRAMES: Final = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_JPEG_END, _JPEG_SCAN = 0xD9, 0xDA
#: What ``ffmpeg`` says of a format it was built without.
_NOT_KNOWN: Final = re.compile(rb"no decoder found|decoder not found|unknown input format", re.IGNORECASE)
_PNG_START: Final = b"\x89PNG\r\n\x1a\n"
#: Images of other formats: a person may have put one, and it is not this module's to call broken.
_OTHER_STARTS: Final = (b"GIF87a", b"GIF89a", b"BM", b"II*\x00", b"MM\x00*", b"\xff\x0a", b"\x00\x00\x00\x0cJXL ")


class UndecodableImage(ValueError):
    """What was received as an image cannot be decoded whole."""


class UnjudgedImage(UndecodableImage):
    """What was received may be a whole image: nothing here could say so, and it was not put in another's place."""


class ImageState(StrEnum):
    """What is at an image's place."""

    ABSENT = "absent"
    REAL = "real"
    STAND_IN = "stand_in"
    BROKEN = "broken"
    #: The disk did not give it, or nothing here can judge it: it is not to be replaced.
    UNREAD = "unread"

    @property
    def replaceable(self) -> bool:
        """Whether a real image may take its place.

        Returns:
            ``False`` for a real image, and for one nothing is known of.
        """
        return self in (ImageState.ABSENT, ImageState.STAND_IN, ImageState.BROKEN)


class _Whole(NamedTuple):
    """An image that has its beginning and its end."""

    #: Its width and height; ``None`` for a format not read here.
    size: tuple[int, int] | None
    #: What ``ffmpeg`` reads it with; ``None`` lets it find out.
    demuxer: str | None


def _structure(content: bytes) -> _Whole | None:
    """Read an image's format, size and end, without decoding it. Bytes after its end are allowed.

    Args:
        content: The file's bytes, whatever they are.

    Returns:
        What it says; ``None`` for no image, or one cut short.
    """
    try:
        if content.startswith(_JPEG_START):
            size = _jpeg_size(content)
            return _Whole(size, "jpeg_pipe") if size else None
        if content.startswith(_PNG_START):
            size = _png_size(content)
            return _Whole(size, "png_pipe") if size else None
        if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            return _webp(content)
    except (struct.error, IndexError):
        # A length read past the file's end: it is cut short.
        return None
    return _Whole(None, None) if content.startswith(_OTHER_STARTS) or content[4:8] == b"ftyp" else None


def _jpeg_size(content: bytes) -> tuple[int, int] | None:
    """Walk a JPEG's segments to its end.

    Args:
        content: Its bytes.

    Returns:
        Its width and height; ``None`` when it has no frame, no scan or no end.

    Raises:
        struct.error: A segment's length is past the end.
    """
    size, scanned, position = None, False, len(_JPEG_START)
    while marker := _JPEG_MARKER.search(content, position):
        code, position = marker[1][0], marker.end()
        if code == _JPEG_END:
            return size if scanned and size and all(size) else None
        if code in _JPEG_FRAMES:
            height, width = struct.unpack_from(">HH", content, position + 3)
            size = (width, height)
        scanned = scanned or code == _JPEG_SCAN
        # A segment counts its own two bytes of length: the walk always goes forward.
        position += max(2, struct.unpack_from(">H", content, position)[0])
    return None


def _png_size(content: bytes) -> tuple[int, int] | None:
    """Walk a PNG's chunks to its last one.

    Args:
        content: Its bytes.

    Returns:
        Its width and height; ``None`` when it does not start with them, has no picture or no end.

    Raises:
        struct.error: A chunk's length is past the end.
    """
    size, pictured, position = None, False, len(_PNG_START)
    while True:
        length, name = struct.unpack_from(">I4s", content, position)
        if size is None:
            if name != b"IHDR":
                return None
            size = struct.unpack_from(">II", content, position + 8)
        pictured = pictured or name == b"IDAT"
        # Its name, its data and its checksum.
        position += 12 + length
        if position > len(content):
            return None
        if name == b"IEND":
            return size if pictured and all(size) else None


def _webp(content: bytes) -> _Whole | None:
    """Walk a WebP's chunks to the length its file announces.

    Args:
        content: Its bytes.

    Returns:
        What it says, an animated one as a format not read here; ``None`` when it has no picture or is cut short.

    Raises:
        struct.error: A chunk's length is past the end.
    """
    end = 8 + struct.unpack_from("<I", content, 4)[0]
    if end > len(content):
        return None
    position = 12
    while position + 8 <= end:
        name, length = struct.unpack_from("<4sI", content, position)
        data = position + 8
        if data + length > end:
            return None
        if name == b"ANMF":
            return _Whole(None, None)
        if name == b"VP8 ":
            if content[data + 3 : data + 6] != b"\x9d\x01\x2a":
                return None
            width, height = (one & 0x3FFF for one in struct.unpack_from("<HH", content, data + 6))
            return _Whole((width, height), "webp_pipe") if width and height else None
        if name == b"VP8L":
            if content[data] != 0x2F:
                return None
            bits = struct.unpack_from("<I", content, data + 1)[0]
            return _Whole(((bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1), "webp_pipe")
        position = data + length + length % 2
    return None


def _decoded(content: bytes, image: _Whole) -> bool | None:
    """Ask ``ffmpeg`` to decode an image.

    Args:
        content: Its bytes.
        image: Its structure.

    Returns:
        Whether it gives a picture; ``None`` when nothing can be said: ``ffmpeg`` is not there, was stopped, or does
        not know that format.
    """
    if image.size is not None and image.size[0] * image.size[1] > _MOST_PIXELS:
        return None
    command = [
        "ffmpeg", "-v", "error", "-threads", "1", "-protocol_whitelist", "pipe",
        *(["-f", image.demuxer] if image.demuxer else []), "-i", "pipe:0",
        "-map", "0:v:0", "-frames:v", "1", "-f", "framecrc", "-",
    ]  # fmt: skip
    try:
        done = subprocess.run(command, input=content, capture_output=True, timeout=_DECODE_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("image_decode_not_run", error=type(exc).__name__)
        return None
    # One line a picture, after comments.
    if done.returncode == 0 and any(line and not line.startswith(b"#") for line in done.stdout.splitlines()):
        return True
    unable = done.returncode < 0 or image.size is None or _NOT_KNOWN.search(done.stderr) is not None
    if unable:
        log.warning("image_decode_not_run", exit_code=done.returncode)
    return None if unable else False


def fits(content: bytes, *, upright: bool) -> bool:
    """Whether an image has the shape of its place: a banner is no poster, whatever its provider calls it.

    Args:
        content: The file's bytes.
        upright: Whether the place is a poster's; else it is a picture's, wide and no strip.

    Returns:
        Whether it does; an image whose size is not read here is not refused for it.
    """
    image = _structure(content)
    if image is None or image.size is None:
        return True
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


def image_state(path: Path, *, decode: bool = False) -> ImageState:
    """Judge what is at an image's place by its content.

    Args:
        path: Its place.
        decode: Have ``ffmpeg`` decode it too, for one about to be replaced or put in another's place; else its
            structure alone is read, for a reader of many images.

    Returns:
        The state; ``UNREAD`` for a place holding something else than a file, and for an image nothing here can judge.
    """
    try:
        with path.open("rb") as file:
            content = file.read(_MOST_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return ImageState.ABSENT
    except OSError:
        return ImageState.UNREAD
    if len(content) > _MOST_BYTES:
        return ImageState.UNREAD
    image = _structure(content)
    if image is None:
        return ImageState.BROKEN
    if state_of_start(content) is ImageState.STAND_IN:
        return ImageState.STAND_IN
    if decode:
        return {True: ImageState.REAL, False: ImageState.BROKEN, None: ImageState.UNREAD}[_decoded(content, image)]
    return ImageState.REAL if image.size is not None else ImageState.UNREAD


def write_image(path: Path, content: bytes) -> None:
    """Put an image in its place, whole or not at all.

    It is judged first, written beside its place, then renamed onto it: a full disk or a kill leaves what was there.
    One ``ffmpeg`` could not judge fills an empty place, and replaces nothing.

    Args:
        path: Its place; its folder is created.
        content: The image.

    Raises:
        UndecodableImage: It is no whole image, or one of a size nothing can read: nothing was written.
        UnjudgedImage: It could not be judged, and the place is taken: nothing was written.
        OSError: The disk refused it: what was there stays.
    """
    image = _structure(content) if len(content) <= _MOST_BYTES else None
    # A format not read here is refused: the providers serve none, and nobody could say it came whole.
    if image is None or image.size is None:
        raise UndecodableImage(f"{path.name}: {len(content)} bytes that are no whole image")
    if image.size[0] * image.size[1] > _MOST_PIXELS:
        raise UndecodableImage(f"{path.name}: {image.size[0]} by {image.size[1]} pixels, too large to be read")
    decoded = _decoded(content, image)
    if decoded is False:
        raise UndecodableImage(f"{path.name}: an image that does not decode")
    if decoded is None and path.exists():
        raise UnjudgedImage(f"{path.name}: an image that could not be decoded here")
    atomic_write_bytes(path, content)

"""An image file of a media folder: whether it can be shown, whether it stands in for a real one, how it is written.

A poster half downloaded is worse than none: every reader takes it for the poster, and nothing ever fetches it again.
So an image is judged before it takes its place, written beside it, and renamed onto it; and the one in place is
judged by its content, never by its name alone, again right before the rename: a person may have put one there while
the new one was downloaded. EVERY WRITE TO AN IMAGE'S PLACE GOES THROUGH :func:`take_place`.

Two judges. The structure alone, read here: the format by its signature, the size in its header, the end where the
format puts it. It finds what really happens, a download cut short, a page of a server, an empty file, and costs no
process: it is the one for a reader of many images. Then ``ffmpeg``, which decodes the one file about to be written or
replaced; it shows an image cut short as well as it can, so it never judges alone. When it cannot run, nothing is known
of the image: it is never called broken.

An image the application took from the video, for want of one at any provider, carries its mark inside the file: the
mark follows it through every move, so a real image can replace it later while a person's never is.
"""

from __future__ import annotations

import os
import re
import stat
import struct
import subprocess
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Final, NamedTuple

from personalscraper.io_utils import sync_folder, write_beside
from personalscraper.logger import get_logger

__all__ = [
    "ImageState",
    "Judged",
    "PlaceKept",
    "UndecodableImage",
    "UnjudgedImage",
    "drop_image",
    "fits",
    "image_state",
    "judged",
    "marked_stand_in",
    "place_image",
    "state_of_start",
    "take_place",
    "whole_image",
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
#: Zeros at the end of a file, too many for a picture's data: a download cut short in a file already sized.
_FILLED: Final = b"\x00" * 16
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


class PlaceKept(Exception):
    """What is at an image's place is not to be written over: it stays, and nothing was written.

    Attributes:
        state: What is there.
    """

    def __init__(self, place: Path, state: ImageState) -> None:
        """Say which place, and what holds it.

        Args:
            place: The place.
            state: What is there.
        """
        super().__init__(f"{place.name}: {state.value}, left as it is")
        self.state = state


class Judged(NamedTuple):
    """What was at a place when it was judged."""

    state: ImageState
    #: What tells the file from another; ``None`` when nothing was there.
    mark: tuple[int, int, int] | None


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


def _jpeg_size(content: bytes, *, ended: bool = True) -> tuple[int, int] | None:
    """Walk a JPEG's segments to its end.

    Args:
        content: Its bytes.
        ended: Whether one with no end marker is refused.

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
    return size if not ended and scanned and size and all(size) else None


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


def _decoded(content: bytes, image: _Whole, whole: bool = False) -> bool | None:
    """Ask ``ffmpeg`` to decode an image.

    Args:
        content: Its bytes.
        image: Its structure.
        whole: Refuse one whose data runs short, which ``ffmpeg`` shows else, its missing part grey.

    Returns:
        Whether it gives a picture; ``None`` when nothing can be said: ``ffmpeg`` is not there, was stopped, or does
        not know that format.
    """
    if image.size is not None and image.size[0] * image.size[1] > _MOST_PIXELS:
        return None
    command = [
        "ffmpeg", "-v", "error", "-threads", "1", "-protocol_whitelist", "pipe",
        *(["-err_detect", "explode"] if whole else []),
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


_BY_DECODING: Final = {True: ImageState.REAL, False: ImageState.BROKEN, None: ImageState.UNREAD}


def _state_without_its_end(content: bytes) -> ImageState:
    """Judge a file whose structure is no whole image's.

    A camera or a tool may leave a JPEG's end marker out: every viewer shows it whole, and it is a person's. Only its
    data tells it from a download cut short, so ``ffmpeg`` settles this rare file, for a reader of many too.

    Args:
        content: Its bytes.

    Returns:
        ``REAL`` for a JPEG whose picture decodes whole; ``UNREAD`` when nothing could decode it; else ``BROKEN``.
    """
    if not content.startswith(_JPEG_START) or state_of_start(content) is ImageState.STAND_IN:
        return ImageState.BROKEN
    data = content.rstrip(b"\x00") if content.endswith(_FILLED) else content
    try:
        size = _jpeg_size(data, ended=False)
    except (struct.error, IndexError):
        size = None
    if size is None:
        return ImageState.BROKEN
    return _BY_DECODING[_decoded(data, _Whole(size, "jpeg_pipe"), True)]


def image_state(path: Path, *, decode: bool = False) -> ImageState:
    """Judge what is at an image's place by its content.

    A symbolic link is a person's: it is never replaced, whatever it leads to.

    Args:
        path: Its place.
        decode: Have ``ffmpeg`` decode it too, for one about to be replaced or put in another's place; else its
            structure alone is read, for a reader of many images.

    Returns:
        The state; ``UNREAD`` for a place holding something else than a file, for a link that leads to no real image,
        and for an image nothing here can judge.
    """
    found = _content_state(path, decode)
    return ImageState.UNREAD if found.replaceable and path.is_symlink() else found


def _content_state(path: Path, decode: bool) -> ImageState:
    """Judge a file by its content, a link followed (:func:`image_state`).

    Args:
        path: Its place.
        decode: Whether ``ffmpeg`` decodes it too.

    Returns:
        The state.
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
        return _state_without_its_end(content)
    if state_of_start(content) is ImageState.STAND_IN:
        return ImageState.STAND_IN
    if image.size is None:
        # Whether ``ffmpeg`` shows such a format depends on how it was built: nothing is said of it, anywhere.
        return ImageState.UNREAD
    return _BY_DECODING[_decoded(content, image)] if decode else ImageState.REAL


def _mark(path: Path) -> tuple[int, int, int] | None:
    """What tells the file at a place from another put there since.

    Args:
        path: The place.

    Returns:
        Its kind, its size and its date, a link's own; ``None`` when nothing is there.

    Raises:
        OSError: The disk does not say.
    """
    try:
        found = path.lstat()
    except FileNotFoundError:
        return None
    return stat.S_IFMT(found.st_mode), found.st_size, found.st_mtime_ns


def judged(place: Path, judge: Callable[[Path], ImageState] | None = None) -> Judged:
    """Judge a place, and remember which file was.

    Args:
        place: The place.
        judge: Judges it; ``None`` has it decoded (:func:`image_state`).

    Returns:
        Both.

    Raises:
        OSError: The disk does not say what is there.
    """
    mark = _mark(place)
    return Judged(judge(place) if judge else image_state(place, decode=True), mark)


def take_place(
    new: Path,
    place: Path,
    *,
    judge: Callable[[Path], ImageState] | None = None,
    known: Judged | None = None,
    only_free: bool = False,
    gives_way: bool = False,
) -> None:
    """Rename an image onto its place, once that place is judged again: the only way one is written over.

    Args:
        new: The image, whole, on the same disk.
        place: Its place.
        judge: Judges the place, as :func:`judged` takes it.
        known: What was there when it was last judged: only another file is judged anew.
        only_free: Whether the place must be free.
        gives_way: Whether *known* gives way whatever it was judged: the image a filing brings, before the library's
            own. Another file that came in its place does not.

    Raises:
        PlaceKept: A real image is there, or a link, or what nothing could judge, or what came during this very look.
        OSError: The disk refused: what was there stays.
    """
    same = known is not None and _mark(place) == known.mark
    now = known if known is not None and same else judged(place, judge)
    if (not now.state.replaceable and not (gives_way and same)) or (only_free and now.mark is not None):
        raise PlaceKept(place, now.state)
    if _mark(place) != now.mark:
        raise PlaceKept(place, ImageState.UNREAD)
    os.replace(new, place)


def drop_image(place: Path, known: Judged, *, gives_way: bool = False) -> bool:
    """Remove an image that gives way to another, unless another file took its place since it was judged.

    Args:
        place: The image.
        known: What it was judged.
        gives_way: As :func:`take_place` takes it.

    Returns:
        Whether it went.

    Raises:
        OSError: The disk refused.
    """
    if known.mark is None or not (known.state.replaceable or gives_way) or _mark(place) != known.mark:
        return False
    place.unlink()
    return True


def whole_image(name: str, content: bytes) -> bool:
    """Judge what was received, before it takes any place.

    Args:
        name: What it is for, to say.
        content: The image.

    Returns:
        Whether it surely decodes; ``False`` when ``ffmpeg`` could not say: it may fill an empty place, and replaces
        nothing.

    Raises:
        UndecodableImage: It is no whole image, or one of a size nothing can read.
    """
    image = _structure(content) if len(content) <= _MOST_BYTES else None
    # A format not read here is refused: the providers serve none, and nobody could say it came whole.
    if image is None or image.size is None:
        raise UndecodableImage(f"{name}: {len(content)} bytes that are no whole image")
    if image.size[0] * image.size[1] > _MOST_PIXELS:
        raise UndecodableImage(f"{name}: {image.size[0]} by {image.size[1]} pixels, too large to be read")
    decoded = _decoded(content, image)
    if decoded is False:
        raise UndecodableImage(f"{name}: an image that does not decode")
    return decoded is True


def place_image(
    place: Path,
    content: bytes,
    *,
    judge: Callable[[Path], ImageState] | None = None,
    known: Judged | None = None,
    only_free: bool = False,
    gives_way: bool = False,
    over: Callable[[Callable[[], None]], None] | None = None,
) -> None:
    """Write an image beside its place, then have it take it (:func:`take_place`); a full disk leaves what was there.

    Args:
        place: Its place; its folder is there.
        content: The image, judged by its caller.
        judge: Judges the place.
        known: What was there when it was last judged.
        only_free: Whether the place must be free.
        gives_way: As :func:`take_place` takes it.
        over: Does the act given to it, when a file is there: what records an image written over. A file that comes
            after this look stays, for want of that record.

    Raises:
        PlaceKept: What is there is not to be written over.
        OSError: The disk refused, or what *over* raises: what was there stays.
    """
    beside = write_beside(place, content)
    try:
        if _mark(place) is None:
            take_place(beside, place, judge=judge, only_free=True)
        elif over is None or only_free:
            take_place(beside, place, judge=judge, known=known, only_free=only_free, gives_way=gives_way)
        else:
            over(lambda: take_place(beside, place, judge=judge, known=known, gives_way=gives_way))
    finally:
        beside.unlink(missing_ok=True)
    sync_folder(place.parent)


def write_image(path: Path, content: bytes) -> None:
    """Put an image in its place, whole or not at all: judged, then placed (:func:`place_image`).

    Args:
        path: Its place; its folder is created.
        content: The image.

    Raises:
        UndecodableImage: It is no whole image, or one of a size nothing can read: nothing was written.
        UnjudgedImage: It could not be judged, and the place is taken: nothing was written.
        PlaceKept: What is there is not to be written over.
        OSError: The disk refused it: what was there stays.
    """
    sure = whole_image(path.name, content)
    known = judged(path)
    if not sure and known.mark is not None:
        raise UnjudgedImage(f"{path.name}: an image that could not be decoded here")
    path.parent.mkdir(parents=True, exist_ok=True)
    place_image(path, content, known=known, only_free=not sure)

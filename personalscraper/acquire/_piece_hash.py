"""Compute a torrent's pieces from its files, at a bounded read rate.

Reading the content is the heavy part of a publication. It runs on one thread, never holds more than a
piece in memory, is capped so that it starves nobody of the disk, and bypasses the file cache so that it
evicts nothing of what Plex or the index hold.

A publication must hash exactly the files it announces, so anything else is refused: a link, a path
that is not plainly under the root, another size, or a file that moved between the first and the last
byte of the content.
"""

from __future__ import annotations

import hashlib
import os
import stat
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from personalscraper.core.macos_io import disable_cache
from personalscraper.core.read_throttle import TokenBucket

# The cap the index scan already reads under.
_READ_RATE_MB_PER_SEC = 80
_CHUNK_BYTES = 1024 * 1024


class PieceHashError(Exception):
    """The files on disk cannot give the pieces of the content announced."""


class _Stamp(NamedTuple):
    """What tells that a path still names the same, unchanged file."""

    device: int
    inode: int
    size: int
    mtime_ns: int


def _stamp(fd: int, name: str) -> _Stamp:
    """Stamp an open file.

    Args:
        fd: Descriptor of the opened path.
        name: The path as announced, for the error.

    Returns:
        The file's identity, size and date.

    Raises:
        PieceHashError: The path is not a regular file.
    """
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise PieceHashError(f"{name}: not a regular file")
    return _Stamp(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


@contextmanager
def _open_beneath(root_fd: int, name: str) -> Iterator[int]:
    """Open ``name`` under the root, following no link at any level.

    Each component is opened from its parent's descriptor, so a folder swapped for a link after a
    check cannot lead the read outside.

    Args:
        root_fd: Descriptor of the root folder.
        name: Slash-separated path relative to the root.

    Yields:
        A read-only descriptor of the path, closed on exit.

    Raises:
        PieceHashError: The path is not plain, holds a link, or cannot be opened or read.
    """
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PieceHashError(f"{name!r}: not a plain path under the root")
    fd = os.dup(root_fd)
    try:
        for depth, part in enumerate(parts, start=1):
            # Non-blocking on the last one: opening a pipe must be refused, not waited on.
            kind = os.O_NONBLOCK if depth == len(parts) else os.O_DIRECTORY
            child = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | kind, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    except OSError as exc:
        raise PieceHashError(f"{name}: {exc.strerror}") from exc
    finally:
        os.close(fd)


def _stamp_beneath(root_fd: int, name: str) -> _Stamp:
    """Stamp the file ``name`` points at now.

    Args:
        root_fd: Descriptor of the root folder.
        name: Slash-separated path relative to the root.

    Returns:
        The file's identity, size and date.

    Raises:
        PieceHashError: The path is refused (see :func:`_open_beneath` and :func:`_stamp`).
    """
    with _open_beneath(root_fd, name) as fd:
        return _stamp(fd, name)


def hash_pieces(
    root: Path,
    files: Sequence[tuple[str, int]],
    piece_length: int,
    *,
    rate_mb_per_sec: float = _READ_RATE_MB_PER_SEC,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bytes:
    """Return the SHA-1 pieces of ``files``, read as one stream in the order given.

    Every file is checked before the first byte is read, and again after the last one.

    Args:
        root: Folder the files are under. It is taken as given; nothing below it may be a link.
        files: ``(relative_path, size)`` in the torrent's order, paths slash-separated.
        piece_length: Bytes per piece.
        rate_mb_per_sec: Read cap, in millions of bytes per second.
        clock: Monotonic time source of the throttle, in seconds.
        sleep: How the throttle waits.

    Returns:
        The 20-byte digests of the pieces, concatenated.

    Raises:
        PieceHashError: A file is a link, leaves the root, is missing or unreadable, has another size
            than announced, or its size or date moved during the read.
        ValueError: ``piece_length`` or ``rate_mb_per_sec`` is not positive.
    """
    if piece_length <= 0:
        raise ValueError("piece_length must be positive")
    bucket = TokenBucket(rate_mb_per_sec, clock=clock, sleep=sleep)
    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as exc:
        raise PieceHashError(f"the files' folder cannot be opened: {exc.strerror}") from exc
    try:
        stamps: list[_Stamp] = []
        for name, size in files:
            found = _stamp_beneath(root_fd, name)
            if found.size != size:
                raise PieceHashError(f"{name}: {found.size} bytes, {size} announced")
            stamps.append(found)

        digests: list[bytes] = []
        piece = hashlib.sha1()
        filled = 0
        for (name, size), seen in zip(files, stamps, strict=True):
            with _open_beneath(root_fd, name) as fd:
                if _stamp(fd, name) != seen:
                    raise PieceHashError(f"{name}: changed during the read")
                disable_cache(fd)
                remaining = size
                while remaining:
                    wanted = min(remaining, piece_length - filled, _CHUNK_BYTES)
                    bucket.acquire(wanted)
                    chunk = os.read(fd, wanted)
                    if not chunk:
                        raise PieceHashError(f"{name}: truncated during the read")
                    piece.update(chunk)
                    filled += len(chunk)
                    remaining -= len(chunk)
                    if filled == piece_length:
                        digests.append(piece.digest())
                        piece = hashlib.sha1()
                        filled = 0
        if filled:
            digests.append(piece.digest())

        for (name, _size), seen in zip(files, stamps, strict=True):
            if _stamp_beneath(root_fd, name) != seen:
                raise PieceHashError(f"{name}: changed during the read")
        return b"".join(digests)
    finally:
        os.close(root_fd)

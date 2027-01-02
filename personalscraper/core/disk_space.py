"""The one authority on the free space of each disk: what the disk says, and what of it is already promised.

No other module reads a disk's free space (``tests/architecture/test_one_reader_of_free_space.py``). Three kinds of
reading:

- what the disk says now (:func:`usage`, :func:`free_bytes`): shown to a person, warned about, or compared with a
  write of the moment;
- what a filing may count on (:func:`free_for_filing`): less what the other filings under way have still to write. A
  real medium goes first: no download and no module is held against it;
- what a module may count on (:func:`free_for_module`): less the filings under way, and, for the ratio module which
  reads the download client, less what the downloads under way have still to write. The trailers read no client: the
  filings alone are held from them.

A promise is a small file in the user's cache, one per copy under way, shared by every environment of the machine and
held by its kernel lock: the kernel drops the lock with the process, so a run that dies reserves nothing. It counts
only what is not written yet, since what is written is no longer free. A download under way needs no file: the download
client says what it has still to write. A module's reserve is its own floor setting, which it applies to what is left.

A disk that cannot be read raises :class:`OSError` or reads ``None``: it is unknown, never zero nor endless.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import NamedTuple, Protocol

from personalscraper.logger import get_logger

log = get_logger("core.disk_space")

_SUFFIX = ".promise"


class PromisesUnreadable(OSError):
    """The filings' promises cannot be read: what a module may count on is unknown."""


#: Ends the promise of the copy this context is making, once its bytes are written.
_LANDED: ContextVar[Callable[[], None] | None] = ContextVar("disk_space_landed", default=None)


class DiskUsage(NamedTuple):
    """A disk's bytes.

    Attributes:
        total: Its size.
        used: What is taken.
        free: What is free to this user.
    """

    total: int
    used: int
    free: int


class _Promise(NamedTuple):
    """What a promise file says.

    Attributes:
        folder: A folder of the destination disk.
        size: The bytes the copy writes there.
        landing: Where it writes them.
    """

    folder: str
    size: int
    landing: tuple[str, ...]


class Download(Protocol):
    """What the room needs to know of a torrent of the download client."""

    size_bytes: int
    progress: float
    download_path: str
    save_path: str


def usage(path: Path | str) -> DiskUsage:
    """Read what the disk *path* is on says now.

    Args:
        path: An existing path of the disk.

    Returns:
        Its bytes.

    Raises:
        OSError: It cannot be read.
    """
    said = shutil.disk_usage(path)
    return DiskUsage(said.total, said.used, said.free)


def free_bytes(path: Path | str) -> int | None:
    """Read the bytes free now on the disk *path* is on, promises not counted.

    Args:
        path: A path of the disk.

    Returns:
        The bytes, ``None`` when it cannot be read.
    """
    try:
        return shutil.disk_usage(path).free
    except OSError as exc:
        log.warning("disk_space.unread", path=str(path), error=type(exc).__name__)
        return None


def mount_flags(path: Path | str) -> int:
    """Read the mount flags of the volume *path* is on (``os.ST_RDONLY`` and the like).

    Args:
        path: An existing path of the volume.

    Returns:
        The flags.

    Raises:
        OSError: The volume cannot be read.
    """
    return os.statvfs(path).f_flag


def free_for_filing(path: Path | str) -> int:
    """The bytes a filing may count on: those free, less what the filings under way have still to write.

    Args:
        path: A path of the destination disk.

    Returns:
        The bytes; below zero when more is promised than is free. Promises that cannot be read hold nothing here:
        a real medium goes first.

    Raises:
        OSError: The disk cannot be read.
    """
    return shutil.disk_usage(path).free - (promised_by_filings(path) or 0)


def free_for_module(path: Path | str, downloads: Iterable[Download] = ()) -> int:
    """The bytes a module may count on: those free, less every filing and download under way.

    Args:
        path: A path of the disk it would write.
        downloads: The torrents of the download client, when the module reads them.

    Returns:
        The bytes; below zero when more is promised than is free.

    Raises:
        OSError: The disk or the promises cannot be read.
    """
    return shutil.disk_usage(path).free - held_from_modules(path, downloads)


def held_from_modules(path: Path | str, downloads: Iterable[Download] = ()) -> int:
    """What is promised ahead of any module on the disk *path* is on.

    Args:
        path: A path of the disk.
        downloads: The torrents of the download client.

    Returns:
        The bytes the filings and the downloads under way have still to write there. A download whose folder is not
        said, or cannot be placed on a disk, is counted.

    Raises:
        PromisesUnreadable: The filings' promises cannot be read.
    """
    filings = promised_by_filings(path)
    if filings is None:
        raise PromisesUnreadable("the promises of room cannot be read")
    disk = _device(path)
    to_come = 0
    for download in downloads:
        written_in = download.download_path or download.save_path
        there = _device(written_in) if written_in else None
        if there is None or disk is None or there == disk:
            to_come += int(max(0, download.size_bytes) * max(0.0, 1.0 - download.progress))
    return filings + to_come


def promises_dir() -> Path:
    """Locate the promises of every environment of the machine, beside RWK's lock.

    Returns:
        The folder.
    """
    return Path.home() / ".cache" / "personalscraper" / "disk-promises"


@contextmanager
def filing_promise(folder: Path, size_bytes: int, *, landing: Iterable[Path]) -> Iterator[None]:
    """Promise a filing's room for the block, which writes it.

    Args:
        folder: A folder of the destination disk.
        size_bytes: What the block writes there.
        landing: Where it writes them, files or folders: what is there already is no longer promised.

    Yields:
        Once. A promise that cannot be written is logged and the filing goes on: it goes first anyway.
    """
    held: tuple[int, Path] | None = None
    if size_bytes > 0:
        try:
            held = _write_promise(_Promise(str(folder), size_bytes, tuple(str(one) for one in landing)))
        except OSError as exc:
            log.warning("disk_space.promise_not_written", path=str(folder), error=str(exc))

    def _release() -> None:
        nonlocal held
        if held is None:
            return
        (fd, record), held = held, None
        try:
            record.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("disk_space.promise_left", record=str(record), error=str(exc))
        os.close(fd)

    token = _LANDED.set(_release)
    try:
        yield
    finally:
        _LANDED.reset(token)
        _release()


def promise_landed() -> None:
    """End the promise of the copy under way, its bytes all written; nothing without one.

    Said before the copy is renamed into its place, after which what was written is no longer found where the promise
    looks for it.
    """
    release = _LANDED.get()
    if release is not None:
        release()


def promised_by_filings(path: Path | str) -> int | None:
    """What the filings under way have still to write on the disk *path* is on.

    Args:
        path: A path of the disk.

    Returns:
        The bytes, ``None`` when the promises cannot be read.
    """
    try:
        records = [one for one in os.scandir(promises_dir()) if one.name.endswith(_SUFFIX)]
    except FileNotFoundError:
        return 0
    except OSError as exc:
        log.warning("disk_space.promises_unread", error=str(exc))
        return None
    disk = _device(path) if records else None
    total = 0
    for record in records:
        said = _live_promise(Path(record.path))
        if said is None:
            continue
        there = _device(said.folder)
        if there is None or disk is None or there == disk:
            total += max(0, said.size - sum(_written(Path(one)) for one in said.landing))
    return total


def _write_promise(said: _Promise) -> tuple[int, Path]:
    """Write a promise and hold it: it is locked before it bears the name readers look for.

    Args:
        said: What it promises.

    Returns:
        Its descriptor, locked, and its path.

    Raises:
        OSError: It cannot be written.
    """
    folder = promises_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    draft, record = folder / f"{name}.draft", folder / f"{name}{_SUFFIX}"
    fd = os.open(draft, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, json.dumps(said._asdict()).encode())
        os.rename(draft, record)
    except OSError:
        draft.unlink(missing_ok=True)
        os.close(fd)
        raise
    return fd, record


def _live_promise(record: Path) -> _Promise | None:
    """Read a promise whose process still holds it, and remove one nobody holds.

    Args:
        record: The promise.

    Returns:
        What it says; ``None`` when it is over or cannot be read.
    """
    try:
        with record.open("rb") as handle:
            try:
                # Shared: two readers never take each other for the holder.
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                said = json.loads(handle.read())
                return _Promise(str(said["folder"]), int(said["size"]), tuple(map(str, said["landing"])))
            record.unlink(missing_ok=True)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("disk_space.promise_unread", record=str(record), error=str(exc))
    return None


def _device(path: Path | str) -> int | None:
    """Name the volume a path is on, or would be made on.

    Args:
        path: The path.

    Returns:
        Its device; ``None`` when nothing of it below the root exists.
    """
    asked = Path(path)
    for one in (asked, *asked.parents):
        if one != asked and one == Path(one.anchor):
            break
        try:
            return os.stat(one).st_dev
        except OSError:
            continue
    return None


def _written(path: Path) -> int:
    """Measure what is already written at *path*.

    Args:
        path: A file or a folder, there or not.

    Returns:
        Its bytes; what cannot be read counts as not written.
    """
    try:
        found = os.lstat(path)
    except OSError:
        return 0
    if not os.path.isdir(path):
        return found.st_size
    total = 0
    for base, _dirs, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                continue
    return total

"""Who writes a dispatch's copy, and what a half-written copy was made from.

Two facts of a copy outlive the worker that started it, and the next worker cannot see them:

- its rsync. A worker killed outright leaves it running, and it goes on writing the stage the next worker resumes;
- its source. A file already as long as its counterpart is skipped by a resumed rsync, so a stage written from
  another release whose video has the same size to the byte would be swapped into the library as it stands.

Both are kept in one small hidden file at the root of the destination disk, ``.tmp_copy_<digest>``, the *record*
of the copy:

- its kernel lock (``flock``) is held by the worker and by every process of its rsync, which inherit it. As long as
  one of them lives nobody else gets it, and the kernel drops it with the last: a lock obtained proves nobody writes.
- its text says which rsync that is (process number, start, command) and which worker started it, and gives, for each
  file of the source, its size, its modification time and its inode as they were before the copy began.

A leftover rsync is stopped only when the process found under its number has the start AND the command recorded, and
its worker is gone. Anything less is waited for, never signalled.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import signal
import stat
import subprocess
import time
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Final

from personalscraper.core.dispatch_marks import COPY_RECORD_PREFIX
from personalscraper.dispatch.filing_signal import stop_if_asked
from personalscraper.lock import _process_started
from personalscraper.logger import get_logger
from personalscraper.verify.unplaced import is_unplaced

log = get_logger("dispatcher.copy")

__all__ = [
    "COPY_RECORD_PREFIX",
    "CopyHold",
    "CopyStillRunning",
    "copy_running",
    "files_copied",
    "forget_copy_into",
    "forget_ended_copy",
    "holding_copy",
    "recorded_stage",
    "run_rsync",
]

#: How long a leftover rsync that cannot be stopped is waited for, in seconds: a little more than the hour one rsync
#: is given.
LEFTOVER_WAIT_S: Final = 3900.0

#: How long a leftover rsync is given to end once it was asked to, before it is killed, in seconds.
STOP_WAIT_S: Final = 20.0

_POLL_S: Final = 0.2

#: What ``flock`` answers on a filesystem that has no such lock.
_NO_LOCK_ERRNOS: Final = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.ENOSYS})


class CopyStillRunning(OSError):
    """An rsync an earlier worker started still writes this copy: nothing was touched."""


def _identity(pid: int) -> list[str] | None:
    """What tells a process from any other: its number, its start and its whole command.

    Args:
        pid: A process number.

    Returns:
        The three, as this machine spells them; ``None`` when the process is gone or cannot be read.
    """
    started = _process_started(pid)
    try:
        said = subprocess.run(
            ["/bin/ps", "-ww", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            timeout=5,
            # An accent is spelled with the locale: always the same one, whoever asks.
            env={"LC_ALL": "C", "PATH": "/bin:/usr/bin"},
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    command = said.stdout.decode("utf-8", errors="replace").strip()
    return [str(pid), started, command] if started and command else None


def _is_still(recorded: object) -> bool:
    """Whether the process a record names is, for certain, still that process.

    Args:
        recorded: What :func:`_identity` said of it.

    Returns:
        ``True`` only when its number, its start and its command are all the recorded ones.
    """
    if not isinstance(recorded, list) or len(recorded) != 3 or not str(recorded[0]).isdigit():
        return False
    return _identity(int(recorded[0])) == recorded


def _gone(recorded: object) -> bool:
    """Whether the process a record names is, for certain, no longer running.

    Args:
        recorded: What :func:`_identity` said of it.

    Returns:
        ``True`` when no process has its number, or one started at another time has it.
    """
    if not isinstance(recorded, list) or len(recorded) != 3 or not str(recorded[0]).isdigit():
        return False
    pid = int(recorded[0])
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        pass
    started = _process_started(pid)
    return started is not None and started != recorded[1]


def _spelled(rel: str) -> str:
    """One spelling for a name's accents: a disk may give back another than it was given.

    Args:
        rel: A relative path.

    Returns:
        It, composed.
    """
    return unicodedata.normalize("NFC", rel)


def _source_files(source: Path) -> dict[str, list[int]]:
    """What each file of a source is: its size, its modification time and its inode.

    Args:
        source: The staged folder.

    Returns:
        The three by relative path, links left out.
    """
    files: dict[str, list[int]] = {}
    for base, _dirs, names in os.walk(source):
        for name in names:
            path = Path(base) / name
            try:
                found = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(found.st_mode):
                files[str(path.relative_to(source))] = [found.st_size, found.st_mtime_ns, found.st_ino]
    return files


def _record_path(target: Path) -> Path:
    """Where the record of a copy into *target* is.

    Args:
        target: The stage, at a disk's root.

    Returns:
        The record, at the disk's root: its name is a digest, a medium's own may already fill a name.
    """
    digest = hashlib.sha256(_spelled(target.name).encode("utf-8", errors="surrogatepass"))
    return target.parent / f"{COPY_RECORD_PREFIX}{digest.hexdigest()[:24]}"


def _refuse(error: OSError) -> None:
    """Raise what a walk could not list: an entry nobody saw would stay in the stage.

    Args:
        error: What it met.

    Raises:
        OSError: It.
    """
    raise error


def _open_locked(record: Path, *, create: bool) -> int | None:
    """Take a record's lock, without waiting.

    Args:
        record: The record.
        create: Whether to create one that does not exist.

    Returns:
        Its descriptor, locked; ``None`` when a process of its copy still lives.

    Raises:
        FileNotFoundError: There is no such record, and *create* is off.
        OSError: The record cannot be opened.
    """
    while True:
        fd = os.open(record, os.O_RDWR | os.O_CLOEXEC | (os.O_CREAT if create else 0), 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held, named = os.fstat(fd), os.stat(record)
        except BlockingIOError:
            os.close(fd)
            return None
        except FileNotFoundError:
            # Removed by its holder between the opening and the lock: this lock is of a file nobody reads.
            os.close(fd)
            continue
        except OSError as exc:
            if exc.errno not in _NO_LOCK_ERRNOS:
                os.close(fd)
                raise
            # No kernel lock on this disk: what is left is the process the record names.
            try:
                leftover = _read(fd).get("rsync")
            except OSError:
                os.close(fd)
                raise
            if leftover is not None and not _gone(leftover):
                os.close(fd)
                return None
            return fd
        if (held.st_dev, held.st_ino) == (named.st_dev, named.st_ino):
            return fd
        os.close(fd)


def _read(fd: int) -> dict[str, Any]:
    """Read a record.

    Args:
        fd: Its descriptor.

    Returns:
        What it says; empty for one that was cut while it was written, which then proves nothing.

    Raises:
        OSError: The disk refused the read: nothing is known of what it says.
    """
    text = os.pread(fd, os.fstat(fd).st_size, 0)
    try:
        said = json.loads(text)
    except ValueError:
        return {}
    return said if isinstance(said, dict) else {}


def _write(fd: int, said: dict[str, Any]) -> None:
    """Write a record, on the disk before what it speaks of.

    In place, never by a renamed copy: the lock is the file's own. One cut in the middle no longer parses.

    Args:
        fd: Its descriptor.
        said: What it says.
    """
    text = json.dumps(said).encode()
    os.ftruncate(fd, 0)
    os.pwrite(fd, text, 0)
    os.fsync(fd)


def _await_leftover(record: Path) -> int:
    """Take a record's lock once the rsync an earlier worker left is over: stopped, its copy being resumed.

    Args:
        record: The record.

    Returns:
        The descriptor, locked: from here nobody else writes the copy.

    Raises:
        CopyStillRunning: It did not end in time.
        OSError: The record cannot be read.
    """
    fd = _open_locked(record, create=True)
    if fd is not None:
        return fd
    log.warning("copy_leftover_running", record=str(record))
    began = time.monotonic()
    asked: float | None = None
    while time.monotonic() - began < LEFTOVER_WAIT_S:
        fd = _open_locked(record, create=True)
        if fd is not None:
            log.info("copy_leftover_over", record=str(record), waited_s=round(time.monotonic() - began, 1))
            return fd
        if asked is None or time.monotonic() - asked >= STOP_WAIT_S:
            _stop_proven(record, signal.SIGTERM if asked is None else signal.SIGKILL)
            asked = time.monotonic()
        time.sleep(_POLL_S)
        # The wait may be long: an act asked meanwhile keeps the medium unfiled, and nothing was written yet.
        stop_if_asked()
    raise CopyStillRunning(errno.EBUSY, "an rsync of an earlier attempt still writes this copy", str(record))


def _stop_proven(record: Path, signum: signal.Signals) -> None:
    """Signal the rsync a record names, when it is proven to be that one and to have lost its worker.

    Args:
        record: The record, whose lock a process of the copy holds.
        signum: The signal.
    """
    try:
        fd = os.open(record, os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return
    try:
        said = _read(fd)
    except OSError:
        log.warning("copy_leftover_not_proven", record=str(record), exc_info=True)
        return
    finally:
        os.close(fd)
    leftover = said.get("rsync")
    if not _gone(said.get("worker")) or not _is_still(leftover):
        log.warning("copy_leftover_not_proven", record=str(record))
        return
    assert isinstance(leftover, list)
    log.warning("copy_leftover_stopped", record=str(record), pid=leftover[0], signal=signum.name)
    try:
        os.kill(int(leftover[0]), signum)
    except ProcessLookupError:
        pass


class CopyHold:
    """One copy, held: nobody else writes it, and its record is this worker's to write."""

    def __init__(self, fd: int, target: Path) -> None:
        """Bind the record.

        Args:
            fd: Its descriptor, locked.
            target: Where the copy is written.
        """
        self.fd = fd
        self._target = target

    def keep_what_is_of(self, source: Path, leave: frozenset[Path] = frozenset()) -> bool:
        """Leave in the stage only what is proven to come from *source*, then record *source* as its origin.

        A file is kept when the record says it was written from the very file *source* holds at that path: same size,
        same modification time, same inode, and no longer than it. Everything else goes, links and hidden files
        included; without a record the whole stage goes. Nothing is read but the entries themselves.

        The record is written after the removals: cut in between, it still speaks of the files that were there.

        Args:
            source: The staged folder about to be copied.
            leave: What of it is not copied, by path below it: an earlier attempt's copy of it goes.

        Returns:
            Whether something was kept: the copy resumes.

        Raises:
            OSError: The stage could not be cleaned, or its record not be read: what is there stays.
        """
        from personalscraper.dispatch._transfer import force_rmtree  # noqa: PLC0415 — it imports this module

        wanted = {rel: facts for rel, facts in _source_files(source).items() if not is_unplaced(Path(rel), leave)}
        kept = dropped = 0
        if self._target.exists():
            recorded = _read(self.fd).get("files")
            origin = recorded if isinstance(recorded, dict) else {}
            proven: dict[str, int] = {}
            for rel, facts in wanted.items():
                try:
                    found = (self._target / rel).lstat()
                except OSError:
                    continue
                if origin.get(rel) == facts and stat.S_ISREG(found.st_mode) and found.st_size <= facts[0]:
                    proven[_spelled(rel)] = found.st_ino
            for base, dirs, names in os.walk(self._target, topdown=False, onerror=_refuse):
                for name in [*names, *dirs]:
                    entry = Path(base) / name
                    found = entry.lstat()
                    if stat.S_ISDIR(found.st_mode):
                        if not any(entry.iterdir()):
                            entry.rmdir()
                    elif proven.get(_spelled(str(entry.relative_to(self._target)))) == found.st_ino:
                        kept += 1
                    else:
                        entry.unlink()
                        dropped += 1
            log.warning(
                "orphan_tmp_resumed" if kept else "orphan_tmp_restarted",
                path=str(self._target),
                kept=kept,
                dropped=dropped,
            )
            if not kept:
                force_rmtree(self._target)
        _write(self.fd, {"stage": self._target.name, "files": wanted})
        return kept > 0

    def started(self, pid: int) -> None:
        """Record the rsync that writes the copy, and the worker that waits for it.

        A worker killed before this leaves a record that names nobody: its rsync is then waited for.

        Args:
            pid: The rsync's process number.
        """
        try:
            _write(self.fd, {**_read(self.fd), "rsync": _identity(pid), "worker": _identity(os.getpid())})
        except OSError:
            # The copy runs: what is lost is the right to stop it, not the lock its processes hold.
            log.warning("copy_not_recorded", target=str(self._target), exc_info=True)


_HOLD: ContextVar[CopyHold | None] = ContextVar("copy_hold", default=None)


@contextmanager
def holding_copy(target: Path) -> Iterator[CopyHold]:
    """Hold the copy into *target* for the block, once no process of an earlier attempt writes it.

    Args:
        target: The stage, at a disk's root.

    Yields:
        The hold; the rsync run within the block (:func:`run_rsync`) shares its lock.

    Raises:
        CopyStillRunning: A leftover rsync is not over, and was not proven to be the one recorded.
        FilingStopped: The filing's stop was asked while a leftover was waited for.
        OSError: The record cannot be written.
    """
    record = _record_path(target)
    record.parent.mkdir(parents=True, exist_ok=True)
    fd = _await_leftover(record)
    hold = CopyHold(fd, target)
    token = _HOLD.set(hold)
    try:
        yield hold
    finally:
        _HOLD.reset(token)
        # Released, then taken again: an rsync cut at its limit may still be ending, and holds it until then.
        os.close(fd)
        forget_ended_copy(record)


def forget_copy_into(target: Path) -> None:
    """Remove the record of the copy into a stage that was committed, its worker killed before it could.

    Args:
        target: The stage; one still there keeps its record.
    """
    forget_ended_copy(_record_path(target))


def forget_ended_copy(record: Path) -> None:
    """Remove the record of a copy that is over: no process writes it and no stage of it is left to resume.

    Args:
        record: The record.
    """
    try:
        fd = _open_locked(record, create=False)
        if fd is None:
            return
        try:
            # A record cut while it was written proves nothing of the one it named.
            stage = _read(fd).get("stage")
            if not isinstance(stage, str) or not (record.parent / stage).exists():
                record.unlink()
        finally:
            os.close(fd)
    except FileNotFoundError:
        return
    except OSError:
        log.warning("copy_record_left", record=str(record), exc_info=True)


def copy_running(target: Path) -> bool:
    """Whether a process still writes the copy into *target*.

    Args:
        target: The stage.

    Returns:
        ``True`` while one lives; a record that cannot be read is taken for one that does.
    """
    try:
        fd = _open_locked(_record_path(target), create=False)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if fd is None:
        return True
    os.close(fd)
    return False


def files_copied(source: Path) -> dict[str, list[int]]:
    """List a source as a copy's record keeps it, to compare the two.

    Args:
        source: The staged folder.

    Returns:
        The size, the modification time and the inode of each file, by relative path.
    """
    return _source_files(source)


@contextmanager
def recorded_stage(stage: Path) -> Iterator[dict[str, list[int]] | None]:
    """Hold a stage nobody writes, and say what it was copied from.

    Its record goes with the block when the stage does (:func:`forget_ended_copy`).

    Args:
        stage: The stage, at a disk's root.

    Yields:
        Each file it was made from, by relative path: its size, its modification time and its inode; ``None`` for a
        stage with no record, one whose record names no file or another stage, and one a process still writes.
    """
    record = _record_path(stage)
    try:
        fd = _open_locked(record, create=False)
    except OSError:
        fd = None
    if fd is None:
        yield None
        return
    try:
        try:
            said = _read(fd)
        except OSError:
            log.warning("copy_record_unread", record=str(record), exc_info=True)
            said = {}
        files = said.get("files")
        yield files if isinstance(files, dict) and files and said.get("stage") == stage.name else None
    finally:
        os.close(fd)
        forget_ended_copy(record)


def run_rsync(cmd: list[str], *, stdout: int, timeout: float) -> subprocess.CompletedProcess[str]:
    """Run an rsync as ``subprocess.run`` does, its processes sharing the lock of the copy held.

    Args:
        cmd: The command.
        stdout: What to give it as its output.
        timeout: The seconds it is given.

    Returns:
        How it ended.

    Raises:
        subprocess.TimeoutExpired: It was killed at its limit.
        OSError: It could not be started.
    """
    hold = _HOLD.get()
    with subprocess.Popen(
        cmd,
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        pass_fds=() if hold is None else (hold.fd,),
    ) as proc:
        try:
            if hold is not None:
                hold.started(proc.pid)
            out, err = proc.communicate(timeout=timeout)
        except BaseException:
            # The limit, or a stop of the worker: no rsync outlives the act that ran it.
            proc.kill()
            raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)

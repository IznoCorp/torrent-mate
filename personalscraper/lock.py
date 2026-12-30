"""Item locks of the parallel work — a pid file per staging item, a kernel lock per disk and per library folder.

Nothing here takes a global lock: the exclusion of the staging and the library is the supervisor's
admission, recorded in ``app.db`` (:mod:`personalscraper.app.supervisor.hold`). What stays is the locking of
the work that truly runs in parallel, each lock narrow.

Item locks. A tunnel and a scrape-resolve each register a **per-staging-item** lock under
``<data_dir>/locks/tunnel/`` and ``<data_dir>/locks/scrape/`` (:func:`acquire_tunnel_lock`,
:func:`acquire_scrape_resolve_lock`): a pid file named ``<sha1(staging path)>.lock``. Two items run in
PARALLEL, a second claim of one item is refused, a lock left by a dead pid is reclaimed. A pipeline-lane
worker reads them once started, and the admission before it (:func:`~personalscraper.app.supervisor.hold.held_item`).

Fail-closed ordering (do NOT invert): each side *creates its own claim BEFORE checking the other side*.  An item
holder registers its lock first, THEN asks whether a writer runs (``writer_running``: the store's writer,
:mod:`personalscraper.app.supervisor.hold`); a pipeline-lane writer is admitted first (its ``running`` row is
the claim), THEN reads the item locks. In any interleaving at most one side passes its check; if both race, both
back off (safe — never both proceed).  A check-then-claim order would let both proceed, corrupting an item
mid-dispatch.

Two tunnels filing onto one disk serialise on :func:`dispatch_disk_lock`
(``<data_dir>/locks/disk/<disk_id>.lock``), which the batch never takes: it runs alone, in a pipeline-lane
request.

A tunnel's dispatch also takes the **library folder lock** of the folder it files into, inside the
disk lock and before the copy (:func:`library_folder_lock`, ``<data_dir>/locks/library/<sha1(folder)>.lock``):
a library deletion takes the locks of the folders it deletes and never a disk lock, so it waits for a tunnel
filing into one of them and not for a tunnel filing another medium. The batch's dispatch takes none: it runs in a
pipeline-lane request, which the deletion's writer check sees. The deletion takes no file: the admission of the pipeline
lane backs off from a library folder held, as from a tunnel or a resolve (:func:`any_library_folder_held`), and the
deletion reads the writer after its folder locks, each side claiming before it verifies.

Lock order (a holder of several takes them in this order, never the reverse):
``tunnel lock > disk lock > library folder lock > indexer_lock > acquire.db.lock > app.db.lock``.
The lease and the admission are brief ``app.db`` transactions, leaves. A deletion takes folder locks only,
never a disk lock: no cycle.
"""

import fcntl
import hashlib
import math
import os
import subprocess
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from personalscraper.core.path_forms import fold_text, path_key
from personalscraper.core.sqlite import SqliteLockError, db_lock
from personalscraper.logger import get_logger

log = get_logger("lock")

#: The tunnel locks' directory under ``<data_dir>/locks/``, beside the scrape locks.
_TUNNEL_LOCKS_SUBDIR = "tunnel"

#: Where a tunnel refused at an item lock records that lock, under the tunnel locks' directory.
_TUNNEL_WAITS_SUBDIR = "waits"

#: The dispatch disk locks' directory under ``<data_dir>/locks/``.
_DISK_LOCKS_SUBDIR = "disk"

#: The library folder locks' directory under ``<data_dir>/locks/``.
_LIBRARY_LOCKS_SUBDIR = "library"

#: How long :func:`library_folders_lock` sleeps between two attempts at a folder held, in seconds.
_FOLDER_RETRY_S = 0.25


#: The file, in a locks directory, whose kernel lock serialises the claims made there: judging a lock
#: stale, removing it and taking its place is one step no other claimant interleaves with.
_CLAIM_GUARD = ".claim.guard"


class FolderBusy(Exception):
    """A medium's folder could not be taken for a write: nothing was written, and the whole try waits."""


@dataclass(frozen=True)
class _Holder:
    """Who a pid file names.

    Attributes:
        pid: The process number.
        started: When that process started, as :func:`_process_started` spells it; ``None`` for a
            lock whose start is recorded nowhere (:func:`_recorded_start`).
    """

    pid: int
    started: str | None


def _process_started(pid: int) -> str | None:
    """Spell when process *pid* started: what tells it from another process given the same number later.

    Args:
        pid: A process number.

    Returns:
        The kernel's start time of that process (``/proc/<pid>/stat`` where it exists, else
        ``ps -o lstart=`` read in the C locale), ``None`` when it cannot be read.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        stat = ""
    if stat:
        # The command name, in brackets, may hold spaces: the fields are counted after it.
        fields = stat.rsplit(")", 1)[-1].split()
        return fields[19] if len(fields) > 19 else None
    try:
        answer = subprocess.run(
            ["/bin/ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            env={"LC_ALL": "C", "PATH": "/bin:/usr/bin"},
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return answer.stdout.strip() or None


def _start_file(lock_file: Path) -> Path:
    """Where the start of a lock's holder is recorded, beside the lock file.

    The lock file itself holds the process number alone: every reader, a process still running an
    earlier version of this module included, reads it as ``int(text.strip())`` and removes a file
    that does not parse. What only this version reads sits in a file of its own.

    Args:
        lock_file: Path to the lock file.

    Returns:
        The path of its start record (no ``*.lock`` listing matches it).
    """
    return lock_file.with_name(f".{lock_file.name}.started")


def _start_link(lock_file: Path) -> Path:
    """The second name of the lock file a start record was written for.

    A hard link of the lock file, kept beside the record: the record is the lock file's own while
    the two names are one file. A lock file written since (a reader of an earlier version removes a
    stale lock and writes its own, the lock file alone) is another file, and cannot be given the
    same inode while this name keeps it.

    Args:
        lock_file: Path to the lock file.

    Returns:
        The path of that link (no ``*.lock`` listing matches it).
    """
    return lock_file.with_name(f".{lock_file.name}.holder")


def _forget_start(lock_file: Path) -> None:
    """Remove the start record of a lock, and the link that binds it.

    Args:
        lock_file: Path to the lock file.
    """
    _start_file(lock_file).unlink(missing_ok=True)
    _start_link(lock_file).unlink(missing_ok=True)


def _recorded_start(lock_file: Path, pid: int, identity: tuple[int, int]) -> str | None:
    """Read the start recorded for the holder of one lock file.

    Args:
        lock_file: Path to the lock file.
        pid: The process number the lock file names.
        identity: The lock file's device and inode.

    Returns:
        The start, or ``None`` when no record is this lock file's: none was written, or the one
        there was written for another file or another process.
    """
    try:
        bound = os.stat(_start_link(lock_file))
        lines = _start_file(lock_file).read_text().splitlines()
    except (OSError, ValueError):
        return None
    if (bound.st_dev, bound.st_ino) != identity or len(lines) < 2 or lines[0] != str(pid):
        return None
    return lines[1].strip() or None


def _read_holder(lock_file: Path) -> _Holder | None:
    """Read who a pid file names.

    Args:
        lock_file: Path to the lock file.

    Returns:
        The holder, or ``None`` when the file is absent.

    Raises:
        ValueError: The file is not a process number.
        OSError: The file is there and cannot be read.
    """
    try:
        with lock_file.open() as handle:
            text = handle.read()
            found = os.fstat(handle.fileno())
    except FileNotFoundError:
        return None
    pid = int(text.strip())
    return _Holder(pid, _recorded_start(lock_file, pid, (found.st_dev, found.st_ino)))


def _holder_lives(holder: _Holder) -> tuple[bool, str]:
    """Tell whether the process a pid file names is still its holder.

    A process number alone proves nothing once the system gave it again: the start recorded for the
    lock must be the live process's. A start that cannot be read, or that was never recorded, leaves
    the lock held.

    Args:
        holder: Who the file names.

    Returns:
        Whether the lock is held, and the log event saying so (``lock_held``, ``lock_held_other_user``).
    """
    event = "lock_held"
    try:
        os.kill(holder.pid, 0)
    except ProcessLookupError:
        return False, event
    except PermissionError:
        # Process exists but owned by another user — treat as live
        event = "lock_held_other_user"
    if holder.started is None:
        return True, event
    started = _process_started(holder.pid)
    return started is None or started == holder.started, event


@contextmanager
def _claiming(locks_dir: Path) -> Iterator[None]:
    """Hold the claim guard of a locks directory: one claimant at a time judges, removes and takes.

    Args:
        locks_dir: The directory of the lock being claimed.

    Yields:
        Nothing; the guard is released on exit.
    """
    fd = os.open(str(locks_dir / _CLAIM_GUARD), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def acquire_lock(lock_file: Path) -> bool:
    """Create a lock file naming the current process, and record beside it when that process started.

    Checks for existing locks and handles stale ones (dead process, or a process number the system
    gave to another process since) or locks held by other users (PermissionError on os.kill).
    Creates parent directory if it doesn't exist.

    The file is written under a private name and takes the lock's name by a hard link, which fails
    when the name exists: the lock file is never seen empty, so no claimant takes a lock being written
    for a corrupt one. The judgement of a stale lock, its removal and the link are made under the
    directory's claim guard, so two claimants of one stale lock cannot each remove the other's.

    The lock file holds the process number alone, the format every version of this module reads; the
    start is recorded in a file beside it (:func:`_start_file`), bound to the lock file by a second
    name of it (:func:`_start_link`), both written before the link so the lock never appears without
    them.

    Args:
        lock_file: Path to the lock file.

    Returns:
        True if lock was acquired, False if another live instance holds it.
    """
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    pid = os.getpid()
    record = str(pid).encode()
    claim = lock_file.with_name(f".{lock_file.name}.{pid}.{uuid.uuid4().hex}.claim")
    started_claim = claim.with_name(f"{claim.name}.started")
    fd = os.open(str(claim), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, record)
    finally:
        os.close(fd)
    try:
        with _claiming(lock_file.parent):
            try:
                holder = _read_holder(lock_file)
            except ValueError:
                # Corrupt PID file — remove stale lock
                log.info("stale_lock_removed", lock_file=str(lock_file))
                lock_file.unlink(missing_ok=True)
            else:
                if holder is not None:
                    held, event = _holder_lives(holder)
                    if held:
                        log.warning(event, pid=holder.pid, lock_file=str(lock_file))
                        return False
                    # Process dead → stale lock, safe to remove
                    log.info("stale_lock_removed", lock_file=str(lock_file))
                    lock_file.unlink(missing_ok=True)
            # No lock file is there: what is recorded beside the name is a holder's that is gone.
            _forget_start(lock_file)
            started_claim.write_text(f"{pid}\n{_process_started(pid) or ''}\n")
            os.replace(started_claim, _start_file(lock_file))
            os.link(claim, _start_link(lock_file))
            try:
                os.link(claim, lock_file)
            except FileExistsError:
                # A claimant that does not take the guard (an older process) took the name meanwhile.
                # It wrote no record: the one beside the name is this claim's, and goes with it.
                _forget_start(lock_file)
                log.warning("lock_race_lost", lock_file=str(lock_file))
                return False
    finally:
        claim.unlink(missing_ok=True)
        started_claim.unlink(missing_ok=True)
    log.debug("lock_acquired", pid=pid, lock_file=str(lock_file))
    return True


def is_lock_held(lock_file: Path) -> bool:
    """Return ``True`` if *lock_file* is held by a live process (read-only probe).

    Implements the SAME stale detection as :func:`acquire_lock` — a file naming a live process whose
    start is the one recorded → ``True``; missing / stale / corrupt → ``False`` (with no write and no
    unlink); owned by another user (``PermissionError`` on ``os.kill``) → ``True`` (lock held by
    another user's live process, mirroring :func:`acquire_lock`).

    Safe to call every poll cycle from a long-lived daemon that must not mutate a lock
    owned by a concurrent process.

    Args:
        lock_file: Path to the lock file.

    Returns:
        ``True`` when the lock file exists AND names a live process that is still its holder;
        ``False`` otherwise.
    """
    try:
        holder = _read_holder(lock_file)
    except ValueError:
        # Corrupt PID text — lock is effectively not held.
        return False
    except OSError as exc:
        # Unreadable file — log the error, treat as not held.
        log.warning(
            "lock_read_failed",
            lock_file=str(lock_file),
            errno=exc.errno,
            exc_info=True,
        )
        return False
    return holder is not None and _holder_lives(holder)[0]


def release_lock(lock_file: Path) -> None:
    """Remove the lock file, when it is the caller's own.

    A file naming another process is that process's lock: a release reaching it (a path computed
    twice, a lock lost to a reclaim) leaves it, and says so.

    Args:
        lock_file: Path to the lock file.
    """
    try:
        holder = _read_holder(lock_file)
    except (ValueError, OSError):
        holder = None
    if holder is not None and holder.pid != os.getpid():
        log.warning("lock_release_refused_not_owner", pid=holder.pid, lock_file=str(lock_file))
        return
    # The record first: removed after the lock, it could be the next holder's, written meanwhile.
    _forget_start(lock_file)
    lock_file.unlink(missing_ok=True)
    log.debug("lock_released", lock_file=str(lock_file))


# ---------------------------------------------------------------------------
# Item locks — a scrape resolve and a tunnel, each on its own staging item
# ---------------------------------------------------------------------------


def _any_item_lock_held(locks_dir: Path) -> bool:
    """Return ``True`` when any ``*.lock`` in *locks_dir* is held by a live process.

    Args:
        locks_dir: A directory of per-staging-item locks (scrape or tunnel).

    Returns:
        ``True`` when at least one item lock is held live; ``False`` when the directory is
        absent, empty, or holds only stale locks.
    """
    if not locks_dir.is_dir():
        return False
    return any(is_lock_held(item_lock) for item_lock in locks_dir.glob("*.lock"))


def any_scrape_resolve_active(scrape_locks_dir: Path) -> bool:
    """Return ``True`` when any ``*.lock`` in *scrape_locks_dir* is held live.

    Iterates every ``*.lock`` file in the directory and probes it with
    :func:`is_lock_held` (the stale-PID detection of every pid-file lock).  A missing
    directory means no resolve has ever registered a lock → ``False``.  Stale locks (dead pid /
    corrupt / missing) are treated as inactive so a crashed resolve never blocks the pipeline forever.

    Args:
        scrape_locks_dir: The directory holding per-staging-item scrape locks
            (``<data_dir>/locks/scrape/``).

    Returns:
        ``True`` when at least one item lock is held by a live process;
        ``False`` when the directory is absent, empty, or holds only stale
        locks.
    """
    return _any_item_lock_held(scrape_locks_dir)


def any_tunnel_active(tunnel_locks_dir: Path) -> bool:
    """Return ``True`` when any tunnel holds its item lock live.

    Stale locks (dead pid / corrupt) are inactive, so a crashed tunnel worker never blocks
    the pipeline forever; a missing directory means no tunnel has ever run.

    Args:
        tunnel_locks_dir: The directory holding per-staging-item tunnel locks
            (``<data_dir>/locks/tunnel/``).

    Returns:
        ``True`` when at least one tunnel lock is held by a live process.
    """
    return _any_item_lock_held(tunnel_locks_dir)


def _item_lock_path(staging_path: Path, locks_dir: Path) -> Path:
    """The lock file of one staging item: ``<sha1(its path)>.lock`` in *locks_dir*.

    The path is read in the guards' one spelling (:func:`~personalscraper.core.path_forms.fold_text`): macOS spells
    an accented folder in either Unicode form, and names it in any letter case, so a key made of the bytes gave one
    folder two locks. It is not made absolute: a tunnel's own key is no path.

    Args:
        staging_path: The staging directory of the item.
        locks_dir: The directory of the item locks.

    Returns:
        The item's lock file path (it need not exist).
    """
    digest = hashlib.sha1(fold_text(str(staging_path)).encode()).hexdigest()  # non-cryptographic key derivation
    return locks_dir / f"{digest}.lock"


def _acquire_item_lock(
    staging_path: Path, locks_dir: Path, backoff_event: str, writer_running: Callable[[], bool]
) -> Path | None:
    """Register a per-staging-item lock in *locks_dir*, fail-closed against the writer.

    Claim-first-then-verify: the item lock ``<sha1(staging_path)>.lock`` is acquired
    FIRST, then *writer_running* is asked; a live writer makes the just-acquired item lock
    released before returning. The writer is the store's (a pipeline-lane request the supervisor
    admitted, a hand command holding the lease): this module stays engine-level and is told how to ask, never where.

    Args:
        staging_path: The staging directory of the item.
        locks_dir: The directory of the item locks (created if missing).
        backoff_event: The log event naming the back-off from the writer.
        writer_running: Whether a writer of the staging and the library is alive now. It is asked
            once the claim is made; if it raises, the claim is released and the error goes on.

    Returns:
        The acquired item-lock path, or ``None`` when the same item is already locked or a
        writer is alive.
    """
    locks_dir.mkdir(parents=True, exist_ok=True)
    item_lock = _item_lock_path(staging_path, locks_dir)

    if not acquire_lock(item_lock):
        # The SAME staging item is already locked (identical lock name held by a
        # live process) — refuse the duplicate.
        return None
    # Claim-first-then-verify: the item lock now exists on disk, so a writer
    # starting concurrently will observe it in ITS post-claim check.  Only
    # after claiming do we ask for the writer — if one was admitted before we
    # claimed, back off and release the item lock.
    try:
        writing = writer_running()
    except BaseException:
        release_lock(item_lock)
        raise
    if writing:
        release_lock(item_lock)
        log.warning(backoff_event)
        return None
    return item_lock


def acquire_scrape_resolve_lock(
    staging_path: Path,
    writer_running: Callable[[], bool],
    scrape_locks_dir: Path,
) -> Path | None:
    """Register a per-staging-item scrape lock, fail-closed against the writer.

    Claim-first-then-verify: acquire the per-item lock FIRST, then ask whether a
    writer runs.  This ordering (never inverted) makes the mutual exclusion with
    the writer's claim fail-closed — if a writer races us, at most one side passes
    its post-claim check; if both race, both back off (safe).

    The item lock name is ``<sha1(staging_path)>.lock`` so two resolves on
    DISTINCT staging paths take distinct locks (parallel), while a second resolve
    on the SAME path collides on the identical name and is refused (idempotent
    guard).

    Args:
        staging_path: The staging directory of the item being resolved.
        writer_running: Whether a writer of the staging and the library is alive
            (read-checked only — nothing is acquired from it).
        scrape_locks_dir: The directory holding per-staging-item scrape locks
            (``<data_dir>/locks/scrape/``, created if missing).

    Returns:
        The acquired item-lock :class:`Path` on success; ``None`` when the same
        item is already resolving, or when a writer is alive (in which case the
        just-acquired item lock is released before returning so it is never leaked).
    """
    return _acquire_item_lock(staging_path, scrape_locks_dir, "scrape_resolve_backoff_pipeline_held", writer_running)


def release_scrape_resolve_lock(item_lock: Path) -> None:
    """Release a per-staging-item scrape lock acquired by :func:`acquire_scrape_resolve_lock`.

    Args:
        item_lock: The item-lock path returned by
            :func:`acquire_scrape_resolve_lock`.
    """
    release_lock(item_lock)


def scrape_locks_dir_for(data_dir: Path) -> Path:
    """Return the per-staging-item scrape-lock directory for *data_dir*.

    The directory is ``<data_dir>/locks/scrape/`` — created lazily by
    :func:`acquire_scrape_resolve_lock`, so this helper only computes the path.

    Args:
        data_dir: The configured pipeline data directory (``paths.data_dir``).

    Returns:
        The ``<data_dir>/locks/scrape/`` directory path.
    """
    return data_dir / "locks" / "scrape"


# ---------------------------------------------------------------------------
# Tunnels — the per-item tunnel lock and the per-disk dispatch lock (K4b)
# ---------------------------------------------------------------------------


def tunnel_locks_dir_for(data_dir: Path) -> Path:
    """Return the per-staging-item tunnel-lock directory for *data_dir*.

    The directory is ``<data_dir>/locks/tunnel/`` — created lazily by
    :func:`acquire_tunnel_lock`, so this helper only computes the path.

    Args:
        data_dir: The configured pipeline data directory (``paths.data_dir``).

    Returns:
        The ``<data_dir>/locks/tunnel/`` directory path.
    """
    return data_dir / "locks" / _TUNNEL_LOCKS_SUBDIR


def acquire_tunnel_lock(staging_path: Path, writer_running: Callable[[], bool], tunnel_locks_dir: Path) -> Path | None:
    """Register a tunnel's per-staging-item lock, fail-closed against the writer.

    The scrape-resolve family (:func:`acquire_scrape_resolve_lock`): the lock is
    ``<sha1(staging_path)>.lock`` in *tunnel_locks_dir*, claimed first and then
    checked against the writer. Tunnels on distinct items run in parallel; a
    second tunnel on the same item is refused; a lock left by a dead worker is
    reclaimed. A pipeline-lane worker backs off while any tunnel lock is live.

    Args:
        staging_path: The staging directory of the tunnel's item.
        writer_running: Whether a writer of the staging and the library is alive
            (read-checked only — nothing is acquired from it).
        tunnel_locks_dir: The directory holding the tunnel locks
            (``<data_dir>/locks/tunnel/``, created if missing).

    Returns:
        The acquired item-lock :class:`Path` on success; ``None`` when the same item
        is already in a tunnel, or when a writer is alive (the just-acquired item lock
        is then released before returning).
    """
    return _acquire_item_lock(staging_path, tunnel_locks_dir, "tunnel_lock_backoff_pipeline_held", writer_running)


def release_tunnel_lock(item_lock: Path) -> None:
    """Release a tunnel lock acquired by :func:`acquire_tunnel_lock`.

    Args:
        item_lock: The item-lock path returned by :func:`acquire_tunnel_lock`.
    """
    release_lock(item_lock)


def release_tunnel_locks_of(pid: int, tunnel_locks_dir: Path) -> int:
    """Release every tunnel lock *pid* holds: what an execution unwound before its ``finally`` left behind.

    A lock names a live pid, so no one can take it while that process lives, its own later calls
    included; only the holder may release it this way, never another process's lock.

    Args:
        pid: The holder, the calling process.
        tunnel_locks_dir: The directory holding the tunnel locks (``<data_dir>/locks/tunnel/``).

    Returns:
        How many locks were released.
    """
    released = 0
    for item_lock in tunnel_locks_dir.glob("*.lock"):
        try:
            holder = _read_holder(item_lock)
        except (OSError, ValueError):
            continue
        if holder is not None and holder.pid == pid:
            release_lock(item_lock)
            released += 1
    return released


def tunnel_lock_file(staging_path: Path, tunnel_locks_dir: Path) -> Path:
    """The file a tunnel's lock of one staging item is kept in: two spellings of one folder have the same.

    Args:
        staging_path: The key the lock is taken under (a medium folder, or a tunnel's own key).
        tunnel_locks_dir: The directory holding the tunnel locks (``<data_dir>/locks/tunnel/``).

    Returns:
        Its path, which :func:`acquire_tunnel_lock` answers.
    """
    return _item_lock_path(staging_path, tunnel_locks_dir)


def is_tunnel_lock_held(staging_path: Path, tunnel_locks_dir: Path) -> bool:
    """Return ``True`` when a tunnel holds the lock of one staging item live.

    The per-item counterpart of :func:`any_tunnel_active`: a read-only probe, a lock left by a
    dead worker read as free.

    Args:
        staging_path: The key the lock was taken under (a medium folder, or a tunnel's own key).
        tunnel_locks_dir: The directory holding the tunnel locks (``<data_dir>/locks/tunnel/``).

    Returns:
        ``True`` when that item's lock is held by a live process.
    """
    return is_lock_held(_item_lock_path(staging_path, tunnel_locks_dir))


def _tunnel_wait_path(waiter: str, tunnel_locks_dir: Path) -> Path:
    """The file that records which item lock a tunnel was refused at.

    Args:
        waiter: The refused tunnel's id.
        tunnel_locks_dir: The directory holding the tunnel locks.

    Returns:
        ``<tunnel_locks_dir>/waits/<sha1(waiter)>.wait``, beside the locks (never matched by
        their ``*.lock`` glob).
    """
    digest = hashlib.sha1(waiter.encode()).hexdigest()  # non-cryptographic key derivation
    return tunnel_locks_dir / _TUNNEL_WAITS_SUBDIR / f"{digest}.wait"


def record_tunnel_wait(waiter: str, staging_path: Path, tunnel_locks_dir: Path) -> None:
    """Record that a tunnel was refused at the lock of *staging_path*, so it is not started while it is held.

    The supervisor reads it back (:func:`tunnel_waits_on_held`) before it starts the tunnel's next
    request: a worker started only to find the folder held again would be spawned at every
    admission tick for as long as the holder works.

    Args:
        waiter: The refused tunnel's id.
        staging_path: The key of the lock it was refused at.
        tunnel_locks_dir: The directory holding the tunnel locks.
    """
    wait = _tunnel_wait_path(waiter, tunnel_locks_dir)
    wait.parent.mkdir(parents=True, exist_ok=True)
    wait.write_text(str(staging_path), encoding="utf-8")


def clear_tunnel_wait(waiter: str, tunnel_locks_dir: Path) -> None:
    """Forget the lock a tunnel was refused at: it holds its own lock and climbs again.

    Args:
        waiter: The tunnel's id.
        tunnel_locks_dir: The directory holding the tunnel locks.
    """
    _tunnel_wait_path(waiter, tunnel_locks_dir).unlink(missing_ok=True)


def tunnel_wait_of(waiter: str, tunnel_locks_dir: Path) -> Path | None:
    """Read the folder a tunnel waits on.

    Args:
        waiter: The tunnel's id.
        tunnel_locks_dir: The directory holding the tunnel locks.

    Returns:
        It; ``None`` when none is recorded, or the record is unreadable.
    """
    try:
        return Path(_tunnel_wait_path(waiter, tunnel_locks_dir).read_text(encoding="utf-8"))
    except OSError:
        return None


def tunnel_waits_on_held(waiter: str, tunnel_locks_dir: Path) -> bool:
    """Return ``True`` when a tunnel was refused at an item lock that is still held live.

    Args:
        waiter: The tunnel's id.
        tunnel_locks_dir: The directory holding the tunnel locks.

    Returns:
        ``True`` while the lock its last execution was refused at is held by a live process;
        ``False`` when it recorded no refusal, the record is unreadable, or that lock is free.
    """
    held = tunnel_wait_of(waiter, tunnel_locks_dir)
    return held is not None and is_tunnel_lock_held(held, tunnel_locks_dir)


def is_index_held(index_db: Path) -> bool:
    """Whether a process writes the library's index: a scan, mostly (non-blocking probe).

    Args:
        index_db: ``library.db``.

    Returns:
        ``True`` while the kernel says its writer lock is taken (:func:`personalscraper.indexer.db.indexer_lock`).
    """
    return _is_flocked(Path(f"{index_db}.lock"))


def is_dispatch_disk_lock_held(disk_id: str, data_dir: Path) -> bool:
    """Return ``True`` when a process holds the dispatch lock of one disk (non-blocking probe).

    The kernel's flock on ``<data_dir>/locks/disk/<disk_id>.lock`` is the truth, never the pid its
    sidecar names: a holder killed outright leaves its sidecar, whose pid a live process may take
    again, while the kernel released its flock. A shared flock is tried without waiting and given
    back at once; a holder that meets it in that instant waits as for any other (``dispatch_disk_lock``).

    Args:
        disk_id: The configured id of the disk.
        data_dir: The configured pipeline data directory (``paths.data_dir``).

    Returns:
        ``True`` while that disk is being filed onto.
    """
    return _is_flocked(data_dir / "locks" / _DISK_LOCKS_SUBDIR / f"{disk_id}.lock")


def _is_flocked(lock_file: Path) -> bool:
    """Whether the kernel says a lock file is held.

    Args:
        lock_file: The file.

    Returns:
        ``True`` while it is; ``False`` for one nobody ever took.
    """
    try:
        fd = os.open(lock_file, os.O_RDONLY)
    except OSError:
        # No lock file: nobody ever took this lock.
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)  # closing the descriptor gives back the shared flock it took
    return False


@contextmanager
def dispatch_disk_lock(disk_id: str, data_dir: Path, *, on_wait: Callable[[], None] | None = None) -> Iterator[None]:
    """Hold the dispatch lock of one disk for the ``with`` block, waiting for it if held.

    Two tunnels filing onto the same disk serialise here; tunnels filing onto two
    disks do not wait for each other. The lock is the core single-writer flock on
    ``<data_dir>/locks/disk/<disk_id>.lock`` (a PID sidecar beside it): the kernel
    releases it when its holder dies, so a crashed worker never leaves it held. It
    waits without a deadline, since a transfer onto a disk lasts as long as its copy; a holder that
    finds the disk held logs ``dispatch.disk_lock_waiting`` before it waits.

    Args:
        disk_id: The configured id of the destination disk.
        data_dir: The configured pipeline data directory (``paths.data_dir``).
        on_wait: Called once when the disk is found held, before the wait: the only place that knows it.

    Yields:
        ``None`` — the disk is held for the duration of the ``with`` block.
    """
    disk_locks_dir = data_dir / "locks" / _DISK_LOCKS_SUBDIR
    disk_locks_dir.mkdir(parents=True, exist_ok=True)
    with ExitStack() as held:
        try:
            held.enter_context(db_lock(disk_locks_dir / disk_id, timeout=0))
        except SqliteLockError:
            # Held by another tunnel's dispatch: say who waits for what, then wait for it.
            log.info("dispatch.disk_lock_waiting", disk_id=disk_id)
            if on_wait is not None:
                on_wait()
            held.enter_context(db_lock(disk_locks_dir / disk_id, timeout=math.inf))
        yield


def _library_locks_dir(data_dir: Path) -> Path:
    """Return the directory of the library folder locks.

    Args:
        data_dir: The configured pipeline data directory (``paths.data_dir``).

    Returns:
        ``<data_dir>/locks/library``.
    """
    return data_dir / "locks" / _LIBRARY_LOCKS_SUBDIR


def _library_folder_key(folder: Path) -> str:
    """Return the name, without extension, of the lock file of one library folder.

    The key is the sha1 of the folder's absolute path, normalised so that two spellings of one folder
    share a lock: :func:`~personalscraper.core.path_forms.path_key`, ``.`` and ``..`` collapsed, the
    Unicode form composed (NFC) and the case folded, the library's disks being case-insensitive and
    macOS spelling accents in either form. A path is not
    resolved through symlinks: the disk may be unmounted, and every caller names the folder as the
    index and the dispatch do. Folding the case merges two folders that differ only by it on a
    case-sensitive disk, which only makes them wait for each other.

    Args:
        folder: The library folder, a media folder on a disk.

    Returns:
        The hex digest naming its lock file.
    """
    # The guards' one spelling (row 879): the seed-obligation lookups compare the same key.
    normalised = path_key(folder)
    return hashlib.sha1(normalised.encode("utf-8"), usedforsecurity=False).hexdigest()


@contextmanager
def library_folder_lock(folder: Path, data_dir: Path, *, timeout: float) -> Iterator[None]:
    """Hold the lock of one library folder for the ``with`` block.

    A kernel flock on ``<data_dir>/locks/library/<sha1(folder)>.lock`` (a PID sidecar beside it), the
    family of :func:`dispatch_disk_lock`: the kernel releases it when its holder dies, so a holder killed
    outright never leaves the folder held and a reused pid means nothing. Two holders of one folder
    serialise, holders of two folders do not wait for each other. A holder that finds the folder held
    logs ``dispatch.library_folder_lock_waiting`` before it waits.

    Args:
        folder: The library folder to hold.
        data_dir: The configured pipeline data directory (``paths.data_dir``).
        timeout: Seconds to wait for a held folder; ``0`` fails at once, ``math.inf`` waits as long as
            its holder lasts (a tunnel's dispatch, which waits for a deletion).

    Yields:
        ``None`` — the folder is held for the duration of the ``with`` block.

    Raises:
        SqliteLockError: The folder is still held by another process after ``timeout`` seconds.
    """
    locks_dir = _library_locks_dir(data_dir)
    locks_dir.mkdir(parents=True, exist_ok=True)
    path = locks_dir / _library_folder_key(folder)
    with ExitStack() as held:
        try:
            held.enter_context(db_lock(path, timeout=0))
        except SqliteLockError:
            if timeout <= 0:
                raise
            log.info("dispatch.library_folder_lock_waiting", folder=str(folder))
            held.enter_context(db_lock(path, timeout=timeout))
        yield


@contextmanager
def library_folders_lock(
    folders: Iterable[Path],
    data_dir: Path,
    *,
    timeout: float,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> Iterator[None]:
    """Hold the locks of several library folders for the ``with`` block, waiting for them within one bound.

    The folders are taken in the order of their lock keys, each without blocking and retried until the
    bound, the locks already taken kept meanwhile: every holder of several takes them in the same order,
    so two never wait for each other's. Spellings of one folder that share a key (:func:`library_folder_lock`)
    are held once: a process never waits for its own lock. A folder still held at the bound gives back
    everything taken before it. A holder that finds a folder held logs ``deletion.library_folder_waiting``.

    Args:
        folders: The library folders to hold.
        data_dir: The configured pipeline data directory (``paths.data_dir``).
        timeout: Seconds to wait, for all of them together; ``0`` fails at the first folder held.
        sleep: Pauses between two attempts.
        monotonic: Monotonic seconds, bounding the wait.

    Yields:
        ``None`` — every folder is held for the duration of the ``with`` block.

    Raises:
        SqliteLockError: A folder is still held by another process after ``timeout`` seconds.
        OSError: A lock file cannot be opened (a descriptor or permission refusal): nothing is held.
    """
    by_key = {_library_folder_key(folder): folder for folder in folders}
    deadline = monotonic() + max(timeout, 0)
    with ExitStack() as held:
        for key in sorted(by_key):
            waited = False
            while True:
                try:
                    held.enter_context(library_folder_lock(by_key[key], data_dir, timeout=0))
                except SqliteLockError:
                    if monotonic() >= deadline:
                        raise
                    if not waited:
                        log.info("deletion.library_folder_waiting", folder=str(by_key[key]))
                        waited = True
                    sleep(_FOLDER_RETRY_S)
                else:
                    break
        yield


def is_library_folder_held(folder: Path, data_dir: Path) -> bool:
    """Return ``True`` when a process holds the lock of one library folder (non-blocking probe).

    The per-folder counterpart of :func:`any_library_folder_held`, fail-closed as it is: a lock file that is
    there and cannot be probed reads held.

    Args:
        folder: The library folder, in the spelling its holder takes it by.
        data_dir: The configured pipeline data directory (``paths.data_dir``).

    Returns:
        ``True`` while a deletion or a dispatch holds that folder, or when that cannot be told.
    """
    name = f"{_library_folder_key(folder)}.lock"
    try:
        fd = os.open(_library_locks_dir(data_dir) / name, os.O_RDONLY)
    except (FileNotFoundError, NotADirectoryError):
        # Nobody ever locked this folder.
        return False
    except OSError as exc:
        log.warning("lock.library_folder_probe_unreadable", lock_file=name, error=str(exc))
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(fd)  # closing the descriptor gives back the shared flock it took
    return False


def any_library_folder_held(data_dir: Path) -> bool:
    """Return ``True`` when a process holds the lock of any library folder (non-blocking probe).

    As :func:`is_dispatch_disk_lock_held`, over every lock file of ``<data_dir>/locks/library/``: the
    kernel's flock is the truth, never the pid a sidecar names. A shared flock is tried on each file
    without waiting and given back at once; a holder that meets it in that instant waits as for any
    other (:func:`library_folder_lock`).

    Fail-closed: a probe that cannot look reads held, never free. A lock file that is no longer there
    (``ENOENT``: it was listed, then removed) holds nothing; one that cannot be opened for any other
    reason (``EMFILE``, ``EACCES``), or a directory that cannot be listed, may be held by anyone, and a
    guard that read it free would let a deletion and a filing meet.

    Args:
        data_dir: The configured pipeline data directory (``paths.data_dir``).

    Returns:
        ``True`` while a deletion or a tunnel's dispatch holds a library folder, or when that cannot be
        told.
    """
    locks_dir = _library_locks_dir(data_dir)
    try:
        with os.scandir(locks_dir) as entries:
            lock_files = sorted(entry.name for entry in entries if entry.name.endswith(".lock"))
    except (FileNotFoundError, NotADirectoryError):
        # No folder was ever locked.
        return False
    except OSError as exc:
        log.warning("lock.library_folder_probe_unreadable", locks_dir=str(locks_dir), error=str(exc))
        return True
    for name in lock_files:
        try:
            fd = os.open(locks_dir / name, os.O_RDONLY)
        except FileNotFoundError:
            continue
        except OSError as exc:
            log.warning("lock.library_folder_probe_unreadable", lock_file=name, error=str(exc))
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError as exc:
            log.warning("lock.library_folder_probe_unreadable", lock_file=name, error=str(exc))
            return True
        finally:
            os.close(fd)  # closing the descriptor gives back the shared flock it took
    return False

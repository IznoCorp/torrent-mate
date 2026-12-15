"""Pipeline lock file — prevents concurrent pipeline executions.

Uses a PID-based lock file in the project data directory (configured
via ``paths.data_dir`` in config.json5, defaults to ``./.data/``).
Detects and cleans up stale locks from crashed processes.

Lock is acquired at CLI command level (not in run_*() functions)
to avoid double-lock when the `run` command calls individual steps.

Two-tier mutual-exclusion model (webui-ux phase 4, scoped scrape locking)
------------------------------------------------------------------------

* **Global pipeline holders** (full run / individual steps / maintenance /
  analyze) take the single ``pipeline.lock`` through :func:`acquire_pipeline_lock`.
  They dispatch/move files, so at most ONE may run at a time AND none may run
  while a ``scrape-resolve`` is mid-writing an item.
* **Scrape-resolve runs** take a **per-staging-item** lock under
  ``scrape_locks_dir`` through :func:`acquire_scrape_resolve_lock`. Two resolves
  on distinct staging paths run in PARALLEL, but any resolve is mutually
  exclusive with any global holder.

Fail-closed ordering (do NOT invert): each side *creates its own claim BEFORE
checking the other side*.  A global holder acquires ``pipeline.lock`` first, THEN
checks the scrape dir; a resolve registers its item lock first, THEN asks whether a
writer runs (``writer_running``: the store's writer, ``pipeline.lock`` read beside it
while the file lasts, :mod:`personalscraper.app.supervisor.hold`).  In any interleaving at
most one side passes its check; if both race, both back off (safe — never both proceed).  A check-then-claim order would
let both proceed, corrupting an item mid-dispatch.

Tunnel workers (K4b) do not take ``pipeline.lock``: several run at once, so each takes a
**per-staging-item** tunnel lock under ``<data_dir>/locks/tunnel/`` through
:func:`acquire_tunnel_lock`, of the scrape-resolve family above (same naming, same
claim-first-then-verify against the writer). :func:`acquire_pipeline_lock` backs off
from a live tunnel lock as it does from a live resolve. Two tunnels filing onto one disk
serialise on :func:`dispatch_disk_lock` (``<data_dir>/locks/disk/<disk_id>.lock``), which the
batch never takes: it runs alone under ``pipeline.lock``.

A tunnel's dispatch also takes the **library folder lock** of the folder it files into, inside the
disk lock and before the copy (:func:`library_folder_lock`, ``<data_dir>/locks/library/<sha1(folder)>.lock``):
a library deletion takes the locks of the folders it deletes and never a disk lock, so it waits for a tunnel
filing into one of them and not for a tunnel filing another medium. The batch's dispatch takes none: it runs
under ``pipeline.lock``, which the deletion's writer check sees. The deletion takes no file: a holder of
``pipeline.lock`` (and the admission of the pipeline lane) backs off from a library folder held, as from a
tunnel or a resolve (:func:`any_library_folder_held`), and the deletion reads the writer after its folder
locks, each side claiming before it verifies.

Lock order (a holder of several takes them in this order, never the reverse):
``pipeline.lock > tunnel lock > disk lock > library folder lock > indexer_lock > acquire.db.lock > app.db.lock``.
The lease and the admission are brief ``app.db`` transactions, leaves. A deletion takes folder locks only,
never a disk lock: no cycle.

A maintenance worker (K8) holds ``pipeline.lock`` for the command it runs as its child, and names
itself in :data:`PARENT_LOCK_ENV`. Only the direct child of the named holder is believed. The command
takes the lock over at its start (:func:`command_under_parent_lock`), writing its own pid, so a parent
killed outright leaves the lock held by the process that writes; at its end it hands the lock back to
its parent, or removes it once the parent is gone. A command whose parent no longer holds the lock for
it runs nothing. Its own claims of the lock meanwhile find it held for it. A process told of such a
parent removes no lock but its own: orphaned, it must not remove the next holder's.
"""

import fcntl
import hashlib
import math
import os
import signal
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import FrameType
from typing import Final

from personalscraper.core.sqlite import SqliteLockError, db_lock
from personalscraper.logger import configure_logging, get_logger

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

#: The pid of the process that holds ``pipeline.lock`` for the command it runs as its child.
PARENT_LOCK_ENV: Final = "PERSONALSCRAPER_PIPELINE_LOCK_PARENT"

#: The locks this process took over from its parent (resolved paths), handed back at their release.
_taken_from_parent: set[Path] = set()

#: The locks held for this whole command (resolved paths): its inner claims and releases leave them as they are.
_held_for_command: set[Path] = set()


def _default_lock_file() -> Path:
    """Return the default lock file path from config.

    Returns:
        Path to pipeline.lock inside the configured data directory.
    """
    from personalscraper.conf.loader import load_config, resolve_config_path

    config = load_config(resolve_config_path())
    return config.paths.data_dir / "pipeline.lock"


def held_by_parent(lock_file: Path) -> bool:
    """Whether *lock_file* is held for this process by its parent (:data:`PARENT_LOCK_ENV`).

    Args:
        lock_file: The lock file.

    Returns:
        ``True`` only when the variable names this process's parent AND the lock holds that pid.
    """
    declared = os.environ.get(PARENT_LOCK_ENV)
    if declared is None or declared != str(os.getppid()):
        return False
    try:
        return lock_file.read_text().strip() == declared
    except OSError:
        return False


def _left_to_another(lock_file: Path) -> bool:
    """Whether a process run under a parent's lock (:data:`PARENT_LOCK_ENV`) must not remove *lock_file*.

    Args:
        lock_file: The lock file.

    Returns:
        ``True`` when the variable is set and the lock holds another process's pid.
    """
    if PARENT_LOCK_ENV not in os.environ:
        return False
    try:
        return lock_file.read_text().strip() != str(os.getpid())
    except OSError:
        return False


def _write_holder(lock_file: Path, pid: int) -> None:
    """Name *pid* in a lock this process holds, in one step: never missing, never half written.

    Args:
        lock_file: The lock file.
        pid: The holder it names from now.
    """
    # Not ``*.lock``: the directories of item locks are read by that pattern.
    fresh = lock_file.with_name(f"{lock_file.name}.{os.getpid()}")
    fresh.write_text(str(pid))
    os.replace(fresh, lock_file)


def _hand_back(lock_file: Path) -> None:
    """Give a lock taken over back to the parent, or remove it once the parent is gone.

    Only a lock still naming this process is touched: while it lives nobody else can claim it, so the
    hand-back overwrites no other holder.

    Args:
        lock_file: The lock file.
    """
    try:
        holder = lock_file.read_text().strip()
    except OSError:
        return
    if holder != str(os.getpid()):
        log.debug("lock_left_to_its_holder", lock_file=str(lock_file))
        return
    # Read once: a parent dying between two reads would put pid 1, held for ever, in the lock.
    parent = os.getppid()
    if os.environ.get(PARENT_LOCK_ENV) == str(parent):
        _write_holder(lock_file, parent)
        log.debug("lock_handed_back", lock_file=str(lock_file))
        return
    lock_file.unlink(missing_ok=True)
    log.debug("lock_released", lock_file=str(lock_file))


@contextmanager
def command_under_parent_lock() -> Iterator[None]:
    """Hold the parent's ``pipeline.lock`` under this command's pid for the whole ``with`` block.

    Does nothing unless :data:`PARENT_LOCK_ENV` is set. The lock is handed back to the parent on every
    way out, a SIGTERM included (which still ends the process), or removed once the parent is gone.

    Yields:
        ``None`` — the command runs.

    Raises:
        SystemExit: 3 (lock busy) when the declared parent no longer holds the lock for this process;
            the block never runs.
    """
    declared = os.environ.get(PARENT_LOCK_ENV)
    if declared is None:
        yield
        return
    lock_file = _default_lock_file()
    scrape_locks_dir = scrape_locks_dir_for(lock_file.parent)
    if not (held_by_parent(lock_file) and acquire_pipeline_lock(lock_file, scrape_locks_dir)):
        # A dead parent reads this process's output no more: only the log file says why nothing ran.
        configure_logging()
        log.error("command_refused_parent_lock_lost", lock_file=str(lock_file), parent=declared)
        raise SystemExit(3)
    key = lock_file.resolve()
    _held_for_command.add(key)

    def _release() -> None:
        """End the command's hold: the lock goes back to the parent, or away once it is gone."""
        _held_for_command.discard(key)
        release_lock(lock_file)

    def _on_sigterm(signum: int, _frame: FrameType | None) -> None:
        """Hand the lock back, then die of the signal as an unhandled one would.

        Args:
            signum: The signal.
            _frame: The frame it interrupted.
        """
        try:
            _release()
        finally:
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)

    previous = signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        yield
    finally:
        _release()
        signal.signal(signal.SIGTERM, previous)


@contextmanager
def held_for_parent(lock_file: Path) -> Iterator[None]:
    """Mark *lock_file* as held for this whole command by the worker that started it, taking nothing.

    The transition's half of a command run by a worker (:func:`~personalscraper.cli_helpers.write_hold.write_hold`,
    case 1): the worker still holds ``pipeline.lock`` for the request the command runs under, naming itself in
    :data:`PARENT_LOCK_ENV`. The command no longer takes the file over; it only reads it as its own, so its inner
    claims and releases (:func:`acquire_pipeline_lock`, :func:`release_lock`) and a deletion's writer check
    (:func:`is_held_for_command`) leave it alone. The file is never written. Nothing is marked when no parent
    holds the file for this process.

    Args:
        lock_file: The lock file.

    Yields:
        ``None`` for the duration of the command.
    """
    if not held_by_parent(lock_file):
        yield
        return
    key = lock_file.resolve()
    _held_for_command.add(key)
    try:
        yield
    finally:
        _held_for_command.discard(key)


def is_held_for_command(lock_file: Path) -> bool:
    """Whether this process holds *lock_file* for the whole command it runs (:func:`command_under_parent_lock`).

    A reader of the writer that finds the file naming this very process must not count it as a writer
    against itself: the command's own work is what the file holds.

    Args:
        lock_file: The lock file.

    Returns:
        ``True`` inside the ``with`` block of :func:`command_under_parent_lock` that took *lock_file* over.
    """
    return lock_file.resolve() in _held_for_command


def acquire_lock(lock_file: Path | None = None) -> bool:
    """Create a lock file with the current process PID.

    Checks for existing locks and handles stale ones (dead process)
    or locks held by other users (PermissionError on os.kill).
    Creates parent directory if it doesn't exist.

    Args:
        lock_file: Path to the lock file. Defaults to settings.data_dir/pipeline.lock.

    Returns:
        True if lock was acquired, False if another live instance holds it.
    """
    if lock_file is None:
        lock_file = _default_lock_file()
    lock_file.parent.mkdir(parents=True, exist_ok=True)

    if lock_file.exists():
        try:
            stored_pid = int(lock_file.read_text().strip())
        except ValueError:
            # Corrupt PID file — remove stale lock
            log.info("stale_lock_removed", lock_file=str(lock_file))
            lock_file.unlink(missing_ok=True)
        else:
            try:
                os.kill(stored_pid, 0)
                # Process is alive → lock is valid
                log.warning("lock_held", pid=stored_pid, lock_file=str(lock_file))
                return False
            except ProcessLookupError:
                # Process dead → stale lock, safe to remove
                log.info("stale_lock_removed", lock_file=str(lock_file))
                lock_file.unlink(missing_ok=True)
            except PermissionError:
                # Process exists but owned by another user — treat as live
                log.warning("lock_held_other_user", pid=stored_pid, lock_file=str(lock_file))
                return False

    # Atomic lock creation — O_CREAT|O_EXCL fails if file already exists,
    # closing the TOCTOU race window between exists() check and write.
    try:
        fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        # Another process grabbed the lock between our stale check and now
        log.warning("lock_race_lost", lock_file=str(lock_file))
        return False
    log.debug("lock_acquired", pid=os.getpid(), lock_file=str(lock_file))
    return True


def is_lock_held(lock_file: Path | None = None) -> bool:
    """Return ``True`` if *lock_file* is held by a live process (read-only probe).

    Implements the SAME stale-PID detection as :func:`acquire_lock` — exists +
    valid PID integer + ``os.kill(pid, 0)`` alive → ``True``; missing / stale /
    corrupt → ``False`` (with no write and no unlink); owned by another user
    (``PermissionError`` on ``os.kill``) → ``True`` (lock held by another
    user's live process, mirroring :func:`acquire_lock`).

    Safe to call every poll cycle from a long-lived daemon (the Watcher loop)
    that must not mutate a lock owned by a concurrent pipeline run.

    Args:
        lock_file: Path to the lock file.  Defaults to
            ``paths.data_dir / "pipeline.lock"`` resolved from config.

    Returns:
        ``True`` when the lock file exists AND contains a PID of a live process
        reachable by the current user; ``False`` otherwise.
    """
    if lock_file is None:
        lock_file = _default_lock_file()
    if not lock_file.exists():
        return False
    try:
        stored_pid = int(lock_file.read_text().strip())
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
    try:
        os.kill(stored_pid, 0)
        # Process is alive — lock is valid.
        return True
    except ProcessLookupError:
        # Process dead — lock is stale.
        return False
    except PermissionError:
        # Process exists but owned by another user — treat as held.
        return True


def release_lock(lock_file: Path | None = None) -> None:
    """Remove the lock file; a process run under its parent's lock removes none but its own.

    A lock taken over from the parent (:data:`PARENT_LOCK_ENV`) is handed back to it instead; one held
    for the whole command (:func:`command_under_parent_lock`) is left to be handed back at its end.

    Args:
        lock_file: Path to the lock file. Defaults to settings.data_dir/pipeline.lock.
    """
    if lock_file is None:
        lock_file = _default_lock_file()
    if _held_for_command and lock_file.resolve() in _held_for_command:
        return
    if _taken_from_parent and lock_file.resolve() in _taken_from_parent:
        _taken_from_parent.discard(lock_file.resolve())
        _hand_back(lock_file)
        return
    if _left_to_another(lock_file):
        log.debug("lock_left_to_its_holder", lock_file=str(lock_file))
        return
    lock_file.unlink(missing_ok=True)
    log.debug("lock_released", lock_file=str(lock_file))


# ---------------------------------------------------------------------------
# Two-tier mutual exclusion — global pipeline lock vs scoped scrape-resolve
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
    :func:`is_lock_held` (the same stale-PID detection used by the global
    lock).  A missing directory means no resolve has ever registered a lock →
    ``False``.  Stale locks (dead pid / corrupt / missing) are treated as
    inactive so a crashed resolve never blocks the pipeline forever.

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


def acquire_pipeline_lock(lock_file: Path, scrape_locks_dir: Path) -> bool:
    """Acquire the global ``pipeline.lock``, fail-closed against active resolves and tunnels.

    Claim-first-then-verify: acquire the global lock FIRST, then check the
    scrape-lock directory and the tunnel-lock directory beside it
    (``<data_dir>/locks/tunnel/``, the sibling of *scrape_locks_dir*).  This
    ordering (never inverted) makes the mutual exclusion with
    :func:`acquire_scrape_resolve_lock` and :func:`acquire_tunnel_lock` fail-closed —
    if an item holder races us, at most one side passes its post-claim check; if
    both race, both back off (safe).

    Args:
        lock_file: Path to the global ``pipeline.lock``.
        scrape_locks_dir: The directory holding per-staging-item scrape locks
            (``<data_dir>/locks/scrape/``).

    Returns:
        ``True`` when the global lock was acquired AND no scrape-resolve nor tunnel
        is active; ``False`` when another global holder owns the lock, or when an
        item holder is active, or a library folder is held by a deletion (in which case the
        just-acquired global lock is released before returning so it is never leaked). ``True`` too
        when this process's parent holds the lock for it (:data:`PARENT_LOCK_ENV`): the lock is taken
        over, this process's pid written in it, and the checks are the parent's, passed when it
        claimed it. ``True`` as well when the command already holds it so
        (:func:`command_under_parent_lock`).
    """
    if _held_for_command and lock_file.resolve() in _held_for_command:
        return True
    if held_by_parent(lock_file):
        _write_holder(lock_file, os.getpid())
        _taken_from_parent.add(lock_file.resolve())
        return True
    if not acquire_lock(lock_file):
        return False
    # Claim-first-then-verify: the global lock now exists on disk, so a resolve
    # starting concurrently will observe it in ITS post-claim check.  Only after
    # claiming do we check the scrape dir — if a resolve already registered its
    # item lock before we claimed, back off and release the global lock.
    #
    # The probe runs INSIDE try/except (SF5): if any_scrape_resolve_active raises
    # an unexpected error (dir mutated mid-glob, a non-OSError FS failure), the
    # just-claimed global lock must NOT be leaked — release it before re-raising
    # so no exception path leaves pipeline.lock claimed on disk.
    tunnel_locks_dir = scrape_locks_dir.parent / _TUNNEL_LOCKS_SUBDIR
    data_dir = scrape_locks_dir.parent.parent
    try:
        scrape_active = any_scrape_resolve_active(scrape_locks_dir)
        tunnel_active = not scrape_active and any_tunnel_active(tunnel_locks_dir)
        library_active = not (scrape_active or tunnel_active) and any_library_folder_held(data_dir)
    except Exception:
        release_lock(lock_file)
        raise
    if scrape_active:
        release_lock(lock_file)
        log.warning("pipeline_lock_backoff_scrape_active", scrape_locks_dir=str(scrape_locks_dir))
        return False
    if tunnel_active:
        release_lock(lock_file)
        log.warning("pipeline_lock_backoff_tunnel_active", tunnel_locks_dir=str(tunnel_locks_dir))
        return False
    if library_active:
        # A library deletion (or a tunnel's dispatch) holds a folder: it takes no file, so the file's holder yields.
        release_lock(lock_file)
        log.warning("pipeline_lock_backoff_library_folder_held", data_dir=str(data_dir))
        return False
    return True


def _item_lock_path(staging_path: Path, locks_dir: Path) -> Path:
    """The lock file of one staging item: ``<sha1(str(staging_path))>.lock`` in *locks_dir*.

    Args:
        staging_path: The staging directory of the item.
        locks_dir: The directory of the item locks.

    Returns:
        The item's lock file path (it need not exist).
    """
    digest = hashlib.sha1(str(staging_path).encode()).hexdigest()  # non-cryptographic key derivation
    return locks_dir / f"{digest}.lock"


def _acquire_item_lock(
    staging_path: Path, locks_dir: Path, backoff_event: str, writer_running: Callable[[], bool]
) -> Path | None:
    """Register a per-staging-item lock in *locks_dir*, fail-closed against the writer.

    Claim-first-then-verify: the item lock ``<sha1(str(staging_path))>.lock`` is acquired
    FIRST, then *writer_running* is asked; a live writer makes the just-acquired item lock
    released before returning. The writer is the store's (a pipeline-lane request the supervisor
    admitted, a hand command holding the lease, a process holding ``pipeline.lock`` while that
    lasts): this module stays engine-level and is told how to ask, never where.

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

    The item lock name is ``<sha1(str(staging_path))>.lock`` so two resolves on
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
    ``<sha1(str(staging_path))>.lock`` in *tunnel_locks_dir*, claimed first and then
    checked against the writer. Tunnels on distinct items run in parallel; a
    second tunnel on the same item is refused; a lock left by a dead worker is
    reclaimed. :func:`acquire_pipeline_lock` backs off while any tunnel lock is live.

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
            holder = int(item_lock.read_text().strip())
        except (OSError, ValueError):
            continue
        if holder == pid:
            release_lock(item_lock)
            released += 1
    return released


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


def tunnel_waits_on_held(waiter: str, tunnel_locks_dir: Path) -> bool:
    """Return ``True`` when a tunnel was refused at an item lock that is still held live.

    Args:
        waiter: The tunnel's id.
        tunnel_locks_dir: The directory holding the tunnel locks.

    Returns:
        ``True`` while the lock its last execution was refused at is held by a live process;
        ``False`` when it recorded no refusal, the record is unreadable, or that lock is free.
    """
    try:
        held = _tunnel_wait_path(waiter, tunnel_locks_dir).read_text(encoding="utf-8")
    except OSError:
        return False
    return is_tunnel_lock_held(Path(held), tunnel_locks_dir)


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
    try:
        fd = os.open(data_dir / "locks" / _DISK_LOCKS_SUBDIR / f"{disk_id}.lock", os.O_RDONLY)
    except OSError:
        # No lock file: no dispatch ever took this disk's lock.
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)  # closing the descriptor gives back the shared flock it took
    return False


@contextmanager
def dispatch_disk_lock(disk_id: str, data_dir: Path) -> Iterator[None]:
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
    share a lock: ``.`` and ``..`` collapsed, the Unicode form composed (NFC) and the case folded, the
    library's disks being case-insensitive and macOS spelling accents in either form. A path is not
    resolved through symlinks: the disk may be unmounted, and every caller names the folder as the
    index and the dispatch do. Folding the case merges two folders that differ only by it on a
    case-sensitive disk, which only makes them wait for each other.

    Args:
        folder: The library folder, a media folder on a disk.

    Returns:
        The hex digest naming its lock file.
    """
    normalised = unicodedata.normalize("NFC", os.path.normpath(os.path.abspath(folder))).casefold()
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

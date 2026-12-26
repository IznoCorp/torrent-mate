"""Who writes the staging and the library, read in one place from ``app.db`` and the process table.

A global lock file once answered that question; the answer is the store's: a pipeline-lane
request the supervisor admitted is a writer, and so is a hand command that holds the supervisor's
lease because no supervisor runs (DESIGN § 2.3). :func:`writer` is a pure read: it takes nothing,
writes nothing and keeps no state, so every reader (the admission, the item locks, the quiet window,
System) asks the same question of the same rows.

A writer that is not :attr:`~Writer.alive` is still read, so System can draw it stale, but it
excludes nothing: as a dead pid in the old file excluded nothing.

A maintenance request's worker may be killed outright while its command goes on: the request is then
still a writer, alive while ``run_request.child_pid`` runs (DESIGN § 2.4); and a lease whose
``run_lease.holder_kind`` is ``command`` is a hand command's, a writer to every process but its holder (the
command's own deletion, run under the lease it holds, is not stopped by it).
"""

from __future__ import annotations

import os
import socket
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from personalscraper import lock
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import COMMAND_HOLDER, Lane, Lease, RunKind, RunRequest
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.run_reaper import pid_alive as process_runs

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

#: The holder kind of a lease taken by a hand command (the supervisor's own is ``supervisor``).
COMMAND: Final = COMMAND_HOLDER


@dataclass(frozen=True)
class Writer:
    """One writer of the staging and the library.

    Attributes:
        kind: ``request`` for a pipeline-lane request the supervisor admitted, ``command`` for a hand
            command holding the lease.
        uid: The request's uid; ``None`` for a command.
        request_kind: The request's kind; ``None`` for a command.
        command: The command's name; ``None`` for a request, and for a command not named yet.
        pid: The process that writes: a request's worker, or its child when the worker is gone and the
            child runs, a command's own; ``None`` for a request admitted whose worker is not started yet.
        since: When it began to hold (epoch): the admission, or the claim of the lease.
        alive: Whether it excludes others: its process runs and it has not gone silent. A writer not
            alive is read but holds nothing.
    """

    kind: Literal["request", "command"]
    uid: RunUid | None
    request_kind: RunKind | None
    command: str | None
    pid: int | None
    since: float | None
    alive: bool


def _of_request(request: RunRequest, now: float, pid_alive: Callable[[int], bool]) -> Writer:
    """The writer a running pipeline-lane request is.

    It is alive while its worker's process runs and the worker has beaten within three heartbeats (a
    pid that answers beside a silent heartbeat is a reused pid), or, admitted and not started yet,
    while it is not stale; or, its worker gone, while the child it spawned runs (the command goes on
    writing when its worker is killed outright, and has no heartbeat of its own).

    Args:
        request: The running request.
        now: The epoch to judge at.
        pid_alive: Whether a process id names a live process of this machine.

    Returns:
        The writer.
    """
    pid = request.worker_pid
    worker_runs = not request.stale(now) and (pid is None or pid_alive(pid))
    child = request.child_pid
    child_runs = not worker_runs and child is not None and pid_alive(child)
    return Writer(
        kind="request",
        uid=request.uid,
        request_kind=request.kind,
        command=None,
        pid=child if child_runs else pid,
        since=request.admitted_at,
        alive=worker_runs or child_runs,
    )


def _of_command(lease: Lease, now: float, pid_alive: Callable[[int], bool], this_host: str) -> Writer:
    """The writer a lease held by a hand command is.

    It is alive while the lease is live and its holder runs: a process id only means something on its
    own machine, so a holder of another host is alive while its lease is, and lapses with it.

    Args:
        lease: The lease, held by a command.
        now: The epoch to judge at.
        pid_alive: Whether a process id names a live process of this machine.
        this_host: This machine.

    Returns:
        The writer.
    """
    runs = lease.holder_host != this_host or pid_alive(lease.holder_pid)
    return Writer(
        kind="command",
        uid=None,
        request_kind=None,
        command=lease.holder_command,
        pid=lease.holder_pid,
        since=lease.taken_at,
        alive=lease.live(now) and runs,
    )


def _held_by_this_process(lease: Lease, this_host: str) -> bool:
    """Whether the lease is the one this very process holds.

    Args:
        lease: The lease, held by a command.
        this_host: This machine.

    Returns:
        ``True`` when its holder is this process.
    """
    return lease.holder_host == this_host and lease.holder_pid == os.getpid()


def writer_of(
    requests: Iterable[RunRequest],
    lease: Lease | None,
    now: float,
    *,
    pid_alive: Callable[[int], bool],
    this_host: str,
    but: RunUid | None = None,
) -> Writer | None:
    """Who writes, from the rows already read: what :func:`writer` does after its two reads.

    For a reader that holds the rows without an :class:`AppStore` (the reprise reads ``app.db`` as
    it stands, through its own connection).

    Args:
        requests: The running requests of the pipeline lane.
        lease: The lease, as stored; ``None`` when none.
        now: The epoch to judge at.
        pid_alive: Whether a process id names a live process of this machine.
        this_host: This machine, for the lease's holder.
        but: The request the caller runs under: it is not its own writer.

    Returns:
        The writer; when several are read, one that excludes before one that does not, the longest
        holding first. ``None`` when nobody writes.
    """
    found = [_of_request(request, now, pid_alive) for request in requests if request.uid != but]
    # A hand command's own deletion runs under the lease the command holds: it is not its own writer.
    if lease is not None and lease.holder_kind == COMMAND and not _held_by_this_process(lease, this_host):
        found.append(_of_command(lease, now, pid_alive, this_host))
    if not found:
        return None
    return min(found, key=lambda w: (not w.alive, w.since if w.since is not None else now))


def writer(
    store: AppStore,
    now: float,
    *,
    pid_alive: Callable[[int], bool],
    this_host: str,
    but: RunUid | None = None,
) -> Writer | None:
    """Who writes the staging and the library now, if anyone.

    Two reads, not one transaction: the caller may already hold one. A request settling between them
    reads as no writer for that instant, as a lock file removed at that instant did.

    Args:
        store: The environment's ``app.db``.
        now: The epoch to judge at.
        pid_alive: Whether a process id names a live process of this machine.
        this_host: This machine, for the lease's holder.
        but: The request the caller runs under (a maintenance command's own deletion): it is not its
            own writer.

    Returns:
        The writer; when several are read (a settle not yet done), one that excludes before one that
        does not, the longest holding first. ``None`` when nobody writes.
    """
    return writer_of(
        store.runs.running(Lane.PIPELINE),
        store.lease.read(),
        now,
        pid_alive=pid_alive,
        this_host=this_host,
        but=but,
    )


def pipeline_paused(data_dir: Path) -> bool:
    """Whether the pipeline is paused: nothing of the pipeline and tunnel lanes starts until it is lifted.

    Args:
        data_dir: The configured data directory.

    Returns:
        ``True`` while ``pipeline.pause`` is there.
    """
    return (data_dir / "pipeline.pause").exists()


def held_item(data_dir: Path) -> str | None:
    """Which kind of item a live lock holds, if any: what a pipeline-lane writer must not start beside.

    The other half of claim-then-verify (DESIGN § 2.2): an item holder claims its lock and then reads the
    writer; a writer, admitted first, reads the item locks. In any order at most one passes, and both may back
    off. The admission reads it to make a request wait visibly, the worker reads it once started and exits
    :data:`~personalscraper.app.supervisor.launcher.HELD_EXIT` before it writes anything.

    A stale lock (a dead pid, a corrupt file) holds nothing. A library folder is read fail-closed
    (:func:`~personalscraper.lock.any_library_folder_held`): a probe that cannot look reads held.

    Args:
        data_dir: The configured data directory.

    Returns:
        ``scrape`` for a live resolve, ``tunnel`` for a live tunnel, ``library`` for a library folder a
        deletion or a dispatch holds; ``None`` when no item is held.
    """
    if lock.any_scrape_resolve_active(lock.scrape_locks_dir_for(data_dir)):
        return "scrape"
    if lock.any_tunnel_active(lock.tunnel_locks_dir_for(data_dir)):
        return "tunnel"
    if lock.any_library_folder_held(data_dir):
        return "library"
    return None


def excludes(found: Writer | None) -> bool:
    """Whether a writer read keeps another from starting: it is there, and it is alive.

    Args:
        found: What :func:`writer` answered.

    Returns:
        ``False`` for no writer, and for one not alive.
    """
    return found is not None and found.alive


def reader(
    store: AppStore,
    *,
    but: RunUid | None = None,
    pid_alive: Callable[[int], bool] = process_runs,
    this_host: str | None = None,
    clock: Callable[[], float] = time.time,
) -> Callable[[], Writer | None]:
    """Bind :func:`writer` to a store, so a caller that asks again and again passes nothing.

    Args:
        store: The environment's ``app.db``.
        but: The request the caller runs under, which is not its own writer.
        pid_alive: Whether a process id names a live process of this machine.
        this_host: This machine; ``socket.gethostname()`` when ``None``.
        clock: The epoch clock, read at each call.

    Returns:
        A function that reads the writer now.
    """
    host = this_host if this_host is not None else socket.gethostname()

    def read() -> Writer | None:
        """Read the writer at this instant.

        Returns:
            The writer, or ``None``.
        """
        return writer(store, clock(), pid_alive=pid_alive, this_host=host, but=but)

    return read


@contextmanager
def reading(
    config: Config,
    *,
    but: RunUid | None = None,
    pid_alive: Callable[[int], bool] = process_runs,
    clock: Callable[[], float] = time.time,
) -> Iterator[Callable[[], Writer | None]]:
    """Open the environment's ``app.db`` and hand back a read of its writer, for a process that holds no store.

    A resolve, the health check: each asks the same question of the same rows as the supervisor does.

    Args:
        config: The configuration (``paths.data_dir`` names the store).
        but: The request the caller runs under, which is not its own writer.
        pid_alive: Whether a process id names a live process of this machine.
        clock: The epoch clock, read at each call.

    Yields:
        A function that reads the writer now; the store opens on its first call and closes with the block.
    """
    data_dir = Path(config.paths.data_dir)
    store = AppStore(store_path(data_dir, StoreName.APP))
    try:
        yield reader(store, but=but, pid_alive=pid_alive, clock=clock)
    finally:
        store.close()

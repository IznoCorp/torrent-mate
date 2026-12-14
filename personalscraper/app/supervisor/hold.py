"""Who writes the staging and the library, read in one place from ``app.db`` and the process table.

``pipeline.lock`` answered that question with a file; the answer is the store's: a pipeline-lane
request the supervisor admitted is a writer, and so is a hand command that holds the supervisor's
lease because no supervisor runs (DESIGN § 2.3). :func:`writer` is a pure read: it takes nothing,
writes nothing and keeps no state, so every reader (the admission, the item locks, the quiet window,
Système) asks the same question of the same rows.

A writer that is not :attr:`~Writer.alive` is still read, so Système can draw it stale, but it
excludes nothing: as a dead pid in the old file excluded nothing.

Not wired yet: nothing calls :func:`writer`. A maintenance request's worker may be killed outright
while its command goes on: the request is then still a writer, alive while ``run_request.child_pid``
runs (DESIGN § 2.4); and a lease whose ``run_lease.holder_kind`` is ``command`` is a hand command's.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal

from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import COMMAND_HOLDER, Lane, Lease, RunKind, RunRequest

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
    found = [
        _of_request(request, now, pid_alive) for request in store.runs.running(Lane.PIPELINE) if request.uid != but
    ]
    lease = store.lease.read()
    if lease is not None and lease.holder_kind == COMMAND:
        found.append(_of_command(lease, now, pid_alive, this_host))
    if not found:
        return None
    return min(found, key=lambda w: (not w.alive, w.since if w.since is not None else now))

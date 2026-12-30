"""The port the supervisor starts a worker through, and its process implementation.

A worker is one detached process running one request (``python -m
personalscraper.app.supervisor.worker``): it is started in a session of its own, so it outlives the
supervisor that started it (a PM2 restart never kills a run), and it learns WHICH request from its
environment only (:data:`RUN_UID_ENV`): its argv carries no option.

The launcher also reports the exit code of a worker it started itself, for as long as the
supervisor wants it (:meth:`WorkerLauncher.reap` forgets it once its request is no longer
running, so a save that failed can read the code again); a worker adopted from a previous
supervisor is not its child, and the supervisor judges it by its pid and its heartbeat instead.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Collection
from pathlib import Path
from typing import Final, Protocol

from personalscraper.app.supervisor.ids import RunUid

#: The environment variable a worker reads its request's uid from.
RUN_UID_ENV: Final = "PERSONALSCRAPER_RUN_UID"

#: The exit code of a worker that found an item held (a resolve's, a tunnel's, a deletion's folder) once
#: started: nothing ran, nothing was written, and the supervisor puts its request back in the queue,
#: waiting ``items_held``. A tunnel worker whose own lock is held exits it too.
HELD_EXIT: Final = 3

#: The exit code of a tunnel worker whose rescrape found its tunnel ended (the run it was queued
#: behind filed the medium): nothing ran, and the supervisor settles its request ``abandoned``, never
#: ``success``.
NOT_RUN_EXIT: Final = 4

#: The exit code of a tunnel worker that stopped at a rung boundary because ``pipeline.pause`` stands
#: (``pausePipeline``): its tunnel is left on its way, and the supervisor puts its request back in the
#: queue, waiting ``paused`` until ``resumePipeline`` lifts the sentinel.
PAUSED_EXIT: Final = 5

#: The exit code of a tunnel worker stopped by ``killPipeline``'s SIGTERM: it blocked its tunnel
#: ``step_error`` on the rung it was on (resumable by ``requeueJourney``), and the supervisor settles its
#: request ``killed``, never queued again on its own.
KILLED_EXIT: Final = 6

#: The exit code of a cross-seed worker that found the day's searches spent (another process took the
#: last one after its admission): nothing was searched, and the supervisor puts its request back in the
#: queue, waiting ``quota_spent``.
QUOTA_SPENT_EXIT: Final = 7

#: The exit code of a worker that could not read the settings, or was refused by them: nothing ran, and nothing says
#: so but this code. The supervisor starts a tunnel's again a bounded number of times, then blocks it on that cause.
SETTINGS_EXIT: Final = 8

#: The directory of the kill marks, under ``paths.data_dir``.
KILL_MARKS_DIR: Final = "kills"


def kill_mark(data_dir: Path, uid: str) -> Path:
    """The file that tells a worker its SIGTERM is ``killPipeline``'s, not the machine's.

    The lever writes it before it signals the worker; a tunnel worker that finds it standing blocks its
    tunnel « killed », and one that does not leaves it on its way to be run again (a reboot, PM2).

    Args:
        data_dir: The pipeline data directory.
        uid: The request killed.

    Returns:
        The mark's path (it need not exist).
    """
    return data_dir / KILL_MARKS_DIR / uid


def mark_killed(data_dir: Path, uid: str, *, by: str | None = None) -> Path:
    """Write *uid*'s kill mark, which names who asked it.

    Args:
        data_dir: The pipeline data directory.
        uid: The request killed.
        by: The name of the account that asked; the first to ask keeps the mark.

    Returns:
        The mark written.
    """
    mark = kill_mark(data_dir, uid)
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.touch()
    if by and not mark.stat().st_size:
        mark.write_text(by, encoding="utf-8")
    return mark


def killed_by(data_dir: Path, uid: str) -> str | None:
    """Who asked *uid*'s kill.

    Args:
        data_dir: The pipeline data directory.
        uid: The request killed.

    Returns:
        The account's name; ``None`` when no mark stands, or it names nobody.
    """
    try:
        return kill_mark(data_dir, uid).read_text(encoding="utf-8") or None
    except (OSError, UnicodeDecodeError):
        return None


#: The worker's module, run with ``python -m``.
WORKER_MODULE: Final = "personalscraper.app.supervisor.worker"


class WorkerLauncher(Protocol):
    """Starts the worker of one request and reports how its own workers ended."""

    def start(self, uid: RunUid) -> int:
        """Start the worker of request *uid*, detached.

        Args:
            uid: The request the worker runs.

        Returns:
            The worker's process id.

        Raises:
            Exception: If no worker could be started (an ``OSError`` from the system, mostly).
        """
        ...

    def exit_code(self, pid: int) -> int | None:
        """The exit code of a worker this launcher started, once it has exited; reading it forgets nothing.

        Args:
            pid: The worker's process id.

        Returns:
            Its exit code (negative: the signal that killed it); ``None`` while it runs, or when
            this launcher did not start it (or reaped it).
        """
        ...

    def reap(self, keep: Collection[int]) -> None:
        """Forget every exited worker but those in *keep*.

        Args:
            keep: The process ids of the workers whose requests still run (their codes are still wanted).
        """
        ...


class ProcessWorkerLauncher:
    """Starts each worker as a detached ``python -m`` child, in a session of its own."""

    def __init__(self) -> None:
        """Start with no child."""
        self._children: dict[int, subprocess.Popen[bytes]] = {}

    def start(self, uid: RunUid) -> int:
        """Start the worker of request *uid*, detached (new session, the uid in its environment only).

        Args:
            uid: The request the worker runs.

        Returns:
            The worker's process id.

        Raises:
            OSError: If the process could not be started.
        """
        child = subprocess.Popen(  # fixed argv: this interpreter and the worker module
            [sys.executable, "-m", WORKER_MODULE],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            env={**os.environ, RUN_UID_ENV: uid},
        )
        self._children[child.pid] = child
        return child.pid

    def exit_code(self, pid: int) -> int | None:
        """The exit code of a child started here, once it has exited; it stays known until reaped.

        Args:
            pid: The worker's process id.

        Returns:
            Its exit code; ``None`` while it runs, or when it is not a child of this launcher.
        """
        child = self._children.get(pid)
        return None if child is None else child.poll()

    def reap(self, keep: Collection[int]) -> None:
        """Forget every exited child but those in *keep*; a child still running stays tracked.

        A child whose pid was never recorded on its request (the supervisor died, or its save
        failed) is not in *keep*, and is forgotten only once it has exited.

        Args:
            keep: The process ids of the workers whose requests still run.
        """
        for pid in [pid for pid, child in self._children.items() if pid not in keep and child.poll() is not None]:
            del self._children[pid]

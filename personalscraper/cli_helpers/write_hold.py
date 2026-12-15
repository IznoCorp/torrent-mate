"""The hand commands' guard: nothing writes the staging or the library outside the lease.

``pipeline.lock`` kept two writers apart with a file. The authority that decides who may write is the
supervisor's lease in ``app.db``, so a command typed by hand answers to it as a worker does
(DESIGN § 2.5). :func:`write_hold` is that answer, entered only for a real write: a dry run and a
listing take nothing.

The four cases, in order:

1. **Run by a worker**: ``PERSONALSCRAPER_RUN_UID`` names a ``running`` request whose worker is this
   process's parent. The request is held while its command lives (:mod:`personalscraper.app.supervisor.hold`),
   so the command proceeds and takes nothing. Any other uid makes it an ordinary command, judged below.
2. **A supervisor's lease is live**: the command does not write here. The caller says what it does
   instead (*queued*: ask the queue and follow, then the guard ends the command with the request's exit
   code), or the command is refused with a sentence naming ``run`` and the interface.
3. **A lease held by another command**: busy, with the command's own exit code.
4. **No live lease**: the command claims the lease for its whole life (``holder_kind = 'command'``),
   renews it from a thread, and verifies after the claim that no request has a live worker and no item
   lock is live (the claim-first-then-verify of ``lock.py``). It releases on every way out. A supervisor
   started meanwhile finds the lease held, idles, and claims it at the command's end.

While ``pipeline.lock`` lasts (the transition: the worker still takes it until its own phase), a live file
is a writer like the rest, and case 4 refuses on it after its claim.
"""

from __future__ import annotations

import _thread
import os
import signal
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Final

import typer

from personalscraper import lock
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import COMMAND_HOLDER, LEASE_TTL_S, SUPERVISOR_HOLDER, Lane, RequestState
from personalscraper.cli_state import state
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.i18n import t
from personalscraper.logger import get_logger
from personalscraper.run_reaper import pid_alive

if TYPE_CHECKING:
    from rich.console import Console

    from personalscraper.conf.models.config import Config

log = get_logger("cli.write_hold")

#: Seconds between two renewals of the lease a command holds (a third of its time to live, as the supervisor's).
RENEW_INTERVAL_S: Final = 20.0

#: The environment variable a worker (or a spawning caller) names the request a command runs under in.
RUN_UID_ENV: Final = "PERSONALSCRAPER_RUN_UID"

#: How many times the decision is taken again when the lease changes hands between its read and its claim.
_CLAIM_ATTEMPTS: Final = 2


def _busy(console: Console, exit_busy: int) -> typer.Exit:
    """Say that another writer holds the library, and name the exit that ends the command.

    Args:
        console: Where the sentence is printed.
        exit_busy: The command's own busy code (1 for the steps and ``run``, 3 for ``library-*``, which the
            maintenance runner reads as « try again »).

    Returns:
        The exception to raise.
    """
    console.print("[red]" + t("cli_core.pipeline.another_instance") + "[/red]")
    return typer.Exit(exit_busy)


def _run_under_worker(store: AppStore, lock_file: Path) -> bool:
    """Case 1: whether a worker runs this command under a request of its own.

    A uid that names no request, or one this process's parent does not run (settled, queued, or run by
    another worker: a spawner may promise a uid the supervisor answers to), makes the command an ordinary
    one, which the lease then judges.

    While ``pipeline.lock`` lasts (the transition), a worker that holds it for the command names itself in
    :data:`~personalscraper.lock.PARENT_LOCK_ENV`, and the file names it: that is the same answer, read from the
    file the worker still takes, for a request the command's own ``app.db`` does not hold.

    Args:
        store: The environment's ``app.db``.
        lock_file: ``pipeline.lock``.

    Returns:
        ``True`` when ``PERSONALSCRAPER_RUN_UID`` names a ``running`` request of this process's parent, or
        the parent holds *lock_file* for this command.
    """
    uid = os.environ.get(RUN_UID_ENV)
    if uid:
        request = store.runs.get(RunUid(uid))
        if request is not None and request.state is RequestState.RUNNING and request.worker_pid == os.getppid():
            return True
    return lock.held_by_parent(lock_file)


def _verify_free(store: AppStore, data_dir: Path, now: float, host: str) -> bool:
    """After the claim: whether nothing else writes (the verify half of claim-then-verify).

    The command's own lease is not read: only the requests of the pipeline and tunnel lanes with a live
    worker or child, a live ``pipeline.lock`` (the transition), and the item locks. An item lock that
    cannot be read counts as held, never free.

    Args:
        store: The environment's ``app.db``.
        data_dir: The configured data directory.
        now: The epoch to judge at.
        host: This machine.

    Returns:
        ``True`` when nothing writes.
    """
    found = hold.writer_of(
        [*store.runs.running(Lane.PIPELINE), *store.runs.running(Lane.TUNNEL)],
        None,
        now,
        pid_alive=pid_alive,
        this_host=host,
        lock_file=data_dir / "pipeline.lock",
    )
    if hold.excludes(found):
        log.warning("write_hold.backoff_writer", kind=found.kind if found else None)
        return False
    if lock.any_scrape_resolve_active(lock.scrape_locks_dir_for(data_dir)):
        log.warning("write_hold.backoff_scrape_active")
        return False
    if lock.any_tunnel_active(lock.tunnel_locks_dir_for(data_dir)):
        log.warning("write_hold.backoff_tunnel_active")
        return False
    if lock.any_library_folder_held(data_dir):
        log.warning("write_hold.backoff_library_folder_held")
        return False
    return True


@contextmanager
def _renewing(store: AppStore, pid: int, host: str) -> Iterator[None]:
    """Renew the lease this process holds from a thread, until the block ends.

    A lease that is no longer ours (it lapsed, another took it) is not renewed back: the command is told
    to stop, as a supervisor that lost its lease stops, since a second writer may already be running.
    A failed read of the store is only logged: the next beat tries again within the lease's time to live.

    Args:
        store: The environment's ``app.db``.
        pid: This process's id, the lease's holder.
        host: This machine.

    Yields:
        ``None`` while the renewal runs.
    """
    stop = threading.Event()

    def _beat() -> None:
        """Renew every :data:`RENEW_INTERVAL_S` until stopped; interrupt the command if the lease is gone."""
        while not stop.wait(RENEW_INTERVAL_S):
            try:
                kept = store.lease.renew(pid, host, time.time(), LEASE_TTL_S)
            except Exception:  # the next beat retries; the lease lives three beats
                log.warning("write_hold.renew_failed", exc_info=True)
                continue
            if not kept:
                log.error("write_hold.lease_lost", pid=pid)
                _thread.interrupt_main()
                return

    beat = threading.Thread(target=_beat, name="write-hold-renew", daemon=True)
    beat.start()
    try:
        yield
    finally:
        stop.set()
        beat.join(timeout=5)


def _release(store: AppStore, pid: int, host: str) -> None:
    """Give the lease back; a lease already lost is nothing to give.

    Args:
        store: The environment's ``app.db``.
        pid: This process.
        host: This host.
    """
    store.lease.release(pid, host)


@contextmanager
def _released_on_term(release: Callable[[], None]) -> Iterator[None]:
    """Release the lease on SIGTERM, then die of the signal as an unhandled one would.

    SIGINT already unwinds as a ``KeyboardInterrupt``. Only the main thread can install a handler: in
    another (a test's), nothing is installed and the ``finally`` of the caller releases.

    Args:
        release: Gives the lease back; safe to call twice.

    Yields:
        ``None`` with the handler installed.
    """

    def _on_sigterm(signum: int, _frame: FrameType | None) -> None:
        """Give the lease back, then re-raise the signal with its default action.

        Args:
            signum: The signal.
            _frame: The frame it interrupted.
        """
        try:
            release()
        finally:
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)

    try:
        previous = signal.signal(signal.SIGTERM, _on_sigterm)
    except ValueError:  # not the main thread
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _claim(
    store: AppStore,
    config: Config,
    command: str,
    *,
    exit_busy: int,
    console: Console,
    queued: Callable[[], int] | None,
) -> None:
    """Cases 2, 3 and 4 up to the claim: decide on the lease as stored, then take it.

    The lease may change hands between its read and its claim (a supervisor starting, another command):
    the claim is the one transaction that tells, and a lost one decides again once.

    Args:
        store: The environment's ``app.db``.
        config: The loaded configuration.
        command: The command's name, recorded on the lease.
        exit_busy: The exit code of a command that finds another writer.
        console: Where the sentences are printed.
        queued: What the command does instead of writing under a supervisor's lease; ``None`` refuses it.

    Raises:
        typer.Exit: The command ends here, as :func:`write_hold` says; none when the lease is claimed.
    """
    from personalscraper.commands import run_follow  # noqa: PLC0415 — the commands load only for a command

    host = socket.gethostname()
    pid = os.getpid()
    for attempt in range(_CLAIM_ATTEMPTS):
        try:
            stored = run_follow.read_lease(config)
        except run_follow.SupervisorStateUnreadable:
            console.print("[red]" + t("cli_core.run.supervisor_state_unreadable") + "[/red]")
            raise typer.Exit(1) from None
        if stored is not None and not stored.claimable(time.time(), pid_alive, host):
            if stored.holder_kind != SUPERVISOR_HOLDER:
                raise _busy(console, exit_busy)
            if queued is None:
                console.print("[red]" + t("cli_core.write_hold.refused", command=command) + "[/red]")
                raise typer.Exit(1)
            raise typer.Exit(queued())
        taken = store.lease.claim(
            pid, host, time.time(), LEASE_TTL_S, pid_alive, holder_kind=COMMAND_HOLDER, holder_command=command
        )
        if taken is not None:
            return
        log.info("write_hold.claim_lost", command=command, attempt=attempt)
    raise _busy(console, exit_busy)


@contextmanager
def write_hold(
    config: Config,
    command: str,
    *,
    exit_busy: int = 1,
    console: Console | None = None,
    queued: Callable[[], int] | None = None,
) -> Iterator[None]:
    """Hold the right to write the staging and the library for the ``with`` block, or end the command.

    Args:
        config: The loaded configuration (``paths.data_dir`` names ``app.db``).
        command: The command's name, recorded on the lease it claims and in the refusal sentence.
        exit_busy: The exit code of a command that finds another writer.
        console: Where the sentences are printed; the process's console when ``None``.
        queued: What the command does instead of writing while a supervisor's lease is live (case 2): ask
            the queue, follow the request and return the exit code. ``None`` for a command that is refused.

    Yields:
        ``None`` once the command may write.

    Raises:
        typer.Exit: *exit_busy* when another writer holds the library; ``1`` when a supervisor's lease is
            live and the command is refused, or its state cannot be read; the code *queued* returned
            (``0`` included) when the command was asked of the queue instead.
    """
    out = console if console is not None else state["console"]
    data_dir = Path(config.paths.data_dir)
    host = socket.gethostname()
    pid = os.getpid()
    store = AppStore(store_path(data_dir, StoreName.APP))
    claimed = False
    try:
        if _run_under_worker(store, data_dir / "pipeline.lock"):
            # The worker may still hold ``pipeline.lock`` for this command (until the worker stops taking it):
            # the file it names is this command's own, so the command's inner claims leave it as they are.
            with lock.held_for_parent(data_dir / "pipeline.lock"):
                yield
            return
        _claim(store, config, command, exit_busy=exit_busy, console=out, queued=queued)
        claimed = True
        if not _verify_free(store, data_dir, time.time(), host):
            raise _busy(out, exit_busy)
        with _released_on_term(partial(_release, store, pid, host)), _renewing(store, pid, host):
            yield
    finally:
        if claimed:
            _release(store, pid, host)
        store.close()

"""Wait out the minute boundary when PM2 starts a cron app early.

PM2 6 schedules ``cron_restart`` with croner, whose timer fires up to ~10 s BEFORE the
scheduled minute (1 s in 98 % of the 2 692 early starts in ``~/.pm2/pm2.log``, up to 7 s on a
weekly job). PM2 then restarts the app and re-registers the job; the next occurrence of the
schedule being the very same minute, the job fires a SECOND time on the minute, which stops the
app the first fire just started (SIGINT, then SIGKILL once PM2's 1.6 s ``kill_timeout`` lapses)
and starts it again. When the first instance had already opened its ``pipeline_run`` row, that
row stayed ``running`` (SIGKILLed, nothing finalizes) or closed ``error: KeyboardInterrupt``.

PM2 hands its whole app description to the child as environment variables, ``cron_restart``
included (verified on the live ``personalscraper-watch`` process: ``kill_timeout``,
``autorestart``, ``pm_id`` are all there). A process that finds itself started by PM2 for a cron,
in the last seconds before a minute, therefore sleeps until just past that minute BEFORE it opens
any row: the second fire stops it while it sleeps, leaving nothing behind, and its replacement,
started on the minute, runs at once. Were no second fire to come, the sleeper runs a second late,
which no cron here notices.

Two ways still let a cron instant run twice, both measured in ``pipeline_run`` after that
alignment shipped (12 → 21 December: 4 minutes in 250 cron rows):

* the start-up (interpreter, ~0.7 s of imports, config) of an early instance can carry it past the
  minute before the hook reads the clock; it then sees « not early », opens its row at ``:00.5``
  and the second fire stops it mid-run (``killed`` row, ``follow-detect`` 2026-12-19) or it
  finishes before the stop lands (a duplicate ``search`` row). The wait is therefore measured
  from the moment the process started (:data:`personalscraper.PROCESS_START_EPOCH`), not from
  the moment the hook runs.
* PM2 may fire the second time while the first instance is still ``launching``: it then starts a
  second process WITHOUT stopping the first (two ``starting`` lines and no ``Stopping app`` in
  ``~/.pm2/pm2.log``, 2026-12-18 and 2026-12-19 ``seed-sweep``), and both run to the end. An
  instance of a PM2 cron app therefore holds a per-app ``flock`` for its life: a second live one
  waits for it for a few seconds (the first one is being stopped: the kernel frees the lock when
  it dies, SIGKILL included), then, the lock still held, leaves without working. The holder
  stamps its cron minute in the lock file once its alignment is over; an instance that takes the
  lock and finds its own minute stamped leaves too, so a holder whose work ends within the wait
  (``seed-sweep`` takes 0.3 s) does not hand the instant to the second one. A sleeper the second
  fire stops never stamps: its replacement runs. A holder SIGKILLed after stamping, mid-work,
  costs its instant (the next one retries).
"""

from __future__ import annotations

import fcntl
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import typer

import personalscraper
from personalscraper.logger import get_logger

log = get_logger("cron_align")

#: The env var PM2 sets on a child started for a cron app (its ``cron_restart`` setting).
PM2_CRON_ENV = "cron_restart"

#: How far before a minute an instance counts as started early by the cron timer. Measured: the
#: early starts of the logs are 1 s (98 %), up to 7 s on weekly jobs, 10 s at the worst.
ALIGN_WINDOW_S = 10.0

#: Seconds slept past the minute, so the second fire (which lands within milliseconds of it) finds
#: the sleeper asleep and stops it before it works.
ALIGN_GRACE_S = 1.5

#: The env var PM2 sets on a child to its app's name; it keys the single-instance lock.
PM2_NAME_ENV = "name"

#: How long a second live instance of the same cron app waits for the first to go. PM2 stops an
#: instance with SIGINT then SIGKILL after its 1.6 s ``kill_timeout``: past that, the holder is a
#: live duplicate, not a process being stopped.
SLOT_WAIT_S = 5.0

#: Poll interval while waiting for the slot.
_SLOT_POLL_S = 0.1

_SECONDS_PER_MINUTE = 60.0

#: The slot's open file, kept for the process's life: the lock goes with it (and with the process).
_held_slot: int | None = None


def seconds_to_cron_minute(now: float, window: float = ALIGN_WINDOW_S) -> float:
    """Seconds an instance started at ``now`` must wait to clear the minute boundary.

    Args:
        now: The start's epoch time.
        window: How many seconds before a minute count as an early start.

    Returns:
        ``0.0`` outside the last ``window`` seconds of a minute; otherwise the time left to the
        boundary plus :data:`ALIGN_GRACE_S`.
    """
    left = _SECONDS_PER_MINUTE - (now % _SECONDS_PER_MINUTE)
    if left > window:
        return 0.0
    return left + ALIGN_GRACE_S


def cron_instant(started: float, window: float = ALIGN_WINDOW_S) -> int:
    """The cron minute (epoch // 60) an instance started at ``started`` belongs to.

    Args:
        started: The instance's start epoch.
        window: How many seconds before a minute count as an early start.

    Returns:
        The minute the cron means: an early start (last ``window`` seconds of a minute) and the
        on-time start of the second fire both map to the same value.
    """
    return int((started + window) // _SECONDS_PER_MINUTE)


def stamp_cron_slot(minute: int) -> None:
    """Record in the held lock file that this process works the cron instant ``minute``.

    Called once the alignment sleep is over, so a sleeper the second fire kills never stamps and its
    replacement still runs. The stamp stays in the file after the process exits.

    Args:
        minute: The cron instant, from :func:`cron_instant`.
    """
    if _held_slot is None:
        return
    os.ftruncate(_held_slot, 0)
    os.pwrite(_held_slot, str(minute).encode(), 0)


def hold_cron_slot(
    name: str,
    minute: int,
    *,
    lock_dir: Path | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    wait: float = SLOT_WAIT_S,
) -> bool:
    """Take the single-instance lock of a PM2 cron app, waiting a few seconds for a holder to go.

    A lock taken after a holder that already worked this ``minute`` (its stamp is in the file) is
    given back: the instant has run, however short the holder's work was.

    Args:
        name: The PM2 app's name.
        minute: The cron instant of this instance, from :func:`cron_instant`.
        lock_dir: Directory of the lock files (default: the system temp dir).
        clock: Epoch clock, injectable for tests.
        sleep: Sleep function, injectable for tests.
        wait: Seconds to wait for a holder.

    Returns:
        ``True`` once this process holds the lock (until it exits); ``False`` when another live
        process still holds it after ``wait`` seconds, or when one that held it has worked
        ``minute`` already.
    """
    global _held_slot
    directory = lock_dir if lock_dir is not None else Path(tempfile.gettempdir())
    path = directory / f"personalscraper-cron-{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    deadline = clock() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if clock() >= deadline:
                os.close(fd)
                return False
            sleep(_SLOT_POLL_S)
            continue
        if os.pread(fd, 32, 0) == str(minute).encode():
            os.close(fd)
            return False
        _held_slot = fd
        return True


def align_to_cron_minute(
    *,
    environ: Mapping[str, str] | None = None,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    started_at: float | None = None,
    lock_dir: Path | None = None,
) -> float:
    """Make one cron instant run one process: take the app's slot, wait out an early start.

    Args:
        environ: The environment to read (default ``os.environ``).
        clock: Epoch clock, injectable for tests (default ``time.time``).
        sleep: Sleep function, injectable for tests.
        started_at: Epoch the process started at. Default: the package's import time
            (:data:`personalscraper.PROCESS_START_EPOCH`) with the real clock, the injected
            clock's reading under a test clock.
        lock_dir: Directory of the slot's lock file (default: the system temp dir).

    Returns:
        The seconds slept (``0.0`` when this is no PM2 cron or the start is not early).

    Raises:
        typer.Exit: With code 0 when the second fire stops the sleeper (SIGINT), or when another
            live instance of the same app holds the slot: a normal end, nothing was opened yet.
    """
    env = os.environ if environ is None else environ
    if env.get(PM2_CRON_ENV, "") in ("", "0"):
        return 0.0
    now = time.time if clock is None else clock
    started = personalscraper.PROCESS_START_EPOCH if clock is None and started_at is None else started_at
    if started is None:
        started = now()
    name = env.get(PM2_NAME_ENV, "")
    minute = cron_instant(started)
    if name and not hold_cron_slot(name, minute, lock_dir=lock_dir, clock=now, sleep=sleep):
        log.warning("cron_align.duplicate", app=name)
        raise typer.Exit(0)
    wait = started + seconds_to_cron_minute(started) - now()
    if wait > 0.0:
        log.info("cron_align.waiting", seconds=round(wait, 2))
        try:
            sleep(wait)
        except KeyboardInterrupt:
            log.info("cron_align.superseded")
            raise typer.Exit(0) from None
    else:
        wait = 0.0
    if name:
        stamp_cron_slot(minute)
    return wait

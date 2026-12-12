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
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping

import typer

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

_SECONDS_PER_MINUTE = 60.0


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


def align_to_cron_minute(
    *,
    environ: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> float:
    """Sleep past the minute boundary when PM2 started this cron app early.

    Args:
        environ: The environment to read (default ``os.environ``).
        clock: Epoch clock, injectable for tests.
        sleep: Sleep function, injectable for tests.

    Returns:
        The seconds slept (``0.0`` when this is no PM2 cron or the start is not early).

    Raises:
        typer.Exit: With code 0 when the second fire stops the sleeper (SIGINT): a normal end,
            nothing was opened yet.
    """
    env = os.environ if environ is None else environ
    if env.get(PM2_CRON_ENV, "") in ("", "0"):
        return 0.0
    wait = seconds_to_cron_minute(clock())
    if wait <= 0.0:
        return 0.0
    log.info("cron_align.waiting", seconds=round(wait, 2))
    try:
        sleep(wait)
    except KeyboardInterrupt:
        log.info("cron_align.superseded")
        raise typer.Exit(0) from None
    return wait

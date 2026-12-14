"""Close the ``running`` rows of ``pipeline_run`` whose process is gone.

A process SIGKILLed (PM2's second cron fire, a reboot, the OOM killer) finalizes nothing: its
row reads ``running`` for ever — 8 such ``library-index`` rows sat in prod's journal, one every
Sunday 04:29:5x. torrent-mate#1204 gave v1 the rule, hosted by the supervisor's lease sweep: a
``running`` row whose pid is gone, that no request holds, is closed ``killed`` at its last sign of
life. Prod runs no supervisor (a ``watch`` daemon and PM2 crons), so the same rule is hosted by
the hourly ``health-check`` cron, through :func:`reap_stale_runs`.

What differs from v1:

- no request store to consult (prod has none): a row naming a LIVE pid is simply left alone;
- the closed row says why (``error`` = :data:`REAPED_ERROR`), where v1 leaves it empty;
- the sweep runs hourly, not every minute, so an orphan reads ``running`` for up to an hour;
- a recycled pid keeps its orphan ``running`` until that pid is free again (macOS recycles from
  99999; the next sweep closes it). v1 has the same blind spot.

Prod's own readers already treat a dead-pid ``running`` row as stale and ignore it
(``web/maintenance/service.py`` ``_guard_duplicate``): this only makes the table tell the truth.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from personalscraper.core.run_history_port import RunHistoryUnavailable
from personalscraper.logger import get_logger
from personalscraper.pipeline_history import PipelineRunWriter

log = get_logger("run_reaper")

#: The ``error`` text of a row closed by the sweep.
REAPED_ERROR = "process gone before it finalized its row: closed by the stale-run reaper"


@dataclass(frozen=True)
class ReapedRun:
    """One row the sweep closed.

    Attributes:
        run_uid: The row's run identifier.
        pid: The process that wrote it, now gone.
    """

    run_uid: str
    pid: int


def pid_alive(pid: int) -> bool:
    """Whether a process with this pid exists.

    Args:
        pid: The process id.

    Returns:
        ``False`` only when the kernel says there is no such process; a process of another user
        (``PermissionError``) is alive.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def reap_stale_runs(db_path: Path, *, pid_alive: Callable[[int], bool] = pid_alive) -> list[ReapedRun]:
    """Close every ``running`` row whose process is gone, ``killed`` at its last sign of life.

    Fail-soft: a store that does not exist, is locked or lacks the table costs this sweep alone.
    A row naming no pid, or a live one, is left to its owner.

    Args:
        db_path: ``app.db``, holding ``pipeline_run``.
        pid_alive: Liveness probe, injectable for tests.

    Returns:
        The rows this call closed, oldest first.
    """
    writer = PipelineRunWriter(db_path)
    try:
        open_rows = writer.running_runs()
    except (sqlite3.Error, RunHistoryUnavailable):
        log.warning("run_reaper.unreadable", db_path=str(db_path), exc_info=True)
        return []
    reaped: list[ReapedRun] = []
    for run_uid, pid in open_rows:
        if pid is None or pid_alive(pid):
            continue
        if writer.close_abandoned(run_uid, "killed", at_last_sign=True, error=REAPED_ERROR):
            reaped.append(ReapedRun(run_uid=run_uid, pid=pid))
            log.info("run_reaper.closed", run_uid=run_uid, pid=pid)
    return reaped

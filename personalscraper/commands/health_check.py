"""``personalscraper health-check`` — proactive local health monitor.

Designed to run under PM2 on a cron cadence. It checks the things the pipeline's
own event and healthcheck alerting does NOT cover — daemon liveness and recent
log anomalies — and sends a single push to the ``system.view`` accounts when
something is wrong. The checks and the push are
:mod:`personalscraper.app.jobs.health_check`'s.

Checks (all fail-soft — a check that itself errors is reported, never crashes):

1. **Daemon liveness** — the environment's supervisor, its PM2 app, must be ``online``
   with a real OS pid (a pyenv-shim / crash-loop leaves it ``online`` with
   ``pid=None`` — the exact failure fixed in #216).
2. **Recent log errors** — ``logs/personalscraper.json`` scanned for ``level ==
   "error"`` within the lookback window.
3. **Stuck pipeline** — a writer of the staging and the library held for longer than a run should take
   (a run whose process lives on without finishing).
4. **Full disk** — a disk under its free-space threshold is signalled as
   ``DiskFullWarning`` on the process's bus until its push was asked, once per
   crossing; it is not an anomaly of this report.

It also keeps the run journal true: a ``pipeline_run`` row still ``running`` whose process is
gone (SIGKILLed, so it finalized nothing) is closed ``killed`` — see
:mod:`personalscraper.run_reaper`. That is housekeeping, never an anomaly: it does not alert and
does not change the exit code.

Exit code is 0 when healthy, 1 when any anomaly was found (so healthchecks.io /
PM2 can surface it too). The push is best-effort and never affects the exit code.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import typer

from personalscraper import cli_helpers
from personalscraper.app.jobs import health_check as health_check_job
from personalscraper.cli_app import command_with_telemetry
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import t
from personalscraper.logger import LOGS_DIR, get_logger

if TYPE_CHECKING:
    from personalscraper.cli_state import AppCtx

log = get_logger("health_check")

_check_daemons = health_check_job.check_daemons


def _check_recent_errors(lookback_minutes: int) -> list[str]:
    """Scan this checkout's JSON log for recent ``error``-level lines.

    Args:
        lookback_minutes: How far back to consider a log line recent.

    Returns:
        Up to 5 anomaly strings summarising recent errors (empty when none).
    """
    return health_check_job.check_recent_errors(lookback_minutes, LOGS_DIR)


def _check_stuck_lock(state: AppCtx, max_run_minutes: int) -> list[str]:
    """Report a writer that has held the staging and the library longer than a run should take.

    Args:
        state: CLI state carrying the loaded config.
        max_run_minutes: Age beyond which a held lock is considered stuck.

    Returns:
        A one-element anomaly list when the lock looks stuck, else empty.
    """
    assert state.config is not None
    return health_check_job.check_stuck_lock(state.config, max_run_minutes)


def _check_unmounted_disks(state: AppCtx) -> list[str]:
    """Report the library disks whose volume is not mounted.

    Args:
        state: CLI state carrying the loaded config.

    Returns:
        A one-element anomaly list naming the disks not mounted, else empty.
    """
    assert state.config is not None
    return health_check_job.check_unmounted_disks(state.config)


def _check_media_owed(state: AppCtx) -> list[str]:
    """Report what the filed media miss and has been failing to come for more than a day.

    Args:
        state: CLI state carrying the loaded config.

    Returns:
        A one-element anomaly list, else empty.
    """
    assert state.config is not None
    return health_check_job.check_media_owed(state.config)


def _reap_stale_runs(state: AppCtx) -> int:
    """Close the ``running`` journal rows whose process is gone (never an anomaly).

    Args:
        state: CLI state carrying the loaded config.

    Returns:
        The number of rows closed (``0`` on any failure: the sweep is housekeeping, fail-soft).
    """
    from personalscraper.app.composition import build_engine_ports  # noqa: PLC0415
    from personalscraper.run_reaper import reap_stale_runs  # noqa: PLC0415

    config = state.config
    db_path = getattr(config, "app_db_path", None)
    if config is None or not isinstance(db_path, Path):
        return 0
    try:
        reaped = reap_stale_runs(build_engine_ports(config).run_history)
    except Exception as exc:  # noqa: BLE001 - housekeeping must never crash the health check
        log.warning("health_check_reap_failed", error=str(exc), exc_info=True)
        return 0
    if reaped:
        log.info("health_check_reaped_runs", count=len(reaped), runs=[r.run_uid for r in reaped])
    return len(reaped)


def _say(anomalies: list[str]) -> None:
    """Print the run's verdict.

    Args:
        anomalies: The run's anomaly lines, empty when healthy.
    """
    if not anomalies:
        typer.echo(t("cli_core.health_check.ok"))
        return
    typer.echo(t("cli_core.health_check.anomalies", anomalies="\n".join(anomalies)))


@command_with_telemetry("health-check", help=t("cli_core.health_check.help"))
def health_check(
    ctx: typer.Context,
    lookback_minutes: int = typer.Option(
        health_check_job.DEFAULT_LOOKBACK_MINUTES, "--lookback-minutes", help=t("cli_core.health_check.lookback_help")
    ),
    max_run_minutes: int = typer.Option(
        health_check_job.DEFAULT_MAX_RUN_MINUTES, "--max-run-minutes", help=t("cli_core.health_check.max_run_help")
    ),
    no_alert: bool = typer.Option(False, "--no-alert", help=t("cli_core.health_check.no_alert_help")),
) -> None:
    """Check daemon liveness + recent log errors + stuck lock; alert on anomalies.

    Also closes the journal rows of runs whose process is gone (housekeeping, no alert).

    Exits 0 when healthy, 1 when any anomaly is found (a push sent unless
    ``--no-alert``). Intended to run under the service manager on an hourly cron.

    Args:
        ctx: Typer context carrying the loaded config on ``ctx.obj``.
        lookback_minutes: Recent-error scan window.
        max_run_minutes: Held-lock age beyond which the pipeline is stuck.
        no_alert: Suppress the push (still logs + exits non-zero).
    """
    state: AppCtx = ctx.obj

    reaped = _reap_stale_runs(state)
    if reaped:
        typer.echo(t("cli_core.health_check.reaped", count=reaped))

    def detect() -> list[str]:
        return [
            *_check_daemons(),
            *_check_recent_errors(lookback_minutes),
            *_check_stuck_lock(state, max_run_minutes),
            *_check_unmounted_disks(state),
            *_check_media_owed(state),
            *health_check_job.check_own_backup(),
        ]

    result = health_check_job.run(
        state.config,
        None if no_alert else cli_helpers.get_settings(),
        event_bus=EventBus(),
        row=None,
        no_alert=no_alert,
        detect=detect,
        on_report=_say,
    )
    if result.code:
        raise typer.Exit(result.code)

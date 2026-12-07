"""``personalscraper health-check`` — proactive local health monitor.

Designed to run under PM2 on a cron cadence. It checks the things the pipeline's
own Telegram/healthcheck alerting does NOT cover — daemon liveness and recent
log anomalies — and sends a single Telegram alert, and a single push to the
``system.view`` accounts, when something is wrong.

Checks (all fail-soft — a check that itself errors is reported, never crashes):

1. **Daemon liveness** — the ``personalscraper-watch`` PM2 app must be ``online``
   with a real OS pid (a pyenv-shim / crash-loop leaves it ``online`` with
   ``pid=None`` — the exact failure fixed in #216).
2. **Recent log errors** — ``logs/personalscraper.json`` scanned for ``level ==
   "error"`` within the lookback window, minus known-benign events.
3. **Stuck pipeline** — ``pipeline.lock`` held for longer than a run should take
   (a crashed run that never released the lock).
4. **Full disk** — a disk under its free-space threshold is signalled as
   ``DiskFullWarning`` on the process's bus until its push was asked, once per
   crossing; it is not an anomaly of this report.

Exit code is 0 when healthy, 1 when any anomaly was found (so healthchecks.io /
PM2 can surface it too). The alert and the push are best-effort and never affect
the exit code.

The push says one thing a run: the services that do not answer, named together, else
what was found in the log (``contract/openapi.json`` ``PushCode``). A finding that
persists is pushed once, again when it changes, and after a healthy pass.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

import typer

from personalscraper import cli_helpers
from personalscraper.app.notifications.push_memory import push_memory_of
from personalscraper.app.notifications.wiring import attach_push_relay, push_health_finding, rearm_health_finding
from personalscraper.cli_app import command_with_telemetry
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.disk_full import signal_full_disks
from personalscraper.i18n import t
from personalscraper.logger import LOGS_DIR, get_logger

if TYPE_CHECKING:
    from personalscraper.cli_state import AppCtx
    from personalscraper.conf.models.config import Config

log = get_logger("health_check")

# The long-running daemon that MUST have a live process. Cron apps (follow-detect,
# grab, index-enrich, backfill-ids) legitimately sit ``pid=None`` between fires.
_REQUIRED_DAEMONS = ("personalscraper-watch",)

# Events that are noise, not failures, and must not trigger an alert.
_BENIGN_EVENTS = frozenset(
    {
        "indexer.spotlight.flag_ignored_macfuse",  # macFUSE ghost inodes — operator directive: ignore
    }
)


#: The push codes of what a run found: a service that does not answer, or something in the log.
_SERVICE_DOWN: Final = "system.service_down"
_LOG_ERRORS: Final = "system.service_down.log_errors"
_LOG_UNREADABLE: Final = "system.service_down.log_unreadable"


class _Anomaly(str):
    """An anomaly line carrying what its push says; a plain ``str`` everywhere else.

    Attributes:
        code: The push code.
        params: Its parameters.
    """

    code: str
    params: dict[str, str | float]

    def __new__(cls, line: str, code: str, **params: str | float) -> _Anomaly:
        """Build the line with its push.

        Args:
            line: The anomaly, as logged, printed and sent to Telegram.
            code: The push code.
            **params: The code's parameters.

        Returns:
            The line.
        """
        anomaly = super().__new__(cls, line)
        anomaly.code = code
        anomaly.params = params
        return anomaly


def _check_daemons() -> list[str]:
    """Return anomaly strings for any required daemon that is not truly running.

    Returns:
        One string per unhealthy required daemon (empty when all are live).
    """
    anomalies: list[str] = []
    try:
        raw = subprocess.run(
            ["pm2", "jlist"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        apps = {a.get("name"): a for a in json.loads(raw.stdout or "[]")}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        line = f"pm2 jlist failed ({type(exc).__name__}: {exc}) — cannot verify daemons"
        return [_Anomaly(line, _SERVICE_DOWN, service="PM2")]

    for name in _REQUIRED_DAEMONS:
        app_entry = apps.get(name)
        if app_entry is None:
            anomalies.append(_Anomaly(f"{name}: not registered in PM2", _SERVICE_DOWN, service=name))
            continue
        status = app_entry.get("pm2_env", {}).get("status")
        pid = app_entry.get("pid")
        if status != "online" or not pid:
            line = f"{name}: status={status!r} pid={pid!r} (expected online with a live pid)"
            anomalies.append(_Anomaly(line, _SERVICE_DOWN, service=name))
    return anomalies


def _check_recent_errors(lookback_minutes: int) -> list[str]:
    """Scan the JSON log for ``error``-level lines within the lookback window.

    Args:
        lookback_minutes: How far back to consider a log line recent.

    Returns:
        Up to 5 anomaly strings summarising recent errors (empty when none).
    """
    log_path = LOGS_DIR / "personalscraper.json"
    if not log_path.exists():
        return []
    cutoff = datetime.now() - timedelta(minutes=lookback_minutes)
    hits: list[str] = []
    try:
        # Tail-ish: only the last slice matters; read all but keep it bounded.
        lines = log_path.read_text(errors="replace").splitlines()[-4000:]
    except OSError as exc:
        return [_Anomaly(f"cannot read {log_path.name} ({exc})", _LOG_UNREADABLE)]

    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("level") != "error":
            continue
        event = d.get("event", "")
        if event in _BENIGN_EVENTS:
            continue
        ts_raw = d.get("timestamp", "")
        try:
            ts = datetime.fromisoformat(ts_raw.replace("Z", ""))
        except ValueError:
            ts = None
        if ts is not None and ts < cutoff:
            continue
        hits.append(f"{ts_raw[-19:]} {event}")
    if not hits:
        return []
    heading = f"{len(hits)} error log line(s) in the last {lookback_minutes}min:"
    summary: list[str] = [_Anomaly(heading, _LOG_ERRORS, count=len(hits))]
    summary.extend(f"  • {h}" for h in hits[-5:])
    return summary


def _check_stuck_lock(state: AppCtx, max_run_minutes: int) -> list[str]:
    """Report a pipeline.lock that has been held longer than a run should take.

    Args:
        state: CLI state carrying the loaded config.
        max_run_minutes: Age beyond which a held lock is considered stuck.

    Returns:
        A one-element anomaly list when the lock looks stuck, else empty.
    """
    from personalscraper.lock import is_lock_held  # noqa: PLC0415

    config = state.config
    assert config is not None
    lock_path = Path(config.paths.data_dir) / "pipeline.lock"
    if not lock_path.exists() or not is_lock_held(lock_path):
        return []
    try:
        age_min = (datetime.now().timestamp() - lock_path.stat().st_mtime) / 60
    except OSError:
        return []
    if age_min > max_run_minutes:
        line = f"pipeline.lock held for {age_min:.0f}min (> {max_run_minutes}min) — a run may be stuck"
        return [_Anomaly(line, _SERVICE_DOWN, service="pipeline")]
    return []


def _send_alert(config_obj: object, anomalies: list[str]) -> None:
    """Best-effort Telegram alert; failures are logged and swallowed.

    Args:
        config_obj: Unused placeholder kept for call-site symmetry.
        anomalies: The anomaly lines to include in the alert body.
    """
    from personalscraper.api.notify.telegram import TelegramNotifier  # noqa: PLC0415
    from personalscraper.api.transport._http import HttpTransport  # noqa: PLC0415

    settings = cli_helpers.get_settings()
    if not TelegramNotifier.is_configured(settings):
        log.warning("health_check_telegram_unconfigured")
        return
    body = "⚠️ <b>personalscraper health-check</b>\n" + "\n".join(anomalies)
    try:
        transport = HttpTransport(TelegramNotifier.policy(settings.telegram_bot_token), event_bus=EventBus())
        TelegramNotifier(transport, settings.telegram_chat_id).send(body)
    except Exception as exc:  # alerting must never crash the check
        log.warning("health_check_alert_failed", error=str(exc), exc_info=True)


def _push(config: Config, anomalies: list[str]) -> None:
    """Push what the run found, once: the services that do not answer, else the log's finding.

    Args:
        config: The loaded configuration.
        anomalies: The run's anomaly lines.
    """
    found = [line for line in anomalies if isinstance(line, _Anomaly)]
    if not found:
        return
    settings = cli_helpers.get_settings()
    down = [str(line.params["service"]) for line in found if line.code == _SERVICE_DOWN]
    if down:
        push_health_finding(config, settings, _SERVICE_DOWN, {"service": ", ".join(down)})
    else:
        push_health_finding(config, settings, found[0].code, found[0].params)


@command_with_telemetry("health-check", help=t("cli_core.health_check.help"))
def health_check(
    ctx: typer.Context,
    lookback_minutes: int = typer.Option(90, "--lookback-minutes", help=t("cli_core.health_check.lookback_help")),
    max_run_minutes: int = typer.Option(60, "--max-run-minutes", help=t("cli_core.health_check.max_run_help")),
    no_alert: bool = typer.Option(False, "--no-alert", help=t("cli_core.health_check.no_alert_help")),
) -> None:
    """Check daemon liveness + recent log errors + stuck lock; alert on anomalies.

    Exits 0 when healthy, 1 when any anomaly is found (Telegram alert and push sent unless
    ``--no-alert``). Intended to run under PM2 on an hourly cron.

    Args:
        ctx: Typer context carrying the loaded config on ``ctx.obj``.
        lookback_minutes: Recent-error scan window.
        max_run_minutes: Held-lock age beyond which the pipeline is stuck.
        no_alert: Suppress the Telegram alert and the push (still logs + exits non-zero).
    """
    state: AppCtx = ctx.obj

    anomalies: list[str] = []
    anomalies += _check_daemons()
    anomalies += _check_recent_errors(lookback_minutes)
    anomalies += _check_stuck_lock(state, max_run_minutes)
    # --no-alert signals nothing, and so leaves the next pass its crossing to signal.
    if not no_alert:
        assert state.config is not None
        event_bus = EventBus()
        push_relay = attach_push_relay(state.config, cli_helpers.get_settings(), event_bus)
        try:
            signal_full_disks(state.config, event_bus, push_memory_of(state.config))
        finally:
            push_relay.close()

    if not anomalies:
        if not no_alert:
            assert state.config is not None
            rearm_health_finding(state.config)
        log.info("health_check_ok")
        typer.echo(t("cli_core.health_check.ok"))
        return

    log.warning("health_check_anomalies", count=len(anomalies), anomalies=anomalies)
    typer.echo(t("cli_core.health_check.anomalies", anomalies="\n".join(anomalies)))
    if not no_alert:
        _send_alert(state.config, anomalies)
        assert state.config is not None
        _push(state.config, anomalies)
    raise typer.Exit(1)

"""The ``health-check`` job: daemon liveness, recent log errors, a stuck lock, the disks, the backup.

Every check is fail-soft: one that itself errors is reported, never crashes. The push says one
thing a run: the services that do not answer, named together, else what was found in the log
(``contract/openapi.json`` ``PushCode``). A finding that persists is pushed once, again when it
changes, and after a healthy pass. A daemon the component watch already pushed as down
(:mod:`personalscraper.app.system.components`) is not pushed again: one outage, one push.

The job also retires the push subscriptions whose device did not refresh its token for as long as
Firebase keeps one (:func:`revoke_stale_devices`): housekeeping, never a finding.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.jobs.base import JobResult
from personalscraper.app.notifications.push_events import health_facts
from personalscraper.app.notifications.push_memory import component_entry, push_memory_of
from personalscraper.app.notifications.wiring import attach_push_relay, push_health_finding, rearm_health_finding
from personalscraper.app.store.store import build_app_store
from personalscraper.app.system.components import service_apps
from personalscraper.conf.environment import Environment, current_environment
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.core.sqlite import is_mounted
from personalscraper.dispatch.disk_full import signal_full_disks
from personalscraper.logger import LOGS_DIR, get_logger
from personalscraper.push.store import STALE_AFTER_SECONDS

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

log = get_logger("health_check")

DEFAULT_LOOKBACK_MINUTES: Final = 90
DEFAULT_MAX_RUN_MINUTES: Final = 60

# The long-running daemon of each environment that MUST have a live process. Cron apps
# (follow-detect, grab, index-enrich, backfill-ids) legitimately sit ``pid=None`` between
# fires. One PM2 runs them all: a check reads its own environment's daemon only.
_REQUIRED_DAEMONS: Final[dict[Environment, tuple[str, ...]]] = {
    Environment.PROD: ("torrentmate-supervisor",),
    Environment.STAGING: ("personalscraper-preprod-watch",),
    Environment.DEV: ("torrentmate-supervisor-dev",),
}

#: The push codes of what a run found: a service that does not answer, or something in the log.
_SERVICE_DOWN: Final = "system.service_down"
_LOG_ERRORS: Final = "system.service_down.log_errors"
_LOG_UNREADABLE: Final = "system.service_down.log_unreadable"
_DISK_UNMOUNTED: Final = "system.service_down.disk_unmounted"
_DISKS_UNMOUNTED: Final = "system.service_down.disks_unmounted"
_MEDIA_OWED: Final = "system.service_down.media_owed"
_PLEX_GONE: Final = "system.service_down.plex_gone"
_BACKUP_OLD: Final = "system.service_down.backup_old"

#: How old the last good snapshot of a data folder saved every night may be: one missed night, and the morning after.
_BACKUP_MAX_AGE_S: Final = 36 * 3_600
#: The date in a snapshot's name (``tm-data-snapshot.sh``): a copy of the file changes its own.
_SNAPSHOT: Final = re.compile(r"tm-data-(\d{8}-\d{6})\.tar\.gz")


class _Anomaly(str):
    """An anomaly line carrying what its push says; a plain ``str`` everywhere else.

    Attributes:
        code: The push code.
        params: Its parameters.
        owed: How many things the filed media miss, for that anomaly alone.
        kept: How many deleted media Plex still lists, likewise.
    """

    code: str
    params: dict[str, str | float]
    owed: int = 0
    kept: int = 0

    def __new__(cls, line: str, code: str, **params: str | float) -> _Anomaly:
        """Build the line with its push.

        Args:
            line: The anomaly, as logged and printed.
            code: The push code.
            **params: The code's parameters.

        Returns:
            The line.
        """
        anomaly = super().__new__(cls, line)
        anomaly.code = code
        anomaly.params = params
        return anomaly


def check_daemons() -> list[str]:
    """Return anomaly strings for any daemon this environment requires that is not truly running.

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
        line = f"the service manager did not answer ({type(exc).__name__}: {exc}) — cannot verify daemons"
        return [_Anomaly(line, _SERVICE_DOWN, service="PM2")]

    for name in _REQUIRED_DAEMONS[current_environment()]:
        app_entry = apps.get(name)
        if app_entry is None:
            anomalies.append(_Anomaly(f"{name}: not known to the service manager", _SERVICE_DOWN, service=name))
            continue
        status = app_entry.get("pm2_env", {}).get("status")
        pid = app_entry.get("pid")
        if status != "online" or not pid:
            line = f"{name}: status={status!r} pid={pid!r} (expected online with a live pid)"
            anomalies.append(_Anomaly(line, _SERVICE_DOWN, service=name))
    return anomalies


def check_recent_errors(lookback_minutes: int, logs_dir: Path) -> list[str]:
    """Scan the JSON log for ``error``-level lines within the lookback window.

    Args:
        lookback_minutes: How far back to consider a log line recent.
        logs_dir: The directory holding ``personalscraper.json``.

    Returns:
        Up to 5 anomaly strings summarising recent errors (empty when none).
    """
    log_path = logs_dir / "personalscraper.json"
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


def check_stuck_lock(config: Config, max_run_minutes: int) -> list[str]:
    """Report a writer of the staging and the library that has held longer than a run should take.

    The writer is the store's (:mod:`personalscraper.app.supervisor.hold`): a pipeline-lane request the
    supervisor admitted, or a hand command holding the lease. One whose process
    is gone is not a stuck run: the supervisor settles it, and the run journal's reaper closes its row.

    Args:
        config: Loaded configuration.
        max_run_minutes: Age beyond which a live writer is considered stuck.

    Returns:
        A one-element anomaly list when a writer looks stuck or the store that names it cannot be read
        (the check must not go quiet then), else empty.
    """
    from personalscraper.app.supervisor import hold  # noqa: PLC0415

    try:
        with hold.reading(config) as read_writer:
            found = read_writer()
    except Exception as exc:  # an unreadable store must cost this check alone, never the daemons' and the log's
        log.warning("health_check.writer_unreadable", exc_info=True)
        line = f"cannot read the pipeline writer ({exc})"
        return [_Anomaly(line, _SERVICE_DOWN, service="pipeline")]
    if found is None or not found.alive or found.since is None:
        return []
    age_min = (datetime.now().timestamp() - found.since) / 60
    if age_min > max_run_minutes:
        line = f"the pipeline writer has held for {age_min:.0f}min (> {max_run_minutes}min) — a run may be stuck"
        return [_Anomaly(line, _SERVICE_DOWN, service="pipeline")]
    return []


def check_unmounted_disks(config: Config) -> list[str]:
    """Report the configured library disks whose volume is not mounted.

    The mount rule is the one every reader of a disk shares (:func:`~personalscraper.core.sqlite.is_mounted`):
    a folder left on the system disk under the disk's path does not make it mounted. A full-disk check
    reads such a disk as nothing (:mod:`personalscraper.dispatch.disk_full`), so it is told here.

    Args:
        config: Loaded configuration.

    Returns:
        A one-element anomaly list naming every disk not mounted (their ids, joined by a comma), else empty.
    """
    gone = [disk.id for disk in config.disks if not is_mounted(disk.path)]
    if not gone:
        return []
    code = _DISK_UNMOUNTED if len(gone) == 1 else _DISKS_UNMOUNTED
    return [_Anomaly(f"library disk not mounted: {', '.join(gone)}", code, disk=", ".join(gone))]


def check_media_owed(config: Config) -> list[str]:
    """Report what the filed media miss and has been failing to come, and what Plex keeps listing, for over a day.

    What exists nowhere is not an anomaly (:meth:`~personalscraper.app.owed.reads.OwedReads.overdue`): the medium's
    sheet and the maintenance page say it. The push carries no number: it would be sent again at each change of it.

    Args:
        config: Loaded configuration.

    Returns:
        One anomaly each, else empty.
    """
    from personalscraper.app.owed.kinds import KINDS  # noqa: PLC0415
    from personalscraper.app.owed.reads import OwedReads  # noqa: PLC0415
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415

    if config.indexer.db_path is None or not config.app_db_path.exists():
        return []
    store = build_app_store(config)
    try:
        index = LibraryIndex(config.indexer.db_path)
        reads = OwedReads(store=store, index=index, config=config, kinds=KINDS)
        count, kept = reads.overdue(), reads.kept_by_plex()
    except Exception as exc:  # an unreadable store must cost this check alone
        log.warning("health_check.owed_unreadable", exc_info=True)
        return [_Anomaly(f"cannot read what the filed media miss ({exc})", _SERVICE_DOWN, service="app.db")]
    finally:
        store.close()
    found: list[str] = []
    if count:
        line = (
            f"{count} thing(s) the filed media miss have been failing to come, or to show in Plex, for more than a day"
        )
        anomaly = _Anomaly(line, _MEDIA_OWED)
        anomaly.owed = count
        found.append(anomaly)
    if kept:
        anomaly = _Anomaly(f"Plex still lists {kept} deleted medium(s) after a day of being told", _PLEX_GONE)
        anomaly.kept = kept
        found.append(anomaly)
    return found


def check_backup(folder: Path, now: float) -> list[str]:
    """Report that the nightly snapshot has not come.

    The snapshot says itself that it failed (``scripts/tm-data-snapshot.sh``); one that never starts says nothing, and
    nobody knew until the day it was needed.

    Args:
        folder: The snapshots' folder; a machine that has none keeps none, which is no anomaly.
        now: The epoch of the check.

    Returns:
        A one-element anomaly list when no good snapshot is less than :data:`_BACKUP_MAX_AGE_S` old, else empty. A
        file of another size than ``INDEX.tsv`` wrote of it was cut short: it does not count.
    """
    if not folder.is_dir():
        return []
    try:
        index = (folder / "INDEX.tsv").read_text(encoding="utf-8").splitlines()
        sizes = {row[1]: row[2] for row in (line.split("\t") for line in index) if len(row) == 4}
        last = max(
            (
                datetime.strptime(named[1], "%Y%m%d-%H%M%S").timestamp()
                for path in (folder / "daily").iterdir()
                if (named := _SNAPSHOT.fullmatch(path.name))
                and sizes.get(f"daily/{path.name}") == str(path.stat().st_size)
            ),
            default=0.0,
        )
    except (OSError, ValueError) as exc:
        return [_Anomaly(f"the nightly snapshots cannot be read ({exc})", _BACKUP_OLD)]
    if now - last <= _BACKUP_MAX_AGE_S:
        return []
    said = f"the last good one is {(now - last) / 3_600:.0f} h old" if last else "there is no good one"
    return [_Anomaly(f"the nightly snapshot of the data has not come: {said}", _BACKUP_OLD)]


def check_own_backup() -> list[str]:
    """Report that this environment's nightly snapshot has not come (:func:`check_backup`).

    Returns:
        Its anomaly list; empty outside production, the one environment that watches its own snapshot.
    """
    if current_environment() is not Environment.PROD:
        return []
    return check_backup(Path.home() / ".torrentmate" / "backups", time.time())


def revoke_stale_devices(config: Config) -> int:
    """Revoke the push subscriptions not refreshed for :data:`STALE_AFTER_SECONDS`: their tokens expired.

    A token the push service says is dead is revoked by the send that learnt it
    (:mod:`personalscraper.push.dispatch`); this one covers the device nothing is sent to.

    Args:
        config: The loaded configuration.

    Returns:
        How many were revoked; 0 when the store is not there yet or could not be written (the next
        run does it).
    """
    if not isinstance(config.app_db_path, Path) or not config.app_db_path.exists():
        return 0
    now = time.time()
    store = build_app_store(config)
    try:
        revoked = store.push.revoke_stale(not_refreshed_since=now - STALE_AFTER_SECONDS, now=now)
    except Exception:  # housekeeping never fails the check
        log.warning("health_check_stale_devices_failed", exc_info=True)
        return 0
    finally:
        store.close()
    if revoked:
        log.info("health_check_stale_devices_revoked", count=revoked)
    return revoked


def _push(config: Config, settings: Settings, anomalies: list[str]) -> None:
    """Push what the run found, once: the services that do not answer, else the disks not mounted, else the log.

    A daemon the component watch pushed as down and has not seen back is left out of both.

    Args:
        config: The loaded configuration.
        settings: The loaded settings.
        anomalies: The run's anomaly lines.
    """
    memory = push_memory_of(config)
    components = {app: component for component, app in service_apps(current_environment()).items()}
    told = {app for app, component in components.items() if memory.recall(component_entry(component))}
    found = [line for line in anomalies if isinstance(line, _Anomaly) and line.params.get("service") not in told]
    if not found:
        # Nothing else stands: what an earlier pass said is over, and is said again when it comes back.
        rearm_health_finding(config)
        return
    # The component's id, never its PM2 app's name: the device names it as the System screen does.
    down = [
        components.get(service, service)
        for service in (str(line.params["service"]) for line in found if line.code == _SERVICE_DOWN)
    ]
    unanswered: dict[str, str | float] = {"service": ", ".join(down)}
    standing = [fact for line in found if line.code != _SERVICE_DOWN for fact in health_facts(line.code, line.params)]
    if down:
        code, params = _SERVICE_DOWN, unanswered
        standing += health_facts(code, params)
    else:
        disks = [line for line in found if line.code in (_DISK_UNMOUNTED, _DISKS_UNMOUNTED)]
        code, params = (disks or found)[0].code, (disks or found)[0].params
    push_health_finding(config, settings, code, params, standing)


def run(
    config: Config | None,
    settings: Settings | None,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    lookback_minutes: int = DEFAULT_LOOKBACK_MINUTES,
    max_run_minutes: int = DEFAULT_MAX_RUN_MINUTES,
    no_alert: bool = False,
    detect: Callable[[], list[str]] | None = None,
    on_report: Callable[[list[str]], None] | None = None,
) -> JobResult:
    """Check the daemons, the recent log errors, the lock and the disks, and push what is wrong.

    A full disk is signalled as ``DiskFullWarning`` until its push was asked, once per crossing;
    it is not an anomaly of this report. The devices whose token expired are revoked first, before
    anything is pushed. The push is best-effort and never changes the code.

    Args:
        config: Loaded configuration; needed unless *detect* is given with *no_alert*.
        settings: Loaded settings; needed unless *no_alert*.
        event_bus: Where the full disks are signalled.
        row: The caller's run row, or ``None``.
        lookback_minutes: Recent-error scan window.
        max_run_minutes: Held-lock age beyond which the pipeline is stuck.
        no_alert: Signal and push nothing.
        detect: The checks, answering their anomaly lines; ``None`` runs the three above.
        on_report: Told the anomaly lines (empty when healthy), before anything is pushed.

    Returns:
        Code 0 when healthy, 1 when anything was found, with the number of findings and, then, what
        was found: the run's error code, its facts and the anomaly lines.
    """
    if config is not None:
        revoke_stale_devices(config)
    if detect is None:
        assert config is not None
        anomalies = check_daemons()
        anomalies += check_recent_errors(lookback_minutes, LOGS_DIR)
        anomalies += check_stuck_lock(config, max_run_minutes)
        anomalies += check_unmounted_disks(config)
        anomalies += check_media_owed(config)
        anomalies += check_own_backup()
    else:
        anomalies = detect()
    # --no-alert signals nothing, and so leaves the next pass its crossing to signal.
    if not no_alert:
        assert config is not None
        assert settings is not None
        push_relay = attach_push_relay(config, settings, event_bus)
        try:
            signal_full_disks(config, event_bus, push_memory_of(config))
        finally:
            push_relay.close()

    # One finding per anomaly line carrying a push: the log's own bullets are its detail.
    counts = {"anomalies": sum(isinstance(line, _Anomaly) for line in anomalies)}
    if not anomalies:
        if not no_alert:
            assert config is not None
            rearm_health_finding(config)
        log.info("health_check_ok")
    else:
        log.warning("health_check_anomalies", count=len(anomalies), anomalies=anomalies)
    if on_report is not None:
        on_report(anomalies)
    if anomalies and not no_alert:
        assert config is not None
        assert settings is not None
        _push(config, settings, anomalies)
    if row is not None:
        row.record_counts(counts)
    if not anomalies:
        return JobResult(0, counts)
    return JobResult(
        1,
        counts,
        error_code=RunErrorCode.HEALTH_ANOMALIES,
        error_params=found_in_facts(anomalies),
        error="\n".join(anomalies),
    )


def found_in_facts(anomalies: list[str]) -> dict[str, str | int]:
    """What a check found, as the facts its failed run is worded from.

    A failed run that carried a counter alone said that something was wrong and not what: the reader
    had to open the log. Each kind of finding is one fact, absent when the check did not find it.

    Args:
        anomalies: The run's anomaly lines.

    Returns:
        ``count`` (the findings), and whichever of ``services`` (those that do not answer, joined by a
        comma), ``disks`` (those not mounted), ``log_errors`` (the error lines of the log),
        ``log_unreadable`` (``1``), ``media_owed`` (what the filed media miss) and ``plex_gone`` (the deleted media
        Plex still lists) the check found, and ``backup_old`` (``1``).
    """
    found = [line for line in anomalies if isinstance(line, _Anomaly)]
    facts: dict[str, str | int] = {"count": len(found)}
    services = [str(line.params["service"]) for line in found if line.code == _SERVICE_DOWN]
    if services:
        facts["services"] = ", ".join(services)
    disks = [str(line.params["disk"]) for line in found if line.code in (_DISK_UNMOUNTED, _DISKS_UNMOUNTED)]
    if disks:
        facts["disks"] = ", ".join(disks)
    log_errors = sum(int(line.params["count"]) for line in found if line.code == _LOG_ERRORS)
    if log_errors:
        facts["log_errors"] = log_errors
    if any(line.code == _LOG_UNREADABLE for line in found):
        facts["log_unreadable"] = 1
    if owed := sum(line.owed for line in found):
        facts["media_owed"] = owed
    if kept := sum(line.kept for line in found):
        facts["plex_gone"] = kept
    if any(line.code == _BACKUP_OLD for line in found):
        facts["backup_old"] = 1
    return facts

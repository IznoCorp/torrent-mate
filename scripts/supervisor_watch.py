"""What a deploy waits for around the restart of the supervisor.

Usage, with the deployed venv's interpreter:

    supervisor_watch.py idle --timeout <s>      until the supervisor runs no work
    supervisor_watch.py pid <app>               the PM2 app's pid, nothing when it does not run
    supervisor_watch.py standing <app> <clone>  « running » when PM2 keeps the app running from the
                                                clone, else why not
    supervisor_watch.py back <app> --timeout <s> [--old-pid <pid>]
                                                until a new process of the app holds the lease
    supervisor_watch.py online <environment> <clone> [--without-supervisor]
                                                every app the clone's ecosystem.config.js declares for
                                                the environment is online from the clone, else which is not
    supervisor_watch.py data-dir                the environment's data directory, from its overlay

``idle`` and ``back`` read the environment's ``app.db``, read-only, through ``PERSONALSCRAPER_ENV``
and ``PERSONALSCRAPER_CONFIG``. A deploy restarts the supervisor between two works: ``idle`` waits
for that moment, bounded — past it the restart still leaves the work running (``treekill: false``)
and the next supervisor adopts it. A work started in the instant between ``idle`` and the restart
is kept the same way.

``online`` is the deploy's last word: the supervisor first, then every other long-lived app the
ecosystem file declares for the environment (``PERSONALSCRAPER_ENV``) must be ``online`` in PM2 with
the clone as its working folder. It prints one line per app that is not, on stderr.
``--without-supervisor`` leaves the supervisor out of that check (held on purpose, e.g. the preprod's first boot
with the web alone, scripts/start-preprod.sh): the other apps are still held to it.

``data-dir`` prints ``paths.data_dir`` of the overlay ``PERSONALSCRAPER_CONFIG`` names, the one folder
the scripts resolve the same way as the processes do (the preprod's supervisor-held marker lives in it).

Exit status: 0 when what was waited for holds, 1 when it does not in time.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from personalscraper.app.supervisor.lease_repository import LeaseRepository
from personalscraper.app.supervisor.model import Lease, RequestState
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.loader import load_config_dir

#: Seconds between two looks.
_EVERY_S = 1.0

#: The PM2 states of an app PM2 keeps running: up, starting, or between two of its own restarts.
_KEPT_RUNNING: Final = frozenset({"online", "launching", "waiting restart"})


def _read(app_db: Path) -> tuple[Lease | None, int]:
    """Read the lease and the number of works being run.

    Args:
        app_db: The environment's ``app.db``.

    Returns:
        ``(lease, running works)``; ``(None, 0)`` when the store is absent or has no such table yet.
    """
    if not app_db.is_file():
        return None, 0
    try:
        conn = sqlite3.connect(f"{app_db.as_uri()}?mode=ro", uri=True, timeout=5.0)
        try:
            lease = LeaseRepository(conn).read()
            (running,) = conn.execute(
                "SELECT COUNT(*) FROM run_request WHERE state = ?", (RequestState.RUNNING.value,)
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        print(f"app store unread: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None, 0
    return lease, int(running)


def wait_idle(
    app_db: Path,
    timeout_s: float,
    *,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Wait until the supervisor runs no work.

    Args:
        app_db: The environment's ``app.db``.
        timeout_s: How long at most.
        clock: The epoch clock.
        sleep: Waits between two looks.

    Returns:
        True when no work runs, or no supervisor holds a live lease (none would settle one);
        False when a work still runs after ``timeout_s``.
    """
    deadline = clock() + timeout_s
    while True:
        lease, running = _read(app_db)
        if running == 0 or lease is None or not lease.live(clock()):
            return True
        if clock() >= deadline:
            return False
        sleep(_EVERY_S)


def wait_back(
    app_db: Path,
    pid: Callable[[], int | None],
    old_pid: int | None,
    timeout_s: float,
    *,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Wait until a new process of the supervisor holds a live lease.

    Args:
        app_db: The environment's ``app.db``.
        pid: Reads the PM2 app's pid, ``None`` while it does not run.
        old_pid: The pid before the restart, ``None`` when it did not run.
        timeout_s: How long at most.
        clock: The epoch clock.
        sleep: Waits between two looks.

    Returns:
        True once the lease is held by the app's new process; False after ``timeout_s``.
    """
    deadline = clock() + timeout_s
    while True:
        current = pid()
        lease, _ = _read(app_db)
        if (
            current is not None
            and current != old_pid
            and lease is not None
            and lease.holder_pid == current
            and lease.live(clock())
        ):
            return True
        if clock() >= deadline:
            return False
        sleep(_EVERY_S)


def pid_in(listing: str, app: str) -> int | None:
    """Find an app's pid in what ``pm2 jlist`` printed.

    Args:
        listing: PM2's JSON.
        app: The app's name.

    Returns:
        The pid of the app while it is online, else ``None``.
    """
    try:
        for entry in json.loads(listing):
            if entry.get("name") == app and (entry.get("pm2_env") or {}).get("status") == "online":
                return int(entry.get("pid") or 0) or None
    except (ValueError, TypeError, AttributeError):
        return None
    return None


def standing(listing: str, app: str, clone: Path) -> str | None:
    """Say whether PM2 keeps an app running from a clone, from what ``pm2 jlist`` printed.

    Args:
        listing: PM2's JSON.
        app: The app's name.
        clone: The folder it must run from.

    Returns:
        ``running``; ``not held`` when PM2 holds no such app; the app's PM2 state when PM2 does
        not keep it running; ``running from <folder>`` when it runs from another; ``None`` when
        the listing cannot be read.
    """
    try:
        for entry in json.loads(listing):
            if entry.get("name") != app:
                continue
            env = entry.get("pm2_env") or {}
            status = str(env.get("status"))
            if status not in _KEPT_RUNNING:
                return status
            cwd = str(env.get("pm_cwd") or "")
            if cwd and Path(cwd).is_dir() and Path(cwd).samefile(clone):
                return "running"
            return f"running from {cwd}"
    except (ValueError, TypeError, AttributeError):
        return None
    return "not held"


def declared_apps(ecosystem: str, environment: str, *, without_supervisor: bool = False) -> list[str]:
    """List the apps an ecosystem file declares for an environment, the supervisor first.

    Args:
        ecosystem: The file's ``module.exports`` as JSON.
        environment: The ``PERSONALSCRAPER_ENV`` the apps name.
        without_supervisor: Leave out the apps that run ``supervise`` (a run that holds the supervisor
            on purpose is excused its presence, nothing else).

    Returns:
        The app names: the ones that run ``supervise`` first, the others in the file's order.

    Raises:
        ValueError: When the JSON does not hold an ``apps`` list.
    """
    apps = json.loads(ecosystem)["apps"]
    mine = [app for app in apps if (app.get("env") or {}).get("PERSONALSCRAPER_ENV") == environment]
    if without_supervisor:
        mine = [app for app in mine if app.get("args") != "supervise"]
    mine.sort(key=lambda app: app.get("args") != "supervise")
    return [str(app["name"]) for app in mine]


def not_online(listing: str, apps: Sequence[str], clone: Path) -> list[str]:
    """Say which apps PM2 does not keep online from a clone, from what ``pm2 jlist`` printed.

    Args:
        listing: PM2's JSON.
        apps: The apps that must be online.
        clone: The folder they must run from.

    Returns:
        One ``<app>: <why>`` line per app that is not; empty when every one is.

    Raises:
        ValueError: When the listing cannot be read.
    """
    held = {str(entry["name"]): entry.get("pm2_env") or {} for entry in json.loads(listing)}
    lines = []
    for app in apps:
        if app not in held:
            lines.append(f"{app}: not held by PM2")
            continue
        status, cwd = str(held[app].get("status")), str(held[app].get("pm_cwd") or "")
        if status != "online":
            lines.append(f"{app}: PM2 state is {status}, not online")
        elif not (cwd and Path(cwd).is_dir() and Path(cwd).samefile(clone)):
            lines.append(f"{app}: runs from {cwd or 'an unknown folder'}, not from {clone}")
    return lines


def _ecosystem(clone: Path) -> str:
    """Read the clone's ecosystem file, which is JavaScript, as JSON.

    Args:
        clone: The clone holding ``ecosystem.config.js``.

    Returns:
        The file's ``module.exports`` as JSON.

    Raises:
        OSError: When node cannot run.
        subprocess.SubprocessError: When node fails on the file.
    """
    done = subprocess.run(
        ["node", "-e", "process.stdout.write(JSON.stringify(require('./ecosystem.config.js')))"],
        cwd=clone, capture_output=True, text=True, timeout=30, check=True,
    )  # fmt: skip
    return done.stdout


def _online(environment: str, clone: Path, *, without_supervisor: bool = False) -> int:
    """Check that every app declared for an environment is online from a clone.

    Args:
        environment: The ``PERSONALSCRAPER_ENV``.
        clone: The deployed clone.
        without_supervisor: Do not require the supervisor (it is held on purpose for this run).

    Returns:
        0 when every app is online from the clone, 1 otherwise, the reason printed on stderr.
    """
    try:
        apps = declared_apps(_ecosystem(clone), environment, without_supervisor=without_supervisor)
        late = not_online(_pm2_listing(), apps, clone)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"the apps of {environment} cannot be checked: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if not apps:
        print(f"ecosystem.config.js declares no app for {environment}: nothing to check", file=sys.stderr)
        return 1
    for line in late:
        print(f"not online from {clone}: {line}", file=sys.stderr)
    if late:
        return 1
    print(f"online from {clone}: {', '.join(apps)}")
    return 0


def _pm2_listing() -> str:
    """Ask PM2 for what it holds.

    Returns:
        The JSON ``pm2 jlist`` printed; empty when PM2 does not answer.
    """
    try:
        done = subprocess.run(["pm2", "jlist"], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout


def _pm2_pid(app: str) -> int | None:
    """Ask PM2 for an app's pid.

    Args:
        app: The app's name.

    Returns:
        The pid, or ``None`` when the app does not run or PM2 does not answer.
    """
    return pid_in(_pm2_listing(), app)


def _data_dir() -> Path:
    """The environment's data directory, from its overlay.

    Returns:
        ``paths.data_dir`` of the overlay ``PERSONALSCRAPER_CONFIG`` names.
    """
    return load_config_dir(Path(os.environ["PERSONALSCRAPER_CONFIG"])).paths.data_dir


def _app_db() -> Path:
    """The environment's ``app.db``, from its overlay.

    Returns:
        The path.
    """
    return store_path(_data_dir(), StoreName.APP)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one of the two waits, or read what PM2 holds.

    Args:
        argv: The arguments, ``sys.argv[1:]`` when ``None``.

    Returns:
        0 when what was waited for holds, 1 otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    idle = commands.add_parser("idle")
    idle.add_argument("--timeout", type=float, required=True)
    pid = commands.add_parser("pid")
    pid.add_argument("app")
    held = commands.add_parser("standing")
    held.add_argument("app")
    held.add_argument("clone", type=Path)
    online = commands.add_parser("online")
    online.add_argument("environment")
    online.add_argument("clone", type=Path)
    online.add_argument("--without-supervisor", action="store_true")
    commands.add_parser("data-dir")
    back = commands.add_parser("back")
    back.add_argument("app")
    back.add_argument("--timeout", type=float, required=True)
    back.add_argument("--old-pid", default="")
    args = parser.parse_args(argv)

    if args.command == "pid":
        current = _pm2_pid(args.app)
        if current is not None:
            print(current)
        return 0
    if args.command == "standing":
        state = standing(_pm2_listing(), args.app, args.clone)
        if state is None:
            print("pm2 jlist cannot be read", file=sys.stderr)
            return 1
        print(state)
        return 0
    if args.command == "online":
        return _online(args.environment, args.clone, without_supervisor=args.without_supervisor)
    if args.command == "data-dir":
        print(_data_dir())
        return 0
    if args.command == "idle":
        return 0 if wait_idle(_app_db(), args.timeout) else 1
    old = int(args.old_pid) if args.old_pid else None
    return 0 if wait_back(_app_db(), lambda: _pm2_pid(args.app), old, args.timeout) else 1


if __name__ == "__main__":
    sys.exit(main())

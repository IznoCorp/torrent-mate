"""The restart: whether one is owed, and the asking of one (K8, DESIGN § 2.7).

Each long-running process records at its start (:func:`record_boot`) the digests
:func:`boot_digests` gives; a file that differs since is one it has not loaded. The web and the
supervisor read every file at boot, ``schedules.json5`` excepted: the scheduler reads it again
when it changes. The cross-seed switches and the metadata providers' settings are read again too
(:mod:`personalscraper.app.configuration.switches`), and what only a search, a grab or a scrape reads is
loaded by each of them: a change of those alone is not one to load.

A restart asked takes the web and the supervisor of this environment, by the two PM2 names the
process's own environment gives, and no other.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import IO, Any, Final, Protocol

import json5

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.config_service import _sha256
from personalscraper.app.configuration.files import declared_files
from personalscraper.app.configuration.restart_effects import WorkUnderWay, work_under_way
from personalscraper.app.configuration.switches import without_switches
from personalscraper.app.errors import AppConflict, RefusalCode
from personalscraper.app.store.boot_repository import BootRepository, ConfigurationBoot
from personalscraper.app.supervisor.model import RunRequest
from personalscraper.logger import get_logger

log = get_logger("app.configuration.restart")

#: The variable naming this environment's web app to PM2.
WEB_APP_VAR: Final = "PERSONALSCRAPER_PM2_NAME"

#: The variable naming this environment's supervisor app to PM2.
SUPERVISOR_APP_VAR: Final = "PERSONALSCRAPER_PM2_SUPERVISOR"

#: Where a restart's output is kept: the only trace of one PM2 refused.
_RESTART_LOG: Final = "torrentmate-restart-web.log"

#: The name the env file's digest is recorded under, whatever the file is called.
ENV_FILE_NAME: Final = ".env"

#: The files whose change asks for no restart.
_READ_AGAIN: Final[frozenset[str]] = frozenset({"schedules"})


class BootProcess(StrEnum):
    """The long-running processes that hold the configuration they started with."""

    SUPERVISOR = "supervisor"
    WEB = "web"


def boot_digests(config_dir: Path, env_path: Path) -> dict[str, str]:
    """Digest what a process loads when it starts.

    Args:
        config_dir: The configuration directory.
        env_path: The environment's env file.

    Returns:
        The digest of what is held of each configuration file, by name, and of the env file when there
        is one: a configuration file by its values, less its switches; the env file by its bytes.

    Raises:
        ConfigLoadError: The master file is missing.
        ConfigValidationError: The master file is not valid JSON5.
    """
    # A declared file that is gone has no digest: it differs from the one loaded, a restart is owed.
    digests = {name: _held_digest(name, path) for name, path in declared_files(config_dir).items() if path.is_file()}
    if env_path.is_file():
        digests[ENV_FILE_NAME] = _sha256(env_path)
    return digests


def _held_digest(name: str, path: Path) -> str:
    """Digest what a process keeps of a configuration file.

    Args:
        name: The file's name.
        path: The file.

    Returns:
        The SHA-256 of its values, less the switches it holds: its comments and its layout count for
        nothing, nor does the way a number is written. A value changed then put back is the one loaded,
        though the save writes ``4`` where the file said ``4.0``. A file that is no JSON5 object stands
        by its bytes.
    """
    try:
        values = json5.loads(path.read_text(encoding="utf-8"))
        held = without_switches(name, values)
    except (ValueError, TypeError, AttributeError):  # not a JSON5 object: its bytes stand for it
        return _sha256(path)
    return hashlib.sha256(json.dumps(_one_writing(values if held is None else held)).encode()).hexdigest()


def _one_writing(value: Any) -> Any:
    """Give each number the one writing its value has.

    Args:
        value: What a file holds, at any depth.

    Returns:
        The same, a whole decimal (``4.0``) written as the whole number; the order of the keys and of
        the lists is kept, since it can be a preference.
    """
    if isinstance(value, dict):
        return {key: _one_writing(held) for key, held in value.items()}
    if isinstance(value, list):
        return [_one_writing(held) for held in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


def record_boot(
    boots: BootRepository,
    process: BootProcess,
    *,
    config_dir: Path,
    env_path: Path,
    clock: Callable[[], float] = time.time,
) -> None:
    """Write what a process loaded as it started.

    Args:
        boots: Where each process's start is kept.
        process: The process starting.
        config_dir: The directory it booted with.
        env_path: Its environment's env file.
        clock: The epoch clock.

    Raises:
        ConfigLoadError: The master file is missing.
        ConfigValidationError: The master file is not valid JSON5.
    """
    boots.save(ConfigurationBoot(process=process.value, booted_at=clock(), digests=boot_digests(config_dir, env_path)))


class SpawnedRestart(Protocol):
    """What a spawned restart answers of itself."""

    def poll(self) -> int | None:
        """Say how it ended.

        Returns:
            Its exit status, ``None`` while it runs.
        """
        ...


def spawn_detached(command: list[str]) -> SpawnedRestart:
    """Start a command in a session of its own, so it outlives the process it restarts.

    Its output is appended to a log in the temporary directory, never through a link planted
    there; a log that cannot be opened does not stop the restart.

    Args:
        command: The command.

    Returns:
        The child.
    """
    path = Path(tempfile.gettempdir()) / _RESTART_LOG
    sink: IO[str] | int = subprocess.DEVNULL
    try:
        sink = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600), "a")
    except OSError:
        log.error("configuration_restart_log_open_failed", path=str(path), exc_info=True)
    try:
        return subprocess.Popen(command, start_new_session=True, stdout=sink, stderr=sink)
    finally:
        # The child keeps its own copy of the handle.
        if not isinstance(sink, int):
            sink.close()


@dataclass(frozen=True)
class RestartStatus:
    """Whether a restart is owed.

    Attributes:
        restart_required: A process holds something else than what is on disk.
        processes: Those processes, by name.
        files: The files they have not loaded as they are now, sorted.
        restart_available: This server can be restarted from here: its environment names its two PM2 apps.
    """

    restart_required: bool
    processes: tuple[str, ...]
    files: tuple[str, ...]
    restart_available: bool


def supervisor_takes_workers(app: str) -> bool | None:
    """Ask PM2 whether stopping a supervisor stops the workers it started.

    Args:
        app: The supervisor's PM2 app.

    Returns:
        Its ``treekill`` as PM2 has it now; ``None`` when PM2 does not answer or does not list it.
    """
    from personalscraper.app.system.components import read_pm2  # noqa: PLC0415 — the watch loads on first use

    listed = (read_pm2() or {}).get(app)
    return None if listed is None else listed.takes_children


class ConfigurationRestart:
    """The restart owed, and the asking of one. One per process: it remembers the restart it asked."""

    def __init__(
        self,
        config_dir: Path,
        *,
        env_path: Path,
        boots: BootRepository,
        environ: Mapping[str, str] = os.environ,
        spawn: Callable[[list[str]], SpawnedRestart] = spawn_detached,
        running: Callable[[], Iterable[RunRequest]] = tuple,
        takes_workers: Callable[[str], bool | None] = supervisor_takes_workers,
    ) -> None:
        """Read one environment's restart status.

        Args:
            config_dir: The directory the process booted with.
            env_path: The environment's own env file.
            boots: What each process loaded when it started.
            environ: The process's environment, which names its two PM2 apps.
            spawn: Starts the restart, detached.
            running: Reads the requests under way.
            takes_workers: Says whether stopping a supervisor stops its workers.
        """
        self._config_dir = config_dir
        self._env_path = env_path
        self._boots = boots
        self._environ = environ
        self._spawn = spawn
        self._running = running
        self._takes_workers = takes_workers
        self._asked: SpawnedRestart | None = None
        self._asking = threading.Lock()

    def owed(self) -> bool:
        """Whether some process holds something else than what is on disk.

        Returns:
            True when a restart is owed: what a write answers with.
        """
        return bool(self._stale())

    @requires("restartWeb")
    def restart(self, actor: Actor) -> None:
        """Ask PM2 to restart this environment's supervisor and web, after this answer is sent.

        What becomes of a run in progress is :meth:`effects`' answer; none forbids the restart.
        While a restart asked here still runs, a second ask starts nothing.

        Args:
            actor: Who asks.

        Raises:
            AppConflict: ``restart.not_configured`` — one of the two names is not set.
        """
        supervisor, web = self._configured()
        with self._asking:
            if self._asked is not None and self._asked.poll() is None:
                return
            # The supervisor first: restarting the web ends the process that asked, and its children.
            self._asked = self._spawn(
                ["sh", "-c", f"sleep 0.5; pm2 restart {shlex.quote(supervisor)}; pm2 restart {shlex.quote(web)}"]
            )
            log.info("configuration_restart_asked", supervisor=supervisor, web=web, account=actor.account_id)

    @requires("readRestartEffects")
    def effects(self, actor: Actor) -> tuple[WorkUnderWay, ...]:
        """Answer what a restart would do to each request under way, for the question asked before it.

        Args:
            actor: Who asks.

        Returns:
            One line per request under way, oldest first; empty when nothing runs.

        Raises:
            AppConflict: ``restart.not_configured`` — one of the two names is not set.
        """
        supervisor, _web = self._configured()
        running = tuple(self._running())
        # PM2 is asked only when something runs: its listing takes a second or two.
        return work_under_way(running, takes_workers=self._takes_workers(supervisor)) if running else ()

    @requires("readConfigurationStatus")
    def status(self, actor: Actor) -> RestartStatus:
        """Answer which processes owe a restart, for which files, and whether it can be asked here.

        Args:
            actor: Who reads.

        Returns:
            The status; a process that recorded no start owes nothing.
        """
        stale = self._stale()
        return RestartStatus(
            restart_required=bool(stale),
            processes=tuple(stale),
            files=tuple(sorted(frozenset().union(*stale.values()))),
            restart_available=self._apps() is not None,
        )

    def _configured(self) -> tuple[str, str]:
        """Name the two PM2 apps a restart takes, or refuse.

        Returns:
            The supervisor's and the web's.

        Raises:
            AppConflict: ``restart.not_configured`` — one of the two names is not set.
        """
        apps = self._apps()
        if apps is None:
            raise AppConflict("No restart is configured for this instance.", code=RefusalCode.RESTART_NOT_CONFIGURED)
        return apps

    def _apps(self) -> tuple[str, str] | None:
        """Name the two PM2 apps a restart takes.

        Returns:
            The supervisor's and the web's; ``None`` when the environment does not name both.
        """
        supervisor, web = self._environ.get(SUPERVISOR_APP_VAR), self._environ.get(WEB_APP_VAR)
        return (supervisor, web) if supervisor and web else None

    def stale_files(self) -> frozenset[str]:
        """Name the files some process has not loaded as they are now.

        Returns:
            Their names: what the files list marks as changed.
        """
        return frozenset().union(*self._stale().values())

    def _stale(self) -> dict[str, frozenset[str]]:
        """Compare each recorded start with the files as they are.

        Returns:
            Each process holding a file that differs, with those files; a file added or
            removed since its start differs.
        """
        now = boot_digests(self._config_dir, self._env_path)
        stale = {}
        for boot in self._boots.all():
            differing = {name for name in now.keys() | boot.digests.keys() if now.get(name) != boot.digests.get(name)}
            if differing - _READ_AGAIN:
                stale[boot.process] = frozenset(differing - _READ_AGAIN)
        return stale

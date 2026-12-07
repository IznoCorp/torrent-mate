"""Whether a restart is owed: ``configuration_boot`` against the files as they are now (K8, DESIGN § 2.7).

Each long-running process records at its start the digests :func:`boot_digests` gives; a file
that differs since is one it has not loaded. The web and the supervisor read every file at boot,
``schedules.json5`` excepted: the scheduler reads it again when it changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.config_service import _sha256
from personalscraper.app.configuration.files import declared_files
from personalscraper.app.store.boot_repository import BootRepository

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
        The SHA-256 of each configuration file, by name, and of the env file when there is one.

    Raises:
        ConfigLoadError: The master file is missing.
        ConfigValidationError: The master file is not valid JSON5.
    """
    # A declared file that is gone has no digest: it differs from the one loaded, a restart is owed.
    digests = {name: _sha256(path) for name, path in declared_files(config_dir).items() if path.is_file()}
    if env_path.is_file():
        digests[ENV_FILE_NAME] = _sha256(env_path)
    return digests


@dataclass(frozen=True)
class RestartStatus:
    """Whether a restart is owed.

    Attributes:
        restart_required: A process holds something else than what is on disk.
        processes: Those processes, by name.
    """

    restart_required: bool
    processes: tuple[str, ...]


class ConfigurationRestart:
    """The read of the restart owed."""

    def __init__(self, config_dir: Path, *, env_path: Path, boots: BootRepository) -> None:
        """Read one environment's restart status.

        Args:
            config_dir: The directory the process booted with.
            env_path: The environment's own env file.
            boots: What each process loaded when it started.
        """
        self._config_dir = config_dir
        self._env_path = env_path
        self._boots = boots

    @requires("readConfigurationStatus")
    def status(self, actor: Actor) -> RestartStatus:
        """Answer which processes owe a restart.

        Args:
            actor: Who reads.

        Returns:
            The status; a process that recorded no start owes nothing.
        """
        processes = tuple(self._stale())
        return RestartStatus(restart_required=bool(processes), processes=processes)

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

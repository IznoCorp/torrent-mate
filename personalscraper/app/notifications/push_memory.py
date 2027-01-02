"""What was already pushed, shared by the processes of one environment.

A small JSON file beside the environment's ``app.db`` (``app.pushed.json``, ``app-staging.pushed.json``), written
atomically under an advisory lock (:class:`~personalscraper.core.json_ttl_cache.JsonTTLCache`), so concurrent
processes neither corrupt it nor drop each other's entries. It only ever spares a repeat: a memory that cannot be
read or written never blocks a push.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from personalscraper.conf.environment import StoreName, store_path
from personalscraper.core.json_ttl_cache import JsonTTLCache
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

    from personalscraper.conf.models.config import Config

__all__ = [
    "HEALTH_FINDING",
    "UNTIL_REARMED_S",
    "PushMemory",
    "component_entry",
    "closed_entry",
    "disk_down_entry",
    "job_failed_entry",
    "push_memory_of",
    "waiting_entry",
]

log = get_logger("app.notifications.push_memory")

#: The entry holding what the health check last pushed.
HEALTH_FINDING: Final = "health"

#: An entry that no clock ends: what it holds back is re-armed by what happens.
UNTIL_REARMED_S: Final = 100 * 365 * 24 * 3600


def component_entry(component: str) -> str:
    """Name the entry of a component pushed as down, held until it answers again.

    Args:
        component: The service's or the dependency's id.

    Returns:
        The entry's key.
    """
    return f"component:{component}"


def closed_entry(breaker: str) -> str:
    """Name the entry saying when a breaker last closed.

    Args:
        breaker: Its name.

    Returns:
        The entry's key.
    """
    return f"closed:{breaker}"


def job_failed_entry(job: str) -> str:
    """The memory entry of a job pushed as failed and not seen to succeed since.

    Args:
        job: The job's id.

    Returns:
        The entry's key.
    """
    return f"job_failed:{job}"


#: What the entry of a disk its breaker said gone starts with, before the fact the health check names it by.
_DOWN: Final = "down:"


def disk_down_entry(disk: str) -> str:
    """Name the entry of a disk its breaker said gone.

    Args:
        disk: The disk's configured id.

    Returns:
        The entry's key.
    """
    return f"{_DOWN}disk:{disk}"


def _disk_entry(path: Path) -> str:
    """Name the entry of a full disk.

    Args:
        path: The disk's configured path.

    Returns:
        The entry's key.
    """
    return f"disk-full:{path}"


def waiting_entry(path: Path, name: str, *, named: bool) -> str:
    """Name the entry of a download told to wait for room on a disk.

    Args:
        path: The disk's configured path.
        name: The download's name.
        named: Whether those told may read it, or heard of « a followed download ».

    Returns:
        The entry's key.
    """
    return f"{'waiting' if named else 'waiting-unnamed'}:{path}:{name}"


class PushMemory:
    """The entries of what was pushed, each with its lifetime."""

    def __init__(self, path: Path) -> None:
        """Hold the file without reading it.

        Args:
            path: The memory's file.
        """
        self._path = path
        self._entries = JsonTTLCache(path)

    def recall(self, key: str) -> object | None:
        """Return what an entry holds.

        Args:
            key: The entry.

        Returns:
            Its value; ``None`` when it is absent, expired or cannot be read.
        """
        try:
            return self._entries.get(key)
        except OSError as exc:
            log.warning("push_memory_unreadable", path=str(self._path), error=str(exc))
            return None

    def recall_under(self, prefix: str) -> dict[str, object]:
        """Return what every entry under a prefix holds.

        Args:
            prefix: What their keys start with.

        Returns:
            Their values by key; none when the memory cannot be read.
        """
        try:
            return self._entries.under(prefix)
        except OSError as exc:
            log.warning("push_memory_unreadable", path=str(self._path), error=str(exc))
            return {}

    def remember(self, key: str, value: object, ttl_seconds: int) -> None:
        """Keep an entry for a time.

        Args:
            key: The entry.
            value: What it holds, JSON-serialisable.
            ttl_seconds: How long it holds.
        """
        try:
            self._entries.set(key, value, ttl_seconds)
        except OSError as exc:
            log.warning("push_memory_unwritable", path=str(self._path), error=str(exc))

    def forget(self, key: str) -> None:
        """Remove an entry, so that its next push is sent.

        Args:
            key: The entry.
        """
        if self.recall(key) is None:
            return
        try:
            self._entries.invalidate(key)
        except OSError as exc:
            log.warning("push_memory_unwritable", path=str(self._path), error=str(exc))
            # An entry that cannot be removed would hold back its next push: the whole file goes.
            try:
                self._path.unlink(missing_ok=True)
            except OSError as unlink_exc:
                log.warning("push_memory_undeletable", path=str(self._path), error=str(unlink_exc))

    def remember_full_disk(self, path: Path) -> None:
        """Keep a disk's crossing as signalled, once a device took its push.

        Args:
            path: The disk's configured path.
        """
        self.remember(_disk_entry(path), True, UNTIL_REARMED_S)

    def disk_signalled(self, path: Path) -> bool:
        """Say whether a disk's crossing was pushed and the disk has not been over its floor since.

        Args:
            path: The disk's configured path.

        Returns:
            Whether it was; ``False`` when the memory cannot be read.
        """
        return self.recall(_disk_entry(path)) is not None

    def forget_disks_back(self, standing: Collection[str]) -> None:
        """Let a disk the health check finds again be said gone at its next outage, its breaker closed or not.

        Args:
            standing: The facts of the whole pass, which name each disk still gone ``disk:<id>``.
        """
        for entry in self.recall_under(_DOWN):
            if entry.removeprefix(_DOWN) not in standing:
                self.forget(entry)

    def rearm_disk(self, path: Path) -> None:
        """Let a disk's next crossing be signalled.

        Args:
            path: The disk's configured path.
        """
        self.forget(_disk_entry(path))


def push_memory_of(config: Config) -> PushMemory:
    """Give the memory of the environment.

    Args:
        config: The typed configuration; ``paths.data_dir`` and ``PERSONALSCRAPER_ENV`` name the file.

    Returns:
        The memory; nothing is read yet.
    """
    return PushMemory(store_path(config.paths.data_dir, StoreName.APP).with_suffix(".pushed.json"))

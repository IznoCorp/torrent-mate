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
    from pathlib import Path

    from personalscraper.conf.models.config import Config

__all__ = ["HEALTH_FINDING", "PushMemory", "push_memory_of"]

log = get_logger("app.notifications.push_memory")

#: The entry holding what the health check last pushed.
HEALTH_FINDING: Final = "health"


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


def push_memory_of(config: Config) -> PushMemory:
    """Give the memory of the environment.

    Args:
        config: The typed configuration; ``paths.data_dir`` and ``PERSONALSCRAPER_ENV`` name the file.

    Returns:
        The memory; nothing is read yet.
    """
    return PushMemory(store_path(config.paths.data_dir, StoreName.APP).with_suffix(".pushed.json"))

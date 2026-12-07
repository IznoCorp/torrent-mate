"""Signal a disk that dropped under its free-space threshold, once per crossing.

The staging disk is read against ``thresholds.min_free_space_staging_gb`` (the
ingest's floor) and each storage disk against ``thresholds.min_free_space_disk_gb``
(the dispatch's floor). Which disks were already signalled is the caller's memory
(:class:`SignalledDisks`): whoever delivers the warning records it there, and a
disk that reads at or over its threshold is re-armed. Nothing is written on a disk.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.dispatch.disk_scanner import get_disk_configs, get_disk_status
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

log = get_logger("disk_full")

_GIB: Final = 1024**3


class SignalledDisks(Protocol):
    """The disks whose warning was delivered and that have not read over their threshold since."""

    def disk_signalled(self, path: Path) -> bool:
        """Whether the disk's crossing was already delivered."""
        ...

    def rearm_disk(self, path: Path) -> None:
        """Let the disk's next crossing be signalled."""
        ...


def _readings(config: Config) -> Iterator[tuple[Path, int | None, int]]:
    """Read the staging disk, then each storage disk.

    Args:
        config: The loaded configuration.

    Yields:
        The configured path, its free bytes (``None`` when the disk is unmounted
        or unreadable) and its threshold in bytes.
    """
    staging = config.paths.staging_dir
    staging_free: int | None = None
    if is_mounted(staging):
        try:
            staging_free = shutil.disk_usage(staging).free
        except OSError as exc:
            log.warning("disk_full_staging_unreadable", path=str(staging), error=str(exc))
    yield staging, staging_free, config.thresholds.min_free_space_staging_gb * _GIB

    threshold = int(config.thresholds.min_free_space_disk_gb * _GIB)
    for disk in get_disk_configs(config):
        status = get_disk_status(disk)
        yield disk.path, int(status.free_space_gb * _GIB) if status.is_mounted else None, threshold


def signal_full_disks(config: Config, event_bus: EventBus, signalled: SignalledDisks) -> None:
    """Emit :class:`DiskFullWarning` for every disk under its threshold and not yet signalled.

    An unmounted or unreadable disk is not a full disk: it is neither signalled
    nor re-armed. Nothing is recorded here: a warning nobody delivered is emitted
    again at the next pass.

    Args:
        config: The loaded configuration.
        event_bus: The process's bus.
        signalled: The disks already signalled.
    """
    for path, free, threshold in _readings(config):
        if free is None:
            continue
        if free >= threshold:
            signalled.rearm_disk(path)
        elif not signalled.disk_signalled(path):
            log.warning("disk_full", path=str(path), free_bytes=free, threshold_bytes=threshold)
            event_bus.emit(
                DiskFullWarning(
                    source="dispatch.disk_full",
                    disk_path=path,
                    free_bytes=free,
                    threshold_bytes=threshold,
                )
            )

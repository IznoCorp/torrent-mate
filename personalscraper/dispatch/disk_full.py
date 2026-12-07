"""Signal a disk that dropped under its free-space threshold, once per crossing.

The staging disk is read against ``thresholds.min_free_space_staging_gb`` (the
ingest's floor) and each storage disk against ``thresholds.min_free_space_disk_gb``
(the dispatch's floor). The disks already signalled are kept in
``<data_dir>/disk_full_signalled.json``: a disk leaves that list once it reads at
or over its threshold, which re-arms it. Nothing is written on a disk.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.core.json_ttl_cache import atomic_write_json
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.dispatch.disk_scanner import get_disk_configs, get_disk_status
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

log = get_logger("disk_full")

_STATE_FILE: Final = "disk_full_signalled.json"
_GIB: Final = 1024**3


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


def _signalled_paths(state_path: Path) -> set[str]:
    """Return the paths already signalled and not back over their threshold since.

    Args:
        state_path: The state file.

    Returns:
        The paths; empty when the file is absent or cannot be read.
    """
    try:
        return set(json.loads(state_path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return set()
    except (OSError, ValueError, TypeError) as exc:
        log.warning("disk_full_state_unreadable", path=str(state_path), error=str(exc))
        return set()


def signal_full_disks(config: Config, event_bus: EventBus) -> None:
    """Emit :class:`DiskFullWarning` for every disk newly under its threshold.

    An unmounted or unreadable disk is not a full disk: it is neither signalled
    nor re-armed.

    Args:
        config: The loaded configuration.
        event_bus: The process's bus.
    """
    state_path = config.paths.data_dir / _STATE_FILE
    before = _signalled_paths(state_path)
    signalled = set(before)

    for path, free, threshold in _readings(config):
        if free is None:
            continue
        if free >= threshold:
            signalled.discard(str(path))
        elif str(path) not in signalled:
            log.warning("disk_full", path=str(path), free_bytes=free, threshold_bytes=threshold)
            event_bus.emit(
                DiskFullWarning(
                    source="dispatch.disk_full",
                    disk_path=path,
                    free_bytes=free,
                    threshold_bytes=threshold,
                )
            )
            signalled.add(str(path))

    if signalled != before:
        try:
            atomic_write_json(state_path, sorted(signalled))
        except OSError as exc:
            # The next pass signals again: a repeat is better than a silent check.
            log.warning("disk_full_state_unwritable", path=str(state_path), error=str(exc))

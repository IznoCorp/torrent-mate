"""What the index is told of a filed medium's correction, and what it is still owed of it.

The dispatch's maintenance never runs for a correction (it climbs no rung of the staging): its folder alone is told to
the index here. A scan of the library holds the index for as long as it lasts, hours at times, and the correction does
not wait for it: what could not be told is written down, in ``<data_dir>/index-refreshes/``, and the supervisor tells
it once the index is free. The folder on the disk is read again then, never the state it had.

An earlier version only logged what it could not tell: the medium a folder no longer is stayed in the library with no
file. :class:`OwedIndex` ends those too, once for each disk and each start of the supervisor.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final
from uuid import uuid4

from personalscraper.core.sqlite import apply_pragmas, is_mounted, refuse_newer_schema
from personalscraper.core.sqlite.errors import SqliteLockError
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from personalscraper.io_utils import atomic_write_json
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig
    from personalscraper.core.event_bus import EventBus

__all__ = ["OwedIndex", "refresh_corrected", "tell_owed"]

log = get_logger("app.tunnels.corrected_index")

_SUBDIR: Final = "index-refreshes"

#: How many times a refresh the index was free for may fail before it is left to the next scan of the disk.
_ATTEMPTS: Final = 10

_DISKS_SQL: Final = (
    "SELECT id, uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes FROM disk"
)


@dataclass(frozen=True)
class _Owed:
    """One correction the index is to be told of.

    Attributes:
        folder: The library folder before the scrape.
        scraped: The folder after it.
        media_type: ``movie`` or ``tvshow``, as the scrape says it.
        left: The index's rows the folder left, which go once they hold nothing.
        failed: How many times telling it failed, the index being free.
    """

    folder: str
    scraped: str
    media_type: str
    left: tuple[int, ...] = ()
    failed: int = 0


def refresh_corrected(config: Config, folder: Path, scraped: Path, media_type: str, *, event_bus: EventBus) -> None:
    """Tell the index what a filed medium's in-place scrape changed: its identity, its folder, its files.

    The folder is given the row its new NFO names, the new path is scanned again and the old one retired, and a row
    left holding nothing goes. It never raises: what the index could not be told is written down.

    Args:
        config: The configuration.
        folder: The library folder before the scrape.
        scraped: The folder after it.
        media_type: ``movie`` or ``tvshow``, as the scrape says it.
        event_bus: Where the pages that show the library are told to read it again.
    """
    disk = _disk_of(config, folder, scraped)
    if disk is None:
        log.warning("tunnel.correction_index_no_disk", folder=str(scraped))
        return
    owed = _tell(config, disk, _Owed(str(folder), str(scraped), media_type), event_bus)
    if owed is None:
        return
    try:
        directory = config.paths.data_dir / _SUBDIR
        directory.mkdir(parents=True, exist_ok=True)
        atomic_write_json(directory / f"{uuid4().hex}.json", asdict(owed))
    except OSError:  # the disk's next scan catches the index up
        log.error("tunnel.correction_index_refresh_lost", folder=str(scraped), exc_info=True)
        return
    log.info("tunnel.correction_index_refresh_owed", folder=str(scraped))


def tell_owed(config: Config, *, event_bus: EventBus) -> int:
    """Tell the index the corrections it could not be told of: the supervisor asks it at each watch cycle.

    Each is tried once. One it cannot be told yet stays written down; it never raises.

    Args:
        config: The configuration.
        event_bus: Where the pages that show the library are told to read it again.

    Returns:
        How many it was told of.
    """
    told = 0
    for record in sorted((config.paths.data_dir / _SUBDIR).glob("*.json")):
        try:
            owed = _Owed(**json.loads(record.read_text(encoding="utf-8")))
            disk = _disk_of(config, Path(owed.folder), Path(owed.scraped))
        except (OSError, ValueError, TypeError):
            log.warning("tunnel.correction_index_record_unread", record=record.name, exc_info=True)
            continue
        if disk is not None and not is_mounted(str(disk.path)):
            continue  # a folder of an absent disk would read as gone
        still = None if disk is None else _tell(config, disk, owed, event_bus)
        try:
            if still is None or still.failed >= _ATTEMPTS:
                record.unlink(missing_ok=True)
            elif still != owed:
                atomic_write_json(record, asdict(still))
        except OSError:
            log.warning("tunnel.correction_index_record_kept", record=record.name, exc_info=True)
        if still is not None and still.failed >= _ATTEMPTS:  # the disk's next scan catches the index up
            log.error("tunnel.correction_index_refresh_lost", folder=owed.scraped)
        elif still is None:
            told += 1
            log.info("tunnel.correction_index_refresh_told", folder=owed.scraped)
        elif still.failed == owed.failed:
            break  # a scan holds the index: it holds it for the others too
    return told


def _disk_of(config: Config, folder: Path, scraped: Path) -> DiskConfig | None:
    """The disk a corrected folder is on.

    Args:
        config: The configuration.
        folder: The folder before the scrape.
        scraped: The folder after it.

    Returns:
        It; ``None`` when no configured disk holds it.
    """
    return next(
        (disk for disk in config.disks if scraped.is_relative_to(disk.path) or folder.is_relative_to(disk.path)), None
    )


def _tell(config: Config, disk: DiskConfig, owed: _Owed, event_bus: EventBus) -> _Owed | None:
    """Tell the index of one correction, from what the disk holds now, then read the quality of its files.

    Args:
        config: The configuration.
        disk: The disk of the folder.
        owed: The correction.
        event_bus: Where the pages that show the library are told to read it again.

    Returns:
        ``None`` once it is told; else what is still owed, the rows the folder left kept with it.
    """
    from personalscraper.dispatch.post_maintenance import (  # noqa: PLC0415 — the engine loads here
        read_filed_files,
        run_scoped_refresh,
    )
    from personalscraper.indexer.reidentify import retire_emptied, stage_corrected_folder  # noqa: PLC0415 — idem

    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    folder, scraped = Path(owed.folder), Path(owed.scraped)
    kind: Final = "show" if owed.media_type == "tvshow" else "movie"
    staged = False
    try:
        # CORRECTED AGAIN SINCE: the folder has another name now, told on its own; the paths left are retired.
        if scraped.is_dir():
            left = stage_corrected_folder(config, disk, folder, scraped, kind)
            owed = replace(owed, left=tuple(dict.fromkeys((*owed.left, *left))))
        staged = True
    except Exception:  # its files are refreshed all the same, and it is told again
        log.warning("tunnel.correction_index_stage_failed", folder=str(scraped), exc_info=True)
    try:
        paths = list(dict.fromkeys((scraped, folder))) if scraped.is_dir() else [folder]
        try:
            run_scoped_refresh(config, disk.id, paths)
        except ValueError:
            # A NAME IT TOOK AND LOST DURING THE SCAN was never indexed: nothing to retire, and the other is told.
            if len(paths) == 1 or folder.exists():
                raise
            run_scoped_refresh(config, disk.id, [scraped])
        retire_emptied(db_path, owed.left)
    except (SqliteLockError, sqlite3.OperationalError) as exc:
        log.info("tunnel.correction_index_held", folder=str(scraped), error=str(exc))
        return owed
    except Exception:
        log.warning("tunnel.correction_index_refresh_failed", folder=str(scraped), exc_info=True)
        return replace(owed, failed=owed.failed + 1)
    if not staged:
        return replace(owed, failed=owed.failed + 1)
    read_filed_files(config, {disk.id: {scraped}}, event_bus=event_bus)
    return None


class OwedIndex:
    """What the supervisor tells the index at each watch cycle."""

    def __init__(self, config: Config, event_bus: EventBus) -> None:
        """Keep what telling it takes.

        Args:
            config: The configuration.
            event_bus: Where the pages that show the library are told to read it again.
        """
        self._config = config
        self._event_bus = event_bus
        #: The disks looked at since the start, by label: each item's folder is asked of its disk only once.
        self._looked: set[str] = set()

    def tell(self) -> None:
        """Tell the index the corrections it is owed, then retire what older ones left; it never raises."""
        tell_owed(self._config, event_bus=self._event_bus)
        waiting = [disk.id for disk in self._config.disks if disk.id not in self._looked]
        if not waiting:
            return
        try:
            self._looked |= _retire_moved(self._config, waiting)
        except (SqliteLockError, sqlite3.OperationalError):
            log.debug("tunnel.correction_index_sweep_waits")  # a scan holds the index: the next cycle looks again
        except Exception:
            self._looked.update(waiting)  # what fails the same way at each cycle is left to the next start
            log.warning("tunnel.correction_index_sweep_failed", exc_info=True)


def _retire_moved(config: Config, labels: list[str]) -> set[str]:
    """Retire the media whose folder became another's, on some disks.

    Args:
        config: The configuration.
        labels: The disks.

    Returns:
        Those that were judged: one that is away is not.

    Raises:
        SqliteLockError: A scan holds the index.
        sqlite3.Error: The index cannot be read or written.
    """
    from personalscraper.indexer import merkle  # noqa: PLC0415 — the engine loads here
    from personalscraper.indexer.db import indexer_lock  # noqa: PLC0415 — idem
    from personalscraper.indexer.ghost_items import configured_disks, retire_moved_items  # noqa: PLC0415 — idem
    from personalscraper.indexer.schema import DiskRow  # noqa: PLC0415 — idem

    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    if not db_path.exists():
        return set(labels)
    judged: set[str] = set()
    columns = ("id", "uuid", "label", "mount_path", "last_seen_at", "merkle_root", "is_mounted", "unreachable_strikes")
    with indexer_lock(db_path, timeout=0), closing(sqlite3.connect(str(db_path), isolation_level=None)) as conn:
        refuse_newer_schema(conn, MIGRATIONS_DIR)
        apply_pragmas(conn)
        rows = [DiskRow(**dict(zip(columns, row, strict=True))) for row in conn.execute(_DISKS_SQL)]
        known = [disk for disk in configured_disks(rows, config) if disk.label in labels]
        for disk in known:
            if retire_moved_items(conn, disk, merkle.verify_disk_mounted(disk)) is not None:
                judged.add(disk.label)
    return judged | (set(labels) - {disk.label for disk in known})

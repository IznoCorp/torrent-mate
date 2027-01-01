"""What the index is told of a filed medium's correction, and what it is still owed of it.

The dispatch's maintenance never runs for a correction (it climbs no rung of the staging): its folder alone is told to
the index here. A scan of the library holds the index for as long as it lasts, hours at times, and the correction does
not wait for it: what could not be told is written down, in ``<data_dir>/index-refreshes/``, and the supervisor tells
it once the index is free. The folder on the disk is read again then, never the state it had.

An earlier version only logged what it could not tell: the medium a folder no longer is stayed in the library with no
file. :class:`OwedIndex` ends those too, once for each disk and each start of the supervisor.

:class:`OwedIndex` also settles what the filings are owed (:mod:`.filed_index`), and looks after what no filing asks
for: the folders gone from the disks and the files no pass has read, which waited for the weekly jobs.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final
from uuid import uuid4

from personalscraper.app.tunnels import filed_index
from personalscraper.core.sqlite import apply_pragmas, is_mounted, refuse_newer_schema
from personalscraper.core.sqlite.errors import SqliteLockError
from personalscraper.indexer.destructive_journal import OP_MOVE, record_destruction
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from personalscraper.io_utils import atomic_write_json
from personalscraper.logger import get_logger
from personalscraper.run_reaper import pid_alive

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig
    from personalscraper.core.event_bus import EventBus
    from personalscraper.indexer.schema import DiskRow

__all__ = ["OwedIndex", "owe_corrected", "refresh_corrected", "tell_owed"]

log = get_logger("app.tunnels.corrected_index")

_SUBDIR: Final = "index-refreshes"

#: How many times a refresh the index was free for may fail before it is tried again at growing intervals.
_ATTEMPTS: Final = 10

#: The first of these intervals, which each failure doubles, and the longest.
_FIRST_WAIT_S: Final = 60.0
_LONGEST_WAIT_S: Final = 86_400.0

#: How long a process may be telling one: past that, its number may be another process's.
_TOLD_WITHIN_S: Final = 3600.0

#: How often the folders gone and the changes still waiting are looked at.
_LOOK_S: Final = 3600.0

#: How often the files no pass has read are read, once none was left.
_READ_S: Final = 86_400.0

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
        left: The index's rows the folder had, which go once they hold nothing, save the one it has now.
        failed: How many times telling it failed, the index being free.
        pid: The worker that is telling it, ``0`` once it left it to the supervisor.
        since: When it was first written down (epoch seconds); ``0`` where an earlier version wrote it.
        next_at: When the supervisor may try it again (epoch seconds).
    """

    folder: str
    scraped: str
    media_type: str
    left: tuple[int, ...] = ()
    failed: int = 0
    pid: int = 0
    since: float = 0.0
    next_at: float = 0.0


def refresh_corrected(
    config: Config,
    folder: Path,
    scraped: Path,
    media_type: str,
    *,
    event_bus: EventBus,
    registry: ProviderRegistry | None = None,
) -> None:
    """Tell the index what a filed medium's in-place scrape changed: its identity, its folder, its files.

    The folder is given the row its new NFO names, the new path is scanned again and the old one retired, and a row
    left holding nothing goes. It never raises: what the index could not be told is written down.

    IT IS WRITTEN DOWN BEFORE THE INDEX IS TOUCHED, and forgotten once told: a worker stopped or killed at any moment
    leaves the supervisor all it takes, the rows to retire included.

    Args:
        config: The configuration.
        folder: The library folder before the scrape.
        scraped: The folder after it.
        media_type: ``movie`` or ``tvshow``, as the scrape says it.
        event_bus: Where the pages that show the library are told to read it again.
        registry: The metadata providers a corrected show's catalogue is asked of; ``None`` leaves it to the daily
            refresh.
    """
    disk = _disk_of(config, folder, scraped)
    if disk is None:
        log.warning("tunnel.correction_index_no_disk", folder=str(scraped))
        return
    record = _new_record(config)
    said = _Owed(str(folder), str(scraped), media_type, pid=os.getpid(), since=time.time())

    def keep(owed: _Owed) -> None:
        """Write down what is owed now.

        Args:
            owed: It.
        """
        nonlocal said
        said = owed
        _write_owed(record, owed)

    keep(said)
    try:
        left = _tell(config, disk, said, event_bus, keep, registry)
    except BaseException:  # the worker is stopped, and nobody may relaunch the correction
        keep(replace(said, pid=0))
        raise
    if left is not None:
        keep(replace(left, pid=0))
        log.info("tunnel.correction_index_refresh_owed", folder=left.scraped)
        return
    try:
        record.unlink(missing_ok=True)
    except OSError:  # told once more, by the supervisor
        log.warning("tunnel.correction_index_record_kept", record=record.name, exc_info=True)


def owe_corrected(config: Config, folder: Path, scraped: Path, media_type: str) -> None:
    """Write down what the index is to be told of a correction, for the supervisor to tell; it never raises.

    Args:
        config: The configuration.
        folder: The library folder before the scrape.
        scraped: The folder after it.
        media_type: ``movie`` or ``tvshow``.
    """
    _write_owed(_new_record(config), _Owed(str(folder), str(scraped), media_type, since=time.time()))
    log.info("tunnel.correction_index_refresh_owed", folder=str(scraped))


def _new_record(config: Config) -> Path:
    """Where one correction is written down.

    Args:
        config: The configuration.

    Returns:
        A path nothing is at.
    """
    return config.paths.data_dir / _SUBDIR / f"{uuid4().hex}.json"


def _write_owed(record: Path, owed: _Owed) -> None:
    """Write down one correction the index is owed; a failure is logged.

    Args:
        record: Where.
        owed: The correction.
    """
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(record, asdict(owed))
    except OSError:  # the disk's next scan catches the index up
        log.error("tunnel.correction_index_refresh_lost", folder=owed.scraped, exc_info=True)


def _to_tell(record: Path) -> _Owed | None:
    """Read one correction written down.

    Args:
        record: Where.

    Returns:
        It; ``None`` when it is not to be told now: a worker is telling it, or has just told it, or it cannot be read.
    """
    try:
        said = _Owed(**json.loads(record.read_text(encoding="utf-8")))
        # A TUPLE AGAIN: a list equals none, and a record written again at each cycle never read as overdue.
        owed = replace(said, left=tuple(said.left))
        told_since = record.stat().st_mtime
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError):
        log.warning("tunnel.correction_index_record_unread", record=record.name, exc_info=True)
        return None
    telling = owed.pid and pid_alive(owed.pid) and time.time() < told_since + _TOLD_WITHIN_S
    return None if telling else owed


def tell_owed(
    config: Config, *, event_bus: EventBus, now: float | None = None, registry: ProviderRegistry | None = None
) -> int:
    """Tell the index the corrections it could not be told of: the supervisor asks it at each watch cycle.

    Each is tried once, save those a worker is telling. One it cannot be told yet stays written down; it never raises.
    NONE IS GIVEN UP: after ten failures it waits longer after each. What names the rows to retire is its record alone.

    Args:
        config: The configuration.
        event_bus: Where the pages that show the library are told to read it again.
        now: The time (epoch seconds); the clock when ``None``.
        registry: The metadata providers a corrected show's catalogue is asked of.

    Returns:
        How many it was told of.
    """
    at = time.time() if now is None else now
    told = 0
    for record in sorted((config.paths.data_dir / _SUBDIR).glob("*.json")):
        owed = _to_tell(record)
        if owed is None or owed.next_at > at:
            continue
        disk = _disk_of(config, Path(owed.folder), Path(owed.scraped))
        if disk is not None and not is_mounted(str(disk.path)):
            continue  # a folder of an absent disk would read as gone
        still = None if disk is None else _tell(config, disk, owed, event_bus, partial(_write_owed, record), registry)
        if still is not None and still.failed >= _ATTEMPTS and still.failed > owed.failed:
            wait = min(_FIRST_WAIT_S * 2 ** (still.failed - _ATTEMPTS), _LONGEST_WAIT_S)
            still = replace(still, next_at=at + wait)
            log.error("tunnel.correction_index_refresh_failing", folder=owed.scraped, next_in_s=int(wait))
        try:
            if still is None:
                record.unlink(missing_ok=True)
            elif still != owed:
                atomic_write_json(record, asdict(still))
        except OSError:
            log.warning("tunnel.correction_index_record_kept", record=record.name, exc_info=True)
        if still is None:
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


def _tell(
    config: Config,
    disk: DiskConfig,
    owed: _Owed,
    event_bus: EventBus,
    keep: Callable[[_Owed], None],
    registry: ProviderRegistry | None,
) -> _Owed | None:
    """Tell the index of one correction, from what the disk holds now, then read the quality of its files.

    Args:
        config: The configuration.
        disk: The disk of the folder.
        owed: The correction.
        event_bus: Where the pages that show the library are told to read it again.
        keep: Writes down the rows to retire, before the index forgets whose the folder was.
        registry: The metadata providers a corrected show's catalogue is asked of, or ``None``.

    Returns:
        ``None`` once it is told; else what is still owed, the rows the folder left kept with it.
    """
    from personalscraper.dispatch.post_maintenance import (  # noqa: PLC0415 — the engine loads here
        read_filed_files,
        run_scoped_refresh,
    )
    from personalscraper.indexer.reidentify import (  # noqa: PLC0415 — idem
        owners_of,
        retire_emptied,
        stage_corrected_folder,
    )

    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    folder, scraped = Path(owed.folder), Path(owed.scraped)
    kind: Final = "show" if owed.media_type == "tvshow" else "movie"
    staged, leaving = False, owed.left
    try:
        # CORRECTED AGAIN SINCE: the folder has another name now, told on its own; the paths left are retired.
        if scraped.is_dir():
            left = tuple(dict.fromkeys((*owed.left, *owners_of(config, folder, scraped))))
            if left != owed.left:
                owed = replace(owed, left=left)
                keep(owed)
            row = stage_corrected_folder(config, disk, folder, scraped, kind, left=owed.left)
            # Without a row of its own the folder left none.
            leaving = () if row is None else tuple(one for one in owed.left if one != row)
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
        if staged:
            retire_emptied(db_path, leaving)
    except (SqliteLockError, sqlite3.OperationalError) as exc:
        log.info("tunnel.correction_index_held", folder=str(scraped), error=str(exc))
        return owed
    except Exception:
        log.warning("tunnel.correction_index_refresh_failed", folder=str(scraped), exc_info=True)
        return replace(owed, failed=owed.failed + 1)
    if not staged:
        return replace(owed, failed=owed.failed + 1)
    _say_renamed(config, folder, scraped)
    # NOW, not once its files are read: that takes minutes, and says nothing when none was left to read.
    event_bus.emit(LibraryEpisodesCorrected(source="app.tunnels.corrected_index", files=1))
    _fill_catalogue(config, registry, kind, disk.id, scraped, event_bus)
    read_filed_files(config, {disk.id: {scraped}}, event_bus=event_bus)
    return None


def _fill_catalogue(
    config: Config, registry: ProviderRegistry | None, kind: str, disk_id: str, scraped: Path, event_bus: EventBus
) -> None:
    """Read the catalogue of the show a correction just named, as a filing does; it never raises.

    Without it a show never catalogued under its new id has no aired count until the daily refresh.

    Args:
        config: The configuration.
        registry: The metadata providers; ``None`` reads nothing.
        kind: ``"movie"`` or ``"show"``; a film has no catalogue.
        disk_id: The disk of the folder.
        scraped: The corrected folder, whose show is read first.
        event_bus: Where the pages that show the library are told to read it again.
    """
    if registry is None or kind != "show":
        return
    from personalscraper.app.jobs import catalogue  # noqa: PLC0415 — the engine loads here
    from personalscraper.dispatch.dispatcher import DispatchResult  # noqa: PLC0415 — idem

    filed = DispatchResult(source=scraped, destination=scraped, disk=disk_id, action="moved")
    report = catalogue.fill_after_dispatch(config, registry, [filed], dry_run=False)
    if report is not None and report.refreshed:
        event_bus.emit(LibraryEpisodesCorrected(source="app.tunnels.corrected_index", files=report.refreshed))


def _say_renamed(config: Config, folder: Path, scraped: Path) -> None:
    """Write in the journal that a correction renamed its folder, once the index is told of it.

    « RECENT » FOLLOWS A FOLDER BY ITS NAME: without this line, when it was last completed is lost with its old one.

    Args:
        config: The configuration.
        folder: The folder before the scrape.
        scraped: The folder after it; nothing is written where it kept its name, or has another one since.
    """
    if scraped != folder and scraped.is_dir():
        record_destruction(config.app_db_path, op=OP_MOVE, path=folder, actor="scrape", detail=f"{folder} -> {scraped}")


class OwedIndex:
    """What the supervisor tells the index at each watch cycle."""

    def __init__(
        self,
        config: Config,
        event_bus: EventBus,
        *,
        registry: ProviderRegistry | None = None,
        reconcile: Callable[[], bool] | None = None,
        filing: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Keep what telling it takes.

        Args:
            config: The configuration.
            event_bus: Where the pages that show the library are told to read it again.
            registry: The metadata providers a filed or corrected show's catalogue is asked of.
            reconcile: Closes the acquisitions the library now answers.
            filing: Whether something files or writes the library now: no unread file is opened beside it.
            clock: The epoch clock.
        """
        self._registry = registry
        self._reconcile = reconcile
        self._filing = filing
        self._clock = clock
        self._look_at = 0.0
        self._read_at = 0.0
        self._config = config
        self._event_bus = event_bus
        #: The disks looked at since the start, by label: each item's folder is asked of its disk only once.
        self._looked: set[str] = set()

    def tell(self) -> None:
        """Tell the index what it is owed, then look after what no one asks for; it never raises."""
        tell_owed(self._config, event_bus=self._event_bus, now=self._clock(), registry=self._registry)
        filed_index.settle_owed(
            self._config,
            event_bus=self._event_bus,
            registry=self._registry,
            reconcile=self._reconcile,
            now=self._clock(),
        )
        self._retire_older()
        self._look_after()

    def _look_after(self) -> None:
        """Settle the folders gone and the changes that waited, each hour; read the unread files, each day.

        A pass its budget stopped is followed by another at the next hour, until none is left.
        """
        now = self._clock()
        if now >= self._look_at:
            self._look_at = now + _LOOK_S
            try:
                _settle_gone(self._config, self._event_bus)
            except (SqliteLockError, sqlite3.OperationalError):
                self._look_at = now  # a scan holds the index: the next cycle looks again
            except Exception:
                log.warning("tunnel.index_look_failed", exc_info=True)
        if now >= self._read_at and not self._filing():
            from personalscraper.dispatch.post_maintenance import read_unread_files  # noqa: PLC0415 — the engine loads

            self._read_at = now + _READ_S
            try:
                if read_unread_files(self._config, event_bus=self._event_bus):
                    self._read_at = now + _LOOK_S
            except Exception:
                self._read_at = now + _LOOK_S
                log.warning("tunnel.unread_files_failed", exc_info=True)

    def _retire_older(self) -> None:
        """Retire the media whose folder became another's before corrections were written down."""
        waiting = [disk.id for disk in self._config.disks if disk.id not in self._looked]
        if not waiting:
            return
        try:
            self._looked |= _retire_moved(self._config, waiting, self._event_bus)
        except (SqliteLockError, sqlite3.OperationalError):
            log.debug("tunnel.correction_index_sweep_waits")  # a scan holds the index: the next cycle looks again
        except Exception:
            self._looked.update(waiting)  # what fails the same way at each cycle is left to the next start
            log.warning("tunnel.correction_index_sweep_failed", exc_info=True)


def _disk_rows(conn: sqlite3.Connection) -> list[DiskRow]:
    """Read the disks the index knows.

    Args:
        conn: The index.

    Returns:
        Their rows.
    """
    from personalscraper.indexer.schema import DiskRow  # noqa: PLC0415 — the engine loads here

    columns = ("id", "uuid", "label", "mount_path", "last_seen_at", "merkle_root", "is_mounted", "unreachable_strikes")
    return [DiskRow(**dict(zip(columns, row, strict=True))) for row in conn.execute(_DISKS_SQL)]


def _settle_gone(config: Config, event_bus: EventBus) -> None:
    """Take out of the index the folders gone that hold no live file, then apply the changes that waited.

    A deletion or a correction leaves a folder's row, which only a full scan took out: ``library-doctor`` counted it
    missing until then. A disk with more media gone than the ghost cap keeps its folders, as after that scan.

    Args:
        config: The configuration.
        event_bus: Where the pages that show the library are told to read it again.

    Raises:
        SqliteLockError: A scan holds the index.
        sqlite3.Error: The index cannot be read or written.
    """
    from personalscraper.dispatch.post_maintenance import drain_and_tell  # noqa: PLC0415 — the engine loads here
    from personalscraper.indexer import merkle  # noqa: PLC0415 — idem
    from personalscraper.indexer.db import indexer_lock  # noqa: PLC0415 — idem
    from personalscraper.indexer.ghost_items import configured_disks, retire_ghost_items  # noqa: PLC0415 — idem
    from personalscraper.indexer.repair import settle_gone_folders  # noqa: PLC0415 — idem

    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    if not db_path.exists():
        return
    with indexer_lock(db_path, timeout=0), closing(sqlite3.connect(str(db_path), isolation_level=None)) as conn:
        refuse_newer_schema(conn, MIGRATIONS_DIR)
        apply_pragmas(conn)
        for disk in configured_disks(_disk_rows(conn), config):
            if not settle_gone_folders(conn, disk, dry_run=True):
                continue
            if not retire_ghost_items(conn, disk, merkle.verify_disk_mounted(disk), dry_run=True).capped:
                settle_gone_folders(conn, disk)
    drain_and_tell(config, event_bus)


def _retire_moved(config: Config, labels: list[str], event_bus: EventBus) -> set[str]:
    """Retire the media whose folder became another's, on some disks.

    Args:
        config: The configuration.
        labels: The disks.
        event_bus: Where the pages that show the library are told to read it again.

    Returns:
        Those that were judged: one that is away is not.

    Raises:
        SqliteLockError: A scan holds the index.
        sqlite3.Error: The index cannot be read or written.
    """
    from personalscraper.indexer import merkle  # noqa: PLC0415 — the engine loads here
    from personalscraper.indexer.db import indexer_lock  # noqa: PLC0415 — idem
    from personalscraper.indexer.ghost_items import configured_disks, retire_moved_items  # noqa: PLC0415 — idem

    db_path = config.indexer.db_path
    assert db_path is not None  # resolved by the config loader
    if not db_path.exists():
        return set(labels)
    judged: set[str] = set()
    retired = 0
    with indexer_lock(db_path, timeout=0), closing(sqlite3.connect(str(db_path), isolation_level=None)) as conn:
        refuse_newer_schema(conn, MIGRATIONS_DIR)
        apply_pragmas(conn)
        rows = _disk_rows(conn)
        known = [disk for disk in configured_disks(rows, config) if disk.label in labels]
        for disk in known:
            moved = retire_moved_items(conn, disk, merkle.verify_disk_mounted(disk))
            if moved is not None:
                judged.add(disk.label)
                retired += moved
    if retired:
        event_bus.emit(LibraryEpisodesCorrected(source="app.tunnels.corrected_index", files=retired))
    return judged | (set(labels) - {disk.label for disk in known})

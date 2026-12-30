"""What the library is told of a filing, and what it is still owed of it.

A filing is done once its files are moved; the library page is right once four more things are: the index knows the
folder (:data:`INDEX`), its show has its catalogue (:data:`CATALOGUE`), the acquisition it answers is closed
(:data:`ACQUISITION`), and its files' quality is read (:data:`QUALITY`). A scan that holds the index, a provider that
does not answer or a worker that is killed cost one or all of them, and the page stayed stale until the weekly jobs.

What a filing owes is written down in ``<data_dir>/filed-refreshes/`` before its copy begins (:func:`owing_filings`),
one file a folder, and each part leaves it once done. It is its process's own while that process lives: whatever cuts it
short, a kill during the move as an error after it, the supervisor takes the record up. It tries what is left again, at
growing intervals and also after a restart. After :data:`ATTEMPTS` failures it goes on once a day; ``library-doctor``
counts what waits for more than a day.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final
from uuid import uuid4

from personalscraper.core.listed_absent import listed_absent
from personalscraper.core.sqlite import is_mounted
from personalscraper.core.sqlite.errors import SqliteLockError
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.io_utils import atomic_write_json
from personalscraper.logger import get_logger
from personalscraper.run_reaper import pid_alive

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus
    from personalscraper.dispatch._types import DispatchResult

__all__ = ["OVERDUE_S", "owe_again", "overdue", "owing_filings", "settle_filing", "settle_owed"]

log = get_logger("app.tunnels.filed_index")

INDEX: Final = "index"
CATALOGUE: Final = "catalogue"
ACQUISITION: Final = "acquisition"
QUALITY: Final = "quality"

#: The parts, in the order they run: each of the others reads what the index holds.
PARTS: Final = (INDEX, CATALOGUE, ACQUISITION, QUALITY)

_SUBDIR: Final = "filed-refreshes"

#: The corrections the index is owed (:mod:`.corrected_index`), counted with the filings.
_CORRECTIONS_SUBDIR: Final = "index-refreshes"

#: How many failures, over about a day, before a filing is tried once a day only.
ATTEMPTS: Final = 12

_FIRST_WAIT_S: Final = 60.0
_LONGEST_WAIT_S: Final = 6 * 3600.0
_DAILY_S: Final = 86_400.0

#: How long a filing cut short whose folder is not there is waited for: the crash recovery may put it back.
_ABSENT_WAIT_S: Final = 3600.0

#: How long what is owed waits before it is counted as a problem.
OVERDUE_S: Final = 86_400.0


@dataclass(frozen=True)
class _Owed:
    """What the library is owed of one filed folder.

    Attributes:
        disk: The label of the disk.
        folder: The media folder filed into.
        parts: The parts left to do.
        filed_at: When it was filed (epoch seconds).
        next_at: When the supervisor may try it.
        failed: How many times the supervisor failed at it, the index being free.
        pid: The process that files it, ``0`` once it left it to the supervisor.
        filed: Whether it is known to be filed; ``False`` from before its copy until the dispatch said so.
    """

    disk: str
    folder: str
    parts: tuple[str, ...]
    filed_at: float
    next_at: float
    failed: int = 0
    pid: int = 0
    filed: bool = True


class _IndexHeld(Exception):
    """A scan holds the index: nothing was tried."""


def _refreshes(config: Config, no_post_maintenance: bool) -> bool:
    """Whether the index is refreshed after a filing.

    Args:
        config: The configuration.
        no_post_maintenance: The person asked for none.

    Returns:
        Whether it is.
    """
    return not no_post_maintenance and bool(config.indexer.post_dispatch_maintenance.enabled)


@contextmanager
def owing_filings(config: Config, *, no_post_maintenance: bool = False) -> Iterator[None]:
    """Write down what each filing of the block will owe before its copy, and leave to the supervisor what stays.

    The block holds the dispatch and its :func:`settle_filing`: whatever ends it, no filing is forgotten.

    Args:
        config: The configuration.
        no_post_maintenance: The person asked for no refresh of the index: nothing is owed then.

    Yields:
        Once, the filings being listened to.
    """
    from personalscraper.dispatch.filing_signal import listening_for_filing_begins  # noqa: PLC0415 — idem

    begun: list[Path] = []

    def begins(disk: str, folder: Path) -> None:
        for former, _ in _records_of(config.paths.data_dir, folder):
            _keep(former, None)  # this filing owes all of it again
        now = time.time()
        begun.append(_new_record(config))
        _keep(begun[-1], _Owed(disk, str(folder), PARTS, now, now, pid=os.getpid(), filed=False))

    if not _refreshes(config, no_post_maintenance):
        yield
        return
    try:
        with listening_for_filing_begins(begins):
            yield
    finally:
        for record in begun:
            owed = _read(record) if record.exists() else None
            if owed is not None and owed.pid:
                _keep(record, replace(owed, pid=0))
                log.warning("tunnel.filing_cut_short", folder=owed.folder, filed=owed.filed)


def owe_again(config: Config, folder: Path) -> None:
    """Have the supervisor tell the library a filed folder at its next cycle: a tunnel resumed past its filing.

    Whatever stopped the tunnel may have stopped what follows the filing, whether its record says so or not.

    Args:
        config: The configuration.
        folder: The media folder filed into.
    """
    if not _refreshes(config, no_post_maintenance=False):
        return
    now = time.time()
    held = _records_of(config.paths.data_dir, folder)
    for record, owed in held:
        _keep(record, replace(owed, pid=0, filed=True, next_at=now))
    if held:
        return
    disk = next((one for one in config.disks if folder.is_relative_to(one.path)), None)
    if disk is None:
        log.error("tunnel.filing_of_no_disk", folder=str(folder))
        return
    _keep(_new_record(config), _Owed(disk.id, str(folder), PARTS, now, now))


def settle_filing(
    config: Config,
    results: list[DispatchResult],
    *,
    event_bus: EventBus,
    registry: ProviderRegistry,
    reconcile: Callable[[], bool] | None,
    dry_run: bool = False,
    no_post_maintenance: bool = False,
) -> None:
    """Tell the library what a dispatch filed; it never raises: what could not be done is owed.

    One part failing costs none of the others. All are owed again when the index was not refreshed, since they read it.

    Args:
        config: The configuration.
        results: What the dispatch did.
        event_bus: The process's bus.
        registry: The metadata providers.
        reconcile: Closes the acquisitions the library now answers; ``None`` without an acquisition store.
        dry_run: A preview writes nothing.
        no_post_maintenance: The person asked for no refresh of the index: nothing is owed then.
    """
    from personalscraper.app.jobs import catalogue  # noqa: PLC0415 — the engine loads here
    from personalscraper.dispatch import post_maintenance  # noqa: PLC0415 — idem

    refreshes = _refreshes(config, no_post_maintenance)
    destinations = post_maintenance.collect_touched_destinations(results)
    records = _write_down(config, destinations) if refreshes and not dry_run else []

    def _index() -> bool:
        return post_maintenance.maybe_run_post_dispatch_maintenance(
            config, results, dry_run=dry_run, event_bus=event_bus, no_post_maintenance=no_post_maintenance
        )

    def _catalogue() -> bool:
        return _filled(catalogue.fill_after_dispatch(config, registry, results, dry_run=dry_run), event_bus)

    def _quality() -> bool:
        # Last: nothing waits on the quality of what was filed.
        return dry_run or not refreshes or post_maintenance.read_filed_files(config, destinations, event_bus=event_bus)

    steps = {INDEX: _index, CATALOGUE: _catalogue, ACQUISITION: reconcile, QUALITY: _quality}
    left = [part for part in PARTS if not _done(part, steps[part], destinations)]
    if INDEX in left:
        left = list(PARTS)
    for record, owed in records:
        _keep(record, replace(owed, parts=tuple(left), next_at=time.time() + _FIRST_WAIT_S, pid=0) if left else None)
    if left and records:
        log.warning("tunnel.filing_owed", folders=[owed.folder for _, owed in records], parts=left)


def settle_owed(
    config: Config,
    *,
    event_bus: EventBus,
    registry: ProviderRegistry | None,
    reconcile: Callable[[], bool] | None,
    now: float | None = None,
) -> int:
    """Try again what the library is owed of the filings: the supervisor asks it at each watch cycle.

    One folder at a time, and that folder alone: a whole disk is never scanned here. It never raises.

    Args:
        config: The configuration.
        event_bus: Where the pages that show the library are told to read it again.
        registry: The metadata providers; ``None`` leaves the catalogue to its daily job.
        reconcile: Closes the acquisitions the library now answers; ``None`` without an acquisition store.
        now: The time (epoch seconds); the clock when ``None``.

    Returns:
        How many filings have nothing left to do.
    """
    at = time.time() if now is None else now
    settled = 0
    for record in sorted((config.paths.data_dir / _SUBDIR).glob("*.json")):
        owed = _read(record)
        if owed is None or owed.next_at > at:
            continue
        # Its process has it, however long its copy lasts. Past a day the number may be another process's.
        if owed.pid and pid_alive(owed.pid) and at < owed.filed_at + OVERDUE_S:
            continue
        disk = next((one for one in config.disks if one.id == owed.disk), None)
        if disk is not None and not is_mounted(str(disk.path)):
            continue  # a folder of an absent disk would read as gone
        if disk is None or listed_absent(Path(owed.folder), Path(disk.path)):
            if disk is not None and not owed.filed and at < owed.filed_at + OVERDUE_S:
                _keep(record, replace(owed, pid=0, next_at=at + _ABSENT_WAIT_S))
                continue
            _keep(record, None)  # never filed, deleted, or renamed since: what did it told the index
            settled += 1
            continue
        try:
            left = _try_again(config, owed, event_bus, registry, reconcile)
        except _IndexHeld:
            break  # it holds it for the others too
        if not left:
            _keep(record, None)
            settled += 1
            log.info("tunnel.filing_settled", folder=owed.folder)
            continue
        failed = owed.failed + 1
        if failed >= ATTEMPTS and left == (CATALOGUE,):
            _keep(record, None)  # the daily refresh of the catalogue asks for the show first
            log.warning("tunnel.filing_catalogue_left_to_the_daily_job", folder=owed.folder)
            continue
        wait = _DAILY_S if failed >= ATTEMPTS else min(_FIRST_WAIT_S * 2**failed, _LONGEST_WAIT_S)
        _keep(record, replace(owed, parts=left, failed=failed, next_at=at + wait, pid=0, filed=True))
        say = log.error if failed >= ATTEMPTS else log.warning
        say("tunnel.filing_still_owed", folder=owed.folder, parts=left, failed=failed, next_in_s=int(wait))
    return settled


def overdue(data_dir: Path, now: float) -> list[str]:
    """The folders the library has been owed something of for more than a day.

    Args:
        data_dir: The environment's data directory.
        now: The time (epoch seconds).

    Returns:
        Their names, or the record's own name when it cannot be read. Empty without any record.
    """
    found: list[str] = []
    for record in sorted((data_dir / _SUBDIR).glob("*.json")):
        owed = _read(record)
        if owed is None:
            found.append(record.name)
        elif owed.filed_at < now - OVERDUE_S:
            found.append(Path(owed.folder).name)
    for record in sorted((data_dir / _CORRECTIONS_SUBDIR).glob("*.json")):
        try:
            said = json.loads(record.read_text(encoding="utf-8"))
            # ITS OWN DATE: each failure writes it again, and its file's never read as overdue.
            if (said.get("since") or record.stat().st_mtime) < now - OVERDUE_S:
                found.append(Path(said["scraped"]).name)
        except FileNotFoundError:
            continue  # told meanwhile
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            found.append(record.name)
    return found


def _try_again(
    config: Config,
    owed: _Owed,
    event_bus: EventBus,
    registry: ProviderRegistry | None,
    reconcile: Callable[[], bool] | None,
) -> tuple[str, ...]:
    """Do what is left of one filing, its folder alone.

    Args:
        config: The configuration.
        owed: What is owed.
        event_bus: The process's bus.
        registry: The metadata providers.
        reconcile: Closes the acquisitions the library now answers.

    Returns:
        The parts still to do.

    Raises:
        _IndexHeld: A scan holds the index.
    """
    from personalscraper.app.jobs import catalogue  # noqa: PLC0415 — the engine loads here
    from personalscraper.dispatch import post_maintenance  # noqa: PLC0415 — idem
    from personalscraper.dispatch.dispatcher import DispatchResult  # noqa: PLC0415 — idem

    folder = Path(owed.folder)
    destinations = {owed.disk: {folder}}

    def _catalogue() -> bool:
        if registry is None:
            return True
        filed = DispatchResult(source=folder, destination=folder, disk=owed.disk, action="moved")
        return _filled(catalogue.fill_after_dispatch(config, registry, [filed], dry_run=False), event_bus)

    steps: dict[str, Callable[[], bool] | None] = {
        INDEX: lambda: _index_folder(config, owed.disk, folder, event_bus),
        CATALOGUE: _catalogue,
        ACQUISITION: reconcile,
        QUALITY: lambda: post_maintenance.read_filed_files(config, destinations, event_bus=event_bus),
    }
    left: list[str] = []
    for part in PARTS:
        if part in owed.parts and (INDEX in left or not _done(part, steps[part], destinations)):
            left.append(part)
    return tuple(left)


def _index_folder(config: Config, label: str, folder: Path, event_bus: EventBus) -> bool:
    """Tell the index one folder: the medium it is, then its files.

    Args:
        config: The configuration.
        label: The label of its disk.
        folder: The media folder.
        event_bus: Where the pages that show the library are told to read it again.

    Returns:
        ``True`` once the index holds all of it.

    Raises:
        _IndexHeld: A scan holds the index.
        Exception: Whatever the refresh raised.
    """
    from personalscraper.dispatch.post_maintenance import drain_outbox, run_scoped_refresh  # noqa: PLC0415
    from personalscraper.indexer.reidentify import stage_unknown_folder  # noqa: PLC0415

    disk = next(one for one in config.disks if one.id == label)
    try:
        stage_unknown_folder(config, disk, folder)
        report = run_scoped_refresh(config, label, [folder])
        drain_outbox(config)
    except (SqliteLockError, sqlite3.OperationalError) as exc:
        if isinstance(exc, SqliteLockError) or "locked" in str(exc).lower():
            log.info("tunnel.filing_index_held", folder=str(folder), error=str(exc))
            raise _IndexHeld from exc
        raise
    event_bus.emit(LibraryEpisodesCorrected(source="app.tunnels.filed_index", files=report.files_scanned))
    return not report.failed_steps and not report.unreadable


def _done(part: str, step: Callable[[], bool] | None, destinations: dict[str, set[Path]]) -> bool:
    """Run one part, whatever it raises.

    Args:
        part: Its name.
        step: What does it; ``None`` when there is nothing to do.
        destinations: The filed folders, for the log.

    Returns:
        Whether it is done.

    Raises:
        _IndexHeld: A scan holds the index.
    """
    if step is None:
        return True
    try:
        return step() is not False
    except _IndexHeld:
        raise
    except Exception:
        folders = sorted(str(folder) for paths in destinations.values() for folder in paths)
        log.warning("tunnel.after_filing_failed", part=part, folders=folders, exc_info=True)
        return False


def _filled(report: object, event_bus: EventBus) -> bool:
    """Whether a catalogue fill left no show without its catalogue; the pages that count what misses are told of it.

    Args:
        report: What it answered; ``None`` when it had nothing to fill.
        event_bus: Where the pages that show the library are told to read it again.

    Returns:
        ``False`` when a provider failed or shows remain.
    """
    from personalscraper.acquire.catalogue import CatalogueRefreshReport  # noqa: PLC0415 — the engine loads here

    if not isinstance(report, CatalogueRefreshReport):
        return True
    if report.refreshed:
        event_bus.emit(LibraryEpisodesCorrected(source="app.tunnels.filed_index", files=report.refreshed))
    return not (report.failed or report.remaining)


def _new_record(config: Config) -> Path:
    """Name a new record.

    Args:
        config: The configuration.

    Returns:
        Its path; nothing is written.
    """
    return config.paths.data_dir / _SUBDIR / f"{uuid4().hex}.json"


def _write_down(config: Config, destinations: dict[str, set[Path]]) -> list[tuple[Path, _Owed]]:
    """Write down that each folder is filed, in the record its copy began with when it has one.

    Args:
        config: The configuration.
        destinations: The filed folders per disk.

    Returns:
        The records.
    """
    if not isinstance(config.paths.data_dir, Path):
        return []  # a test's stand-in for the configuration
    now = time.time()
    records: list[tuple[Path, _Owed]] = []
    for disk, folders in sorted(destinations.items()):
        for folder in sorted(folders):
            own = [record for record, owed in _records_of(config.paths.data_dir, folder) if owed.pid == os.getpid()]
            owed = _Owed(disk, str(folder), PARTS, now, now, pid=os.getpid())
            records.append((own[0] if own else _new_record(config), owed))
    for record, owed in records:
        _keep(record, owed)
    return records


def _records_of(data_dir: Path, folder: Path) -> list[tuple[Path, _Owed]]:
    """The records of one folder.

    Args:
        data_dir: The environment's data directory.
        folder: The media folder.

    Returns:
        Each file and what it says.
    """
    read = [(record, _read(record)) for record in sorted((data_dir / _SUBDIR).glob("*.json"))]
    return [(record, owed) for record, owed in read if owed is not None and owed.folder == str(folder)]


def _read(record: Path) -> _Owed | None:
    """Read a record.

    Args:
        record: Its file.

    Returns:
        It; ``None``, logged, when it cannot be read.
    """
    try:
        held = json.loads(record.read_text(encoding="utf-8"))
        return _Owed(**{**held, "parts": tuple(held["parts"])})
    except (OSError, ValueError, TypeError, KeyError):
        log.warning("tunnel.filing_record_unread", record=record.name, exc_info=True)
        return None


def _keep(record: Path, owed: _Owed | None) -> None:
    """Write a record, or remove it once nothing is owed; never raises.

    Args:
        record: Its file.
        owed: What is owed; ``None`` for nothing.
    """
    try:
        if owed is None:
            record.unlink(missing_ok=True)
        else:
            record.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(record, asdict(owed))
    except OSError:
        folder = owed.folder if owed is not None else None
        log.error("tunnel.filing_record_unwritten", record=record.name, folder=folder, exc_info=True)

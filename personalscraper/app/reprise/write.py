"""The plan, written: each line through its carried form, whose answer and refusal end it.

``--apply`` writes v1's stores. The dry run writes private copies of them, deleted on leaving, by the
same code: its counts and reasons are those of the run it announces. ``acquire.db`` is made and
migrated before the plan reads it, and each line is committed on its own, so a run cut short at any
point is simply run again.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import replace
from pathlib import Path
from typing import Final

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.reprise.payloads import Destinations
from personalscraper.app.reprise.plan import End, Line, Plan, Reason, Table, check_start, plan_reprise
from personalscraper.app.reprise.target import StorePaths
from personalscraper.app.store.store import AppStore
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.models.config import Config
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.sqlite import connect_read_only, open_db
from personalscraper.ingest.tracker import tracker_file
from personalscraper.logger import get_logger

log = get_logger("app.reprise")

#: The ends a write is asked for: a line judged left or impossible is never written.
_WRITTEN: Final = frozenset({End.CARRIED, End.ALREADY_THERE})

#: What a carried write's refusal makes of its line. Another refusal is no line's: it ends the run.
_REFUSALS: Final = {
    RefusalCode.REQUEST_INVALID: (End.CANNOT, Reason.INVALID_VALUE),
    RefusalCode.ACQUISITION_NOT_FOUND: (End.CANNOT, Reason.FOLLOW_NOT_CARRIED),
    RefusalCode.FOLLOW_AMBIGUOUS: (End.CANNOT, Reason.FOLLOW_AMBIGUOUS),
    RefusalCode.MEDIA_NOT_FOUND: (End.LEFT, Reason.NOT_IN_NEW_INDEX),
    RefusalCode.MEDIA_AMBIGUOUS: (End.CANNOT, Reason.TITLE_AMBIGUOUS),
}


def _write_line(line: Line, destinations: Destinations) -> Line:
    """Write one line, and end it as its write answers.

    Args:
        line: The line as judged.
        destinations: Where it is written.

    Returns:
        The line with its end.

    Raises:
        AppRefusal: A refusal that is not the line's.
        sqlite3.Error: A store cannot be read or written.
        TrackerUnwritable: The ingest tracker cannot be read or written.
    """
    # A title the plan did not find, or found twice, is still the write's to name.
    if line.write is None or (line.end not in _WRITTEN and line.table is not Table.ENTRY_DATES):
        return line
    try:
        answer = line.write(destinations)
    except AppRefusal as refusal:
        if refusal.code not in _REFUSALS:
            raise
        end, reason = _REFUSALS[refusal.code]
        return replace(line, end=end, reason=reason, differs=False)
    except (ValueError, sqlite3.IntegrityError) as exc:
        log.warning("app.reprise.value_refused", table=line.table.value, label=line.label, error=str(exc))
        return replace(line, end=End.CANNOT, reason=Reason.INVALID_VALUE, differs=False)
    end = End.CARRIED if answer is CarriedAnswer.CARRIED else End.ALREADY_THERE
    # What the judgement said of the line itself stays; « another line » only while it is there.
    kept = line.reason is Reason.TRACKER_REMOVED or (end is End.ALREADY_THERE and line.reason is Reason.DUPLICATE_LINE)
    return replace(line, end=end, reason=line.reason if kept else None, differs=answer is CarriedAnswer.DIFFERS)


def _write(config: Config, plan: Plan, stores: StorePaths) -> Plan:
    """Write a plan's lines, in their order, into the stores named.

    Args:
        config: v1's configuration.
        plan: The plan.
        stores: Where they are written.

    Returns:
        The plan with each line's end.
    """
    acquire = config.acquire.model_copy(update={"db_path": stores.acquire_db})
    app = AppStore(stores.app_db)
    try:
        destinations = Destinations(
            open_acquire=lambda: build_acquire_store(acquire),
            app=app,
            library_db=stores.library_db,
            app_db=stores.app_db,
            tracker=stores.tracker,
        )
        lines = tuple(_write_line(line, destinations) for line in plan.lines)
    finally:
        app.close()
    return replace(plan, lines=lines)


def _migrate(config: Config, path: Path) -> None:
    """Create ``acquire.db`` at *path*, or bring it to the current schema.

    Args:
        config: v1's configuration.
        path: The store.
    """
    with closing(build_acquire_store(config.acquire.model_copy(update={"db_path": path}))) as store:
        store.follow.list_active()  # the store opens, and migrates, on its first read


def _make_store(config: Config, path: Path) -> None:
    """Have v1's ``acquire.db`` whole before anything reads it.

    A store that does not exist is made aside and put in place once whole: several of the first
    migrations cannot be run twice, so a run cut while one is applied in place could not go on.

    Args:
        config: v1's configuration.
        path: v1's ``acquire.db``.
    """
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".reprise-", dir=path.parent) as folder:
            made = Path(folder) / path.name
            _migrate(config, made)
            # A link, not a rename: a store v1's own process made meanwhile is never replaced.
            with suppress(FileExistsError):
                os.link(made, path)
    _migrate(config, path)


def apply_reprise(config: Config, source_dir: Path, *, planner: Callable[..., Plan] = plan_reprise) -> Plan:
    """Carry v0's data folder into v1's stores.

    Args:
        config: v1's configuration.
        source_dir: v0's data folder.
        planner: What judges the lines.

    Returns:
        The plan with each line's end.

    Raises:
        RepriseRefused: The reprise does not start, or v0's files are not readable.
    """
    check_start(config, source_dir)
    stores = StorePaths.of(config)
    _make_store(config, stores.acquire_db)
    written = _write(config, planner(config, source_dir), stores)
    log.info("app.reprise.applied", carried=sum(line.end is End.CARRIED for line in written.lines))
    return written


def _copy_store(store: Path, copy: Path) -> None:
    """Take a whole copy of a v1 store with SQLite's own backup; a store v1 has not made stays absent.

    Args:
        store: The store.
        copy: Where the copy goes.
    """
    if not store.is_file():
        return
    with closing(connect_read_only(store)) as source, closing(open_db(copy)) as target:
        source.backup(target)


def rehearse_reprise(config: Config, source_dir: Path, *, planner: Callable[..., Plan] = plan_reprise) -> Plan:
    """Say what :func:`apply_reprise` would do, by doing it on private copies of v1's stores.

    Args:
        config: v1's configuration.
        source_dir: v0's data folder.
        planner: What judges the lines.

    Returns:
        The plan with each line's end. v1's stores are not written.

    Raises:
        RepriseRefused: The reprise does not start, or v0's files are not readable.
    """
    check_start(config, source_dir)
    real = StorePaths.of(config)
    with tempfile.TemporaryDirectory(prefix="reprise-") as folder:
        copies = StorePaths(
            acquire_db=store_path(Path(folder), StoreName.ACQUIRE),
            library_db=store_path(Path(folder), StoreName.LIBRARY),
            app_db=store_path(Path(folder), StoreName.APP),
            tracker=tracker_file(Path(folder)),
        )
        _copy_store(real.acquire_db, copies.acquire_db)
        _copy_store(real.library_db, copies.library_db)
        _copy_store(real.app_db, copies.app_db)
        if real.tracker.is_file():
            shutil.copyfile(real.tracker, copies.tracker)
        _migrate(config, copies.acquire_db)
        return _write(config, planner(config, source_dir, stores=copies), copies)

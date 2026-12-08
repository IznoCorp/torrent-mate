"""The plan, written: each line through its carried form, whose answer and refusal end it.

``--apply`` writes v1's stores. The dry run writes private copies of them, deleted on leaving, by the
same code: its counts and reasons are those of the run it announces. Each line is committed on its
own, so a run cut short leaves whole lines and is simply run again.
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Final

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.reprise.payloads import Destinations
from personalscraper.app.reprise.plan import End, Line, Plan, Reason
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
    if line.write is None or line.end not in _WRITTEN:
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


def _write(config: Config, plan: Plan, *, acquire_db: Path, library_db: Path, app_db: Path, tracker: Path) -> Plan:
    """Write a plan's lines, in their order, into the stores named.

    Args:
        config: v1's configuration.
        plan: The plan.
        acquire_db: ``acquire.db``.
        library_db: ``library.db``.
        app_db: ``app.db``.
        tracker: The ingest tracker.

    Returns:
        The plan with each line's end.
    """
    acquire = config.acquire.model_copy(update={"db_path": acquire_db})
    app = AppStore(app_db)
    try:
        destinations = Destinations(
            open_acquire=lambda: build_acquire_store(acquire), app=app, library_db=library_db, tracker=tracker
        )
        lines = tuple(_write_line(line, destinations) for line in plan.lines)
    finally:
        app.close()
    return replace(plan, lines=lines)


def _stores(config: Config) -> tuple[Path, Path, Path]:
    """v1's three stores.

    Args:
        config: v1's configuration.

    Returns:
        ``(acquire.db, library.db, app.db)``.
    """
    assert config.acquire.db_path is not None and config.indexer.db_path is not None  # resolved by the loader
    return config.acquire.db_path, config.indexer.db_path, store_path(config.paths.data_dir, StoreName.APP)


def apply_reprise(config: Config, plan: Plan) -> Plan:
    """Write the plan into v1's stores.

    Args:
        config: v1's configuration.
        plan: What :func:`~personalscraper.app.reprise.plan.plan_reprise` judged, just before.

    Returns:
        The plan with each line's end.
    """
    acquire_db, library_db, app_db = _stores(config)
    written = _write(
        config,
        plan,
        acquire_db=acquire_db,
        library_db=library_db,
        app_db=app_db,
        tracker=tracker_file(config.paths.data_dir),
    )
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


def rehearse_reprise(config: Config, plan: Plan) -> Plan:
    """Say what :func:`apply_reprise` would do, by doing it on private copies of v1's stores.

    Args:
        config: v1's configuration.
        plan: What :func:`~personalscraper.app.reprise.plan.plan_reprise` judged, just before.

    Returns:
        The plan with each line's end. v1's stores are not written.
    """
    names = (StoreName.ACQUIRE, StoreName.LIBRARY, StoreName.APP)
    with tempfile.TemporaryDirectory(prefix="reprise-") as folder:
        copies = tuple(store_path(Path(folder), name) for name in names)
        for store, copy in zip(_stores(config), copies, strict=True):
            _copy_store(store, copy)
        tracker = tracker_file(config.paths.data_dir)
        copied_tracker = tracker_file(Path(folder))
        if tracker.is_file():
            shutil.copyfile(tracker, copied_tracker)
        acquire_db, library_db, app_db = copies
        return _write(config, plan, acquire_db=acquire_db, library_db=library_db, app_db=app_db, tracker=copied_tracker)

"""v1 as it stood before the reprise: set aside by each ``--apply``, put back by ``--undo``.

A run cut in the middle is simply run again. This is the other way out, for a run that carried what should
not have been: v1's stores held things before it (the scanned index, the accounts, the catalogue of aired
episodes, which takes days to fill), so throwing them away is no way back.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Final

from personalscraper.app.reprise.plan import check_environment, check_supervisor_stopped, check_workers_stopped
from personalscraper.app.reprise.refusals import Refusal, RepriseRefused
from personalscraper.app.reprise.target import StorePaths, open_target
from personalscraper.conf.models.config import Config
from personalscraper.core.sqlite import connect_read_only, open_db
from personalscraper.io_utils import atomic_write_json
from personalscraper.logger import get_logger

log = get_logger("app.reprise")

#: The folders' names: ``reprise-before-<date>`` in v1's data folder.
ASIDE_PREFIX: Final = "reprise-before-"


def copy_store(store: Path, copy: Path) -> None:
    """Take a whole copy of a store with SQLite's own backup; a store v1 has not made stays absent.

    Args:
        store: The store.
        copy: Where the copy goes; an existing store is replaced whole, for its readers too.
    """
    if not store.is_file():
        return
    with closing(connect_read_only(store)) as source, closing(open_db(copy)) as target:
        source.backup(target)


def _files(paths: StorePaths, folder: Path) -> tuple[tuple[Path, Path], ...]:
    """Each of v1's stores beside its copy.

    Args:
        paths: v1's stores.
        folder: The folder of the copies.

    Returns:
        ``(store, copy)`` pairs.
    """
    return tuple((store, folder / store.name) for store in (paths.acquire_db, paths.library_db, paths.app_db))


def set_aside(config: Config, *, now: datetime) -> Path:
    """Copy v1's stores and ingest tracker before the reprise writes them.

    Args:
        config: v1's configuration.
        now: The instant of the run, which names the folder.

    Returns:
        The folder, readable by its owner alone; it exists only once it is whole.
    """
    paths = StorePaths.of(config)
    folder = config.paths.data_dir / f"{ASIDE_PREFIX}{now:%Y-%m-%dT%H-%M-%S-%f}"
    # Made under another name and renamed: a run cut here leaves no half copy that --undo would take.
    making = Path(tempfile.mkdtemp(prefix=".reprise-", dir=config.paths.data_dir))
    try:
        for store, copy in _files(paths, making):
            copy_store(store, copy)
        if paths.tracker.is_file():
            shutil.copyfile(paths.tracker, making / paths.tracker.name)
        making.rename(folder)
    except BaseException:
        shutil.rmtree(making, ignore_errors=True)
        raise
    return folder


def undo_reprise(config: Config, folder: Path) -> tuple[str, ...]:
    """Put v1's stores and ingest tracker back as a run of the reprise found them.

    What v1 did since is lost: this is for before its supervisor starts. A store the run made is removed.

    Args:
        config: v1's configuration.
        folder: What that run set aside.

    Returns:
        The names of the files put back or removed.

    Raises:
        RepriseRefused: v1's data folder names another environment, v1 is running, or the folder is not
            one a run set aside.
        sqlite3.Error: A store cannot be written; the others are put back by running it again.
    """
    check_environment(config)
    paths = StorePaths.of(config)
    if not folder.name.startswith(ASIDE_PREFIX) or not (folder / paths.app_db.name).is_file():
        # The reprise never starts without app.db: a folder without it is not one of its own.
        raise RepriseRefused(Refusal.NOT_SET_ASIDE, path=str(folder))
    with open_target(paths) as target:
        check_supervisor_stopped(target, time.time())
        check_workers_stopped(config.paths.data_dir, target, time.time())
    put_back: list[str] = []
    for store, copy in _files(paths, folder):
        if copy.is_file():
            copy_store(copy, store)
        elif store.is_file():
            for name in (store.name, f"{store.name}-wal", f"{store.name}-shm"):
                store.with_name(name).unlink(missing_ok=True)
        else:
            continue
        put_back.append(store.name)
    tracker = folder / paths.tracker.name
    if tracker.is_file():
        making = paths.tracker.with_name(f".{paths.tracker.name}.undo")
        shutil.copyfile(tracker, making)
        making.replace(paths.tracker)
        put_back.append(paths.tracker.name)
    elif paths.tracker.is_file():
        atomic_write_json(paths.tracker, {})
        put_back.append(paths.tracker.name)
    log.info("app.reprise.undone", files=len(put_back))
    return tuple(put_back)


__all__ = ["ASIDE_PREFIX", "copy_store", "set_aside", "undo_reprise"]

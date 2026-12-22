"""Going back to v0: what v1 ingested since a date, added to v0's ingest tracker.

Without it v0 would take again every torrent v1 filed. v0's ``ingested_torrents.json`` is the one
file of v0's written, once, after a copy of it left in v1's data folder; an entry v0 holds is kept.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from personalscraper.app.reprise.plan import (
    check_environment,
    check_pipeline_stopped,
    check_supervisor_stopped,
    check_workers_stopped,
)
from personalscraper.app.reprise.source import read_json_object
from personalscraper.app.reprise.target import StorePaths, open_target
from personalscraper.conf.models.config import Config
from personalscraper.ingest.tracker import TRACKER_FILE_NAME, tracker_file
from personalscraper.io_utils import atomic_write_json
from personalscraper.logger import get_logger

log = get_logger("app.reprise")


@dataclass(frozen=True)
class Back:
    """What going back did to v0's tracker.

    Attributes:
        added: The names of the torrents added, sorted.
        already_there: How many v0 held already, left as they were.
        copy: The copy of v0's file taken before it was written, ``None`` when nothing was.
    """

    added: tuple[str, ...]
    already_there: int
    copy: Path | None


def _local(moment: datetime) -> datetime:
    """A moment as the ingest tracker writes one: local time, without a zone.

    Args:
        moment: With a zone, or local already.

    Returns:
        The local time.
    """
    return moment if moment.tzinfo is None else moment.astimezone().replace(tzinfo=None)


def _since(entry: Any, since: datetime) -> bool:
    """Whether an entry was ingested at or after a moment.

    Args:
        entry: A tracker entry.
        since: The moment.

    Returns:
        Whether it was; an entry whose date cannot be read counts, as v0 would ingest it again.
    """
    try:
        date = datetime.fromisoformat(entry["date"])
    except (KeyError, TypeError, ValueError):
        return True
    return _local(date) >= _local(since)


def _name(info_hash: str, entry: Any) -> str:
    """What a person knows an ingested torrent by.

    Args:
        info_hash: Its hash.
        entry: Its tracker entry.

    Returns:
        Its name, else its hash.
    """
    return str(entry.get("name") or info_hash) if isinstance(entry, Mapping) else info_hash


def carry_back(config: Config, source_dir: Path, *, since: datetime, now: datetime) -> Back:
    """Add to v0's ingest tracker the torrents v1 ingested since *since*.

    Args:
        config: v1's configuration.
        source_dir: v0's data folder.
        since: When v1 began to ingest, local time unless it names its zone.
        now: The instant of the run, which names the copy.

    Returns:
        What was added.

    Raises:
        RepriseRefused: v1's data folder names another environment, either version is still
            running, or a tracker cannot be read.
        OSError: The copy or v0's file cannot be written.
    """
    check_environment(config)
    check_pipeline_stopped(source_dir, writes_source=True)
    with open_target(StorePaths.of(config)) as target:
        check_supervisor_stopped(target, time.time())
        check_workers_stopped(config.paths.data_dir, target, time.time())
        # Read once nothing of v1 may add to it.
        ingested = target.ingested
    theirs = tracker_file(source_dir)
    held = read_json_object(theirs)
    asked = {info_hash: entry for info_hash, entry in ingested.items() if _since(entry, since)}
    new = {info_hash: entry for info_hash, entry in asked.items() if info_hash not in held}
    copy = None
    if new:
        copy = config.paths.data_dir / f"reprise-back-{now:%Y-%m-%dT%H-%M-%S}-{TRACKER_FILE_NAME}"
        shutil.copyfile(theirs, copy)
        # One replacement of the file: cut, v0 holds either its old tracker or the whole new one.
        atomic_write_json(theirs, {**held, **new})
    log.info("app.reprise.went_back", added=len(new))
    return Back(
        added=tuple(sorted(_name(info_hash, entry) for info_hash, entry in new.items())),
        already_there=len(asked) - len(new),
        copy=copy,
    )

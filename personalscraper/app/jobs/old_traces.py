"""The ``old-traces`` job: what nobody reads any more leaves by itself, once a day.

Two things, each after 90 days. What a successful pass printed: its line stays in the history, and a failed, cut or
refused pass keeps its text for good. The whole copy a migration made of a store before it ran: the latest of each store
always stays, and none leaves while the previous version may still be put back (``operations.md``, « The way back »).

``personalscraper old-traces`` is the same pass by hand; ``--dry-run`` says what it would remove.
"""

from __future__ import annotations

import re
import stat
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.history.printed_text import PRINTED_KEPT_S
from personalscraper.app.jobs.base import JobBoundary, JobResult
from personalscraper.app.store.store import build_app_store
from personalscraper.conf.loader import resolve_config_path
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.jobs.old_traces")

#: How long the copy made before a migration is kept, in seconds.
COPY_KEPT_S: Final = 90 * 86_400.0

#: What stands while the previous version may be put back, below the home folder: the list of programs kept at the
#: switchover, and the previous version's own configuration. Both leave when the way back is given up.
WAY_BACK: Final = (".pm2/dump.pm2.before-switchover", ".torrentmate/config")


@dataclass(frozen=True)
class OldTraces:
    """What is old enough to leave.

    Attributes:
        texts: How many successful passes have a printed text that old.
        copies: The migrations' copies that leave, oldest version first.
        held_by: What keeps every copy, when the previous version may still be put back.
    """

    texts: int
    copies: tuple[Path, ...]
    held_by: Path | None


def way_back(home: Path, config_dir: Path) -> Path | None:
    """Say what shows that the previous version may still be put back.

    Args:
        home: The home folder.
        config_dir: The configuration in use, which is no previous version's.

    Returns:
        It; ``None`` when nothing does. What cannot be read counts as standing.
    """
    for name in WAY_BACK:
        mark = home / name
        try:
            mark.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return mark
        if mark.resolve() != config_dir.resolve():
            return mark
    return None


def old_copies(config: Config, now: float) -> tuple[Path, ...]:
    """Name the copies made before a migration that are past their time.

    Args:
        config: The configuration, naming the stores and the environment's data folder.
        now: The epoch.

    Returns:
        Them, store by store, the latest of each left out. Only regular files of the exact name a migration gives its
        copy, directly in that folder.

    Raises:
        OSError: The folder cannot be listed.
    """
    folder = config.paths.data_dir
    found: list[Path] = []
    for store in (config.indexer.db_path, config.acquire.db_path, config.app_db_path):
        if store is None or store.parent.resolve() != folder.resolve():
            continue
        named = re.compile(re.escape(store.name) + r"\.pre-migration-([1-9]\d*)\.bak")
        copies = sorted(
            (int(match[1]), path)
            for path in folder.iterdir()
            if (match := named.fullmatch(path.name)) is not None and stat.S_ISREG(path.lstat().st_mode)
        )
        found += [path for _version, path in copies[:-1] if now - path.lstat().st_mtime > COPY_KEPT_S]
    return tuple(found)


def find(config: Config, *, now: float, home: Path | None = None, config_dir: Path | None = None) -> OldTraces:
    """Say what is old enough to leave; nothing is removed.

    Args:
        config: Loaded configuration.
        now: The epoch.
        home: The home folder; ``None`` is the process's.
        config_dir: The folder ``--config`` named; ``None`` when it was not given.

    Returns:
        It.
    """
    held_by = way_back(Path.home() if home is None else home, resolve_config_path(config_dir))
    with closing(build_app_store(config)) as store:
        texts = store.printed_text.old(now - PRINTED_KEPT_S)
    return OldTraces(texts, () if held_by is not None else old_copies(config, now), held_by)


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    step_boundary: JobBoundary | None = None,
    clock: Callable[[], float] = time.time,
    home: Path | None = None,
    config_dir: Path | None = None,
) -> JobResult:
    """Remove what is old enough to leave.

    Args:
        config: Loaded configuration.
        settings: Unused: every job is given them.
        event_bus: Unused: nothing shown changes.
        row: The caller's run row, or ``None``.
        step_boundary: Unused: no context of the engine is opened.
        clock: The epoch clock.
        home: The home folder; ``None`` is the process's.
        config_dir: The folder ``--config`` named; ``None`` when it was not given.

    Returns:
        The figures; code 1 when a copy could not be removed, each named in the log.
    """
    now = clock()
    found = find(config, now=now, home=home, config_dir=config_dir)
    with closing(build_app_store(config)) as store:
        texts = store.printed_text.forget(now - PRINTED_KEPT_S)
    if found.held_by is not None:
        log.info("old_traces.copies_kept", way_back=str(found.held_by))
    removed = 0
    for copy in found.copies:
        try:
            copy.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            log.error("old_traces.copy_not_removed", path=str(copy), error=str(exc))
            continue
        removed += 1
        log.info("old_traces.copy_removed", path=str(copy))
    left = sum(copy.exists() for copy in found.copies)
    counts = {"texts_removed": texts, "copies_removed": removed}
    if left:
        counts["copies_not_removed"] = left
    log.info("old_traces.done", **counts)
    if row is not None:
        row.record_counts(counts)
    return JobResult(1 if left else 0, counts)

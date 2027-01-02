"""The system and maintenance reads (K8 DESIGN § 2.5, § 2.6).

Services, dependencies, errors, disks, index health, locks, journal and schedulers. Every answer is a code
or a figure: the interface words it. The services and the dependencies are what the component watch
(:mod:`personalscraper.app.system.components`) last stored: a read looks at nothing itself. With the engine
down, what it watched is ``unknown`` — never reachable — and only what the web watches stands: the engine's
own state, and the web's (P25 D-4).

``library.db`` is read through the indexer's view and refused (``library.unavailable``) when it cannot
be: zeros would pass for a healthy library. The locks answer without it, their holder then ``unknown``.

The temporary entries a crash left are found by a walk of the staging and the disks, which takes up to
half a minute on the NTFS mounts: it runs in a thread of its own, its result remembered for a minute,
and the read answers ``pending`` until the first walk ends.
"""

from __future__ import annotations

import os
import socket
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from personalscraper.acquire.client_comparison import ComparisonHeld, read_held
from personalscraper.acquire.client_comparison import HeldCause as HeldCause  # the contract's model reads it here
from personalscraper.app.history.reads import RunOutcome, command_of, failed_step, outcome_of
from personalscraper.app.history.run_reader import RunHistoryIndex, RunHistoryReader
from personalscraper.app.library.listing import library_unavailable, open_reader
from personalscraper.app.schedulers.jobs import JOBS, PASS_JOBS, cadence
from personalscraper.app.store.component_repository import ComponentKind
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.acquisition_execution import PASS_COMMANDS
from personalscraper.app.supervisor.hold import Writer
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.job_execution import SCHEDULED_JOBS
from personalscraper.app.supervisor.model import JobKind, MaintenanceJob, RunKind, RunRequest, RunTrigger
from personalscraper.app.system.components import DEPENDENCY_IDS, SUPERVISOR, WEB, service_apps
from personalscraper.app.system.events import ServiceState
from personalscraper.app.tunnels.blocks import volume_of
from personalscraper.app.tunnels.staging import QUARANTINE_DIR, LibraryJournal
from personalscraper.conf.models.schedules import JobId
from personalscraper.conf.staging import staging_path
from personalscraper.core import disk_space
from personalscraper.core.run_history_port import RunHistoryUnavailable
from personalscraper.core.sqlite import connect_read_only, is_mounted
from personalscraper.dispatch.crash_recovery import (
    DISPATCH_TMP_PREFIX,
    INGEST_TMP_PREFIX,
    LEGACY_DISPATCH_TMP_PREFIX,
    MERGE_TMP_PREFIX,
    REPLACE_NEW_PREFIX,
    REPLACE_OLD_PREFIX,
    stage_medium_name,
)
from personalscraper.dispatch.disk_scanner import get_disk_status
from personalscraper.indexer.destructive_journal import (
    OP_DELETE,
    OP_MOVE,
    JournalEntry,
    KeptAct,
    RewrittenKind,
    read_page,
    rewritten_kind,
)
from personalscraper.indexer.library_view import IndexUnavailable, LibraryIndex, LibraryReader, ScanRecord
from personalscraper.lock import is_dispatch_disk_lock_held
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE
from personalscraper.run_reaper import pid_alive as process_runs
from personalscraper.scheduler import next_fire

if TYPE_CHECKING:
    from personalscraper.app.store.schedule_repository import ScheduleState
    from personalscraper.app.store.store import AppStore
    from personalscraper.conf.environment import Environment
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.schedules import SchedulesConfig

log = get_logger("app.system.reads")

#: The services the web's own watch looks at: their rows stand with the engine down.
_WEB_WATCHED: Final = frozenset({SUPERVISOR, WEB})

#: The days the errors are counted over.
ERROR_WINDOW_S: Final = 7 * 86400.0

#: The code of a run one of whose steps failed.
STEP_ERROR_CODE: Final = "step_error"

#: The staging disk's id among the disks.
STAGING_DISK_ID: Final = "staging"

#: A scan still running after this long is late.
SCAN_LATE_AFTER_S: Final = 3600.0

#: A job whose boundary passed this long ago with no pass asked is late.
JOB_LATE_AFTER_S: Final = 15 * 60.0

#: The most rows a page of the journal holds when the caller names no number.
DEFAULT_JOURNAL_PAGE: Final = 50

#: The largest number SQLite binds.
_SQLITE_MAX: Final = 2**63 - 1

_GIB: Final = 1024**3

#: How many of the media an index figure counts it names.
_NAMED_TITLES: Final = 5

#: The journal's actors, as the contract names them: every one a writer of the engine records.
_JOURNAL_ACTORS: Final = frozenset(
    {
        "clean",
        "cleanup",
        "cli",
        "crash-recovery",
        "dispatch",
        "disk-clean",
        "maintenance",
        "preprod-purge",
        "reswitch",
        "scrape",
        "sort",
        "web",
    }
)

#: How long the walk's result is served before another is started.
_SWEEP_MEMORY_S: Final = 60.0
_MAX_ORPHANS: Final = 100
_MAX_SCAN_DEPTH: Final = 2

#: The names the crash recovery gives its temporary entries.
_ORPHAN_PREFIXES: Final = (
    DISPATCH_TMP_PREFIX,
    LEGACY_DISPATCH_TMP_PREFIX,
    REPLACE_NEW_PREFIX,
    REPLACE_OLD_PREFIX,
    MERGE_TMP_PREFIX,
    INGEST_TMP_PREFIX,
)

#: The entries a dispatch writes on a disk while it files: in use while that disk is being filed onto.
_DISPATCH_STAGES: Final = (DISPATCH_TMP_PREFIX, REPLACE_NEW_PREFIX, REPLACE_OLD_PREFIX, MERGE_TMP_PREFIX)

#: The command each acquisition job records, as its pass records it.
_PASS_KINDS: Final = {
    JobId.FOLLOW_DETECT: JobKind.DETECT,
    JobId.SEARCH: JobKind.SEARCH,
    JobId.GRAB: JobKind.GRAB,
    JobId.RWK: JobKind.RATIO,
}

#: The two jobs that record one command: each told by the scan mode it runs.
_SCAN_MODES: Final = {JobId.INDEX_FULL: "full", JobId.INDEX_ENRICH: "enrich"}

#: A scan's end as a run's outcome.
_SCAN_OUTCOMES: Final = {
    "ok": RunOutcome.SUCCESS,
    "failed": RunOutcome.ERROR,
    "aborted": RunOutcome.KILLED,
    "running": RunOutcome.RUNNING,
}


class DiskState(StrEnum):
    """Whether a disk still takes media."""

    ROOM = "room"
    NEARLY_FULL = "nearly_full"
    OFFLINE = "offline"


class IndexState(StrEnum):
    """What a figure of the index's health says."""

    NONE = "none"
    TO_CLEAN = "to_clean"
    SUCCEEDED = "succeeded"
    LATE = "late"
    FAILED = "failed"
    FROZEN = "frozen"


class LockHolder(StrEnum):
    """What writes the staging and the library."""

    PIPELINE = "pipeline"
    RESCRAPE = "rescrape"
    MAINTENANCE = "maintenance"
    DECISION = "decision"
    UNKNOWN = "unknown"


class SweepStatus(StrEnum):
    """Whether the walk for temporary entries has ended once."""

    PENDING = "pending"
    READY = "ready"


class SchedulerState(StrEnum):
    """Whether a scheduled job keeps its time."""

    ON_TIME = "on_time"
    LATE = "late"
    OFFLINE = "offline"


class SchedulerOff(StrEnum):
    """Which switch keeps a scheduled job from firing."""

    SCHEDULER = "scheduler"
    JOB = "job"


#: The restriction of Plex under ``web.plex_sign_in_only``, as the wire and the interface name it.
SIGN_IN_ONLY: Final = "sign_in_only"

#: The restriction of the torrent client the configuration switches off (``enabled: false`` on the active one).
DISABLED: Final = "disabled"


@dataclass(frozen=True)
class ComponentFact:
    """One service or dependency, as it was last seen.

    Attributes:
        id: Which one.
        state: Whether it answers; unknown when nothing holds that.
        since: Since when it is in that state; ``None`` when unknown.
        checked_at: When it was last looked at; ``None`` before the first look.
        restriction: What this environment lets the component do, when less than everything:
            :data:`SIGN_IN_ONLY` for Plex under ``web.plex_sign_in_only`` (it serves the sign-in and
            nothing asks it), :data:`DISABLED` for the active torrent client the configuration switches
            off (nothing asks it either); ``None`` otherwise.
        key_refused: Whether an offline dependency refuses the key it is given: it answers, and no wait
            repairs it.
        no_section: For Plex, each ``(category, folder)`` the engine files into that no section covers, as the
            last look that reached it read them: what is filed there never shows.
    """

    id: str
    state: ServiceState
    since: float | None
    checked_at: float | None
    restriction: str | None = None
    key_refused: bool = False
    no_section: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class LatestError:
    """The latest failed run.

    Attributes:
        at: When it ended, as its row of the history says; when it started where no end is recorded.
        run_uid: Its uid.
        command: A maintenance run's command; ``None`` for a pipeline run.
        dry_run: Whether it only previewed.
        step: The step that failed; ``None`` when no step did.
        code: The failure's code; ``None`` when none is known.
    """

    at: float
    run_uid: str
    command: str | None
    dry_run: bool
    step: str | None
    code: str | None


@dataclass(frozen=True)
class Errors:
    """How many runs failed over the last seven days, out of how many.

    Attributes:
        total: The failed runs.
        out_of: The runs, quiet passes included.
        latest: The latest failed one; ``None`` when none failed.
    """

    total: int
    out_of: int
    latest: LatestError | None


@dataclass(frozen=True)
class DiskFact:
    """One disk.

    Attributes:
        id: Its configured id; ``staging`` for the staging disk.
        state: Offline, under its floor, or with room.
        free_bytes: ``None`` when it cannot be read.
        total_bytes: ``None`` when it cannot be read.
        floor_bytes: The free space under which the engine files nothing on it, read from the key it reads.
    """

    id: str
    state: DiskState
    free_bytes: int | None
    total_bytes: int | None
    floor_bytes: int


@dataclass(frozen=True)
class IndexFact:
    """One figure of the index's health.

    Attributes:
        id: Which figure.
        count: The figure; ``None`` for the last scan.
        state: Whether it is an anomaly, or how the last scan ended; ``None`` for a quantity and a running scan.
        parts: What the figure is made of.
        at: When the last scan started, epoch seconds; for the outbox, when the oldest write still waiting
            was published; ``None`` for every other figure, and for an outbox where none waits.
        mode: The last scan's mode.
        titles: For ``nfo`` and ``unidentified``, the first media counted, at most :data:`_NAMED_TITLES`: a count
            alone led nobody to them. Empty otherwise.
    """

    id: str
    count: int | None = None
    state: IndexState | None = None
    parts: dict[str, int] | None = None
    at: float | None = None
    mode: str | None = None
    titles: tuple[str, ...] = ()


@dataclass(frozen=True)
class LockState:
    """The writer of the staging and the library: System's "Pipeline lock".

    Attributes:
        held: A writer is alive.
        age_s: How long it has held, from its admission (or its lease, or its file); ``None`` without one.
        stale: A writer stands and its process is gone, not yet settled.
        pid: Its process: the request's worker, the command's, the file's.
        holder: What writes; ``None`` when nobody does.
        command: The maintenance command writing.
        run_uid: The run writing.
    """

    held: bool = False
    age_s: float | None = None
    stale: bool = False
    pid: int | None = None
    holder: LockHolder | None = None
    command: str | None = None
    run_uid: str | None = None


@dataclass(frozen=True)
class Sentinels:
    """The two pauses, each with its age.

    Attributes:
        pause: The pipeline is paused.
        pause_age_s: Since how long.
        watcher_paused: The automatic trigger is off.
        watcher_paused_age_s: Since how long.
    """

    pause: bool
    pause_age_s: float | None
    watcher_paused: bool
    watcher_paused_age_s: float | None


@dataclass(frozen=True)
class TmpOrphan:
    """A temporary entry a crash left behind.

    Attributes:
        path: Where it is.
        prefix: The marker of its name.
        age_s: Its age when it was found.
        disk: The disk it lies on, by its configured id; ``staging`` for the staging.
        name: The medium it was made for.
    """

    path: str
    prefix: str
    age_s: float
    disk: str
    name: str


@dataclass(frozen=True)
class TmpOrphanSweep:
    """What the last walk found.

    Attributes:
        status: ``pending`` until a walk has ended.
        age_s: Since how long it ended.
        orphans: The entries; no answer while ``pending``.
    """

    status: SweepStatus
    age_s: float | None = None
    orphans: tuple[TmpOrphan, ...] = ()


@dataclass(frozen=True)
class Locks:
    """What holds the pipeline, the two pauses, and the temporary entries left behind.

    Attributes:
        pipeline_lock: The lock.
        sentinels: The pauses.
        sweep: The walk's result.
        deletions_held: Why every deletion is refused until a sweep has read the torrent client against the store;
            ``None`` when they are not.
    """

    pipeline_lock: LockState
    sentinels: Sentinels
    sweep: TmpOrphanSweep
    deletions_held: ComparisonHeld | None = None


#: What a deletion of the journal removed: a download with its torrent, a medium's folder, a season's folder, something
#: inside one of those, or a file of the library, the
#: index's record of a medium or its second record, something the pipeline works on outside the library, or a staged
#: folder put in the quarantine, which removes nothing yet.
RemovedThing = Literal[
    "download",
    "library-folder",
    "library-season",
    "library-leftover",
    "library-file",
    "index",
    "index-duplicate",
    "work",
    "quarantined",
]


def _removed_thing(entry: JournalEntry, disks: Sequence[Path]) -> RemovedThing | None:
    """Name what a line of the journal says was removed.

    Args:
        entry: The line.
        disks: The library's disks.

    Returns:
        The thing; ``None`` for a line that is no deletion.
    """
    if entry.op != OP_DELETE:
        return None
    if entry.removed is not None and entry.removed != "file":
        return entry.removed
    path = Path(entry.path)
    disk = next((one for one in disks if path.is_relative_to(one)), None)
    if disk is None:
        return "work"
    # A folder's name may hold a dot: only the extensions a medium's folder holds make a file of it.
    if entry.removed == "file" or rewritten_kind(path) != "other":
        return "library-file"
    # <category>/<medium> is a medium's folder; deeper, only a season's is more than what it holds.
    below = path.relative_to(disk).parts
    if len(below) <= 2:
        return "library-folder"
    return "library-season" if len(below) == 3 and SEASON_DIR_RE.match(below[2]) else "library-leftover"


def _act_key(entry: JournalEntry, disks: Sequence[Path]) -> str | None:
    """The key that lines of one act on one medium share: one correction writes a line for each of its files.

    Args:
        entry: The line.
        disks: The library's disks.

    Returns:
        The key of a correction, of a return of its files, or of the renames of a medium's files; ``None`` for a line
        that stands alone.
    """
    if entry.kept is not None or entry.op != OP_MOVE:
        return entry.kept_act
    path = Path(entry.path)
    disk = next((one for one in disks if path.is_relative_to(one)), None)
    # BELOW A MEDIUM'S FOLDER ALONE, <category>/<medium>/…: the renames of two media are two acts.
    below = () if disk is None else path.relative_to(disk).parts
    return f"{OP_MOVE}:{disk}/{below[0]}/{below[1]}" if len(below) > 2 else None


@dataclass(frozen=True)
class JournalRow:
    """One entry of the journal of deletions.

    Attributes:
        at: When, epoch seconds.
        op: What was done, as a code.
        path: To what.
        title: The medium's title, when the index knows it.
        kind: ``movie`` or ``show`` when the index knows the medium, else ``None``.
        actor: What did it, as a code, without the account that asked.
        run_uid: The run it belongs to.
        rewritten: What a refresh wrote over its previous copy; ``None`` when its row does not say.
        removed: What a deletion removed; ``None`` for another operation.
        partial: Whether the act stopped part-way: some of it was done, the rest stayed.
        unconfirmed: Whether how the act ended is not known: it was begun and nothing says it done (it still runs,
            or its process stopped in the middle of it), or its call raised after it was made.
        renamed_to: The name a move gave; ``None`` for another operation, or when its row does not say.
        kept: What a correction did to a file of the folder it corrected, as a code; ``None`` for another act.
        act: What the lines of one act on one medium share, opaque; ``None`` for a line that stands alone.
    """

    at: float
    op: str
    path: str
    title: str | None
    kind: str | None
    actor: str
    run_uid: str | None
    rewritten: tuple[RewrittenKind, ...] | None = None
    removed: RemovedThing | None = None
    partial: bool = False
    unconfirmed: bool = False
    renamed_to: str | None = None
    kept: KeptAct | None = None
    act: str | None = None


@dataclass(frozen=True)
class DeletionJournal:
    """A page of the journal.

    Attributes:
        total: The rows of the whole journal.
        rows: The page, newest first.
    """

    total: int
    rows: tuple[JournalRow, ...]


@dataclass(frozen=True)
class SchedulerFact:
    """One scheduled job.

    Attributes:
        id: The job.
        enabled: Whether it is fired.
        cron: Its cadence.
        last_at: Its last pass, epoch seconds; ``None`` before any.
        last_outcome: How it ended.
        last_run_uid: Its run, when one is recorded.
        next_at: Its next time; ``None`` when it is off.
        state: On time, late, or the engine down.
        command: The command its passes are recorded under, the one name a run of it carries.
        off_by: The switch that keeps it from firing (the whole scheduler's when both are off); ``None`` when fired.
    """

    id: str
    enabled: bool
    cron: str
    last_at: float | None
    last_outcome: RunOutcome | None
    last_run_uid: str | None
    next_at: float | None
    state: SchedulerState
    command: str
    off_by: SchedulerOff | None


def _journal_actor(stored: str) -> str:
    """The code of a journal row's actor, without the account the engine stores after it.

    Every writer of the application is one of the codes; any other value was written by hand on the
    machine, and is a command-line act.

    Args:
        stored: The column's value (``dispatch``, ``web:<account>``…).

    Returns:
        The code.
    """
    code = stored.split(":", 1)[0]
    return code if code in _JOURNAL_ACTORS else "cli"


def _walk(root: Path, disk: str, now: float, found: list[TmpOrphan], depth: int) -> None:
    """Collect the temporary entries under a directory, to a bounded depth.

    Args:
        root: The directory.
        disk: The id of the disk it is on.
        now: The epoch the ages are counted from.
        found: Where they are collected, up to :data:`_MAX_ORPHANS`.
        depth: How deep ``root`` is already.
    """
    if depth > _MAX_SCAN_DEPTH or len(found) >= _MAX_ORPHANS:
        return
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if len(found) >= _MAX_ORPHANS:
                    return
                prefix = next((marker for marker in _ORPHAN_PREFIXES if entry.name.startswith(marker)), None)
                if prefix is not None:
                    try:
                        age_s = round(now - entry.stat().st_mtime, 1)
                    except OSError:
                        age_s = 0.0
                    name = stage_medium_name(entry.name, prefix)
                    found.append(TmpOrphan(path=entry.path, prefix=prefix, age_s=age_s, disk=disk, name=name))
                if entry.is_dir():
                    _walk(Path(entry.path), disk, now, found, depth + 1)
    except OSError:
        log.debug("app.system.orphan_root_unreadable", path=str(root))


def _disks_filed_onto(config: Config) -> set[str]:
    """Name the disks a tunnel is filing onto, under their dispatch lock.

    Args:
        config: The configuration.

    Returns:
        Their ids.
    """
    return {disk.id for disk in config.disks if is_dispatch_disk_lock_held(disk.id, config.paths.data_dir)}


def _left_behind(orphan: TmpOrphan, filed_onto: set[str], batch_since: float | None) -> bool:
    """Whether an entry is a crash's leftover rather than the copy a live dispatch is writing.

    Args:
        orphan: The entry.
        filed_onto: The disks a tunnel held during the walk.
        batch_since: When the pipeline run that writes was admitted; ``None`` when none does.

    Returns:
        ``False`` for a dispatch stage on a disk a tunnel files onto, one gone since (filed into
        place), or one written since the running pipeline run took the lock.
    """
    if orphan.prefix not in _DISPATCH_STAGES or orphan.disk == STAGING_DISK_ID:
        return True
    if orphan.disk in filed_onto:
        return False
    try:
        stat = os.stat(orphan.path)
    except OSError:
        return False
    # The batch takes no disk lock: what it wrote is what changed since it took the pipeline.
    return batch_since is None or max(stat.st_mtime, stat.st_ctime) < batch_since


def _walk_orphans(config: Config, now: float, batch_since: float | None = None) -> tuple[TmpOrphan, ...]:
    """Walk the staging, its categories and the mounted disks for the temporary entries a crash left.

    A dispatch's stage being written is the live copy, not a leftover: one on a disk a tunnel holds
    the dispatch lock of, read before the walk and after it so a dispatch ending meanwhile counts;
    one gone by the walk's end, filed into place; or one written since the running pipeline run
    was admitted.

    Args:
        config: The configuration.
        now: The epoch the ages are counted from.
        batch_since: When the pipeline run that writes was admitted, read before the walk;
            ``None`` when no pipeline run writes (a maintenance command writes no stage).

    Returns:
        The entries, :data:`_MAX_ORPHANS` at most.
    """
    filed_onto = _disks_filed_onto(config)
    staging = [config.paths.staging_dir, *(staging_path(config, entry) for entry in config.staging_dirs)]
    roots = [(STAGING_DISK_ID, root) for root in staging]
    roots += [(disk.id, disk.path) for disk in config.disks if is_mounted(disk.path)]
    found: list[TmpOrphan] = []
    for disk_id, root in roots:
        _walk(root, disk_id, now, found, depth=0)
    filed_onto |= _disks_filed_onto(config)
    # A category is walked from the staging root and as a root of its own.
    entries = {orphan.path: orphan for orphan in found}.values()
    return tuple(orphan for orphan in entries if _left_behind(orphan, filed_onto, batch_since))


class _OrphanSweep:
    """The walk for temporary entries, in a thread, with the memory of its last result."""

    def __init__(self, config: Config, clock: Callable[[], float], batch_since: Callable[[], float | None]) -> None:
        """Hold what is walked; nothing runs until the first read.

        Args:
            config: The configuration.
            clock: The epoch clock.
            batch_since: When the pipeline run that writes was admitted; ``None`` when none does.
                Read by the caller's thread when a walk starts, never by the walk's: it reads the stores.
        """
        self._config = config
        self._clock = clock
        self._batch_since = batch_since
        self._lock = threading.Lock()
        self._found: tuple[TmpOrphan, ...] = ()
        self._ended_at: float | None = None
        self._thread: threading.Thread | None = None

    def state(self) -> TmpOrphanSweep:
        """Answer what the last walk found, starting another when it is stale; never waits.

        Returns:
            ``pending`` before a walk has ended, else its result and its age.
        """
        now = self._clock()
        with self._lock:
            ended_at, found = self._ended_at, self._found
            stale = ended_at is None or now - ended_at >= _SWEEP_MEMORY_S
            if stale and (self._thread is None or not self._thread.is_alive()):
                since = self._batch_since()
                self._thread = threading.Thread(target=self._sweep, args=(since,), name="tmp-orphan-sweep", daemon=True)
                self._thread.start()
        if ended_at is None:
            return TmpOrphanSweep(status=SweepStatus.PENDING)
        return TmpOrphanSweep(status=SweepStatus.READY, age_s=now - ended_at, orphans=found)

    def join(self) -> None:
        """Wait for the walk in flight."""
        if self._thread is not None:
            self._thread.join()

    def _sweep(self, batch_since: float | None) -> None:
        """Walk once; a walk that fails leaves what was known, and the next read tries again.

        Args:
            batch_since: When the pipeline run that writes was admitted; ``None`` when none does.
        """
        try:
            found = _walk_orphans(self._config, self._clock(), batch_since)
        except Exception as exc:
            log.warning("app.system.orphan_sweep_failed", error=type(exc).__name__, exc_info=True)
            return
        with self._lock:
            self._found, self._ended_at = found, self._clock()


def _sentinel(path: Path, now: float) -> tuple[bool, float | None]:
    """Whether a pause file stands, and since how long.

    Args:
        path: The file.
        now: The epoch.

    Returns:
        ``(present, age)``.
    """
    try:
        return True, round(now - path.stat().st_mtime, 1)
    except OSError:
        return False, None


def _disk(disk_id: str, path: Path, floor_bytes: int) -> DiskFact:
    """Read a mounted disk's space against its floor.

    Args:
        disk_id: Its id.
        path: Its root.
        floor_bytes: The free space under which the engine files nothing on it.

    Returns:
        The fact; offline when its space cannot be read.
    """
    try:
        usage = disk_space.usage(path)
    except OSError as exc:
        log.warning("app.system.disk_unreadable", disk=disk_id, error=type(exc).__name__)
        return DiskFact(disk_id, DiskState.OFFLINE, None, None, floor_bytes)
    state = DiskState.NEARLY_FULL if usage.free < floor_bytes else DiskState.ROOM
    return DiskFact(disk_id, state, usage.free, usage.total, floor_bytes)


def _counted(fact_id: str, count: int, parts: dict[str, int] | None = None) -> IndexFact:
    """A figure that is an anomaly when it is not zero.

    Args:
        fact_id: Which figure.
        count: The figure.
        parts: What it is made of.

    Returns:
        The fact.
    """
    return IndexFact(fact_id, count=count, state=IndexState.TO_CLEAN if count else IndexState.NONE, parts=parts)


def _scan_state(scan: ScanRecord, now: float) -> IndexState | None:
    """How the last scan ended, or that it has run too long.

    Args:
        scan: The scan.
        now: The epoch.

    Returns:
        The state; ``None`` while it runs within its time.
    """
    if scan.status == "running":
        return IndexState.LATE if now - scan.started_at > SCAN_LATE_AFTER_S else None
    if scan.status == "ok":
        return IndexState.SUCCEEDED
    # A walk the bulk-change guard froze is not a failure like another: a hand lifts it (row 804).
    return IndexState.FROZEN if scan.frozen is not None else IndexState.FAILED


def _command_of_job(job: JobId) -> str:
    """The command a job's passes are recorded under.

    Args:
        job: The job.

    Returns:
        The command.
    """
    return PASS_COMMANDS[_PASS_KINDS[job]] if job in PASS_JOBS else SCHEDULED_JOBS[job].command


def _last_pass(
    runs: RunHistoryReader, reader: LibraryReader, job: JobId, state: ScheduleState | None
) -> tuple[float | None, RunOutcome | None, str | None]:
    """When a job last ran, how it ended, and its run.

    The two index jobs record the same command: the run the scheduler asked names itself. The last scan
    of the job's mode stands instead, naming no run, when there is no such run or when the scan started
    after it ended (a pass run by other hands since).

    Args:
        runs: The open run history (``pipeline_run`` of ``app.db``).
        reader: The open index (the last scan).
        job: The job.
        state: Where the scheduler stands with it.

    Returns:
        ``(at, outcome, run uid)``, all ``None`` before any pass.
    """
    mode = _SCAN_MODES.get(job)
    if mode is None:
        row = runs.last_run_of(_command_of_job(job))
    else:
        row = None if state is None or state.last_uid is None else runs.run(state.last_uid)
        scan = reader.last_scan(mode)
        if scan is not None and (row is None or (row.ended_at is not None and scan.started_at > row.ended_at)):
            return scan.started_at, _SCAN_OUTCOMES.get(scan.status), None
    if row is None:
        return None, None, None
    return row.started_at, outcome_of(row.outcome), row.run_uid


def _is_boundary(cron: str, at: float) -> bool:
    """Whether *at* is a boundary of *cron*: a time the cadence fires at, not an instant between two.

    Args:
        cron: The cadence.
        at: The epoch.

    Returns:
        Whether the cadence fires at that instant.
    """
    instant = datetime.fromtimestamp(at)
    if instant.second or instant.microsecond:
        return False
    return next_fire(cron, instant - timedelta(minutes=1)) == instant


def _late(cron: str, last_at: float | None, state: ScheduleState | None, now: float) -> bool:
    """Whether the first boundary since the last pass asked or run is over fifteen minutes old.

    A job never run and never watched has nothing to be late against. A boundary of the cadence the
    scheduler wrote as passed without asking (skipped, or its ask refused) does not count as a pass.

    Args:
        cron: Its cadence.
        last_at: Its last run.
        state: Where the scheduler stands with it.
        now: The epoch.

    Returns:
        Whether it is late.
    """
    asked_at = None if state is None else state.last_asked_at
    since = max((at for at in (asked_at, last_at) if at is not None), default=None)
    if state is not None and (asked_at is None or not _is_boundary(cron, state.last_boundary)):
        # The scheduler owes nothing before the boundary it stands at, for a job never asked (it only
        # remembers a job it meets for the first time, row 413) and for a job whose boundary it MOVED: one
        # switched back on or given another cadence stands at an instant that is no boundary of its cron.
        # A boundary of the cron written as passed after the last ask is another fact: the scheduler
        # skipped it or the instance refused its ask, a due pass did not run, and the job reads late.
        since = state.last_boundary if since is None else max(since, state.last_boundary)
    if since is None:
        return False
    return next_fire(cron, datetime.fromtimestamp(since)).timestamp() < now - JOB_LATE_AFTER_S


class SystemReads:
    """The reads of the system and maintenance pages over one environment's stores and machine."""

    def __init__(
        self,
        config: Config,
        store: AppStore,
        *,
        library_db: Path,
        environment: Environment,
        clock: Callable[[], float] = time.time,
        schedules: Callable[[], SchedulesConfig] | None = None,
        plex_token_set: bool = False,
        gates: Mapping[JobId, Callable[[], bool]] | None = None,
    ) -> None:
        """Hold what is read; nothing is opened and no thread runs yet.

        Args:
            config: The configuration (disks, floors, staging, data directory, schedules).
            store: The environment's ``app.db``.
            library_db: Path of ``library.db``.
            environment: The environment, for its services and each job's default cadence.
            clock: The epoch clock.
            schedules: Reads the ``schedules`` configuration at each call, so a saved cadence shows
                without a restart; ``config``'s own when not given.
            plex_token_set: Whether a ``PLEX_TOKEN`` is set. With none the sign-in door has no server, so
                ``web.plex_sign_in_only`` serves nothing and Plex is not said « sign-in only ».
            gates: By job, what it needs beside its schedule: answering ``False``, it reads as switched off.
        """
        self._config = config
        self._plex_token_set = plex_token_set
        self._gates = dict(gates or {})
        self._store = store
        self._library_db = library_db
        self._index = LibraryIndex(library_db)
        self._runs = RunHistoryIndex(config.app_db_path)
        self._environment = environment
        self._clock = clock
        self._sweep = _OrphanSweep(config, clock, self._batch_since)
        self._schedules = schedules if schedules is not None else lambda: config.schedules

    def _supervisor_up(self, now: float) -> bool:
        """Whether a supervisor holds a live lease (a hand command's is not the engine).

        Args:
            now: The epoch.

        Returns:
            ``False`` when its lease expired, was released or was never taken.
        """
        lease = self._store.lease.read()
        return lease is not None and lease.supervised(now)

    def services(self) -> tuple[ComponentFact, ...]:
        """Read this site's services.

        Returns:
            One fact per service of the environment, in the contract's order.
        """
        return self._components(ComponentKind.SERVICE, tuple(service_apps(self._environment)))

    def dependencies(self) -> tuple[ComponentFact, ...]:
        """Read what the engine depends on.

        Returns:
            One fact per dependency, in the contract's order.
        """
        return self._components(ComponentKind.DEPENDENCY, DEPENDENCY_IDS)

    def _components(self, kind: ComponentKind, ids: tuple[str, ...]) -> tuple[ComponentFact, ...]:
        """Read what the watch last stored of some components.

        With the engine down, only the rows the web's watch writes (the engine's lease, the web itself) say a state.

        Args:
            kind: Services or dependencies.
            ids: Which ones, in order.

        Returns:
            One fact per id.
        """
        up = self._supervisor_up(self._clock())
        facts: list[ComponentFact] = []
        for component_id in ids:
            if (
                kind is ComponentKind.DEPENDENCY
                and component_id == "plex"
                and self._config.web.plex_sign_in_only
                and self._plex_token_set
            ):
                # Nothing asks Plex here, whatever an earlier look left in the row: it serves the sign-in.
                facts.append(ComponentFact(component_id, ServiceState.UNKNOWN, None, None, SIGN_IN_ONLY))
                continue
            if kind is ComponentKind.DEPENDENCY and component_id == "qbittorrent" and self._config.torrent.client_off():
                # The probe asks nobody for a client that is off (switched off or never configured: ``client_off``,
                # the rule every reader shares), so its row only says « unknown »: a served state of its own,
                # which is not the one of a client that is on and silent.
                facts.append(ComponentFact(component_id, ServiceState.UNKNOWN, None, None, DISABLED))
                continue
            row = self._store.components.get(kind, component_id)
            if row is None:
                facts.append(ComponentFact(component_id, ServiceState.UNKNOWN, None, None))
            elif row.state is None or not (up or component_id in _WEB_WATCHED):
                facts.append(ComponentFact(component_id, ServiceState.UNKNOWN, None, row.checked_at))
            else:
                state = ServiceState(row.state.value)
                refused = state is ServiceState.OFFLINE and row.key_refused
                # A PLEX THAT DOES NOT ANSWER IS SAID SO FIRST: what it covers is said once it is back.
                uncovered = row.no_section if state is ServiceState.REACHABLE else ()
                facts.append(
                    ComponentFact(
                        component_id, state, row.since, row.checked_at, key_refused=refused, no_section=uncovered
                    )
                )
        return tuple(facts)

    @contextmanager
    def _reading(self) -> Iterator[LibraryReader]:
        """Open a reader; any failure to read the index is the one refusal.

        Yields:
            The reader.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        with open_reader(self._index) as reader:
            try:
                yield reader
            except sqlite3.Error as exc:
                raise library_unavailable(IndexUnavailable(str(exc))) from exc

    @contextmanager
    def _reading_runs(self) -> Iterator[RunHistoryReader]:
        """Open a reader over the run history; any failure to read it is the one refusal.

        Yields:
            The reader.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        try:
            opened = self._runs.reader()
        except RunHistoryUnavailable as exc:
            raise library_unavailable(exc) from exc
        with opened as reader:
            try:
                yield reader
            except sqlite3.Error as exc:
                raise library_unavailable(RunHistoryUnavailable(str(exc))) from exc

    def errors(self) -> Errors:
        """Count the runs that failed over the last seven days.

        Returns:
            The tally and the latest failure.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        with self._reading_runs() as runs:
            total, out_of, row = runs.runs_since(self._clock() - ERROR_WINDOW_S)
        if row is None:
            return Errors(total, out_of, None)
        step = failed_step(row.steps)
        # THE RUN'S OWN CODE FIRST: a refused configuration or a health check that found an anomaly says so, and
        # is no crashed step. A failed step with no code of its own keeps the one word every such step has.
        code = row.error_code or (None if step is None else STEP_ERROR_CODE)
        # DATED BY ITS END, as the history's row of the same run.
        at = row.started_at if row.ended_at is None else row.ended_at
        return Errors(total, out_of, LatestError(at, row.run_uid, command_of(row), row.dry_run, step, code))

    def disks(self) -> tuple[DiskFact, ...]:
        """Read each storage disk, then the staging disk, against the floor the engine holds it to.

        Returns:
            One fact per disk.
        """
        # Each floor as the engine computes it (dispatch/disk_full.py): the same key, the same rounding.
        floor = int(self._config.thresholds.min_free_space_disk_gb * _GIB)
        facts = [
            _disk(disk.id, disk.path, floor)
            if get_disk_status(disk).is_mounted
            else DiskFact(disk.id, DiskState.OFFLINE, None, None, floor)
            for disk in self._config.disks
        ]
        staging = self._config.paths.staging_dir
        # The staging may live on the system disk, which is always there; under an unmounted volume's
        # name, the folder the engine creates again on the system disk is not that volume.
        volume = volume_of(str(staging))
        staging_floor = int(self._config.thresholds.min_free_space_staging_gb * _GIB)
        facts.append(
            _disk(STAGING_DISK_ID, staging, staging_floor)
            if volume is None or is_mounted(volume)
            else DiskFact(STAGING_DISK_ID, DiskState.OFFLINE, None, None, staging_floor)
        )
        return tuple(facts)

    def index_health(self) -> tuple[IndexFact, ...]:
        """Count the index's health.

        Returns:
            The figures, in the contract's order; no ``last_scan`` before the first scan.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        with self._reading() as reader:
            figures = reader.index_figures()
            scan = reader.last_scan()
            to_review = tuple(reader.nfo_to_review(_NAMED_TITLES))
            unidentified = tuple(one.title for one in reader.unidentified_items()[:_NAMED_TITLES])
        facts = [
            IndexFact(
                "items",
                count=figures.items,
                parts={"files": figures.files, "movies": figures.movies, "shows": figures.shows},
            )
        ]
        if scan is not None:
            state = _scan_state(scan, self._clock())
            counted = dict(scan.frozen) if state is IndexState.FROZEN and scan.frozen else None
            facts.append(IndexFact("last_scan", state=state, parts=counted, at=scan.started_at, mode=scan.mode))
        facts += [
            _counted("repair_queue", figures.repair_pending),
            # A FIGURE, NOT AN ANOMALY: the index's next write propagates it, and no act does.
            # SINCE WHEN A WRITE WAITS (preprod reading): a count alone said « 1 en attente » of a write
            # published three days before as of one published a second ago.
            replace(
                _counted("outbox", figures.outbox_pending),
                state=None if figures.outbox_pending else IndexState.NONE,
                at=figures.outbox_oldest_at,
            ),
            replace(
                _counted(
                    "nfo",
                    figures.nfo_invalid + figures.nfo_missing,
                    {"invalid": figures.nfo_invalid, "missing": figures.nfo_missing},
                ),
                titles=to_review,
            ),
            # A FIGURE, NOT AN ANOMALY: a file gone keeps its row so that one that comes back is known again, and
            # no act takes it out. « To clean » sent its reader looking for one, and lit the menu on every screen.
            replace(
                _counted("soft_deleted", figures.soft_deleted), state=None if figures.soft_deleted else IndexState.NONE
            ),
            replace(_counted("unidentified", figures.unidentified), titles=unidentified),
        ]
        # WHERE FRENCH ALONE IS ACCEPTED: elsewhere a file without it may be exactly what was asked. A FIGURE, as
        # the files gone are: no act of the maintenance gives a file the track it lacks.
        if set(self._config.acquire.accepted_audio) == {"VF"}:
            facts.append(
                replace(
                    _counted("without_french", figures.without_french, {"unnamed": figures.audio_unnamed}),
                    state=None if figures.without_french else IndexState.NONE,
                )
            )
        return tuple(facts)

    def locks(self) -> Locks:
        """Read the writer with its holder, the two pauses, and the walk's last result.

        Returns:
            The locks.
        """
        now = self._clock()
        data_dir = self._config.paths.data_dir
        pause, pause_age = _sentinel(data_dir / "pipeline.pause", now)
        watcher, watcher_age = _sentinel(data_dir / "watcher.paused", now)
        return Locks(
            pipeline_lock=self._lock_state(now),
            sentinels=Sentinels(pause, pause_age, watcher, watcher_age),
            sweep=self._sweep.state(),
            deletions_held=self._deletions_held(),
        )

    def _deletions_held(self) -> ComparisonHeld | None:
        """Say why every deletion is refused, as the deleters themselves read it.

        Returns:
            What is missing; ``None`` when nothing is, or with no torrent client or no acquire store, where no
            deletion waits for one. A store that cannot be read is ``unread``: the deleters refuse there too.
        """
        db_path = self._config.acquire.db_path
        if self._config.torrent.client_off() or db_path is None or not Path(db_path).exists():
            return None
        try:
            with closing(connect_read_only(Path(db_path))) as conn:
                return read_held(conn, Path(db_path))
        except (sqlite3.Error, OSError) as exc:
            log.warning("app.system.deletions_held_unread", error=str(exc))
            return ComparisonHeld("unread")

    def join_sweep(self) -> None:
        """Wait for the walk in flight."""
        self._sweep.join()

    def _writer(self, now: float) -> Writer | None:
        """Who writes the staging and the library now, as every reader of it asks.

        Args:
            now: The epoch.

        Returns:
            The writer; ``None`` when nobody does.
        """
        return hold.writer(
            self._store,
            now,
            pid_alive=process_runs,
            this_host=socket.gethostname(),
        )

    def _lock_state(self, now: float) -> LockState:
        """Describe the writer: the lock row of System. A dry run writes nothing, so none is drawn.

        Args:
            now: The epoch.

        Returns:
            The writer's state: held while it is alive, stale while it stands over a process that is gone.
        """
        found = self._writer(now)
        if found is None:
            return LockState()
        age_s = None if found.since is None else round(now - found.since, 1)
        if not found.alive:
            return LockState(age_s=age_s, stale=True, pid=found.pid)
        holder, command, run_uid = self._holder(found)
        return LockState(held=True, age_s=age_s, pid=found.pid, holder=holder, command=command, run_uid=run_uid)

    def _batch_since(self) -> float | None:
        """When the pipeline run that writes began to write: the dispatch stages it writes are newer.

        Returns:
            Its admission while a pipeline run or an identification resume is the writer; ``None`` when nobody
            writes or what writes files nothing (a maintenance command, a rescrape).
        """
        found = self._writer(self._clock())
        if found is None or not found.alive or found.since is None:
            return None
        holder, _, _ = self._holder(found)
        if holder not in (LockHolder.PIPELINE, LockHolder.DECISION):
            return None
        return found.since

    def _holder(self, found: Writer) -> tuple[LockHolder, str | None, str | None]:
        """Name what writes: its request, or its command.

        Args:
            found: The writer, alive.

        Returns:
            ``(holder, maintenance command, run uid)``.
        """
        if found.kind == "command":
            library = found.command is not None and found.command.startswith("library-")
            return (LockHolder.MAINTENANCE, found.command, None) if library else (LockHolder.PIPELINE, None, None)
        request = self._store.runs.get(found.uid) if found.uid is not None else None
        return self._holder_of(request) if request is not None else (LockHolder.UNKNOWN, None, None)

    @staticmethod
    def _holder_of(request: RunRequest) -> tuple[LockHolder, str | None, str | None]:
        """Name what a pipeline-lane request is.

        Args:
            request: The request.

        Returns:
            ``(holder, maintenance command, run uid)``.
        """
        if request.kind is RunKind.MAINTENANCE:
            job = request.asked_job
            command = job.action if isinstance(job, MaintenanceJob) else None
            return LockHolder.MAINTENANCE, command, request.uid
        if request.kind is RunKind.RESCRAPE:
            return LockHolder.RESCRAPE, None, request.uid
        decided = request.trigger is RunTrigger.SCRAPE_RESOLVE
        return LockHolder.DECISION if decided else LockHolder.PIPELINE, None, request.uid

    def deletion_journal(self, *, limit: int = DEFAULT_JOURNAL_PAGE, offset: int = 0) -> DeletionJournal:
        """Read one page of the journal of deletions, newest first.

        Args:
            limit: The most rows.
            offset: How many to skip.

        Returns:
            The page and the journal's total.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        with self._reading() as reader:
            total, entries = read_page(
                self._config.app_db_path, limit=min(max(limit, 0), _SQLITE_MAX), offset=min(max(offset, 0), _SQLITE_MAX)
            )
            paths = {entry.path for entry in entries}
            titles = reader.titles_of_paths(paths)
            kinds = reader.kinds_of_paths(paths)
            gone = reader.tombstoned_media((entry.path, entry.ts) for entry in entries)
        # AN ENTRY OF THE QUARANTINE IS NAMED BY A CODE: the line that put it there says the folder it was.
        if any(Path(path).parent.name == QUARANTINE_DIR for path in paths):
            for put_at, aside in LibraryJournal(self._config.app_db_path).set_aside().items():
                titles.setdefault(put_at, Path(aside.origin).name)
        disks = [disk.path for disk in self._config.disks]
        rows = tuple(
            JournalRow(
                at=entry.ts,
                op=entry.op,
                path=entry.path,
                # A CORRECTION'S LINE IS ABOUT THE MEDIUM THE FILE WAS OF, which the folder is no more.
                title=(entry.kept[1] if entry.kept else None)
                or titles.get(entry.path)
                or gone.get((entry.path, entry.ts), (None, None))[0],
                kind=kinds.get(entry.path) or gone.get((entry.path, entry.ts), (None, None))[1],
                actor=self._journal_code(entry.actor, entry.run_uid),
                run_uid=entry.run_uid,
                rewritten=entry.rewritten,
                removed=_removed_thing(entry, disks),
                partial=entry.partial,
                unconfirmed=entry.unconfirmed,
                renamed_to=None if entry.kept else entry.renamed_to,
                kept=entry.kept[0] if entry.kept else None,
                act=_act_key(entry, disks),
            )
            for entry in entries
        )
        return DeletionJournal(total, rows)

    def _journal_code(self, stored: str, run_uid: str | None) -> str:
        """What did a journal line's act, as a code.

        A COMMAND LAUNCHED FROM A PAGE SIGNS AS ONE TYPED BY HAND: the request its run names says it was the page's.

        Args:
            stored: The column's value.
            run_uid: The line's run.

        Returns:
            The code; never the account, which whoever may read the journal is not told.
        """
        code = _journal_actor(stored)
        if code != "cli" or not run_uid:
            return code
        request = self._store.runs.get(RunUid(run_uid))
        return "web" if request is not None and request.trigger is RunTrigger.WEB else code

    def schedulers(self) -> tuple[SchedulerFact, ...]:
        """Read each scheduled job: its cadence, its last pass, its next time and whether it keeps it.

        Returns:
            One fact per job this environment runs, in the catalogue's order.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        now = self._clock()
        up = self._supervisor_up(now)
        schedules = self._schedules()
        states = {state.job: state for state in self._store.schedules.all()}
        facts: list[SchedulerFact] = []
        with self._reading_runs() as runs, self._reading() as reader:
            for job in JOBS:
                timing = cadence(job, self._environment, schedules)
                # A JOB THIS ENVIRONMENT NEVER RUNS is no schedule switched off: « désactivé » over the purge of the
                # preprod's torrents offered production a switch its command refuses.
                if not timing.enabled and self._environment not in JOBS[job].enabled_in:
                    continue
                fired = timing.enabled and schedules.enabled and self._gates.get(job, lambda: True)()
                state = states.get(job.value)
                last_at, outcome, run_uid = _last_pass(runs, reader, job, state)
                next_at = next_fire(timing.cron, datetime.fromtimestamp(now)).timestamp() if fired else None
                if not up:
                    standing = SchedulerState.OFFLINE
                elif fired and _late(timing.cron, last_at, state, now):
                    standing = SchedulerState.LATE
                else:
                    standing = SchedulerState.ON_TIME
                if fired:
                    off_by = None
                else:
                    off_by = SchedulerOff.JOB if schedules.enabled else SchedulerOff.SCHEDULER
                facts.append(
                    SchedulerFact(
                        job.value,
                        fired,
                        timing.cron,
                        last_at,
                        outcome,
                        run_uid,
                        next_at,
                        standing,
                        _command_of_job(job),
                        off_by,
                    )
                )
        return tuple(facts)

"""The bodies of Maintenance's reads (K8-G1, G3, G10): codes and figures, which the interface words."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import WithJsonSchema

from personalscraper.acquire.client_comparison import HeldCause
from personalscraper.app.history.reads import RunOutcome
from personalscraper.app.system import reads
from personalscraper.http_v1.contract import ContractModel

#: The contract lists ``null`` among these two enums' members; a generated ``anyOf`` would not.
_IndexStateOrNone = Annotated[
    reads.IndexState | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*(state.value for state in reads.IndexState), None]}),
]
_LockHolderOrNone = Annotated[
    reads.LockHolder | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*(holder.value for holder in reads.LockHolder), None]}),
]
_SchedulerOffOrNone = Annotated[
    Literal["scheduler", "job"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["scheduler", "job", None]}),
]


class DiskFact(ContractModel):
    """One disk (the contract's ``DiskFact``).

    Attributes:
        id: Its configured id; ``staging`` for the staging disk.
        state: Offline, under its floor, or with room.
        free_bytes: ``None`` when it cannot be read.
        total_bytes: ``None`` when it cannot be read.
        floor_bytes: The free space under which the engine files nothing on it (row 905).
    """

    id: str
    state: reads.DiskState
    free_bytes: int | None
    total_bytes: int | None
    floor_bytes: int

    @classmethod
    def from_fact(cls, fact: reads.DiskFact) -> DiskFact:
        """The wire's shape of a disk.

        Args:
            fact: The disk.

        Returns:
            The body.
        """
        return cls(
            id=fact.id,
            state=fact.state,
            free_bytes=fact.free_bytes,
            total_bytes=fact.total_bytes,
            floor_bytes=fact.floor_bytes,
        )


class IndexFact(ContractModel):
    """One figure of the index's health (the contract's ``IndexFact``).

    Attributes:
        id: Which figure.
        count: The figure; ``None`` for the last scan.
        state: Whether it is an anomaly, or how the last scan ended; ``None`` for a quantity and a
            running scan.
        parts: What the figure is made of.
        at: When the last scan started, epoch seconds; for ``outbox``, when the oldest write still
            waiting was published; ``None`` otherwise.
        mode: The last scan's mode.
        titles: The first media an ``nfo`` or ``unidentified`` figure counts; empty for every other.
    """

    id: Literal["items", "last_scan", "repair_queue", "outbox", "nfo", "soft_deleted", "unidentified", "without_french"]
    count: int | None
    state: _IndexStateOrNone
    parts: dict[str, int] | None
    at: float | None
    mode: str | None
    titles: list[str] = []

    @classmethod
    def from_fact(cls, fact: reads.IndexFact) -> IndexFact:
        """The wire's shape of a figure.

        Args:
            fact: The figure.

        Returns:
            The body.
        """
        return cls.model_validate(
            {
                "id": fact.id,
                "count": fact.count,
                "state": fact.state,
                "parts": fact.parts,
                "at": fact.at,
                "mode": fact.mode,
                "titles": list(fact.titles),
            }
        )


class LockState(ContractModel):
    """The pipeline's lock (the contract's ``LockState``).

    Attributes:
        held: A live process holds it.
        age_s: How long the file has stood; ``None`` without one.
        stale: The file stands and its process is gone.
        pid: The process it names.
        holder: What holds it; ``None`` when it is free.
        command: The maintenance command holding it.
        run_uid: The run holding it.
    """

    held: bool
    age_s: float | None
    stale: bool
    pid: int | None = None
    holder: _LockHolderOrNone
    command: str | None
    run_uid: str | None


class Sentinels(ContractModel):
    """The two pauses, each with its age (the contract's ``Sentinels``).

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


class TmpOrphan(ContractModel):
    """A temporary entry a crash left behind (the contract's ``TmpOrphan``).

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


class TmpOrphanSweep(ContractModel):
    """What the last walk found (the contract's ``TmpOrphanSweep``).

    Attributes:
        status: ``pending`` until a walk has ended.
        age_s: Since how long it ended.
        orphans: The entries; no answer while ``pending``.
    """

    status: reads.SweepStatus
    age_s: float | None = None
    orphans: list[TmpOrphan]


class DeletionsHeld(ContractModel):
    """Why every deletion is refused for now (the contract's ``DeletionsHeld``).

    Attributes:
        cause: What is missing.
        disk: The disk that is away, by its configured id; with ``disk_away``.
        owed: How many torrents still owed their seeding in the restored store; with ``client_short``.
        present: How many of them the client holds; with it.
    """

    cause: HeldCause
    disk: str | None
    owed: int | None
    present: int | None


class Locks(ContractModel):
    """``readLocks``' answer (the contract's ``Locks``).

    Attributes:
        pipeline_lock: The lock.
        sentinels: The pauses.
        sweep: The walk's result.
        deletions_held: Why every deletion is refused for now; ``None`` when they are not.
    """

    pipeline_lock: LockState
    sentinels: Sentinels
    sweep: TmpOrphanSweep
    deletions_held: DeletionsHeld | None

    @classmethod
    def from_locks(cls, locks: reads.Locks) -> Locks:
        """The wire's shape of the locks.

        Args:
            locks: The lock, the pauses and the walk's result.

        Returns:
            The body.
        """
        lock, sentinels, sweep = locks.pipeline_lock, locks.sentinels, locks.sweep
        held = locks.deletions_held
        return cls(
            pipeline_lock=LockState(
                held=lock.held,
                age_s=lock.age_s,
                stale=lock.stale,
                pid=lock.pid,
                holder=lock.holder,
                command=lock.command,
                run_uid=lock.run_uid,
            ),
            sentinels=Sentinels(
                pause=sentinels.pause,
                pause_age_s=sentinels.pause_age_s,
                watcher_paused=sentinels.watcher_paused,
                watcher_paused_age_s=sentinels.watcher_paused_age_s,
            ),
            sweep=TmpOrphanSweep(
                status=sweep.status,
                age_s=sweep.age_s,
                orphans=[
                    TmpOrphan(path=one.path, prefix=one.prefix, age_s=one.age_s, disk=one.disk, name=one.name)
                    for one in sweep.orphans
                ],
            ),
            deletions_held=None
            if held is None
            else DeletionsHeld(cause=held.cause, disk=held.disk, owed=held.owed, present=held.present),
        )


class SchedulerFact(ContractModel):
    """One scheduled job (the contract's ``SchedulerFact``).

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
        off_by: The switch that keeps it from firing; ``None`` when it fires.
    """

    id: Literal[
        "index-full",
        "index-enrich",
        "backfill-ids",
        "suggestions-refresh",
        "follow-detect",
        "search",
        "grab",
        "health-check",
        "seed-sweep",
        "seed-purge",
        "library-catalogue-refresh",
        "cross-seed-sweep",
        "owed-retry",
        "plex-watchlist-refresh",
        "rwk",
    ]
    enabled: bool
    cron: str
    last_at: float | None
    last_outcome: RunOutcome | None
    last_run_uid: str | None
    next_at: float | None
    state: reads.SchedulerState
    command: str
    off_by: _SchedulerOffOrNone

    @classmethod
    def from_fact(cls, fact: reads.SchedulerFact) -> SchedulerFact:
        """The wire's shape of a scheduled job.

        Args:
            fact: The job.

        Returns:
            The body.
        """
        return cls.model_validate(
            {
                "id": fact.id,
                "enabled": fact.enabled,
                "cron": fact.cron,
                "last_at": fact.last_at,
                "last_outcome": fact.last_outcome,
                "last_run_uid": fact.last_run_uid,
                "next_at": fact.next_at,
                "state": fact.state,
                "command": fact.command,
                "off_by": fact.off_by,
            }
        )


class JournalRow(ContractModel):
    """One entry of the journal of deletions (the contract's ``JournalRow``).

    Attributes:
        at: When, epoch seconds.
        op: What was done, as a code.
        path: To what.
        title: The medium's title, when the index knows it.
        kind: ``movie`` or ``show`` when the index knows the medium; the interface words a film's row and a
            show's differently.
        actor: What did it, as a code.
        run_uid: The run it belongs to.
        rewritten: What a ``metadata-refresh`` wrote over its previous copy, as codes; ``None`` when the row does
            not say, and for another operation.
        removed: What a ``delete`` removed, as a code; ``None`` for another operation.
        partial: Whether the act stopped part-way: some of it was done, the rest stayed.
        unconfirmed: Whether how the act ended is not known: it was begun and nothing says it done (it still runs,
            or its process stopped in the middle of it), or its call raised after it was made.
        renamed_to: The name a ``move`` gave; ``None`` for another operation, or when the row does not say.
        kept: What a correction did to a file of the folder it corrected, as a code; ``None`` for another act.
        act: What the lines of one act on one medium share, opaque; ``None`` for a line that stands alone.
    """

    at: float
    op: Literal["overwrite", "delete", "metadata-refresh", "move", "correction-closed"]
    path: str
    title: str | None
    kind: Literal["movie", "show", None] = None
    actor: Literal[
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
    ]
    run_uid: str | None
    rewritten: list[Literal["nfo", "artwork", "trailer", "subtitles", "other"]] | None = None
    removed: Literal[
        "download",
        "library-folder",
        "library-season",
        "library-leftover",
        "library-file",
        "index",
        "index-duplicate",
        "work",
        "quarantined",
        None,
    ] = None
    partial: bool = False
    unconfirmed: bool = False
    renamed_to: str | None = None
    kept: Literal["kept-apart", "vertical-trailer", "put-back", "given-back", "exchanged", "discarded", None] = None
    act: str | None = None


class DeletionJournal(ContractModel):
    """``readDeletionJournal``'s answer (the contract's ``DeletionJournal``).

    Attributes:
        total: The rows of the whole journal.
        rows: The page, newest first.
    """

    total: int
    rows: list[JournalRow]

    @classmethod
    def from_page(cls, page: reads.DeletionJournal) -> DeletionJournal:
        """The wire's shape of a page of the journal.

        Args:
            page: The page and the journal's total.

        Returns:
            The body.
        """
        return cls(
            total=page.total,
            rows=[
                JournalRow.model_validate(
                    {
                        "at": row.at,
                        "op": row.op,
                        "path": row.path,
                        "title": row.title,
                        "kind": row.kind,
                        "actor": row.actor,
                        "run_uid": row.run_uid,
                        "rewritten": row.rewritten,
                        "removed": row.removed,
                        "partial": row.partial,
                        "unconfirmed": row.unconfirmed,
                        "renamed_to": row.renamed_to,
                        "kept": row.kept,
                        "act": row.act,
                    }
                )
                for row in page.rows
            ],
        )

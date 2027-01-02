"""The supervisor's domain: a request to run, the lease that authorises starting it — and the rules they carry.

A :class:`RunRequest` is one asked run in the queue; its rules are methods, so no service holds an
``if`` on its state: coalescing (:meth:`~RunRequest.joins`), the legal moves
(:meth:`~RunRequest.wait`, :meth:`~RunRequest.admit`, :meth:`~RunRequest.record_worker`,
:meth:`~RunRequest.back_to_queue`, :meth:`~RunRequest.settle`, :meth:`~RunRequest.abandon`) and
staleness (:meth:`~RunRequest.stale`). A move the state machine does not allow raises
:class:`RunRequestStateError`: a programming error of the caller, never an answer on the wire.

The :class:`Lease` is the supervisor's authority to start a run: live until its expiry, claimable
once it is not, or once its holder is gone from this machine (another machine's lease only lapses).

Every timestamp is epoch ``time.time()``. The uid is typed (``RunUid``, in ``ids``).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from typing import Any, Final

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.core.identity import ItemId

#: Seconds between two heartbeats of a running worker.
HEARTBEAT_INTERVAL_S: Final = 30.0

#: A running request whose last heartbeat is older than this many seconds is stale (three heartbeats).
STALE_AFTER_S: Final = 3 * HEARTBEAT_INTERVAL_S

#: How long a claimed or renewed lease lives, in seconds.
LEASE_TTL_S: Final = 60.0

#: The kind of a lease the supervisor holds.
SUPERVISOR_HOLDER: Final = "supervisor"

#: The kind of a lease a hand command holds for its life.
COMMAND_HOLDER: Final = "command"


class RunKind(StrEnum):
    """What a request asks for."""

    PIPELINE = "pipeline"
    RESCRAPE = "rescrape"
    ACQUISITION = "acquisition"
    TUNNEL = "tunnel"
    #: A live write or destructive maintenance action.
    MAINTENANCE = "maintenance"
    #: A scheduled job, or a read-only or dry maintenance action.
    JOB = "job"
    #: One origin torrent offered to the other trackers.
    CROSS_SEED = "cross_seed"
    #: One act a person asked by hand while something held what it touches: a deletion, an abandon.
    ACT = "act"

    @property
    def lane(self) -> Lane:
        """The lane the supervisor admits this kind in.

        Returns:
            :attr:`Lane.ACQUISITION` for an acquisition pass, :attr:`Lane.TUNNEL` for a tunnel,
            :attr:`Lane.JOBS` for a job, :attr:`Lane.CROSS_SEED` for a cross-seed,
            :attr:`Lane.ACTS` for an act asked by hand, :attr:`Lane.PIPELINE` for the rest.
        """
        if self is RunKind.ACQUISITION:
            return Lane.ACQUISITION
        if self is RunKind.TUNNEL:
            return Lane.TUNNEL
        if self is RunKind.JOB:
            return Lane.JOBS
        if self is RunKind.CROSS_SEED:
            return Lane.CROSS_SEED
        if self is RunKind.ACT:
            return Lane.ACTS
        return Lane.PIPELINE


class Lane(StrEnum):
    """One queue the supervisor admits from (DESIGN O-5 A; K4b DESIGN § 2.3).

    The pipeline lane holds the runs, the rescrapes and the maintenance writes, whose admission is the
    exclusion: one at a time.
    The acquisition lane holds the detect, prime, search and grab passes, which take none: one at a
    time, beside the pipeline's, so a grab never waits behind a whole run, nor a run behind a grab.
    The tunnel lane holds the tunnels, each under its own tunnel lock: up to
    ``pipeline.tunnels.max_parallel`` at once, never beside a pipeline-lane request.
    The jobs lane holds the scheduled jobs and the maintenance actions that write nothing, which take no
    lock: two at once, at most one heavy job, never two identical ones.
    The cross-seed lane holds the cross-seed checks, which take no lock: one at a time, beside every
    other lane (K6 DESIGN § 2.5).
    The acts lane holds the acts asked by hand while something held what they touch (product-intent § 6): one
    at a time, before the pipeline lane's head, never beside a writer. The pipeline's pause does not hold it, as
    it holds no act that runs at once, and ``killPipeline`` never signals one.
    """

    PIPELINE = "pipeline"
    ACQUISITION = "acquisition"
    TUNNEL = "tunnel"
    JOBS = "jobs"
    CROSS_SEED = "cross_seed"
    ACTS = "acts"

    @property
    def kinds(self) -> tuple[RunKind, ...]:
        """The request kinds admitted in this lane.

        Returns:
            Every :class:`RunKind` whose :attr:`~RunKind.lane` is this one.
        """
        return tuple(kind for kind in RunKind if kind.lane is self)


class JobKind(StrEnum):
    """What an acquisition request runs."""

    DETECT = "detect"
    PRIME = "prime"
    SEARCH = "search"
    GRAB = "grab"
    #: « Vérifier maintenant »: a detection asked by a person, then the search and the grab of what it opened alone.
    CHECK = "check"
    #: RWK: one pass over the switched-on trackers, or one candidate of the last taken by hand.
    RATIO = "ratio"


class TunnelAction(StrEnum):
    """What a tunnel request asks of its tunnel."""

    #: Climb from the tunnel's first rung (or the one it was left on).
    START = "start"
    #: Climb on from the rung its block was lifted on.
    RESUME = "resume"
    #: Climb back from the scrape.
    RESCRAPE = "rescrape"


@dataclass(frozen=True)
class TunnelJob:
    """What a tunnel request is asked to run: one tunnel, from where its action says.

    Attributes:
        action: Start, resume or rescrape.
        tunnel_id: The tunnel (its opaque id, ``app.tunnels.model.TunnelId``).
    """

    action: TunnelAction
    tunnel_id: str


@dataclass(frozen=True)
class MaintenanceJob:
    """What a maintenance request, or a job request, is asked to run: one maintenance action.

    Attributes:
        action: The action's id in the maintenance catalogue.
        dry_run: Preview the action without modifying anything.
        options: The action's own options a hand command typed (``(("only", "actors"), ("disk", "d1"))``),
            each a registry option's name and value, sorted by name so two equal asks have equal text; none
            for an ask of the interface, which runs the whole action. A tuple, not a mapping: the job is hashed.
    """

    action: str
    dry_run: bool
    options: tuple[tuple[str, str | int | bool], ...] = ()


@dataclass(frozen=True)
class ScheduledJob:
    """What a job request is asked to run: one job of the schedule.

    Attributes:
        job: The job's id.
    """

    job: str


class CrossSeedAct(StrEnum):
    """What a cross-seed request does with its origin torrent."""

    #: Look for it on the other trackers.
    SEARCH = "search"
    #: Publish it on one tracker.
    UPLOAD = "upload"
    #: Have one tracker keep it as a draft.
    DRAFT = "draft"
    #: Ask one tracker what became of a publication or a draft.
    FOLLOW = "follow"


#: The acts a person confirms, each sending the torrent to a tracker once at most.
_PUBLISHING: Final = frozenset({CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT})


@dataclass(frozen=True)
class CrossSeedJob:
    """What a cross-seed request is asked to run: one origin torrent, offered elsewhere.

    Attributes:
        info_hash: The origin's hash.
        tracker: The one tracker asked; ``None`` for every tracker still due (a search only).
        by_hand: Whether a person asks it.
        act: Search, upload, draft or follow-up; a request stored without one is a search.
        sheet_digest: The digest of the sheet the person read; an upload or a draft only.
        asked_by: The account that confirmed it; an upload or a draft only.
    """

    info_hash: str
    tracker: str | None
    by_hand: bool
    act: CrossSeedAct = CrossSeedAct.SEARCH
    sheet_digest: str | None = None
    asked_by: str | None = None

    def __post_init__(self) -> None:
        """Refuse a job no worker could run.

        Raises:
            ValueError: An upload or a draft without its tracker, digest or account; a follow-up
                without its tracker.
        """
        if self.act in _PUBLISHING and None in (self.tracker, self.sheet_digest, self.asked_by):
            raise ValueError(f"a {self.act} needs a tracker, the sheet's digest and the account")
        if self.act is CrossSeedAct.FOLLOW and self.tracker is None:
            raise ValueError("a follow-up needs a tracker")


class ActVerb(StrEnum):
    """What an act asked by hand does once nothing holds what it touches."""

    #: Delete one library medium, as it was confirmed.
    DELETE_LIBRARY = "delete_library"
    #: Keep one folder of a medium several hold: the others are deleted.
    KEEP_FOLDER = "keep_folder"
    #: Move a staged medium into the quarantine.
    DISCARD_STAGED = "discard_staged"
    #: Remove a staged medium from the disk.
    DELETE_STAGED = "delete_staged"
    #: File a decision for a staged medium no match identified.
    ENQUEUE_STAGED = "enqueue_staged"
    #: End a journey whose medium is filed.
    ABANDON_JOURNEY = "abandon_journey"
    #: Rename an episode file of the library as the episode it is.
    CORRECT_EPISODE = "correct_episode"
    #: Put a corrected episode file back where it was.
    UNDO_CORRECTION = "undo_correction"
    #: Close a correction whose undo will not go: its files stay where they are.
    CLOSE_CORRECTION = "close_correction"
    #: Delete one entry of the staging's quarantine for good.
    DELETE_QUARANTINED = "delete_quarantined"
    #: Give a library folder back the files its correction moved out of it.
    RETURN_QUARANTINED = "return_quarantined"
    #: File a staged folder said to be no medium into a directory of its kind.
    RECLASSIFY_STAGED = "reclassify_staged"
    #: Put such a folder back where it came from.
    RESTORE_RECLASSIFIED = "restore_reclassified"
    #: Say that the match Plex made of a filed medium is the medium.
    CONFIRM_PLEX = "confirm_plex"
    #: Match it again in Plex with the identity held.
    CORRECT_PLEX = "correct_plex"


#: The acts on a journey whose medium is filed: they wait for its check, and never stop it.
WAITS_FOR_THE_CHECK: Final = frozenset({ActVerb.ABANDON_JOURNEY, ActVerb.CONFIRM_PLEX, ActVerb.CORRECT_PLEX})
#: Those of them that answer the match the check ends on.
ANSWERS_PLEX: Final = frozenset({ActVerb.CONFIRM_PLEX, ActVerb.CORRECT_PLEX})


@dataclass(frozen=True)
class HandAct:
    """What an act request is asked to do: one act, on one thing, with what its confirmation showed.

    Attributes:
        verb: The act.
        target: What it acts on, one text per thing: two asks of one verb on one target by one account are one act.
        title: The medium, for the screens.
        confirmed: What was confirmed, which the act's turn is judged against; plain JSON values.
        paths: The folders whose locks keep it from running, as the lock files are keyed.
        tunnel_id: The tunnel that carries what it acts on, whose worker keeps it from running.
    """

    verb: ActVerb
    target: str
    title: str
    confirmed: Mapping[str, Any]
    paths: tuple[str, ...] = ()
    tunnel_id: str | None = None


class RunTrigger(StrEnum):
    """Who asked: the codes the ``run_request.trigger`` column and the events carry."""

    COMPLETION = "completion"
    SAFETY_NET = "safety_net"
    MANUAL = "manual"
    WEB = "web"
    CLI = "cli"
    SCRAPE_RESOLVE = "scrape-resolve"
    #: Nobody asked: the consequence of another act (a reassign, a re-projection of the rights), asked as the system.
    SYSTEM = "system"
    #: A cadence came due.
    SCHEDULE = "schedule"


class RequestState(StrEnum):
    """Where a request stands in its life."""

    QUEUED = "queued"
    RUNNING = "running"
    SETTLED = "settled"


class Settlement(StrEnum):
    """How a request ended."""

    SUCCESS = "success"
    ERROR = "error"
    KILLED = "killed"
    INTERRUPTED = "interrupted"
    ABANDONED = "abandoned"


#: What ``items_held`` was stored as while the global lock stood: a row still waiting under it is read as the new name.
_LEGACY_ITEMS_HELD: Final = "pipeline_lock_held"


class WaitReason(StrEnum):
    """Why a queued request is not running yet; ``supervisor_absent`` is derived at read time, never stored."""

    BEHIND_RUN = "behind_run"
    #: An item lock (a resolve's, a tunnel's, a deletion's library folder) is live. Stored as ``items_held``;
    #: a row written before the rename (``pipeline_lock_held``) is read as this one.
    ITEMS_HELD = "items_held"
    PAUSED = "paused"
    WORKER_START_FAILED = "worker_start_failed"
    #: The day's cross-seed searches are spent.
    QUOTA_SPENT = "quota_spent"
    SUPERVISOR_ABSENT = "supervisor_absent"

    @classmethod
    def _missing_(cls, value: object) -> WaitReason | None:
        """Read a reason stored under a name this enum no longer has.

        Args:
            value: The stored text.

        Returns:
            ``ITEMS_HELD`` for ``pipeline_lock_held`` (the name it was stored under while the global lock
            stood); ``None`` for any other unknown text, which raises as an enum does.
        """
        if value == _LEGACY_ITEMS_HELD:
            return cls.ITEMS_HELD
        return None


@dataclass(frozen=True)
class RunOptions:
    """What a pipeline run or an item rescrape is asked to do.

    Attributes:
        dry_run: Preview the run without modifying files.
        skip_trailers: Skip the trailers step.
        continue_on_trailer_error: Carry on when the trailers step fails.
        no_post_maintenance: Skip the post-run maintenance.
        item_id: The ``media_item`` row of a rescrape; ``None`` for a pipeline run.
    """

    dry_run: bool = False
    skip_trailers: bool = False
    continue_on_trailer_error: bool = False
    no_post_maintenance: bool = False
    item_id: ItemId | None = None


@dataclass(frozen=True)
class AcquisitionJob:
    """What an acquisition request is asked to run: one pass of the acquisition engine, whole or for one follow.

    A ``prime`` is the amorce of one follow: its detect, then its search, then its grab. A ``check`` is the
    detection a person asks: its detect, then the search and the grab of the rows that detect opened, and of no
    other (the operator, 2026-12-26). The scheduled detection stays a ``detect``. A ``search`` of one follow is a
    person's: its grab follows (:attr:`asked_by_hand`); the scheduled one, of every follow, takes nothing.

    Attributes:
        kind: The pass.
        followed_id: The follow the pass is scoped to (its ``followed_series`` row); ``None`` for a whole pass
            (the scheduled ones, DESIGN O-15 B).
        limit: The most items the pass attempts; ``None`` for no cap. A search or a grab only.
        release: The release name the grab is asked to take; ``None`` for the engine's own pick.
            A grab of one follow only.
        wanted_id: The ``wanted`` row the person's pick was made on, the one row the named release is asked
            of; ``None`` finds it from the stored candidates. Beside a release only.
        release_id: The handle of the very release picked on that row, so two releases published under one
            name are two asks and only the one picked is taken. Beside a wanted row only.
        account: The account a ``check`` is held to: it passes over the follows that account asked for, and no
            other; ``None`` for every follow. A check only.
        wanted_ids: The only rows a ``prime`` works on: those a change of the follow's profile made due again.
            It then detects nothing, and searches and grabs no other row. Empty for the whole amorce.
        candidate: The candidate of RWK's last pass a ``ratio`` takes by hand; ``None`` for a pass.
    """

    kind: JobKind
    followed_id: int | None = None
    limit: int | None = None
    release: str | None = None
    wanted_id: int | None = None
    release_id: str | None = None
    account: str | None = None
    wanted_ids: tuple[int, ...] = ()
    candidate: str | None = None

    @property
    def asked_by_hand(self) -> bool:
        """Whether it is a search of one acquisition: a person's own ask, which takes what it finds at once.

        The operator, 2026-12-31: whoever taps « Chercher ce qui manque » wants it now, not at the next scheduled
        pass, up to twelve hours later.

        Returns:
            It.
        """
        return self.kind is JobKind.SEARCH and self.followed_id is not None

    @property
    def grabs(self) -> bool:
        """Whether it takes releases, which only a connected torrent client allows.

        Returns:
            It.
        """
        return self.asked_by_hand or self.kind in (JobKind.GRAB, JobKind.PRIME, JobKind.CHECK)

    def __post_init__(self) -> None:
        """Refuse a job no pass can run.

        Raises:
            ValueError: A ``prime`` with no follow, a limit on a pass that takes none or below 1, a release
                on anything but the grab of one follow, a wanted row with no release, a release handle with no
                wanted row, a check of one follow, an account on anything but a check, rows on anything but a prime.
        """
        if self.candidate is not None and self.kind is not JobKind.RATIO:
            raise ValueError("only RWK takes a candidate")
        if self.wanted_ids and self.kind is not JobKind.PRIME:
            raise ValueError("only a prime is held to the rows it is given")
        if self.kind is JobKind.CHECK and self.followed_id is not None:
            raise ValueError("a check passes over the follows, not over one: its amorce is a prime")
        if self.account is not None and self.kind is not JobKind.CHECK:
            raise ValueError("only a check is held to one account's follows")
        if self.kind is JobKind.PRIME and self.followed_id is None:
            raise ValueError("a prime is the amorce of one follow: it needs a followed_id")
        if self.limit is not None and (self.limit < 1 or self.kind not in (JobKind.SEARCH, JobKind.GRAB)):
            raise ValueError(f"a limit is a positive cap on a search or a grab, not {self.limit} on a {self.kind}")
        if self.release is not None and (self.kind is not JobKind.GRAB or self.followed_id is None):
            raise ValueError("a release is asked of the grab of one follow")
        if self.wanted_id is not None and self.release is None:
            raise ValueError("a wanted row binds a named release: it needs a release")
        if self.release_id is not None and self.wanted_id is None:
            raise ValueError("a release handle names a release on one wanted row: it needs a wanted_id")


#: What a request may be asked to do, by one kind or another.
type Asked = RunOptions | AcquisitionJob | TunnelJob | MaintenanceJob | ScheduledJob | CrossSeedJob | HandAct

#: What each kind may carry.
_CARRIES: Final[dict[RunKind, tuple[type[Asked], ...]]] = {
    RunKind.PIPELINE: (RunOptions,),
    RunKind.RESCRAPE: (RunOptions,),
    RunKind.ACQUISITION: (AcquisitionJob,),
    RunKind.TUNNEL: (TunnelJob,),
    RunKind.MAINTENANCE: (MaintenanceJob,),
    RunKind.JOB: (ScheduledJob, MaintenanceJob),
    RunKind.CROSS_SEED: (CrossSeedJob,),
    RunKind.ACT: (HandAct,),
}


def _canonical(options: Asked) -> str:
    """The canonical text of what a request asks: sorted keys, so two equal asks have equal text.

    Args:
        options: The run's flags, or the acquisition, tunnel, maintenance, scheduled or cross-seed job, or the act.

    Returns:
        Its JSON.
    """
    data = asdict(options)
    if isinstance(options, MaintenanceJob) and not options.options:
        # An ask with no option keeps the text it always had: a supervisor older than the options field reads it,
        # and an ask already waiting joins an equal one.
        del data["options"]
    if isinstance(options, AcquisitionJob) and options.account is None:
        # The same for an acquisition pass over every follow, which names no account.
        del data["account"]
    if isinstance(options, AcquisitionJob) and not options.wanted_ids:
        # And for one held to no row in particular.
        del data["wanted_ids"]
    if isinstance(options, AcquisitionJob) and options.candidate is None:
        # And for every pass but RWK's take of one candidate.
        del data["candidate"]
    return json.dumps(data, sort_keys=True)


class ReleaseChosen(Exception):
    """A release is picked on a wanted row whose release was picked already, by a request not ended yet."""


class RunRequestStateError(Exception):
    """A request was asked to make a move its state does not allow (a programming error, never a wire answer)."""


@dataclass
class RunRequest:
    """One asked run in the queue; it carries the rules of its own life.

    Attributes:
        uid: Its key.
        kind: A pipeline run, an item rescrape, an acquisition pass, a tunnel, a maintenance write, a job
            or a cross-seed.
        trigger: Who asked.
        options_json: What was asked, canonical (sorted keys): two equal asks have equal text.
        asked_by: The account that asked.
        asked_at: When it was asked (epoch); the queue is FIFO on it.
        state: Queued, running or settled.
        admitted_at: When it was admitted (epoch), just before its worker is started; ``None`` while queued.
        worker_pid: Its worker's process id; ``None`` while queued, and while running until the
            started worker's pid is recorded.
        heartbeat_at: The worker's last sign of life (epoch); ``None`` while queued.
        settled_at: When it ended (epoch); ``None`` until settled.
        settlement: How it ended; ``None`` until settled.
        wait_reason: Why it waits, when it does; ``None`` otherwise.
        child_pid: The process its worker spawned to run its command (a maintenance write), recorded by the
            worker at spawn through the repository's ``record_child``, never through ``save``; ``None``
            for every other request and until the worker spawned. It outlives a worker killed outright.
        outcome_json: What became of an act, written by its worker through the repository's
            ``record_outcome``, never through ``save``; ``None`` for every other request.
        read_state: The state the request was last read or saved in (not part of its identity): the
            repository's compare-and-set writes only over a row still in that state.
    """

    uid: RunUid
    kind: RunKind
    trigger: RunTrigger
    options_json: str
    asked_by: AccountId
    asked_at: float
    state: RequestState = RequestState.QUEUED
    admitted_at: float | None = None
    worker_pid: int | None = None
    heartbeat_at: float | None = None
    settled_at: float | None = None
    settlement: Settlement | None = None
    wait_reason: WaitReason | None = None
    child_pid: int | None = None
    outcome_json: str | None = None
    read_state: RequestState = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Remember the state the request was built in (a stored row, or a new ask)."""
        self.read_state = self.state

    @classmethod
    def ask(
        cls,
        kind: RunKind,
        trigger: RunTrigger,
        options: Asked,
        asked_by: AccountId,
        now: float,
        uid: RunUid | None = None,
    ) -> RunRequest:
        """Make a new request, queued.

        Args:
            kind: A pipeline run, an item rescrape, an acquisition pass, a tunnel, a maintenance write,
                a job or a cross-seed.
            trigger: Who asks.
            options: What the run is asked to do: an :class:`AcquisitionJob` for an acquisition pass,
                a :class:`TunnelJob` for a tunnel, a :class:`MaintenanceJob` for a maintenance write,
                a :class:`ScheduledJob` or a :class:`MaintenanceJob` for a job, a :class:`CrossSeedJob`
                for a cross-seed, :class:`RunOptions` for the others.
            asked_by: The account that asks.
            now: The epoch of the ask.
            uid: The request's key when the caller already minted one (it is kept); ``None`` for a new one.

        Returns:
            The queued request, under *uid* or a fresh uid.

        Raises:
            ValueError: If *options* is not the kind of options *kind* takes.
        """
        if type(options) not in _CARRIES[kind]:
            raise ValueError(f"a {kind} request cannot carry {type(options).__name__}")
        return cls(
            uid=RunUid(uuid.uuid4().hex) if uid is None else uid,
            kind=kind,
            trigger=trigger,
            options_json=_canonical(options),
            asked_by=asked_by,
            asked_at=now,
        )

    @property
    def options(self) -> RunOptions:
        """What a pipeline run or a rescrape was asked, parsed back from its canonical text.

        Raises:
            RunRequestStateError: If this is neither: an acquisition request carries a :attr:`job`, a
                tunnel a :attr:`tunnel_job`, a maintenance write or a job an :attr:`asked_job`.
        """
        if self.kind not in (RunKind.PIPELINE, RunKind.RESCRAPE):
            raise RunRequestStateError(f"request {self.uid} is a {self.kind}: it carries a job, not options")
        data = json.loads(self.options_json)
        if data["item_id"] is not None:
            data["item_id"] = ItemId(data["item_id"])
        return RunOptions(**data)

    @property
    def job(self) -> AcquisitionJob:
        """What an acquisition pass was asked, parsed back from its canonical text.

        Raises:
            RunRequestStateError: If this is not an acquisition request.
        """
        if self.kind is not RunKind.ACQUISITION:
            raise RunRequestStateError(f"request {self.uid} is a {self.kind}: it carries options, not a job")
        data = json.loads(self.options_json)
        rows = tuple(data.pop("wanted_ids", ()))
        return AcquisitionJob(kind=JobKind(data.pop("kind")), wanted_ids=rows, **data)

    @property
    def is_check(self) -> bool:
        """Whether this is a person's check: a detection, then the search and the grab of what it opened."""
        return self.kind is RunKind.ACQUISITION and self.job.kind is JobKind.CHECK

    @property
    def takes_up_running(self) -> bool:
        """Whether an equal request already running answers this one: a check, or a person's pick of a release."""
        return self.is_check or self.picked_row is not None

    @property
    def picked_row(self) -> int | None:
        """The wanted row a person picked a release for with this request; ``None`` for any other request."""
        return self.job.wanted_id if self.kind is RunKind.ACQUISITION else None

    @property
    def tunnel_job(self) -> TunnelJob:
        """What a tunnel request was asked, parsed back from its canonical text.

        Raises:
            RunRequestStateError: If this is not a tunnel request.
        """
        if self.kind is not RunKind.TUNNEL:
            raise RunRequestStateError(f"request {self.uid} is a {self.kind}: it carries no tunnel job")
        data = json.loads(self.options_json)
        return TunnelJob(action=TunnelAction(data["action"]), tunnel_id=str(data["tunnel_id"]))

    @property
    def asked_job(self) -> MaintenanceJob | ScheduledJob:
        """What a maintenance write or a job was asked, parsed back from its canonical text.

        Raises:
            RunRequestStateError: If this is neither a maintenance request nor a job.
        """
        if self.kind not in (RunKind.MAINTENANCE, RunKind.JOB):
            raise RunRequestStateError(f"request {self.uid} is a {self.kind}: it carries no maintenance or job")
        data = json.loads(self.options_json)
        if "job" in data:
            return ScheduledJob(**data)
        options = tuple((str(name), value) for name, value in data.pop("options", ()))
        return MaintenanceJob(options=options, **data)

    @property
    def cross_seed_job(self) -> CrossSeedJob:
        """What a cross-seed request was asked, parsed back from its canonical text.

        Raises:
            RunRequestStateError: If this is not a cross-seed request.
        """
        if self.kind is not RunKind.CROSS_SEED:
            raise RunRequestStateError(f"request {self.uid} is a {self.kind}: it carries no cross-seed job")
        data = json.loads(self.options_json)
        act = CrossSeedAct(data.pop("act", CrossSeedAct.SEARCH))
        return CrossSeedJob(act=act, **data)

    @property
    def hand_act(self) -> HandAct:
        """What an act request was asked, parsed back from its canonical text.

        Raises:
            RunRequestStateError: If this is not an act request.
        """
        if self.kind is not RunKind.ACT:
            raise RunRequestStateError(f"request {self.uid} is a {self.kind}: it carries no act")
        data = json.loads(self.options_json)
        return HandAct(verb=ActVerb(data.pop("verb")), paths=tuple(data.pop("paths")), **data)

    @property
    def cross_seed_rank(self) -> int:
        """Where a cross-seed request stands in its lane, the lowest first (K6 DESIGN § 2.5).

        Returns:
            0 for one asked by hand, an upload and a draft included, 1 for a completion's, 2 for the
            schedule's and any other.

        Raises:
            RunRequestStateError: If this is not a cross-seed request.
        """
        job = self.cross_seed_job
        if job.by_hand or job.act in _PUBLISHING:
            return 0
        return 1 if self.trigger is RunTrigger.COMPLETION else 2

    def joins(self, other: RunRequest) -> bool:
        """Whether this ask is answered by *other*, a request already in the queue.

        A pipeline run sweeps the whole staging, so an ask equal in kind and options to a request
        still queued joins it; a running one does not absorb it (new arrivals may have come). An
        acquisition pass follows the same rule (a running pass has already read the queue it works
        on), and so do a maintenance write and a job: another action, mode or job is another ask. A CHECK
        joins a running one too: a second tap is the same check, whose figures are read under one uid. So does a
        PICK of the very release the running one takes: there is nothing left for a second one to take.
        A rescrape joins a queued or a running request of the same item. A tunnel ask joins a
        queued or a running request of the same tunnel (the tunnel's state is in ``app.db``: the
        request that runs it reads it as the ask left it) — save a tunnel rescrape, which joins only
        a rescrape: a start or a resume may run past the scrape, so it is no duplicate of one. A
        cross-seed search or follow-up joins a queued request of the same act, hash and tracker,
        whoever asked either (:meth:`promote` keeps the higher rank); an ask for every tracker is not
        an ask for one. An upload or a draft joins nothing: its asker's service refuses a second one.
        An act joins a queued or a running one of the same account, verb and target: several deletions of one
        medium are one (:meth:`confirm_again` gives the queued one what was confirmed last). Another account's is
        an act of its own, or it could neither see, take back nor learn the end of what it asked.
        Never a refusal: an ask that does not join is queued.

        Args:
            other: The request to join.

        Returns:
            ``True`` when *other* answers this ask.
        """
        if self.kind is not other.kind:
            return False
        if self.kind is RunKind.TUNNEL:
            mine, theirs = self.tunnel_job, other.tunnel_job
            return (
                theirs.tunnel_id == mine.tunnel_id
                and other.state in (RequestState.QUEUED, RequestState.RUNNING)
                and (mine.action is not TunnelAction.RESCRAPE or theirs.action is TunnelAction.RESCRAPE)
            )
        if self.kind is RunKind.RESCRAPE:
            item_id = self.options.item_id
            return (
                item_id is not None
                and other.options.item_id == item_id
                and other.state in (RequestState.QUEUED, RequestState.RUNNING)
            )
        if self.kind is RunKind.CROSS_SEED:
            asked, queued = self.cross_seed_job, other.cross_seed_job
            return (
                asked.act not in _PUBLISHING
                and other.state is RequestState.QUEUED
                and (queued.act, queued.info_hash, queued.tracker) == (asked.act, asked.info_hash, asked.tracker)
            )
        if self.kind is RunKind.ACT:
            mine_act, their_act = self.hand_act, other.hand_act
            theirs_said = (other.asked_by, their_act.verb, their_act.target)
            same = theirs_said == (self.asked_by, mine_act.verb, mine_act.target)
            return same and other.state in (RequestState.QUEUED, RequestState.RUNNING)
        joinable = (RequestState.QUEUED, RequestState.RUNNING) if self.takes_up_running else (RequestState.QUEUED,)
        return other.state in joinable and other.options_json == self.options_json

    def promote(self, asked: RunRequest) -> bool:
        """Give a queued cross-seed request the rank of an ask that joins it, when that one is higher.

        The one request left then runs as the higher of the two asks: a search a person asks is never
        left behind the schedule's, nor loses its ``by_hand``.

        Args:
            asked: The ask that joins this request.

        Returns:
            ``True`` when this request took the ask's trigger and ``by_hand``.

        Raises:
            RunRequestStateError: If either is not a cross-seed request, or this one is not queued.
        """
        self._require(RequestState.QUEUED, "promote")
        if asked.cross_seed_rank >= self.cross_seed_rank:
            return False
        self.trigger = asked.trigger
        self.options_json = asked.options_json
        return True

    @property
    def holds_rows(self) -> bool:
        """Whether it is an acquisition pass held to the rows it was given (a season tapped, a profile changed)."""
        return self.kind is RunKind.ACQUISITION and bool(self.job.wanted_ids)

    def taken_up(self, asked: RunRequest) -> bool:
        """Give a queued repair the application asked by itself to the person who asks the same: it is then theirs.

        A queued pass held to rows asked again takes the instant of the last ask, which is its turn.

        Args:
            asked: The ask that joins this request.

        Returns:
            ``True`` when this request took the ask's trigger and its asker, or its instant.
        """
        if self.state is RequestState.QUEUED and self.holds_rows:
            self.asked_at = asked.asked_at
            return True
        if (
            self.kind is not RunKind.RESCRAPE
            or self.state is not RequestState.QUEUED
            or self.trigger is not RunTrigger.SYSTEM
            or asked.trigger is RunTrigger.SYSTEM
        ):
            return False
        self.trigger = asked.trigger
        self.asked_by = asked.asked_by
        return True

    def confirm_again(self, asked: RunRequest) -> bool:
        """Give a queued act what its asker confirmed again: the last confirmation is the one it is judged by.

        Args:
            asked: The ask that joins this act.

        Returns:
            ``True`` when this act took the ask's confirmation.

        Raises:
            RunRequestStateError: If this act is not queued.
        """
        self._require(RequestState.QUEUED, "confirm again")
        if asked.options_json == self.options_json:
            return False
        self.options_json = asked.options_json
        return True

    def stops_also(self, stopped: list[str]) -> None:
        """Record the tunnels a running act stopped at its turn: those it sets going again when it is taken back.

        Args:
            stopped: Every tunnel it stopped.

        Raises:
            RunRequestStateError: If this act is not running.
        """
        self._require(RequestState.RUNNING, "record the stops of")
        act = self.hand_act
        self.options_json = _canonical(replace(act, confirmed={**act.confirmed, "stopped": stopped}))

    def wait(self, reason: WaitReason) -> None:
        """Record why it still waits: it stays ``queued``.

        Args:
            reason: Why it waits; never ``supervisor_absent``, which is derived at read time.

        Raises:
            RunRequestStateError: If it is not queued.
            ValueError: If *reason* is ``supervisor_absent``.
        """
        self._require(RequestState.QUEUED, "wait")
        if reason is WaitReason.SUPERVISOR_ABSENT:
            raise ValueError(f"{reason} is derived at read time, never recorded on request {self.uid}")
        self.wait_reason = reason

    def admit(self, pid: int | None, now: float) -> None:
        """Start it: ``queued`` → ``running``, under its worker's process id.

        The supervisor admits with no pid, saves, and only then starts the worker
        (:meth:`record_worker` names it): a worker never runs on a request still queued.

        Args:
            pid: The worker's process id; ``None`` while the worker is not started yet.
            now: The epoch of the admission; also its first heartbeat.

        Raises:
            RunRequestStateError: If it is not queued.
        """
        self._require(RequestState.QUEUED, "admit")
        self.state = RequestState.RUNNING
        self.worker_pid = pid
        self.admitted_at = now
        self.heartbeat_at = now
        self.wait_reason = None

    def record_worker(self, pid: int) -> None:
        """Name the worker started for it, once the admission was saved.

        Args:
            pid: The worker's process id.

        Raises:
            RunRequestStateError: If it is not running.
        """
        self._require(RequestState.RUNNING, "record the worker of")
        self.worker_pid = pid

    def rescrape_instead(self) -> None:
        """Turn a queued tunnel request into a rescrape of its tunnel: the rescrape asked over it runs in its place.

        Raises:
            RunRequestStateError: If it is not a tunnel request, or not queued (a running one may be
                past the scrape: the rescrape is then a request of its own).
        """
        self._require(RequestState.QUEUED, "turn into a rescrape")
        self.options_json = _canonical(TunnelJob(TunnelAction.RESCRAPE, self.tunnel_job.tunnel_id))

    def back_to_queue(self, reason: WaitReason) -> None:
        """Send it back: ``running`` → ``queued`` (its worker found an item held), waiting for *reason*.

        Args:
            reason: Why it waits.

        Raises:
            RunRequestStateError: If it is not running.
        """
        self._require(RequestState.RUNNING, "send back")
        self.state = RequestState.QUEUED
        self.worker_pid = None
        self.admitted_at = None
        self.heartbeat_at = None
        self.wait_reason = reason

    def settle(self, settlement: Settlement, now: float) -> None:
        """End it: ``running`` → ``settled``.

        Args:
            settlement: How it ended.
            now: The epoch it ended.

        Raises:
            RunRequestStateError: If it is not running.
        """
        self._require(RequestState.RUNNING, "settle")
        self.state = RequestState.SETTLED
        self.settlement = settlement
        self.settled_at = now

    def abandon(self, now: float) -> None:
        """Give it up before any worker ran: ``queued`` → ``settled`` (``abandoned``), never admitted.

        Args:
            now: The epoch it was given up.

        Raises:
            RunRequestStateError: If it is not queued.
        """
        self._require(RequestState.QUEUED, "abandon")
        self.state = RequestState.SETTLED
        self.settlement = Settlement.ABANDONED
        self.settled_at = now
        self.wait_reason = None

    def wait_again(self) -> None:
        """Queue it again at its place, the act that gave it up undone: ``settled`` (``abandoned``) → ``queued``.

        Raises:
            RunRequestStateError: If it ended any other way.
        """
        self._require(RequestState.SETTLED, "wait_again")
        if self.settlement is not Settlement.ABANDONED:
            raise RunRequestStateError(f"wait_again of request {self.uid} refused: it ended {self.settlement}")
        self.state = RequestState.QUEUED
        self.settlement = None
        self.settled_at = None

    def stale(self, now: float) -> bool:
        """Whether it is running and its worker has not shown a sign of life for three heartbeats.

        Args:
            now: The epoch to judge at.

        Returns:
            ``True`` when it is running and its last heartbeat is older than ``STALE_AFTER_S``.
        """
        if self.state is not RequestState.RUNNING or self.heartbeat_at is None:
            return False
        return now - self.heartbeat_at > STALE_AFTER_S

    def _require(self, state: RequestState, move: str) -> None:
        """Refuse a move out of any state but *state*.

        Args:
            state: The one state the move starts from.
            move: The move's name, for the message.

        Raises:
            RunRequestStateError: If the request is not in *state*.
        """
        if self.state is not state:
            raise RunRequestStateError(f"cannot {move} request {self.uid}: it is {self.state}, not {state}")


@dataclass(frozen=True)
class Lease:
    """The supervisor's authority to start a run: at most one exists.

    Attributes:
        holder_pid: The supervisor's process id.
        holder_host: The machine it runs on.
        taken_at: When it was first claimed (epoch).
        renewed_at: When it was last renewed (epoch).
        expires_at: When it lapses (epoch).
        holder_kind: Who holds it: :data:`SUPERVISOR_HOLDER` (every lease stored before the column, and
            the default) or :data:`COMMAND_HOLDER`, a hand command that took it for its life.
        holder_command: The command's name when a command holds it; ``None`` for the supervisor.
    """

    holder_pid: int
    holder_host: str
    taken_at: float
    renewed_at: float
    expires_at: float
    holder_kind: str = SUPERVISOR_HOLDER
    holder_command: str | None = None

    def live(self, now: float) -> bool:
        """Whether it still authorises its holder.

        Args:
            now: The epoch to judge at.

        Returns:
            ``True`` while *now* is before its expiry.
        """
        return self.expires_at > now

    def supervised(self, now: float) -> bool:
        """Whether a supervisor holds it live: the authority that starts what waits in the queue.

        A hand command holds the lease for its life too (:data:`COMMAND_HOLDER`), but it starts nothing
        that is queued: a reader asking whether the supervisor answers must not take it for one.

        Args:
            now: The epoch to judge at.

        Returns:
            ``True`` while the lease is live and a supervisor's.
        """
        return self.holder_kind == SUPERVISOR_HOLDER and self.live(now)

    def claimable(self, now: float, pid_alive: Callable[[int], bool], this_host: str) -> bool:
        """Whether another supervisor may take it over: it has lapsed, or its holder is gone from this machine.

        A process id only means something on its own machine, so the dead-holder takeover (PM2
        restarts the supervisor at once) applies to this machine's lease only; another host's
        lease is claimable on expiry alone.

        Args:
            now: The epoch to judge at.
            pid_alive: Whether a process id names a live process of this machine.
            this_host: The host of the would-be claimer.

        Returns:
            ``True`` when it is not live, or it is this host's and its holder process no longer runs.
        """
        if not self.live(now):
            return True
        return self.holder_host == this_host and not pid_alive(self.holder_pid)

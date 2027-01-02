"""``RunService``: the one in-process enqueue every starter of a run converges on.

The web, the CLI and the watcher ask a run (or an item rescrape, an acquisition pass, a maintenance
action, a scheduled job or a cross-seed check) here; the supervisor's lease is the only authority that
starts it. An ask never fails for lack of room: an equal ask waiting in the queue answers it (it is joined, the same uid
comes back), else it is queued; a caller that brings its own uid follows that uid's run and joins no
other request. What joins what is the model's rule
(:meth:`~personalscraper.app.supervisor.model.RunRequest.joins`); this service looks for the candidate
and writes, in one ``BEGIN IMMEDIATE`` transaction so two concurrent equal asks cannot both queue. One
caller's ask is strict instead: a guarded maintenance ask is refused, not joined, when an identical
request waits or runs.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Final, Literal, Protocol

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import authorise, requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import AnyOf, Right
from personalscraper.app.errors import AppConflict, AppForbidden, AppNotFound, AppValidationError, RefusalCode
from personalscraper.app.maintenance.registry import MaintenanceAction
from personalscraper.app.schedulers.jobs import PASS_JOBS
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.admission import WritingLanes
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    ActVerb,
    CrossSeedAct,
    CrossSeedJob,
    HandAct,
    JobKind,
    Lane,
    MaintenanceJob,
    ReleaseChosen,
    RequestState,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    ScheduledJob,
)
from personalscraper.conf.models.pipeline import TunnelsConfig
from personalscraper.conf.models.schedules import JobId
from personalscraper.core.identity import ItemId
from personalscraper.logger import get_logger

log = get_logger("app.supervisor.service")

#: The contract's ``PipelineState`` subset an ask is answered with; ``idle`` only for a promised uid
#: whose request is already settled (nothing runs for it).
PipelineAnswer = Literal["queued", "running", "idle"]

#: How an ask is answered, by the state of the request it joins (the pipeline's and the tunnels' services).
ANSWERS: Final[dict[RequestState, PipelineAnswer]] = {
    RequestState.QUEUED: "queued",
    RequestState.RUNNING: "running",
    RequestState.SETTLED: "idle",
}


#: The operations whose rights open each acquisition pass: the ones a caller holds to ask it. A ``prime``
#: is asked by the use case that made a follow take work (DESIGN § 2.3 and § 2.7: create, restore, update
#: or lift the pause of a follow, grab a season), under theirs.
_JOB_OPERATIONS: Final[dict[JobKind, tuple[str, ...]]] = {
    JobKind.DETECT: ("runDetection",),
    JobKind.CHECK: ("runDetection",),
    JobKind.SEARCH: ("searchForFollow",),
    JobKind.GRAB: ("grabForFollow",),
    JobKind.PRIME: (
        "createFollow",
        "restoreFollow",
        "updateFollow",
        "grabSeasonForFollow",
        "setAcquisitionPause",
        "resumeSeason",
        "setAcquisitionProfile",
    ),
    JobKind.RATIO: ("runRatioPass", "takeRatioCandidate"),
}


#: The contract operation each act asked by hand is: whose right it asks, when it is asked and at its turn.
ACT_OPERATIONS: Final[Mapping[ActVerb, str]] = {
    ActVerb.DELETE_LIBRARY: "deleteLibraryItems",
    ActVerb.KEEP_FOLDER: "keepLibraryFolder",
    ActVerb.DISCARD_STAGED: "discardStagedMedia",
    ActVerb.DELETE_STAGED: "deleteStagedMedia",
    ActVerb.ENQUEUE_STAGED: "enqueueForResolution",
    ActVerb.ABANDON_JOURNEY: "abandonJourney",
    ActVerb.CORRECT_EPISODE: "correctEpisode",
    ActVerb.UNDO_CORRECTION: "undoEpisodeCorrection",
    ActVerb.CLOSE_CORRECTION: "dismissEpisodeCorrection",
    ActVerb.DELETE_QUARANTINED: "deleteQuarantined",
    ActVerb.RETURN_QUARANTINED: "returnQuarantined",
    ActVerb.RECLASSIFY_STAGED: "reclassifyStagedMedia",
    ActVerb.RESTORE_RECLASSIFIED: "restoreReclassifiedMedia",
    ActVerb.CONFIRM_PLEX: "resolvePlexMatch",
    ActVerb.CORRECT_PLEX: "resolvePlexMatch",
}


def _job_requirement(job_kind: JobKind) -> AnyOf:
    """The rights any one of which opens an acquisition pass.

    Args:
        job_kind: The pass.

    Returns:
        The union of the rights of its operations (:data:`_JOB_OPERATIONS`), read from the one table.
    """
    rights: set[Right] = set()
    for operation in _JOB_OPERATIONS[job_kind]:
        requirement = OPERATION_RIGHTS[operation]
        assert isinstance(requirement, AnyOf), f"{operation} is right-gated"
        rights |= requirement.rights
    return AnyOf(frozenset(rights))


class RequesterLookup(Protocol):
    """Who asked for a follow: what ``ask_acquisition`` needs of ``acquire.db``."""

    def requesters_of(self, followed_id: int) -> Collection[str]:
        """The accounts that asked for a follow.

        Args:
            followed_id: The follow's ``followed_series`` row.

        Returns:
            Their account ids; empty when nobody did (or the follow does not exist).
        """
        ...


@dataclass(frozen=True)
class RunAsked:
    """The answer to an ask.

    Attributes:
        uid: The request that answers it: the new one, or the one joined.
        state: ``running`` when the request answering already runs (a joined rescrape, or a promised
            uid's request), ``idle`` when a promised uid's request is already settled, else ``queued``.
        joined: ``True`` when the ask was answered by a request already in the queue (or settled) instead
            of queueing one.
    """

    uid: RunUid
    state: PipelineAnswer
    joined: bool


@dataclass(frozen=True)
class QueueView:
    """The queue as one read sees it (K8's seam).

    ``running`` and ``queued`` are the pipeline lane's (the runs and the rescrapes), what the watcher and
    ``run`` have always read; the acquisition lane's are beside them.

    Attributes:
        running: The pipeline-lane request being run, or ``None``.
        queued: The pipeline-lane requests still waiting, oldest ask first.
        lease_live: Whether a supervisor's lease is live, so a queued request will be started.
        acquisition_running: The acquisition-lane request being run, or ``None``.
        acquisition_queued: The acquisition-lane requests still waiting, oldest ask first.
    """

    running: RunRequest | None
    queued: tuple[RunRequest, ...]
    lease_live: bool
    acquisition_running: RunRequest | None = None
    acquisition_queued: tuple[RunRequest, ...] = ()


def _takes(joined: RunRequest, asked: RunRequest, *, promised: bool) -> bool:
    """Give a request what an ask that joins it changes in it: its rank, its asker or its confirmation.

    Args:
        joined: The request already queued or running.
        asked: The ask, of the same kind.
        promised: Whether the ask's uid was supplied by its caller.

    Returns:
        ``True`` when the request changed and is to be written.
    """
    if asked.kind is RunKind.CROSS_SEED:
        return not promised and joined.promote(asked)
    if asked.kind is RunKind.ACT:
        return joined.state is RequestState.QUEUED and joined.confirm_again(asked)
    return joined.taken_up(asked)


class RunService:
    """Asks runs and rescrapes into the queue, and reads it."""

    def __init__(
        self,
        *,
        store: AppStore,
        data_dir: Path,
        clock: Callable[[], float] = time.time,
        requesters: RequesterLookup | None = None,
        tunnels: TunnelsConfig | None = None,
    ) -> None:
        """Build the service; nothing is opened until the first call.

        Args:
            store: The environment's ``app.db``, opened on first use.
            data_dir: The pipeline data directory.
            clock: The epoch clock.
            requesters: Who asked for a follow, to judge an ask's target; ``None`` knows nobody, so only
                an actor holding ``acquisition.pilot.any`` may ask a pass scoped to a follow.
            tunnels: The tunnels' switch and bound (``pipeline.tunnels``); ``None`` is their default, off.
        """
        self._store = store
        self._data_dir = data_dir
        self._clock = clock
        self._requesters = requesters
        self._lanes = WritingLanes(store=store, data_dir=data_dir, tunnels=tunnels or TunnelsConfig(), clock=clock)

    @requires("runPipeline")
    def ask_run(self, actor: Actor, *, trigger: RunTrigger, options: RunOptions, uid: RunUid | None = None) -> RunAsked:
        """Ask a pipeline run: join the equal one waiting, else queue it.

        Args:
            actor: Who asks; needs the right to pilot the pipeline.
            trigger: What the ask comes from.
            options: What the run is asked to do.
            uid: The request's key when the caller already promised one (v0's run uid). The caller
                follows THAT uid's run, so the ask never joins another request: it is queued under
                this uid, or, when the uid is already in the queue, it is a retry and that request
                answers it (``joined``, its own state: ``queued``, ``running``, or ``idle`` once
                settled), nothing being inserted.

        Returns:
            The request answering the ask.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``,
                before anything is written.
        """
        asked = RunRequest.ask(RunKind.PIPELINE, trigger, options, actor.account_id, self._clock(), uid)
        return self._ask(asked, promised=uid is not None)

    @requires("rescrapeMedia")
    def ask_rescrape(self, actor: Actor, *, item_id: ItemId, trigger: RunTrigger = RunTrigger.WEB) -> RunAsked:
        """Ask the rescrape of one item: join the request of that item waiting or running, else queue it.

        Args:
            actor: Who asks; needs the right to rescrape media.
            item_id: The ``media_item`` row to rescrape.
            trigger: What the ask comes from: a person on the interface, or :attr:`RunTrigger.SYSTEM` for a repair
                the application makes by itself, whose journal rows are then not signed as a person's.

        Returns:
            The request answering the ask; ``running`` when it joined one already running.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``,
                before anything is written.
        """
        asked = RunRequest.ask(RunKind.RESCRAPE, trigger, RunOptions(item_id=item_id), actor.account_id, self._clock())
        return self._ask(asked)

    # ``dismissClosure`` stands only for « a session write »: a signed-in actor, refused on a read-only
    # instance. The table holds contract operations alone (tests/http_v1/test_rights_table.py,
    # ``test_keys_are_the_contract_operations_and_the_pending_ones``, refuses another id), so this ask has
    # none of its own: the job's rights are checked in the body.
    @requires("dismissClosure")
    def ask_acquisition(
        self,
        actor: Actor,
        job: AcquisitionJob,
        *,
        trigger: RunTrigger = RunTrigger.WEB,
        recording: Callable[[RunUid], None] | None = None,
        overlapping: Collection[int] = (),
    ) -> RunAsked:
        """Ask one acquisition pass: join the equal one waiting, else queue it in the acquisition lane.

        Two equal asks queued together are one request; a pass already running does not absorb a new
        ask (what it works on was read when it started). Never a refusal for lack of room.

        The ask is authorised against its target, here, so no caller can skip it. The pass's operation
        opens it (:data:`_JOB_OPERATIONS`), then a search, a grab or a prime must be the actor's own to
        act on: scoped to a follow, the actor is among its requesters or holds ``acquisition.pilot.any``;
        a whole-queue pass (no follow) needs ``acquisition.pilot.any``. A detect is the pipeline's, whole
        or scoped: ``runDetection`` opens it. A check searches and grabs what it detects, so it needs what a
        manual search needs beside it: ``acquisition.pilot.any`` over every follow, or
        ``acquisition.pilot.own`` when it is held to the actor's own.

        Args:
            actor: Who asks.
            job: The pass.
            trigger: What the ask comes from.
            recording: Written with the ask, in its transaction, with the uid that answers it.
            overlapping: For a pick, the other wanted rows that would bring the same content.

        Returns:
            The request answering the ask.

        Raises:
            AppForbidden: ``instance.read_only`` (a read-only instance), ``instance.forbidden_write`` or
                ``right.missing`` (the operation's rights, or ``acquisition.pilot.any`` for a follow that is
                not the actor's, whether it exists or not), before anything is written.
            ReleaseChosen: The job picks a release on a row whose release was picked by a request not ended yet, or
                while such a request picks one for a row that overlaps it.
        """
        authorise(actor, _job_requirement(job.kind))
        self._authorise_target(actor, job)
        asked = RunRequest.ask(RunKind.ACQUISITION, trigger, job, actor.account_id, self._clock())
        guard = None if asked.picked_row is None else partial(self._refuse_second_pick, asked, overlapping)
        return self._ask(asked, guard=guard, recording=recording)

    # A scheduled job has no contract operation of its own: it takes the right that runs an action.
    @requires("runMaintenanceAction")
    def ask_job(
        self,
        actor: Actor,
        job: ScheduledJob,
        *,
        trigger: RunTrigger = RunTrigger.SCHEDULE,
        recording: Callable[[RunUid], None] | None = None,
    ) -> RunAsked:
        """Ask one scheduled job: join the equal one waiting, else queue it in the jobs lane.

        Args:
            actor: Who asks; needs the right to pilot the pipeline.
            job: The job, any but the acquisition passes (:meth:`ask_acquisition`).
            trigger: What the ask comes from.
            recording: Written with the ask, in its transaction, with the uid that answers it.

        Returns:
            The request answering the ask.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``,
                before anything is written.
            ValueError: *job* names no job, or an acquisition pass.
        """
        if JobId(job.job) in PASS_JOBS:
            raise ValueError(f"{job.job} is an acquisition pass, not a job")
        asked = RunRequest.ask(RunKind.JOB, trigger, job, actor.account_id, self._clock())
        return self._ask(asked, recording=recording)

    @requires("runMaintenanceAction")
    def ask_maintenance(
        self,
        actor: Actor,
        action: MaintenanceAction,
        *,
        dry_run: bool,
        options: Mapping[str, str | int | bool] | None = None,
        trigger: RunTrigger = RunTrigger.WEB,
        guard: Callable[[float], None] | None = None,
    ) -> RunAsked:
        """Ask one maintenance action: a live write in the pipeline lane, else a job.

        A live write or destructive run is a ``maintenance`` request, which is a writer while it runs; a dry
        run or a read-only action is a ``job`` request, which is none. The action's own guards (the
        right to delete, the dry run first) are the caller's.

        Without a *guard*, an equal ask waiting in the queue is joined. With one, the ask is strict: an
        identical request waiting or running refuses it, then the guard may refuse it on its own grounds,
        both inside the transaction that queues it.

        Args:
            actor: Who asks; needs the right to pilot the pipeline.
            action: The catalogue's action.
            dry_run: Preview the action without modifying anything.
            options: The action's own options a hand command typed (the interface sends none: it runs the
                whole action); each must be one the action's registry entry declares.
            trigger: What the ask comes from.
            guard: What may refuse a strict ask, called with the moment of the ask.

        Returns:
            The request answering the ask.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``,
                before anything is written.
            AppValidationError: An action that needs an option, a dry run of one that has none, or an
                option the action does not declare.
            AppConflict: ``maintenance.duplicate``, a strict ask of what already waits or runs.
        """
        if any(option.required for option in action.options):
            raise AppValidationError(f"Action {action.id!r} needs an option a request does not carry")
        if dry_run and action.dry_run != "supported":
            raise AppValidationError(f"Action {action.id!r} does not support dry-run")
        declared = {option.name for option in action.options}
        if unknown := sorted(set(options or ()) - declared):
            raise AppValidationError(f"Action {action.id!r} has no option {unknown[0]!r}")
        kind = RunKind.JOB if dry_run or action.risk == "ro" else RunKind.MAINTENANCE
        job = MaintenanceJob(action.id, dry_run, tuple(sorted((options or {}).items())))
        asked = RunRequest.ask(kind, trigger, job, actor.account_id, self._clock())
        return self._ask(asked, guard=None if guard is None else partial(self._refuse_strict, asked, guard))

    @requires("searchCrossSeed")
    def ask_cross_seed(self, actor: Actor, job: CrossSeedJob, *, trigger: RunTrigger) -> RunAsked:
        """Ask one cross-seed check: join the one of that torrent and tracker waiting, else queue it.

        A check already running does not absorb a new ask (what it works on was read when it started);
        the one that follows finds the torrent searched and asks no tracker again.

        Args:
            actor: Who asks; needs the right to pilot the trackers (the system actor for a completion).
            job: The torrent, the one tracker if any, and whether a person asks.
            trigger: What the ask comes from.

        Returns:
            The request answering the ask.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``,
                before anything is written.
        """
        # Two asks join on equal text: every asker's hash is stored in one case.
        job = replace(job, info_hash=job.info_hash.lower())
        asked = RunRequest.ask(RunKind.CROSS_SEED, trigger, job, actor.account_id, self._clock())
        return self._ask(asked)

    @requires("uploadCrossSeed")
    def ask_publication(self, actor: Actor, job: CrossSeedJob, *, trigger: RunTrigger) -> RunAsked:
        """Queue a publication or a draft in the cross-seed lane: publishing is its own right.

        Args:
            actor: Who asks; needs ``trackers.upload``, not the right to pilot the trackers.
            job: The origin, the tracker, the act, the sheet's digest and who asks.
            trigger: What the ask comes from.

        Returns:
            The request answering the ask.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``,
                before anything is written.
            ValueError: The job asks anything but a publication or a draft.
        """
        if job.act not in (CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT):
            raise ValueError(f"a {job.act.value} is not asked as a publication")
        job = replace(job, info_hash=job.info_hash.lower())
        return self._ask(RunRequest.ask(RunKind.CROSS_SEED, trigger, job, actor.account_id, self._clock()))

    # Each act is asked under the right of the operation that asks it: read here, so no caller can skip it.
    # ``readQueuedActs`` stands only for « signed in »: the act's own rights are checked in the body.
    @requires("readQueuedActs")
    def ask_act(self, actor: Actor, act: HandAct) -> RunAsked:
        """Queue one act something holds: join the account's open one of that verb on that target, else queue it.

        Several asks of one act by one account are one, judged at its turn against its last confirmation. Another
        account's ask is an act of its own: it sees it, takes it back and learns its end.

        Args:
            actor: Who asks; needs the right of the operation the act is.
            act: The act, with what was confirmed.

        Returns:
            The request answering the ask; ``running`` when it joined one already running.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``,
                before anything is written.
        """
        authorise(actor, OPERATION_RIGHTS[ACT_OPERATIONS[act.verb]])
        return self._ask(RunRequest.ask(RunKind.ACT, RunTrigger.WEB, act, actor.account_id, self._clock()))

    @requires("cancelQueuedAct")
    def cancel_act(self, actor: Actor, uid: RunUid) -> RunRequest:
        """Take back an act that still waits: it never runs.

        Args:
            actor: Who cancels; the act's own asker, or a holder of ``pipeline.control``.
            uid: The act's request.

        Returns:
            The request, settled ``abandoned``.

        Raises:
            AppNotFound: ``act.unknown``, no act has that uid among those the actor may cancel.
            AppConflict: ``act.started``, it no longer waits.
        """
        runs = self._store.runs
        with self._store.immediate():
            request = runs.get(uid)
            allowed = request is not None and (
                request.asked_by == actor.account_id or actor.holds(Right.PIPELINE_CONTROL)
            )
            if request is None or request.kind is not RunKind.ACT or not allowed:
                raise AppNotFound("No queued act has this id.", code=RefusalCode.ACT_UNKNOWN)
            if request.state is not RequestState.QUEUED:
                raise AppConflict("This act no longer waits.", code=RefusalCode.ACT_STARTED)
            request.abandon(self._clock())
            runs.save(request)
        log.info("app.runs.act_cancelled", uid=uid, account_id=actor.account_id)
        return request

    def _refuse_strict(self, asked: RunRequest, guard: Callable[[float], None]) -> None:
        """Refuse a strict ask: an identical request waits or runs, or its guard refuses it.

        Args:
            asked: The ask.
            guard: What may refuse it, given the moment of the ask.

        Raises:
            AppConflict: ``maintenance.duplicate``.
        """
        if self._store.runs.open_like(asked.kind, asked.options_json) is not None:
            raise AppConflict("The same action already waits or runs.", code=RefusalCode.MAINTENANCE_DUPLICATE)
        guard(asked.asked_at)

    def _refuse_second_pick(self, asked: RunRequest, overlapping: Collection[int]) -> None:
        """Refuse a pick on a row whose release was just picked: inside the ask's transaction, so two never cross.

        Both were answered « accepted » while one alone was taken, and the other person followed a download nobody
        had started. The same person picking the same release again is no second pick: it joins. A pick for a season
        and one for its episode bring the same content twice: they never go together either.

        Args:
            asked: The pick.
            overlapping: The other wanted rows that would bring the same content.

        Raises:
            ReleaseChosen: Another pick of that row, or of one that overlaps it, is queued or running.
        """
        assert asked.picked_row is not None  # the caller asks of a pick alone
        for row in (asked.picked_row, *overlapping):
            for standing in self._store.runs.open_picks(row):
                if (standing.asked_by, standing.options_json) != (asked.asked_by, asked.options_json):
                    raise ReleaseChosen(f"request {standing.uid} already picks a release for row {row}")

    def _authorise_target(self, actor: Actor, job: AcquisitionJob) -> None:
        """Refuse a pass whose target the actor may not act on.

        Args:
            actor: Who asks.
            job: The pass.

        Raises:
            AppForbidden: ``right.missing`` (``acquisition.pilot.any``) for a whole-queue search or grab, or
                for a follow the actor is no requester of (a follow that does not exist has none).
        """
        # RWK acts on no follow: its operations' right (:data:`_JOB_OPERATIONS`) is the whole of it.
        if job.kind in (JobKind.DETECT, JobKind.RATIO) or actor.holds(Right.ACQUISITION_PILOT_ANY):
            return
        if job.kind is JobKind.CHECK and job.account is not None:
            if job.account == actor.account_id and actor.holds(Right.ACQUISITION_PILOT_OWN):
                return
        if job.followed_id is not None and self._requesters is not None:
            if actor.is_requester(self._requesters.requesters_of(job.followed_id)):
                return
        raise AppForbidden(
            "The signed-in account may not act on this acquisition.",
            code=RefusalCode.RIGHT_MISSING,
            params={"rights": [Right.ACQUISITION_PILOT_ANY.value]},
        )

    def queue_view(self) -> QueueView:
        """Read the queue: what runs, what waits in order, and whether a supervisor's lease is live.

        Returns:
            The view.
        """
        store = self._store
        with store.snapshot():
            running = store.runs.running(Lane.PIPELINE)
            queued = store.runs.queued(Lane.PIPELINE)
            acquisition_running = store.runs.running(Lane.ACQUISITION)
            acquisition_queued = store.runs.queued(Lane.ACQUISITION)
            lease = store.lease.read()
        return QueueView(
            running=running[0] if running else None,
            queued=queued,
            lease_live=lease is not None and lease.supervised(self._clock()),
            acquisition_running=acquisition_running[0] if acquisition_running else None,
            acquisition_queued=acquisition_queued,
        )

    def held_back(self, uids: Collection[RunUid]) -> bool:
        """Whether something keeps the pipeline-lane requests *uids* from starting at the supervisor's next look.

        Every ask is queued, even the one the supervisor starts within the second: « queued » alone does not
        say that anything is in its way. This reads what the admission reads: the pipeline's pause, another
        pipeline-lane request running or asked before, a tunnel running, a hand command holding the lease, a
        live item lock; and whether a supervisor is there to admit anything at all.

        Args:
            uids: The asker's own requests, which are not in their own way.

        Returns:
            ``True`` when they start only once that is over.
        """
        lease = self._store.lease.read()
        if lease is None or not lease.supervised(self._clock()) or hold.pipeline_paused(self._data_dir):
            return True
        runs = self._store.runs
        ahead = runs.first_queued(Lane.PIPELINE)
        if ahead is not None and ahead.uid not in uids:
            return True
        if runs.running(Lane.TUNNEL) or any(one.uid not in uids for one in runs.running(Lane.PIPELINE)):
            return True
        return hold.held_item(self._data_dir) is not None

    def tunnel_held_back(self, uid: RunUid) -> bool:
        """Whether something keeps a tunnel's request from starting at the supervisor's next look.

        :meth:`held_back` for the tunnel lane, answered by the admission's own rule
        (:meth:`~personalscraper.app.supervisor.admission.WritingLanes.starts_next`), so the two never disagree.

        Args:
            uid: The request.

        Returns:
            ``True`` when it starts only once that is over; ``False`` too when it already runs or is settled.
        """
        asked = self._store.runs.get(uid)
        if asked is None or asked.state is not RequestState.QUEUED:
            return False
        lease = self._store.lease.read()
        return lease is None or not lease.supervised(self._clock()) or not self._lanes.starts_next(uid)

    def request(self, uid: RunUid) -> RunRequest | None:
        """Read one request.

        Args:
            uid: Its key.

        Returns:
            The request, or ``None``.
        """
        return self._store.runs.get(uid)

    def was_asked_by(self, request: RunRequest, account_id: AccountId) -> bool:
        """Whether an account asked a request, first or by joining it.

        Args:
            request: The request.
            account_id: The account.

        Returns:
            ``True`` when it did.
        """
        return request.asked_by == account_id or self._store.runs.joined(request.uid, account_id)

    def picker_of(self, wanted_id: int) -> str | None:
        """The account that last picked a release for a wanted row by hand.

        Args:
            wanted_id: The row.

        Returns:
            The account, or ``None`` when no request kept names one.
        """
        return self._store.runs.picker_of(wanted_id)

    def _ask(
        self,
        asked: RunRequest,
        *,
        promised: bool = False,
        guard: Callable[[], None] | None = None,
        recording: Callable[[RunUid], None] | None = None,
    ) -> RunAsked:
        """Queue a freshly made ask, or answer it with the request it joins; one transaction.

        Args:
            asked: The ask, made by :meth:`RunRequest.ask`.
            promised: Whether its uid was supplied by the caller: such an ask joins no other request,
                and a request already stored under that uid answers it.
            guard: Run first, inside the transaction; what it raises queues nothing.
            recording: Called with the answering uid inside the transaction: what it writes is
                committed with the ask, and what it raises undoes both.

        Returns:
            The answer.
        """
        runs = self._store.runs
        with self._store.immediate():
            if guard is not None:
                guard()
            if promised:
                joinable = runs.get(asked.uid)
            elif asked.kind is RunKind.ACT:
                joinable = runs.open_act(asked.asked_by, asked.hand_act.verb.value, asked.hand_act.target)
            else:
                # Only a pipeline run or a rescrape carries options; every other ask joins on its job.
                item_id = asked.options.item_id if asked.kind in (RunKind.PIPELINE, RunKind.RESCRAPE) else None
                joinable = runs.queued_like(asked.kind, asked.options_json, item_id)
                if joinable is None and (asked.kind is RunKind.RESCRAPE or asked.takes_up_running):
                    joinable = next((request for request in runs.running() if asked.joins(request)), None)
                if joinable is not None and not asked.joins(joinable):
                    joinable = None
            if joinable is not None:
                if _takes(joinable, asked, promised=promised):
                    runs.save(joinable)
                answer = RunAsked(uid=joinable.uid, state=ANSWERS[joinable.state], joined=True)
            else:
                runs.insert(asked)
                answer = RunAsked(uid=asked.uid, state="queued", joined=False)
            # WHOEVER JOINS AN ACQUISITION PASS ASKED IT TOO, and is told how it ended.
            if asked.kind is RunKind.ACQUISITION and joinable is not None and joinable.asked_by != asked.asked_by:
                runs.add_joiner(joinable.uid, asked.asked_by)
            if recording is not None:
                recording(answer.uid)
        log.info(
            "app.runs.joined" if answer.joined else "app.runs.asked",
            uid=answer.uid,
            kind=asked.kind,
            trigger=asked.trigger,
            state=answer.state,
        )
        return answer

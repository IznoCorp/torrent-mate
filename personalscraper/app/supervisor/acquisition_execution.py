"""An acquisition request's passes, as callables over the engine's services.

The worker runs a detect, a search or a grab IN-PROCESS: it calls the engine's services
(:class:`~personalscraper.acquire.detect.DetectService`, :class:`~personalscraper.acquire.service.AcquisitionService`)
with the job's follow, never a CLI step. The services reach it through :class:`AcquisitionEngine`, a port the
worker fills (with fakes in a test), and so does what runs around a pass (the reconcile before it, the
grab's subscribers). This module imports neither ``commands`` nor ``cli_helpers``. It takes no
writer's hold: its caller is the acquisition lane, which holds none.

It also holds the numbers a pass records on its ``pipeline_run`` row, which the CLI commands' direct path
records too.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from datetime import date
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.acquire.detect import DetectAction, DetectOutcome, DetectResult, DetectStatus, DetectSummary
from personalscraper.acquire.reconcile import ReconcileSummary
from personalscraper.acquire.service import RunSummary, SearchRunSummary
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind
from personalscraper.core.ownership import OWNERSHIP_UNKNOWN
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.app.supervisor.ids import RunUid
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

log = get_logger("app.supervisor.acquisition_execution")

#: The ``pipeline_run`` command each job's row is recorded under: the names the CLI commands and v0's runner use.
PASS_COMMANDS: Final[dict[JobKind, str]] = {
    JobKind.DETECT: "follow-detect",
    JobKind.SEARCH: "search",
    JobKind.GRAB: "grab",
    JobKind.PRIME: "prime",
    # A detection a person asked, with what became of what it opened: the same row, read by the same screens.
    JobKind.CHECK: "follow-detect",
    JobKind.RATIO: "rwk",
}

#: Records one pass's numbers on the job's row: the pass's command, then its counts.
#: The outcome a pass's step is recorded with when the pass is what fails its job.
STEP_FAILED = "error"


class CountsRecorder(Protocol):
    """Receives one pass's numbers, and what became of the pass."""

    def __call__(
        self,
        command: str,
        counts: dict[str, int],
        status: str = "success",
        *,
        wanted_ids: Sequence[int] = (),
        reasons: Sequence[StepReason] = (),
    ) -> None:
        """Record one pass.

        Args:
            command: The pass's command, the step's name.
            counts: Its numbers.
            status: The step's outcome: ``success``, or ``error`` when the pass fails the job.
            wanted_ids: The wanted rows a detection opened, which its figures are read from later.
            reasons: What the pass has to say beside its numbers.
        """
        ...


def _step_status(failed: bool) -> str:
    """The outcome a pass's step is recorded with.

    Args:
        failed: Whether the pass fails its job.

    Returns:
        ``error`` for a pass that fails the job, ``success`` otherwise.
    """
    return STEP_FAILED if failed else "success"


def _unrecorded(
    command: str,
    counts: dict[str, int],
    status: str = "success",
    *,
    wanted_ids: Sequence[int] = (),
    reasons: Sequence[StepReason] = (),
) -> None:
    """Record nothing: the recorder of a job run with no row.

    Args:
        command: The pass's command.
        counts: Its numbers.
        status: The step's outcome.
        wanted_ids: The wanted rows a detection opened.
        reasons: What the pass has to say.
    """


#: What ended the follow of a detection's decision.
_ENDED: Final = {
    DetectOutcome.FILM_ACQUIRED: StepReasonCode.FOLLOW_FILM_ENDED,
    DetectOutcome.SHOW_ENDED: StepReasonCode.FOLLOW_SHOW_ENDED,
}


def ended_follows(result: DetectResult) -> tuple[StepReason, ...]:
    """The follows a detection ended, for the run's page to name them.

    Args:
        result: What the detect did.

    Returns:
        One reason each.
    """
    return tuple(StepReason(_ENDED[one.outcome], {"name": one.title}) for one in follows_left(result))


def follows_left(result: DetectResult) -> tuple[DetectAction, ...]:
    """The decisions of a detection that ended a follow: the film or the show the library holds whole.

    Args:
        result: What the detect did.

    Returns:
        Them.
    """
    return tuple(one for one in result.actions if one.outcome in _ENDED)


def detect_counts(result: DetectResult) -> dict[str, int]:
    """The numbers a detect records on its row.

    Args:
        result: What the detect did.

    Returns:
        The counts.
    """
    summary = result.summary
    return {
        "detected": summary.detected,
        "enqueued": summary.enqueued,
        "skipped_owned": summary.skipped_owned,
        "skipped_dup": summary.skipped_dup,
        "skipped_covered": summary.skipped_covered,
        "resurrected": summary.resurrected,
        "closed_owned": summary.closed_owned,
        "ownership_unknown": summary.ownership_unknown,
        "skipped_partial": summary.skipped_partial,
        "skipped_set_aside": summary.skipped_set_aside,
        "follows_ended": len(follows_left(result)),
    }


def search_counts(summary: SearchRunSummary, reconcile: ReconcileSummary) -> dict[str, int]:
    """The numbers a search records on its row, the reconcile's before it included.

    ``requeued_missing`` is not recorded: a search holds no torrent client, so it can requeue nothing, and
    a hardcoded 0 would read as « nothing vanished ».

    Args:
        summary: What the search did.
        reconcile: What the ownership sweep before it did.

    Returns:
        The counts.
    """
    return {
        "available": summary.available,
        "waiting": summary.waiting,
        **({"waiting_tried": summary.waiting_tried} if summary.waiting_tried else {}),
        **({"waiting_removed": summary.waiting_removed} if summary.waiting_removed else {}),
        "unverified": summary.unverified,
        **{f"unverified_{cause}": number for cause, number in summary.unverified_causes.items()},
        "abandoned": summary.abandoned,
        "skipped": summary.skipped,
        "absorbed": summary.absorbed,
        "closed_owned": reconcile.closed_owned,
        "fell_back_to_episodes": reconcile.fell_back_to_episodes,
    }


def refused_error(reason: str) -> str:
    """The error a run row carries when its grab pass was refused by the torrent scope.

    Args:
        reason: The refusal's code (``RunSummary.refused``).

    Returns:
        ``grab_pass_refused (<reason>)``: the code and its detail, never a bare exit code and never a success.
    """
    return f"grab_pass_refused ({reason}): the grab pass grabs nothing"


def grab_counts(summary: RunSummary, reconcile: ReconcileSummary) -> dict[str, int]:
    """The numbers a grab records on its row, the reconcile's before it included.

    Args:
        summary: What the grab did.
        reconcile: What the reconcile before it did.

    Returns:
        The counts.
    """
    return {
        "grabbed": summary.grabbed,
        "retried": summary.retried,
        "abandoned": summary.abandoned,
        "skipped": summary.skipped,
        "absorbed": summary.absorbed,
        "closed_owned": reconcile.closed_owned,
        "requeued_missing": reconcile.requeued_missing,
        # A grab recovered out of the add→confirm crash window is a real acquisition this run is
        # responsible for (§5 « résultat chiffré »: a run states all its numbers).
        "confirmed_grabbed": reconcile.confirmed_grabbed,
        # A season whose pack landed incomplete is a real state change this run made: the season row
        # went terminal and its gaps were re-queued.
        "fell_back_to_episodes": reconcile.fell_back_to_episodes,
    }


def _nothing_reconciled() -> ReconcileSummary:
    """The default of a pass with nothing around it.

    Returns:
        An all-zero sweep.
    """
    return ReconcileSummary()


def _no_follow(account: str) -> frozenset[int]:
    """The default of an engine that cannot say whose a follow is: nobody's, so a check held to one looks at none.

    Args:
        account: The account.

    Returns:
        No follow.
    """
    return frozenset()


def _told_nobody(uid: RunUid) -> None:
    """Say a check's progress to nobody.

    Args:
        uid: The request's uid.
    """


class AcquisitionUnavailable(RuntimeError):
    """The engine cannot run the pass asked: a service it needs is not wired (no store, no torrent client)."""


class PassRefused(AcquisitionUnavailable):
    """A pass that did not run, for a reason the engine knows and a person can act on: no breakdown.

    Attributes:
        code: The obstacle, as the code the interface words.
        params: The facts that code's words name.
    """

    def __init__(self, message: str, code: RunErrorCode, params: Mapping[str, str | int] | None = None) -> None:
        """Keep the obstacle's code beside its text.

        Args:
            message: The technical text, recorded in the row's ``error``.
            code: The code.
            params: Its facts.
        """
        super().__init__(message)
        self.code = code
        self.params = dict(params or {})


#: The code a refusal of the torrent scope is recorded under, by its reason (``RunSummary.refused``).
_REFUSED_CODES = {
    "category_missing": RunErrorCode.TORRENT_CATEGORY_MISSING,
    "category_save_path": RunErrorCode.TORRENT_CATEGORY_MISPLACED,
    "category_check_failed": RunErrorCode.TORRENT_CLIENT_UNREAD,
}


def _refusal(reason: str, category: str | None) -> PassRefused:
    """What a grab pass refused by the torrent scope ends its job with.

    Args:
        reason: The refusal's code (``RunSummary.refused``).
        category: The category it is about.

    Returns:
        The refusal, its obstacle named, and the category where the person has to mend it.
    """
    code = _REFUSED_CODES[reason]
    about = {} if code is RunErrorCode.TORRENT_CLIENT_UNREAD else {"category": category or ""}
    return PassRefused(refused_error(reason), code, about)


class DetectPass(Protocol):
    """What the worker asks of the detect service (:meth:`DetectService.run`)."""

    def run(
        self,
        *,
        series: str | None,
        dry_run: bool,
        today: date,
        now: int,
        followed_ids: frozenset[int] | None = None,
    ) -> DetectResult:
        """Run one detect pass over the active followed set.

        Args:
            series: An integer ``followed_id`` as text, or a title substring; ``None`` for every follow.
            dry_run: Preview without writing.
            today: The reference date for the airing poll.
            now: The epoch stamped on new rows.
            followed_ids: The only follows looked at; passed only for a check held to one account's.

        Returns:
            The pass's result: its status, its actions and its counts.
        """
        ...


class SearchPass(Protocol):
    """What the worker asks of the acquisition service for a search (:meth:`AcquisitionService.run_search`)."""

    def run_search(
        self,
        *,
        limit: int | None = None,
        followed_id: int | None = None,
        before_release: bool = False,
        wanted_ids: frozenset[int] | None = None,
        on_item: Callable[[], None] | None = None,
    ) -> SearchRunSummary:
        """Run the search pass over the pending wanted items.

        Args:
            limit: The most items attempted; ``None`` for all.
            followed_id: Restrict the pass to one follow; ``None`` for the whole queue.
            before_release: Search a film whose release date is still ahead: a person's own ask only.
            wanted_ids: The only rows searched; passed only by a check (what it detected) or a prime held to rows.
            on_item: Called after each item; passed only by a check.

        Returns:
            The pass's counts.
        """
        ...


class GrabPass(Protocol):
    """What the worker asks of the acquisition service for a grab (:meth:`AcquisitionService.run`)."""

    def run(
        self,
        *,
        limit: int | None = None,
        followed_id: int | None = None,
        run_uid: str | None = None,
        release: str | None = None,
        wanted_id: int | None = None,
        release_id: str | None = None,
        wanted_ids: frozenset[int] | None = None,
        on_item: Callable[[], None] | None = None,
    ) -> RunSummary:
        """Run the grab pass over the available wanted items.

        Args:
            limit: The most items attempted; ``None`` for all.
            followed_id: Restrict the pass to one follow; ``None`` for the whole queue.
            run_uid: The run the grabbed items are stamped with.
            release: The release a person named, taken if it is still offered; passed ONLY when the
                job names one, so a grab without it is called exactly as before.
            wanted_id: The one row the named release is asked of; passed only when the job names one.
            release_id: The handle of the very release picked on that row; passed only when the job names one.
            wanted_ids: The only rows grabbed; passed only by a check (what it detected) or a prime held to rows.
            on_item: Called after each item; passed only by a check.

        Returns:
            The pass's counts.
        """
        ...


def _never_left(followed_id: int) -> bool:
    """The default of an engine that cannot say whether a follow left: none did, so one not found is an error.

    Args:
        followed_id: The follow.

    Returns:
        False.
    """
    return False


def _not_taken(wanted_id: int) -> bool:
    """The default of an engine that cannot say whether a row holds a release: none does.

    Args:
        wanted_id: The row.

    Returns:
        False.
    """
    return False


def _tell_nobody_of_follows(run_uid: RunUid, follows: tuple[DetectAction, ...]) -> None:
    """The default of an engine nobody listens to.

    Args:
        run_uid: The detection's run.
        follows: The follows it ended.
    """


@dataclass(frozen=True)
class AcquisitionEngine:
    """The engine services a job needs, and what runs around them; a service is ``None`` when the job needs none.

    Attributes:
        detect: The detect pass.
        search: The search pass.
        grab: The grab pass.
        before_search: Runs before a search; answers what it reconciled.
        before_grab: Runs before a grab; answers what it reconciled.
        follows_of: The follows an account asked for and has not paused, which a check held to it looks at alone.
        progressed: Told, during a check, that its figures moved: a pass was recorded, or an item is behind.
        follow_left: Whether a follow exists and is no longer at work, paused or removed: a request naming it waited
            and has no object left, where one naming a follow that never existed is an error.
        row_taken: Whether a wanted row holds a release, taken or filed: a pick that took nothing on it came after
            another one.
        follows_ended: Told the follows a detection ended, once a pass and only when it ended some.
        replaced: Tells of the dead downloads the reconcile before a grab switched, once that grab has run; answers
            what the run says of them.
    """

    detect: DetectPass | None = None
    search: SearchPass | None = None
    grab: GrabPass | None = None
    before_search: Callable[[], ReconcileSummary] = _nothing_reconciled
    before_grab: Callable[[], ReconcileSummary] = _nothing_reconciled
    follows_of: Callable[[str], frozenset[int]] = _no_follow
    progressed: Callable[[RunUid], None] = _told_nobody
    follow_left: Callable[[int], bool] = _never_left
    row_taken: Callable[[int], bool] = _not_taken
    follows_ended: Callable[[RunUid, tuple[DetectAction, ...]], None] = _tell_nobody_of_follows
    replaced: Callable[[], Sequence[StepReason]] = tuple


#: Opens the engine for one job, and closes it after: the worker's boundary (the CLI's ``per_step_boundary``).
EngineOpener = Callable[["Config", "Settings", AcquisitionJob], "AbstractContextManager[AcquisitionEngine]"]


def _unnamed(code: RunErrorCode) -> None:
    """Drop a failure's cause: the default of a caller that reads the exit code alone.

    Args:
        code: The cause.
    """


def run_acquisition_job(
    job: AcquisitionJob,
    engine: AcquisitionEngine,
    *,
    run_uid: RunUid,
    clock: Callable[[], float] = time.time,
    record: CountsRecorder = _unrecorded,
    on_failure: Callable[[RunErrorCode], None] = _unnamed,
) -> int:
    """Run the passes of *job* through *engine*, each scoped to the job's follow, and settle by what they did.

    A ``prime`` runs its follow's detect, then search, then grab, as the v0 runner's three steps did; with
    no grab service (no torrent client) it runs the first two, logs the grab it skipped and exits 1. Every
    pass logs its counts (``worker.acquisition_pass``) and records them (*record*), a detect only when it
    polled (``ok``), as its command did. A pass scoped to a follow that does not exist ends the job with exit 1;
    one whose follow was paused or removed while it waited has no object left and ends it with exit 0
    (:func:`_left`), a named release's grab included. The job also exits 1 on a search that concluded on nothing
    (every item unverified: « panne ≠ absence »). A pass that raises ends the job: the exception goes to the
    caller, which turns it into an exit 1.

    A ``search`` of one follow is a person's: it takes at once what it found, and starts no grab
    where it found nothing.

    A ``prime`` held to rows (a follow's profile changed) detects nothing, and searches and grabs those rows alone.
    Their verdict was cleared, so they are due: one a scheduled pass searched since is not searched twice.

    A ``check`` detects, then searches and grabs the rows that detect opened, and no other: see :func:`_check`.

    A grab that names a release (a person's choice, DESIGN O-14) asks the engine for that release alone. When
    it was not taken the request ends with exit 1 and says why: ``worker.acquisition_release_gone`` when the
    release is no longer offered (the wanted row records ``chosen_release_gone``, nothing was added, no other
    release stands in), ``worker.acquisition_already_chosen`` when another release was taken for its row since,
    ``worker.acquisition_release_not_taken`` when nothing was grabbed for another reason.

    Each exit 1 this function decides names its cause to *on_failure*, as the code the run's row is closed
    under: a bare « exit code 1 » told the reader of the run's page nothing of what had failed.

    Args:
        job: What is asked.
        engine: The services to call.
        run_uid: The request's uid, stamped on what a grab takes.
        clock: The epoch clock.
        record: Receives each pass's numbers.
        on_failure: Told why the job exits 1, once per cause, in the order met.

    Returns:
        The exit code: 0 when every pass ran and did what was asked of it; 1 otherwise.

    Raises:
        AcquisitionUnavailable: If a service the job needs is not in *engine* (a prime's grab excepted).
    """
    code = 0
    found = False
    if job.kind is JobKind.CHECK:
        return _check(job, engine, clock, run_uid, record, on_failure)
    detects = job.kind is JobKind.DETECT or (job.kind is JobKind.PRIME and not job.wanted_ids)
    if detects and _detect(job, engine, clock, run_uid, record) is None:
        if _left(job, engine):
            return 0
        on_failure(RunErrorCode.FOLLOW_NOT_ACTIVE)
        return 1
    if job.kind in (JobKind.SEARCH, JobKind.PRIME):
        if engine.search is None:
            raise AcquisitionUnavailable("the engine has no search service")
        reconciled = _reconciled_or_blind(engine.before_search, "search", run_uid)
        # A SEARCH of one acquisition is a person's own ask (« Chercher ce qui manque »): it searches a film
        # before its release date. The schedule's pass and a follow's amorce never do (row 813).
        if job.wanted_ids:
            # THE FOLLOW IS NAMED WITH ITS ROWS: it is what says a person asked, and that no cadence holds them back.
            searched = engine.search.run_search(followed_id=job.followed_id, wanted_ids=frozenset(job.wanted_ids))
        elif job.asked_by_hand:
            searched = engine.search.run_search(limit=job.limit, followed_id=job.followed_id, before_release=True)
        else:
            searched = engine.search.run_search(limit=job.limit, followed_id=job.followed_id)
        _log_pass("search", job, run_uid, asdict(searched))
        found = job.asked_by_hand and searched.available > 0
        inconclusive = bool(searched.unverified) and not (searched.available or searched.waiting or searched.abandoned)
        # The step says what the job says: recorded « success », the run's page read « échoué » over
        # steps all « faite », and the search that concluded nothing was the one step not to look at.
        record(PASS_COMMANDS[JobKind.SEARCH], search_counts(searched, reconciled), _step_status(inconclusive))
        if inconclusive:
            log.error("worker.acquisition_search_inconclusive", uid=run_uid, followed_id=job.followed_id)
            on_failure(RunErrorCode.SEARCH_INCONCLUSIVE)
            code = 1
    if job.kind in (JobKind.GRAB, JobKind.PRIME) or found:
        code = _run_grab(job, engine, run_uid, record, on_failure) or code
    return code


def _run_grab(
    job: AcquisitionJob,
    engine: AcquisitionEngine,
    run_uid: RunUid,
    record: CountsRecorder,
    on_failure: Callable[[RunErrorCode], None],
) -> int:
    """Run the grab pass of a grab, a prime or a search asked by hand, and judge it.

    Args:
        job: The job.
        engine: The services.
        run_uid: The request's uid.
        record: Receives the pass's numbers.
        on_failure: Told why the pass fails its job.

    Returns:
        The pass's exit code.

    Raises:
        PassRefused: If a grab has no grab service, or the pass was refused.
    """
    if engine.grab is None:
        if job.kind is JobKind.GRAB:
            raise PassRefused("no torrent client: the engine has no grab service", RunErrorCode.NO_TORRENT_CLIENT)
        log.warning("worker.acquisition_grab_skipped", uid=run_uid, followed_id=job.followed_id, reason="no_client")
        on_failure(RunErrorCode.NO_TORRENT_CLIENT)
        return 1
    reconciled = _reconciled_or_blind(engine.before_grab, "grab", run_uid)
    try:
        grabbed = _grab(job, engine.grab, run_uid)
    finally:
        # Told even when the grab raises: the dead download is gone whatever became of the next one.
        replaced = engine.replaced()
    not_taken = job.release is not None and not grabbed.grabbed
    if not_taken and grabbed.refused is None and _left(job, engine):
        log.info("worker.acquisition_follow_left", uid=run_uid, followed_id=job.followed_id, step="grab")
        # The follow was paused or removed since the person chose: taking nothing is what that asked.
        record(PASS_COMMANDS[JobKind.GRAB], grab_counts(grabbed, reconciled), reasons=replaced)
        return 0
    _log_pass("grab", job, run_uid, asdict(grabbed))
    failed = grabbed.refused is not None or not_taken
    record(PASS_COMMANDS[JobKind.GRAB], grab_counts(grabbed, reconciled), _step_status(failed), reasons=replaced)
    if grabbed.refused is not None:
        # No pass ran: zero counts are no « nothing to grab ». The row closes ``error`` and names why.
        log.error("worker.acquisition_pass_refused", uid=run_uid, followed_id=job.followed_id, reason=grabbed.refused)
        raise _refusal(grabbed.refused, grabbed.refused_category)
    if not_taken:
        # What a person chose was not taken, and no other release stands in for it (DESIGN O-14).
        if job.wanted_id is not None and engine.row_taken(job.wanted_id):
            # Two picks crossed, or the engine took one meanwhile: nothing failed, and the one who picked is told so.
            log.info("worker.acquisition_already_chosen", uid=run_uid, followed_id=job.followed_id, release=job.release)
            on_failure(RunErrorCode.RELEASE_ALREADY_CHOSEN)
            return 1
        event = "worker.acquisition_release_gone" if grabbed.release_gone else "worker.acquisition_release_not_taken"
        log.error(event, uid=run_uid, followed_id=job.followed_id, release=job.release, gone=grabbed.release_gone)
        on_failure(RunErrorCode.RELEASE_GONE if grabbed.release_gone else RunErrorCode.RELEASE_NOT_TAKEN)
        return 1
    return 0


def _check(
    job: AcquisitionJob,
    engine: AcquisitionEngine,
    clock: Callable[[], float],
    run_uid: RunUid,
    record: CountsRecorder,
    on_failure: Callable[[RunErrorCode], None],
) -> int:
    """Run a person's check: the detect, then the search and the grab of the rows it opened, and of no other.

    The two passes are the scheduled ones, called with the rows they may take: their gates, their limits and
    what they record are the same, so the next scheduled pass finds these rows searched. A detect that opened
    nothing starts no search, and a search that found nothing takeable starts no grab. The rows that wait
    from an earlier detection are never taken here, nor is a season whose pack would bring one of them, or an
    episode the library holds
    (:attr:`~personalscraper.acquire.detect.DetectSummary.fresh`): the scheduled passes see to them.

    A search that concluded on nothing, and a grab with no torrent client or refused by its scope, end the
    check as they end a prime: what it detected is recorded, and why the rest was not done is said.

    Args:
        job: The check.
        engine: The services.
        clock: The epoch clock.
        run_uid: The request's uid.
        record: Receives each pass's numbers.
        on_failure: Told why the check exits 1.

    Returns:
        The exit code.

    Raises:
        AcquisitionUnavailable: If a service is missing, or a pass was refused.
    """
    detected = _detect(job, engine, clock, run_uid, record)
    engine.progressed(run_uid)
    if detected is None or not detected.fresh:
        return 0
    mine = frozenset(detected.fresh)

    def _on_item() -> None:
        """Say that one more item is behind."""
        engine.progressed(run_uid)

    if engine.search is None:
        raise AcquisitionUnavailable("the engine has no search service")
    reconciled = _reconciled_or_blind(engine.before_search, "search", run_uid)
    searched = engine.search.run_search(wanted_ids=mine, on_item=_on_item)
    _log_pass("search", job, run_uid, asdict(searched))
    inconclusive = bool(searched.unverified) and not (searched.available or searched.waiting or searched.abandoned)
    record(PASS_COMMANDS[JobKind.SEARCH], search_counts(searched, reconciled), _step_status(inconclusive))
    engine.progressed(run_uid)
    if inconclusive:
        log.error("worker.acquisition_search_inconclusive", uid=run_uid, followed_id=None)
        on_failure(RunErrorCode.SEARCH_INCONCLUSIVE)
        return 1
    if not searched.available:
        return 0
    if engine.grab is None:
        log.warning("worker.acquisition_grab_skipped", uid=run_uid, followed_id=None, reason="no_client")
        on_failure(RunErrorCode.NO_TORRENT_CLIENT)
        return 1
    reconciled = _reconciled_or_blind(engine.before_grab, "grab", run_uid)
    grabbed = engine.grab.run(run_uid=run_uid, wanted_ids=mine, on_item=_on_item)
    _log_pass("grab", job, run_uid, asdict(grabbed))
    record(PASS_COMMANDS[JobKind.GRAB], grab_counts(grabbed, reconciled), _step_status(grabbed.refused is not None))
    engine.progressed(run_uid)
    if grabbed.refused is not None:
        log.error("worker.acquisition_pass_refused", uid=run_uid, followed_id=None, reason=grabbed.refused)
        raise _refusal(grabbed.refused, grabbed.refused_category)
    return 0


def _reconciled_or_blind(before: Callable[[], ReconcileSummary], pass_name: str, run_uid: RunUid) -> ReconcileSummary:
    """Run the reconcile before a pass, and refuse the pass when the sweep could not read the library.

    Args:
        before: The engine's reconcile before the pass.
        pass_name: ``"search"`` or ``"grab"``.
        run_uid: The request's uid.

    Returns:
        What the sweep did.

    Raises:
        PassRefused: If the sweep failed or the library could not be read
            (``ownership_unknown``): the pass opens and grabs nothing and the row closes ``error``.
    """
    reconciled = before()
    if reconciled.blind:
        log.error(
            "worker.acquisition_pass_blind",
            uid=run_uid,
            pass_name=pass_name,
            reason=OWNERSHIP_UNKNOWN,
            detail=reconciled.blind_reason,
        )
        raise PassRefused(
            f"{OWNERSHIP_UNKNOWN} ({reconciled.blind_reason}): the {pass_name} pass opens and grabs nothing",
            RunErrorCode.LIBRARY_UNREAD,
        )
    return reconciled


def _grab(job: AcquisitionJob, service: GrabPass, run_uid: RunUid) -> RunSummary:
    """Run the grab pass of *job*.

    ``release``, ``wanted_id`` and ``release_id`` go to the service only when the job names them: a grab
    without them is called as ever.

    Args:
        job: The job.
        service: The grab service.
        run_uid: The request's uid, stamped on what the grab takes.

    Returns:
        The pass's counts.
    """
    if job.wanted_ids:
        return service.run(run_uid=run_uid, wanted_ids=frozenset(job.wanted_ids))
    if job.release is None:
        return service.run(limit=job.limit, followed_id=job.followed_id, run_uid=run_uid)
    if job.wanted_id is None:
        return service.run(limit=job.limit, followed_id=job.followed_id, run_uid=run_uid, release=job.release)
    if job.release_id is None:
        return service.run(
            limit=job.limit,
            followed_id=job.followed_id,
            run_uid=run_uid,
            release=job.release,
            wanted_id=job.wanted_id,
        )
    return service.run(
        limit=job.limit,
        followed_id=job.followed_id,
        run_uid=run_uid,
        release=job.release,
        wanted_id=job.wanted_id,
        release_id=job.release_id,
    )


def _detect(
    job: AcquisitionJob,
    engine: AcquisitionEngine,
    clock: Callable[[], float],
    run_uid: RunUid,
    record: CountsRecorder,
) -> DetectSummary | None:
    """Run the detect pass of *job* and judge its result.

    Args:
        job: The job; its follow, when it has one, is the pass's ``series`` filter.
        engine: The services.
        clock: The epoch clock.
        run_uid: The request's uid, for the log.
        record: Receives the pass's numbers.

    Returns:
        ``None`` when the job names a follow the pass did not find at work (``no_match``: it does not
        exist, or ``no_active``: it is not active), so nothing further can be done for it (:func:`_left` says
        whether that is an error); its counts otherwise.

    Raises:
        AcquisitionUnavailable: If *engine* has no detect service.
    """
    if engine.detect is None:
        raise AcquisitionUnavailable("the engine has no detect service")
    now = clock()
    today = date.fromtimestamp(now)
    if job.account is not None:
        result = engine.detect.run(
            series=None, dry_run=False, today=today, now=int(now), followed_ids=engine.follows_of(job.account)
        )
    else:
        series = None if job.followed_id is None else str(job.followed_id)
        result = engine.detect.run(series=series, dry_run=False, today=today, now=int(now))
    missed = job.followed_id is not None and result.status is not DetectStatus.OK
    if missed and _left(job, engine):
        log.info("worker.acquisition_follow_left", uid=run_uid, followed_id=job.followed_id, step="detect")
        return None
    _log_pass("detect", job, run_uid, {"status": result.status.value, **asdict(result.summary)})
    if result.status is DetectStatus.OK:
        record(
            PASS_COMMANDS[JobKind.DETECT],
            detect_counts(result),
            wanted_ids=result.summary.opened,
            reasons=ended_follows(result),
        )
        if left := follows_left(result):
            engine.follows_ended(run_uid, left)
    if missed:
        log.error("worker.acquisition_follow_not_found", uid=run_uid, followed_id=job.followed_id, status=result.status)
        return None
    return result.summary


def _left(job: AcquisitionJob, engine: AcquisitionEngine) -> bool:
    """Whether the follow of *job* was paused or removed while the job waited: nothing is left to do for it.

    Args:
        job: The job.
        engine: The services.

    Returns:
        Whether it left; ``False`` for a job that names none.
    """
    return job.followed_id is not None and engine.follow_left(job.followed_id)


def _log_pass(name: str, job: AcquisitionJob, run_uid: RunUid, counts: dict[str, object]) -> None:
    """Log what a pass did; a pass scoped to a follow that had nothing to do says so.

    Nothing to do is the normal state of a followed medium: it is no warning, or a real one would be lost among them.

    Args:
        name: The pass.
        job: The job it ran for.
        run_uid: The request's uid.
        counts: What the pass reported.
    """
    log.info("worker.acquisition_pass", uid=run_uid, step=name, followed_id=job.followed_id, **counts)
    if job.followed_id is not None and not any(value for key, value in counts.items() if key != "status"):
        log.info("worker.acquisition_pass_idle", uid=run_uid, step=name, followed_id=job.followed_id)

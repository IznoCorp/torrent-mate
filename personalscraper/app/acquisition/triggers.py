"""``AcquisitionRuns``: a detect, a search and a grab asked through the supervisor, and the schedule (K3 P13).

Every ask is a request of the supervisor's acquisition lane (DESIGN § 2.12): an equal ask waiting is
joined (the same uid), else it is queued behind whatever runs. No act here runs a pass, takes a lock
or refuses for « busy »; what a pass found is read afterwards, from the follow and its releases (a
search is queued like a grab, O-6 B).

A search and a grab are scoped to the standing follow or one-off request the medium's key names, and
are the caller's own to ask (or ``acquisition.pilot.any``'s). A grab that names a release does so by
its HANDLE (:func:`~personalscraper.app.acquisition.releases.release_handle`): the job then carries the
release's name, the one wanted row it was chosen on and the handle itself, so the pick binds that row
and that very release, never a namesake. A handle no stored set of the acquisition holds is refused,
never taken for another release, and so is a pick on a row that is not waiting to be taken: the pass
would drop it, then take the engine's own choice.

The schedule is the environment's own: the scheduler's, each pass's cadence from the configuration
and the job catalogue (K8), and none while ``schedules.enabled`` is off.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.domain import takes_a_pick
from personalscraper.acquire.film_release import SEARCH_LEAD_DAYS, followed_film_can_exist
from personalscraper.acquire.reconcile import owned_for
from personalscraper.acquire.season import SeasonRecovery
from personalscraper.acquire.stored_criteria import repair
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follow_repository import FollowAmbiguous, FollowRepository
from personalscraper.app.acquisition.model import FollowId
from personalscraper.app.acquisition.refusals import (
    refuse_ambiguous,
    refuse_held,
    refuse_not_found,
    refuse_not_own,
    refuse_not_released,
    refuse_nothing_sought,
    refuse_paused,
    refuse_release_chosen,
    refuse_release_unavailable,
)
from personalscraper.app.acquisition.releases import release_handle
from personalscraper.app.acquisition.removed_downloads import Freed, RemovedDownloads
from personalscraper.app.acquisition.search_schedule import search_crons
from personalscraper.app.errors import AppBadRequest, AppNotFound, AppRefusal, RefusalCode
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind, ReleaseChosen, RequestState, RunKind
from personalscraper.conf.environment import Environment, current_environment
from personalscraper.conf.models.schedules import SchedulesConfig
from personalscraper.logger import get_logger
from personalscraper.scheduler import next_fire

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedKind
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.app.acquisition.completeness import OwnershipReader
    from personalscraper.app.acquisition.model import AcquisitionKey, Follow, RightCheck
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.app.tunnels.on_its_way import Coming
    from personalscraper.core.run_history_port import RunErrorCode

log = get_logger("app.acquisition.triggers")

__all__ = ["AcquisitionRuns", "AcquisitionSchedule"]

#: The field a handle that names nothing is refused on.
_RELEASE_FIELD: Final = "releaseId"

#: The wanted statuses the search pass takes: a row waiting on a search, or claimed by one (a stale claim
#: is swept back by the pass itself).
_SEARCHABLE: Final = frozenset({"pending", "searching"})

#: The row families a follow's asks are read over.
_WANTED_KINDS: Final[tuple[WantedKind, ...]] = ("episode", "season", "movie")

#: Separates a release handle's wanted row from its digest.
_HANDLE_SEPARATOR: Final = ":"

#: The largest rowid SQLite holds: a handle naming a larger one names nothing.
_MAX_ROWID: Final = 2**63 - 1


@dataclass(frozen=True)
class SearchCounts:
    """What an acquisition run's search counted, and what its grab took.

    Attributes:
        available: Items found with a release to take.
        waiting: Items left waiting.
        waiting_tried: Those of them that found only releases already tried.
        waiting_removed: Those of them that found only releases somebody removed.
        unverified: Items whose search did not conclude.
        unverified_no_seeders: Of those, releases nobody shares.
        unverified_key_refused: Of those, a tracker refused the key.
        unverified_not_asked: Of those, no tracker was asked.
        unverified_silent: Of those, no tracker answered.
        unverified_partly: Of those, a tracker did not answer.
        unverified_failed: Of those, the search failed.
        grabbed: Releases the grab took.
    """

    available: int = 0
    waiting: int = 0
    waiting_tried: int = 0
    waiting_removed: int = 0
    unverified: int = 0
    unverified_no_seeders: int = 0
    unverified_key_refused: int = 0
    unverified_not_asked: int = 0
    unverified_silent: int = 0
    unverified_partly: int = 0
    unverified_failed: int = 0
    grabbed: int = 0


@dataclass(frozen=True)
class AcquisitionSchedule:
    """The acquisition's schedule as the interface reads it.

    Attributes:
        cadence: The cron the search pass runs on, the one the interface words as the search's.
        next_search: When the search pass next runs, ISO 8601 with its offset; ``None`` on an
            instance that schedules none.
        run_state: Where the acquisition run asked about stands; ``None`` when none was asked about,
            or no acquisition request answers to that uid.
        run_error: Why that run did not do what it was asked, once it is settled; ``None`` when it did, or when it
            is not over.
        search_counts: What that run's search counted, once it is settled; ``None`` when it searched nothing, or is
            not over.
    """

    cadence: str
    next_search: str | None
    run_state: RequestState | None = None
    run_error: RunErrorCode | None = None
    search_counts: SearchCounts | None = None


def _counts_unread(uid: RunUid) -> SearchCounts | None:
    """Say that no count is known: the default where no history is read.

    Args:
        uid: The run.
    """
    return None


def _failure_unread(uid: RunUid) -> RunErrorCode | None:
    """Say that no failure is known: the default where no history is read.

    Args:
        uid: The run.
    """
    return None


def _write_floor_again(store: AcquireStore, followed_id: int, holds: RightCheck) -> None:
    """Write what a follow's requesters ask into the profile a repair dropped.

    Args:
        store: The open store, its transaction open.
        followed_id: The follow's row.
        holds: Whether an account's role holds a right.
    """
    repository = FollowRepository(store)
    follow = repository.get_by_id(FollowId(followed_id))
    if follow is not None:
        repository.save(follow, follow.in_force(holds))


class AcquisitionRuns:
    """Asks the acquisition's passes of the supervisor, for a signed-in actor."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        runs: RunService,
        owner: Callable[[], AccountId],
        environment: Callable[[], Environment] = current_environment,
        clock: Callable[[], float] = time.time,
        schedules: Callable[[], SchedulesConfig] = SchedulesConfig,
        failure_of: Callable[[RunUid], RunErrorCode | None] = _failure_unread,
        search_counts_of: Callable[[RunUid], SearchCounts | None] = _counts_unread,
        open_ownership: Callable[[], OwnershipReader] | None = None,
        removed: RemovedDownloads | None = None,
        on_its_way: Callable[[], Coming] | None = None,
        rights: Callable[[], RightCheck] | None = None,
    ) -> None:
        """Build the service; nothing is opened until a call.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
            runs: The supervisor's queue.
            owner: The account a follow with no requester is the ask of (ruling 9).
            environment: The environment whose schedule is read.
            clock: The epoch clock.
            schedules: Reads the ``schedules`` configuration; the scheduler off by default.
            failure_of: Reads the code a settled run's history closed under.
            search_counts_of: Reads what a settled run's history says its search counted.
            open_ownership: Opens the library's ownership reader for one call (closed after it): a release is not
                picked for what the library holds. ``None`` looks at nothing.
            removed: Puts back in the queue a request whose torrent was removed; ``None`` with no torrent client.
            on_its_way: Reads what is on its way to the library, for the downloads that will never be filed;
                ``None`` with no torrent client.
            rights: Reads what each account's role holds, to write a repaired profile's floor again; ``None``
                leaves it to the next change of a setting.
        """
        self._open_ownership = open_ownership
        self._failure_of = failure_of
        self._search_counts_of = search_counts_of
        self._open_store = open_store
        self._runs = runs
        self._owner = owner
        self._environment = environment
        self._clock = clock
        self._schedules = schedules
        self._removed = removed
        self._on_its_way = on_its_way
        self._rights = rights

    @requires("runDetection")
    def detect(self, actor: Actor) -> str:
        """Ask a check: a detection, then the search and the grab of what it detects, and of nothing else.

        The search and the grab need what a manual search needs (``searchForFollow``). An account that may
        pilot every acquisition checks every follow; one that may pilot its own checks the follows it asked
        for and has not paused, and no other; one that may pilot none asks the detection alone, as the schedule does.

        Args:
            actor: Who asks; needs ``pipeline.control``.

        Returns:
            The uid of the request answering the ask.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        if actor.holds(Right.ACQUISITION_PILOT_ANY):
            job = AcquisitionJob(JobKind.CHECK)
        elif actor.holds(Right.ACQUISITION_PILOT_OWN):
            job = AcquisitionJob(JobKind.CHECK, account=str(actor.account_id))
        else:
            job = AcquisitionJob(JobKind.DETECT)
        return str(self._runs.ask_acquisition(actor, job).uid)

    @requires("searchForFollow")
    def search(self, actor: Actor, key: AcquisitionKey) -> str:
        """Ask a search of one acquisition, its requests whose torrent brings nothing included.

        THE SEASON'S OWN ASK DOES THE SAME: a torrent removed from the client, or whose complete download will never be
        filed, no longer counts as coming on any screen.

        Args:
            actor: Who asks; a requester of it, or ``acquisition.pilot.any``.
            key: The medium's key.

        Returns:
            The uid of the request answering the ask.

        Raises:
            AppNotFound: ``acquisition.not_found`` when no standing follow or request the actor may see holds
                the key.
            AppForbidden: ``acquisition.not_requester`` on an acquisition that is not the actor's, or
                the instance's own refusals.
            AppConflict: ``follow.ambiguous`` when two rows hold the key; ``follow.paused`` when the
                follow is paused in force; ``acquisition.nothing_sought`` when none of its asks waits
                on a search; ``follow.not_released`` for a film no release can exist of yet;
                ``acquisition.still_arriving`` when the removed torrent of its only ask is in the client again.
            AppUnavailable: ``acquisition.client_silent`` when that torrent was removed and the client does not
                answer now.
        """
        with closing(self._open_store()) as store:
            follow_id = int(self._own(store, actor, key).id)
        gone: frozenset[str] = frozenset()
        unconfirmed: AppRefusal | None = None
        if self._removed is not None:
            try:
                gone = self._removed.absent(key, follow_id)
            except AppRefusal as exc:  # what else waits is searched all the same
                unconfirmed = exc
        # BEFORE THE TRANSACTION: it asks the download client, which can wait out a timeout.
        refused = frozenset() if self._on_its_way is None else self._on_its_way().refused
        freed = Freed()
        with closing(self._open_store()) as store, store.transaction():
            # ASKING AGAIN REPAIRS what no pass could read, before anything judges the requests.
            if repair(store, follow_id) and self._rights is not None:
                _write_floor_again(store, follow_id, self._rights())
            if self._removed is not None:
                freed = self._removed.requeue(store, follow_id, gone, refused=refused)
            try:
                _refuse_idle_search(store, follow_id, key, date.fromtimestamp(self._clock()))
            except AppRefusal as idle:
                if unconfirmed is not None and idle.code is RefusalCode.ACQUISITION_NOTHING_SOUGHT:
                    raise unconfirmed from idle
                raise
        if self._removed is not None:
            self._removed.tell(freed)
        job = AcquisitionJob(JobKind.SEARCH, followed_id=follow_id)
        return str(self._runs.ask_acquisition(actor, job).uid)

    @requires("searchForFollow")
    def search_follow(self, actor: Actor, followed_id: int) -> str:
        """Ask the same search of a follow named by its row, as the engine names it.

        Args:
            actor: Who asks.
            followed_id: The ``followed_series`` row.

        Returns:
            The uid of the request answering the ask.

        Raises:
            AppNotFound: ``acquisition.not_found`` when no such row stands.
            AppRefusal: What :meth:`search` refuses it with.
        """
        with closing(self._open_store()) as store:
            follow = FollowRepository(store).get_by_id(FollowId(followed_id))
        if follow is None:
            raise AppNotFound("No acquisition stands under that row.", code=RefusalCode.ACQUISITION_NOT_FOUND)
        return self.search(actor, follow.key)

    @requires("grabForFollow")
    def grab(self, actor: Actor, key: AcquisitionKey, release_id: str | None) -> str:
        """Ask a grab of one acquisition, of a chosen release or of what the last search marked takeable.

        Args:
            actor: Who asks; a requester of it, or ``acquisition.pilot.any``.
            key: The medium's key.
            release_id: The handle of the release chosen (``Release.id``); ``None`` for the engine's pick.

        Returns:
            The uid of the request answering the ask.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``releaseId`` when the handle names no stored
                release of the acquisition.
            AppNotFound: ``acquisition.not_found`` when no standing follow or request the actor may see holds
                the key.
            AppForbidden: ``acquisition.not_requester`` on an acquisition that is not the actor's, or
                the instance's own refusals.
            AppConflict: ``follow.ambiguous`` when two rows hold the key;
                ``acquisition.release_unavailable`` when the picked release's row takes no pick;
                ``acquisition.release_chosen`` when a release was picked for it, or for the season or
                episode it overlaps, an instant before;
                ``acquisition.held`` when the library holds what the release would bring.
        """
        release: str | None = None
        wanted_id: int | None = None
        overlapping: tuple[int, ...] = ()
        with closing(self._open_store()) as store:
            follow = self._own(store, actor, key)
            row = store.follow.get(int(follow.id))
            if release_id is not None:
                wanted_id, release = _picked(store, int(follow.id), key, release_id)
                self._refuse_held(store, wanted_id, key, "" if row is None else row.shown_title)
                overlapping = SeasonRecovery(store).overlapping(wanted_id)
        job = AcquisitionJob(
            JobKind.GRAB,
            followed_id=int(follow.id),
            release=release,
            wanted_id=wanted_id,
            release_id=None if wanted_id is None else release_id,
        )
        try:
            return str(self._runs.ask_acquisition(actor, job, overlapping=overlapping).uid)
        except ReleaseChosen as exc:
            log.info("app.acquisition.release_chosen", followed_id=job.followed_id, wanted_id=wanted_id)
            raise refuse_release_chosen(key, "" if row is None else row.shown_title) from exc

    def _refuse_held(self, store: AcquireStore, wanted_id: int, key: AcquisitionKey, title: str) -> None:
        """Refuse a pick for what the library holds already: it would be downloaded a second time.

        A replacement's row reads as not held (:func:`~personalscraper.acquire.reconcile.owned_for`): its pick goes
        on, above the copy in place. A library that gives no answer refuses nothing: the pass closes what it owns
        before it takes anything.

        Args:
            store: The open acquire store.
            wanted_id: The row the release is picked for.
            key: The medium's key.
            title: Its title.

        Raises:
            AppConflict: ``acquisition.held``.
        """
        item = store.wanted.get(wanted_id)
        if self._open_ownership is None or item is None:
            return
        try:
            with closing(self._open_ownership()) as ownership:
                held = owned_for(store, ownership, item)
        except Exception:
            log.warning("app.acquisition.pick_ownership_unread", wanted_id=wanted_id, exc_info=True)
            return
        if held:
            raise refuse_held(key, title)

    @requires("readAcquisitionStatus")
    def status(self, actor: Actor, run_uid: str | None = None) -> AcquisitionSchedule:
        """Read the search's cadence, the next search of this environment, and where an asked run stands.

        Args:
            actor: Who reads; any signed-in account. A run is answered to who asked it and to
                ``acquisition.see.others``; to anyone else it is as unknown as a uid naming nothing.
            run_uid: The run an ask answered with, to follow it; ``None`` asks about none.

        Returns:
            The schedule: the search's cadence, and no next search while the scheduler or the search
            is off.
        """
        run_state = None if run_uid is None else self._run_state(actor, RunUid(run_uid))
        run_error: RunErrorCode | None = None
        counts: SearchCounts | None = None
        if run_uid and run_state is RequestState.SETTLED:
            run_error = self._failure_of(RunUid(run_uid))
            counts = self._search_counts_of(RunUid(run_uid))
        cron, search = search_crons(self._environment(), self._schedules())
        if search is None:
            return AcquisitionSchedule(
                cadence=cron, next_search=None, run_state=run_state, run_error=run_error, search_counts=counts
            )
        # The scheduler reads a cron in the machine's local time; the offset is read at the fire time,
        # so a fire past a daylight-saving change carries the new one.
        fire = next_fire(search, datetime.fromtimestamp(self._clock()))
        return AcquisitionSchedule(
            cadence=cron,
            next_search=fire.astimezone().isoformat(),
            run_state=run_state,
            run_error=run_error,
            search_counts=counts,
        )

    def _run_state(self, actor: Actor, uid: RunUid) -> RequestState | None:
        """Where an acquisition run stands, for who may hear of it.

        Args:
            actor: Who reads.
            uid: Its key.

        Returns:
            Its state; ``None`` when no request, a request of another kind, or somebody else's answers to the uid.
        """
        request = self._runs.request(uid)
        if request is None or request.kind is not RunKind.ACQUISITION:
            return None
        if not actor.holds(Right.ACQUISITION_SEE_OTHERS) and not self._runs.was_asked_by(request, actor.account_id):
            return None
        return request.state

    def _own(self, store: AcquireStore, actor: Actor, key: AcquisitionKey) -> Follow:
        """The standing follow or request the key names, the actor's to pilot.

        Args:
            store: The open acquire store.
            actor: Who acts.
            key: The medium's key.

        Returns:
            The follow.

        Raises:
            AppNotFound: ``acquisition.not_found`` when none the actor may see stands under the key.
            AppForbidden: ``acquisition.not_requester`` when it is not the actor's.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        try:
            follow = FollowRepository(store).get(key)
        except FollowAmbiguous as exc:
            raise refuse_ambiguous(key) from exc
        if follow is None or follow.removed_at is not None:
            raise refuse_not_found(key)
        owner = self._owner()
        if not actor.is_requester([one.account_id for one in follow.requesters_or_owner(owner)]):
            raise refuse_not_own(key, follow, actor, owner)
        return follow


def _refuse_idle_search(store: AcquireStore, followed_id: int, key: AcquisitionKey, today: date) -> None:
    """Refuse a search no pass would act on: a paused follow, a film not out, or no ask waiting on a search.

    The search pass drops every row of a follow that is not active and takes only the rows waiting on a
    search: queued for such a follow it ran idle and told nobody.

    Args:
        store: The open acquire store.
        followed_id: The follow's row.
        key: Its wire key, which a refusal names it by.
        today: The reference day.

    Raises:
        AppConflict: ``follow.paused`` when the follow's row is not active (its pause in force is
            projected there); ``follow.not_released`` for a film no release can exist of yet;
            ``acquisition.nothing_sought`` when no row of it is ``pending`` or
            ``searching``.
    """
    row = store.follow.get(followed_id)
    if row is not None and not row.active:
        log.info("app.acquisition.search_refused_paused", followed_id=followed_id)
        raise refuse_paused(key)
    waiting = any(
        item.status in _SEARCHABLE
        for kind in _WANTED_KINDS
        for item in store.wanted.list_for_followed(followed_id, kind=kind)
    )
    if not waiting:
        log.info("app.acquisition.search_refused_nothing_sought", followed_id=followed_id)
        raise refuse_nothing_sought(key)
    if (
        row is not None
        and row.kind == "movie"
        and not followed_film_can_exist(store, followed_id, today, lead_days=SEARCH_LEAD_DAYS)
    ):
        log.info("app.acquisition.search_refused_not_released", followed_id=followed_id)
        raise refuse_not_released(key)


def _picked(store: AcquireStore, followed_id: int, key: AcquisitionKey, release_id: str) -> tuple[int, str]:
    """The wanted row and the release name a handle stands for.

    Args:
        store: The open acquire store.
        followed_id: The acquisition the handle must be of.
        key: Its wire key, which a refusal names it by.
        release_id: The handle.

    Returns:
        ``(wanted row, release name)``.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``releaseId``: a malformed handle, a row that is not
            the acquisition's, or a release its stored set no longer holds.
        AppConflict: ``acquisition.release_unavailable`` when the release's row takes no pick (:func:`takes_a_pick`).
    """
    head = release_id.partition(_HANDLE_SEPARATOR)[0]
    # The length first: Python refuses to parse a number of thousands of digits (a ValueError, not a miss).
    if head.isdecimal() and len(head) <= len(str(_MAX_ROWID)) and int(head) <= _MAX_ROWID:
        row = store.wanted.get(int(head))
        if row is not None and row.id is not None and row.followed_id == followed_id:
            for candidate in store.candidates.list_for(row.id):
                if release_handle(row.id, candidate) == release_id:
                    if not takes_a_pick(row):
                        log.info("app.acquisition.release_unavailable", followed_id=followed_id, status=row.status)
                        raise refuse_release_unavailable(key)
                    return row.id, candidate.title
    log.info("app.acquisition.release_unknown", followed_id=followed_id, release_id=release_id)
    raise AppBadRequest(
        "No release answers to that id.", code=RefusalCode.REQUEST_INVALID, params={"fields": [_RELEASE_FIELD]}
    )

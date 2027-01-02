"""The facts the tunnels read over the engine's stores: the card read-model's, the staged verbs', the arrivals' (K4b).

:class:`~personalscraper.app.tunnels.read_model.CardReads` and
:class:`~personalscraper.app.tunnels.staging.StagedMedia` read through ports; this module is
their production side, shared by every route over them (``readStaging`` here, the queue and the
journeys after it):

- :class:`AcquireFacts` — K3's acquisitions (``AcquisitionFacts``): a wanted row of ``acquire.db``,
  its follow's title and key, its requesters named from ``app.db``;
- :class:`AcquireRequests` — the request of a release given up, put back to the search (``ReleasesAgain``);
- :class:`AcquireTrackers` — the configured trackers ``tracker_health`` holds unanswered
  (``TrackerFacts``): one outage card each in « À traiter » (ruling A, 2026-12-10);
- :class:`SharedTorrentClient` — the download client (``DownloadFacts`` and the verbs'
  ``TorrentHolder``), borrowed from the process's one session at each call;
- :class:`ProvenanceGrabDates` — the arrivals' grab dates (``GrabDates``), read from
  ``acquire.db``'s ``staging_provenance``, the acquisition a torrent was grabbed for
  (``GrabLinks``), and the staged verbs' repointing and closing of those records (``GrabRecords``).

The staging's folders are :class:`~personalscraper.app.tunnels.arrivals.StagingTree`'s.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import date
from functools import cache, partial
from typing import TYPE_CHECKING, Any, Final, cast

from personalscraper.acquire.arriving import read_arriving
from personalscraper.acquire.cadence import Cadence
from personalscraper.acquire.desired import accepts_subtitles, cadence_from_json, effective_cadence
from personalscraper.acquire.domain import HOLD_REASONS, OPEN_WANTED_STATUSES, FollowCard, WantedItem, grab_failure_of
from personalscraper.acquire.download_readings import DownloadStanding, standing_of
from personalscraper.acquire.film_release import followed_film_awaited, other_film_taken, released_at
from personalscraper.acquire.reconcile import owned_for
from personalscraper.acquire.season import without_covered
from personalscraper.acquire.stored_criteria import unreadable
from personalscraper.api.torrent import TORRENT_LISTING_ERRORS, list_whole, triage_skip_reason
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.follow_repository import requester_of
from personalscraper.app.acquisition.model import AcquisitionKey, TorrentsReading
from personalscraper.app.acquisition.search_schedule import next_search
from personalscraper.app.supervisor.model import JobKind, Lane, RunKind
from personalscraper.app.torrent_session import shared_torrent_client
from personalscraper.app.tunnels.arrivals import GrabbedFor
from personalscraper.app.tunnels.model import Tunnel, TunnelKind, TunnelState
from personalscraper.app.tunnels.read_model import (
    Acquisition,
    CardRequester,
    Download,
    RequesterVia,
    TrackerDown,
    WholeSeason,
    left_aside,
    still_asked,
    watch_refusal,
)
from personalscraper.core import ApiError
from personalscraper.core.identity import keys_of
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire._stall_watch import ReplacementWithheld
    from personalscraper.acquire.arriving import ReadsArriving
    from personalscraper.acquire.domain import FollowedSeries
    from personalscraper.acquire.ratio_cost import RatioCost
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.acquisition.completeness import OwnershipReader
    from personalscraper.app.acquisition.model import RightCheck
    from personalscraper.app.library.one_title import OneTitle
    from personalscraper.app.supervisor.queue_repository import QueueRepository
    from personalscraper.conf.models.api_config import TorrentConfig

__all__ = [
    "AcquireFacts",
    "AcquireRequests",
    "AcquireTrackers",
    "AskedUnit",
    "NeverTaken",
    "ProvenanceGrabDates",
    "SharedTorrentClient",
    "WatchedDownloads",
]

log = get_logger("app.tunnels.facts")

#: The provider a refusal of the download client names when none is configured.
_NO_CLIENT: Final = "torrent"


def _owns(store: AcquireStore, ownership: OwnershipReader, item: WantedItem) -> bool:
    """Whether the library holds a wanted row's film or episode, as « Suivis » reads it.

    THE one predicate (:func:`~personalscraper.acquire.reconcile.owned_for`, row 1012): a film under a
    replacement is not owned until its new release reached the library, so its card stays in a bucket.

    Args:
        store: The open acquire store.
        ownership: The library's ownership reader.
        item: The wanted row.

    Returns:
        True on a live file; False for a season, whose « à jour » needs its catalogue.
    """
    if item.kind == "movie" or (item.kind == "episode" and item.season is not None and item.episode is not None):
        return owned_for(store, ownership, item)
    return False


#: The status of a wanted row no pass has taken yet.
_PENDING_ROW: Final = "pending"
#: The status of a wanted row a pass searches now.
_SEARCHING_ROW: Final = "searching"


def queued_follow_passes(runs: QueueRepository) -> frozenset[int]:
    """The follows a pass waiting in the supervisor's queue is scoped to.

    A prime, a search or a grab asked of one follow (a season asked, a film taken) and not started yet:
    what « in the queue » means on that follow's waiting rows. A whole pass (the scheduled ones) names
    no follow, and a detect searches nothing. A prime held to the rows a changed profile made due speaks for no
    other row of the follow: :func:`searches_under_way` says it of those.

    Args:
        runs: The supervisor's queue.

    Returns:
        Their ``followed_series`` ids.
    """
    found: set[int] = set()
    for request in runs.queued(Lane.ACQUISITION):
        if request.kind is not RunKind.ACQUISITION:
            continue
        job = request.job
        if job.kind is not JobKind.DETECT and job.followed_id is not None and not job.wanted_ids:
            found.add(job.followed_id)
    return frozenset(found)


@dataclass(frozen=True)
class Searches:
    """The searches asked and not ended, from one reading of the queue.

    Attributes:
        since: By ``followed_series`` id, the instant its rows are searched since, as :func:`searches_under_way`.
        admitted: The follows a running prime or search names; the others of ``since`` wait their turn.
        whole: A search of every follow runs now: it names none, and the row it holds says whose it is.
        rows: By ``wanted`` row id, the same instant for the rows a pass is held to (a season tapped).
    """

    since: Mapping[int, float] = field(default_factory=dict)
    admitted: frozenset[int] = frozenset()
    whole: bool = False
    rows: Mapping[int, float] = field(default_factory=dict)

    def of(self, item: WantedItem) -> float | None:
        """The instant a row is searched since, by a pass of its follow or one held to it.

        Args:
            item: The wanted row.

        Returns:
            The latest of the two; ``None`` when no search was asked of it.
        """
        found = (self.since.get(item.followed_id), None if item.id is None else self.rows.get(item.id))
        return max((one for one in found if one is not None), default=None)


def follow_searches(runs: QueueRepository) -> Searches:
    """Read the searches asked and not ended.

    Args:
        runs: The supervisor's queue.

    Returns:
        A prime or a search asked of one follow, waiting or running: until the pass reaches it, a row of that
        follow holds the verdict of an older search. Its ``since`` is the epoch its pass began, infinite while it
        only waits. A prime held to rows says it of those rows (``rows``); while it runs, its follow's ``since``
        is zero, so that a row with no search on record (an episode its season just split into) reads as being
        searched.
    """
    since: dict[int, float] = {}
    admitted: set[int] = set()
    whole = False
    rows: dict[int, float] = {}
    running = runs.running(Lane.ACQUISITION)
    for request in (*running, *runs.queued(Lane.ACQUISITION)):
        if request.kind is not RunKind.ACQUISITION:
            continue
        job = request.job
        if job.kind not in (JobKind.SEARCH, JobKind.PRIME):
            continue
        if job.followed_id is None:
            whole = whole or request.admitted_at is not None
            continue
        if request.admitted_at is not None:
            admitted.add(job.followed_id)
        start = math.inf if request.admitted_at is None else float(int(request.admitted_at))
        for one in job.wanted_ids:
            rows[one] = max(rows.get(one, 0.0), start)
        if not job.wanted_ids or request.admitted_at is not None:
            since[job.followed_id] = max(since.get(job.followed_id, 0.0), 0.0 if job.wanted_ids else start)
    return Searches(since, frozenset(admitted), whole, rows)


def searches_under_way(runs: QueueRepository) -> dict[int, float]:
    """The follows a search was asked of and not ended, each with the instant its rows are searched since.

    Args:
        runs: The supervisor's queue.

    Returns:
        :attr:`Searches.since`.
    """
    return dict(follow_searches(runs).since)


def held_searches_under_way(runs: QueueRepository) -> dict[int, float]:
    """The rows a pass held to rows was asked of and not ended, each with the instant it is searched since.

    Args:
        runs: The supervisor's queue.

    Returns:
        :attr:`Searches.rows`.
    """
    return dict(follow_searches(runs).rows)


def next_search_of(
    items: Sequence[WantedItem],
    follow: FollowedSeries | None,
    card: FollowCard | None,
    *,
    cadence: Cadence | None,
    search_fire: Callable[[float], int | None] | None,
    now: float,
) -> int | None:
    """When the search pass takes some waiting rows of a follow again: THE ONE DATE of « Suivis » and of each card.

    The pass gates every row by its own tier, the follow's cadence override first, so the scheduler's next fire is
    not the date a row is searched: a row searched an hour ago is skipped by the pass that fires next (row 611).

    Args:
        items: The rows, ``pending``.
        follow: Their follow, if any.
        card: The follow's card facts: a film's release, which it is searched every day after.
        cadence: The global cadence policy.
        search_fire: The search pass that fires at or after a due instant.
        now: The epoch.

    Returns:
        The instant of the first pass that finds one due, epoch seconds; ``None`` with no row, when one was never
        searched (the next pass takes it), when the follow is paused (no pass does), with no cadence policy, or where
        no pass is scheduled.
    """
    if cadence is None or not items or not all(item.searched for item in items):
        return None
    if follow is not None and not follow.active:
        return None
    override = cadence_from_json(follow.cadence_json) if follow is not None and follow.cadence_json else None
    return next_search(
        items,
        effective_cadence(override, cadence),
        now=int(now),
        search_fire=search_fire,
        released_at=released_at(card) if items[0].kind == "movie" else None,
    )


def _asked_keys(item: WantedItem, follow: FollowedSeries | None) -> frozenset[str]:
    """Name a row's medium at every provider the row and its follow know it by.

    Args:
        item: The wanted row.
        follow: Its follow, if any.

    Returns:
        The keys.
    """
    return keys_of(item.media_ref) | (keys_of(follow.media_ref) if follow is not None else frozenset())


def searched_since(item: WantedItem, since: float | None) -> bool:
    """Whether a search asked of a row's follow has not reached the row yet, or searches it now.

    Args:
        item: The wanted row.
        since: What :func:`searches_under_way` says of its follow; ``None`` when no search was asked of it.

    Returns:
        It.
    """
    if since is None or item.grabbed_hash is not None:
        return False
    if item.status == _PENDING_ROW:
        return item.last_search_at is None or item.last_search_at < since
    return item.status == _SEARCHING_ROW


def coming_by_itself(runs: QueueRepository, item: WantedItem) -> bool:
    """Whether an open row needs no new search: it holds a torrent, or a pass asked or running takes it further.

    A row searched in vain, or found and left with no pass to take it, does not come by itself: only the schedule
    would look at it again. A torrent that brings nothing (removed, or never to be filed) is taken off its row before
    this is asked (:meth:`RemovedDownloads.requeue`).

    Args:
        runs: The supervisor's queue.
        item: The open row.

    Returns:
        It.
    """
    if item.grabbed_hash is not None or item.status == "grabbed":
        return True
    if searched_since(item, follow_searches(runs).of(item)):
        return True
    running = [one for one in runs.running(Lane.ACQUISITION) if one.kind is RunKind.ACQUISITION]
    if item.status == _SEARCHING_ROW:
        # A PASS OVER THE WHOLE QUEUE holds it too; with no pass running, its claim is one a crash left.
        return any(one.job.kind not in (JobKind.DETECT, JobKind.RATIO) for one in running)
    return _being_taken(item, takes_under_way(runs))


#: The rows a pass takes a release for: a follow, and one of its rows or ``None`` for them all.
Takes = Collection[tuple[int, int | None]]


def takes_under_way(runs: QueueRepository) -> frozenset[tuple[int, int | None]]:
    """The rows whose found release a pass asked of their follow takes, waiting or running.

    A pass that takes the one release a person picked speaks for no other row. A search a person asked of one follow
    takes what it finds; the schedule's, of every follow, takes nothing.

    Args:
        runs: The supervisor's queue.

    Returns:
        Each follow with ``None`` for all its rows, or with each row its pass is held to.
    """
    found: set[tuple[int, int | None]] = set()
    for request in (*runs.running(Lane.ACQUISITION), *runs.queued(Lane.ACQUISITION)):
        job = request.job
        if request.kind is not RunKind.ACQUISITION or not job.grabs:
            continue
        if job.followed_id is not None and job.release is None:
            found.update((job.followed_id, one) for one in job.wanted_ids or (None,))
    return frozenset(found)


def _being_taken(item: WantedItem, takes: Takes) -> bool:
    """Whether the release found for a row is one a pass under way takes, claimed by it already or not.

    Args:
        item: The wanted row.
        takes: What :func:`takes_under_way` says.

    Returns:
        It.
    """
    return item.status in ("available", _SEARCHING_ROW) and bool(
        {(item.followed_id, None), (item.followed_id, item.id)} & set(takes)
    )


@dataclass(frozen=True)
class AskedUnit:
    """What a show is asked for and no release is taken for yet.

    Attributes:
        keys: The show's keys.
        season: The season.
        episode: The episode asked by itself; ``None`` for the season whole.
        searching: Whether a search or a take of it waits or runs now.
        missing: Whether the figures say it missing all the same: a follow looks for it again by itself.
        askers: Who asked for it.
    """

    keys: frozenset[str]
    season: int
    episode: int | None
    searching: bool
    missing: bool
    askers: tuple[CardRequester, ...]

    def left_aside_for(self, reader: Actor) -> bool:
        """Whether an account reads nothing of it, by the queue's own rule.

        Args:
            reader: The account.

        Returns:
            Whether it does (:func:`~personalscraper.app.tunnels.read_model.left_aside`).
        """
        return left_aside(reader, self.askers)


class ReadingStore:
    """One acquire store for one reading: each opening inside :meth:`reading` is that one store.

    Outside a reading, each opening is a store of its own. A reading belongs to its thread.
    """

    def __init__(self, open_store: Callable[[], AcquireStore]) -> None:
        """Hold the opener; nothing is opened.

        Args:
            open_store: Builds an acquire store.
        """
        self._open_store = open_store
        self._held = threading.local()

    def open(self) -> AcquireStore:
        """Open a store, or borrow the reading's.

        Returns:
            The store; closing a borrowed one leaves it open.
        """
        held: AcquireStore | None = getattr(self._held, "store", None)
        return self._open_store() if held is None else cast("AcquireStore", _Borrowed(held))

    @contextmanager
    def reading(self) -> Iterator[None]:
        """Hold one store for the block, closed at its end; a reading inside another is part of it.

        Yields:
            Nothing.
        """
        if getattr(self._held, "store", None) is not None:
            yield
            return
        with closing(self._open_store()) as store:
            self._held.store = store
            try:
                yield
            finally:
                self._held.store = None


class _Borrowed:
    """A reading's store as one of its readers holds it: everything it has, and a close that does nothing."""

    def __init__(self, store: AcquireStore) -> None:
        """Hold the store.

        Args:
            store: The reading's.
        """
        self._store = store

    def __getattr__(self, name: str) -> Any:
        """Answer what the store answers.

        Args:
            name: The attribute.

        Returns:
            The store's own.
        """
        return getattr(self._store, name)

    def close(self) -> None:
        """Leave the store open: the reading closes it."""


class _ReadOnce:
    """What the cards of one answer share, each read once: a show's episodes waiting are as many cards of one follow."""

    def __init__(
        self,
        store: AcquireStore,
        holds: RightCheck,
        name_of: Callable[[AccountId], tuple[str, bool]],
        owner: Callable[[], AccountId],
    ) -> None:
        """Bind it to the answer's store.

        Args:
            store: The open store.
            holds: Whether an account's role holds a right, itself read once per account.
            name_of: An account's display name, and whether the account was deleted.
            owner: The account a follow nobody asked for is the ask of.
        """
        self.owner = cache(owner)
        self.follow = cache(store.follow.get)
        self.card = cache(store.follow.card)
        self.asked = cache(store.requesters.list_for)
        self.name_of = cache(name_of)
        self.holds = holds


class AcquireFacts:
    """K3's acquisitions as the card reads them (an ``AcquisitionFacts``), the store opened per call."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        name_of: Callable[[AccountId], tuple[str, bool]],
        owner: Callable[[], AccountId],
        cadence: Cadence | None = None,
        search_fire: Callable[[float], int | None] | None = None,
        clock: Callable[[], float] = time.time,
        open_ownership: Callable[[], OwnershipReader] | None = None,
        queued_follows: Callable[[], Collection[int]] | None = None,
        searches: Callable[[], Mapping[int, float]] | None = None,
        searched_rows: Callable[[], Mapping[int, float]] | None = None,
        takes: Callable[[], Takes] | None = None,
        down: Callable[[], Sequence[TrackerDown]] = tuple,
        titles: OneTitle | None = None,
        today: Callable[[], date] = date.today,
        on_its_way: ReadsArriving | None = None,
        holds: Callable[[], RightCheck] = lambda: lambda _account, _right: True,
    ) -> None:
        """Bind the facts to the stores they read.

        Args:
            open_store: Opens ``acquire.db`` for one call; the store is closed after it.
            name_of: An account's display name, and whether the account was deleted.
            owner: The account a requester-less follow is the ask of (ruling 9).
            cadence: The global cadence policy the search pass gates rows by; without it no row says when
                its next search is due.
            search_fire: The first search pass at or after a row's due time (``ScheduledPasses.first_from``),
                ``None`` where none is scheduled; without it a row says its own due time.
            clock: The current unix time, for the tier a row's age puts it in.
            open_ownership: Opens the library's ownership reader for one read (closed after it): an open row's
                film or episode the library holds reads owned, as « Suivis » reads it (row 891). Without it no
                row reads owned.
            queued_follows: The follows a pass waiting in the supervisor's queue is scoped to
                (:func:`queued_follow_passes`): a ``pending`` row of one of them says its ask is in the
                queue. Without it no row says so.
            searches: The follows a search was asked of and not ended (:func:`searches_under_way`): a row of
                one that its pass has not reached yet is being searched. Without it no row says so.
            searched_rows: The rows a pass held to rows was asked of and not ended
                (:func:`held_searches_under_way`): such a row is searched, or in the queue while it waits.
            takes: The rows whose found release a pass takes (:func:`takes_under_way`). Without it no row says so.
            down: The trackers that do not answer, which keep the card of a row they left unconcluded (:meth:`asked`).
            titles: The titles the library says (row 811): a card whose medium the library holds reads the
                library's title. Without it every card reads its follow's.
            today: Today's date, which a film's release date is read against (row 813).
            on_its_way: Reads what comes already: the request it answers has no card of its own. Without it, each has.
            holds: Whether an account's role holds a right, read once for each follow: a requester's pause counts
                where its role may pause. Without it, every pause counts.
        """
        self._holds = holds
        self._on_its_way = on_its_way
        self._titles = titles
        self._today = today
        self._open_store = open_store
        self._open_ownership = open_ownership
        self._name_of = name_of
        self._owner = owner
        self._cadence = cadence
        self._search_fire = search_fire
        self._clock = clock
        self._queued_follows = queued_follows
        self._searches = searches
        self._searched_rows = searched_rows
        self._takes = takes
        self._down = down

    def acquisition(self, wanted_id: int) -> Acquisition | None:
        """Read one acquisition by its wanted row, whatever its status.

        Args:
            wanted_id: The wanted row.

        Returns:
            The acquisition, or ``None`` when there is no such row.
        """
        return self.acquisitions((wanted_id,)).get(wanted_id)

    def acquisitions(self, wanted_ids: Collection[int]) -> Mapping[int, Acquisition]:
        """Read several acquisitions by their wanted rows, the store and the supervisor's queue read once.

        Args:
            wanted_ids: The wanted rows.

        Returns:
            By wanted row, each one there is, whatever its status.
        """
        if not wanted_ids:
            return {}
        with closing(self._open_store()) as store:
            queued, searches, takes = self._queued(), self._searched(), self._taken()
            once = self._reading_once(store)
            found: dict[int, Acquisition] = {}
            for wanted_id in sorted(wanted_ids):
                item = store.wanted.get(wanted_id)
                if item is not None:
                    found[wanted_id] = self._of(store, item, queued, searches, takes, once)
            return found

    def open_acquisitions(self) -> Sequence[Acquisition]:
        """Read the acquisitions a pass is still working on: pending, searching, available or grabbed.

        An episode a season's open ask covers is left out (``without_covered``): one request is one card. A removed
        or paused follow's row holding no torrent is left out: the pause gate never takes it again
        (``restoreFollow`` or a resume brings it back), and « Suivis » folds a paused follow under « En pause »
        (row 893). One holding a torrent is still on its way. Each row says whether the library holds its film or
        episode (row 891). A season fallen
        back to its episodes is at its end, save the torrent it holds: the card reads whether the
        client still has it (row 588).

        Returns:
            Them, by wanted row.
        """
        with (
            closing(self._open_store()) as store,
            nullcontext() if self._open_ownership is None else closing(self._open_ownership()) as ownership,
        ):
            # WHAT COMES IS READ BEFORE THE REQUESTS: read after, a release taken in between came for a request still
            # read without it, and hid its card.
            coming = read_arriving(store, self._on_its_way, ownership)
            listed = store.wanted.list_at("pending", "searching", "available", "grabbed", "fallback_episodes")
            rows = {
                item.id: item
                for item in listed
                if item.id is not None and (item.status != "fallback_episodes" or item.grabbed_hash)
            }
            stopped = {
                follow.id for follow in store.follow.list_all() if follow.removed_at is not None or not follow.active
            }
            kept = without_covered(
                (
                    item
                    for _, item in sorted(rows.items())
                    if item.grabbed_hash is not None or item.followed_id not in stopped
                ),
                store.wanted.ids_with_grab_reason(HOLD_REASONS),
            )
            # WHAT A TORRENT ADDED BY HAND BRINGS is that journey's card, alone: no pass searches its request. Unread,
            # the request's card stays.
            if not coming.unread:
                kept = [item for item in kept if item.grabbed_hash is not None or not coming.holds_back(item)]
            owned = self._owned(store, kept)
            queued, searches, takes = self._queued(), self._searched(), self._taken()
            once = self._reading_once(store)
            return [
                replace(self._of(store, item, queued, searches, takes, once), owned=item.id in owned) for item in kept
            ]

    def asked(self) -> list[AskedUnit]:
        """What the shows are asked for, no release taken yet: the figures say it asked, and no screen missing.

        ONE RULE FOR A SEASON AND FOR AN EPISODE (:func:`~personalscraper.app.tunnels.read_model.still_asked`): what a
        person asked for, for as long as the request stands; what a follow looks for by itself, until searched in vain.
        An episode a person asked, taken into a season the engine asks, is theirs still. What is missing and searched
        again is listed too, said so: its season is not to be asked while that search runs.

        Returns:
            Each season and each episode.
        """
        with closing(self._open_store()) as store:
            waiting = [
                item
                for item in store.wanted.list_at("pending", "searching", "available")
                if item.kind != "movie" and item.season is not None and item.grabbed_hash is None
            ]
            if not waiting:
                return []
            follows = {follow.id: follow for follow in store.follow.list_all()}
            stopped = {one.id for one in follows.values() if one.removed_at is not None or not one.active}
            searches, takes = self._searched(), self._taken()
            down = self._down()
            once = self._reading_once(store)
            requesters: dict[int, tuple[CardRequester, ...]] = {}
            found: list[AskedUnit] = []
            for item in waiting:
                if item.followed_id in stopped or item.season is None or item.id is None:
                    continue
                follow = follows.get(item.followed_id)
                under_way = searched_since(item, searches.of(item))
                taken = _being_taken(item, takes) and store.wanted.grab_reason(item.id) not in HOLD_REASONS
                if item.followed_id not in requesters:
                    requesters[item.followed_id] = self._requesters(once, follow)
                # WHAT PLACES A CARD, and nothing of what it says: every screen's figures read this.
                acquisition = Acquisition(
                    wanted_id=item.id,
                    title="",
                    kind=TunnelKind(item.kind),
                    status=item.status,
                    enqueued_at=item.enqueued_at,
                    requesters=requesters[item.followed_id],
                    last_search_at=item.last_search_at,
                    last_search_outcome=item.last_search_outcome,
                    last_search_found=item.last_search_found,
                    trigger=item.trigger,
                )
                keys, searching = _asked_keys(item, follow), under_way or taken or item.status == _SEARCHING_ROW
                missing = not still_asked(acquisition, down)
                if searching or not missing:
                    found.append(
                        AskedUnit(keys, item.season, item.episode, searching, missing, requesters[item.followed_id])
                    )
                if missing and item.kind == "season":
                    found.extend(
                        AskedUnit(keys, item.season, row.episode, searching, False, requesters[item.followed_id])
                        for row in store.wanted.list_for_followed(item.followed_id, kind="episode")
                        if row.absorbed_by == item.id and row.trigger == "manual"
                    )
            return found

    def _owned(self, store: AcquireStore, items: Sequence[WantedItem]) -> set[int]:
        """The wanted rows whose film or episode the library holds a live file of (row 891).

        An unreadable library reads nothing owned, logged: never an empty queue nor a failed read (the
        auditor's condition, row 891).

        Args:
            store: The open acquire store.
            items: The wanted rows, read from the store.

        Returns:
            Their ids the library holds; none for a season, nor without an ownership reader.
        """
        if self._open_ownership is None:
            return set()
        try:
            with closing(self._open_ownership()) as ownership:
                return {item.id for item in items if item.id is not None and _owns(store, ownership, item)}
        except Exception:  # an unreadable library is no reason to lose the queue: it reads not owned
            log.warning("app.tunnels.facts.ownership_unreadable", exc_info=True)
            return set()

    def acquisitions_in(self, folder: str) -> Sequence[Acquisition]:
        """Read the acquisitions whose grabbed torrents ``staging_provenance`` places in a folder (row 410).

        The provenance's own containment (``hashes_under``): a record whose ``current_path`` is the
        folder or under it, its journey not ended — so a release filed long ago from a folder of the
        same name is never read back into a new one.

        Args:
            folder: The folder, absolute under the staging root.

        Returns:
            The wanted rows grabbed as those torrents, whatever their status, by wanted row.
        """
        with closing(self._open_store()) as store:
            hashes = store.provenance.hashes_under(folder)
            once = self._reading_once(store)
            return [self._of(store, item, once=once) for item in store.wanted.list_by_grabbed_hashes(hashes)]

    def grabbed_by(self, info_hash: str) -> Acquisition | None:
        """Read the acquisition that grabbed a torrent, whatever its status (row 420).

        A closed row keeps its grabbed hash: it still says which medium and season the torrent is.

        Args:
            info_hash: The torrent's hash, in any letter case.

        Returns:
            The oldest wanted row holding that hash; ``None`` for a torrent no acquisition grabbed.
        """
        with closing(self._open_store()) as store:
            holding = store.wanted.list_by_grabbed_hashes([info_hash])
            return self._of(store, holding[0]) if holding else None

    def _queued(self) -> Collection[int]:
        """The follows a queued pass names, read once per call.

        An unreadable queue says nothing, logged: never an empty set of cards nor a failed read.

        Returns:
            Their ``followed_series`` ids; none when no queue is wired or it cannot be read.
        """
        if self._queued_follows is None:
            return ()
        try:
            return frozenset(self._queued_follows())
        except Exception:  # an unreadable queue is no reason to lose the cards: no row reads queued
            log.warning("app.tunnels.facts.queue_unreadable", exc_info=True)
            return ()

    def _searched(self) -> Searches:
        """The searches under way, read once per call.

        Returns:
            By follow and by held row, the instant they are searched since; none when no queue is wired or it
            cannot be read.
        """
        try:
            return Searches(
                since={} if self._searches is None else self._searches(),
                rows={} if self._searched_rows is None else self._searched_rows(),
            )
        except Exception:  # an unreadable queue is no reason to lose the cards: no row reads searched
            log.warning("app.tunnels.facts.queue_unreadable", exc_info=True)
            return Searches()

    def _taken(self) -> Takes:
        """The rows whose found release a pass takes, read once per call.

        Returns:
            Them; none when no queue is wired or it cannot be read.
        """
        if self._takes is None:
            return ()
        try:
            return self._takes()
        except Exception:  # an unreadable queue is no reason to lose the cards: no row reads taken
            log.warning("app.tunnels.facts.queue_unreadable", exc_info=True)
            return ()

    def _of(
        self,
        store: AcquireStore,
        item: WantedItem,
        queued: Collection[int] = (),
        searches: Searches | None = None,
        takes: Takes = (),
        once: _ReadOnce | None = None,
    ) -> Acquisition:
        """Read a wanted row as the card does: its follow's title and poster, its key and its requesters.

        Args:
            store: The open store.
            item: The wanted row, read from the store (its ``id`` set).
            queued: The follows a pass waiting in the supervisor's queue names.
            searches: The follows a search under way names, with the instant their rows are searched since.
            takes: The rows whose found release a pass takes.
            once: What the cards of the same answer share; ``None`` for a card read alone.

        Returns:
            The acquisition; a row whose follow cannot be read is titled by its key and asked by the owner.
        """
        assert item.id is not None  # read from the store
        once = once or self._reading_once(store)
        follow = once.follow(item.followed_id)
        follow_kind = follow.kind if follow is not None else ("movie" if item.kind == "movie" else "show")
        key = AcquisitionKey.of(item.media_ref, follow_kind).wire
        provenance = store.provenance.by_hash(item.grabbed_hash) if item.grabbed_hash is not None else None
        card = once.card(item.followed_id)
        awaited = followed_film_awaited(follow, card, self._today()) if item.kind == "movie" else None
        title = follow.shown_title if follow is not None else key
        poster = card.poster_url if card is not None else None
        if self._titles is not None:
            book = self._titles.book()
            title = book.of(item.media_ref, follow_kind, title)
            poster = book.poster(item.media_ref, follow_kind) or poster
        searches = searches or Searches()
        since = searches.of(item)
        under_way = awaited is None and searched_since(item, since)
        held = store.wanted.grab_reason(item.id)
        cannot_read = follow is not None and follow.active and unreadable(item, follow)
        return Acquisition(
            wanted_id=item.id,
            title=title,
            kind=TunnelKind(item.kind),
            status=item.status,
            # A switched download restarted the row's clock: the journey says when the title was asked.
            enqueued_at=store.wanted.asked_at_of(item.id) or item.enqueued_at,
            requesters=self._requesters(once, follow),
            media_key=key,
            asked_keys=_asked_keys(item, follow),
            season=item.season,
            episode=item.episode,
            last_search_at=item.last_search_at,
            last_search_outcome=item.last_search_outcome,
            last_search_found=item.last_search_found,
            # NO SEARCH IS PROMISED BEFORE THE RELEASE (row 813): the pass leaves the film alone until its date.
            next_search_at=None
            if awaited is not None or cannot_read or item.status != _PENDING_ROW
            else next_search_of(
                (item,), follow, card, cadence=self._cadence, search_fire=self._search_fire, now=self._clock()
            ),
            release_date=awaited.release_date if awaited is not None else None,
            release_undated=awaited is not None and awaited.release_date is None,
            release_unread=awaited is not None and awaited.release_date is None and not awaited.read,
            grabbed_hash=item.grabbed_hash,
            grabbed_at=provenance.grabbed_at if provenance is not None else None,
            release_name=(provenance.release_name or None) if provenance is not None else None,
            taken_instead=other_film_taken(provenance.release_name, follow, card) if provenance is not None else None,
            release_cost=self._release_cost(store, item.grabbed_hash),
            whole_season=self._whole_season(store, item)
            if provenance is None or provenance.dispatched_at is None
            else None,
            trigger=item.trigger,
            absorbed_by=item.absorbed_by,
            poster=poster,
            dispatched=provenance is not None and provenance.dispatched_at is not None,
            replacement_withheld=self._withheld(store, item),
            replacing=follow is not None and item.kind == "movie" and follow.replace_owned,
            subtitles_accepted=follow is not None and accepts_subtitles(follow.quality_profile_json),
            last_grab_reason=held,
            # A paused follow is searched by no pass: its card says the pause.
            criteria_unreadable=cannot_read,
            # A paused follow is tried by no pass: the card says the pause, never a next try.
            grab_failed=grab_failure_of(store.wanted.grab_failure(item.id))
            if follow is not None and follow.active
            else None,
            last_search_refusals=item.last_search_refusals,
            search_queued=item.status == _PENDING_ROW
            and item.grabbed_hash is None
            and (item.followed_id in queued or searches.rows.get(item.id) == math.inf),
            search_under_way=under_way,
            # A ROW HELD FOR A PERSON'S PICK is passed over by every pass.
            take_under_way=held not in HOLD_REASONS and _being_taken(item, takes),
        )

    def _whole_season(self, store: AcquireStore, item: WantedItem) -> WholeSeason | None:
        """Read why the engine asked a season whole, with its pack's size.

        THE REASON IS THE ONE RECORDED when the engine asked it: a season a person or the detection asks has none.

        Args:
            store: The open store.
            item: The wanted row.

        Returns:
            The reason, and the size once a pack is found; ``None`` for a row that recorded none, or is closed.
        """
        reason = item.season_reason
        if reason is None or item.id is None or item.status not in OPEN_WANTED_STATUSES:
            return None
        cost = self._release_cost(store, item.grabbed_hash)
        # The best release its last search kept: the one the next pass takes.
        found = store.candidates.list_for(item.id)[:1] if item.status == "available" else []
        size = cost.size_bytes if cost is not None else next((one.size_bytes for one in found), 0)
        return WholeSeason(reason, size or None)

    @staticmethod
    def _release_cost(store: AcquireStore, grabbed_hash: str | None) -> RatioCost | None:
        """Read what taking a row's release cost in ratio.

        Args:
            store: The open store.
            grabbed_hash: The hash the row is committed to, if any.

        Returns:
            The cost its grab recorded; ``None`` for a row holding no torrent, or grabbed before the recording.
        """
        if grabbed_hash is None:
            return None
        recorded = store.grab_costs.by_hashes([grabbed_hash]).get(grabbed_hash.lower())
        return None if recorded is None else recorded.cost

    @staticmethod
    def _withheld(store: AcquireStore, item: WantedItem) -> ReplacementWithheld | None:
        """Read why the last reswitch pass held back the replacement of the download a ``grabbed`` row holds.

        Args:
            store: The open store.
            item: The wanted row.

        Returns:
            The record, ``None`` for a row that is not ``grabbed`` (its grab is gone or never was) or that no
            pass held back.
        """
        if item.status != "grabbed" or item.grabbed_hash is None:
            return None
        return store.stall_watch.withheld([item.grabbed_hash]).get(item.grabbed_hash.lower())

    def _reading_once(self, store: AcquireStore) -> _ReadOnce:
        """Open what the cards of one answer share.

        Args:
            store: The answer's open store.

        Returns:
            It, kept for that answer alone.
        """
        return _ReadOnce(store, self._holds(), self._name_of, self._owner)

    def _requesters(self, once: _ReadOnce, follow: FollowedSeries | None) -> tuple[CardRequester, ...]:
        """Name who asked for a follow; the owner for a follow nobody asked for through the model.

        A removed follow or request reads as removed, whatever requester rows remain (row 627): the leave
        (``Follow.without_requester``) deletes them all and the owner holds the row; the removal of a follow
        whose rows reached the client (``FollowStore.delete``, an acquired film) keeps them. Never « suivi
        par » nor « demandé par » on a removal.

        Args:
            once: What the cards of the answer share.
            follow: The follow, if the row has one.

        Returns:
            Its requesters, each named, asking as they asked, or the owner alone when it has none, asking as
            the follow's scope does (``requesters_or_owner``'s rule); a removed one's, each as removed.
        """
        asked = once.asked(follow.id) if follow is not None and follow.id is not None else []
        if asked:
            accounts = [
                (AccountId(one.account_id), RequesterVia(one.via), requester_of(one).alone(once.holds).paused)
                for one in asked
            ]
        else:
            owner = once.owner()
            accounts = [(owner, RequesterVia(follow.scope) if follow is not None else RequesterVia.REQUEST, False)]
        if follow is not None and follow.removed_at is not None:
            removed = RequesterVia.REQUEST_REMOVED if follow.scope == "request" else RequesterVia.FOLLOW_REMOVED
            accounts = [(account, removed, paused) for account, _, paused in accounts]
        named = [(account, via, paused, *once.name_of(account)) for account, via, paused in accounts]
        return tuple(
            CardRequester(account, name, via, removed, paused) for account, via, paused, name, removed in named
        )


class AcquireTrackers:
    """The trackers that do not answer (a ``TrackerFacts``), read from ``acquire.db``'s ``tracker_health``."""

    def __init__(self, *, open_store: Callable[[], AcquireStore], names: Callable[[], Sequence[str]]) -> None:
        """Bind the facts to the store and to the trackers the config enables.

        Args:
            open_store: Opens ``acquire.db`` for one call; the store is closed after it.
            names: The trackers the config enables now: a record of one no longer enabled is not an outage.
        """
        self._open_store = open_store
        self._names = names

    def unreachable_trackers(self) -> Sequence[TrackerDown]:
        """Read the enabled trackers whose last call went unanswered.

        A refused identifier is an answer: that tracker is up (``TrackerHealth.answering``).

        Returns:
            Them, in the config's order, each since its first unanswered call and with its last answer.
        """
        with closing(self._open_store()) as store:
            rows = [store.tracker_health.get(name) for name in self._names()]
        down = [row for row in rows if row is not None and not row.reachable]
        return [TrackerDown(row.tracker, row.unreachable_since, row.last_ok_at) for row in down]


class AcquireRequests:
    """The requests of ``acquire.db`` a release given up leaves waiting (a ``ReleasesAgain``)."""

    def __init__(self, open_store: Callable[[], AcquireStore]) -> None:
        """Hold how ``acquire.db`` is opened.

        Args:
            open_store: Opens ``acquire.db`` for one call; the store is closed after it.
        """
        self._open_store = open_store

    def seek_another(self, wanted_id: int, info_hash: str) -> bool:
        """Put a request back to the search, the release it holds excluded.

        Left as it is: a request closed, one that took another release since, and the replacement of a film the
        library holds, which ends with the release given up (row 1012).

        Args:
            wanted_id: The request.
            info_hash: The release given up, any letter case.

        Returns:
            Whether it is searched again.
        """
        with closing(self._open_store()) as store, store.transaction():
            wanted = store.wanted.get(wanted_id)
            if wanted is None or (wanted.grabbed_hash or "").lower() != info_hash.lower():
                return False
            follow = store.follow.get(wanted.followed_id)
            if follow is not None and follow.replace_owned:
                return False
            return store.wanted.requeue_for_reswitch(wanted_id, info_hash, int(time.time()))

    def standing(self, wanted_id: int, info_hash: str) -> dict[str, Any] | None:
        """Read how a request holds a release about to be given up, so :meth:`stand_again` puts it back.

        Args:
            wanted_id: The request.
            info_hash: The release, any letter case.

        Returns:
            Its row, plain values, and whether it replaces a film the library holds; ``None`` when it does not hold
            that release: nothing of it is about to change.
        """
        with closing(self._open_store()) as store:
            wanted, before = store.wanted.get(wanted_id), store.wanted.standing(wanted_id)
            if wanted is None or before is None or (wanted.grabbed_hash or "").lower() != info_hash.lower():
                return None
            follow = store.follow.get(wanted.followed_id)
            return {**before, "replacing": follow is not None and follow.replace_owned}

    def stand_again(self, wanted_id: int, before: Mapping[str, Any]) -> bool:
        """Put a request back as it stood before its release was given up.

        One that took another release since keeps it, and one closed since stays closed; a replacement, which ended
        with its release, is authorised again, unless its film was asked anew since.

        Args:
            wanted_id: The request.
            before: What :meth:`standing` read.

        Returns:
            Whether it holds that release again.
        """
        with closing(self._open_store()) as store, store.transaction():
            wanted = store.wanted.get(wanted_id)
            if wanted is None:
                return False
            asked = store.wanted.find(
                followed_id=wanted.followed_id,
                kind=wanted.kind,
                season=wanted.season,
                episode=wanted.episode,
                statuses=tuple(sorted(OPEN_WANTED_STATUSES)),
            )
            if asked is not None and asked.id != wanted_id:
                return False
            back = store.wanted.stand_again(wanted_id, before, ended_too=before["replacing"])
            if back and before["replacing"]:
                store.follow.set_replace_owned(wanted.followed_id)
            return back


class ProvenanceGrabDates:
    """When the engine grabbed a release (a ``GrabDates``), and for which acquisition (a ``GrabLinks``).

    Only a grab the engine made has a record, keyed by its torrent's hash; a direct add has none.
    The reads are the provenance store's own, which answers a miss when it cannot read. A folder
    moved by hand takes its records with it (a ``GrabRecords``), so it stays dated; a removed one's
    are closed, so they date no other folder of its name.
    """

    def __init__(self, open_store: Callable[[], AcquireStore]) -> None:
        """Hold how ``acquire.db`` is opened.

        Args:
            open_store: Opens ``acquire.db`` for one call; the store is closed after it.
        """
        self._open_store = open_store

    def move_path(self, old_path: str, new_path: str) -> None:
        """Point the open records of a folder moved by hand at where it now is, as the engine's moves do.

        The store's own ``move_path``: every open record at *old_path* or under it goes to
        *new_path*. Advisory: the folder has moved already, so a failure is logged, never raised.

        Args:
            old_path: Where the folder was.
            new_path: Where it is now.
        """
        try:
            with closing(self._open_store()) as store:
                store.provenance.move_path(old_path, new_path)
        except Exception as exc:  # noqa: BLE001 — advisory: the move is done, whatever acquire.db says
            log.warning("app.tunnels.facts.grab_move_failed", old_path=old_path, new_path=new_path, error=str(exc))

    def close_path(self, path: str) -> None:
        """Take the open records of a removed folder out of every folder, and end the replacements it carried.

        The store's own ``close_path``: each record at *path* or under it keeps its journey, in no
        folder. A replacement whose film want holds one of those torrents ends with its staged medium
        (« Abandonner », a deletion): its flag is lowered in the same transaction (row 1012). Advisory: the
        folder is gone already, so a failure is logged, never raised.

        Args:
            path: Where the folder was.
        """
        try:
            with closing(self._open_store()) as store, store.transaction():
                hashes = store.provenance.hashes_under(path)
                store.provenance.close_path(path)
                ended = store.follow.end_replacements_of(hashes)
            if ended:
                log.info("app.tunnels.facts.replacement_ended", path=path, followed_ids=ended)
        except Exception as exc:  # noqa: BLE001 — advisory: the removal is done, whatever acquire.db says
            log.warning("app.tunnels.facts.grab_close_failed", path=path, error=str(exc))

    def close_release(self, info_hash: str) -> None:
        """Take one release out of the folder it shared with others, and end the replacement it was.

        Advisory, as :meth:`close_path`: its files are gone from there already.

        Args:
            info_hash: The release's torrent.
        """
        try:
            with closing(self._open_store()) as store, store.transaction():
                store.provenance.close_release(info_hash)
                store.follow.end_replacements_of([info_hash])
        except Exception as exc:  # noqa: BLE001 — advisory: the removal is done, whatever acquire.db says
            log.warning("app.tunnels.facts.grab_close_failed", info_hash=info_hash, error=str(exc))

    def move_release(self, info_hash: str, new_path: str) -> None:
        """Point one release's record at the folder its files went to, the others of the folder it shared left alone.

        Advisory, as :meth:`move_path`.

        Args:
            info_hash: The release's torrent.
            new_path: Where its files are now.
        """
        try:
            with closing(self._open_store()) as store:
                store.provenance.move_release(info_hash, new_path)
        except Exception as exc:  # noqa: BLE001 — advisory: the move is done, whatever acquire.db says
            log.warning("app.tunnels.facts.grab_move_failed", info_hash=info_hash, new_path=new_path, error=str(exc))

    def end_replacements(self, path: str) -> None:
        """End the replacements whose release is in a folder said to be no medium, its records left on it.

        Advisory: the folder has moved already, so a failure is logged, never raised.

        Args:
            path: The folder its records name.
        """
        try:
            with closing(self._open_store()) as store, store.transaction():
                ended = store.follow.end_replacements_of(store.provenance.hashes_under(path))
            if ended:
                log.info("app.tunnels.facts.replacement_ended", path=path, followed_ids=ended)
        except Exception as exc:  # noqa: BLE001 — advisory: the move is done, whatever acquire.db says
            log.warning("app.tunnels.facts.replacement_end_failed", path=path, error=str(exc))

    def of_torrent(self, info_hash: str) -> int | None:
        """Read when a torrent was grabbed.

        Args:
            info_hash: The torrent's hash.

        Returns:
            The grab's epoch; ``None`` for a torrent with no grab record.
        """
        with closing(self._open_store()) as store:
            row = store.provenance.by_hash(info_hash)
        return None if row is None else row.grabbed_at

    def acquisition_of(self, info_hash: str) -> GrabbedFor | None:
        """Read the acquisition still waiting on a torrent it grabbed (row 100).

        The wanted row holds the grabbed hash until its medium is found in the library; one closed
        meanwhile names no acquisition still asking for it.

        Args:
            info_hash: The torrent's hash, in whatever case the client spells it.

        Returns:
            The open wanted row holding that hash, the oldest of several; ``None`` for a direct add.
        """
        wanted = info_hash.lower()
        with closing(self._open_store()) as store:
            listings = (store.wanted.list_searching, store.wanted.list_available, store.wanted.list_grabbed)
            holding = [
                item
                for listing in listings
                for item in listing()
                if item.id is not None and (item.grabbed_hash or "").lower() == wanted
            ]
        if not holding:
            return None
        first = min(holding, key=lambda item: item.id or 0)
        assert first.id is not None  # filtered above
        return GrabbedFor(wanted_id=first.id, followed_id=first.followed_id)

    def of_folder(self, folder: str) -> int | None:
        """Read when the releases still tracked in a staged folder were grabbed.

        A journey at its end (dispatched, reconciled) is no longer in the folder.

        Args:
            folder: The folder.

        Returns:
            The oldest of their grab epochs, so the folder never claims a later choice than any
            release in it; ``None`` when no grab is tracked in it.
        """
        with closing(self._open_store()) as store:
            rows = [store.provenance.by_hash(info_hash) for info_hash in store.provenance.hashes_under(folder)]
        return min((row.grabbed_at for row in rows if row is not None and row.grabbed_at is not None), default=None)


class NeverTaken:
    """Of some torrents, those whose download is complete and that the arrival watch will never take.

    The card's own reading (``CardReads._held_download``), for an act that ends such a request: the triage
    keeps the torrent, or the watch refuses it (taken once already, superseded).
    """

    def __init__(
        self,
        read: Callable[[Collection[str]], Mapping[str, Download]],
        tunnel_of: Callable[[str], Tunnel | None],
        ingested: Callable[[str], bool],
    ) -> None:
        """Bind the reader to the client, the tunnels and the ingest record.

        Args:
            read: Of some hashes, the torrents the download client holds, by lowercase hash, read in ONE
                request, raising ``ApiError`` when it does not answer (``SharedTorrentClient.read_downloads``):
                the act that asks waits one call of the client, never one per torrent.
            tunnel_of: A torrent's tunnel, by its hash.
            ingested: Whether the ingest record lists a hash.
        """
        self._read = read
        self._tunnel_of = tunnel_of
        self._ingested = ingested

    def __call__(self, hashes: Collection[str], grabbed_at: Mapping[str, int] | None = None) -> TorrentsReading:
        """Read which of *hashes* will never arrive, and which the client no longer holds.

        Args:
            hashes: The torrents' hashes.
            grabbed_at: When the ask took each, by lowercase hash: one its own journey filed since is not refused
                (``watch_refusal``). Without it every journey ended filed is a refusal.

        Returns:
            The reading; one still downloading is named nowhere, and a client that does not answer says so.
        """
        if not hashes:
            return TorrentsReading()
        try:
            held = self._read(hashes)
        except ApiError:
            return TorrentsReading(answered=False)
        never_taken: set[str] = set()
        absent: set[str] = set()
        gone: set[str] = set()
        for info_hash in hashes:
            key = info_hash.lower()
            download = held.get(key)
            since = (grabbed_at or {}).get(key)
            if download is None:
                absent.add(key)
                if not _files(self._tunnel_of(info_hash), since):
                    gone.add(key)
            elif download.progress >= 1.0 and (
                download.kept
                or watch_refusal(self._tunnel_of(info_hash), partial(self._ingested, info_hash), since) is not None
            ):
                never_taken.add(key)
        return TorrentsReading(never_taken=frozenset(never_taken), absent=frozenset(absent), gone=frozenset(gone))


def never_filed(read: NeverTaken) -> Callable[[Mapping[str, int | None]], Collection[str]]:
    """Give « what is on its way » its reading of the downloads that will never be filed.

    Args:
        read: The reader.

    Returns:
        Of some torrents and the instants their requests took them, those; none while the client does not answer.
    """
    return lambda torrents: (
        read(torrents.keys(), {torrent: at for torrent, at in torrents.items() if at is not None}).never_taken
    )


def _files(tunnel: Tunnel | None, grabbed_at: int | None) -> bool:
    """Whether a journey files a torrent the client no longer holds, or filed it for the ask that took it.

    Args:
        tunnel: The torrent's tunnel, if any.
        grabbed_at: When the ask took the torrent, if known.

    Returns:
        True for a journey under way (a staged medium needs its torrent no more), and for one ended filed
        since the grab, whose ask the reconciliation closes as owned.
    """
    if tunnel is None or tunnel.state is TunnelState.CLOSED:
        return False
    if tunnel.state is TunnelState.DONE:
        return grabbed_at is not None and tunnel.created_at >= grabbed_at
    return True


#: The states whose beginning only the watcher read.
_DATED: Final = frozenset({DownloadStanding.STILL, DownloadStanding.BROKEN})


class WatchedDownloads:
    """The client's torrents, read beside what the watcher last read of them: the card's ``DownloadFacts``.

    ONE ANSWER CANNOT SAY since when a download stands still, that a torrent was removed, nor how it stood before the
    client fell silent. The watcher's readings do (:mod:`personalscraper.acquire.download_readings`), and « removed »
    is theirs alone: a torrent the client lacks at one answer keeps the last state it gave until the watcher's next one.
    """

    def __init__(
        self,
        client: SharedTorrentClient,
        open_store: Callable[[], AcquireStore],
    ) -> None:
        """Hold both; nothing is contacted yet.

        Args:
            client: The download client.
            open_store: Opens the acquire store for one read (closed after it).
        """
        self._client = client
        self._open_store = open_store

    def download(self, info_hash: str) -> Download | None:
        """Read one torrent.

        Args:
            info_hash: Its hash.

        Returns:
            Its download as the client says it now; else as the watcher last read it, removed or dated; ``None`` for a
            torrent neither knows.
        """
        silent = False
        try:
            now = self._client.read_downloads({info_hash}).get(info_hash.lower())
        except ApiError:
            now, silent = None, True
        if now is not None and now.standing not in _DATED:
            return now
        with closing(self._open_store()) as store:
            held = store.download_readings.get(info_hash)
        if now is not None:
            if held is not None and held.state == now.standing.value:
                return replace(now, since=held.still_since)
            # Read still once is a download just taken as often as one nobody serves: the watcher's reading says which.
            return now if now.standing is DownloadStanding.BROKEN else replace(now, standing=DownloadStanding.RUNNING)
        if held is None:
            return None
        if held.removed_at is not None:
            return Download(held.progress or 0.0, standing=DownloadStanding.REMOVED, since=held.missed_at)
        if held.state is None or held.progress is None:
            return None
        return Download(
            held.progress,
            standing=DownloadStanding(held.state),
            since=held.still_since if held.state in _DATED else None,
            known_at=held.answered_at if silent else None,
        )


class SharedTorrentClient:
    """The download client, borrowed from the process's one session at each call (``shared_torrent_client``).

    A ``TorrentHolder`` for the staged verbs, and the card's ``DownloadFacts``.
    """

    def __init__(self, torrent: TorrentConfig) -> None:
        """Hold the ``torrent`` section; nothing is contacted yet.

        Args:
            torrent: The configuration's ``torrent`` section.
        """
        self._torrent = torrent

    def get_by_hashes(self, hashes: set[str]) -> Sequence[object]:
        """Answer the torrents among *hashes* the client holds.

        Args:
            hashes: The hashes asked.

        Returns:
            One torrent per hash held.

        Raises:
            ApiError: The client is not configured, or does not answer.
        """
        try:
            with shared_torrent_client(self._torrent) as client:
                if client is None:
                    raise ApiError(provider=_NO_CLIENT, http_status=0, message="no client configured")
                return list(client.get_by_hashes(hashes))
        except ApiError:
            raise
        except TORRENT_LISTING_ERRORS as exc:
            raise ApiError(provider=_NO_CLIENT, http_status=0, message=type(exc).__name__) from exc

    def every(self) -> Sequence[TorrentItem]:
        """List every torrent the client holds, whoever's: for reading, never acting.

        Returns:
            Them.

        Raises:
            Exception: Whatever the client raises when it cannot list; ``ApiError`` when none answers.
        """
        with shared_torrent_client(self._torrent) as client:
            if client is None:
                raise ApiError(provider=_NO_CLIENT, http_status=0, message="no client configured")
            return list_whole(client)

    def download(self, info_hash: str) -> Download | None:
        """Read one torrent's progress, and whether the instance's own triage leaves it alone.

        The triage is read off the same answer (its tags, its category): no second call to the client.

        Args:
            info_hash: Its hash.

        Returns:
            Its download; ``None`` when the client does not hold it or does not answer.
        """
        return self.downloads_of({info_hash}).get(info_hash.lower())

    def downloads_of(self, hashes: Collection[str]) -> dict[str, Download]:
        """Read several torrents' progress and triage in one request to the client.

        Args:
            hashes: Their hashes.

        Returns:
            The torrents the client holds among them, by lowercase hash; none when it does not answer.
        """
        try:
            return self.read_downloads(hashes)
        except ApiError:
            return {}

    def read_downloads(self, hashes: Collection[str]) -> dict[str, Download]:
        """Read several torrents' progress and triage, a silent client told apart from an absent torrent.

        Args:
            hashes: Their hashes.

        Returns:
            The torrents the client holds among them, by lowercase hash.

        Raises:
            ApiError: The client is not configured, or does not answer.
        """
        held = self._read_whole(set(hashes))
        scope = self._torrent.active_scope()
        asked = {one.lower() for one in hashes}
        read: dict[str, Download] = {}
        for one in held:
            progress = getattr(one, "progress", None)
            if not isinstance(progress, int | float):
                continue
            key = str(getattr(one, "hash", "") or "").lower()
            if key not in asked:
                if len(asked) != 1:
                    continue
                # An item that names no hash answers the one hash asked.
                (key,) = asked
            completed_at = getattr(one, "completion_on", None)
            read[key] = Download(
                progress=float(progress),
                kept=triage_skip_reason(one, scope),  # type: ignore[arg-type]  # a client item
                standing=standing_of(one),
                completed_at=int(completed_at) if isinstance(completed_at, int | float) and completed_at > 0 else None,
            )
        return read

    def listed(self, hashes: Collection[str]) -> dict[str, object]:
        """Of some torrents, those the client holds, whoever's they are, in one request.

        Args:
            hashes: Their hashes.

        Returns:
            The client's own items, by lowercase hash.

        Raises:
            ApiError: The client is not configured, or does not answer.
        """
        return {str(getattr(one, "hash", "") or "").lower(): one for one in self._read_whole(set(hashes))}

    def _read_whole(self, hashes: set[str]) -> Sequence[object]:
        """Answer the torrents among *hashes* the client holds, whoever's they are: for reading, never acting.

        A scoped client's own lookup leaves out a torrent filed under another instance's category, which then
        read as absent: its triage reason (``not_own``) could never be said.

        Args:
            hashes: The hashes asked.

        Returns:
            One torrent per hash held, the other instances' included.

        Raises:
            ApiError: The client is not configured, or does not answer.
        """
        try:
            with shared_torrent_client(self._torrent) as client:
                if client is None:
                    raise ApiError(provider=_NO_CLIENT, http_status=0, message="no client configured")
                # Looked up on the class: a mock answers any attribute, a real client declares it.
                whole = getattr(type(client), "get_by_hashes_whole", None)
                if callable(whole):
                    return list(whole(client, hashes))
                return list(client.get_by_hashes(hashes))
        except ApiError:
            raise
        except TORRENT_LISTING_ERRORS as exc:
            raise ApiError(provider=_NO_CLIENT, http_status=0, message=type(exc).__name__) from exc

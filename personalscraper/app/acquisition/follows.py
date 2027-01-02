"""``FollowService``: the follows, their requesters, quality and pause, removal, restore and reassign (K3 P7).

Every use case loads the :class:`~personalscraper.app.acquisition.model.Follow` aggregate, applies one
rule of the model, and saves it through
:class:`~personalscraper.app.acquisition.follow_repository.FollowRepository`, which writes the
requesters and their PROJECTION (``min_resolution``, ``active``, DESIGN § 2.4) on the follow's row in
one transaction. The load and the save of one follow share ONE store transaction (``BEGIN IMMEDIATE``,
:meth:`AcquireStore.transaction`): the save sets the requesters to the loaded snapshot, so a join
committed between them, by this process or another (a CLI's re-projection), would otherwise be lost.

A follow an account made, joined or took back is published as ``SeriesFollowed``, one it left as
``SeriesUnfollowed``, a pause, a floor or a requester moved as ``AcquisitionChanged``, after the write
commits: another screen reads its follows again. A write that changes nothing publishes nothing.

What is in force is read from the requesters whose ROLE holds the right (round 10 Q6); the roles are
read from ``app.db``, never from the engine, which stores requesters as opaque account ids.

A write the repository reports as starting the follow (``active`` false → true: created, revived,
its last pause lifted) asks the supervisor for a ``prime`` of it, AFTER the transaction commits, so the
actor is already among the requesters the ask is authorised against (DESIGN § 2.3). The ask never
breaks the write: refused or failed, the follow stands and ``app.follows.prime_ask_failed`` is logged.

Reads filter by :meth:`Follow.readable_by` (``acquisition.see.others`` or membership), a filter on
the answer, never a refusal; ``Actor.is_requester`` is the acts' own scope, not the reads'.

``AccountRightsChanged`` (a role's rights moved) re-projects the follows its accounts asked for, so a
setting whose right was taken away stops counting; ``acquisition-follows-reproject`` does the same for
every follow on demand. A re-projection that turns a follow back on (a pause that stops counting) asks
its ``prime`` as the system actor, the act being nobody's.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from typing import TYPE_CHECKING, Literal, Protocol

from personalscraper.acquire.arriving import ArrivingRead
from personalscraper.acquire.cadence import (
    ALL_FILTERED,
    CONCLUDED_OUTCOMES,
    KEPT_OUTCOMES,
    KEY_REFUSED_OUTCOME,
    NOT_FOUND_OUTCOMES,
    OUTAGE_OUTCOMES,
    REFUSAL_OUTCOMES,
)
from personalscraper.acquire.catalogue import joined_identity
from personalscraper.acquire.desired import (
    ProfileOverride,
    accepts_subtitles,
    override_of,
    quality_profile_from_json,
    source_criteria_from_json,
    source_criteria_to_json,
)
from personalscraper.acquire.detect import MOVIE_DEDUP_STATUSES, FilmJourneys, filed_since_asked
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_OFF_PROFILE,
    HOLD_REASONS,
    OPEN_WANTED_STATUSES,
    FollowedSeries,
    FollowKind,
    SeriesCatalog,
    WantedItem,
    grab_failure_of,
    held_pick_of,
)
from personalscraper.acquire.events import (
    AcquisitionChanged,
    SeriesFollowed,
    SeriesUnfollowed,
    WantedAbandoned,
    WantedEnqueued,
)
from personalscraper.acquire.film_release import (
    Awaited,
    FilmRelease,
    film_release_of,
    followed_film_awaited,
    followed_film_can_exist,
)
from personalscraper.acquire.general_profile import general_profile
from personalscraper.acquire.metadata_enrich import FollowMetadata, PosterChoice, enrich_follow_metadata
from personalscraper.acquire.obligations import DEFAULT_CONFIRM_ABSENT_AFTER_S
from personalscraper.acquire.orchestrator import CAUSE_OF_OUTCOME
from personalscraper.acquire.reconcile import ABSENT_SINCE, owned_for
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.acquire.season import without_covered
from personalscraper.acquire.stored_criteria import unreadable
from personalscraper.app.accounts.authorise import authorise, requires
from personalscraper.app.accounts.events import AccountRightsChanged
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.model import RemovedAccount
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import Right, holds
from personalscraper.app.acquisition.completeness import OwnershipReader, episode_states
from personalscraper.app.acquisition.follow_poster_asks import PERSON_WAIT_S, FollowPosterAsks, answer_by
from personalscraper.app.acquisition.follow_repository import FollowAmbiguous, FollowRepository
from personalscraper.app.acquisition.long_waits import last_aired
from personalscraper.app.acquisition.model import (
    UNSET,
    AcquisitionKey,
    Follow,
    FollowId,
    FollowRemoved,
    InForce,
    NotARequester,
    QualityFloor,
    RightCheck,
    Scope,
    TorrentsReading,
    Unset,
    Via,
)
from personalscraper.app.acquisition.refusals import (
    refuse_already_asked,
    refuse_ambiguous,
    refuse_client_silent,
    refuse_complete,
    refuse_held,
    refuse_not_better,
    refuse_not_found,
    refuse_not_held,
    refuse_not_own,
    refuse_not_requester,
    refuse_not_restorable,
    refuse_now_followed,
    refuse_ownership_unknown,
    refuse_quality_unknown,
    refuse_shared,
    refuse_show_only,
    refuse_still_arriving,
)
from personalscraper.app.acquisition.replacement import (
    above_the_copy,
    already_asks,
    join_replacement,
    lines_held,
    settle_quality,
    write_replacement,
)
from personalscraper.app.acquisition.states import (
    aired_when_over,
    derive_follow_status,
    derive_movie_status,
    season_ahead,
    select_wanted_facts,
)
from personalscraper.app.errors import AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.library.one_title import NO_LIBRARY_TITLES, OneTitle, TitleBook
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind, RunTrigger
from personalscraper.app.tunnels.facts import (
    Searches,
    coming_by_itself,
    follow_searches,
    next_search_of,
    searched_since,
)
from personalscraper.app.tunnels.on_its_way import NOTHING_COMING, Coming
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.cadence import Cadence
    from personalscraper.acquire.domain import FollowCard, WantedKind
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.acquisition.held_films import HeldFilm, HeldFilms
    from personalscraper.app.acquisition.seasons import HeldShows
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus, SubscriptionToken

log = get_logger("app.follows")

# ``RefusalCause`` and ``SearchRefusals`` are the types :class:`FollowView` serves (row 857): the routes read them here,
# and ``ProfileOverride`` as well.
__all__ = [
    "AccountRef",
    "AskCounts",
    "ChosenProfile",
    "JoinedProfile",
    "FollowService",
    "FollowView",
    "ProfileOverride",
    "Reassigned",
    "RefusalCause",
    "RefusedSearch",
    "SearchRefusals",
    "account_rights",
    "prime",
    "requester_name",
]

#: The card status a follow reads while a ``prime`` of it is queued or running (v0's card, DESIGN § 2.3).
VERIFYING = "verifying"

#: The ``updateFollow`` status that pauses; any other resumes (K3-G10 makes the field an enum).
PAUSED_STATUS = "disabled"

#: What a reassign names: a standing follow, or a one-off request's card (§ 2.6).
Reassigned = Literal["follow", "card"]

#: The row families a follow's searches are counted over.
_ROW_KINDS: tuple[WantedKind, ...] = ("episode", "season", "movie")

#: The wanted status of a row the search pass visits again by its cadence.
_WAITING_ON_SEARCH = "pending"
#: The status of a row while a pass searches it.
_BEING_SEARCHED = "searching"

#: Those said of releases that came back, none of the season or the episode asked.
_MET_OTHERS = frozenset({"no_matching_episode", "no_matching_season"})

#: The statuses of a row that holds a torrent the client may still have: grabbed, or a season fallen back on its pack.
_HOLDS_A_TORRENT = frozenset({"grabbed", "fallback_episodes"})

#: The statuses of a row a person's pick can still hold: it waits to be taken, or a pass holds its claim.
_TAKEABLE_AGAIN = frozenset({"pending", "available", "searching"})

#: The card statuses that say nothing is asked (« À jour », « Terminé »), and the two an ask still waiting on a
#: search reads instead (row 895).
_SETTLED_STATUSES = frozenset({"up_to_date", "ended"})
_PENDING_STATUS = "pending"
_UNVERIFIED_STATUS = "unverified"

#: The card status of a film that is not out yet (row 813), as of a show whose first episode is ahead.
_ANNOUNCED_STATUS = "announced"

#: The statuses of a row whose release is offered or taken and not yet filed: what its search refused beside that
#: release is said while the release is on its way.
_RELEASE_KEPT = frozenset({"available", "grabbed", "fallback_episodes"})

#: The episode states the card counts as « in motion » (an absorbed episode's season carries it).
_ACQUIRING_STATUS = "acquiring"
#: A release found that no pass has taken yet.
_TO_GRAB_STATUS = "to_grab"
_ACQUIRING = frozenset({_ACQUIRING_STATUS, "absorbed"})


@dataclass(frozen=True)
class AccountRef:
    """An account named by an answer: a requester.

    Attributes:
        id: The account's key.
        name: Its display name; the one it had when it was deleted, its key when nothing names it.
        removed: The account was deleted.
    """

    id: AccountId
    name: str
    removed: bool = False


@dataclass(frozen=True)
class JoinedProfile:
    """The choices an add would join (:meth:`FollowService.read_joined_profile`).

    Attributes:
        joins: Whether others' standing follow or request is joined.
        subtitles_accepted: Its VOSTFR exception.
        override: What it changes in the quality profile.
    """

    joins: bool
    subtitles_accepted: bool = False
    override: ProfileOverride = field(default_factory=ProfileOverride)


@dataclass(frozen=True)
class ChosenProfile:
    """What a person chose of one acquisition's quality profile, while adding it or afterwards, in one write.

    A PART LEFT OUT CHANGES NOTHING, and is not the same as one emptied on purpose: ``None`` for the floor clears
    it, ``False`` withdraws the exception, an empty override goes back to the profile.

    Attributes:
        floor: The person's own resolution floor.
        subtitles_accepted: Whether the acquisition also takes a release subtitled in French.
        override: What the acquisition changes in the profile for itself, the whole of it.
    """

    floor: QualityFloor | None | Unset = UNSET
    subtitles_accepted: bool | None = None
    override: ProfileOverride | None = None


@dataclass(frozen=True)
class RefusedSearch:
    """The latest concluded search of a follow's waiting rows that found releases and kept none (row 857).

    On a show the follow's rows are many: the search names its own row (season, episode) and its hour, so a
    screen never lets it pass for the search of the row it shows.

    Attributes:
        refusals: What it found and which demand of the quality profile refused it.
        season: The season of its row; ``None`` for a film.
        episode: The episode of its row; ``None`` for a film or a season row.
        searched_at: When it ran, epoch seconds; ``None`` when the row holds no date.
    """

    refusals: SearchRefusals
    season: int | None
    episode: int | None
    searched_at: int | None


@dataclass(frozen=True)
class AskCounts:
    """How many of a follow's waiting wanted rows stand at each outcome of their last search (row 633).

    A fact about the ASKS the follow made, never about its catalogue: a follow with no catalogue still has rows
    that were searched, and what those searches concluded is known whatever the catalogue holds. The four counts
    partition the waiting rows, so they sum to the number of asks still waiting on a search.

    Attributes:
        found_nothing: Rows whose last search concluded that no release of what they want is there.
        found_others: How many of :attr:`found_nothing` met releases all the same, none of what they want: « nothing
            found » is false of them.
        all_filtered: Rows whose last search found releases and the quality profile rejected every one.
        inconclusive: Rows searched whose last search concluded nothing (an outage, a broken key, an API error).
        not_searched: Rows the search pass never took.
    """

    found_nothing: int
    all_filtered: int
    inconclusive: int
    not_searched: int
    found_others: int = 0


#: Whether a pass searches a follow now, or the search asked of it waits its turn.
type SearchUnderWay = Literal["running", "waiting"]


@dataclass(frozen=True)
class FollowView:
    """A follow as an actor reads it: the contract's ``Follow`` facts, unformatted.

    Attributes:
        key: The medium's wire key, ``"<provider>:<providerId>"``.
        title: Its title.
        kind: ``"show"`` or ``"movie"``.
        year: Its year, ``None`` when unknown.
        status: The card status (the single derivation's, ``verifying`` while a prime of it runs).
        show_status: The show's production status (« Continuing »), ``None`` for a film or unknown.
        added_at: Epoch seconds the READER's follow was made: its own ask's ``since``, else the row's.
        next_air_date: The next cached air date of a show, ISO, ``None`` when none is known or for a film.
        searches: Searches that concluded for its rows (``wanted.attempts`` summed; a grab claim adds none).
        next_search_at: When the search pass takes one of its waiting rows again, epoch seconds: the first pass
            the scheduler fires at or after the sooner of their own cadence tiers' dates, the follow's override
            first. ``None`` when no row waits on a search, a row was never searched (the next pass takes it), the
            follow is paused, no pass is scheduled or no cadence policy is wired, or it is searched now.
        search_under_way: ``"running"`` while a pass searches it, ``"waiting"`` while the search asked of it waits
            its turn; ``None`` otherwise, and for a paused follow or a film not out yet, which no pass takes.
        all_filtered: A row waiting on a search concluded that releases exist and the quality profile rejects every
            one of them: the card says so, apart from « nothing found ».
        search_inconclusive: A row waiting on a search was searched and the search concluded nothing about what the
            trackers hold (an outage, a broken key, an API error): the card must not say « nothing found ».
        search_key_refused: A row waiting on a search was refused by every tracker for the identifier given
            (``tracker_auth``): inconclusive too, and named, since no wait repairs it.
        ask_counts: Its waiting wanted rows counted per outcome of their last search; ``None`` when no row waits on
            a search.
        search_refusals: What the latest concluded search of a row waiting on a search found and why it kept none
            (row 857); ``None`` when no waiting row's search concluded with a stored refusal.
        aired: Aired episodes known, shows only (``None`` for a film or with no cached catalogue).
        owned: Aired episodes the library holds, shows only (``None`` likewise).
        on_its_way: Aired episodes not held that a release taken or a journey brings, or of a season asked whole.
        only_asked: Of those, the ones asked, that no release is taken for yet.
        ids: The medium's provider ids.
        poster: The poster's address, ``None`` when none is known.
        requesters: Who asked for it, the owner for a follow written before requesters existed.
        own_quality: The floor the reader set, ``None`` when it set none or is not a requester.
        quality: The floor in force.
        own_paused: Whether the reader paused its own ask.
        paused: Whether the follow is paused in force.
        replacing: A film follow carries a replacement asked and not yet ended (row 1012).
        search_set_aside: What the latest search that KEPT a release refused beside it, for a row whose release
            is offered or taken and not yet filed; ``None`` when no such search refused a release.
        pick_held: Why the release a person picked for one of its rows was not taken, while that row waits to be
            taken again (``over_size``, ``not_freeleech``, ``gone``, ``failed``); ``None`` when no row is held.
        release_date: A film's release date while it is still ahead, ISO-8601 (row 813), paused or not;
            ``None`` for a show, a film that is out, or one whose date is not known.
        release_undated: The provider announces the film and names no date for it.
        release_unread: With it: the provider was not asked for the date yet, which the detection reads.
        answered_by: The film a film's request brought in its place, nothing seeking the one asked for; ``None``
            otherwise.
        filed_since_asked: A journey filed the film since it was asked and nothing seeks it: deleted from the
            library, it is not searched again, and its follow ends.
        subtitles_accepted: A person asked, for this acquisition alone, that a release in the original version
            subtitled in French be taken when no French one is offered.
        profile_override: What this acquisition changes in the quality profile for itself; empty when nothing.
        kept_going_by: Who else follows it, may pause it and has not: while there is one, the reader's own pause
            stops nothing.
        refused_by_profile: How many of its requests a change of the profile searches again, and downloads when a
            release then suits; 0 while the follow is paused.
        search_unread: What stopped the latest search of a waiting row that concluded nothing; ``None`` otherwise.
        criteria_unreadable: A waiting request's stored criteria cannot be read: no pass searches it until a search
            is asked again.
        grab_failed: Why one of its rows still waits after a grab that took nothing, or after a download that
            ended before its time; ``None`` when no grab left a reason, or once a search ran since.
    """

    key: str
    title: str
    kind: FollowKind
    year: int | None
    status: str
    show_status: str | None
    added_at: int
    next_air_date: str | None
    searches: int
    next_search_at: int | None
    all_filtered: bool
    search_inconclusive: bool
    ask_counts: AskCounts | None
    search_refusals: RefusedSearch | None
    aired: int | None
    owned: int | None
    ids: MediaRef
    poster: str | None
    requesters: tuple[AccountRef, ...]
    own_quality: QualityFloor | None
    quality: QualityFloor | None
    own_paused: bool
    paused: bool
    replacing: bool = False
    search_set_aside: RefusedSearch | None = None
    pick_held: str | None = None
    search_key_refused: bool = False
    search_unread: str | None = None
    criteria_unreadable: bool = False
    release_date: str | None = None
    release_undated: bool = False
    release_unread: bool = False
    filed_since_asked: bool = False
    answered_by: str | None = None
    subtitles_accepted: bool = False
    grab_failed: str | None = None
    profile_override: ProfileOverride = field(default_factory=ProfileOverride)
    refused_by_profile: int = 0
    kept_going_by: tuple[AccountRef, ...] = ()
    on_its_way: int = 0
    only_asked: int = 0
    search_under_way: SearchUnderWay | None = None


def _film_want(row: FollowedSeries, films: list[WantedItem]) -> WantedItem:
    """A film follow's want, as the ownership predicate reads it: its open row, else one holding no release.

    Args:
        row: The film follow's row (its ``id`` set).
        films: Its movie wanted rows, every status.

    Returns:
        The open row; else a pending row not written, so a replacement with no open want reads not owned.
    """
    assert row.id is not None
    live = next((item for item in films if item.status in OPEN_WANTED_STATUSES), None)
    if live is not None:
        return live
    return WantedItem(media_ref=row.media_ref, kind="movie", status="pending", enqueued_at=0, followed_id=row.id)


def prime(follow_id: FollowId, wanted_ids: Collection[int] = ()) -> AcquisitionJob:
    """The amorce of one follow: its detect, then its search, then its grab.

    Args:
        follow_id: The follow's row.
        wanted_ids: The only rows to search and grab, nothing detected; empty for the whole amorce.

    Returns:
        The supervisor's job.
    """
    return AcquisitionJob(JobKind.PRIME, followed_id=int(follow_id), wanted_ids=tuple(sorted(wanted_ids)))


def requester_name(app_store: AppStore, account: AccountId) -> tuple[str, bool]:
    """How the account that asked for a medium is named, deleted or not.

    Args:
        app_store: The environment's ``app.db``.
        account: Its key.

    Returns:
        Its name and whether the account was deleted; the key itself for one nothing names.
    """
    found = app_store.accounts.account(account)
    if found is not None:
        return found.name, False
    removed = app_store.accounts.removed_account(account)
    return (account, False) if removed is None else (removed.name, True)


def account_rights(app_store: AppStore) -> RightCheck:
    """Whether an account's ROLE holds a right, read from ``app.db`` once per account.

    The role alone decides (Admin holds every right): what is in force on a follow is the
    requesters' standing, not the instance's ceiling, which refuses the writes themselves. A
    deleted account keeps the floors and the pauses it had set, when its role had put them in force:
    a deletion starts no follow. Any other account or role that no longer exists holds nothing.

    Args:
        app_store: The environment's ``app.db``.

    Returns:
        The check, memoised for the call it is made for.
    """
    roles: dict[AccountId, tuple[bool, frozenset[Right]] | None] = {}
    removed: dict[AccountId, RemovedAccount | None] = {}

    def holds(account: AccountId, right: Right) -> bool:
        """Whether one account's role holds one right.

        Args:
            account: The account.
            right: The right.

        Returns:
            True when its role is Admin or carries the right.
        """
        if account not in roles:
            found = app_store.accounts.account(account)
            role = app_store.roles.role(found.role_id) if found is not None else None
            roles[account] = None if role is None else (role.is_admin, role.rights)
            if found is None:
                removed[account] = app_store.accounts.removed_account(account)
        gone = removed.get(account)
        if gone is not None:
            return gone.holds(right)
        standing = roles[account]
        return standing is not None and (standing[0] or right in standing[1])

    return holds


class NeverTakenReader(Protocol):
    """Which torrents will never be filed (``app.tunnels.facts.NeverTaken``)."""

    def __call__(self, hashes: Collection[str], grabbed_at: Mapping[str, int] | None = None) -> TorrentsReading:
        """Read them.

        Args:
            hashes: The torrents' hashes.
            grabbed_at: When the ask took each, by lowercase hash; one filed since is not refused.

        Returns:
            The client's one reading.
        """
        ...


def _under_a_prime(status: str, on_its_way: int) -> str:
    """Say a follow while the pass asked for it waits or runs.

    A pass takes its seasons one after the other, and lasts until the last is searched: « verifying » over a show
    whose first seasons were downloading said that nothing had been found yet (preprod, 2026-12-30).

    Args:
        status: Its derived status.
        on_its_way: How many of its episodes are on their way.

    Returns:
        ``acquiring`` once something comes, the pause of a paused follow, else ``verifying``.
    """
    if status == PAUSED_STATUS:
        return status
    return _ACQUIRING_STATUS if on_its_way > 0 or status == _ACQUIRING_STATUS else VERIFYING


def reproject_follows(
    app_store: AppStore, store: AcquireStore, ids: Iterable[FollowId] | None = None
) -> tuple[int, list[FollowId]]:
    """Re-save follows with what their requesters put in force now, inside the caller's transaction.

    The rights live in ``app.db`` and what the engine reads of them in ``acquire.db``: a role changed while the
    projection failed left the engine on the old pause. The rights' event does it at once, each detection again.

    Args:
        app_store: The environment's ``app.db``: the roles in force.
        store: The open store, its transaction open.
        ids: The follows; ``None`` for every one.

    Returns:
        How many were saved, and those the save turned on (taking work again).
    """
    repository = FollowRepository(store)
    holds = account_rights(app_store)
    count = 0
    started: list[FollowId] = []
    if ids is None:
        ids = [FollowId(row.id) for row in store.follow.list_all() if row.id is not None]
    for follow_id in ids:
        follow = repository.get_by_id(follow_id)
        if follow is None or follow.legacy is not None:
            continue  # gone, or no requester: nothing but its own v0 settings is in force
        turned_on = repository.save(follow, follow.in_force(holds))
        settle_quality(store, follow, holds)
        if turned_on:
            started.append(follow_id)
        count += 1
    return count, started


def reproject_before_detection(config: Config, store: AcquireStore) -> None:
    """Put back in the engine's rows what the follows' requesters may do now, before a detection reads them.

    A failure is logged, and the detection goes on with what the rows say.

    Args:
        config: The typed configuration; it names ``app.db``.
        store: The acquire store of the pass.
    """
    from personalscraper.app.store.store import build_app_store  # noqa: PLC0415 — loaded by a pass alone

    try:
        with closing(build_app_store(config)) as app_store, store.transaction():
            count, started = reproject_follows(app_store, store)
    except Exception:
        log.warning("app.follows.reproject_failed", cause="detection", exc_info=True)
        return
    log.info("app.follows.reprojected", count=count, started=len(started), cause="detection")


class FollowService:
    """The follows' use cases, for a signed-in actor."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        open_ownership: Callable[[], OwnershipReader],
        app_store: AppStore,
        runs: RunService,
        owner: Callable[[], AccountId],
        system: Callable[[], Actor],
        bus: EventBus,
        clock: Callable[[], float] = time.time,
        today: Callable[[], date] = date.today,
        clients: Callable[[], AbstractContextManager[tuple[object, object]]] | None = None,
        cadence: Cadence | None = None,
        search_fire: Callable[[float], int | None] | None = None,
        held_films: HeldFilms | None = None,
        never_taken: NeverTakenReader | None = None,
        titles: OneTitle | None = None,
        journeys: FilmJourneys | None = None,
        on_its_way: Callable[[Actor], Coming] = lambda _reader: NOTHING_COMING,
        read_show: Callable[[MediaRef, str, date], SeriesCatalog | None] | None = None,
        poster_of: PosterChoice | None = None,
        shows: HeldShows | None = None,
        general: Callable[[], AcquireConfig] = AcquireConfig,
    ) -> None:
        """Build the service; nothing is opened until a call.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
            open_ownership: Opens the library's ownership reader for one read (closed after it).
            app_store: The environment's ``app.db``: the roles in force, the requesters' names.
            runs: The supervisor's queue, which a follow starting to take work is primed through.
            owner: The account a follow with no requester is the ask of (ruling 9).
            system: The system actor, who asks the prime of a follow a re-projection turns on.
            bus: The process's bus, where a follow made or left is published, after the write commits.
            clock: The epoch clock.
            today: Today's date.
            clients: Opens the ``(tmdb, tvdb)`` clients a follow's missing poster is resolved through;
                ``None`` resolves none.
            cadence: The global cadence policy the search pass gates rows by; without it no follow says when
                its next search is due.
            search_fire: The first search pass at or after a row's due time (``ScheduledPasses.first_from``),
                ``None`` where none is scheduled; without it a follow says its row's own due time.
            held_films: What the library holds of a film, which a replacement replaces; without it
                ``askReplacement`` answers ``library.unavailable``.
            never_taken: Of the torrents' hashes asked, those whose download is complete and that the arrival
                watch will never take, and those the client no longer holds; one read of the client.
                Without it a removal closes no grabbed ask.
            titles: The titles the library says (row 811): a follow whose medium the library holds reads the
                library's title. Without it every follow reads its own.
            journeys: What the journeys say of a film; without it no film reads filed since it was asked.
            on_its_way: Reads what is on its way to the library, as an account reads it; nothing is without it.
            read_show: Reads a show at its provider now, for the ask of one that is over and held whole; without it
                no ask is refused for that.
            shows: What the library holds of a show, whose ids a new or returning follow is written under; without
                it, the ids its key names.
            poster_of: Chooses a follow's poster as the scrape files it; ``None`` takes its provider's first.
            general: Reads the acquisition's configuration as the files hold it now, for the general quality profile.
        """
        self._read_show = read_show
        self._shows = shows
        self._titles = titles
        self._journeys = journeys
        self._general = general
        self._on_its_way = on_its_way
        self._never_taken = never_taken
        self._cadence = cadence
        self._search_fire = search_fire
        self._held = held_films
        self._open_store = open_store
        self._open_ownership = open_ownership
        self._app_store = app_store
        self._runs = runs
        self._owner = owner
        self._system = system
        self._bus = bus
        self._clock = clock
        self._today = today
        self._clients = clients
        self._posters = (
            None
            if clients is None
            else FollowPosterAsks(
                clients=clients, open_store=open_store, app_store=app_store, bus=bus, clock=clock, poster_of=poster_of
            )
        )

    def close(self) -> None:
        """Ask no poster any more; idempotent."""
        if self._posters is not None:
            self._posters.close()

    # ── reads ────────────────────────────────────────────────────────────

    @requires("readFollows")
    def read_follows(self, actor: Actor, request_of: AcquisitionKey | None = None) -> list[FollowView]:
        """The standing follows the actor may read, oldest first, or the one-off request of one medium.

        A one-off request and a removed follow are not follows: neither is listed. A request is read by its key
        alone (*request_of*), for its quality page, which a follow and a request share.

        Args:
            actor: Who reads; every follow with ``acquisition.see.others``, else those it asked for.
            request_of: The show whose standing one-off request is read in place of the follows.

        Returns:
            The follows, or the request, each as the actor reads it; empty when nothing the actor reads answers.
        """
        owner = self._owner()
        holds = account_rights(self._app_store)
        book = self._book()
        coming = self._on_its_way(actor)
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            repository = FollowRepository(store)
            views: list[FollowView] = []
            scope = Scope.FOLLOW if request_of is None else Scope.REQUEST
            # A SEASON IS ASKED OF A SHOW: the key's film of the same number is no request. Two rows under one key
            # are a damaged store: nothing is picked for the reader, and every write refuses it (`follow.ambiguous`).
            named = None if request_of is None else store.follow.find_all_by_ref(request_of.ref(), kind="show")
            with store.wanted.reading_once():
                searches = self._searches_asked(store)
                for row in store.follow.list_all():
                    if row.id is None or row.scope != scope.value or row.removed_at is not None:
                        continue
                    if named is not None and [one.id for one in named] != [row.id]:
                        continue
                    follow = repository.get_by_id(FollowId(row.id))
                    whole = repository.row(FollowId(row.id))  # every column: the listing's read omits the year
                    if follow is None or whole is None or not follow.readable_by(actor, owner):
                        continue
                    views.append(
                        self._view(store, ownership, follow, whole, actor, owner, holds, searches, book, coming=coming)
                    )
        return views

    # ── writes ───────────────────────────────────────────────────────────

    @requires("createFollow")
    def create(
        self,
        actor: Actor,
        key: AcquisitionKey,
        *,
        title: str,
        kind: FollowKind,
        year: int | None,
        profile: ChosenProfile | None = None,
    ) -> FollowView:
        """Follow a medium: a new follow, or the actor joining the one that exists (DOIT-4, never a 409).

        A removed follow comes back on its own row, the actor its requester; a one-off request
        becomes a follow (« Suivre » on its card, § 2.7). A follow that starts taking work is primed.

        Args:
            actor: Who follows; needs ``acquisition.request``.
            key: The medium's key.
            title: Its title, for a new row.
            kind: ``"show"`` or ``"movie"``.
            year: Its year, for a new row; read from the provider when the client sends none.
            profile: What the actor chose of its quality profile, written with the follow so that its first
                search reads it; ``None`` leaves the profile as it stands. AN ACTOR WHO JOINS a follow others
                asked for sets its own floor alone: the exception and the override in force are the
                acquisition's, and the answer says them.

        Returns:
            The follow as the actor reads it.

        Raises:
            AppForbidden: A *profile* given by an actor who may not set one (``acquisition.quality.own``).
            AppConflict: ``follow.ambiguous`` when two rows hold the key; ``follow.complete`` for a show its
                provider announces ended and the library holds whole: its follow would leave by itself at once;
                ``acquisition.held`` for a film the library holds, which is only asked again in a better quality
                (:meth:`ask_replacement`).
        """
        if profile is not None:
            authorise(actor, OPERATION_RIGHTS["setAcquisitionProfile"])
        now = int(self._clock())
        owner = self._owner()
        # A person waits for the providers this long, all of them together; what did not come is read later.
        until = time.monotonic() + PERSON_WAIT_S
        self._refuse_whole(key, kind, title, until)
        self._refuse_held(actor, key, kind, title)
        if year is None:
            year = answer_by(until, lambda: self._year_of(key, kind, title))
        # A FILM'S RELEASE IS READ AT THE FOLLOW (row 813), before the writer lock is taken: the card says
        # « sortie prévue le … » from its first read, and the amorce's search leaves the film alone.
        release = answer_by(until, lambda: self._film_release(key)) if kind == "movie" else None
        ref = self._identity(key, kind)
        coming = self._on_its_way(actor)
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            found = self._standing_row(store, repository, key, ref, kind)
            held = found is not None and self._asks(found, actor.account_id, owner)
            # A request's row already takes work, but only its own season was ever looked at: becoming a
            # follow starts the show's first look, as a new follow does.
            only_asked = found is not None and found.removed_at is None and found.scope is Scope.REQUEST
            joins = self._joins(found, actor, owner)
            if found is None:
                row_id = store.follow.add(
                    FollowedSeries(media_ref=ref, title=title, added_at=now, active=False, kind=kind, year=year)
                )
                follow = Follow.first_ask(
                    FollowId(row_id), AcquisitionKey.of(ref, kind), Scope.FOLLOW, actor.account_id, now
                )
            else:
                follow = found.followed_by(actor.account_id, now, owner=owner)
                self._forget_exception(store, found)
            follow, strayed = self._asked_anew(store, follow, found, now)
            if release is not None:
                store.follow.set_release(
                    int(follow.id), release_date=release.release_date, unreleased=release.unreleased, read_at=now
                )
            before = repository.row(follow.id)
            if profile is not None:
                follow = follow.with_setting(actor.account_id, owner=owner, floor=profile.floor)
            started = self._save(repository, follow)
            if profile is not None and not joins:
                self._write_shared(store, follow.id, profile)
            again = [] if profile is None else self._due_again(store, before, follow, actor, owner)
            row = repository.row(follow.id)
            started = started or ((only_asked or strayed) and row is not None and row.active)
            # THE FILM'S ASK IS IN THE QUEUE FROM THE TAP: its search waits its turn behind the other passes, and
            # « En cours », which reads the asks, showed nothing of the film until the detection opened it.
            opened = started and self._open_film_ask(store, row, coming, now)
            log.info("app.follows.requester_added", followed_id=follow.id, account_id=actor.account_id)
        self._say_asked(row, held=held, opened=opened)
        return self._after_write(actor, key, follow.id, started, again, until)

    def _say_asked(self, row: FollowedSeries | None, *, held: bool, opened: bool) -> None:
        """Say a follow asked, and the film's ask it opened, once committed.

        Args:
            row: The follow's row.
            held: Whether the actor asked for it already: nothing new is followed.
            opened: Whether a film's ask was written.
        """
        if row is None:
            return
        if not held:
            self._bus.emit(SeriesFollowed(media_ref=row.media_ref, title=row.shown_title))
        if opened:
            self._bus.emit(
                WantedEnqueued(media_ref=row.media_ref, kind="movie", season=None, episode=None, trigger="automatic")
            )

    def _open_film_ask(self, store: AcquireStore, row: FollowedSeries | None, coming: Coming, now: int) -> bool:
        """Open a film follow's ask, as the detection of its first search would.

        Inside the caller's transaction. Nothing is written for a film the library holds or one already on its way,
        nor when the library cannot say: the detection decides those, as before.

        Args:
            store: The open acquire store.
            row: The follow's row; nothing is written for a show's.
            coming: What is on its way to the library.
            now: The instant of the ask.

        Returns:
            Whether a new row was written.
        """
        if row is None or row.kind != "movie":
            return False
        assert row.id is not None
        want = WantedItem(
            media_ref=row.media_ref,
            kind="movie",
            status="pending",
            enqueued_at=now,
            followed_id=row.id,
            trigger="automatic",
        )
        open_ask, dropped = (
            store.wanted.find(followed_id=row.id, kind="movie", season=None, episode=None, statuses=statuses)
            for statuses in (tuple(sorted(OPEN_WANTED_STATUSES)), ("abandoned",))
        )
        if open_ask is not None:
            return False
        try:
            with closing(self._open_ownership()) as ownership:
                if owned_for(store, ownership, want) or ArrivingRead(store, coming, ownership).holds_back(want):
                    return False
        except Exception:  # a library that cannot answer is no « not owned »
            log.warning("app.follows.film_ask_left_to_detection", followed_id=row.id, exc_info=True)
            return False
        if dropped is not None and dropped.id is not None:
            store.wanted.resurrect(dropped.id, now)
            return False
        store.wanted.add(want)
        return True

    def _asked_anew(self, store: AcquireStore, follow: Follow, found: Follow | None, now: int) -> tuple[Follow, bool]:
        """Date from now the ask of a film whose request brought another one in its place.

        Args:
            store: The open acquire store.
            follow: The follow as the ask leaves it.
            found: The follow that stood before it, if any; a removed one is dated by its return already.
            now: Epoch seconds.

        Returns:
            The follow, and whether it was: it is then searched at once.
        """
        row = None if found is None or found.removed_at is not None else store.follow.get(int(follow.id))
        if row is None or self._answered_by(store, row) is None:
            return follow, False
        return follow.asked_again(now), True

    @staticmethod
    def _standing_row(
        store: AcquireStore,
        repository: FollowRepository,
        key: AcquisitionKey,
        ref: MediaRef,
        kind: FollowKind,
    ) -> Follow | None:
        """The row of a medium about to be followed; a removed one learns the ids it comes back under.

        Args:
            store: The open acquire store.
            repository: The follows over it.
            key: The key asked.
            ref: The medium's ids (:meth:`_identity`).
            kind: Its kind.

        Returns:
            The follow, or ``None`` when no row holds it.

        Raises:
            FollowAmbiguous: Two or more rows hold it.
        """
        found = repository.get(key, kind)
        if found is None and ref != key.ref():
            # The library may know the show by an id the key does not name, which a row holds.
            found = repository.get(AcquisitionKey.of(ref, kind), kind)
        if found is not None and found.removed_at is not None:
            store.follow.learn_ids(int(found.id), ref)
        return found

    def _identity(self, key: AcquisitionKey, kind: FollowKind) -> MediaRef:
        """The ids a follow is written under: the key's, and those the library holds the show by.

        Args:
            key: The medium's key.
            kind: Its kind.

        Returns:
            :func:`~personalscraper.acquire.catalogue.joined_identity` over the library's show; the key's ref
            when the library cannot say.
        """
        ref = key.ref()
        if kind != "show" or self._shows is None:
            return ref
        try:
            held = self._shows.held_show(ref)
        except AppUnavailable:
            log.warning("app.follows.library_identity_unread", media_ref=str(ref), exc_info=True)
            return ref
        return ref if held is None else joined_identity(ref, [(held.canonical_provider, held.ref)])

    def _refuse_whole(self, key: AcquisitionKey, kind: FollowKind, title: str, until: float) -> None:
        """Refuse the follow of a show that would leave by itself at once, instead of making it vanish.

        Args:
            key: The medium's key.
            kind: Its kind.
            title: Its title.
            until: How long the person waits, on the monotonic clock.

        Raises:
            AppConflict: ``follow.complete`` (:meth:`_already_whole`).
        """
        if kind == "show" and self._already_whole(key, title, until):
            raise refuse_complete(key)

    def _refuse_held(self, actor: Actor, key: AcquisitionKey, kind: FollowKind, title: str) -> None:
        """Refuse the follow of a film the library holds: it would be downloaded a second time, or end at once.

        An account that already asks for it (filed a moment ago, awaited in Plex) reads its follow back, as any
        follow asked twice. A library that cannot be read refuses nothing: the detection ends the follow of a film
        it holds.

        Args:
            actor: Who follows.
            key: The film's key.
            kind: The medium's kind; a show is followed for what it lacks.
            title: Its title.

        Raises:
            AppConflict: ``acquisition.held``.
        """
        if kind != "movie" or self._held is None:
            return
        try:
            if self._held.held(key.ref()) is None:
                return
        except AppUnavailable:
            return
        with closing(self._open_store()) as store:
            try:
                found = FollowRepository(store).get(key, kind)
            except FollowAmbiguous:
                return  # refused as such by the write
        if found is None or found.removed_at is not None or not self._requests(found, actor, self._owner()):
            raise refuse_held(key, title)

    def _already_whole(self, key: AcquisitionKey, title: str, until: float) -> bool:
        """Whether a show nobody follows yet is over and held whole: there is nothing to follow.

        The provider is asked NOW, never the catalogue kept for the library, which reads an ended show once and
        would refuse for ever one that comes back. It is asked only of a show the library holds episodes of.

        Args:
            key: The show's key.
            title: Its title, for the log.
            until: How long the person waits, on the monotonic clock.

        Returns:
            ``False`` too when the provider does not answer in time: the show is followed, and leaves by itself.
        """
        read = self._read_show
        if read is None:
            return False
        ref, today = key.ref(), self._today()
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            try:
                found = FollowRepository(store).get(key, "show")
            except FollowAmbiguous:
                return False  # refused as such by the write
            if found is not None and found.removed_at is None and found.scope is Scope.FOLLOW:
                return False
            held = ownership.owned_pairs(ref)
        if not held:
            return False

        def aired() -> frozenset[tuple[int, int]] | None:
            """The episodes of the show, when its provider says it is over."""
            try:
                catalog = read(ref, title, today)
            except Exception:  # the follow is made whatever the provider answers
                log.warning("app.follows.show_unread", media_ref=str(ref), exc_info=True)
                return None
            if catalog is None or not catalog.complete:
                return None
            listed = ((one.season, one.episode, one.air_date) for one in catalog.episodes)
            return aired_when_over(catalog.series_status, listed, catalog.undated_seasons, today)

        episodes = answer_by(until, aired)
        return episodes is not None and episodes <= held

    @requires("askReplacement")
    def ask_replacement(
        self,
        actor: Actor,
        key: AcquisitionKey,
        *,
        title: str,
        year: int | None,
        asked: QualityFloor | None = None,
    ) -> FollowView:
        """Replace a film the library holds: its follow asks it again, the copy held excluded (row 1012).

        ONE acquire transaction writes the whole ask: the follow created, joined or revived (``createFollow``'s
        own rule), its replacement flag raised, its movie want open (the open one kept unless its own release
        is the copy in place, an abandoned one reopened, else a new manual one), the held copy's hashes in its
        ``tried_hashes``, so the search never picks the copy in place, and the held copy's facts (resolution,
        source, size, as the library knows them) in its criteria, so the engine takes no release the ranking
        does not score strictly above it. A copy whose resolution the library never read sets no floor: the
        confirmation said so. ONE REPLACEMENT AT A TIME, WHOEVER ASKS IT: asked while one stands, the actor joins
        it as if it had opened it (``join_replacement``), the quality searched rising to its own when that is
        higher; one that asks it already, and asks nothing higher, is refused. The quality asked is kept as the
        actor's own floor. The flag lives until the replacement ends (the filing, the want abandoned, its torrent
        removed, its staged medium abandoned), never at the enqueue. The prime runs after the commit.

        TWO RIGHTS OPEN IT (the operator, 2026-12-31). ``library.delete`` replaces the copy by whatever the ranking
        puts above it, known or not. ``acquisition.quality.own`` asks the film again in a quality STRICTLY ABOVE the
        copy's, and only so: never the same nor a lower one, and never of a copy whose quality nothing says.

        Args:
            actor: Who asks; needs ``library.delete``, or ``acquisition.quality.own`` and the follow's own right.
            key: The film's key.
            title: Its title, for a new follow.
            year: Its year, for a new follow; read from the provider when the client sends none.
            asked: The quality asked, strictly above the copy's; ``None`` for whatever the ranking puts above it.

        Returns:
            The follow as the actor reads it, ``replacing`` true.

        Raises:
            AppForbidden: ``right.missing`` when an actor that may not delete from the library asks no quality.
            AppConflict: ``replacement.not_held`` when the library holds no live film under the key;
                ``replacement.not_better`` for a quality that is not above the copy's;
                ``replacement.quality_unknown`` for one asked over a copy whose quality nothing says;
                ``replacement.already_asked`` when the actor asks its running replacement already, and nothing
                higher;
                ``follow.ambiguous`` when two rows hold it.
            AppUnavailable: ``replacement.ownership_unknown`` when ``library.db`` cannot say whether the film
                is held.
        """
        if self._held is None:
            raise refuse_ownership_unknown(key)
        try:
            held = self._held.held(key.ref())
        except AppUnavailable as exc:
            # Unknown is no « held »: a copy nobody could read is not asked to be replaced.
            raise refuse_ownership_unknown(key) from exc
        if held is None:
            raise refuse_not_held(key)
        self._refuse_not_better(actor, key, held, asked)
        now = int(self._clock())
        owner = self._owner()
        until = time.monotonic() + PERSON_WAIT_S
        if year is None:
            year = answer_by(until, lambda: self._year_of(key, "movie", title))
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            found = repository.get(key, "movie")
            holds_right = account_rights(self._app_store)
            running = self._joinable(repository, found, actor, holds_right, held, asked)
            already_asked = found is not None and self._asks(found, actor.account_id, owner)
            if found is None:
                row_id = store.follow.add(
                    FollowedSeries(
                        media_ref=key.ref(), title=title, added_at=now, active=False, kind="movie", year=year
                    )
                )
                follow = Follow.first_ask(FollowId(row_id), key, Scope.FOLLOW, actor.account_id, now)
            else:
                follow = found.followed_by(actor.account_id, now, owner=owner)
                self._forget_exception(store, found)
            if asked is not None:
                # Kept as its own quality, whoever else asks one: what is searched once another leaves is read of it.
                kept = follow.ask_of(actor.account_id, owner=owner)
                before = kept.floor if kept is not None and kept.floor is not None else asked
                follow = follow.with_setting(actor.account_id, owner=owner, floor=max(asked, before))
            started = self._save(repository, follow)
            in_force = follow.in_force(holds_right).floor
            if asked is not None and in_force is not None:
                asked = max(asked, in_force)  # one search, at the highest quality its requesters ask
            want, tried = (join_replacement(store, int(follow.id), asked) if running else None), 0
            if want is None:
                want, tried = write_replacement(store, key, int(follow.id), held, now, asked=asked)
            row = repository.row(follow.id)
        log.info(
            "app.follows.replacement_asked",
            followed_id=follow.id,
            account_id=actor.account_id,
            wanted_id=want,
            tried=tried,
            asked=None if asked is None else int(asked),
            disk_readable=held.disk_readable,
        )
        if row is not None:
            # A new requester is a follow taken (createFollow's own event); an actor already asking changed its
            # acquisition only (the flag, the want).
            self._bus.emit(
                AcquisitionChanged(media_ref=row.media_ref)
                if already_asked
                else SeriesFollowed(media_ref=row.media_ref, title=row.shown_title)
            )
        return self._after_write(actor, key, follow.id, started or (row is not None and row.active), until=until)

    def _joinable(
        self,
        repository: FollowRepository,
        found: Follow | None,
        actor: Actor,
        holds_right: RightCheck,
        held: HeldFilm,
        asked: QualityFloor | None,
    ) -> bool:
        """Whether a replacement of the film runs, which the actor joins or asks higher of.

        Args:
            repository: The follows, their transaction open.
            found: The film's follow, if there is one.
            actor: Who asks.
            holds_right: Whether an account's role holds a right.
            held: The copy in place.
            asked: The quality asked, if any.

        Returns:
            False when none runs: the ask opens it.

        Raises:
            AppConflict: ``replacement.already_asked`` when the actor asks it already, and nothing higher.
        """
        standing = None if found is None else repository.row(found.id)
        if found is None or standing is None or standing.removed_at is not None or not standing.replace_owned:
            return False
        own = found.ask_of(actor.account_id, owner=self._owner())
        higher = asked is not None and (own is None or own.floor is None or asked > own.floor)
        if not higher and already_asks(own, holds_right, lines_held(held)):
            raise refuse_already_asked(found.key)
        return True

    @staticmethod
    def _refuse_not_better(actor: Actor, key: AcquisitionKey, held: HeldFilm, asked: QualityFloor | None) -> None:
        """Refuse a replacement whose quality is not above the copy's, or that the actor may not ask without one.

        Args:
            actor: Who asks.
            key: The film's key.
            held: The copy in place.
            asked: The quality asked, if any.

        Raises:
            AppForbidden: ``right.missing`` when no quality is asked by an actor that may not delete from the library,
                or one is by an actor that may not ask for a medium; ``instance.forbidden_write`` where the instance
                forbids the deletion.
            AppConflict: ``replacement.quality_unknown`` or ``replacement.not_better``.
        """
        if asked is None or Right.LIBRARY_DELETE in actor.ceiling.forbidden:
            # Any copy of one's choice; or an instance where nobody replaces what the library holds.
            authorise(actor, holds(Right.LIBRARY_DELETE))
        if asked is None:
            return
        if not actor.holds(Right.LIBRARY_DELETE):
            authorise(actor, OPERATION_RIGHTS["createFollow"])
        copy = lines_held(held)
        if copy is None:
            raise refuse_quality_unknown(key)
        if asked <= copy:
            raise refuse_not_better(key, held.quality or "")

    def ask_higher_after(self) -> int:
        """Ask again, once, the films filed below a floor that came in force while they were downloading.

        The download under way when a higher quality was asked went on to its end and was filed
        (:meth:`~personalscraper.app.acquisition.follow_repository.FollowRepository.save` marks its want). Once its
        follow has ended, the film is asked again for the accounts whose floor is above the copy filed, by the
        replacement's own path; the others' asks are answered. Nobody left who asks more, or a copy good enough,
        asks nothing. The mark goes with the look that settles it: a film is never asked twice for one wish. A
        library that does not answer, or does not know the copy's quality yet, is asked again at the next look.

        It never raises: the supervisor's next cycle looks again.

        Returns:
            How many films were asked again.
        """
        if self._held is None or not self._system().holds(Right.LIBRARY_DELETE):
            return 0
        asked: list[FollowId] = []
        try:
            with closing(self._open_store()) as store:
                waiting = store.wanted.list_higher_after()
            for item in waiting:
                follow_id = self._asked_higher(item, self._held)
                if follow_id is not None:
                    asked.append(follow_id)
        except Exception:  # a housekeeping look never stops the supervisor's loop
            log.exception("app.follows.higher_after_failed")
        self._prime_started(asked)
        return len(asked)

    def _asked_higher(self, item: WantedItem, films: HeldFilms) -> FollowId | None:
        """Settle one film filed below a floor that came in force while it was downloading.

        Args:
            item: Its closed want, marked.
            films: What the library holds.

        Returns:
            Its follow when the film was asked again.
        """
        try:
            held = films.held(item.media_ref)
        except AppUnavailable:
            return None
        lines = None if held is None else lines_held(held)
        if item.id is None or (held is not None and lines is None):
            return None
        now = int(self._clock())
        with closing(self._open_store()) as store, store.transaction():
            repository = FollowRepository(store)
            follow = repository.get_by_id(FollowId(item.followed_id))
            if follow is not None and follow.removed_at is None:
                return None  # filed, and awaited in Plex: its follow has not ended yet
            store.wanted.set_criteria(
                item.id,
                source_criteria_to_json(replace(source_criteria_from_json(item.criteria_json), higher_after=False)),
            )
            if follow is None or held is None or lines is None:
                return None
            askers = above_the_copy(follow, account_rights(self._app_store), lines)
            if not askers:
                return None
            again = replace(follow, requesters=askers, removed_at=None, scope=Scope.FOLLOW).asked_again(now)
            self._save(repository, again)
            floor = max(one.floor for one in askers if one.floor is not None)
            write_replacement(store, follow.key, int(follow.id), held, now, asked=floor)
        log.info("app.follows.asked_higher", followed_id=follow.id, held=int(lines), asked=int(floor))
        self._bus.emit(AcquisitionChanged(media_ref=item.media_ref))
        return follow.id

    @requires("updateFollow")
    def set_status(self, actor: Actor, key: AcquisitionKey, status: str) -> FollowView:
        """The generic pause: ``disabled`` pauses, any other status resumes.

        On a follow only the actor asked for, it is the actor's own pause. On a follow others asked
        for too it is refused, unless the actor pilots every acquisition, whose pause is the whole
        follow's: every requester's pause is set (the validated maquette, DESIGN § 2.3). An actor
        that did not ask for the follow is refused as on any own-scoped act, before its sharing is
        looked at (§ 2.13).

        Args:
            actor: Who pauses; needs ``acquisition.follow``.
            key: The medium's key.
            status: The status asked.

        Returns:
            The follow as the actor reads it.

        Raises:
            AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds the key.
            AppForbidden: ``acquisition.follow_shared`` on a shared follow, ``acquisition.not_requester``
                on a follow the actor did not ask for.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        paused = status == PAUSED_STATUS
        owner = self._owner()
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            follow = self._standing(repository, key)
            if actor.holds(Right.ACQUISITION_PILOT_ANY):
                changed = follow.paused_for_all(paused, owner=owner)
            elif not self._requests(follow, actor, owner):
                raise refuse_not_own(key, follow, actor, owner)
            elif follow.shared_beyond(actor.account_id, owner=owner):
                raise refuse_shared(key)
            else:
                changed = follow.with_setting(actor.account_id, owner=owner, paused=paused)
            started = self._save(repository, changed)
            moved = self._moved(repository, follow, changed, owner)
        self._announce_changed(moved)
        return self._after_write(actor, key, follow.id, started)

    @requires("setEpisodeAside")
    def set_episode_aside(self, actor: Actor, key: AcquisitionKey, season: int, episode: int | None) -> FollowView:
        """Stop waiting for one episode (or one whole season) of a followed show: « Ne plus attendre cet épisode ».

        The episode's request ends and STAYS ended: a mark is written (``episode_set_aside``) that the detection
        reads, so the row is not reopened at the next pass as an abandoned row of a standing follow otherwise is
        (the 12-12 ruling), no season holding it is asked whole, and neither pass claims a row of it. Its rows
        that hold no torrent are closed ``abandoned``; so is a row whose complete download the arrival watch
        will never take (kept for seeding only, not this instance's, taken once already, superseded). A row
        whose download is still in flight is left: it lands and is filed. NOTHING IS ASKED OF THE TORRENT
        CLIENT: the torrent stays where it is and goes on seeding. The follow itself goes on for every other
        episode: a season row open at that moment falls back to its other episodes at the next pass
        (``PassGatesMixin._apply_cutoff_gate``). :meth:`resume_season` lifts the mark.

        Args:
            actor: Who asks; a requester of the follow, or ``acquisition.pilot.any``.
            key: The show's key.
            season: The season's number.
            episode: The episode's number; ``None`` sets the whole season aside.

        Returns:
            The follow as the actor reads it.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``kind`` for a film (its request ends by « Abandonner la
                demande »).
            AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds the key.
            AppForbidden: ``acquisition.not_requester`` when the actor did not ask for it.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        now = int(self._clock())
        # Read before the write transaction: ONE request to the client, never under the writer lock.
        stranded = self._torrents_of(key).never_taken
        with self._guarded(key) as store:
            follow, row = self._own_show(store, actor, key)
            written = store.set_aside.mark(int(follow.id), season, episode, at=now, account_id=str(actor.account_id))
            closed = store.wanted.abandon_set_aside(int(follow.id), season, episode, stranded)
        for item in closed:
            self._bus.emit(WantedAbandoned(media_ref=item.media_ref, reason="set_aside"))
        self._announce_changed(row.media_ref)
        log.info(
            "app.follows.episode_set_aside",
            followed_id=follow.id,
            account_id=actor.account_id,
            season=season,
            episode=episode,
            written=written,
            asks_closed=len(closed),
        )
        return self._read_one(actor, key, follow.id)

    @requires("resumeSeason")
    def resume_season(self, actor: Actor, key: AcquisitionKey, season: int) -> FollowView:
        """Wait again for what was set aside in one season of a followed show: « Reprendre ».

        Every mark of the season is deleted (its episodes' and the season's own). When one was, the follow is
        primed: its detection reopens what is still missing, and its passes take the rows again.

        Args:
            actor: Who asks; a requester of the follow, or ``acquisition.pilot.any``.
            key: The show's key.
            season: The season's number.

        Returns:
            The follow as the actor reads it.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``kind`` for a film.
            AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds the key.
            AppForbidden: ``acquisition.not_requester`` when the actor did not ask for it.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        with self._guarded(key) as store:
            follow, row = self._own_show(store, actor, key)
            lifted = store.set_aside.lift_season(int(follow.id), season)
        log.info(
            "app.follows.season_resumed",
            followed_id=follow.id,
            account_id=actor.account_id,
            season=season,
            lifted=lifted,
        )
        if lifted:
            self._announce_changed(row.media_ref)
            self._ask_prime(actor, follow.id)
        return self._read_one(actor, key, follow.id)

    def _own_show(self, store: AcquireStore, actor: Actor, key: AcquisitionKey) -> tuple[Follow, FollowedSeries]:
        """The standing show follow the key names, the actor's to pilot (inside the caller's transaction).

        Args:
            store: The open store.
            actor: Who acts.
            key: The medium's key.

        Returns:
            The follow and its row.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``kind`` when the follow is a film's.
            AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds the key.
            AppForbidden: ``acquisition.not_requester`` when the actor neither asked for it nor pilots every
                acquisition.
        """
        repository = FollowRepository(store)
        follow = self._standing(repository, key)
        row = repository.row(follow.id)
        if row is None:
            raise refuse_not_found(key)
        owner = self._owner()
        # Before its kind: « only a show » told an account that may not see a film's follow that one stands.
        if not actor.is_requester([one.account_id for one in follow.requesters_or_owner(owner)]):
            raise refuse_not_own(key, follow, actor, owner)
        if row.kind != "show":
            raise refuse_show_only()
        return follow, row

    @requires("deleteFollow")
    def remove(self, actor: Actor, key: AcquisitionKey, *, request_only: bool = False) -> None:
        """The actor leaves the follow; the last one leaving removes it, softly (§ 2.5).

        A removed follow keeps its row and its history. Its asks that hold no torrent are closed
        ``abandoned`` (row 921): kept open they were skipped by every pass and listed on no screen. A
        row holding a torrent, or one a pass is working on, goes on: its download is in flight and the
        queue still lists it. A grabbed ask whose download is COMPLETE and that the arrival watch will never
        take (its torrent kept for seeding only, not this instance's, taken once already, superseded) is
        closed too: no journey will ever carry it, and nothing else ended its request. Its torrent is left
        as it is in the client. ``restore`` brings the follow back, and the next detection asks again
        what is still missing. Leaving a one-off request publishes ``AcquisitionChanged``, and each ask
        closed publishes ``WantedAbandoned`` (reason ``follow_removed``).
        Removing a film follow under a replacement ends the replacement when its want holds no torrent (the
        flag lowered in the same transaction); a torrent in flight leaves both.

        A follow ALREADY removed whose grabbed ask is still open, its download never to be filed or its torrent gone
        from the client, is ended the same way by whoever held it: its card stood in « À traiter » with an act that
        found no follow.

        Args:
            actor: Who leaves; needs ``acquisition.follow``.
            key: The medium's key.
            request_only: The actor drops a one-off request (« Abandonner la demande »): a follow is never ended
                by it, whatever the card it was tapped on still said.

        Raises:
            AppNotFound: ``acquisition.not_found`` when no follow holds the key, or a removed one holds
                nothing left to end.
            AppForbidden: ``acquisition.not_requester`` when the actor did not ask for it.
            AppConflict: ``follow.ambiguous`` when two rows hold the key; ``acquisition.still_arriving`` when a
                removed follow's download is still awaited; ``acquisition.now_followed`` when a request is dropped where
                a follow stands.
            AppUnavailable: ``acquisition.client_silent`` when the client says nothing of that download.
        """
        now = int(self._clock())
        # Read before the write transaction: ONE request to the client for all the follow's torrents, and never
        # under the writer lock.
        read = self._torrents_of(key)
        if self._ended_after_removal(actor, key, read):
            return
        stranded = read.never_taken
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            follow = self._own_ask(repository, key, actor)
            if request_only and follow.scope is Scope.FOLLOW:
                raise refuse_now_followed(key)
            leaver = follow.ask_of(actor.account_id, owner=self._owner())
            left = follow.without_requester(actor.account_id, now, owner=self._owner())
            # The last leaver's ask stays on the removed row: its floor and its date are what « Annuler »
            # hands back. Deleted with the requester row, the restore rebuilt a blank ask.
            in_force = left.in_force(account_rights(self._app_store))
            repository.save(left, in_force, left_ask=leaver if left.removed_at is not None else None)
            settle_quality(store, left, account_rights(self._app_store))
            # In the removal's own transaction: a removed follow never stands with an ask no pass takes.
            closed = store.wanted.abandon_untaken(follow.id) if left.removed_at is not None else []
            if left.removed_at is not None and stranded:
                closed += store.wanted.abandon_grabbed(follow.id, stranded)
            row = repository.row(follow.id)
            if left.removed_at is not None and row is not None and row.kind == "movie" and row.replace_owned:
                self._end_abandoned_replacement(store, row)
        if row is not None:
            if follow.scope is Scope.FOLLOW:
                self._bus.emit(SeriesUnfollowed(media_ref=row.media_ref))
            else:  # a one-off request is no follow, but its card names who asks
                self._announce_changed(row.media_ref)
        # After the commit, like the events above: each closed row leaves the queue aloud, so a screen
        # holding the queue open hears it as it does of a row any other path gives up.
        self._say_abandoned(closed)
        log.info(
            "app.follows.requester_removed",
            followed_id=follow.id,
            account_id=actor.account_id,
            removed=left.removed_at is not None,
            asks_closed=len(closed),
        )

    @requires("keepFollow")
    def keep(self, actor: Actor, key: AcquisitionKey) -> None:
        """Keep a show nothing has come of for two years: « Garder », for the actor alone.

        It is not proposed to that account again until an episode airs after the last one known
        (:mod:`~personalscraper.app.acquisition.long_waits`). A show with no known air date is proposed to nobody:
        nothing is written.

        Args:
            actor: Who keeps it; a requester of the follow.
            key: The show's key.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``kind`` for a film.
            AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds the key.
            AppForbidden: ``acquisition.not_requester`` when the actor did not ask for it.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            follow = self._own_ask(repository, key, actor)
            row = repository.row(follow.id)
            if row is None:
                raise refuse_not_found(key)
            if row.kind != "show":
                raise refuse_show_only()
            last = last_aired(store, int(follow.id), self._today())
            if last is not None:
                store.long_waits.keep(int(follow.id), str(actor.account_id), last, at=int(self._clock()))
        self._announce_changed(row.media_ref)
        log.info("app.follows.kept", followed_id=follow.id, account_id=actor.account_id, last_aired=str(last))

    def _ended_after_removal(self, actor: Actor, key: AcquisitionKey, read: TorrentsReading) -> bool:
        """End what a follow ALREADY removed still asks, for whoever held it.

        Args:
            actor: Who asks: the account that left last, or the owner, whose ask a follow with no requester is.
            key: The follow's key.
            read: What the client says of the torrents its grabbed asks hold.

        Returns:
            True when a removed follow held an ask, closed here; False when no removed follow holds the key.

        Raises:
            AppNotFound: ``acquisition.not_found`` when the actor held nothing of it, or nothing is left to end.
            AppConflict: ``follow.ambiguous`` when two rows hold the key; ``acquisition.still_arriving`` when
                its download is still awaited.
            AppUnavailable: ``acquisition.client_silent`` when the client did not answer.
        """
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            follow = repository.get(key)
            if follow is None or follow.removed_at is None:
                return False
            left = repository.left_ask(follow.id)
            holders = [one.account_id for one in follow.requesters_or_owner(self._owner())]
            if not actor.is_requester([*holders, *([] if left is None else [left.account_id])]):
                raise refuse_not_found(key)
            held = self._held_torrents(store, follow.id)
            if not held:
                raise refuse_not_found(key)
            if not read.answered:
                raise refuse_client_silent(key)
            closed = self._close_left(store, follow.id, read.never_taken | self._long_gone(store, read.gone))
            if not closed:
                raise refuse_still_arriving(key)
        self._say_abandoned(closed)
        log.info(
            "app.follows.left_asks_ended", followed_id=follow.id, account_id=actor.account_id, asks_closed=len(closed)
        )
        return True

    def _long_gone(self, store: AcquireStore, gone: Collection[str]) -> set[str]:
        """Of the torrents the client does not hold, those grabbed longer ago than a new one takes to be listed.

        Args:
            store: The open store.
            gone: The torrents the client does not hold and no journey files.

        Returns:
            Them, less those grabbed within the delay that confirms an absence.
        """
        since = int(self._clock()) - DEFAULT_CONFIRM_ABSENT_AFTER_S
        journeys = {one: store.provenance.by_hash(one) for one in gone}
        return {
            one for one, row in journeys.items() if row is None or row.grabbed_at is None or row.grabbed_at <= since
        }

    def end_left_asks(self) -> int:
        """Close what removed follows still ask: what waits on no torrent, and what will never be filed.

        A removed follow's asks holding no torrent are closed at its removal; one left waiting since before that
        rule, or put back in the queue after it (its torrent gone from the client), was skipped by every pass and
        shown on no screen, and a season asked again was said « already asked ». The episodes such a season had
        absorbed are closed with it.

        A follow removed while its download ran keeps its ask, so that a right download is still filed. One
        that ends kept for seeding only (another medium's release) had no journey to end it, and no follow to
        be ended from: its card stood for ever. The supervisor looks at each watch cycle. A download still on
        its way, one the client does not say, and one its own journey just filed are left. One whose torrent
        left the client ends once a second reading, the reconciliation's delay later, lacks it too (row 705).

        It never raises: the next cycle looks again. Nothing is asked of the client while no removed follow
        holds a torrent, and the torrents and their obligations are left as they are.

        Returns:
            How many asks were closed.
        """
        try:
            with closing(self._open_store()) as store:
                store.requesters.align_vias()
                closed = store.wanted.abandon_untaken_of_removed()
            if self._never_taken is not None:
                closed += self._closed_left_asks(self._never_taken)
        except Exception:  # a housekeeping look never stops the supervisor's loop; the next one repairs it
            log.exception("app.follows.left_asks_failed")
            return 0
        self._say_abandoned(closed)
        if closed:
            log.info("app.follows.left_asks_ended", account_id=None, asks_closed=len(closed))
        return len(closed)

    def _closed_left_asks(self, never_taken: NeverTakenReader) -> list[WantedItem]:
        """Read the removed follows' torrents, ask the client of them, and close the asks it strands.

        Args:
            never_taken: Which complete downloads the arrival watch will never take.

        Returns:
            The asks closed.
        """
        held: dict[int, set[str]] = {}
        grabbed_at: dict[str, int] = {}
        with closing(self._open_store()) as store:
            for item in [*store.wanted.list_grabbed(), *store.wanted.list_fallback_episodes()]:
                if item.followed_id is None or not item.grabbed_hash:
                    continue
                row = store.follow.get(item.followed_id)
                if row is None or row.removed_at is None:
                    continue
                held.setdefault(item.followed_id, set()).add(item.grabbed_hash)
                journey = store.provenance.by_hash(item.grabbed_hash)
                if journey is not None and journey.grabbed_at is not None:
                    grabbed_at[item.grabbed_hash.lower()] = journey.grabbed_at
        if not held:
            return []
        # Outside any transaction: the client can wait out a timeout.
        read = never_taken(set().union(*held.values()), grabbed_at)
        if not read.answered:
            return []
        now = self._clock()
        closed: list[WantedItem] = []
        with closing(self._open_store()) as store:
            # The reconciliation's own marks: one absence is counted once, whoever read it first.
            marks = store.watch.get_marks(ABSENT_SINCE)
            confirmed = {one for one in read.gone if now - marks.get(one, now) >= DEFAULT_CONFIRM_ABSENT_AFTER_S}
            first_read = {one: now for one in read.gone if one not in marks}
            present = {one.lower() for hashes in held.values() for one in hashes} - read.absent
            settled = (present | confirmed) & marks.keys()
            stranded = read.never_taken | confirmed
            if not (stranded or first_read or settled):
                return []
            closed = self._closed_and_marked(store, held, stranded, first_read, settled)
        return closed

    def _closed_and_marked(
        self,
        store: AcquireStore,
        held: Collection[int],
        stranded: Collection[str],
        first_read: dict[str, float],
        settled: set[str],
    ) -> list[WantedItem]:
        """Close the stranded asks of removed follows and write the absences read, in one transaction.

        Args:
            store: The open store.
            held: The removed follows' rows.
            stranded: The torrents that will never be filed.
            first_read: The absences to count from now.
            settled: The absences no longer counted: the torrent is back, or its ask ends here.

        Returns:
            The asks closed.
        """
        closed: list[WantedItem] = []
        with store.transaction():
            store.watch.set_marks(ABSENT_SINCE, first_read, delete=settled)
            for followed_id in held:
                row = store.follow.get(followed_id)
                if row is not None and row.removed_at is not None:  # not restored since
                    closed += self._close_left(store, followed_id, stranded)
        return closed

    def _close_left(self, store: AcquireStore, followed_id: int, stranded: Collection[str]) -> list[WantedItem]:
        """Close the asks of a removed follow that hold a stranded torrent, and the replacement they carried.

        Args:
            store: The open store, its transaction open.
            followed_id: The follow's row.
            stranded: The torrents that will never be filed.

        Returns:
            The asks closed.
        """
        closed = store.wanted.abandon_grabbed(followed_id, stranded)
        row = store.follow.get(followed_id)
        if closed and row is not None and row.kind == "movie" and row.replace_owned:
            self._end_abandoned_replacement(store, row)
        return closed

    def _say_abandoned(self, closed: Iterable[WantedItem]) -> None:
        """Publish each ask closed with its follow, after the commit.

        Args:
            closed: The asks closed.
        """
        for item in closed:
            self._bus.emit(WantedAbandoned(media_ref=item.media_ref, reason="follow_removed"))

    @staticmethod
    def _held_torrents(store: AcquireStore, followed_id: int) -> set[str]:
        """The torrents a follow's asks hold.

        Args:
            store: The open store.
            followed_id: The follow's row.

        Returns:
            Their hashes, as recorded.
        """
        return {
            item.grabbed_hash
            for kind in _ROW_KINDS
            for item in store.wanted.list_for_followed(followed_id, kind=kind)
            if item.grabbed_hash and item.status in _HOLDS_A_TORRENT
        }

    def _torrents_of(self, key: AcquisitionKey) -> TorrentsReading:
        """What the client says of the torrents a follow's grabbed asks hold.

        Fail-soft: a follow that cannot be read holds none, and a client that does not answer, or is not wired,
        strands nothing: the removal goes on as it did, and the ask is left to the watch cycles.

        Args:
            key: The follow's key.

        Returns:
            The reading; an empty one when the follow holds no torrent.
        """
        if self._never_taken is None:
            return TorrentsReading(answered=False)
        with closing(self._open_store()) as store:
            try:
                follow = FollowRepository(store).get(key)
            except FollowAmbiguous:
                return TorrentsReading()
            if follow is None:
                return TorrentsReading()
            held = self._held_torrents(store, follow.id)
        return self._never_taken(held) if held else TorrentsReading()

    @staticmethod
    def _end_abandoned_replacement(store: AcquireStore, row: FollowedSeries) -> None:
        """End a replacement whose follow was just removed, inside the removal's transaction (row 1012).

        A want holding no torrent is abandoned, and the replacement ends with it: the flag is lowered.
        A want whose torrent is in flight is left as it is, flag and want: the release still lands and
        replaces the copy held, as the card says.

        Args:
            store: The open store, its transaction open.
            row: The removed film follow's row (its ``id`` set).
        """
        assert row.id is not None
        live = store.wanted.find(
            followed_id=row.id,
            kind="movie",
            season=None,
            episode=None,
            statuses=tuple(sorted(OPEN_WANTED_STATUSES)),
        )
        if live is not None and live.grabbed_hash:
            log.info("app.follows.replacement_in_flight", followed_id=row.id, wanted_id=live.id)
            return
        if live is not None and live.id is not None:
            store.wanted.set_status(live.id, "abandoned")
        store.follow.clear_replace_owned(row.id)
        log.info("app.follows.replacement_ended", followed_id=row.id, wanted_id=live.id if live is not None else None)

    @requires("restoreFollow")
    def restore(self, actor: Actor, key: AcquisitionKey) -> FollowView:
        """Put back a removed follow as it was, the actor its requester; or take the actor back into a standing one.

        Same row, year, search count and open wanted rows, and — for the account that removed it —
        the ask it left with: its quality floor, its pause and its ``addedAt``; primed when it starts
        taking work again. Only a FOLLOW is restored: a one-off request, ended or standing, is
        not (it ends with its season, § 2.7). A standing follow takes back an actor that could
        ask for it (``acquisition.request``, ``createFollow``'s own right): no leave is recorded,
        so this is how « the caller had only left » (§ 2.5) is told from a join by the back door.

        Args:
            actor: Who restores; needs ``acquisition.follow``.
            key: The medium's key.

        Returns:
            The follow as the actor reads it.

        Raises:
            AppNotFound: ``follow.not_restorable`` when no follow is held under the key, the key
                holds a one-off request, or the follow stands and the actor already asks for it
                or may not ask for it.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        now = int(self._clock())
        owner = self._owner()
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            follow = repository.get(key)
            if follow is None or follow.scope is not Scope.FOLLOW:
                raise refuse_not_restorable(key)
            if follow.removed_at is None and (
                not actor.holds(Right.ACQUISITION_REQUEST)
                or any(one.account_id == actor.account_id for one in follow.requesters_or_owner(owner))
            ):
                raise refuse_not_restorable(key)
            back = follow.with_requester(actor.account_id, Via.FOLLOW, now, owner=owner)
            if follow.removed_at is not None:
                kept = repository.left_ask(follow.id)
                dated = repository.row(follow.id)
                if kept is not None and kept.account_id == actor.account_id:
                    # « As it was »: the account that left takes back the ask it left with — its floor,
                    # its pause and the date it asked, which a re-created follow's row no longer says.
                    back = replace(back, requesters=(kept,))
                elif dated is not None:
                    # No ask kept for this account (a follow removed before the ask was kept, or
                    # restored by another account): the follow put back keeps the row's date.
                    aged = tuple(replace(one, since=dated.added_at) for one in back.requesters)
                    back = replace(back, requesters=aged)
            started = self._save(repository, back)
            row = repository.row(follow.id)
            log.info("app.follows.restored", followed_id=follow.id, account_id=actor.account_id)
        if row is not None:  # every restore accepted brought the follow back to somebody
            self._bus.emit(SeriesFollowed(media_ref=row.media_ref, title=row.shown_title))
        return self._after_write(actor, key, follow.id, started)

    @requires("setAcquisitionProfile")
    def set_profile(self, actor: Actor, key: AcquisitionKey, chosen: ChosenProfile) -> FollowView:
        """Write what one acquisition changes in the quality profile, never the profile itself, in one transaction.

        His words of 2026-08-30: « une surcharge propre à l'acquisition, jamais l'édition du profil lui-même ».
        The floor is the actor's own, the highest among the right's holders being in force. The VOSTFR exception
        (French audio stays the rule of every other acquisition, the operator, 2026-12-23) and the override are
        the acquisition's, whoever among its requesters writes them. Every search, automatic grab, pick, preview
        and replacement of it reads them. The requests the profile refused are due again, once, and one pass is
        asked for them alone; every other request keeps its clock.

        Args:
            actor: A requester, or who pilots every acquisition; needs ``acquisition.quality.own``.
            key: The medium's key.
            chosen: The parts written; one left out is left as it is.

        Returns:
            The follow as the actor reads it.

        Raises:
            AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds the key.
            AppForbidden: ``acquisition.not_requester`` when the actor neither asked for it nor pilots every one,
                or sends a floor for an acquisition it did not ask for.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        owner = self._owner()
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            follow = self._standing(repository, key)
            # The floor is a requester's own: no right writes one for an account that asks for nothing.
            every = actor.holds(Right.ACQUISITION_PILOT_ANY) and isinstance(chosen.floor, Unset)
            if not every and not self._requests(follow, actor, owner):
                raise refuse_not_own(key, follow, actor, owner)
            before = repository.row(follow.id)
            moved, started = None, False
            if not isinstance(chosen.floor, Unset):
                changed = follow.with_setting(actor.account_id, owner=owner, floor=chosen.floor)
                started = self._save(repository, changed)
                settle_quality(store, changed, account_rights(self._app_store))
                moved = self._moved(repository, follow, changed, owner)
            if self._write_shared(store, follow.id, chosen) and before is not None:
                moved = before.media_ref
            again = self._due_again(store, before, follow, actor, owner)
        log.info("app.follows.profile_written", followed_id=follow.id, changed=moved is not None, again=len(again))
        self._announce_changed(moved)
        return self._after_write(actor, key, follow.id, started, again)

    @staticmethod
    def _write_shared(store: AcquireStore, follow_id: FollowId, chosen: ChosenProfile) -> bool:
        """Write the parts of a profile that are the acquisition's, not one requester's.

        Args:
            store: The open store, its transaction open.
            follow_id: The follow.
            chosen: The parts written; one left out is left as it is.

        Returns:
            Whether one of them changed.
        """
        changed = False
        if chosen.subtitles_accepted is not None:
            changed = store.follow.set_subtitles_accepted(int(follow_id), chosen.subtitles_accepted)
        if chosen.override is not None:
            changed = store.follow.set_profile_override(int(follow_id), chosen.override) or changed
        return changed

    @staticmethod
    def _requests(follow: Follow, actor: Actor, owner: AccountId) -> bool:
        """Whether an account is among the requesters of a follow or of a one-off request.

        Args:
            follow: What stands.
            actor: The account.
            owner: The account a requester-less follow is the ask of.

        Returns:
            ``True`` when it asked for it.
        """
        return any(one.account_id == actor.account_id for one in follow.requesters_or_owner(owner))

    def _joins(self, found: Follow | None, actor: Actor, owner: AccountId) -> bool:
        """Whether an ask of this account would join an acquisition others made, its shared choices in force.

        Args:
            found: The follow or request standing under the medium, if any.
            actor: The account.
            owner: The account a requester-less follow is the ask of.

        Returns:
            ``True`` when one stands that the account did not ask for.
        """
        return found is not None and found.removed_at is None and not self._requests(found, actor, owner)

    def _own_floor(self, in_force: InForce) -> QualityFloor | None:
        """The floor the requesters put in force, unless the general profile's applies in its place.

        Args:
            in_force: What they put in force.

        Returns:
            It; ``None`` when the general profile's is the one that applies.
        """
        general = general_profile(self._general()).min_resolution
        beaten = in_force.or_general and in_force.floor is not None and (general or 0) >= in_force.floor
        return None if beaten else in_force.floor

    @requires("readGeneralProfile")
    def read_general_profile(self, actor: Actor) -> AcquireConfig:
        """Read the application's general quality profile, which every acquisition starts from.

        WHOEVER ASKS FOR A MEDIUM READS IT, without reading the settings: their page says what applies when they change
        nothing. It is written in the settings alone.

        Args:
            actor: Who reads; needs ``acquisition.request``.

        Returns:
            The acquisition's configuration as the files hold it now.
        """
        return self._general()

    @requires("readJoinedProfile")
    def read_joined_profile(self, actor: Actor, key: AcquisitionKey, kind: FollowKind) -> JoinedProfile:
        """What an add with a profile would join: the choices already in force for the medium, and nothing of who asked.

        WHOEVER ADDS IS TOLD THEM, whether or not they see the others' acquisitions: an actor who joins sets its own
        floor alone (:meth:`create`), so its form offers nothing else and shows the rest as it is.

        Args:
            actor: Who would add it; needs ``acquisition.request``.
            key: The medium's key.
            kind: ``"show"`` or ``"movie"``.

        Returns:
            Whether the add joins what stands, and then its VOSTFR exception and override.
        """
        owner = self._owner()
        with closing(self._open_store()) as store:
            try:
                found = FollowRepository(store).get(key, kind)
            except FollowAmbiguous:
                return JoinedProfile(joins=False)  # the add itself is refused `follow.ambiguous`
            row = store.follow.get(int(found.id)) if found is not None and self._joins(found, actor, owner) else None
        if row is None:
            return JoinedProfile(joins=False)
        return JoinedProfile(
            joins=True,
            subtitles_accepted=accepts_subtitles(row.quality_profile_json),
            override=override_of(row.quality_profile_json),
        )

    def _own_picks(self, store: AcquireStore, actor: Actor, follow: Follow, owner: AccountId) -> set[int]:
        """The rows held because the profile refuses a release THIS account picked: a change of its lets them go.

        A pick made by another account is that account's to give up while it asks for the acquisition; once it does
        not, any requester's change lets it go, or nobody's would. Where no request says who picked, it is the actor's
        only when nobody else asked for the acquisition.

        Args:
            store: The open store.
            actor: Who changes the profile.
            follow: The follow.
            owner: The account a requester-less follow is the ask of.

        Returns:
            Their rowids.
        """
        held = store.wanted.ids_with_grab_reason({CHOSEN_RELEASE_OFF_PROFILE})
        if not held:
            return set()
        asking = {one.account_id for one in follow.requesters_or_owner(owner)}
        rows = {
            item.id
            for kind in _ROW_KINDS
            for item in store.wanted.list_for_followed(int(follow.id), kind=kind)
            if item.id is not None
        }
        pickers = {row: self._runs.picker_of(row) for row in held & rows}

        def lets_go(picker: str | None) -> bool:
            """Whether the actor's change gives up a release this account picked.

            Args:
                picker: The account, ``None`` when no request names it.

            Returns:
                ``True`` when it does.
            """
            if picker is None:
                return asking == {actor.account_id}
            return picker == actor.account_id or (picker not in asking and actor.account_id in asking)

        return {row for row, picker in pickers.items() if lets_go(picker)}

    def _takes_work(self, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether a pass searches a follow's rows today: not paused, and no film still to come out.

        Args:
            store: The open store.
            row: The follow's row.

        Returns:
            ``False`` when its rows wait for the pause to be lifted, or for the release date.
        """
        assert row.id is not None
        return row.active and (row.kind != "movie" or followed_film_can_exist(store, row.id, self._today()))

    def _due_again(
        self, store: AcquireStore, before: FollowedSeries | None, follow: Follow, actor: Actor, owner: AccountId
    ) -> list[int]:
        """Make the rows a follow's profile refused due again, when a write changed that profile.

        Args:
            store: The open store, its transaction open.
            before: The follow's row before the write.
            follow: The follow.
            actor: Who changed it: a release another account picked stays held.
            owner: The account a requester-less follow is the ask of.

        Returns:
            The rows a pass is owed for; none while the follow takes no work, which are due the day it does.
        """
        after = store.follow.get(int(follow.id))
        if before is None or after is None:
            return []
        if quality_profile_from_json(before.quality_profile_json) == quality_profile_from_json(
            after.quality_profile_json
        ):
            return []
        again = store.follow.search_refused_again(int(follow.id), picks=self._own_picks(store, actor, follow, owner))
        return again if self._takes_work(store, after) else []

    @staticmethod
    def _forget_exception(store: AcquireStore, found: Follow) -> None:
        """Take the VOSTFR exception and the override off a removed follow asked anew: they were the ended ask's.

        Args:
            store: The open store, its transaction open.
            found: The follow as it was before the ask.
        """
        if found.removed_at is not None:
            store.follow.set_subtitles_accepted(int(found.id), False)
            store.follow.set_profile_override(int(found.id), ProfileOverride())

    @requires("setAcquisitionPause")
    def set_pause(self, actor: Actor, key: AcquisitionKey, paused: bool) -> FollowView:
        """The actor pauses or resumes its own ask; the follow pauses when every holder of the right did.

        Lifting the last pause primes the follow: the catalogue and the queue are as stale as the
        day it was paused.

        Args:
            actor: A requester; needs ``acquisition.pause.own``.
            key: The medium's key.
            paused: The pause asked.

        Returns:
            The follow as the actor reads it.

        Raises:
            AppNotFound: ``acquisition.not_found`` when no standing follow the actor may see holds the key.
            AppForbidden: ``acquisition.not_requester`` when the actor did not ask for it.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        owner = self._owner()
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            follow = self._own_ask(repository, key, actor)
            changed = follow.with_setting(actor.account_id, owner=owner, paused=paused)
            started = self._save(repository, changed)
            moved = self._moved(repository, follow, changed, owner)
        self._announce_changed(moved)
        return self._after_write(actor, key, follow.id, started)

    @requires("reassignRequester")
    def reassign(
        self, actor: Actor, kind: Reassigned, key: AcquisitionKey, source: AccountId, target: AccountId
    ) -> tuple[AccountRef, ...]:
        """Move one requester's ask onto another account of the roster (§ 2.6, O-10 A).

        A target already asking keeps its own ask and the source simply leaves; the moved settings
        do not travel. ``follow`` names a standing follow, ``card`` any standing subject (a one-off
        request's card, or a follow's).

        Args:
            actor: Who reassigns; needs ``acquisition.reassign``.
            kind: What the key names.
            key: The medium's key.
            source: The requester moved.
            target: The account taking its place.

        Returns:
            The acquisition's requesters after the move.

        Raises:
            AppNotFound: ``account.unknown`` when the target is no account of the roster;
                ``acquisition.not_found`` when no such subject holds the key.
            AppForbidden: ``acquisition.not_requester`` when the source did not ask for it.
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        if self._app_store.accounts.account(target) is None:
            raise AppNotFound(
                "The target account does not exist.", code=RefusalCode.ACCOUNT_UNKNOWN, params={"accountId": target}
            )
        now = int(self._clock())
        with self._guarded(key) as store:
            repository = FollowRepository(store)
            follow = self._standing(repository, key)
            if kind == "follow" and follow.scope is not Scope.FOLLOW:
                raise refuse_not_found(key)
            owner = self._owner()
            try:
                moved = follow.reassigned(source, target, now, owner=owner)
            except NotARequester as exc:
                raise refuse_not_own(key, follow, actor, owner) from exc
            started = self._save(repository, moved)
            settle_quality(store, moved, account_rights(self._app_store))
            changed = self._moved(repository, follow, moved, owner)
        self._announce_changed(changed)
        log.info("app.follows.requester_reassigned", followed_id=follow.id, source=source, target=target)
        if started:
            # A consequence of the move, not the reassigning actor's act: the system asks it (as the rights'
            # re-projection does), so it needs no ``acquisition.pilot.any`` of them and says whose it is.
            self._ask_prime(self._system(), follow.id, RunTrigger.SYSTEM)
        return tuple(self._ref(one.account_id) for one in moved.requesters_or_owner(self._owner()))

    @requires("runMaintenanceAction")
    def reproject(self, actor: Actor) -> int:
        """Re-project every follow its requesters put settings in force on (``acquisition-follows-reproject``).

        Args:
            actor: Who runs the maintenance; needs ``pipeline.control``.

        Returns:
            How many follows were re-projected.
        """
        with closing(self._open_store()) as store, store.transaction():
            count, started = reproject_follows(self._app_store, store)
        log.info("app.follows.reprojected", count=count, cause="maintenance", account_id=actor.account_id)
        self._prime_started(started)
        return count

    # ── the rights' subscriber ───────────────────────────────────────────

    def subscribe(self, bus: EventBus) -> SubscriptionToken:
        """Listen for :class:`AccountRightsChanged` on the process's bus.

        Args:
            bus: The bus.

        Returns:
            The subscription's token.
        """
        return bus.subscribe(AccountRightsChanged, self.on_rights_changed)

    def on_rights_changed(self, event: AccountRightsChanged) -> None:
        """Re-project the follows the accounts whose rights moved asked for.

        A failure is logged, never raised: the rights write it follows has committed.

        Args:
            event: The accounts and why their rights moved.
        """
        try:
            with closing(self._open_store()) as store, store.transaction():
                ids = [FollowId(one) for one in store.requesters.follows_of(event.account_ids)]
                count, started = reproject_follows(self._app_store, store, ids)
        except Exception:  # a subscriber never breaks its publisher; the action repairs it
            log.exception("app.follows.reproject_failed", accounts=list(event.account_ids), cause=event.cause.value)
            return
        log.info("app.follows.reprojected", count=count, cause=event.cause.value)
        self._prime_started(started)

    # ── internals ────────────────────────────────────────────────────────

    @contextmanager
    def _guarded(self, key: AcquisitionKey) -> Iterator[AcquireStore]:
        """Open a store and ONE transaction for a load-and-save, mapping the model's errors to refusals.

        The transaction takes the writer lock before the load, so no other writer, in any process,
        commits between the load and the save; a refusal raised inside rolls back whatever was
        written.

        Args:
            key: The key the act names, for the refusals.

        Yields:
            The open store, inside its transaction.

        Raises:
            AppConflict: ``follow.ambiguous`` (from :class:`FollowAmbiguous`).
            AppNotFound: ``acquisition.not_found`` (from :class:`FollowRemoved`).
            AppForbidden: ``acquisition.not_requester`` (from :class:`NotARequester`).
        """
        with closing(self._open_store()) as store:
            try:
                with store.transaction():
                    yield store
            except FollowAmbiguous as exc:
                raise refuse_ambiguous(key) from exc
            except FollowRemoved as exc:
                raise refuse_not_found(key) from exc
            except NotARequester as exc:
                raise refuse_not_requester(key) from exc

    @staticmethod
    def _asks(follow: Follow, account: AccountId, owner: AccountId) -> bool:
        """Whether a standing follow already counts an account among its requesters.

        Args:
            follow: The follow or request found.
            account: The account.
            owner: The account a requester-less follow is the ask of.

        Returns:
            False for a request, a removed follow, or one the account did not ask for.
        """
        return (
            follow.scope is Scope.FOLLOW
            and follow.removed_at is None
            and any(one.account_id == account for one in follow.requesters_or_owner(owner))
        )

    @staticmethod
    def _standing(repository: FollowRepository, key: AcquisitionKey) -> Follow:
        """The standing follow or request the key names.

        Args:
            repository: The repository.
            key: The key.

        Returns:
            The follow.

        Raises:
            AppNotFound: ``acquisition.not_found`` when none stands under the key.
        """
        follow = repository.get(key)
        if follow is None or follow.removed_at is not None:
            raise refuse_not_found(key)
        return follow

    def _own_ask(self, repository: FollowRepository, key: AcquisitionKey, actor: Actor) -> Follow:
        """The standing follow or request the key names, the actor among its requesters: no right stands for that.

        Args:
            repository: The repository.
            key: The key.
            actor: Who acts on its own ask.

        Returns:
            The follow.

        Raises:
            AppNotFound: ``acquisition.not_found`` when none stands under the key, or none the actor may see.
            AppForbidden: ``acquisition.not_requester`` when the actor sees it and did not ask for it.
        """
        follow, owner = self._standing(repository, key), self._owner()
        if not self._requests(follow, actor, owner):
            raise refuse_not_own(key, follow, actor, owner)
        return follow

    @staticmethod
    def _moved(repository: FollowRepository, before: Follow, after: Follow, owner: AccountId) -> MediaRef | None:
        """The medium of a follow whose requesters, or what they set, a write moved (inside the transaction).

        Args:
            repository: The repository.
            before: The follow as it was loaded.
            after: The follow as it was saved.
            owner: The account a requester-less follow is the ask of.

        Returns:
            The medium, ``None`` when the write changed nothing.
        """
        if before.requesters_or_owner(owner) == after.requesters_or_owner(owner):
            return None
        row = repository.row(before.id)
        return None if row is None else row.media_ref

    def _announce_changed(self, media_ref: MediaRef | None) -> None:
        """Publish a committed change of a follow's requesters or their settings.

        Args:
            media_ref: The medium moved; ``None`` publishes nothing.
        """
        if media_ref is not None:
            self._bus.emit(AcquisitionChanged(media_ref=media_ref))

    def _save(self, repository: FollowRepository, follow: Follow) -> bool:
        """Save a follow with what its requesters put in force.

        Args:
            repository: The repository.
            follow: The follow as the model left it.

        Returns:
            True when it starts taking work.
        """
        return repository.save(follow, follow.in_force(account_rights(self._app_store)))

    def _prime_started(self, started: list[FollowId]) -> None:
        """Prime each follow a re-projection turned on, as the system actor, after the commit (§ 2.3).

        Args:
            started: The follows turned on.
        """
        if not started:
            return
        system = self._system()
        for follow_id in started:
            self._ask_prime(system, follow_id, RunTrigger.SYSTEM)

    def _after_write(
        self,
        actor: Actor,
        key: AcquisitionKey,
        follow_id: FollowId,
        started: bool,
        again: Collection[int] = (),
        until: float | None = None,
    ) -> FollowView:
        """Prime a follow that starts taking work, or the rows made due again, then read it back.

        Args:
            actor: Who wrote.
            key: The key the act named.
            follow_id: The follow written.
            started: Whether the write started it.
            again: The rows its changed profile made due again; the whole amorce covers them.
            until: How long the creation of a follow waits for its poster, on the monotonic clock.

        Returns:
            The follow as the actor reads it.
        """
        if started:
            self._ask_prime(actor, follow_id)
        elif again:
            self._ask_prime(actor, follow_id, wanted_ids=again)
        return self._read_one(actor, key, follow_id, until)

    def _ask_prime(
        self,
        actor: Actor,
        follow_id: FollowId,
        trigger: RunTrigger = RunTrigger.WEB,
        *,
        wanted_ids: Collection[int] = (),
    ) -> None:
        """Ask the supervisor for a prime of the follow; a refusal or a failure is logged, never raised.

        Args:
            actor: Who asks; the ask is authorised against it.
            follow_id: The follow.
            trigger: What the ask comes from: the web for an actor's own write, the system for a
                consequence nobody asked for.
            wanted_ids: The only rows to search and grab; empty for the whole amorce.
        """
        try:
            asked = self._runs.ask_acquisition(actor, prime(follow_id, wanted_ids), trigger=trigger)
        except Exception:  # the write stands whatever the ask does (DESIGN § 2.3)
            log.warning("app.follows.prime_ask_failed", followed_id=follow_id, exc_info=True)
            return
        log.info("app.follows.primed", followed_id=follow_id, uid=asked.uid, joined=asked.joined)

    def _read_one(
        self, actor: Actor, key: AcquisitionKey, follow_id: FollowId, until: float | None = None
    ) -> FollowView:
        """Read one follow back after a write.

        Args:
            actor: The reader.
            key: The key the act named.
            follow_id: The follow.
            until: How long its creation waits for its poster, on the monotonic clock.

        Returns:
            The follow as the actor reads it.

        Raises:
            AppNotFound: ``acquisition.not_found`` when its row went meanwhile.
        """
        owner = self._owner()
        coming = self._on_its_way(actor)
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            repository = FollowRepository(store)
            follow = repository.get_by_id(follow_id)
            row = repository.row(follow_id)
            if follow is None or row is None:
                raise refuse_not_found(key)
            return self._view(
                store,
                ownership,
                follow,
                row,
                actor,
                owner,
                account_rights(self._app_store),
                self._searches_asked(store),
                self._book(),
                until,
                coming,
            )

    def _book(self) -> TitleBook:
        """The titles the library says, read once for one answer (row 811).

        Returns:
            The book; an empty one when no reader is wired.
        """
        return self._titles.book() if self._titles is not None else NO_LIBRARY_TITLES

    def _searches_asked(self, store: AcquireStore) -> tuple[Searches, frozenset[int]]:
        """The searches asked and not ended, as the queue's cards read them, read once for one answer.

        Args:
            store: The open acquire store.

        Returns:
            The queue's searches, and the follows whose row a search of every follow holds now; none of either
            when they cannot be read (logged). A row left « searching » with no such pass is a claim a crash left.
        """
        try:
            searches = follow_searches(self._app_store.runs)
            claimed = (
                frozenset(item.followed_id for item in store.wanted.list_at("searching") if item.followed_id)
                if searches.whole
                else frozenset()
            )
        except Exception:  # an unreadable queue only loses the « verifying » and « searched » readings
            log.warning("app.follows.queue_unreadable", exc_info=True)
            return Searches(), frozenset()
        return searches, claimed

    def _searched_now(self, store: AcquireStore, row: FollowedSeries, searches: Searches) -> bool:
        """Whether a follow is being searched: one of its waiting rows is, or it has none yet for its pass to take.

        Args:
            store: The open acquire store.
            row: The follow's row.
            searches: The searches asked and not ended.

        Returns:
            Whether it is. A search held to rows a changed profile made due speaks of those alone.
        """
        since = searches.since.get(row.id) if row.id is not None else None
        if since is None and not searches.rows:
            return False
        rows = [
            item for kind in _ROW_KINDS for item in self._rows(store, row, kind) if item.status in OPEN_WANTED_STATUSES
        ]
        if rows:
            return any(searched_since(item, searches.of(item)) for item in rows)
        return since is not None and since > 0

    def _taken_now(self, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether a pass asked of a follow takes a release found for it: « En cours » says « choix de la release ».

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            It; false when the queue cannot be read (logged).
        """
        held = store.wanted.ids_with_grab_reason(HOLD_REASONS)
        found = [
            item
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
            if item.status == "available" and item.id not in held
        ]
        try:
            return any(coming_by_itself(self._app_store.runs, item) for item in found)
        except Exception:  # an unreadable queue only loses the « on its way » reading
            log.warning("app.follows.queue_unreadable", exc_info=True)
            return False

    def _ref(self, account: AccountId) -> AccountRef:
        """Name a requester.

        Args:
            account: Its key.

        Returns:
            Its name; for a deleted account the name it had, said removed.
        """
        name, removed = requester_name(self._app_store, account)
        return AccountRef(id=account, name=name, removed=removed)

    def _view(
        self,
        store: AcquireStore,
        ownership: OwnershipReader,
        follow: Follow,
        row: FollowedSeries,
        actor: Actor,
        owner: AccountId,
        holds: RightCheck,
        searches: tuple[Searches, frozenset[int]],
        book: TitleBook = NO_LIBRARY_TITLES,
        until: float | None = None,
        coming: Coming = NOTHING_COMING,
    ) -> FollowView:
        """Build a follow's answer from its row, its rows in the queue, the library and its requesters.

        Args:
            store: The open acquire store.
            ownership: What the library holds.
            follow: The aggregate.
            row: Its ``followed_series`` row.
            actor: The reader.
            owner: The account a requester-less follow is the ask of.
            holds: Whether an account's role holds a right.
            searches: What :meth:`_searches_asked` read for the answer.
            book: The titles the library says: a medium it holds is said with its title (row 811).
            until: How long the follow's creation waits for its poster, on the monotonic clock.
            coming: What is on its way to the library.

        Returns:
            The answer.
        """
        requesters = follow.requesters_or_owner(owner)
        # ONE COUNT OF SEARCHES FOR EVERY FOLLOWER, from the earliest standing ask: counted from each one's own date,
        # the same follow said « 5 recherches » to one account and « 4 » to the other.
        asked_since = min((one.since for one in requesters if one.since > 0), default=row.added_at)
        own = next((one for one in requesters if one.account_id == actor.account_id), None)
        in_force: InForce = follow.in_force(holds)
        if own is not None and not actor.holds(Right.ACQUISITION_SEE_OTHERS):
            # AN ACCOUNT THAT READS ITS OWN FOLLOWS ALONE FOLLOWS AS IF IT WERE ALONE (the operator, 2026-12-31): no
            # name, no count, its own quality, and its own pause is the follow's, though the searches go on for others.
            requesters = (own,)
            in_force = own.alone(holds)
            row = replace(row, active=row.active and not in_force.paused)
        card = self._card(store, row, until)
        awaited = self._awaited(row, card)
        status, aired, owned, (on_its_way, only_asked), next_air = self._status(
            store, ownership, row, card, awaited, coming
        )
        asked_of_queue, claimed = searches
        searched_now = self._searched_now(store, row, asked_of_queue)
        under_way: SearchUnderWay | None = None
        # NO PASS TAKES A PAUSED FOLLOW, nor a film not out yet: whatever is queued for them searches nothing.
        if row.active and awaited is None:
            if searched_now:
                under_way = "running" if int(follow.id) in asked_of_queue.admitted else "waiting"
            elif row.id in claimed:
                under_way = "running"
        if status == _TO_GRAB_STATUS and self._taken_now(store, row):
            status = _ACQUIRING_STATUS
        asks = self._ask_counts(store, row)
        # « À JOUR » IS NEVER SAID BESIDE AN ASK THAT WAITS (row 895): the catalogue's aired episodes are all held,
        # and a row of the follow still waits on a search (a season asked, an episode the catalogue does not
        # list). The follow asks for something: it says what that ask found, or that nothing looked yet. A film
        # the library holds is done whatever row it left behind: its status is the film's own derivation.
        if row.kind == "show" and asks is not None and status in _SETTLED_STATUSES:
            status = _PENDING_STATUS if asks.found_nothing + asks.all_filtered > 0 else _UNVERIFIED_STATUS
        # THE READER'S OWN ASK DATES ITS FOLLOW (row 586). Who sees a follow it does not hold is told when those
        # who hold it asked: the row keeps the date of a first follow left long ago.
        added_at = own.since if own is not None and own.since > 0 else asked_since
        # SAID ONLY WHILE THE CARD READS « ANNONCÉ » (row 813): a release a person's own search found or took
        # before the date is on its way, and the card then says that. A PAUSE CHANGES NOTHING OF THE FILM: its
        # date is said wherever the same follow, not paused, would read « annoncé ».
        waits = status == _ANNOUNCED_STATUS or (
            awaited is not None
            and status == PAUSED_STATUS
            and self._status(store, ownership, replace(row, active=True), card, awaited)[0] == _ANNOUNCED_STATUS
        )
        announced = awaited if row.kind == "movie" and waits else None
        return FollowView(
            key=follow.key.wire,
            title=book.of(row.media_ref, row.kind, row.shown_title),
            kind=row.kind,
            year=book.year(row.media_ref, row.kind, row.year),
            # A paused follow reads paused whatever is queued (row 894): no pass takes its rows, so a
            # prime still queued for it verifies nothing, and « Vérification en cours » would hide the pause.
            status=_under_a_prime(status, on_its_way) if searched_now else status,
            show_status=card.series_status if card is not None and row.kind == "show" else None,
            added_at=added_at,
            next_air_date=next_air,
            searches=self._searches(store, row, asked_since),
            # NO SEARCH IS PROMISED BEFORE THE RELEASE: the pass leaves the film alone until its date.
            next_search_at=None
            if awaited is not None or searched_now or under_way is not None
            else self._next_search_at(store, ownership, row, card, coming),
            search_under_way=under_way,
            all_filtered=self._all_filtered(store, row),
            search_inconclusive=self._search_inconclusive(store, row),
            ask_counts=asks,
            search_key_refused=self._search_key_refused(store, row),
            search_unread=self._search_unread(store, row),
            criteria_unreadable=self._criteria_unreadable(store, row),
            search_refusals=self._search_refusals(store, row),
            aired=aired,
            owned=owned,
            on_its_way=on_its_way,
            only_asked=only_asked,
            ids=row.media_ref,
            poster=book.poster(row.media_ref, row.kind) or (card.poster_url if card is not None else None),
            requesters=tuple(self._ref(one.account_id) for one in requesters),
            own_quality=own.floor if own is not None else None,
            quality=self._own_floor(in_force),
            own_paused=own.paused if own is not None else False,
            paused=in_force.paused,
            replacing=row.kind == "movie" and row.replace_owned,
            search_set_aside=self._search_set_aside(store, row),
            pick_held=self._pick_held(store, row),
            release_date=announced.release_date if announced is not None else None,
            release_undated=announced is not None and announced.release_date is None,
            release_unread=announced is not None and announced.release_date is None and not announced.read,
            filed_since_asked=self._filed_since_asked(store, row),
            answered_by=self._answered_by(store, row),
            subtitles_accepted=accepts_subtitles(row.quality_profile_json),
            profile_override=override_of(row.quality_profile_json),
            refused_by_profile=len(
                store.follow.refused_by_profile(follow.id, picks=self._own_picks(store, actor, follow, owner))
            )
            if self._takes_work(store, row)
            else 0,
            grab_failed=self._grab_failed(store, row),
            kept_going_by=tuple(
                self._ref(one.account_id)
                for one in requesters
                if one.account_id != actor.account_id
                and not one.paused
                and holds(one.account_id, Right.ACQUISITION_PAUSE_OWN)
            ),
        )

    def _filed_since_asked(self, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether a film deleted from the library now would not be searched again (the detection's own rule).

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            True for a film a journey filed since it was asked, no replacement nor request of it standing; false
            when the journeys cannot be read (logged).
        """
        if self._journeys is None or row.kind != "movie" or row.replace_owned:
            return False
        if any(item.status in MOVIE_DEDUP_STATUSES for item in self._rows(store, row, "movie")):
            return False
        try:
            return filed_since_asked(self._journeys, store.requesters, row)
        except Exception:  # an unread journey only loses this reading
            log.warning("app.follows.film_journey_unread", followed_id=row.id, exc_info=True)
            return False

    def _answered_by(self, store: AcquireStore, row: FollowedSeries) -> str | None:
        """Name the film a film's request brought in its place, while nothing seeks the one asked for.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            Its title; ``None`` when the request brought its own film, still seeks it, or cannot be read (logged).
        """
        if self._journeys is None or not self._filed_since_asked(store, row):
            return None
        try:
            return self._journeys.answered_by(row)
        except Exception:  # an unread journey only loses this reading
            log.warning("app.follows.film_journey_unread", followed_id=row.id, exc_info=True)
            return None

    def _awaited(self, row: FollowedSeries, card: FollowCard | None) -> Awaited | None:
        """Whether a film follow's film is not out yet, from the release kept on its row (row 813).

        Args:
            row: The follow's row.
            card: Its card facts.

        Returns:
            The wait to say; ``None`` for a show, a film that is out, one nothing is known of, or one the library
            holds and is asked to replace.
        """
        return followed_film_awaited(row, card, self._today())

    def _pick_held(self, store: AcquireStore, row: FollowedSeries) -> str | None:
        """Why the release a person picked for one of the follow's rows was not taken.

        Only a row still waiting to be taken speaks (a release grabbed since is the pick met); of several,
        the oldest.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            ``over_size``, ``not_freeleech``, ``gone`` or ``failed``; ``None`` when no row is held for a pick.
        """
        for kind in _ROW_KINDS:
            for item in self._rows(store, row, kind):
                if item.id is None or item.status not in _TAKEABLE_AGAIN or item.grabbed_hash is not None:
                    continue
                held = held_pick_of(store.wanted.grab_reason(item.id))
                if held is not None:
                    return held
        return None

    def _grab_failed(self, store: AcquireStore, row: FollowedSeries) -> str | None:
        """Why one of the follow's rows still waits after a grab; of several, the oldest speaks.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            The contract's ``GrabFailure``; ``None`` when no row waits on one, or the follow is paused (no pass
            tries again).
        """
        if not row.active:
            return None
        for kind in _ROW_KINDS:
            for item in self._rows(store, row, kind):
                failure = None if item.id is None else grab_failure_of(store.wanted.grab_failure(item.id))
                if failure is not None:
                    return failure
        return None

    def _year_of(self, key: AcquisitionKey, kind: FollowKind, title: str) -> int | None:
        """A medium's year, read from the provider by the medium's own ids, for a follow created without one.

        A film's year tells a sequel from its first film when the trackers are searched (row 851); a show's tells
        two shows of one name apart on its card. The client need not send it. Fail-soft: a provider that does not
        answer leaves the year unknown: a film's search reads it before it runs, a show's next detection reads it.

        Args:
            key: The medium's key.
            kind: Its kind.
            title: Its title, as the client sent it.

        Returns:
            The year, or ``None`` when no provider gave one.
        """
        if self._clients is None:
            return None
        try:
            with self._clients() as (tmdb_client, tvdb_client):
                resolved = enrich_follow_metadata(
                    key.ref(),
                    kind,
                    tmdb_client=tmdb_client,
                    tvdb_client=tvdb_client,
                    existing=FollowMetadata(title=title),
                )
        except Exception:  # the search reads the year it did not get here
            log.warning("app.follows.year_unresolved", media_ref=str(key.ref()), exc_info=True)
            return None
        return resolved.year

    def _film_release(self, key: AcquisitionKey) -> FilmRelease | None:
        """A film's release, read from TMDB by the film's own TMDB id, at the moment it is followed (row 813).

        Fail-soft: a film with no TMDB id, a provider that is not wired or does not answer leave the release
        unread, and the next detection reads it.

        Args:
            key: The film's key.

        Returns:
            The release, or ``None`` when it could not be read.
        """
        tmdb_id = key.ref().tmdb_id
        if self._clients is None or tmdb_id is None:
            return None
        try:
            with self._clients() as (tmdb_client, _):
                read = getattr(tmdb_client, "get_movie", None)
                if not callable(read):
                    return None
                return film_release_of(read(tmdb_id))
        except Exception:  # the next detection reads what was not read here
            log.warning("app.follows.release_unread", media_ref=str(key.ref()), exc_info=True)
            return None

    def _card(self, store: AcquireStore, row: FollowedSeries, until: float | None = None) -> FollowCard | None:
        """A follow's card facts; a poster the row lacks is asked outside the request, never waited for by a read.

        Args:
            store: The open acquire store.
            row: The follow's row.
            until: How long the creation of the follow waits for its poster, on the monotonic clock; ``None`` for
                every other read.

        Returns:
            The card facts, or ``None`` when the row went.
        """
        assert row.id is not None
        card = store.follow.card(row.id)
        if card is None or card.poster_url is not None or self._posters is None:
            return card
        return replace(card, poster_url=self._posters.ask(row, until))

    @staticmethod
    def _rows(store: AcquireStore, row: FollowedSeries, kind: WantedKind) -> list[WantedItem]:
        """A follow's wanted rows of one kind, every status.

        Args:
            store: The open acquire store.
            row: The follow's row.
            kind: The row family.

        Returns:
            The rows.
        """
        assert row.id is not None
        return store.wanted.list_for_followed(row.id, kind=kind)

    def _searches(self, store: AcquireStore, row: FollowedSeries, since: int) -> int:
        """Count the searches made for a follow since the date they are read beside.

        A follow removed and followed again keeps the rows of its first life, and their searches would read as made
        since the new date. A row whose last search has no date is placed by the day it was asked: the reprise and a
        change of the profile empty the date to make it due, and its searches were made all the same.

        Args:
            store: The open acquire store.
            row: The follow's row.
            since: The date, epoch seconds.

        Returns:
            How many.
        """
        return sum(
            item.attempts
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
            if (item.enqueued_at if item.last_search_at is None else item.last_search_at) >= since
        )

    def _all_filtered(self, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether a row waiting on a search found releases that the quality profile rejected, every one.

        Only a row still waiting counts: a grabbed row keeps its old verdict but waits on its download.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            True when one waiting row's last search concluded ``all_filtered``.
        """
        return any(
            item.status == _WAITING_ON_SEARCH and item.last_search_outcome == ALL_FILTERED
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
        )

    def _search_inconclusive(self, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether a row waiting on a search was searched and the search concluded nothing.

        Only a row still waiting counts, and only one the pass already visited: a row never searched is « not
        searched yet », and a verdict outside :data:`CONCLUDED_OUTCOMES` (or none recorded) is no statement
        about what the trackers hold. A row queued again after a search that KEPT a release (its download left
        before it was filed) concluded: what happened to the release is said by its grab.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            True when one waiting, searched row's last verdict is not a conclusion.
        """
        return any(
            item.status == _WAITING_ON_SEARCH
            and item.searched
            and item.last_search_outcome not in CONCLUDED_OUTCOMES | KEPT_OUTCOMES
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
        )

    def _search_key_refused(self, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether a row waiting on a search was refused by every tracker for the identifier given ([888]).

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            True when one waiting, searched row's last verdict is ``tracker_auth``.
        """
        return any(
            item.status == _WAITING_ON_SEARCH and item.last_search_outcome == KEY_REFUSED_OUTCOME
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
        )

    def _criteria_unreadable(self, store: AcquireStore, row: FollowedSeries) -> bool:
        """Whether a waiting request of a running follow holds criteria nothing can read.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            True when one does; False for a paused follow, which no pass searches anyway.
        """
        return row.active and any(unreadable(item, row) for kind in _ROW_KINDS for item in self._rows(store, row, kind))

    def _search_unread(self, store: AcquireStore, row: FollowedSeries) -> str | None:
        """What stopped the latest search of a waiting row that concluded nothing.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            The contract's ``SearchUnread``; ``None`` when no waiting row's search was stopped so.
        """
        stopped = [
            item
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
            if item.status == _WAITING_ON_SEARCH and item.last_search_outcome in OUTAGE_OUTCOMES
        ]
        latest = max(stopped, key=lambda item: (item.last_search_at or 0, item.id or 0), default=None)
        return None if latest is None else CAUSE_OF_OUTCOME[str(latest.last_search_outcome)]

    def _search_refusals(self, store: AcquireStore, row: FollowedSeries) -> RefusedSearch | None:
        """What the latest concluded search of a waiting row found and why it kept none (row 857).

        Only a row still waiting on a search speaks, and only one whose last search read releases and kept none
        (it concluded, or met a dead swarm): the refusal is cleared by every pass that reads none, so a stored one
        describes the row's last search. The releases kept for a person's pick outlive a search that concludes
        nothing, and why they wait is served with them, beside :attr:`FollowView.search_inconclusive`.
        Of several, one whose releases the profile refused speaks before one that found none of its own: the card
        words its refused ask with this answer, and a later search of another season lost the cost limit it met. The
        one searched last among those: the card says one sentence.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            The refused search with its row and hour, ``None`` when no waiting row holds one.
        """
        stored = [
            item
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
            if item.status == _WAITING_ON_SEARCH
            and item.last_search_refusals is not None
            and (item.last_search_outcome in REFUSAL_OUTCOMES or item.last_search_refusals.leaves_a_pick)
        ]
        latest = max(
            stored,
            key=lambda item: (item.last_search_outcome == ALL_FILTERED, item.last_search_at or 0, item.id or 0),
            default=None,
        )
        if latest is None or latest.last_search_refusals is None:
            return None
        return RefusedSearch(
            refusals=latest.last_search_refusals,
            season=latest.season,
            episode=latest.episode,
            searched_at=latest.last_search_at,
        )

    def _search_set_aside(self, store: AcquireStore, row: FollowedSeries) -> RefusedSearch | None:
        """What the latest search that kept a release refused beside it.

        A search that takes the one release under the size ceiling leaves the others unsaid: the row no longer
        waits, so :meth:`_search_refusals` is silent. Only a row whose release is offered or taken speaks, and
        only when a filter named a cause or a tracker did not answer; of several, the one searched last.

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            The search with its row and hour, ``None`` when no such row's search refused a release.
        """
        stored = [
            item
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
            if item.status in _RELEASE_KEPT
            and item.last_search_outcome in KEPT_OUTCOMES
            and item.last_search_refusals is not None
            and (item.last_search_refusals.causes or item.last_search_refusals.unanswered_trackers)
        ]
        latest = max(stored, key=lambda item: (item.last_search_at or 0, item.id or 0), default=None)
        if latest is None or latest.last_search_refusals is None:
            return None
        return RefusedSearch(
            refusals=latest.last_search_refusals,
            season=latest.season,
            episode=latest.episode,
            searched_at=latest.last_search_at,
        )

    def _ask_counts(self, store: AcquireStore, row: FollowedSeries) -> AskCounts | None:
        """A follow's waiting rows counted per outcome of their last search.

        Read from the rows themselves, never from the catalogue: a follow whose catalogue is unknown still says
        what its asks found. A row waiting on a search, or being searched, is counted once, under the outcome of
        its last search; a row no search ended is « not searched », and a verdict outside
        :data:`CONCLUDED_OUTCOMES` is « inconclusive » (the same reading as :meth:`_search_inconclusive`).

        Args:
            store: The open acquire store.
            row: The follow's row.

        Returns:
            The counts, ``None`` when no row waits on a search.
        """
        asked = [
            item for kind in _ROW_KINDS for item in self._rows(store, row, kind) if item.status in OPEN_WANTED_STATUSES
        ]
        waiting = [
            item
            for item in without_covered(asked, store.wanted.ids_with_grab_reason(HOLD_REASONS))
            if item.status in (_WAITING_ON_SEARCH, _BEING_SEARCHED)
        ]
        if not waiting:
            return None
        # The pass stamps a row before its first verdict: until then nothing was searched to the end.
        never = [
            item
            for item in waiting
            if not item.searched or (item.status == _BEING_SEARCHED and item.last_search_outcome is None)
        ]
        searched = [item for item in waiting if item not in never]
        filtered = [item for item in searched if item.last_search_outcome == ALL_FILTERED]
        nothing = [item for item in searched if item.last_search_outcome in NOT_FOUND_OUTCOMES]
        return AskCounts(
            found_nothing=len(nothing),
            all_filtered=len(filtered),
            inconclusive=sum(item.last_search_outcome not in CONCLUDED_OUTCOMES | KEPT_OUTCOMES for item in searched),
            not_searched=len(never),
            found_others=sum(
                item.last_search_outcome in _MET_OTHERS
                or (item.last_search_refusals is not None and item.last_search_refusals.raw > 0)
                for item in nothing
            ),
        )

    def _next_search_at(
        self,
        store: AcquireStore,
        ownership: OwnershipReader,
        row: FollowedSeries,
        card: FollowCard | None,
        coming: Coming = NOTHING_COMING,
    ) -> int | None:
        """When the search pass takes the follow's waiting rows again (:func:`~.facts.next_search_of`).

        Args:
            store: The open acquire store.
            ownership: The library's ownership reader.
            row: The follow's row.
            card: Its card facts.
            coming: What is on its way to the library: no pass searches it again.

        Returns:
            The instant, epoch seconds; ``None`` as described on :attr:`FollowView.next_search_at`.
        """
        arriving = ArrivingRead(store, coming, ownership)
        waiting = [
            item
            for kind in _ROW_KINDS
            for item in self._rows(store, row, kind)
            if item.status == _WAITING_ON_SEARCH and not arriving.holds_back(item)
        ]
        return next_search_of(
            waiting, row, card, cadence=self._cadence, search_fire=self._search_fire, now=self._clock()
        )

    def _status(
        self,
        store: AcquireStore,
        ownership: OwnershipReader,
        row: FollowedSeries,
        card: FollowCard | None,
        awaited: Awaited | None = None,
        coming: Coming = NOTHING_COMING,
    ) -> tuple[str, int | None, int | None, tuple[int, int], str | None]:
        """Derive a follow's card status from the single derivation, with its show counts.

        Args:
            store: The open acquire store.
            ownership: What the library holds.
            row: The follow's row.
            card: Its card facts (the show's production status).
            awaited: A film that is not out yet (row 813); ``None`` otherwise.
            coming: What is on its way to the library.

        Returns:
            ``(status, aired, owned, (on its way, of those only asked), next air date)``; aired, owned and the
            date ``None`` for a film.
        """
        today = self._today()
        if row.kind == "movie":
            films = self._rows(store, row, "movie")
            status, outcome, found = select_wanted_facts(
                (item.id or 0, item.status, item.last_search_outcome, item.last_search_found) for item in films
            )
            if ArrivingRead(store, coming, ownership).holds_back(_film_want(row, films)):
                status = "grabbed"  # added by hand, its journey not ended: it comes, as a release taken does
            said = derive_movie_status(
                active=row.active,
                owned=owned_for(store, ownership, _film_want(row, films)),
                wanted_status=status,
                last_search_outcome=outcome,
                last_search_found=found,
                awaited=awaited is not None,
                checking=coming.awaited_in_plex(row.media_ref, film=True),
            )
            if said == _ACQUIRING_STATUS and coming is not NOTHING_COMING and not coming.brings(row.media_ref):
                said = "pending"  # ITS TORRENT LEFT THE CLIENT: taken, and nothing brings it, as of an episode
            return (
                said,
                None,
                None,
                (0, 0),
                None,
            )
        episodes, _ = episode_states(store, ownership, row, today, coming=coming)
        states = [one.state for one in episodes if one.state != "announced"]
        # AN EPISODE SET ASIDE BY HAND IS NOT AWAITED: it keeps the show neither « à récupérer » nor « non
        # vérifié ». One still in motion (its download in flight) counts until it lands.
        waited = [
            # A download that will never be filed brings nothing: its episode waits, on a person.
            "pending" if one.kept else one.state
            for one in episodes
            if one.state != "announced" and not (one.set_aside and one.state not in _ACQUIRING)
        ]
        ahead = sorted(one.air_date for one in episodes if one.state == "announced" and one.air_date)
        aired = len(states) if states else None
        status = derive_follow_status(
            active=row.active,
            aired_count=aired,
            to_grab_count=waited.count("to_grab") if states else None,
            acquiring_count=sum(1 for one in waited if one in _ACQUIRING) if states else None,
            pending_count=waited.count("pending") if states else None,
            unverified_count=waited.count("unverified") if states else None,
            announced_count=len(ahead),
            series_status=card.series_status if card is not None else None,
            checking=coming.awaited_in_plex(row.media_ref, film=False),
            new_season=row.id is not None
            and season_ahead(
                store.catalogue.followed(row.id, borrow=True).undated_seasons,
                (one.season for one in episodes if one.state != "announced"),
            ),
        )
        return (
            status,
            aired,
            states.count("in_library") if states else None,
            (sum(1 for one in episodes if one.on_its_way), sum(1 for one in episodes if one.only_asked)),
            ahead[0] if ahead else None,
        )

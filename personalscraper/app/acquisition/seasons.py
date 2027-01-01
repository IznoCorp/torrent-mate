"""``SeasonAsk``: a whole season asked by medium, of a follow or as a one-off request (K3 DESIGN § 2.7).

The subject is resolved by the medium's key: a standing follow asks its own season; else a show the
library OWNS (by provider id) gets a ONE-OFF REQUEST (O-2 A): a subject row of scope ``request``, never
listed among the follows and never detected for new episodes, the caller its requester ``via request``;
else ``404 acquisition.not_found``. A standing request is asked again on its own row. A removed row
asked again comes back as a request, of the asked season only: its kept open rows of other seasons,
not yet holding a torrent, are abandoned, or the engine would take them all back (it reads ``active``).
A follow written before requesters existed takes its owner's ask as a requester row, so the
supervisor's target check reads the owner among its requesters.

Everything is written in ONE store transaction (DESIGN § 2.7): the subject, its requesters and their
projection, the season row and its absorptions commit together or not at all.

The season row is written ``trigger = 'manual'`` (SR5) and absorbs the live episode rows of its season,
pointing those already holding a torrent without touching them (SR2 under Q9) — the store's
``absorb_episodes`` does both. An open season row answers ``reused`` and no season is written. A fresh
season, or a subject the write turned on, asks the supervisor for a ``prime`` after the commit, held to that
season's rows: the others keep their own turn, another season is tapped while it is searched, and of the
seasons waiting the one tapped last goes first; a refused or failed ask is logged and answered ``queued: false``,
the season standing.

ONE SEASON IS TAKEN ONCE. Its row closes when its files are filed, while its journey still waits for Plex, and a
screen left open offers it still: written again, the season would be searched and grabbed a second time. An ask of
a season a journey carries answers ``reused``; one of a season the library holds whole answers a count of 0 and no
request. Neither writes anything.

``absorbedCount`` counts the season's AIRED episodes the library does not hold (B-380), from the one
aired catalogue — not the rows absorbed. A show that catalogue never read is refused
``409 acquisition.season_unknown``, a ``reused`` ask included, never answered 0.

A SEASON WITH NO PACK IS TAKEN BY ITS EPISODES ON A PERSON'S WORD ALONE (the operator, 2027-01-01): when its search
read episodes it would take one by one, :meth:`SeasonAsk.take_episodes` turns its request into them, and the engine
never asks that season whole again.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.desired import ProfileOverride, source_criteria_from_json, source_criteria_to_json
from personalscraper.acquire.domain import OPEN_WANTED_STATUSES, FollowedSeries, WantedItem
from personalscraper.acquire.events import (
    AcquisitionChanged,
    SeasonAbsorbedEpisodes,
    SeasonFellBackToEpisodes,
    WantedAbandoned,
    WantedEnqueued,
)
from personalscraper.acquire.season import SeasonRecovery
from personalscraper.acquire.service import fall_back_to_episodes
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.acquisition.completeness import OwnershipReader
from personalscraper.app.acquisition.follow_repository import FollowAmbiguous, FollowRepository
from personalscraper.app.acquisition.follows import account_rights, prime
from personalscraper.app.acquisition.model import AcquisitionKey, Follow, FollowId, Scope
from personalscraper.app.acquisition.refusals import (
    refuse_ambiguous,
    refuse_not_found,
    refuse_not_own,
    refuse_nothing_to_take,
    refuse_paused,
    refuse_season_pack_found,
    refuse_season_unknown,
)
from personalscraper.app.acquisition.removed_downloads import Freed, RemovedDownloads
from personalscraper.app.errors import AppBadRequest, AppNotFound, AppRefusal, RefusalCode
from personalscraper.app.library.listing import held_of, open_reader
from personalscraper.app.supervisor.model import Lane
from personalscraper.app.tunnels.facts import coming_by_itself
from personalscraper.app.tunnels.on_its_way import Coming, brought
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedKind
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.app.library.completeness import CatalogueView
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.core.identity import MediaRef
    from personalscraper.indexer.library_view import LibraryIndex

log = get_logger("app.acquisition.seasons")

__all__ = ["LAST_SEASON", "HeldShow", "IndexedShows", "SeasonAsk", "SeasonAsked"]

#: The episode rows a season ask takes in: the live ones are absorbed, a grabbed one only pointed (SR2).
_TAKEN_IN = frozenset({"pending", "searching", "available", "grabbed"})

#: The open rows a removed subject revived as a request gives up outside its season: those holding no torrent.
_ABANDONED_OUTSIDE = frozenset({"pending", "searching", "available"})

#: The row families a revived request is narrowed over.
_NARROWED_KINDS: tuple[WantedKind, ...] = ("episode", "season")

#: The field a season outside the numbered range is refused on.
_SEASON_FIELD = "season"

#: The last season number asked: it holds the year-numbered seasons, and SQLite binds no unbounded integer.
LAST_SEASON = 9999


def _pack_found(covering: WantedItem) -> bool:
    """Whether a season's request has a pack, found or downloading.

    Args:
        covering: The season's row.

    Returns:
        True once one was found: ``searching`` with that verdict is a grab under way, one with a hash is past it.
    """
    return (
        covering.grabbed_hash is not None
        or covering.status in ("available", "grabbed")
        or covering.last_search_outcome == "available"
    )


@dataclass(frozen=True)
class HeldShow:
    """A show the library holds, as a one-off request needs it.

    Attributes:
        title: Its title.
        year: Its year, ``None`` when unknown.
        ref: Every provider id the library knows it by.
        owned: The pairs the library holds live files of.
        canonical_provider: The provider the library numbers it by.
    """

    title: str
    year: int | None
    ref: MediaRef
    owned: frozenset[tuple[int, int]]
    canonical_provider: str | None = None


class HeldShows(Protocol):
    """What the library holds of a show: a port, so the season ask is tested without an index."""

    def held_show(self, ref: MediaRef) -> HeldShow | None:
        """The show the library holds live files of under the reference, if any.

        Args:
            ref: The medium, by the one id its key names.

        Returns:
            The show, or ``None`` when the library holds no live show under that id.
        """
        ...


class IndexedShows:
    """The library's shows, read through the indexer (``library.db``, never by SQL) and its ownership."""

    def __init__(self, *, index: LibraryIndex, view: CatalogueView) -> None:
        """Hold the index and the catalogue view; nothing is opened yet.

        Args:
            index: The library index.
            view: The aired catalogue crossed with the library (shared, closed by its owner).
        """
        self._index = index
        self._view = view

    def held_show(self, ref: MediaRef) -> HeldShow | None:
        """The show the library holds live files of under the reference, if any.

        Args:
            ref: The medium.

        Returns:
            The show; ``None`` when no live show row holds the id.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        with open_reader(self._index) as reader:
            holders, folders = held_of(reader, ref)
        shows = [row for row in holders if row.kind == "show"]
        live = [row for row in shows if row.item_id in folders]
        if not live:
            return None
        held = live[0]
        held_ref = held.media_ref()
        if held_ref is None:
            return None
        owned: set[tuple[int, int]] = set()
        for row in shows:
            owned |= self._view.owned_pairs(row)
        return HeldShow(
            canonical_provider=held.canonical_provider,
            title=held.title,
            year=held.year,
            ref=held_ref,
            owned=frozenset(owned),
        )


@dataclass(frozen=True)
class SeasonAsked:
    """The answer to a season ask.

    Attributes:
        season: The season asked.
        absorbed_count: Its aired episodes the library does not hold.
        queued: Whether a prime of its subject was asked of the supervisor.
        run_uid: That request's uid, ``None`` when none was asked.
        reused: Whether an open season row answered the ask (nothing written).
    """

    season: int
    absorbed_count: int
    queued: bool
    run_uid: str | None
    reused: bool


def _numbers(pairs: set[tuple[int, int]] | frozenset[tuple[int, int]]) -> frozenset[int]:
    """The episode numbers of one season's pairs.

    Args:
        pairs: ``(season, episode)`` pairs of one season.

    Returns:
        The numbers.
    """
    return frozenset(episode for _, episode in pairs)


class _NothingToTake(Exception):
    """The season is on its way or held whole: raised inside the transaction, so the ask writes nothing."""

    def __init__(self, answer: SeasonAsked) -> None:
        """Hold the answer.

        Args:
            answer: What the ask answers.
        """
        super().__init__(answer)
        self.answer = answer


@dataclass(frozen=True)
class _Subject:
    """The row a season is asked of, and what counts its aired episodes.

    Attributes:
        follow: The follow or request, as written.
        row: Its ``followed_series`` row.
        held: The library's show, for a request (its catalogue counts the aired episodes).
        started: Whether writing the subject turned it on (``active`` false → true).
        abandoned: The medium of each open row given up by reviving the subject for one season.
        joined: Whether the ask added the actor to the requesters of a subject that already had a row.
        unseen: Whether others asked for it and the actor may not see them: it joins what stands, and its answer is
            the one of an ask it opened, which tells it nothing of them (the operator, 2026-12-31).
    """

    follow: Follow
    row: FollowedSeries
    held: HeldShow | None
    started: bool
    abandoned: tuple[MediaRef, ...]
    joined: bool
    unseen: bool = False


@dataclass(frozen=True)
class _Written:
    """What an ask of a season wrote in the queue.

    Attributes:
        season_id: The season row, when it is asked whole.
        absorbed: The episode rows it absorbed.
        episodes: The episodes asked one by one, of a season mostly held.
        coming: Nothing was written, and the season comes by itself: a release brings it, or its search is queued or
            running. Neither written nor coming, its open rows were searched in vain.
    """

    season_id: int | None = None
    absorbed: tuple[int, ...] = ()
    episodes: tuple[int, ...] = ()
    coming: bool = False


class SeasonAsk:
    """Asks a season of a medium, for a signed-in actor."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        open_ownership: Callable[[], OwnershipReader],
        shows: HeldShows,
        app_store: AppStore,
        runs: RunService,
        owner: Callable[[], AccountId],
        bus: EventBus,
        on_its_way: Callable[[], Coming],
        removed: RemovedDownloads | None = None,
        clock: Callable[[], float] = time.time,
        today: Callable[[], date] = date.today,
    ) -> None:
        """Build the service; nothing is opened until a call.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
            open_ownership: Opens the library's ownership reader for one call (closed after it).
            shows: What the library holds of a show.
            app_store: The environment's ``app.db``: the roles in force.
            runs: The supervisor's queue the prime is asked of.
            owner: The account a follow with no requester is the ask of (ruling 9).
            bus: The process's bus, where the queue's moves are published, after the write commits.
            on_its_way: Reads what is on its way to the library, and raises what it cannot read.
            removed: Puts back in the queue a request whose torrent was removed; ``None`` with no torrent client.
            clock: The epoch clock.
            today: Today's date.
        """
        self._on_its_way = on_its_way
        self._removed = removed
        self._open_store = open_store
        self._open_ownership = open_ownership
        self._shows = shows
        self._app_store = app_store
        self._runs = runs
        self._owner = owner
        self._bus = bus
        self._clock = clock
        self._today = today

    @requires("grabSeasonForFollow")
    def ask(self, actor: Actor, key: AcquisitionKey, season: int) -> SeasonAsked:
        """Ask one season of the medium *key* names.

        Args:
            actor: Who asks; needs ``acquisition.pilot.own`` (a follow of its own) or ``.any``.
            key: The show's key.
            season: The season, from 1.

        A season mostly held is asked for the episodes it lacks, never whole. One that others the actor may not see
        ask for already is joined, and answered as an ask it opened.

        Returns:
            The answer: ``reused`` when the season is on its way, or its search is queued or running (primed only
            when the ask turned its subject on); an open season row nothing brings is searched at once; a count of 0
            and no request when the library holds every aired episode of it; else the season written and primed.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``season`` for a season outside 1 to 9999.
            AppNotFound: ``acquisition.not_found`` when no follow, request or owned show answers the key, or a follow
                the actor may not see does.
            AppForbidden: ``acquisition.not_requester`` on a follow the actor neither asked for nor pilots.
            AppConflict: ``follow.ambiguous`` when two rows hold the key; ``follow.paused`` when the follow is
                paused in force, unless the season is on its way;
                ``acquisition.season_unknown`` for a request whose show's episodes nothing lists;
                ``acquisition.still_arriving`` when its removed torrent is in the client again.
            AppUnavailable: ``acquisition.client_silent`` when its torrent was removed and the client does not
                answer now.
        """
        if not 1 <= season <= LAST_SEASON:
            raise AppBadRequest(
                f"A season is numbered from 1 to {LAST_SEASON}.",
                code=RefusalCode.REQUEST_INVALID,
                params={"fields": [_SEASON_FIELD]},
            )
        try:
            return self._ask(actor, key, season)
        except _NothingToTake as nothing:
            log.info("app.seasons.nothing_to_take", season=season, on_its_way=nothing.answer.reused)
            return nothing.answer

    def _ask(self, actor: Actor, key: AcquisitionKey, season: int) -> SeasonAsked:
        """Write the ask and prime it.

        Args:
            actor: Who asks.
            key: The show's key.
            season: The season, in range.

        Returns:
            The answer.

        Raises:
            AppNotFound: See :meth:`ask`.
            AppForbidden: See :meth:`ask`.
            AppConflict: See :meth:`ask`.
            _NothingToTake: The season is on its way or held whole; the transaction is undone.
        """
        now = int(self._clock())
        gone = self._torrents_gone(actor, key, season)
        # BEFORE THE TRANSACTION: it asks the download client, which can wait out a timeout.
        way = self._on_its_way()
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            with store.transaction():
                try:
                    subject = self._subject(store, actor, key, season, now)
                except FollowAmbiguous as exc:
                    raise refuse_ambiguous(key) from exc
                follow_id = subject.follow.id
                # THE PERSON'S NEWER WORD: asking the season whole takes back what was set aside in it, or its
                # row would be written and never claimed (the passes skip a season holding a mark).
                store.set_aside.lift_season(int(follow_id), season)
                listed = self._aired_unowned(store, ownership, subject, season)
                if listed is None:
                    # Raised inside the transaction: the request row it opened is undone with it.
                    raise refuse_season_unknown(key)
                aired, lacking = listed
                absorbed_count = len(lacking)
                freed = self._put_back(store, follow_id, gone, way.refused, season)
                covering = SeasonRecovery(store).covering(follow_id, season)
                started = subject.started
                if covering is None and subject.follow.legacy is not None:
                    # The owner's ask on a follow made before requesters: written, so the prime's target check reads it.
                    owned = subject.follow.with_owner_ask(self._owner())
                    started = FollowRepository(store).save(owned, owned.in_force(account_rights(self._app_store)))
                if covering is None:
                    written = self._write(store, subject, season, aired, lacking, now, way)
                else:
                    written = _Written(coming=coming_by_itself(self._app_store.runs, covering))
                coming = written.coming and not freed
                standing = store.follow.get(int(follow_id))
                if not coming and standing is not None and not standing.active:
                    # NO PASS TAKES A ROW OF A PAUSED FOLLOW, as a search asked of it is refused: nothing is written.
                    raise refuse_paused(key)
                if covering is not None and covering.id is not None:
                    # Theirs from now on, whoever opened it: searched in vain it stays asked, and is not missing.
                    store.wanted.ask_by_person((covering.id,))
                rows = self._to_search(store, follow_id, season)
        self._announce(subject, season, written.season_id, written.absorbed, written.episodes, freed)
        if written.season_id is None and not written.episodes:
            # OPEN ROWS NOTHING BRINGS ARE SEARCHED AT ONCE, the season's or its episodes': searched in vain, or put
            # back in the queue, they were no recovery under way, and « already asked » started nothing.
            log.info("app.seasons.reused", followed_id=follow_id, season=season, started=started, coming=coming)
            run_uid = self._ask_prime(actor, follow_id, rows) if started or not coming else None
            if run_uid is None:
                self._ask_again(actor, follow_id, rows)
            return SeasonAsked(
                season=season,
                absorbed_count=absorbed_count,
                # WHO JOINED UNSEEN WHAT COMES is answered as an ask it opened.
                queued=run_uid is not None or (coming and subject.unseen),
                run_uid=run_uid,
                reused=coming and not subject.unseen,
            )
        log.info(
            "app.seasons.asked",
            followed_id=follow_id,
            season=season,
            season_wanted_id=written.season_id,
            absorbed=len(written.absorbed),
            episodes=len(written.episodes),
            scope=subject.follow.scope.value,
        )
        run_uid = self._ask_prime(actor, follow_id, rows)
        return SeasonAsked(
            season=season, absorbed_count=absorbed_count, queued=run_uid is not None, run_uid=run_uid, reused=False
        )

    @requires("takeSeasonEpisodes")
    def take_episodes(self, actor: Actor, key: AcquisitionKey, season: int) -> SeasonAsked:
        """Turn a season's request that found no pack into its episodes: « Prendre les épisodes ».

        The episodes its last search would take and the others it lacks are each asked on their own row, the season's
        row is closed, and the engine never asks that season whole again: no pack is taken on top of them.

        Args:
            actor: Who asks; whoever may ask the season (:meth:`ask`).
            key: The show's key.
            season: The season, from 1.

        Returns:
            The answer, ``absorbed_count`` the episodes now asked one by one; ``reused`` when they already are.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``season``.
            AppNotFound: See :meth:`ask`.
            AppForbidden: See :meth:`ask`.
            AppConflict: ``acquisition.season_pack_found`` when a pack was found or is downloading;
                ``acquisition.nothing_to_take`` when no request of the season stands, its last search read no
                episode to take, or nothing of it is left; ``follow.paused``; else see :meth:`ask`.
        """
        if not 1 <= season <= LAST_SEASON:
            raise AppBadRequest(
                f"A season is numbered from 1 to {LAST_SEASON}.",
                code=RefusalCode.REQUEST_INVALID,
                params={"fields": [_SEASON_FIELD]},
            )
        now = int(self._clock())
        way = self._on_its_way()
        # Said once it is written: a transaction undone announces nothing.
        announced: list[SeasonFellBackToEpisodes] = []
        held_bus = EventBus()
        held_bus.subscribe(SeasonFellBackToEpisodes, announced.append)
        with closing(self._open_store()) as store, closing(self._open_ownership()) as ownership:
            with store.transaction():
                try:
                    subject = self._subject(store, actor, key, season, now)
                except FollowAmbiguous as exc:
                    raise refuse_ambiguous(key) from exc
                follow_id = subject.follow.id
                standing = store.follow.get(int(follow_id))
                covering = SeasonRecovery(store).covering(follow_id, season)
                if covering is None or covering.id is None:
                    asked = self._episodes_taken_already(store, follow_id, season)
                    if not asked:
                        raise refuse_nothing_to_take(key)
                    return SeasonAsked(season, len(asked), False, None, reused=True)
                if _pack_found(covering):
                    raise refuse_season_pack_found(key)
                lacking = self._left_to_take(store, ownership, key, subject, covering, season, way)
                if standing is not None and not standing.active:
                    raise refuse_paused(key)
                fallback = fall_back_to_episodes(store, covering, now=now, event_bus=held_bus, episodes=lacking)
                if not fallback.claimed:
                    raise refuse_nothing_to_take(key)
                asked = self._episodes_open(store, follow_id, season, lacking)
                store.wanted.ask_by_person([row.id for row in asked if row.id is not None])
                criteria = source_criteria_from_json(covering.criteria_json)
                store.wanted.set_criteria(covering.id, source_criteria_to_json(replace(criteria, by_episodes=True)))
        for event in announced:
            self._bus.emit(event)
        self._bus.emit(AcquisitionChanged(media_ref=subject.row.media_ref))
        log.info("app.seasons.taken_by_episodes", followed_id=follow_id, season=season, episodes=len(asked))
        run_uid = self._ask_prime(actor, follow_id)
        return SeasonAsked(
            season=season, absorbed_count=len(asked), queued=run_uid is not None, run_uid=run_uid, reused=False
        )

    def _left_to_take(
        self,
        store: AcquireStore,
        ownership: OwnershipReader,
        key: AcquisitionKey,
        subject: _Subject,
        covering: WantedItem,
        season: int,
        way: Coming,
    ) -> frozenset[int]:
        """The episodes a season's request with no pack still has to bring.

        Args:
            store: The open store.
            ownership: The library.
            key: The show's key.
            subject: The subject.
            covering: The season's row.
            season: The season.
            way: What is on its way to the library.

        Returns:
            Their numbers, never empty.

        Raises:
            AppConflict: ``acquisition.nothing_to_take`` when its last search read no episode to take, or nothing
                of the season is left.
        """
        refusals = covering.last_search_refusals
        listed = self._aired_unowned(store, ownership, subject, season)
        if refusals is None or refusals.alone is None or listed is None:
            raise refuse_nothing_to_take(key)
        taken = way.taken(subject.row.media_ref)
        lacking = listed[1] - brought(taken, ((season, one) for one in listed[1]))
        if (season, None) in taken or not lacking:
            raise refuse_nothing_to_take(key)
        return lacking

    @staticmethod
    def _episodes_open(
        store: AcquireStore, follow_id: FollowId, season: int, numbers: frozenset[int] | None = None
    ) -> list[WantedItem]:
        """The open episode rows of a season.

        Args:
            store: The open store.
            follow_id: The subject's row.
            season: The season.
            numbers: The episodes to keep; ``None`` for all.

        Returns:
            The rows.
        """
        return [
            row
            for row in store.wanted.list_for_followed(follow_id, kind="episode")
            if row.season == season
            and row.status in OPEN_WANTED_STATUSES
            and (numbers is None or row.episode in numbers)
        ]

    def _episodes_taken_already(self, store: AcquireStore, follow_id: FollowId, season: int) -> list[WantedItem]:
        """The episode rows of a season whose episodes a person took already: a second tap.

        Args:
            store: The open store.
            follow_id: The subject's row.
            season: The season.

        Returns:
            The open episode rows; empty when no one took its episodes, or none is awaited any more.
        """
        taken = any(
            row.season == season and source_criteria_from_json(row.criteria_json).by_episodes
            for row in store.wanted.list_for_followed(follow_id, kind="season")
        )
        return self._episodes_open(store, follow_id, season) if taken else []

    def _write(
        self,
        store: AcquireStore,
        subject: _Subject,
        season: int,
        aired: frozenset[int],
        lacking: frozenset[int],
        now: int,
        way: Coming,
    ) -> _Written:
        """Write what a season no open row covers asks for (inside the transaction).

        Args:
            store: The open store, its transaction open.
            subject: The subject the season is asked of.
            season: The season.
            aired: Its aired episodes.
            lacking: Those the library does not hold.
            now: Epoch seconds of the ask.
            way: What is on its way to the library.

        Returns:
            What was written; nothing when it comes already, or when each episode it lacks was asked before.

        Raises:
            _NothingToTake: See :meth:`_not_coming`.
        """
        mostly_held = 2 * len(lacking) < len(aired)
        lacking, coming = self._not_coming(subject, season, aired, lacking, way)
        if coming:
            return _Written(coming=True)
        if not mostly_held:
            season_id, absorbed = self._write_season(store, subject, season, now)
            return _Written(season_id=season_id, absorbed=absorbed)
        # MOSTLY HELD, IT IS ASKED FOR WHAT IT LACKS ALONE: its pack would download it all again.
        episodes = self._write_episodes(store, subject, season, lacking, now)
        if episodes:
            return _Written(episodes=episodes)
        asked = self._episode_rows(store, subject, season)
        store.wanted.ask_by_person([row.id for one in lacking if (row := asked[one]).id is not None])
        return _Written(coming=all(coming_by_itself(self._app_store.runs, asked[one]) for one in lacking))

    def _not_coming(
        self, subject: _Subject, season: int, aired: frozenset[int], lacking: frozenset[int], way: Coming
    ) -> tuple[frozenset[int], bool]:
        """Leave out of what a season lacks the episodes already on their way to the library.

        THE FIGURES' OWN DERIVATION: a season the screens say on its way is never searched again. What is only
        asked is no release: an open row of the season is :meth:`SeasonRecovery.covering`'s to say.

        Args:
            subject: The subject the season is asked of.
            season: The season.
            aired: Its aired episodes.
            lacking: Those the library does not hold.
            way: What is on its way to the library.

        Returns:
            What nothing brings: one episode is enough to search; and whether all of it comes, for a subject the
            actor joined without seeing it: the join is written, what comes is theirs too. SAID, never read from
            what is lacking: a season whose aired list is empty lacks nothing, on its way or not.

        Raises:
            _NothingToTake: The season is held whole, or on its way and the actor may see it; the ask is undone.
        """
        taken = way.taken(subject.row.media_ref)
        coming = brought(taken, ((season, one) for one in lacking))
        on_its_way = (season, None) in taken or (bool(lacking) and len(coming) == len(lacking))
        if (on_its_way and not subject.unseen) or (aired and not lacking):
            raise _NothingToTake(SeasonAsked(season, len(lacking), False, None, reused=on_its_way))
        return frozenset(one for one in lacking if (season, one) not in coming), on_its_way

    def _torrents_gone(self, actor: Actor, key: AcquisitionKey, season: int) -> frozenset[str]:
        """The torrents of the season that were removed from the client, the client asked again.

        Args:
            actor: Who asks: the client is asked for nobody who may not ask the season.
            key: The show's key.
            season: The season.

        Returns:
            Their hashes; none for a season none was removed of.

        Raises:
            AppUnavailable: See :meth:`ask`.
            AppConflict: See :meth:`ask`.
        """
        if self._removed is None:
            return frozenset()
        with closing(self._open_store()) as store:
            try:
                follow, _ = self._row_of(FollowRepository(store), key)
            except (FollowAmbiguous, AppNotFound):
                return frozenset()  # the ask itself refuses it
        if follow is None:
            return frozenset()  # no row, no torrent
        # A REMOVED FOLLOW IS ANYONE'S TO ASK AGAIN: the ask revives its row, its torrents with it.
        theirs = (
            follow.removed_at is None
            and follow.scope is Scope.FOLLOW
            and not actor.is_requester([one.account_id for one in follow.requesters_or_owner(self._owner())])
        )
        if not theirs:
            return self._removed.absent(key, int(follow.id), season)
        if follow.readable_by(actor, self._owner()):
            return frozenset()  # the ask itself refuses it
        try:
            return self._removed.absent(key, int(follow.id), season)
        except AppRefusal:
            return frozenset()  # it joins what stands, and is told nothing of the torrent somebody unseen holds

    def _put_back(
        self, store: AcquireStore, follow_id: FollowId, gone: frozenset[str], refused: frozenset[str], season: int
    ) -> Freed:
        """Put back in the queue the season's requests whose torrent brings nothing (inside the transaction).

        The screens' own reading: what they no longer count as coming is not « already asked » here.

        Args:
            store: The open store, its transaction open.
            follow_id: The subject's row.
            gone: What :meth:`_torrents_gone` answered.
            refused: The torrents whose complete download will never be filed.
            season: The season.

        Returns:
            What was put back.
        """
        if self._removed is None:
            return Freed()
        return self._removed.requeue(store, int(follow_id), gone, season, refused=refused)

    def _announce(
        self,
        subject: _Subject,
        season: int,
        season_id: int | None,
        absorbed: tuple[int, ...],
        episodes: tuple[int, ...],
        freed: Freed,
    ) -> None:
        """Publish what the committed ask did to the queue.

        Args:
            subject: The subject the season was asked of.
            season: The season.
            season_id: The season row written; ``None`` when an open one was reused.
            absorbed: The episode rows the season row absorbed.
            episodes: The episodes asked one by one, of a season mostly held.
            freed: What was put back in the queue, its torrent gone or never to be filed.
        """
        if self._removed is not None:
            self._removed.tell(freed)
        for media_ref in subject.abandoned:
            self._bus.emit(WantedAbandoned(media_ref=media_ref, reason="narrowed_to_season"))
        for episode in episodes:
            self._bus.emit(
                WantedEnqueued(
                    media_ref=subject.row.media_ref, kind="episode", season=season, episode=episode, trigger="manual"
                )
            )
        if season_id is None:
            # The card is the open row's: nothing is enqueued, only its requesters moved.
            if subject.joined:
                self._bus.emit(AcquisitionChanged(media_ref=subject.row.media_ref))
            return
        media_ref = subject.row.media_ref
        self._bus.emit(
            WantedEnqueued(media_ref=media_ref, kind="season", season=season, episode=None, trigger="manual")
        )
        if absorbed:
            self._bus.emit(
                SeasonAbsorbedEpisodes(
                    season_wanted_id=season_id, media_ref=media_ref, season=season, absorbed_ids=absorbed
                )
            )

    @staticmethod
    def _episode_rows(store: AcquireStore, subject: _Subject, season: int) -> dict[int, WantedItem]:
        """The rows of a season's episodes an ask finds: the open ones, and those given up.

        Args:
            store: The open store.
            subject: The subject the season is asked of.
            season: The season.

        Returns:
            By episode, its row, an open one before one given up.
        """
        found = [
            item
            for item in store.wanted.list_for_followed(subject.follow.id, kind="episode")
            if item.season == season and (item.status in _TAKEN_IN or item.status == "abandoned")
        ]
        found.sort(key=lambda one: one.status in _TAKEN_IN)
        return {item.episode: item for item in found if item.episode is not None}

    def _write_episodes(
        self, store: AcquireStore, subject: _Subject, season: int, lacking: frozenset[int], now: int
    ) -> tuple[int, ...]:
        """Ask the episodes a season mostly held lacks, each on its own row, none twice (inside the transaction).

        Args:
            store: The open store, its transaction open.
            subject: The subject the season is asked of.
            season: The season.
            lacking: Its aired episodes the library does not hold.
            now: Epoch seconds of the ask.

        Returns:
            The episodes asked now; empty when every one of them is asked already.
        """
        rows = self._episode_rows(store, subject, season)
        asked: list[int] = []
        # THEIRS FROM NOW ON, those a follow had opened and those given up included.
        store.wanted.ask_by_person([row.id for one in lacking if (row := rows.get(one)) and row.id is not None])
        for episode in sorted(lacking):
            row = rows.get(episode)
            if row is not None and row.status in _TAKEN_IN:
                continue
            if row is None or row.id is None or not store.wanted.resurrect(row.id, now):
                store.wanted.add(
                    WantedItem(
                        media_ref=subject.row.media_ref,
                        kind="episode",
                        status="pending",
                        enqueued_at=now,
                        followed_id=subject.follow.id,
                        season=season,
                        episode=episode,
                        trigger="manual",
                    )
                )
            asked.append(episode)
        return tuple(asked)

    @staticmethod
    def _write_season(store: AcquireStore, subject: _Subject, season: int, now: int) -> tuple[int, tuple[int, ...]]:
        """Write the season row ``trigger='manual'`` and absorb its live episodes (inside the transaction).

        Args:
            store: The open store, its transaction open.
            subject: The subject the season is asked of.
            season: The season.
            now: Epoch seconds of the ask.

        Returns:
            The season row's id, and the episode rows it absorbed (one holding a torrent is only pointed).
        """
        follow_id = subject.follow.id
        season_id = store.wanted.add(
            WantedItem(
                media_ref=subject.row.media_ref,
                kind="season",
                status="pending",
                enqueued_at=now,
                followed_id=follow_id,
                season=season,
                episode=None,
                trigger="manual",
            )
        )
        siblings = [
            item
            for item in store.wanted.list_for_followed(follow_id, kind="episode")
            if item.id is not None and item.season == season and item.status in _TAKEN_IN
        ]
        # A person asking for the whole season has made the newer choice: a sibling held for a pick is taken too.
        absorbed = store.wanted.absorb_episodes(
            season_id, tuple(item.id for item in siblings if item.id), by_person=True
        )
        return season_id, absorbed

    def _row_of(self, repository: FollowRepository, key: AcquisitionKey) -> tuple[Follow | None, HeldShow | None]:
        """Find the row an ask of *key* is written on: the one reading of it, before and inside the transaction.

        Args:
            repository: The follows.
            key: The show's key.

        Returns:
            The row, a removed one included, ``None`` when the ask will write it; and the library's show, read only
            for a row removed or missing.

        Raises:
            AppNotFound: ``acquisition.not_found`` when nothing answers the key.
            FollowAmbiguous: Two rows hold the key.
        """
        follow = repository.get(key, "show")
        if follow is not None and follow.removed_at is None:
            return follow, None
        held = self._shows.held_show(key.ref())
        if held is None:
            raise refuse_not_found(key)
        if follow is None:
            # The library may know the show by an id the key does not name, which a row holds.
            follow = repository.get(AcquisitionKey.of(held.ref, "show"), "show")
        return follow, held

    def _subject(self, store: AcquireStore, actor: Actor, key: AcquisitionKey, season: int, now: int) -> _Subject:
        """Resolve and write the subject the season is asked of (inside the transaction).

        Args:
            store: The open store, its transaction open.
            actor: Who asks.
            key: The show's key.
            season: The season asked: a removed row revived as a request keeps only its open rows.
            now: Epoch seconds of the ask.

        Returns:
            The subject: a standing follow, unchanged; or a request, the actor among its requesters.

        Raises:
            AppNotFound: ``acquisition.not_found`` when nothing answers the key.
            AppForbidden: ``acquisition.not_requester`` on a follow that is not the actor's.
            FollowAmbiguous: Two rows hold the key.
        """
        owner = self._owner()
        repository = FollowRepository(store)
        follow, held = self._row_of(repository, key)
        started = False
        joined = False
        unseen = False
        abandoned: tuple[MediaRef, ...] = ()
        if follow is not None and follow.removed_at is None and follow.scope is Scope.FOLLOW:
            if not actor.is_requester([one.account_id for one in follow.requesters_or_owner(owner)]):
                return self._joined_unseen(repository, follow, actor, key, now)
            asked = follow
        elif follow is not None:
            revived = follow.removed_at is not None
            unseen = not revived and not follow.readable_by(actor, owner)
            asked = follow.requested_by(actor.account_id, now, owner=owner)
            if revived:
                # The VOSTFR exception and the profile's override belonged to the ask that ended.
                store.follow.set_subtitles_accepted(int(asked.id), False)
                store.follow.set_profile_override(int(asked.id), ProfileOverride())
                # What the ask that ended still held waiting is not this one: found open, it answered « already
                # asked » for a recovery nothing ran.
                ended = store.wanted.abandon_untaken(int(asked.id))
                abandoned = (*(one.media_ref for one in ended), *self._narrow(store, asked.id, season))
            started = repository.save(asked, asked.in_force(account_rights(self._app_store)))
            joined = revived or all(one.account_id != actor.account_id for one in follow.requesters_or_owner(owner))
        else:
            assert held is not None  # no row: the library holds the show
            row_id = store.follow.add(
                FollowedSeries(
                    media_ref=held.ref, title=held.title, added_at=now, active=False, kind="show", year=held.year
                )
            )
            asked = Follow.first_ask(
                FollowId(row_id), AcquisitionKey.of(held.ref, "show"), Scope.REQUEST, actor.account_id, now
            )
            started = repository.save(asked, asked.in_force(account_rights(self._app_store)))
            log.info("app.seasons.request_opened", followed_id=row_id, account_id=actor.account_id)
        row = repository.row(asked.id)
        if row is None:
            raise refuse_not_found(key)
        if asked.scope is Scope.REQUEST and held is None:
            held = self._shows.held_show(key.ref())
        return _Subject(
            follow=asked, row=row, held=held, started=started, abandoned=abandoned, joined=joined, unseen=unseen
        )

    def _joined_unseen(
        self, repository: FollowRepository, follow: Follow, actor: Actor, key: AcquisitionKey, now: int
    ) -> _Subject:
        """Join a follow others asked for and the actor may not see: it asks as though nobody did.

        Args:
            repository: The repository, in the ask's transaction.
            follow: The standing follow.
            actor: Who asks.
            key: The show's key.
            now: Epoch seconds of the ask.

        Returns:
            The follow, the actor among its requesters.

        Raises:
            AppForbidden: ``acquisition.not_requester`` when the actor sees it: joining it is an act of its own.
            AppNotFound: ``acquisition.not_found`` when the library does not hold the show, as when nobody asks for it.
        """
        owner = self._owner()
        if follow.readable_by(actor, owner):
            raise refuse_not_own(key, follow, actor, owner)
        held = self._shows.held_show(key.ref())
        row = repository.row(follow.id)
        if held is None or row is None:
            raise refuse_not_found(key)
        asked = follow.requested_by(actor.account_id, now, owner=owner)
        started = repository.save(asked, asked.in_force(account_rights(self._app_store)))
        return _Subject(follow=asked, row=row, held=held, started=started, abandoned=(), joined=True, unseen=True)

    @staticmethod
    def _narrow(store: AcquireStore, follow_id: FollowId, season: int) -> tuple[MediaRef, ...]:
        """Abandon a revived row's open rows outside the asked season that hold no torrent.

        A removed follow keeps its open rows (§ 2.5) and the engine takes every row of an active
        subject: revived as a one-off request of ONE season (§ 2.7), it would search and grab
        every season again. A row holding a torrent is left to the reconciliation that closes it.

        Args:
            store: The open store, its transaction open.
            follow_id: The revived subject.
            season: The season asked.

        Returns:
            The medium of each row abandoned.
        """
        abandoned: list[MediaRef] = []
        for kind in _NARROWED_KINDS:
            for item in store.wanted.list_for_followed(follow_id, kind=kind):
                if item.id is not None and item.season != season and item.status in _ABANDONED_OUTSIDE:
                    store.wanted.set_status(item.id, "abandoned")
                    abandoned.append(item.media_ref)
        if abandoned:
            log.info("app.seasons.request_narrowed", followed_id=follow_id, season=season, abandoned=len(abandoned))
        return tuple(abandoned)

    def _aired_unowned(
        self, store: AcquireStore, ownership: OwnershipReader, subject: _Subject, season: int
    ) -> tuple[frozenset[int], frozenset[int]] | None:
        """The season's aired episodes, and those of them the library does not hold (B-380).

        Read in the one catalogue: a follow in its own numbering (none listed until the show is read), a
        request in its other id's too while its own was never read.

        Args:
            store: The open store.
            ownership: What the library holds.
            subject: The subject.
            season: The season.

        Returns:
            Both, by number; ``None`` for a request whose show was never read.
        """
        today = self._today()
        request = subject.follow.scope is Scope.REQUEST
        # A request shows a title the library holds, whose catalogue may be under its other id until detected.
        known = store.catalogue.followed(subject.follow.id, borrow=request, today=today)
        if request and known.fetched_at is None:
            return None
        aired = {(one.season, one.episode) for one in known.episodes if one.season == season and one.aired(today)}
        if not aired:
            return frozenset(), frozenset()
        owned = ownership.owned_pairs(subject.row.media_ref)
        if request and subject.held is not None:
            # A show the library holds under two rows: what either holds is held.
            owned |= subject.held.owned
        return _numbers(aired), _numbers(aired - owned)

    @staticmethod
    def _to_search(store: AcquireStore, follow_id: FollowId, season: int) -> tuple[int, ...]:
        """The rows of a season a search has to take: open, and holding no torrent.

        Args:
            store: The open store.
            follow_id: The subject's row.
            season: The season.

        Returns:
            Their ids, sorted.
        """
        return tuple(
            sorted(
                row.id
                for kind in _NARROWED_KINDS
                for row in store.wanted.list_for_followed(follow_id, kind=kind)
                if row.season == season
                and row.status in _ABANDONED_OUTSIDE
                and row.grabbed_hash is None
                and row.id is not None
            )
        )

    def _ask_again(self, actor: Actor, follow_id: FollowId, rows: tuple[int, ...]) -> None:
        """Give a pass still waiting for a tapped season the turn of this last tap.

        Args:
            actor: Who tapped.
            follow_id: The subject.
            rows: The season's rows to search.
        """
        for request in self._app_store.runs.queued(Lane.ACQUISITION):
            if request.holds_rows and request.job.followed_id == follow_id and set(rows) & set(request.job.wanted_ids):
                # Its very rows: the ask joins it, and no pass is added.
                self._ask_prime(actor, follow_id, request.job.wanted_ids)
                return

    def _ask_prime(self, actor: Actor, follow_id: FollowId, rows: tuple[int, ...] | None = None) -> str | None:
        """Ask the supervisor for a prime held to the season tapped; a refusal or a failure is logged.

        THE SEASON TAPPED ALONE: the others keep their own turn. An empty prime would be the whole show's.

        Args:
            actor: Who asked the season.
            follow_id: The subject.
            rows: The season's rows to search; ``None`` for the whole show's prime.

        Returns:
            The request's uid, ``None`` when nothing is to search or the ask failed.
        """
        if rows is not None and not rows:
            return None
        try:
            asked = self._runs.ask_acquisition(actor, prime(follow_id, rows or ()))
        except Exception:  # the season stands whatever the ask does
            log.warning("app.seasons.prime_ask_failed", followed_id=follow_id, exc_info=True)
            return None
        return str(asked.uid)

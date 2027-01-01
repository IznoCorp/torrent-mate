"""A world the follow service and the season ask are tested in: a real acquire store, ``app.db`` and supervisor queue.

Both stores live on the test's ``tmp_path``; the supervisor's :class:`RunService` is the real one, its
target authorised against the acquire store's requesters as in production (``AcquireRequesters``).
The library is a fake: what it holds is set by the test.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Literal

from personalscraper.acquire.cadence import Cadence, CadenceTier
from personalscraper.acquire.domain import FollowedSeries, SeriesCatalog, WantedItem
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account, RemovedAccount, Role
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.acquisition.completeness import FollowCompleteness
from personalscraper.app.acquisition.follows import FollowService, account_rights
from personalscraper.app.acquisition.held_films import HeldFilm
from personalscraper.app.acquisition.model import TorrentsReading
from personalscraper.app.acquisition.removed_downloads import RemovedDownloads
from personalscraper.app.acquisition.seasons import HeldShow, SeasonAsk
from personalscraper.app.errors import AppUnavailable, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import JobKind, RunKind, Settlement
from personalscraper.app.supervisor.requesters import AcquireRequesters
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.tunnels.facts import (
    AcquireFacts,
    held_searches_under_way,
    queued_follow_passes,
    searches_under_way,
    takes_under_way,
)
from personalscraper.app.tunnels.filed_index import index_owed
from personalscraper.app.tunnels.film_ending import FilmJourneys
from personalscraper.app.tunnels.on_its_way import OnItsWay
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.ownership import LiveTitles
from tests._aired import seed_aired

NO_CEILING = InstanceCeiling(forbidden=frozenset(), read_only=False)
READ_ONLY = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)
TODAY = date(2026, 11, 23)
NOW = 1_800_000_000

#: The search pass's policy in these tests: an hour apart while the row is under a day old, then a day apart.
CADENCE = Cadence(tiers=(CadenceTier(86_400, 3_600), CadenceTier(86_400 * 30, 86_400)), cutoff_s=86_400 * 30)

OWNER = AccountId("account-owner")
ALICE = AccountId("account-alice")
BOB = AccountId("account-bob")
CAROL = AccountId("account-carol")
DAVE = AccountId("account-dave")
ERIN = AccountId("account-erin")
FRANK = AccountId("account-frank")
GRACE = AccountId("account-grace")
HEIDI = AccountId("account-heidi")
IVAN = AccountId("account-ivan")

#: What an ordinary member's role holds: ask, follow, pilot its own, set its own quality and pause.
MEMBER_RIGHTS = frozenset(
    {
        Right.ACQUISITION_REQUEST,
        Right.ACQUISITION_FOLLOW,
        Right.ACQUISITION_PILOT_OWN,
        Right.ACQUISITION_QUALITY_OWN,
        Right.ACQUISITION_PAUSE_OWN,
    }
)
MEMBER = RoleId("role-member")
#: A member who also reads every follow.
SEER = RoleId("role-seer")
#: A member who pilots every acquisition, without reading the others' follows.
PILOT = RoleId("role-pilot")
#: A role that may reassign, and pilots every acquisition (the primes a reassign asks are its).
MANAGER = RoleId("role-manager")
#: A member who may follow and restore, but not ask for a medium (no ``acquisition.request``).
WATCHER = RoleId("role-watcher")
#: A member who may ask for a medium, but state and keep no follow of a kind (no ``acquisition.follow``).
ASKER = RoleId("role-asker")
#: A member who may also delete from the library: a replacement replaces the copy held (row 1012).
LIBRARIAN = RoleId("role-librarian")
#: A member who does not choose its own quality (no ``acquisition.quality.own``).
GUEST = RoleId("role-guest")

ROLES: dict[RoleId, frozenset[Right]] = {
    MEMBER: MEMBER_RIGHTS,
    SEER: MEMBER_RIGHTS | {Right.ACQUISITION_SEE_OTHERS},
    PILOT: MEMBER_RIGHTS | {Right.ACQUISITION_PILOT_ANY},
    MANAGER: MEMBER_RIGHTS | {Right.ACQUISITION_REASSIGN, Right.ACQUISITION_PILOT_ANY},
    WATCHER: MEMBER_RIGHTS - {Right.ACQUISITION_REQUEST},
    ASKER: MEMBER_RIGHTS - {Right.ACQUISITION_FOLLOW},
    LIBRARIAN: MEMBER_RIGHTS | {Right.LIBRARY_DELETE},
    GUEST: MEMBER_RIGHTS - {Right.ACQUISITION_QUALITY_OWN},
}
ACCOUNTS: dict[AccountId, RoleId] = {
    ALICE: MEMBER,
    BOB: MEMBER,
    CAROL: PILOT,
    DAVE: SEER,
    ERIN: MANAGER,
    FRANK: WATCHER,
    GRACE: LIBRARIAN,
    HEIDI: LIBRARIAN,
    IVAN: GUEST,
}

#: The system actor, the owner's: who primes a follow a re-projection turns on.
SYSTEM = Actor.system(NO_CEILING, account_id=OWNER, name="owner")


@dataclass(frozen=True)
class _AnyTitle(LiveTitles):
    """The titles held, a whole kind of them at once when the test says so.

    Attributes:
        movies: Whether every film is held.
        shows: Whether every show is.
    """

    movies: bool = False
    shows: bool = False

    def holds(self, kind: str, ref: MediaRef) -> bool:
        """Whether a title is held.

        Args:
            kind: ``"movie"`` or ``"show"``.
            ref: Its ids.

        Returns:
            ``True`` when its kind is held whole, or one of its ids is.
        """
        return (self.movies if kind == "movie" else self.shows) or super().holds(kind, ref)


@dataclass
class FakeOwnership:
    """The library's ownership, as the test sets it.

    Attributes:
        pairs: The ``(season, episode)`` pairs held, for any show.
        movies: Whether a film is held.
        unknown: Why the library cannot say what it holds, ``None`` when it can.
        held_ids: The ``(kind, provider, id)`` held, when the test tells titles apart.
    """

    pairs: set[tuple[int, int]] = field(default_factory=set)
    movies: bool = False
    unknown: str | None = None
    held_ids: set[tuple[str, str, str]] = field(default_factory=set)

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Whether a work is held.

        Args:
            media_ref: Ignored.
            kind: The work's kind.
            season: The episode's season.
            episode: The episode's number.

        Returns:
            The movie flag, or the episode's pair among those held.
        """
        return self.movies if kind == "movie" else (season, episode) in self.pairs

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        """The pairs held.

        Args:
            media_ref: Ignored.

        Returns:
            A copy of the held pairs.
        """
        return set(self.pairs)

    def why_unknown(self) -> str | None:
        """Why the library cannot answer.

        Returns:
            What the test says.
        """
        return self.unknown

    def live_titles(self) -> LiveTitles:
        """Every title held: the ids the test names, or any film (``movies``) and any show (``pairs``).

        Returns:
            The titles.
        """
        return _AnyTitle(frozenset(self.held_ids), self.unknown, movies=self.movies, shows=bool(self.pairs))

    def close(self) -> None:
        """Nothing to release."""


@dataclass
class FakeShows:
    """The library's shows, as the test sets them.

    Attributes:
        shows: The held show per id text of the key that finds it.
    """

    shows: dict[str, HeldShow] = field(default_factory=dict)

    def held_show(self, ref: MediaRef) -> HeldShow | None:
        """The show held under the ref's one id.

        Args:
            ref: The medium.

        Returns:
            The show, or ``None``.
        """
        return next((show for key, show in self.shows.items() if key in _ids(ref)), None)


@dataclass
class FakeHeldFilms:
    """The films the library holds, as the test sets them (row 1012).

    Attributes:
        films: The held film per id text of the key that finds it.
        unreadable: ``library.db`` cannot be read: every call refuses ``library.unavailable``.
    """

    films: dict[str, HeldFilm] = field(default_factory=dict)
    unreadable: bool = False

    def held(self, ref: MediaRef) -> HeldFilm | None:
        """The film held under the ref's one id.

        Args:
            ref: The medium.

        Returns:
            The film, or ``None``.

        Raises:
            AppUnavailable: ``library.unavailable`` when the test made the library unreadable.
        """
        if self.unreadable:
            raise AppUnavailable("The library index cannot be read.", code=RefusalCode.LIBRARY_UNAVAILABLE)
        return next((film for key, film in self.films.items() if key in _ids(ref)), None)


def _ids(ref: MediaRef) -> set[str]:
    """The ref's ids as ``provider:id`` texts.

    Args:
        ref: The ref.

    Returns:
        The texts.
    """
    texts = set()
    if ref.tvdb_id is not None:
        texts.add(f"tvdb:{ref.tvdb_id}")
    if ref.tmdb_id is not None:
        texts.add(f"tmdb:{ref.tmdb_id}")
    if ref.imdb_id is not None:
        texts.add(f"imdb:{ref.imdb_id}")
    return texts


def actor(account: AccountId, *, ceiling: InstanceCeiling = NO_CEILING, role: RoleId | None = None) -> Actor:
    """The actor of a seeded account, its role's rights as the roster holds them.

    Args:
        account: The account.
        ceiling: The instance's ceiling.
        role: The role it acts with, when not its seeded one (the owner, whose seeded role is Admin).

    Returns:
        The actor.
    """
    role = role if role is not None else ACCOUNTS[account]
    return Actor(
        account_id=account,
        name=account.removeprefix("account-"),
        role_id=role,
        role_kind=RoleKind.ORDINARY,
        role_rights=ROLES[role],
        ceiling=ceiling,
    )


class FollowWorld:
    """The stores, the queue and the services of one test."""

    def __init__(self, tmp_path: Path) -> None:
        """Build the stores, seed the roster, build the services.

        Args:
            tmp_path: The test's temporary directory.
        """
        self.acquire_db = tmp_path / "acquire.db"
        self.store: ConcreteAcquireStore = self.open_store()
        self.app_store = AppStore(tmp_path / "app.db")
        for role_id, rights in ROLES.items():
            self.app_store.roles.insert_role(
                Role(id=role_id, name=role_id, kind=RoleKind.ORDINARY, rights=rights), now=1.0
            )
        for account, role_id in ACCOUNTS.items():
            self.app_store.accounts.insert_account(_account(account, role_id))
        self.app_store.accounts.insert_account(_account(OWNER, RoleId("admin")))
        self.clock = float(NOW)
        self.ownership = FakeOwnership()
        self.shows = FakeShows()
        self.held_films = FakeHeldFilms()
        self.runs = RunService(
            store=self.app_store,
            data_dir=tmp_path,
            clock=lambda: self.clock,
            requesters=AcquireRequesters(self.acquire_db),
        )
        self.bus = EventBus()
        #: The hashes whose complete download the arrival watch will never take, and each read asked of the client.
        self.never_taken: set[str] = set()
        #: The torrents the client no longer holds, those of them a journey files, and whether it answers at all.
        self.gone: set[str] = set()
        self.carried: set[str] = set()
        self.client_silent = False
        self.asked_of_client: list[set[str]] = []
        #: When the torrents of each of those reads were grabbed, where the reader was told.
        self.asked_since: list[dict[str, int]] = []
        #: The search pass a due time is served by, as the scheduler fires it; the due time itself by default.
        self.search_fire: Callable[[float], int | None] = int
        #: What the provider answers of a show asked for now: nothing by default.
        self.read_show: Callable[[MediaRef, str, date], SeriesCatalog | None] = lambda ref, title, today: None
        facts = AcquireFacts(
            open_store=self.open_store,
            name_of=lambda account: (str(account), False),
            owner=lambda: OWNER,
            queued_follows=lambda: queued_follow_passes(self.app_store.runs),
            searches=lambda: searches_under_way(self.app_store.runs),
            searched_rows=lambda: held_searches_under_way(self.app_store.runs),
            takes=lambda: takes_under_way(self.app_store.runs),
            holds=lambda: account_rights(self.app_store),
        )
        self.facts = facts
        self.on_its_way = OnItsWay(
            app_db=tmp_path / "app.db",
            acquire_db=self.acquire_db,
            asked=lambda: facts.asked(),
            unindexed=lambda: index_owed(tmp_path),
            never_filed=lambda torrents: self.never_filed(torrents),
        )
        #: Of the torrents taken, those whose complete download will never be filed: none by default.
        self.never_filed: Callable[[Mapping[str, int | None]], Collection[str]] = lambda torrents: ()
        self.follows = FollowService(
            never_taken=self._never_taken,
            open_store=self.open_store,
            open_ownership=lambda: self.ownership,
            app_store=self.app_store,
            runs=self.runs,
            owner=lambda: OWNER,
            system=lambda: SYSTEM,
            bus=self.bus,
            clock=lambda: self.clock,
            today=lambda: TODAY,
            cadence=CADENCE,
            search_fire=lambda due: self.search_fire(due),
            held_films=self.held_films,
            shows=self.shows,
            journeys=FilmJourneys(tmp_path / "app.db"),
            on_its_way=self.on_its_way.read,
            read_show=lambda ref, title, today: self.read_show(ref, title, today),
        )
        self.removed = RemovedDownloads(
            open_store=self.open_store,
            listed=self._listed,
            journeyed=lambda info_hash: self.app_store.tunnels.by_hash(info_hash) is not None,
            bus=self.bus,
            clock=lambda: self.clock,
        )
        self.seasons = SeasonAsk(
            open_store=self.open_store,
            open_ownership=lambda: self.ownership,
            shows=self.shows,
            app_store=self.app_store,
            runs=self.runs,
            owner=lambda: OWNER,
            bus=self.bus,
            on_its_way=self.on_its_way.taken_now,
            removed=self.removed,
            clock=lambda: self.clock,
            today=lambda: TODAY,
        )
        self.completeness = FollowCompleteness(
            open_store=self.open_store,
            open_ownership=lambda: self.ownership,
            owner=lambda: OWNER,
            today=lambda: TODAY,
            on_its_way=self.on_its_way.read,
        )

    def delete_account(self, account: AccountId) -> None:
        """Delete an account as « Comptes » does.

        Args:
            account: The account.
        """
        row = self.app_store.accounts.account(account)
        assert row is not None
        role = self.app_store.roles.role(row.role_id)
        assert role is not None
        with self.app_store.immediate():
            self.app_store.accounts.delete_account(RemovedAccount.of(row, role), now=2.0)

    def _listed(self, hashes: Collection[str]) -> dict[str, object]:
        """The torrents the client holds among those asked.

        Args:
            hashes: The hashes asked, recorded.

        Returns:
            All but the ``gone`` ones.

        Raises:
            ApiError: While ``client_silent``.
        """
        self.asked_of_client.append(set(hashes))
        if self.client_silent:
            raise ApiError(provider="torrent", http_status=0, message="silent")
        return {one: object() for one in hashes if one not in self.gone}

    def _never_taken(self, hashes: Collection[str], grabbed_at: Mapping[str, int] | None = None) -> TorrentsReading:
        """What the arrival watch will never take, and what the client no longer holds (the port's double).

        Args:
            hashes: The hashes asked.
            grabbed_at: When each was grabbed, recorded beside the ask.

        Returns:
            Those among ``never_taken`` and ``gone``; no answer while ``client_silent``.
        """
        self.asked_since.append(dict(grabbed_at or {}))
        self.asked_of_client.append(set(hashes))
        if self.client_silent:
            return TorrentsReading(answered=False)
        asked = set(hashes)
        return TorrentsReading(
            never_taken=frozenset(asked & self.never_taken),
            absent=frozenset(asked & self.gone),
            gone=frozenset((asked & self.gone) - self.carried),
        )

    def grabbed(self, wanted_id: int, info_hash: str) -> None:
        """Write the torrent a wanted row holds.

        Args:
            wanted_id: The row.
            info_hash: Its torrent's hash.
        """
        with closing(sqlite3.connect(self.acquire_db)) as conn, conn:
            conn.execute("UPDATE wanted SET grabbed_hash = ? WHERE id = ?", (info_hash, wanted_id))

    def open_store(self) -> ConcreteAcquireStore:
        """Open the acquire store (a fresh handle per call, as production's).

        Returns:
            The store.
        """
        return build_acquire_store(AcquireConfig(db_path=self.acquire_db))

    def close(self) -> None:
        """Close the stores."""
        self.store.close()
        self.app_store.close()

    def legacy_follow(self, ref: MediaRef, *, kind: Literal["show", "movie"] = "show", title: str = "Show") -> int:
        """A follow written before requesters existed (v0's create).

        Args:
            ref: Its ids.
            kind: Its kind.
            title: Its title.

        Returns:
            Its row.
        """
        return self.store.follow.add(FollowedSeries(media_ref=ref, title=title, added_at=100, kind=kind))

    def row(self, followed_id: int) -> FollowedSeries:
        """Read a follow's row.

        Args:
            followed_id: The row.

        Returns:
            The row.
        """
        found = self.store.follow.get(followed_id)
        assert found is not None
        return found

    def requesters(self, followed_id: int) -> dict[str, tuple[str, int | None, bool]]:
        """A follow's stored requesters.

        Args:
            followed_id: The row.

        Returns:
            ``account → (via, floor, paused)``.
        """
        return {one.account_id: (one.via, one.floor, one.paused) for one in self.store.requesters.list_for(followed_id)}

    def profile_floor(self, followed_id: int) -> int | None:
        """The ``min_resolution`` the projection wrote on a follow's row.

        Args:
            followed_id: The row.

        Returns:
            The floor, ``None`` when none.
        """
        profile = self.row(followed_id).quality_profile_json
        return None if profile is None else json.loads(profile).get("min_resolution")

    def primes(self) -> list[int | None]:
        """The follows a prime is queued for, in the order asked.

        Returns:
            Their rows.
        """
        view = self.runs.queue_view()
        return [
            request.job.followed_id
            for request in view.acquisition_queued
            if request.kind is RunKind.ACQUISITION and request.job.kind is JobKind.PRIME
        ]

    def settle_all(self) -> None:
        """Settle every queued acquisition request, as a worker would once done."""
        for request in self.runs.queue_view().acquisition_queued:
            request.admit(None, self.clock)
            request.settle(Settlement.SUCCESS, self.clock)
            with self.app_store.immediate():
                self.app_store.runs.save(request)

    def season_row(self, followed_id: int, season: int, status: str = "pending") -> int:
        """Write one season row of a follow, as the engine's season rule would.

        Args:
            followed_id: The follow.
            season: Its season.
            status: Its status.

        Returns:
            Its row.
        """
        return self.store.wanted.add(
            WantedItem(
                media_ref=self.row(followed_id).media_ref,
                kind="season",
                status=status,  # type: ignore[arg-type]
                enqueued_at=NOW - 10,
                followed_id=followed_id,
                season=season,
                episode=None,
                trigger="automatic",
            )
        )

    def searched_row(
        self,
        followed_id: int,
        season: int,
        *,
        last_search_at: int | None,
        status: str = "pending",
        outcome: str | None = None,
        outage_streak: int = 0,
    ) -> int:
        """Write one season row a search pass already visited, enqueued five days before ``NOW``.

        Args:
            followed_id: The follow.
            season: Its season.
            last_search_at: When it was last searched; ``None`` for a row the pass never took.
            status: Its status.
            outcome: The named verdict of its last search, ``None`` for none.
            outage_streak: How many searches in a row an outage ended.

        Returns:
            Its row.
        """
        return self.store.wanted.add(
            WantedItem(
                media_ref=self.row(followed_id).media_ref,
                kind="season",
                status=status,  # type: ignore[arg-type]
                enqueued_at=NOW - 5 * 86_400,
                last_search_at=last_search_at,
                last_search_outcome=outcome,
                outage_streak=outage_streak,
                followed_id=followed_id,
                season=season,
                episode=None,
                trigger="automatic",
            )
        )

    def attempts(self, wanted_id: int, count: int) -> None:
        """Write how many searches a wanted row was given.

        Args:
            wanted_id: The row.
            count: Its attempts.
        """
        with closing(sqlite3.connect(self.acquire_db)) as conn, conn:
            conn.execute("UPDATE wanted SET attempts = ? WHERE id = ?", (count, wanted_id))

    def status(self, wanted_id: int) -> str:
        """A wanted row's status.

        Args:
            wanted_id: The row.

        Returns:
            Its status.
        """
        found = self.store.wanted.get(wanted_id)
        assert found is not None
        return found.status

    def episode(self, followed_id: int, season: int, number: int, status: str) -> int:
        """Write one episode row of a follow; a ``grabbed`` one holds a torrent.

        Args:
            followed_id: The follow.
            season: Its season.
            number: Its number.
            status: Its status.

        Returns:
            Its row.
        """
        row_id = self.store.wanted.add(
            WantedItem(
                media_ref=self.row(followed_id).media_ref,
                kind="episode",
                status="pending" if status == "grabbed" else status,  # type: ignore[arg-type]
                enqueued_at=NOW - 10,
                followed_id=followed_id,
                season=season,
                episode=number,
            )
        )
        if status == "grabbed":
            self.store.wanted.mark_grabbed(row_id, f"{row_id:040x}")
        return row_id

    def aired(self, followed_id: int, pairs: Iterable[tuple[int, int, str]]) -> None:
        """Cache a follow's aired episodes.

        Args:
            followed_id: The follow.
            pairs: ``(season, episode, ISO air date)`` each.
        """
        seed_aired(
            self.store, followed_id, [(season, number, None, day) for season, number, day in pairs], now=NOW - 100
        )


def _account(account: AccountId, role_id: RoleId) -> Account:
    """An account row.

    Args:
        account: Its key.
        role_id: Its role.

    Returns:
        The row.
    """
    return Account(
        id=account,
        name=account.removeprefix("account-").title(),
        email=f"{account}@example.org",
        avatar="",
        role_id=role_id,
        password_hash=None,
        created_at=1.0,
        updated_at=1.0,
    )

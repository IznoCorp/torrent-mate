"""Several acquisitions that advance together, written as the engine leaves them, and told as it tells them.

Two seasons of one show, a film and an episode: the follows and the requests in ``acquire.db``, the journeys in
``app.db``, the downloads in a client this lane holds, the files in ``library.db``. Each move writes the store its
engine step writes, then emits that step's event: the server streams it to every page, over its own relay.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Collection, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal

from personalscraper.acquire.domain import FollowedSeries, FollowRequester, WantedItem
from personalscraper.acquire.events import AcquisitionChanged, GrabSucceeded, WantedEnqueued
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.composition import build_app_services
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.events import TunnelBlocked, TunnelDone, TunnelProgressed, TunnelResumed, identity_of
from personalscraper.app.tunnels.model import BlockReason, Resumes, Rung, Tunnel, TunnelId, TunnelKind, TunnelState
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.i18n import Language
from personalscraper.indexer.events import LibraryScanCompleted
from personalscraper.subscribers.redis_stream import build_redis_publisher
from tests._aired import seed_aired, seed_status
from tests.unit.app.library.world import FixtureIndex

#: A member of the household: what they ask for is theirs, and what others ask for is not shown to them.
MEMBER_RIGHTS: Final = frozenset(
    {
        Right.LIBRARY_READ,
        Right.ACQUISITION_REQUEST,
        Right.ACQUISITION_FOLLOW,
        Right.ACQUISITION_PILOT_OWN,
        Right.ACQUISITION_QUALITY_OWN,
        Right.ACQUISITION_TODO_VIEW,
    }
)

Kind = Literal["movie", "episode", "season"]


class Stage(StrEnum):
    """How far an acquisition is, as the stores say it."""

    ASKED = "asked"
    TAKEN = "taken"
    IDENTIFIED = "identified"
    FAILED = "failed"
    CHECKED = "checked"
    DONE = "done"


class Downloads:
    """The download client: each torrent and how far it is."""

    def __init__(self) -> None:
        """Hold nothing."""
        self.progress: dict[str, float] = {}

    def _item(self, info_hash: str) -> TorrentItem:
        """One torrent, as the client lists it."""
        progress = self.progress[info_hash]
        return TorrentItem(
            hash=info_hash,
            name=f"Release.{info_hash[:4]}",
            size_bytes=4_096,
            progress=progress,
            state="uploading" if progress >= 1 else "downloading",
            tags=[],
            added_on=datetime.fromtimestamp(time.time() - 600, tz=UTC),
            completion_on=int(time.time()) if progress >= 1 else None,
        )

    def get_by_hashes(self, hashes: Collection[str]) -> list[TorrentItem]:
        """Answer the torrents held among some hashes."""
        return [self._item(one.lower()) for one in hashes if one.lower() in self.progress]

    def get_completed(self) -> list[TorrentItem]:
        """List what is complete."""
        return [self._item(one) for one, progress in self.progress.items() if progress >= 1]

    def get_all_hashes(self) -> set[str]:
        """List every hash."""
        return set(self.progress)


@dataclass
class Wanted:
    """One acquisition of the play.

    Attributes:
        title: The medium's title.
        ref: Its identity.
        kind: What is asked.
        season: Its season, if any.
        episode: Its episode, if any.
        info_hash: Its torrent's.
        row: Its ``wanted`` row, once asked.
        follow: Its follow, once asked.
    """

    title: str
    ref: MediaRef
    kind: Kind
    season: int | None = None
    episode: int | None = None
    info_hash: str = ""
    row: int = 0
    follow: int = 0

    @property
    def journey(self) -> str:
        """Its journey's id."""
        return f"tunnel-{self.info_hash[:4]}"


@dataclass
class Several:
    """The stores and the stream the play writes.

    Attributes:
        config: The server's configuration.
        downloads: The client.
        bus: What the server's relay streams.
        accounts: The Admin's id and the member's.
    """

    config: Config
    downloads: Downloads
    bus: EventBus
    accounts: dict[str, AccountId] = field(default_factory=dict)
    chosen: dict[str, int] = field(default_factory=dict)
    start: int = field(default_factory=lambda: int(time.time()) - 600)

    def now(self) -> int:
        """Say when the next step happens: ten seconds after the last, all in the ten minutes before the play."""
        self.start += 10
        return self.start

    @contextmanager
    def acquire(self) -> Iterator[ConcreteAcquireStore]:
        """Open ``acquire.db`` for one write."""
        with closing(build_acquire_store(self.config.acquire)) as store:
            yield store

    @contextmanager
    def app(self) -> Iterator[AppStore]:
        """Open ``app.db`` for one write."""
        with closing(AppStore(self.config.app_db_path)) as store:
            yield store

    @contextmanager
    def library(self) -> Iterator[FixtureIndex]:
        """Open ``library.db`` for one write."""
        assert self.config.indexer.db_path is not None
        index = FixtureIndex.__new__(FixtureIndex)
        index.path = Path(self.config.indexer.db_path)
        index.conn = sqlite3.connect(str(index.path), isolation_level=None)
        index._created = 1_800_000_000
        with closing(index.conn):
            yield index

    def tell(self, event: Event) -> None:
        """Emit an event, as the step that has just been written does."""
        self.bus.emit(event)

    # ── what the stores say ──────────────────────────────────────────────────

    def stage(self, one: Wanted) -> Stage:
        """Say how far an acquisition is, by its row and its journey."""
        with self.app() as store:
            tunnel = store.tunnels.get(TunnelId(one.journey))
        if tunnel is not None:
            if tunnel.state is TunnelState.DONE:
                return Stage.DONE
            if tunnel.state is TunnelState.BLOCKED:
                return Stage.FAILED
            return Stage.CHECKED if tunnel.rung is Rung.PLEX else Stage.IDENTIFIED
        with self.acquire() as store:
            row = store.wanted.get(one.row)
        assert row is not None
        return Stage.TAKEN if row.status == "grabbed" else Stage.ASKED

    def asked_by(self, one: Wanted) -> set[str]:
        """Say who asks for an acquisition: « admin », « member » or both."""
        with self.acquire() as store:
            ids = {asker.account_id for asker in store.requesters.list_for(one.follow)}
        return {name for name, account in self.accounts.items() if account in ids}

    def held(self, one: Wanted) -> int:
        """Count the files the library holds of an acquisition's medium."""
        provider, value = ("tmdb", one.ref.tmdb_id) if one.kind == "movie" else ("tvdb", one.ref.tvdb_id)
        with self.library() as index:
            found = index.conn.execute(
                "SELECT COUNT(DISTINCT f.id) FROM media_file f JOIN media_release r ON r.id = f.release_id "
                "LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id "
                "JOIN media_item i ON i.id = COALESCE(r.item_id, s.item_id) "
                f"WHERE json_extract(i.external_ids_json, '$.{provider}.series_id') = ?",  # noqa: S608
                (str(value),),
            ).fetchone()
        return int(found[0])

    # ── who ──────────────────────────────────────────────────────────────────

    def member(self) -> str:
        """Create the member's account and open it a session.

        Returns:
            The session's token.
        """
        services = build_app_services(self.config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
        try:
            owner = services.credentials.owner_account_id()
            assert owner is not None
            self.accounts = {"admin": owner, "member": AccountId("member")}
            with self.app() as store:
                store.roles.insert_role(
                    Role(id=RoleId("role-member"), name="Member", kind=RoleKind.ORDINARY, rights=MEMBER_RIGHTS), now=1.0
                )
                store.accounts.insert_account(
                    Account(
                        id=AccountId("member"),
                        name="Member",
                        email="member@example.org",
                        avatar="",
                        role_id=RoleId("role-member"),
                        password_hash=None,
                        created_at=1.0,
                        updated_at=1.0,
                        language=Language.EN,
                    )
                )
            return services.credentials.open_proven_session(AccountId("member"), user_agent="app-e2e").session_token
        finally:
            services.close()

    # ── the steps ────────────────────────────────────────────────────────────

    def asked(self, one: Wanted, who: str, aired: dict[int, int]) -> None:
        """Follow the medium for somebody, where nobody does, and ask for it.

        Args:
            one: The acquisition.
            who: « admin » or « member ».
            aired: For a show, how many episodes each season aired.
        """
        now = self.now()
        with self.acquire() as store:
            kind: Literal["movie", "show"] = "movie" if one.kind == "movie" else "show"
            held = store.follow.find_by_ref(one.ref, kind=kind)
            if held is None or held.id is None:
                one.follow = store.follow.add(
                    FollowedSeries(media_ref=one.ref, title=one.title, added_at=now - 900, kind=kind)
                )
                self._requesters(store, one.follow, [who])
                if aired:
                    seed_status(store, one.follow, "Continuing")
                    rows = [
                        (season, number, f"Part {number}", "2024-01-01")
                        for season, count in aired.items()
                        for number in range(1, count + 1)
                    ]
                    seed_aired(store, one.follow, rows, now=now)
            else:
                one.follow = held.id
            one.row = store.wanted.add(
                WantedItem(
                    media_ref=one.ref,
                    kind=one.kind,
                    status="pending",
                    enqueued_at=now - 600,
                    followed_id=one.follow,
                    season=one.season,
                    episode=one.episode,
                    trigger="manual",
                )
            )
        self.tell(WantedEnqueued(media_ref=one.ref, kind=one.kind, season=one.season, episode=one.episode))

    def _requesters(self, store: ConcreteAcquireStore, follow: int, who: list[str]) -> None:
        """Write who follows a medium."""
        asks = [
            FollowRequester(follow, self.accounts[name], via="follow", floor=None, paused=False, since=self.start - 900)
            for name in who
        ]
        store.requesters.save_follow(follow, asks, removed_at=None, min_resolution=None, active=True, scope="follow")

    def joined(self, one: Wanted) -> None:
        """The member follows what the Admin does."""
        with self.acquire() as store:
            self._requesters(store, one.follow, ["admin", "member"])
        self.tell(AcquisitionChanged(media_ref=one.ref))

    def taken(self, one: Wanted, progress: float) -> None:
        """A release is taken: its torrent is in the client."""
        self.downloads.progress[one.info_hash] = progress
        with self.acquire() as store:
            assert store.wanted.claim_for_search(one.row, self.now())
            self.chosen[one.info_hash] = self.now()
            assert store.wanted.mark_grabbed(one.row, one.info_hash)
        self.tell(
            GrabSucceeded(media_ref=one.ref, info_hash=one.info_hash, source_tracker="c411", category=None, tags=())
        )

    def _save(self, tunnel: Tunnel) -> None:
        """Write a journey."""
        with self.app() as store:
            store.tunnels.save(tunnel)

    def _journey(self, one: Wanted) -> Tunnel:
        """Read a journey back."""
        with self.app() as store:
            found = store.tunnels.get(TunnelId(one.journey))
        assert found is not None
        return found

    def arrived(self, one: Wanted) -> None:
        """Its download is complete, and its journey opens at the scrape."""
        now = self.now()
        self.downloads.progress[one.info_hash] = 1.0
        tunnel = Tunnel(id=TunnelId(one.journey), created_at=now, updated_at=now, info_hash=one.info_hash)
        tunnel.wanted_id, tunnel.followed_id = one.row, one.follow
        tunnel.kind, tunnel.season, tunnel.episode = TunnelKind(one.kind), one.season, one.episode
        provider, value = ("tmdb", one.ref.tmdb_id) if one.kind == "movie" else ("tvdb", one.ref.tvdb_id)
        tunnel.media_key, tunnel.release_name = f"{provider}:{value}", f"{one.title}.1080p.WEB-GRP"
        tunnel.chosen_at = self.chosen[one.info_hash]
        tunnel.advance(Rung.INGEST, now)
        tunnel.advance(Rung.SCRAPE, now)
        self._save(tunnel)
        self.tell(TunnelProgressed(**identity_of(tunnel), rung=Rung.SCRAPE))

    def failed(self, one: Wanted) -> None:
        """Its scrape fails."""
        tunnel = self._journey(one)
        tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, self.now())
        self._save(tunnel)
        self.tell(TunnelBlocked(**identity_of(tunnel), reason=BlockReason.STEP_ERROR, resumes=Resumes.HAND))

    def asked_again(self, one: Wanted) -> None:
        """Somebody relaunched its step, which runs."""
        tunnel, now = self._journey(one), self.now()
        tunnel.resume(now)
        tunnel.advance(Rung.SCRAPE, now)
        self._save(tunnel)
        self.tell(TunnelResumed(**identity_of(tunnel), reason=BlockReason.STEP_ERROR))

    def filed(self, one: Wanted, numbers: Collection[int]) -> None:
        """Its files are in the library, and its Plex check is owed."""
        tunnel, now = self._journey(one), self.now()
        show = one.kind != "movie"
        with self.library() as index:
            provider, value = ("tvdb", one.ref.tvdb_id) if show else ("tmdb", one.ref.tmdb_id)
            found = index.conn.execute(
                f"SELECT id FROM media_item WHERE json_extract(external_ids_json, '$.{provider}.series_id') = ?",  # noqa: S608
                (str(value),),
            ).fetchone()
            item = (
                found[0]
                if found
                else index.item(one.title, kind="show" if show else "movie", year=2024, **{provider: str(value)})  # type: ignore[arg-type]
            )
            if show:
                assert one.season is not None
                index.episodes(item, one.season, numbers)
                folder = f"/d1/series/{item}"
            else:
                index.movie_file(item, f"films/{one.title}")
                folder = f"/d1/films/{one.title}"
        tunnel.advance(Rung.DISPATCH, now)
        tunnel.filing_complete(folder, now)
        tunnel.advance(Rung.PLEX, now)
        tunnel.wait(now)
        self._save(tunnel)
        with self.acquire() as store:
            assert store.wanted.mark_done(one.row)
        self.tell(TunnelProgressed(**identity_of(tunnel), rung=Rung.PLEX))
        self.tell(LibraryScanCompleted(mode="quick", scanned=1, errors=0, elapsed_s=0.1))

    def in_plex(self, one: Wanted) -> None:
        """Plex shows it: its journey ends."""
        tunnel, now = self._journey(one), self.now()
        tunnel.advance(Rung.PLEX, now)
        tunnel.done(now)
        self._save(tunnel)
        self.tell(TunnelDone(**identity_of(tunnel)))


def streaming(config: Config, downloads: Downloads) -> Several:
    """Build the play over a server's configuration, its bus streamed as the supervisor's is.

    Args:
        config: The server's configuration.
        downloads: The client the server was built with.

    Returns:
        The play.
    """
    bus = EventBus()
    assert build_redis_publisher(bus, config.web, origin="supervisor") is not None
    return Several(config, downloads, bus)

"""Unit tests for :class:`CardReads` — the one card read-model (K4b P12, DESIGN § 2.9).

The tunnels live in a real ``app.db`` (``tmp_path``); the acquisitions K3 holds and the download
client are fakes. Every card is read through an actor, filtered on membership as K3 filters
(``acquisition.see.others``, else the account's own cards).
"""

from __future__ import annotations

import hashlib
import sqlite3
import unicodedata
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from personalscraper.acquire._stall_watch import ReplacementWithheld
from personalscraper.acquire.cadence import OUTAGE_OUTCOMES
from personalscraper.acquire.domain import SeasonReason
from personalscraper.acquire.download_readings import DownloadStanding
from personalscraper.acquire.ratio_cost import RatioCost
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.app.tunnels.model import (
    BlockDetails,
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingUnit,
    LiftedBlock,
    Reclassification,
    Resumes,
    Rung,
    RungEntry,
    RungState,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.app.tunnels.plex_wait import PlexCheck
from personalscraper.app.tunnels.read_model import (
    Acquisition,
    Card,
    CardReads,
    CardRequester,
    Closure,
    ClosureSeen,
    Download,
    LadderRung,
    ParkedFolder,
    PlexMatch,
    RequesterVia,
    SheetMedium,
    Stage,
    StagedFolder,
    StageState,
    StageWait,
    TrackerDown,
    TrackerOutage,
    WholeSeason,
    media_id_for,
)
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.core.sqlite import apply_migrations, open_db
from personalscraper.dispatch.filing_progress import FilingProgress, FilingState
from personalscraper.http_v1.models.cards import QueueCardModel
from personalscraper.reports.reasons import StepReason, StepReasonCode

ALICE = AccountId("account-alice")
BOB = AccountId("account-bob")
OWNER = AccountId("account-owner")
SHOW = "tvdb:81189"
FILM = "tmdb:603"
STAGING_ROOT = Path("/staging")


@dataclass
class FakeAcquisitions:
    """K3's acquisitions as the card reads them, held in memory."""

    rows: dict[int, Acquisition] = field(default_factory=dict)
    staged: dict[str, list[Acquisition]] = field(default_factory=dict)

    def add(self, acquisition: Acquisition) -> None:
        """Hold one acquisition.

        Args:
            acquisition: The acquisition.
        """
        self.rows[acquisition.wanted_id] = acquisition

    def acquisition(self, wanted_id: int) -> Acquisition | None:
        """Read one acquisition by its wanted row.

        Args:
            wanted_id: The wanted row.

        Returns:
            The acquisition, or ``None``.
        """
        return self.rows.get(wanted_id)

    def acquisitions(self, wanted_ids: Collection[int]) -> Mapping[int, Acquisition]:
        """Read several acquisitions by their wanted rows.

        Args:
            wanted_ids: The wanted rows.

        Returns:
            By wanted row, those held.
        """
        return {one: self.rows[one] for one in wanted_ids if one in self.rows}

    def open_acquisitions(self) -> Sequence[Acquisition]:
        """Read every acquisition held.

        Returns:
            Them, in insertion order.
        """
        return list(self.rows.values())

    def acquisitions_in(self, folder: str) -> Sequence[Acquisition]:
        """Read the acquisitions whose torrents the provenance places in a folder.

        Args:
            folder: The folder.

        Returns:
            Those staged there.
        """
        return list(self.staged.get(folder, []))

    def grabbed_by(self, info_hash: str) -> Acquisition | None:
        """Read the acquisition that grabbed a torrent, whatever its status.

        Args:
            info_hash: The torrent's hash.

        Returns:
            The oldest held row holding that hash, or ``None``.
        """
        holding = [one for one in self.rows.values() if (one.grabbed_hash or "").lower() == info_hash.lower()]
        return min(holding, key=lambda one: one.wanted_id, default=None)


@dataclass
class FakeDownloads:
    """The download client's torrents, by hash."""

    torrents: dict[str, Download] = field(default_factory=dict)

    def download(self, info_hash: str) -> Download | None:
        """Read one torrent's download.

        Args:
            info_hash: The torrent's hash.

        Returns:
            Its download, or ``None`` when the client does not hold it.
        """
        return self.torrents.get(info_hash)


@dataclass
class FakeFolders:
    """The folders the staging holds."""

    held: list[StagedFolder] = field(default_factory=list)

    def staged_folders(self) -> Sequence[StagedFolder]:
        """Read every staged folder.

        Returns:
            Them, in insertion order.
        """
        return list(self.held)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A migrated ``app.db`` holding the three accounts.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    connection = open_db(tmp_path / "app.db")
    apply_migrations(connection, _MIGRATIONS_DIR)
    for account in (ALICE, BOB, OWNER):
        connection.execute(
            "INSERT INTO account (id, name, email, role_id, created_at, updated_at)"
            " VALUES (?, ?, ?, 'household', 1.0, 1.0)",
            (account, account, f"{account}@example.test"),
        )
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def repository(conn: sqlite3.Connection) -> TunnelRepository:
    """The tunnel repository over the migrated store.

    Args:
        conn: The connection.

    Returns:
        The repository.
    """
    return TunnelRepository(conn)


@pytest.fixture
def acquisitions() -> FakeAcquisitions:
    """No acquisition yet.

    Returns:
        The fake.
    """
    return FakeAcquisitions()


@pytest.fixture
def downloads() -> FakeDownloads:
    """No torrent in the client yet.

    Returns:
        The fake.
    """
    return FakeDownloads()


@pytest.fixture
def folders() -> FakeFolders:
    """No folder in the staging yet.

    Returns:
        The fake.
    """
    return FakeFolders()


@pytest.fixture
def reads(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads, folders: FakeFolders
) -> CardReads:
    """The card reads over the store and the fakes.

    Args:
        repository: The tunnels.
        acquisitions: K3's acquisitions.
        downloads: The client.
        folders: The staging's folders.

    Returns:
        The reads.
    """
    return CardReads(
        repository,
        acquisitions,
        downloads,
        folders,
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
    )


def _actor(account: AccountId, *rights: Right) -> Actor:
    """Build an ordinary actor holding ``acquisition.request`` and the given rights.

    Args:
        account: The actor's account.
        *rights: The rights its role carries beside ``acquisition.request``.

    Returns:
        The actor.
    """
    return Actor(
        account_id=account,
        name=str(account),
        role_id=RoleId("role-member"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset({Right.ACQUISITION_REQUEST, *rights}),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )


def _acquisition(wanted_id: int, *requesters: AccountId, **fields: object) -> Acquisition:
    """Build an episode's acquisition asked for by a follow of each requester.

    Args:
        wanted_id: Its wanted row.
        *requesters: The accounts that asked for it.
        **fields: The fields that differ from an episode searched, grabbed and downloaded.

    Returns:
        The acquisition.
    """
    values: dict[str, object] = {
        "wanted_id": wanted_id,
        "title": "Silo",
        "kind": TunnelKind.EPISODE,
        "status": "grabbed",
        "enqueued_at": 10,
        "requesters": tuple(CardRequester(one, str(one), RequesterVia.FOLLOW) for one in requesters),
        "media_key": SHOW,
        "season": 2,
        "episode": 5,
        "last_search_at": 20,
        "grabbed_hash": "a" * 40,
        "grabbed_at": 30,
        "trigger": "manual",
    }
    values.update(fields)
    return Acquisition(**values)  # type: ignore[arg-type]


def _passed(*rungs: Rung, start: int = 100) -> list[RungEntry]:
    """Build the stays of rungs passed one after the other, ten seconds each.

    Args:
        *rungs: The rungs, in the order they were climbed.
        start: When the first was entered.

    Returns:
        Their stays, each left done.
    """
    return [
        RungEntry(rung, RungState.DONE, start + 10 * index, start + 10 * (index + 1))
        for index, rung in enumerate(rungs)
    ]


def _tunnel(tunnel_id: str, **fields: object) -> Tunnel:
    """Build a tunnel of the episode's acquisition (wanted row 1), queued with no rung yet.

    Args:
        tunnel_id: Its id.
        **fields: The fields that differ.

    Returns:
        The tunnel.
    """
    values: dict[str, object] = {
        "id": TunnelId(tunnel_id),
        "created_at": 100,
        "updated_at": 100,
        "info_hash": "a" * 40,
        "wanted_id": 1,
        "media_key": SHOW,
        "kind": TunnelKind.EPISODE,
        "season": 2,
        "episode": 5,
        "release_name": "Silo.S02E05.1080p",
        "chosen_at": 30,
        "staging_path": "/staging/001-TV Shows/Silo",
    }
    values.update(fields)
    return Tunnel(**values)  # type: ignore[arg-type]


def _rung(ladder: Sequence[Stage], token: LadderRung) -> Stage:
    """Find one rung of a ladder.

    Args:
        ladder: The ladder, or a rung's steps.
        token: The rung.

    Returns:
        The rung.
    """
    return next(stage for stage in ladder if stage.rung is token)


def _only(cards: Sequence[Card]) -> Card:
    """The one card of a list.

    Args:
        cards: The list.

    Returns:
        Its card.
    """
    assert len(cards) == 1, cards
    return cards[0]


def test_a_direct_add_skips_the_rungs_before_arrived(reads: CardReads, repository: TunnelRepository) -> None:
    """A torrent added in the client: no wish, search, grab nor download lived — ``skipped``, the owner its asker."""
    repository.save(
        _tunnel(
            "t-direct",
            wanted_id=None,
            media_key=None,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            rungs=[*_passed(Rung.INGEST), RungEntry(Rung.SORT, RungState.RUNNING, 110)],
        )
    )

    card = _only(reads.queue(_actor(OWNER)).arrivals)

    assert [stage.state for stage in card.ladder[:4]] == [StageState.SKIPPED] * 4
    assert _rung(card.ladder, LadderRung.ARRIVED).state is StageState.DONE
    assert card.requesters == (CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),)
    assert card.journey_id == "t-direct"
    assert not card.dropped_by_hand


def test_a_tunnel_blocked_library_full_blocks_the_shelving(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """No room on any disk: « rangé » and its « rangé » step blocked, resumed automatically, its size named."""
    acquisitions.add(_acquisition(1, ALICE))
    climbed = (Rung.INGEST, Rung.SORT, Rung.CLEAN, Rung.SCRAPE, Rung.CLEANUP, Rung.ENFORCE, Rung.VERIFY, Rung.TRAILERS)
    repository.save(
        _tunnel(
            "t-full",
            rung=Rung.DISPATCH,
            state=TunnelState.BLOCKED,
            block_reason=BlockReason.LIBRARY_FULL,
            resumes=Resumes.AUTO,
            blocked_since=200,
            block_details={"size": 4_000_000_000},
            rungs=[*_passed(*climbed), RungEntry(Rung.DISPATCH, RungState.BLOCKED, 180, 200)],
        )
    )

    card = _only(reads.queue(_actor(ALICE)).arrivals)
    shelved = _rung(card.ladder, LadderRung.SHELVED)
    step = _rung(shelved.steps, LadderRung.SHELVED)

    for stage in (shelved, step):
        assert stage.state is StageState.BLOCKED
        assert stage.reason is BlockReason.LIBRARY_FULL
        assert stage.resumes is Resumes.AUTO
        assert stage.blocked_since == 200
        assert stage.details == {"size": 4_000_000_000}
    assert _rung(shelved.steps, LadderRung.SORTED).state is StageState.DONE
    assert _rung(card.ladder, LadderRung.VERIFIED).state is StageState.PENDING


@pytest.mark.parametrize("state", [TunnelState.RUNNING, TunnelState.DONE])
def test_a_filing_without_its_trailer_says_the_trailer_waits(
    reads: CardReads, repository: TunnelRepository, state: TunnelState
) -> None:
    """The trailer did not come: its own line waits, and neither « enrichi » nor « rangé » stands on it.

    It read « bande-annonce récupérée » for a film with none.

    Design: docs/reference/trailers.md#what-the-journey-says
    Contract: The journey says the trailer waits.
    """
    climbed = (Rung.INGEST, Rung.SORT, Rung.CLEAN, Rung.SCRAPE, Rung.CLEANUP, Rung.ENFORCE, Rung.VERIFY)
    tunnel = _tunnel(
        "t-without",
        rung=Rung.PLEX,
        state=state,
        filed_path="/library/Film (2024)",
        rungs=[
            *_passed(*climbed),
            RungEntry(Rung.TRAILERS, RungState.RUNNING, 170, 180),
            RungEntry(Rung.DISPATCH, RungState.DONE, 180, 190),
            RungEntry(Rung.PLEX, RungState.DONE, 190, 200),
        ],
    )

    shelved = _rung(reads._tunnel_ladder(tunnel, None), LadderRung.SHELVED)
    enriched = _rung(shelved.steps, LadderRung.ENRICHED)

    assert _rung(enriched.steps, LadderRung.TRAILER).state is StageState.WAITING
    assert (enriched.state, shelved.state) == (StageState.DONE, StageState.DONE)


def test_a_tunnel_refused_at_its_medium_s_lock_waits_on_its_sibling(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads, folders: FakeFolders
) -> None:
    """Row 419 (D21): ingested, refused at the sort by the lock a sibling's filing holds — « identifié » waits.

    A tunnel the lock port says no wait for keeps moving on « identifié », with no reason.
    """
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(_tunnel("t-sibling", rung=Rung.INGEST, state=TunnelState.RUNNING, rungs=_passed(Rung.INGEST)))
    repository.save(
        _tunnel("t-other", info_hash="b" * 40, rung=Rung.INGEST, state=TunnelState.RUNNING, rungs=_passed(Rung.INGEST))
    )
    reads = CardReads(
        repository,
        acquisitions,
        downloads,
        folders,
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        medium_waits=lambda tunnel_id: tunnel_id == "t-sibling",
    )

    cards = {card.journey_id: card for card in reads.queue(_actor(ALICE)).arrivals}
    waiting = _rung(cards[TunnelId("t-sibling")].ladder, LadderRung.IDENTIFIED)
    moving = _rung(cards[TunnelId("t-other")].ladder, LadderRung.IDENTIFIED)

    assert (waiting.state, waiting.reason, waiting.resumes) == (StageState.WAITING, StageWait.MEDIUM_HELD, None)
    assert (moving.state, moving.reason) == (StageState.NOW, None)


def test_a_journey_another_filing_took_reads_identified_shelved_and_verified(
    reads: CardReads, repository: TunnelRepository
) -> None:
    """It never scraped nor filed by itself: its medium is filed, and its own Plex check passed."""
    tunnel = _tunnel("t-taken", rungs=[])
    tunnel.filed_path = "/library/Silo"
    tunnel.advance(Rung.PLEX, 100)
    tunnel.done(150)
    repository.save(tunnel)

    found = _ended_journey(reads, tunnel)

    for token in (LadderRung.IDENTIFIED, LadderRung.SHELVED, LadderRung.VERIFIED):
        assert found[token].state is StageState.DONE, token


def test_a_tunnel_waiting_inside_its_scrape_says_another_holds_its_medium(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """It holds no lock and asks for none: only its own mark says it waits for the sheet of the folder it joins."""
    acquisitions.add(_acquisition(1, ALICE))
    stays = [*_passed(Rung.INGEST, Rung.SORT), RungEntry(Rung.SCRAPE, RungState.RUNNING, 120, None)]
    repository.save(_tunnel("t-joins", rung=Rung.SCRAPE, state=TunnelState.QUEUED, rungs=stays))

    [card] = reads.queue(_actor(ALICE)).arrivals

    identified = _rung(card.ladder, LadderRung.IDENTIFIED)
    assert (identified.state, identified.reason) == (StageState.WAITING, StageWait.MEDIUM_HELD)


@pytest.mark.parametrize(
    ("paused", "state", "expected"),
    [
        (True, TunnelState.QUEUED, (StageState.WAITING, StageWait.PIPELINE_PAUSED)),
        (True, TunnelState.RUNNING, (StageState.NOW, None)),
        (False, TunnelState.QUEUED, (StageState.WAITING, None)),
    ],
)
def test_a_journey_the_pause_stopped_says_so(
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    downloads: FakeDownloads,
    folders: FakeFolders,
    paused: bool,
    state: TunnelState,
    expected: tuple[StageState, StageWait | None],
) -> None:
    """Between two rungs a journey stands on the first one not done, which says the pause once no worker runs."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(_tunnel("t-paused", rung=Rung.SORT, state=state, rungs=_passed(Rung.INGEST, Rung.SORT)))
    reads = CardReads(
        repository,
        acquisitions,
        downloads,
        folders,
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        paused=lambda: paused,
    )

    card = next(card for card in reads.queue(_actor(ALICE)).arrivals if card.journey_id == TunnelId("t-paused"))

    standing = next(stage for stage in card.ladder if stage.state is not StageState.DONE)
    assert (standing.state, standing.reason) == expected


def test_a_tunnel_on_its_dispatch_says_where_its_copy_stands_and_no_other_does(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads, folders: FakeFolders
) -> None:
    """« rangé » carries the copy under way; a tunnel stopped on that rung carries none, whatever row is left."""
    acquisitions.add(_acquisition(1, ALICE))
    passed = _passed(Rung.INGEST, Rung.SORT, Rung.SCRAPE)
    repository.save(_tunnel("t-copies", rung=Rung.DISPATCH, state=TunnelState.RUNNING, rungs=passed))
    repository.save(
        _tunnel("t-queued", info_hash="b" * 40, rung=Rung.DISPATCH, state=TunnelState.QUEUED, rungs=list(passed))
    )
    filing = FilingProgress(
        item="Film (2024)",
        disk="disk1",
        folder="movies/Film (2024)",
        state=FilingState.COPYING,
        since=1000.0,
        arrived_at=990.0,
        bytes_done=5,
        bytes_total=12,
        eta_s=480,
    )
    reads = CardReads(
        repository,
        acquisitions,
        downloads,
        folders,
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        filings=lambda: {"t-copies": filing, "t-queued": filing},
    )

    cards = {card.journey_id: card for card in reads.queue(_actor(ALICE)).arrivals}
    said = {
        str(journey): [stage.rung for stage in card.ladder if stage.filing is not None]
        for journey, card in cards.items()
    }

    assert said == {"t-copies": [LadderRung.SHELVED], "t-queued": []}
    assert _rung(cards[TunnelId("t-copies")].ladder, LadderRung.SHELVED).filing == filing


def test_a_lifted_block_is_in_its_rungs_blocks(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A ratio deferral lifted at the arrival: « arrivé » keeps it in ``blocks``, the tunnel climbing on."""
    acquisitions.add(_acquisition(1, ALICE))
    lifted = LiftedBlock(Rung.INGEST, BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411"}, 100, 150)
    repository.save(
        _tunnel(
            "t-lifted",
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            rungs=[
                RungEntry(Rung.INGEST, RungState.BLOCKED, 90, 100),
                RungEntry(Rung.INGEST, RungState.DONE, 150, 160),
                RungEntry(Rung.SORT, RungState.RUNNING, 160),
            ],
            blocks=[lifted],
        )
    )

    arrived = _rung(_only(reads.queue(_actor(ALICE)).arrivals).ladder, LadderRung.ARRIVED)

    assert arrived.state is StageState.DONE
    assert arrived.at == 160
    assert arrived.blocks == (lifted,)
    assert arrived.resumes is None


def test_a_packs_filing_names_the_episodes_kept_newer(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A season pack filed over its season: the episode a later choice holds is named on « rangé »."""
    acquisitions.add(_acquisition(1, ALICE, kind=TunnelKind.SEASON, episode=None))
    climbed = (
        Rung.INGEST,
        Rung.SORT,
        Rung.CLEAN,
        Rung.SCRAPE,
        Rung.CLEANUP,
        Rung.ENFORCE,
        Rung.VERIFY,
        Rung.TRAILERS,
        Rung.DISPATCH,
    )
    pack = _tunnel(
        "t-pack",
        kind=TunnelKind.SEASON,
        season=3,
        episode=None,
        chosen_at=100,
        rung=Rung.PLEX,
        state=TunnelState.RUNNING,
        rungs=[*_passed(*climbed), RungEntry(Rung.PLEX, RungState.RUNNING, 190)],
    )
    newer = _tunnel(
        "t-newer", info_hash="b" * 40, wanted_id=2, season=3, episode=7, chosen_at=200, state=TunnelState.DONE
    )
    repository.save(newer)
    repository.save(pack)
    repository.record_filed(
        FiledRelease(FilingUnit(SHOW, 3, 7), newer.id, newer.info_hash, "Silo.S03E07.2160p", 200, 150)
    )
    repository.record_filed(FiledRelease(FilingUnit(SHOW, 3, 1), pack.id, pack.info_hash, "Silo.S03.1080p", 100, 185))

    card = next(card for card in reads.queue(_actor(ALICE)).arrivals if card.journey_id == "t-pack")
    shelved = _rung(card.ladder, LadderRung.SHELVED)

    assert shelved.state is StageState.DONE
    assert shelved.kept_newer == (FilingUnit(SHOW, 3, 7),)
    assert _rung(card.ladder, LadderRung.VERIFIED).state is StageState.NOW


def test_an_absorbed_episodes_absorbed_by_is_the_seasons_journey(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """An episode a season's pack carries: its card points to the season's journey and climbs its ladder."""
    acquisitions.add(_acquisition(10, ALICE, kind=TunnelKind.SEASON, episode=None, grabbed_hash="c" * 40))
    acquisitions.add(_acquisition(11, ALICE, status="absorbed", absorbed_by=10, grabbed_hash=None, grabbed_at=None))
    repository.save(
        _tunnel(
            "t-season",
            info_hash="c" * 40,
            wanted_id=10,
            kind=TunnelKind.SEASON,
            episode=None,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            rungs=[*_passed(Rung.INGEST), RungEntry(Rung.SORT, RungState.RUNNING, 110)],
        )
    )

    queue = reads.queue(_actor(ALICE))
    episode = _only([card for card in queue.in_flight if card.episode == 5])
    season = _only(queue.arrivals)

    assert episode.absorbed_by == "t-season"
    assert episode.ladder == season.ladder
    assert episode.journey_id is None


def test_a_closure_seen_by_one_account_is_absent_for_every_other(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A closed tunnel is said until one of its requesters saw it: then ``closed`` alone holds it, for both."""
    acquisitions.add(_acquisition(1, ALICE, BOB))
    closed = _tunnel("t-closed", rungs=_passed(Rung.INGEST), rung=Rung.SORT)
    closed.state = TunnelState.RUNNING
    closed.close(ClosureReason.TORRENT_REMOVED, None, 300)
    repository.save(closed)
    for reader in (ALICE, BOB):
        assert _only(reads.queue(_actor(reader)).arrivals).closure == Closure(ClosureReason.TORRENT_REMOVED, 300, None)
    repository.mark_seen(closed.id, ALICE, now=310)

    for reader in (ALICE, BOB):
        queue = reads.queue(_actor(reader))
        assert queue.arrivals == ()
        # BOB MAY NOT SEE OTHERS: seen, and when, never by whom.
        seen = ClosureSeen(ALICE, str(ALICE), False, 310) if reader == ALICE else ClosureSeen(None, "", False, 310)
        assert _only(queue.closed).closure == Closure(ClosureReason.TORRENT_REMOVED, 300, None, seen=seen)
    # Listed for whoever may read it, as any other card: nobody else.
    assert reads.queue(_actor(OWNER)).closed == ()
    assert reads.journey(_actor(BOB), closed.id) is not None


@pytest.mark.parametrize(
    ("reason", "staging_path", "folder_gone"),
    [
        (ClosureReason.FILES_ABSENT, "/staging/001-TV Shows/Silo", True),
        (ClosureReason.FILES_ABSENT, None, False),
        (ClosureReason.TORRENT_REMOVED, "/staging/001-TV Shows/Silo", False),
    ],
    ids=["staging-folder-left", "client-content-gone", "torrent-removed"],
)
def test_a_grabbed_release_closed_files_absent_says_whose_files_went(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    reason: ClosureReason,
    staging_path: str | None,
    folder_gone: bool,
) -> None:
    """``files_absent`` has two causes: the torrent's content left the client's disk, or the staging folder left.

    The ingest closes the first before any staging folder exists; a rung past it closes the second. The card
    names which, so the screen never says « disappeared from qBittorrent's disk » of a torrent whose files are
    intact (row 529, review r1).
    """
    acquisitions.add(_acquisition(1, ALICE))
    closed = _tunnel("t-closed", rungs=_passed(Rung.INGEST), rung=Rung.SORT, staging_path=staging_path)
    closed.state = TunnelState.RUNNING
    closed.close(reason, None, 300)
    repository.save(closed)

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    assert card.closure is not None
    assert card.closure.folder_gone is folder_gone


@pytest.mark.parametrize("filed", [True, False], ids=["the-library-s", "the-staging-s"])
def test_a_folder_that_left_is_said_the_library_s_when_it_was(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, filed: bool
) -> None:
    """A correction's folder is the library's: its card never says it left the transit folder."""
    acquisitions.add(_acquisition(1, ALICE))
    folder = "/disks/d1/series/Silo" if filed else "/staging/001-TV Shows/Silo"
    closed = _tunnel("t-closed", rungs=_passed(Rung.INGEST), rung=Rung.SCRAPE, staging_path=folder)
    closed.filed_path = folder if filed else None
    closed.state = TunnelState.RUNNING
    closed.close(ClosureReason.FILES_ABSENT, None, 300)
    repository.save(closed)

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    assert card.closure is not None
    assert (card.closure.folder_gone, card.closure.library_folder) == (True, filed)


def test_sorted_is_done_before_identified(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """The engine sorts first: « trié » reads done, when the sort passed, while « identifié » is in motion."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(
        _tunnel(
            "t-scraping",
            rung=Rung.SCRAPE,
            state=TunnelState.RUNNING,
            rungs=[*_passed(Rung.INGEST, Rung.SORT, Rung.CLEAN), RungEntry(Rung.SCRAPE, RungState.RUNNING, 130)],
        )
    )

    ladder = _only(reads.queue(_actor(ALICE)).arrivals).ladder
    shelved = _rung(ladder, LadderRung.SHELVED)

    assert _rung(ladder, LadderRung.IDENTIFIED).state is StageState.NOW
    assert _rung(shelved.steps, LadderRung.SORTED).state is StageState.DONE
    assert _rung(shelved.steps, LadderRung.SORTED).at == 120
    assert shelved.state is StageState.PENDING


def test_a_card_of_another_account_is_hidden_without_see_others(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Alice's tunnel: Bob reads it only with ``acquisition.see.others``, nor its journey."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(_tunnel("t-alice"))

    assert reads.queue(_actor(BOB)).arrivals == ()
    assert reads.journey(_actor(BOB), TunnelId("t-alice")) is None
    assert _only(reads.queue(_actor(BOB, Right.ACQUISITION_SEE_OTHERS)).arrivals).journey_id == "t-alice"
    assert reads.journey(_actor(BOB, Right.ACQUISITION_SEE_OTHERS), TunnelId("t-alice")) is not None


def test_the_journey_is_the_cards_ladder(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """``journey`` answers the same ladder as the card; an unknown journey is ``None``."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(
        _tunnel(
            "t-1", rung=Rung.INGEST, state=TunnelState.RUNNING, rungs=[RungEntry(Rung.INGEST, RungState.RUNNING, 100)]
        )
    )

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    assert reads.journey(_actor(ALICE), TunnelId("t-1")) == card.ladder
    assert reads.journey(_actor(ALICE), TunnelId("t-unknown")) is None
    assert [stage.rung for stage in card.ladder] == [
        LadderRung.REQUESTED,
        LadderRung.SEARCHED,
        LadderRung.GRABBED,
        LadderRung.DOWNLOADING,
        LadderRung.ARRIVED,
        LadderRung.IDENTIFIED,
        LadderRung.SHELVED,
        LadderRung.VERIFIED,
    ]
    assert [stage.state for stage in card.ladder[:5]] == [StageState.DONE] * 4 + [StageState.NOW]
    assert [stage.at for stage in card.ladder[:3]] == [10, 20, 30]
    shelved = _rung(card.ladder, LadderRung.SHELVED)
    assert [step.rung for step in shelved.steps] == [LadderRung.SORTED, LadderRung.ENRICHED, LadderRung.SHELVED]
    assert [step.rung for step in _rung(shelved.steps, LadderRung.ENRICHED).steps] == [
        LadderRung.METADATA,
        LadderRung.POSTERS,
        LadderRung.TRAILER,
    ]
    assert card.release == "Silo.S02E05.1080p"
    assert card.trigger == "manual"
    assert (card.season, card.episode) == (2, 5)


def test_a_step_error_names_its_failed_step(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A tunnel stopped by a step's error: the card names the step, resumed by hand."""
    acquisitions.add(_acquisition(1, ALICE))
    tunnel = _tunnel("t-error", rungs=_passed(Rung.INGEST), rung=Rung.SORT)
    tunnel.state = TunnelState.RUNNING
    tunnel.advance(Rung.SORT, 120)
    tunnel.block(BlockReason.STEP_ERROR, {}, 130)
    repository.save(tunnel)

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    assert card.failed_step is Rung.SORT
    assert _rung(card.ladder, LadderRung.IDENTIFIED).resumes is Resumes.HAND


@pytest.mark.parametrize(
    ("stopped", "reason", "expected"),
    [
        (Rung.SORT, BlockReason.STEP_ERROR, LadderRung.IDENTIFIED),
        (Rung.CLEAN, BlockReason.STEP_ERROR, LadderRung.IDENTIFIED),
        (Rung.SCRAPE, BlockReason.IDENTITY_PENDING, LadderRung.IDENTIFIED),
        (Rung.CLEANUP, BlockReason.STEP_ERROR, LadderRung.SHELVED),
        (Rung.ENFORCE, BlockReason.STEP_ERROR, LadderRung.SHELVED),
        (Rung.VERIFY, BlockReason.STEP_ERROR, LadderRung.SHELVED),
        (Rung.DISPATCH, BlockReason.LIBRARY_FULL, LadderRung.SHELVED),
        (Rung.PLEX, BlockReason.PLEX_MATCH, LadderRung.VERIFIED),
    ],
)
def test_a_stopped_journey_stands_on_the_first_step_not_done(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    stopped: Rung,
    reason: BlockReason,
    expected: LadderRung,
) -> None:
    """A damaged archive stopped at the clean read « step 7 of 8 » over a medium nobody had identified."""
    acquisitions.add(_acquisition(1, ALICE))
    order = list(Rung)
    tunnel = _tunnel("t-stopped", rungs=_passed(*order[: order.index(stopped)]), rung=stopped)
    tunnel.state = TunnelState.RUNNING
    tunnel.advance(stopped, 500)
    tunnel.block(reason, {}, 510)
    repository.save(tunnel)

    ladder = _only(reads.queue(_actor(ALICE)).arrivals).ladder

    (blocked,) = [stage for stage in ladder if stage.state is StageState.BLOCKED]
    first = next(stage for stage in ladder if stage.state not in (StageState.DONE, StageState.SKIPPED))
    assert (blocked.rung, first.rung) == (expected, expected)


def test_what_waits_for_a_hand_is_named_and_what_the_engine_lifts_is_not(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """« À traiter »'s push reads the judgements alone: never an outage, a full disk nor a closure."""
    blocks = {
        "t-identify": (Rung.SCRAPE, BlockReason.IDENTITY_PENDING),
        "t-error": (Rung.SORT, BlockReason.STEP_ERROR),
        "t-full": (Rung.DISPATCH, BlockReason.LIBRARY_FULL),
        "t-outage": (Rung.SCRAPE, BlockReason.PROVIDER_UNREACHABLE),
    }
    for number, (tunnel_id, (rung, reason)) in enumerate(blocks.items(), start=1):
        acquisitions.add(_acquisition(number, ALICE, episode=number, grabbed_hash=str(number) * 40))
        tunnel = _tunnel(tunnel_id, wanted_id=number, episode=number, info_hash=str(number) * 40, rung=rung)
        tunnel.state = TunnelState.RUNNING
        tunnel.advance(rung, 120)
        tunnel.block(reason, {}, 130)
        repository.save(tunnel)
    closed = _tunnel("t-closed", wanted_id=None, info_hash="9" * 40)
    closed.close(ClosureReason.TORRENT_REMOVED, None, 140)
    repository.save(closed)

    waiting = reads.waiting_for_a_hand(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS))

    assert [(one.key, one.title, one.journey_id, one.since) for one in waiting] == [
        ("t-identify", "Silo S02E01", "t-identify", 130),
        ("t-error", "Silo S02E02", "t-error", 130),
    ]
    assert {one.askers for one in waiting} == {frozenset({ALICE})}
    assert [one.settled_by for one in waiting] == [
        frozenset({"resolveDecision"}),
        frozenset({"requeueJourney", "abandonJourney"}),
    ]


def _refused(trigger: str, waited_days: float, *causes: RefusalCause, outcome: str = "all_filtered") -> Acquisition:
    """A request whose last search refused a release for each cause, so many days after it was asked."""
    return _acquisition(
        1, ALICE, status="pending", grabbed_hash=None, grabbed_at=None, trigger=trigger, last_search_outcome=outcome,
        last_search_at=10 + int(waited_days * 86_400),
        last_search_refusals=SearchRefusals(raw=len(causes), causes=dict.fromkeys(causes, 1), accepted_audio=("VF",)),
    )  # fmt: skip


@pytest.mark.parametrize(
    ("acquisition", "refused"),
    [
        # Asked by hand: told at once, with the demand that refused them all, whatever is of another film.
        (_refused("manual", 0.01, RefusalCause.LANGUAGE), "language"),
        (_refused("manual", 0.01, RefusalCause.RESOLUTION, RefusalCause.TITLE), "resolution"),
        (_refused("manual", 0.01, RefusalCause.OVER_SIZE), "over_size"),
        (_refused("manual", 0.01, RefusalCause.NOT_FREELEECH), "not_freeleech"),
        (_refused("manual", 0.01, RefusalCause.LANGUAGE, RefusalCause.RESOLUTION), "several"),
        (_refused("manual", 0.01, RefusalCause.YEAR, RefusalCause.LANGUAGE), "pick"),
        (_refused("manual", 0.01, RefusalCause.UNDERSIZED), "pick"),
        # Asked by a follow: the French release of an episode comes days after it airs.
        (_refused("automatic", 1.9, RefusalCause.LANGUAGE), None),
        (_refused("automatic", 2.1, RefusalCause.LANGUAGE), "language"),
        # Nothing a person can change: a dead swarm, a disc, the version in place, nothing found at all.
        (_refused("manual", 3, RefusalCause.SEEDERS), None),
        (_refused("manual", 3, RefusalCause.DISC), None),
        (_refused("manual", 3, RefusalCause.LANGUAGE, RefusalCause.NOT_BETTER), None),
        (_refused("manual", 3, outcome="no_candidates"), None),
        (_refused("manual", 3, RefusalCause.LANGUAGE, outcome="trackers_unavailable"), None),
    ],
)
def test_a_request_whose_every_release_was_refused_is_told_with_the_demand(
    reads: CardReads, acquisitions: FakeAcquisitions, acquisition: Acquisition, refused: str | None
) -> None:
    """The operator, 2026-12-23: told that no version passes, element by element, so as to change the profile."""
    acquisitions.add(acquisition)

    waiting = reads.waiting_for_a_hand(_actor(ALICE))

    assert [one.refused for one in waiting] == ([] if refused is None else [refused])
    assert [(one.key, one.title, one.askers) for one in waiting] == (
        [] if refused is None else [("refused:1", "Silo S02E05", frozenset({ALICE}))]
    )


def test_a_match_already_corrected_waits_for_nobody_while_it_is_checked_again(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Corrected, the match leaves the push for its new check, queued then running; a check that fails calls again."""
    acquisitions.add(_acquisition(1, ALICE))
    tunnel = _tunnel("t-match", rung=Rung.PLEX, state=TunnelState.RUNNING, rungs=_passed(Rung.INGEST))
    tunnel.advance(Rung.PLEX, 120)

    def waiting() -> list[int | None]:
        """Save the tunnel, and read since when each item waits."""
        repository.save(tunnel)
        return [one.since for one in reads.waiting_for_a_hand(_actor(ALICE))]

    tunnel.block(BlockReason.PLEX_MATCH, {"match_title": "Other"}, 130)
    assert waiting() == [130]
    tunnel.resume(200)
    assert waiting() == []
    tunnel.advance(Rung.PLEX, 210)
    assert waiting() == []
    assert _rung(_only(reads.queue(_actor(ALICE)).arrivals).ladder, LadderRung.VERIFIED).state is StageState.NOW
    tunnel.block(BlockReason.PLEX_MATCH, {"match_title": "Other"}, 1100)
    assert waiting() == [1100]


def test_a_folder_dropped_by_hand_starts_at_arrived(reads: CardReads, repository: TunnelRepository) -> None:
    """No torrent, no acquisition: dropped by hand, no requester, read by the owner, ``arrivé`` done at its opening."""
    repository.save(
        _tunnel(
            "t-dropped",
            info_hash=None,
            wanted_id=None,
            media_key=None,
            created_at=500,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            rungs=[RungEntry(Rung.SORT, RungState.RUNNING, 500)],
        )
    )

    card = _only(reads.queue(_actor(OWNER)).arrivals)

    assert card.dropped_by_hand
    assert card.requesters == ()
    assert [stage.state for stage in card.ladder[:4]] == [StageState.SKIPPED] * 4
    assert _rung(card.ladder, LadderRung.ARRIVED).state is StageState.DONE
    assert _rung(card.ladder, LadderRung.ARRIVED).at == 500
    assert reads.queue(_actor(ALICE)).arrivals == ()


SILO_FOLDER = "/staging/001-TV Shows/Silo (2023)"


def _silo_seasons(*more: Acquisition) -> list[Acquisition]:
    """Build the two Silo seasons a batch run staged in one folder, asked by Alice then by Bob.

    Args:
        *more: Other acquisitions the provenance places in the same folder.

    Returns:
        Them, the seasons first.
    """
    return [
        _acquisition(
            1,
            ALICE,
            kind=TunnelKind.SEASON,
            season=1,
            episode=None,
            enqueued_at=10,
            grabbed_at=30,
            poster="https://image.example/silo.jpg",
        ),
        _acquisition(
            2,
            BOB,
            kind=TunnelKind.SEASON,
            season=2,
            episode=None,
            enqueued_at=15,
            grabbed_at=40,
            poster="https://image.example/silo.jpg",
        ),
        *more,
    ]


def _batch_tunnel(tunnel_id: str, **fields: object) -> Tunnel:
    """Build the tunnel a batch run's staged folder opened: no torrent nor wanted row, dispatching.

    Args:
        tunnel_id: Its id.
        **fields: The fields that differ.

    Returns:
        The tunnel.
    """
    values: dict[str, object] = {
        "info_hash": None,
        "wanted_id": None,
        "kind": None,
        "season": None,
        "episode": None,
        "release_name": "Silo (2023)",
        "chosen_at": None,
        "staging_path": SILO_FOLDER,
        "created_at": 500,
        "rung": Rung.DISPATCH,
        "state": TunnelState.RUNNING,
        "rungs": [
            *_passed(Rung.INGEST, Rung.SORT, Rung.SCRAPE, start=500),
            RungEntry(Rung.DISPATCH, RungState.RUNNING, 530),
        ],
    }
    values.update(fields)
    return _tunnel(tunnel_id, **values)


def _carries_nothing(card: Card, title: str = "Silo (2023)") -> bool:
    """Whether a staged folder's card carries no acquisition: its folder's name, no poster, nobody asking.

    Args:
        card: The card.
        title: The title it reads: its folder's name, or its filed medium's once filed.

    Returns:
        Whether it is the card of a folder dropped by hand.
    """
    return (card.title, card.poster, card.requesters, card.dropped_by_hand) == (title, None, (), True)


def test_a_staged_folder_s_tunnel_carries_the_acquisitions_its_provenance_holds(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """Row 410 (D16): a folder a batch run staged is the grabs of its wanted rows, never a folder dropped by hand.

    Its tunnel names no torrent nor wanted row; the provenance places two seasons' torrents in its
    folder: the card is titled and postered by their follow, asked by their requesters, its four
    rungs before « arrivé » done — requested when the first was, grabbed when the last was.
    """
    acquisitions.staged[SILO_FOLDER] = _silo_seasons()
    folders.held.append(StagedFolder(SILO_FOLDER, series=True))
    repository.save(_batch_tunnel("t-batch"))

    card = _only(reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).arrivals)

    assert (card.title, card.poster, card.dropped_by_hand) == ("Silo", "https://image.example/silo.jpg", False)
    assert [one.account_id for one in card.requesters] == [ALICE, BOB]
    assert [stage.state for stage in card.ladder[:4]] == [StageState.DONE] * 4
    assert (_rung(card.ladder, LadderRung.REQUESTED).at, _rung(card.ladder, LadderRung.GRABBED).at) == (10, 40)
    assert _only(reads.queue(_actor(BOB)).arrivals).journey_id == TunnelId("t-batch")


def test_a_staged_folder_s_journey_is_the_ladder_its_card_carries(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """Row 410 (review round 1): the journey reads the folder's grabs as the queue does, for whoever asked."""
    acquisitions.staged[SILO_FOLDER] = _silo_seasons()
    folders.held.append(StagedFolder(SILO_FOLDER, series=True))
    repository.save(_batch_tunnel("t-batch"))

    card = _only(reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).arrivals)

    assert reads.journey(_actor(BOB), TunnelId("t-batch")) == card.ladder


def test_a_staged_folder_never_carries_another_medium_s_grab(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """Row 410 (review round 1): a grab of another medium in the folder names nothing on the tunnel's card.

    The provenance also places a film Bob asked for in the folder, sorted first: it gives the card
    neither its title, nor its poster, nor a requester, nor a date.
    """
    stray = _acquisition(
        3,
        BOB,
        title="Matrix",
        kind=TunnelKind.MOVIE,
        media_key=FILM,
        season=None,
        episode=None,
        enqueued_at=1,
        last_search_at=99,
        grabbed_at=99,
        poster="https://image.example/matrix.jpg",
    )
    acquisitions.staged[SILO_FOLDER] = [stray, *_silo_seasons()[:1]]
    folders.held.append(StagedFolder(SILO_FOLDER, series=True))
    repository.save(_batch_tunnel("t-batch"))

    card = _only(reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).arrivals)

    assert (card.title, card.poster) == ("Silo", "https://image.example/silo.jpg")
    assert [one.account_id for one in card.requesters] == [ALICE]
    assert (_rung(card.ladder, LadderRung.REQUESTED).at, _rung(card.ladder, LadderRung.GRABBED).at) == (10, 30)
    assert reads.queue(_actor(BOB)).arrivals == ()


def test_a_staged_folder_with_no_medium_yet_carries_nothing(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """Row 410 (review round 1): until its scrape names the medium, a folder's grabs are not the tunnel's."""
    acquisitions.staged[SILO_FOLDER] = _silo_seasons()
    folders.held.append(StagedFolder(SILO_FOLDER, series=True))
    repository.save(_batch_tunnel("t-batch", media_key=None))

    assert _carries_nothing(_only(reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).arrivals))


@pytest.mark.parametrize(
    ("fields", "title"),
    [
        pytest.param({"folder_left_at": 560}, "Silo (2023)", id="its-folder-left"),
        # Filed, it is titled by its medium, not by the name of the folder it left.
        pytest.param({"filed_path": "/disk/TV Shows/Silo (2023)"}, "Silo", id="its-medium-filed"),
    ],
)
def test_a_tunnel_whose_folder_is_no_longer_its_own_carries_nothing(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    folders: FakeFolders,
    fields: dict[str, object],
    title: str,
) -> None:
    """Row 410 (review round 1): a later folder staged under the same name never lends its grabs to an old tunnel.

    The tunnel's ``staging_path`` stays its last once its folder left; the provenance there now
    places the grabs of the folder staged after it.
    """
    acquisitions.staged[SILO_FOLDER] = _silo_seasons()
    folders.held.append(StagedFolder(SILO_FOLDER, series=True))
    repository.save(_batch_tunnel("t-old", **fields))

    assert _carries_nothing(_only(reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).arrivals), title)


def test_a_tunnel_whose_folder_is_not_staged_carries_nothing(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Row 410 (review round 1): a tunnel whose folder the staging no longer lists carries no grab from its path."""
    acquisitions.staged[SILO_FOLDER] = _silo_seasons()
    repository.save(_batch_tunnel("t-gone"))

    assert _carries_nothing(_only(reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).arrivals))


def test_a_done_tunnel_has_no_card_but_keeps_its_journey(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A tunnel at its end leaves the queue; its journey still answers, every rung done."""
    acquisitions.add(_acquisition(1, ALICE, status="done"))
    repository.save(
        _tunnel("t-done", rungs=_passed(*Rung), state=TunnelState.DONE)  # every rung the engine climbs
    )

    assert reads.queue(_actor(ALICE)).arrivals == ()
    ladder = reads.journey(_actor(ALICE), TunnelId("t-done"))
    assert ladder is not None
    assert {stage.state for stage in ladder} == {StageState.DONE}


@pytest.mark.parametrize(
    "reason", [ClosureReason.KEPT_FOR_SEEDING, ClosureReason.NOT_OWN, ClosureReason.TORRENT_REMOVED]
)
def test_a_closed_journey_reads_no_rung_to_come(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, reason: ClosureReason
) -> None:
    """Row 866 (c): closed at its ingest, every rung after the one it stopped on is not applicable."""
    acquisitions.add(_acquisition(1, ALICE))
    closed = _tunnel("t-closed", rungs=[], staging_path=None)
    closed.advance(Rung.INGEST, 110)
    closed.close(reason, None, 120)
    repository.save(closed)

    card = _only(reads.queue(_actor(ALICE)).arrivals)
    found = _ended_journey(reads, closed)

    assert card.closure is not None and card.closure.reason is reason
    assert [token for token, stage in found.items() if stage.state is StageState.PENDING] == [LadderRung.ARRIVED]
    for token in (LadderRung.REQUESTED, LadderRung.GRABBED, LadderRung.DOWNLOADING):
        assert found[token].state is StageState.DONE, token
    # Where it stopped: its card stands there (« 5 sur 8 »); the sheet words it not applicable, never « à venir ».
    assert found[LadderRung.ARRIVED].state is StageState.PENDING
    for token in (
        LadderRung.IDENTIFIED,
        LadderRung.SORTED,
        LadderRung.ENRICHED,
        LadderRung.METADATA,
        LadderRung.POSTERS,
        LadderRung.TRAILER,
        LadderRung.SHELVED,
        LadderRung.VERIFIED,
    ):
        assert found[token].state is StageState.SKIPPED, token


def test_a_journey_closed_under_a_block_keeps_its_block_named(reads: CardReads, repository: TunnelRepository) -> None:
    """Closed while blocked: the rung its block was named on stays blocked, the rest not applicable."""
    closed = _tunnel("t-closed", rungs=[], staging_path=None)
    closed.advance(Rung.INGEST, 110)
    closed.block(BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"}, 115)
    closed.close(ClosureReason.TORRENT_REMOVED, None, 120)
    repository.save(closed)

    found = _ended_journey(reads, closed)

    assert found[LadderRung.ARRIVED].state is StageState.BLOCKED
    assert found[LadderRung.IDENTIFIED].state is StageState.SKIPPED


def test_a_done_tunnel_serves_no_failed_step(reads: CardReads, repository: TunnelRepository) -> None:
    """Abandoned under a step error, the tunnel keeps its block (``Tunnel.done``); its card names no failing step."""
    tunnel = _tunnel("t-abandoned", rungs=[], staging_path=None)
    tunnel.advance(Rung.INGEST, 100)
    tunnel.block(BlockReason.STEP_ERROR, {"error": "ingest failed"}, 110)
    tunnel.done(150)
    repository.save(tunnel)
    assert tunnel.failed_step is Rung.INGEST, "the model keeps it: the passage words the blocked stay from it"

    card = reads._tunnel_card(tunnel, owners={})  # noqa: SLF001 — no route serves a done tunnel's card today

    assert card.failed_step is None


def test_a_tunnel_abandoned_while_blocked_at_identification_reads_no_rung_after_it_done(
    reads: CardReads, repository: TunnelRepository
) -> None:
    """The abandon ends a blocked tunnel with no rung passed: its journey stops where it stopped (row 603).

    Its wanted row is gone: « cherché », which nothing dates, is not read done either.
    """
    tunnel = _tunnel("t-abandoned", rungs=[])
    for step, now in ((Rung.INGEST, 100), (Rung.SORT, 110), (Rung.CLEAN, 120), (Rung.SCRAPE, 130)):
        tunnel.advance(step, now)
    tunnel.block(BlockReason.IDENTITY_PENDING, {}, 140)
    tunnel.done(150)
    repository.save(tunnel)

    ladder = reads.journey(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS), TunnelId("t-abandoned"))

    assert ladder is not None
    by_token = {stage.rung: stage for stage in ladder}
    assert by_token[LadderRung.SEARCHED].state is StageState.SKIPPED
    assert by_token[LadderRung.ARRIVED].state is StageState.DONE
    # How it ended: set aside on the rung it stood on, when it ended; nothing after it passed.
    assert by_token[LadderRung.IDENTIFIED].state is StageState.ASIDE
    assert by_token[LadderRung.IDENTIFIED].at == 150
    # Ended, it goes no further: what it never reached is not applicable, never « à venir » (row 866).
    assert by_token[LadderRung.SHELVED].state is StageState.SKIPPED
    assert by_token[LadderRung.VERIFIED].state is StageState.SKIPPED


def _ended_journey(reads: CardReads, tunnel: Tunnel) -> dict[LadderRung, Stage]:
    """Read a saved tunnel's journey, flattened by token (the steps of « rangé » and « enrichi » included).

    Args:
        reads: The card reads.
        tunnel: The tunnel, saved before.

    Returns:
        Every rung and step of its ladder, by token.
    """
    ladder = reads.journey(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS), tunnel.id)
    assert ladder is not None
    found: dict[LadderRung, Stage] = {}

    def collect(stages: Sequence[Stage]) -> None:
        for stage in stages:
            found[stage.rung] = stage
            collect(stage.steps)

    collect(ladder)
    return found


def test_a_tunnel_ended_standing_on_clean_was_left_before_its_identification(
    reads: CardReads, repository: TunnelRepository
) -> None:
    """Ended on its clean, a journey was never identified: « identifié » is where it was left, the sort is done."""
    tunnel = _tunnel("t-clean", rungs=[])
    for step, now in ((Rung.INGEST, 100), (Rung.SORT, 110), (Rung.CLEAN, 120)):
        tunnel.advance(step, now)
    tunnel.block(BlockReason.STEP_ERROR, {}, 130)
    tunnel.done(150)
    repository.save(tunnel)

    found = _ended_journey(reads, tunnel)

    assert (found[LadderRung.IDENTIFIED].state, found[LadderRung.IDENTIFIED].at) == (StageState.ASIDE, 150)
    assert (found[LadderRung.SORTED].state, found[LadderRung.SORTED].at) == (StageState.DONE, 120)


@pytest.mark.parametrize("stopped", [Rung.CLEANUP, Rung.ENFORCE])
def test_a_tunnel_ended_standing_on_a_later_step_of_the_sort_does_not_read_sorted_done(
    reads: CardReads, repository: TunnelRepository, stopped: Rung
) -> None:
    """« trié » spans several steps: the sort passing is not enough when the journey ended on a later one (row 603)."""
    tunnel = _tunnel("t-tidying", rungs=[])
    order = list(Rung)
    for at, step in enumerate(order[: order.index(stopped) + 1]):
        tunnel.advance(step, 100 + at)
    tunnel.block(BlockReason.STEP_ERROR, {}, 130)
    tunnel.done(150)
    repository.save(tunnel)

    found = _ended_journey(reads, tunnel)

    assert found[LadderRung.IDENTIFIED].state is StageState.DONE
    assert (found[LadderRung.SORTED].state, found[LadderRung.SORTED].at) == (StageState.ASIDE, 150)


def test_a_filed_tunnel_ended_on_its_scrape_keeps_its_filing_done(
    reads: CardReads, repository: TunnelRepository
) -> None:
    """A correction tunnel (medium filed, standing on the scrape alone) reads the filing's rungs done (row 603)."""
    tunnel = _tunnel("t-correction", rungs=[])
    tunnel.filed_path = "/library/Silo"
    tunnel.advance(Rung.SCRAPE, 100)
    tunnel.block(BlockReason.IDENTITY_PENDING, {}, 110)
    tunnel.done(150)
    repository.save(tunnel)

    found = _ended_journey(reads, tunnel)

    for token in (LadderRung.SORTED, LadderRung.TRAILER, LadderRung.SHELVED, LadderRung.METADATA, LadderRung.POSTERS):
        assert found[token].state is StageState.DONE, token
        assert found[token].at is None, token
    assert found[LadderRung.IDENTIFIED].state is StageState.ASIDE
    assert found[LadderRung.VERIFIED].state is StageState.SKIPPED


@pytest.mark.parametrize("state", [TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED])
def test_a_correction_at_its_scrape_reads_its_filing_done(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, state: TunnelState
) -> None:
    """A filed film's correction waits for a provider, or runs: the film is filed, nothing of it is on its way."""
    blocked = state is TunnelState.BLOCKED
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(
        _tunnel(
            "t-correction",
            staging_path="/disk/films/Heat (1995)",
            filed_path="/disk/films/Heat (1995)",
            rung=Rung.SCRAPE,
            state=state,
            block_reason=BlockReason.PROVIDER_UNREACHABLE if blocked else None,
            resumes=Resumes.AUTO if blocked else None,
            blocked_since=1500 if blocked else None,
            rungs=[RungEntry(Rung.SCRAPE, RungState.BLOCKED if blocked else RungState.RUNNING, 1400)],
        )
    )

    queue = reads.queue(_actor(ALICE))
    card = _only([*queue.arrivals, *queue.in_flight, *queue.blocked])

    assert _rung(card.ladder, LadderRung.SHELVED).state is StageState.DONE
    assert _rung(card.ladder, LadderRung.VERIFIED).state is StageState.PENDING


def test_a_correction_checking_plex_reads_its_filing_done(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A filed film's correction passed its scrape in place: it is filed, so nothing of it is on its way.

    It never dispatches. Read pending, its deletion said that a new version was coming (replay of 2026-12-28).
    """
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(
        _tunnel(
            "t-correction",
            staging_path="/disk/films/Heat (1995)",
            filed_path="/disk/films/Heat (1995)",
            rung=Rung.PLEX,
            state=TunnelState.BLOCKED,
            block_reason=BlockReason.PLEX_UNREACHABLE,
            resumes=Resumes.AUTO,
            blocked_since=1500,
            rungs=[*_passed(Rung.SCRAPE), RungEntry(Rung.PLEX, RungState.BLOCKED, 1400)],
        )
    )

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    assert _rung(card.ladder, LadderRung.SHELVED).state is StageState.DONE
    assert _rung(card.ladder, LadderRung.VERIFIED).state is StageState.BLOCKED


def test_a_filed_tunnel_ended_queued_on_plex_reads_verified_aside(
    reads: CardReads, repository: TunnelRepository
) -> None:
    """The Plex check not passed reads set aside, though the filing is done (row 603)."""
    tunnel = _tunnel("t-plex", rungs=[])
    for step, now in ((Rung.INGEST, 100), (Rung.SORT, 110), (Rung.SCRAPE, 120), (Rung.DISPATCH, 130), (Rung.PLEX, 140)):
        tunnel.advance(step, now)
    tunnel.filed_path = "/library/Silo"
    tunnel.wait(145)
    tunnel.done(150)
    repository.save(tunnel)

    found = _ended_journey(reads, tunnel)

    assert found[LadderRung.SHELVED].state is StageState.DONE
    assert found[LadderRung.VERIFIED].state is StageState.ASIDE
    assert found[LadderRung.VERIFIED].at == 150


@pytest.mark.parametrize(("held", "said"), [("a" * 40, "Silo.S02E05.1080p-GRP"), ("b" * 40, "Silo (2023) S02E05")])
def test_a_card_names_the_release_its_request_took_before_and_after_it_arrives(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, held: str, said: str
) -> None:
    """Arriving, the card changed to the torrent's own name; a request that took another since names it no more."""
    acquisitions.add(_acquisition(1, ALICE, release_name="Silo.S02E05.1080p-GRP", grabbed_hash=held))
    repository.save(_tunnel("t", wanted_id=1, info_hash="a" * 40, release_name="Silo (2023) S02E05"))

    (card,) = reads.queue(_actor(ALICE)).arrivals

    assert card.release == said


def test_the_acquisitions_before_a_tunnel_fill_the_three_k3_buckets(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Takeable, searching, downloading: each its bucket, on its ladder; a search that found nothing, none (row 611)."""
    acquisitions.add(_acquisition(1, ALICE, status="available", grabbed_hash=None, grabbed_at=None))
    acquisitions.add(
        _acquisition(
            2,
            ALICE,
            status="pending",
            episode=6,
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="no_candidates",
            last_search_found=0,
        )
    )
    acquisitions.add(
        _acquisition(3, ALICE, status="pending", episode=7, last_search_at=None, grabbed_hash=None, grabbed_at=None)
    )
    acquisitions.add(_acquisition(4, ALICE, episode=8, grabbed_hash="d" * 40, release_name="Silo.S02E08.1080p"))
    acquisitions.add(_acquisition(5, ALICE, status="done", episode=9))
    downloads.torrents["d" * 40] = Download(progress=0.4)

    queue = reads.queue(_actor(ALICE))

    assert [card.episode for card in queue.takeable] == [5]
    assert queue.blocked == ()
    assert [card.episode for card in queue.in_flight] == [7, 8]
    assert queue.arrivals == ()
    takeable = _only(queue.takeable)
    assert _rung(takeable.ladder, LadderRung.SEARCHED).state is StageState.DONE
    assert _rung(takeable.ladder, LadderRung.GRABBED).state is StageState.PENDING
    downloading = queue.in_flight[1]
    assert _rung(downloading.ladder, LadderRung.GRABBED).state is StageState.DONE
    assert _rung(downloading.ladder, LadderRung.DOWNLOADING).state is StageState.NOW
    assert downloading.release == "Silo.S02E08.1080p"
    assert downloading.journey_id is None
    never_searched = queue.in_flight[0]
    assert _rung(never_searched.ladder, LadderRung.SEARCHED).state is StageState.PENDING


def test_a_verdict_kept_with_no_date_is_a_search_made(reads: CardReads, acquisitions: FakeAcquisitions) -> None:
    """A film v0 refused, carried due at once: « à traiter » says why, under a rung that read « to be searched »."""
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            kind=TunnelKind.MOVIE,
            status="pending",
            last_search_at=None,
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="all_filtered",
            last_search_found=0,
        )
    )

    refused = _only(reads.queue(_actor(ALICE)).blocked)

    searched = _rung(refused.ladder, LadderRung.SEARCHED)
    assert (searched.state, searched.at, refused.all_filtered) == (StageState.DONE, None, True)


@pytest.mark.parametrize(
    ("kept", "reason"),
    [
        ("seed_only", StageWait.KEPT_FOR_SEEDING),
        ("ratio", StageWait.KEPT_FOR_SEEDING),
        ("seed_pure", StageWait.KEPT_FOR_SEEDING),
        ("not_own", StageWait.NOT_OWN),
    ],
)
def test_a_complete_download_the_triage_keeps_waits_at_arrived_for_a_hand(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads, kept: str, reason: StageWait
) -> None:
    """A download complete that the arrival watch will never take says so, where a person can act on it.

    Seen on the preprod (the film « Avatar 5 »): the wanted row ``grabbed``, the download complete, no tunnel.
    Its card stood under « En vol » at « étape 5 sur 8 » with no reason, then on no screen at all (row 866):
    its request stayed open for ever and nothing said why. It waits at « arrivé », its reason named, in
    « À traiter »; « téléchargé » is dated by the client.
    """
    acquisitions.add(_acquisition(1, ALICE, episode=5, grabbed_hash="k" * 40))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="d" * 40))
    downloads.torrents["k" * 40] = Download(progress=1.0, kept=kept, completed_at=1_700_000_900)
    downloads.torrents["d" * 40] = Download(progress=1.0)

    queue = reads.queue(_actor(ALICE))

    assert [card.wanted_id for card in queue.in_flight] == [2]
    assert (queue.takeable, queue.arrivals) == ((), ())
    card = _only(queue.blocked)
    assert card.wanted_id == 1
    downloaded = _rung(card.ladder, LadderRung.DOWNLOADING)
    assert (downloaded.state, downloaded.at) == (StageState.DONE, 1_700_000_900)
    arrived = _rung(card.ladder, LadderRung.ARRIVED)
    assert (arrived.state, arrived.reason, arrived.resumes) == (StageState.WAITING, reason, Resumes.HAND)
    assert arrived.blocked_since == 1_700_000_900
    assert _rung(card.ladder, LadderRung.IDENTIFIED).state is StageState.PENDING


def test_a_season_whose_complete_pack_the_triage_keeps_waits_for_a_hand(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """A season fallen back on a pack kept for seeding waits at « arrivé » too, never on no screen."""
    acquisitions.add(
        _acquisition(1, ALICE, kind=TunnelKind.SEASON, status="fallback_episodes", episode=None, grabbed_hash="e" * 40)
    )
    downloads.torrents["e" * 40] = Download(progress=1.0, kept="seed_only")

    queue = reads.queue(_actor(ALICE))

    assert queue.in_flight == ()
    arrived = _rung(_only(queue.blocked).ladder, LadderRung.ARRIVED)
    assert (arrived.state, arrived.reason) == (StageState.WAITING, StageWait.KEPT_FOR_SEEDING)
    assert arrived.blocked_since is None


def test_a_season_pack_the_triage_keeps_is_one_card_not_one_per_absorbed_episode(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """One pack kept is one card in « À traiter »: the season's, which says it for its episodes.

    Each absorbed episode took the season's ladder, « arrivé » waiting for a hand: the screen drew one card per
    episode beside the season's, and its badge counted them all, for one torrent to untag.
    """
    acquisitions.add(_acquisition(10, ALICE, kind=TunnelKind.SEASON, episode=None, grabbed_hash="c" * 40))
    for wanted_id, episode in ((11, 1), (12, 2), (13, 3)):
        acquisitions.add(
            _acquisition(
                wanted_id, ALICE, status="absorbed", absorbed_by=10, episode=episode, grabbed_hash=None, grabbed_at=None
            )
        )
    downloads.torrents["c" * 40] = Download(progress=1.0, kept="seed_only", completed_at=1_700_000_900)

    queue = reads.queue(_actor(ALICE))

    assert _only(queue.blocked).wanted_id == 10
    assert (queue.takeable, queue.in_flight, queue.arrivals) == ((), (), ())


def test_an_episode_absorbed_by_a_pack_still_downloading_keeps_its_card(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Only a pack the triage keeps says it alone: a kept pack still downloading leaves its episodes in flight."""
    acquisitions.add(_acquisition(10, ALICE, kind=TunnelKind.SEASON, episode=None, grabbed_hash="c" * 40))
    acquisitions.add(_acquisition(11, ALICE, status="absorbed", absorbed_by=10, grabbed_hash=None, grabbed_at=None))
    downloads.torrents["c" * 40] = Download(progress=0.4, kept="seed_only")

    queue = reads.queue(_actor(ALICE))

    assert queue.blocked == ()
    assert [card.wanted_id for card in queue.in_flight] == [10, 11]


def test_an_episode_absorbed_by_a_kept_pack_its_reader_cannot_see_keeps_its_card(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """The season's card says it for its episodes only where the reader is served it: nothing is left unsaid."""
    acquisitions.add(_acquisition(10, BOB, kind=TunnelKind.SEASON, episode=None, grabbed_hash="c" * 40))
    acquisitions.add(_acquisition(11, ALICE, status="absorbed", absorbed_by=10, grabbed_hash=None, grabbed_at=None))
    downloads.torrents["c" * 40] = Download(progress=1.0, kept="seed_only")

    queue = reads.queue(_actor(ALICE))

    assert queue.blocked == ()
    assert _only(queue.in_flight).wanted_id == 11


def test_a_journey_the_triage_closed_is_one_card_until_its_closure_is_seen(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """A torrent marked after its tunnel opened: the closure card says it, alone, then the waiting card does.

    The ingest closes the tunnel ``kept_for_seeding`` and the wanted row stays ``grabbed``: « Clos — à lire »
    drew the closure and the card of the same download waiting for a hand, two cards for one medium.
    """
    acquisitions.add(_acquisition(1, ALICE))
    downloads.torrents["a" * 40] = Download(progress=1.0, kept="seed_only")
    closed = _tunnel("t-kept", rungs=_passed(Rung.INGEST), rung=Rung.INGEST)
    closed.state = TunnelState.RUNNING
    closed.close(ClosureReason.KEPT_FOR_SEEDING, None, 300)
    repository.save(closed)

    unseen = reads.queue(_actor(ALICE))

    assert _only(unseen.arrivals).closure is not None
    assert (unseen.takeable, unseen.blocked, unseen.in_flight) == ((), (), ())

    repository.mark_seen(closed.id, ALICE, now=310)
    seen = reads.queue(_actor(ALICE))

    assert seen.arrivals == ()
    assert _only(seen.blocked).wanted_id == 1


def test_a_closure_of_an_older_torrent_does_not_hide_the_kept_download_grabbed_since(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """The closure card is the closed torrent's: a release grabbed again since is another download, said too."""
    acquisitions.add(_acquisition(1, ALICE, grabbed_hash="b" * 40))
    downloads.torrents["b" * 40] = Download(progress=1.0, kept="seed_only")
    closed = _tunnel("t-old", rungs=_passed(Rung.INGEST), rung=Rung.INGEST)
    closed.state = TunnelState.RUNNING
    closed.close(ClosureReason.TORRENT_REMOVED, None, 300)
    repository.save(closed)

    queue = reads.queue(_actor(ALICE))

    assert _only(queue.arrivals).closure is not None
    assert _only(queue.blocked).wanted_id == 1


def test_a_kept_torrent_still_downloading_is_in_flight(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """A torrent marked while it downloads is on its way until it is complete: nothing arrived yet."""
    acquisitions.add(_acquisition(1, ALICE, episode=5, grabbed_hash="k" * 40))
    downloads.torrents["k" * 40] = Download(progress=0.4, kept="seed_only")

    queue = reads.queue(_actor(ALICE))

    assert queue.blocked == ()
    card = _only(queue.in_flight)
    assert _rung(card.ladder, LadderRung.DOWNLOADING).state is StageState.NOW
    assert _rung(card.ladder, LadderRung.ARRIVED) == Stage(LadderRung.ARRIVED, StageState.PENDING)


def test_a_kept_download_of_a_medium_the_library_holds_has_no_card(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """The library holds it: nothing waits for a hand, its follow says « À jour »."""
    acquisitions.add(_acquisition(1, ALICE, episode=5, grabbed_hash="k" * 40, owned=True))
    downloads.torrents["k" * 40] = Download(progress=1.0, kept="seed_only")

    queue = reads.queue(_actor(ALICE))

    assert (queue.takeable, queue.blocked, queue.in_flight, queue.arrivals) == ((), (), (), ())


def test_a_complete_download_is_dated_by_the_client(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """« téléchargé fait » carries the client's completion date when the client gives one."""
    acquisitions.add(_acquisition(1, ALICE, episode=5, grabbed_hash="d" * 40))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="e" * 40))
    downloads.torrents["d" * 40] = Download(progress=1.0, completed_at=1_700_000_900)
    downloads.torrents["e" * 40] = Download(progress=1.0)

    dated, undated = reads.queue(_actor(ALICE)).in_flight

    assert _rung(dated.ladder, LadderRung.DOWNLOADING).at == 1_700_000_900
    assert _rung(undated.ladder, LadderRung.DOWNLOADING).at is None
    assert _rung(dated.ladder, LadderRung.ARRIVED) == Stage(LadderRung.ARRIVED, StageState.PENDING)


def test_a_season_fallen_back_to_episodes_is_in_flight_while_the_client_holds_its_torrent(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Row 588: a ``fallback_episodes`` row whose torrent the client still holds is on no screen no more.

    The row is at its end, but its torrent is not: « En cours » lists it while it lives, and no
    longer once the client lets it go.
    """
    acquisitions.add(
        _acquisition(1, ALICE, kind=TunnelKind.SEASON, status="fallback_episodes", episode=None, grabbed_hash="e" * 40)
    )
    acquisitions.add(
        _acquisition(2, ALICE, kind=TunnelKind.SEASON, status="fallback_episodes", episode=None, grabbed_hash="f" * 40)
    )
    acquisitions.add(_acquisition(3, ALICE, status="fallback_episodes", grabbed_hash=None, grabbed_at=None))
    downloads.torrents["e" * 40] = Download(progress=1.0)

    queue = reads.queue(_actor(ALICE))

    assert [card.wanted_id for card in queue.in_flight] == [1]
    assert (queue.takeable, queue.blocked) == ((), ())
    held = _only(queue.in_flight)
    assert _rung(held.ladder, LadderRung.GRABBED).state is StageState.DONE
    assert _rung(held.ladder, LadderRung.DOWNLOADING).state is StageState.DONE


def test_a_season_fallen_back_to_episodes_is_in_flight_only_while_no_tunnel_holds_its_torrent(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Row 627: the lift is keyed on the torrent: a tunnel of its current hash, in any state, ends it.

    A done tunnel filed the pack (wanted 219's shape, Chernobyl S01, still seeding); a closed one abandoned it.
    A regrab is a new torrent: lifted again until its own tunnel opens. A row no tunnel ever carried (as v0's,
    carried by the reprise without tunnels) whose provenance says the pack was dispatched is filed too. What
    the lift is still for: a season the cutoff fell back to its episodes while its pack is still coming.
    """
    season = {"kind": TunnelKind.SEASON, "status": "fallback_episodes", "season": 1, "episode": None}
    acquisitions.add(_acquisition(219, ALICE, grabbed_hash="1" * 40, **season))  # done tunnel of its torrent
    acquisitions.add(_acquisition(220, ALICE, grabbed_hash="2" * 40, **season))  # closed tunnel, torrent held
    acquisitions.add(_acquisition(221, ALICE, grabbed_hash="3" * 40, **season))  # regrab after a done tunnel
    acquisitions.add(_acquisition(222, ALICE, grabbed_hash="4" * 40, dispatched=True, **season))  # no tunnel, filed
    acquisitions.add(_acquisition(223, ALICE, grabbed_hash="5" * 40, **season))  # no tunnel, pack still coming
    tunnel = {"kind": TunnelKind.SEASON, "season": 1, "episode": None}
    repository.save(
        _tunnel("t-filed", info_hash="1" * 40, wanted_id=219, rungs=_passed(*Rung), state=TunnelState.DONE, **tunnel)
    )
    repository.save(
        _tunnel(
            "t-closed",
            info_hash="2" * 40,
            wanted_id=220,
            state=TunnelState.CLOSED,
            closure_reason=ClosureReason.FILES_ABSENT,
            closed_at=150,
            **tunnel,
        )
    )
    repository.save(
        _tunnel("t-first", info_hash="9" * 40, wanted_id=221, rungs=_passed(*Rung), state=TunnelState.DONE, **tunnel)
    )
    for info_hash in ("1" * 40, "2" * 40, "3" * 40, "4" * 40, "5" * 40):
        downloads.torrents[info_hash] = Download(progress=1.0)

    assert [card.wanted_id for card in reads.queue(_actor(ALICE)).in_flight] == [221, 223]


def test_an_acquisition_with_a_tunnel_is_carried_by_its_tunnels_card(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """One card per acquisition once its tunnel opened: the arrival, never a K3 card beside it."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(_tunnel("t-1"))

    queue = reads.queue(_actor(ALICE))

    assert queue.in_flight == ()
    assert _only(queue.arrivals).journey_id == "t-1"
    assert _rung(queue.arrivals[0].ladder, LadderRung.ARRIVED).state is StageState.WAITING


def test_the_staging_buckets_hold_the_staged_tunnels_by_media_id(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """Stuck, moving and settled: each staged tunnel once, keyed by ``media_id_for`` of its folder."""
    for episode in (5, 6, 7):
        folders.held.append(StagedFolder(f"/staging/001-TV Shows/Silo S02E0{episode}", series=True))
    acquisitions.add(_acquisition(1, ALICE))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="b" * 40))
    acquisitions.add(_acquisition(3, ALICE, episode=7, grabbed_hash="c" * 40))
    repository.save(
        _tunnel(
            "t-stuck",
            rung=Rung.SCRAPE,
            state=TunnelState.BLOCKED,
            block_reason=BlockReason.IDENTITY_PENDING,
            resumes=Resumes.HAND,
            blocked_since=150,
            staging_path="/staging/001-TV Shows/Silo S02E05",
        )
    )
    repository.save(
        _tunnel(
            "t-moving",
            info_hash="b" * 40,
            wanted_id=2,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            staging_path="/staging/001-TV Shows/Silo S02E06",
        )
    )
    repository.save(
        _tunnel(
            "t-settled",
            info_hash="c" * 40,
            wanted_id=3,
            rung=Rung.PLEX,
            state=TunnelState.RUNNING,
            staging_path="/staging/001-TV Shows/Silo S02E07",
        )
    )

    staging = reads.staging(_actor(ALICE))

    assert [card.journey_id for card in staging.stuck] == ["t-stuck"]
    assert [card.journey_id for card in staging.moving] == ["t-moving"]
    assert [card.journey_id for card in staging.settled] == ["t-settled"]
    relative = unicodedata.normalize("NFC", "001-TV Shows/Silo S02E05")
    assert staging.stuck[0].media_id == hashlib.sha1(relative.encode()).hexdigest()[:16]  # noqa: S324 — an id
    assert reads.staging(_actor(BOB)).stuck == ()


@pytest.mark.parametrize("staged", [True, False], ids=["folder-staged", "folder-gone"])
def test_a_tunnel_card_names_its_staged_medium_only_while_the_staging_lists_its_folder(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    folders: FakeFolders,
    staged: bool,
) -> None:
    """Both reads: ``media_id`` is the folder's while the staging lists it, ``None`` once it left (row 106).

    The tunnel's ``staging_path`` stays its last once its folder left by hand; an id derived from it
    alone would address a folder that is gone. The tunnel is short of its filing: a filed one names
    no staged medium whatever the staging lists (``test_a_new_folder_at_a_filed_tunnels_path_has_its_own_card``).
    """
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(_tunnel("t-1", rung=Rung.VERIFY, state=TunnelState.RUNNING))
    if staged:
        folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))

    arrival = _only(reads.queue(_actor(ALICE)).arrivals)
    moving = _only(reads.staging(_actor(ALICE)).moving)

    expected = media_id_for("001-TV Shows/Silo") if staged else None
    assert (arrival.media_id, moving.media_id) == (expected, expected)


@pytest.mark.parametrize(
    "older",
    [
        {"rung": Rung.SORT, "state": TunnelState.RUNNING},
        {"state": TunnelState.CLOSED, "closure_reason": ClosureReason.FILES_ABSENT, "closed_at": 150},
    ],
    ids=["older-open", "older-closed"],
)
def test_an_older_tunnel_names_no_medium_once_a_later_one_takes_its_path(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    folders: FakeFolders,
    older: dict[str, object],
) -> None:
    """Two tunnels on one path: the folder listed there is the later one's, never the older card's (row 106).

    A ``mediaId`` is a hash of the folder's path, so the next release filed in a folder of the same
    name lists at the older tunnel's ``staging_path``; the older card serving that id would let a
    verb move or destroy the later medium.
    """
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(_tunnel("t-old", created_at=100, **older))
    repository.save(
        _tunnel(
            "t-new",
            created_at=200,
            info_hash="b" * 40,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            release_name="Silo.S02E06",
        )
    )
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))
    staged = media_id_for("001-TV Shows/Silo")

    arrivals = {card.journey_id: card.media_id for card in reads.queue(_actor(ALICE)).arrivals}
    moving = {card.journey_id: card.media_id for card in reads.staging(_actor(ALICE)).moving}

    assert arrivals == {"t-old": None, "t-new": staged}
    assert moving.get("t-new") == staged
    assert moving.get("t-old") is None


def _beside(one: Tunnel, release: str) -> Tunnel:
    """Another journey dropped by hand in the same folder, later.

    Args:
        one: The first.
        release: Its release.

    Returns:
        It.
    """
    return replace(one, id=TunnelId("t-late"), created_at=one.created_at + 100, release_name=release)


def test_each_journey_waiting_on_a_folder_s_one_decision_names_that_folder(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """The decision was reachable from the latest card only: the older one named no staged medium."""
    first = _tunnel(
        "t-early",
        info_hash=None,
        wanted_id=None,
        media_key=None,
        rung=Rung.SCRAPE,
        state=TunnelState.BLOCKED,
        block_reason=BlockReason.IDENTITY_PENDING,
        blocked_since=120,
        release_name="Silo.S01E01",
    )
    repository.save(first)
    repository.save(_beside(first, "Silo.S01E02"))
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))
    staged = media_id_for("001-TV Shows/Silo")
    reader = _actor(ALICE, Right.ACQUISITION_SEE_OTHERS)

    assert {card.journey_id: card.media_id for card in reads.staging(reader).stuck} == {
        "t-early": staged,
        "t-late": staged,
    }


def test_the_card_of_a_shared_folder_names_the_show_and_everything_it_holds(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """« Silo.S01E02 » named a folder that held S01E01 too, which an act on the card took with it."""
    first = _tunnel("t-early", info_hash=None, wanted_id=None, media_key=None, release_name="Silo.S01E01")
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))
    repository.save(first)
    held = ["Season 01/Silo.S01E01.mkv"]
    reads._videos = lambda folder: held
    reader = _actor(ALICE, Right.ACQUISITION_SEE_OTHERS)

    [alone] = reads.staging(reader).moving
    assert (alone.title, alone.folder_holds) == ("Silo.S01E01", ())

    held.append("Season 01/Silo.S01E02.mkv")
    repository.save(_beside(first, "Silo.S01E02"))

    late = next(card for card in reads.staging(reader).moving if card.journey_id == "t-late")
    assert (late.title, late.folder_holds, late.media_id) == (
        "Silo",
        ("S01E01", "S01E02"),
        media_id_for("001-TV Shows/Silo"),
    )


def test_a_card_says_what_its_scrape_left_for_a_person(reads: CardReads, repository: TunnelRepository) -> None:
    """A subtitle left aside was said in Système's history alone; another journey's card says nothing of it."""
    left = StepReason(StepReasonCode.SCRAPE_SUBTITLE_LEFT, {"name": "Silo", "files": ["Subs/eng.srt"]})
    told = _tunnel("t-told", info_hash=None, wanted_id=None, media_key=None, release_name="Silo.S01E01")
    repository.save(told)
    repository.save(_beside(told, "Dune.2021"))
    reads._remarks = lambda tunnel_id: (left,) if tunnel_id == "t-told" else ()

    cards = {card.journey_id: card for card in reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).arrivals}

    assert {one: card.remarks for one, card in cards.items()} == {"t-told": (left,), "t-late": ()}
    served = QueueCardModel.from_card(cards["t-told"]).model_dump(by_alias=True, exclude_none=True)
    assert served["remarks"] == [{"code": "step.scrape.subtitle_left", "params": left.params}]
    assert "remarks" not in QueueCardModel.from_card(cards["t-late"]).model_dump(by_alias=True, exclude_unset=True)


@pytest.mark.parametrize("episode", [1, None], ids=["an-episode", "a-whole-season"])
@pytest.mark.parametrize("stands", ["moving", "blocked", "set aside"])
def test_the_card_of_a_shared_folder_keeps_the_season_and_episode_of_its_journey(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders, stands: str, episode: int | None
) -> None:
    """Without them the lists took it for any other card of its show, and a season asked was offered again."""
    states: dict[str, dict[str, object]] = {
        "moving": {},
        "blocked": {"state": TunnelState.BLOCKED, "block_reason": BlockReason.IDENTITY_PENDING, "blocked_since": 120},
        "set aside": {"state": TunnelState.DONE, "block_reason": BlockReason.IDENTITY_PENDING},
    }
    first = _tunnel(
        "t-early",
        info_hash=None,
        wanted_id=None,
        season=1,
        episode=episode,
        release_name="Silo.S01",
        rung=Rung.SCRAPE,
        **states[stands],
    )
    late = replace(_beside(first, "Silo.S01E02"), episode=2)
    repository.save(first)
    repository.save(late)
    show = StagedFolder("/staging/001-TV Shows/Silo", series=True)
    folders.held.append(show)
    reads._videos = lambda folder: ["Season 01/Silo.S01E01.mkv", "Season 01/Silo.S01E02.mkv"]

    buckets = reads.staging(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS))

    [card] = [one for one in (*buckets.moving, *buckets.stuck) if one.folder_holds and one.journey_id == "t-late"]
    assert (card.season, card.episode, card.folder_holds) == (1, 2, ("S01E01", "S01E02"))
    owners = {media_id_for("001-TV Shows/Silo"): "t-early"}
    early = reads._tunnel_card(first, show, owners=owners)
    assert (early.season, early.episode, early.folder_holds) == (1, episode, ("S01E01", "S01E02"))


def test_the_card_of_a_shared_folder_names_no_file_of_a_requester_its_reader_does_not_see(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """Alice's episode and one a stopped journey of the owner's left there: her card does not list both."""
    acquisitions.add(_acquisition(1, ALICE))
    mine = _tunnel("t-alice", release_name="Silo.S01E01")
    theirs = replace(mine, id=TunnelId("t-other"), created_at=mine.created_at - 100, info_hash="d" * 40, wanted_id=None)
    theirs.close(ClosureReason.SUPERSEDED, "another", 200)
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))
    repository.save(theirs)
    repository.save(mine)
    reads._videos = lambda folder: ["Season 01/Silo.S01E01.mkv", "Season 01/Silo.S01E02.mkv"]

    [card] = reads.staging(_actor(ALICE)).moving
    assert (card.journey_id, card.folder_holds) == ("t-alice", ())
    [card] = reads.staging(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).moving
    assert card.folder_holds == ("S01E01", "S01E02")
    [hers, owners] = reads.folder_askers("/staging/001-TV Shows/Silo", [mine, theirs])
    assert ALICE in hers and ALICE not in owners


@pytest.mark.parametrize("stands", ["blocked", "set aside"])
def test_the_journeys_a_folder_holds_are_named_to_who_sees_them(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders, stands: str
) -> None:
    """Alice's season and one of the owner's at rest on it: her card is silent on it; the Admin's names both."""
    acquisitions.add(_acquisition(1, ALICE))
    at_rest = {"state": TunnelState.DONE} if stands == "set aside" else {"state": TunnelState.BLOCKED}
    theirs = _tunnel(
        "t-early",
        info_hash="d" * 40,
        wanted_id=None,
        season=2,
        rung=Rung.SCRAPE,
        block_reason=BlockReason.IDENTITY_PENDING,
        **at_rest,
    )
    mine = replace(_beside(theirs, "Silo.S01"), info_hash="e" * 40, wanted_id=1, season=1)
    repository.save(theirs)
    repository.save(mine)
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))

    def named(actor: Actor) -> tuple[str, ...]:
        """The journeys the latest one's card names."""
        [card] = [one for one in reads.queue(actor).arrivals if one.journey_id == "t-late"]
        return tuple(one.journey_id for one in card.folder_journeys)

    assert named(_actor(ALICE)) == ()
    assert named(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)) == ("t-early", "t-late")


def test_a_folder_is_asked_for_by_whoever_its_downloads_were_grabbed_for(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """A journey that names no request carries Alice's download: she was refused her own folder."""
    wanted = _acquisition(1, ALICE)
    acquisitions.add(wanted)
    batch = _tunnel("t-batch", info_hash=None, wanted_id=None, media_key=wanted.media_key)
    repository.save(batch)
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))
    acquisitions.staged["/staging/001-TV Shows/Silo"] = [wanted]

    askers = reads.folder_askers("/staging/001-TV Shows/Silo", [batch])

    assert askers and all(ALICE in one for one in askers)

    acquisitions.staged["/staging/001-TV Shows/Silo"].append(_acquisition(2, BOB))
    assert any(ALICE not in one for one in reads.folder_askers("/staging/001-TV Shows/Silo", [batch]))


def test_a_tunnel_whose_folder_was_seen_gone_names_no_medium_listed_at_its_name(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    folders: FakeFolders,
) -> None:
    """A tunnel whose folder was recorded gone names none, though a new folder came at its name (row 106)."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(
        _tunnel(
            "t-1",
            state=TunnelState.CLOSED,
            closure_reason=ClosureReason.SUPERSEDED,
            closed_at=150,
            folder_left_at=160,
        )
    )
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))

    assert _only(reads.queue(_actor(ALICE)).arrivals).media_id is None


@pytest.mark.parametrize(
    ("fields", "bucket"),
    [
        ({"rung": Rung.PLEX, "state": TunnelState.QUEUED}, "settled"),
        ({"rung": Rung.PLEX, "state": TunnelState.RUNNING}, "settled"),
        ({"rung": Rung.PLEX, "state": TunnelState.BLOCKED, "block_reason": BlockReason.PLEX_MATCH}, "settled"),
        ({"rung": Rung.DISPATCH, "state": TunnelState.RUNNING, "filed_path": "/disk1/tv shows/Silo"}, "moving"),
    ],
    ids=["plex_waiting", "plex_running", "plex_blocked", "filed_on_dispatch"],
)
def test_a_new_folder_at_a_filed_tunnels_path_has_its_own_card(
    reads: CardReads,
    repository: TunnelRepository,
    folders: FakeFolders,
    fields: dict[str, object],
    bucket: str,
) -> None:
    """A filed tunnel carries no staged folder: one staged at its old name is another medium, with its own card."""
    repository.save(_tunnel("t-filed", wanted_id=None, kind=None, **fields))
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))
    owner = _actor(OWNER, Right.ACQUISITION_SEE_OTHERS)

    staging = reads.staging(owner)

    cards = [*staging.stuck, *staging.moving, *staging.settled]
    new = _only([card for card in cards if card.journey_id is None])
    assert new in staging.moving
    assert (new.media_id, new.series) == (media_id_for("001-TV Shows/Silo"), True)
    filed = _only([card for card in cards if card.journey_id == "t-filed"])
    assert filed in getattr(staging, bucket)
    # Its medium left the staging: no staging id, and nothing of the folder now at its old name.
    assert (filed.media_id, filed.series) == (None, False)
    assert _only(reads.queue(owner).arrivals).media_id is None


def test_the_shelving_step_is_done_only_once_the_dispatch_filed(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Verify passed, the trailers running: « rangé » › ``shelved`` is not done until the dispatch files."""
    acquisitions.add(_acquisition(1, ALICE))
    climbed = (Rung.INGEST, Rung.SORT, Rung.CLEAN, Rung.SCRAPE, Rung.CLEANUP, Rung.ENFORCE, Rung.VERIFY)
    repository.save(
        _tunnel(
            "t-trailers",
            rung=Rung.TRAILERS,
            state=TunnelState.RUNNING,
            rungs=[*_passed(*climbed), RungEntry(Rung.TRAILERS, RungState.RUNNING, 170)],
        )
    )
    repository.save(
        _tunnel(
            "t-verify",
            info_hash="b" * 40,
            rung=Rung.VERIFY,
            state=TunnelState.RUNNING,
            rungs=[*_passed(*climbed[:-1]), RungEntry(Rung.VERIFY, RungState.RUNNING, 160)],
        )
    )

    arrivals = {card.journey_id: card for card in reads.queue(_actor(ALICE)).arrivals}
    on_trailers = _rung(_rung(arrivals["t-trailers"].ladder, LadderRung.SHELVED).steps, LadderRung.SHELVED)
    on_verify = _rung(_rung(arrivals["t-verify"].ladder, LadderRung.SHELVED).steps, LadderRung.SHELVED)

    assert on_trailers.state is StageState.PENDING
    assert on_verify.state is StageState.NOW


@pytest.mark.parametrize(
    ("outcome", "found", "bucket"),
    [
        ("trackers_unavailable", None, "none"),
        ("circuit_open", None, "none"),
        ("no_seeders", None, "none"),
        ("search_api_error", None, "none"),
        ("available", 2, "takeable"),
        ("no_candidates", 0, "none"),
        ("no_matching_episode", 0, "none"),
        ("tracker_auth", None, "blocked"),
    ],
    ids=[
        "outage-over",
        "open-circuit-over",
        "no-seeders",
        "api-error",
        "found",
        "nothing",
        "no-such-episode",
        "broken-key",
    ],
)
def test_a_searched_row_is_bucketed_as_k3_reads_its_verdict(
    reads: CardReads, acquisitions: FakeAcquisitions, outcome: str, found: int | None, bucket: str
) -> None:
    """A verdict that found takes, a release not found is in no bucket, nor a search that did not conclude.

    A broken key waits on the operator's settings: it stays blocked (amended ruling, line 255). A search that
    found nothing is in no bucket: nothing is in flight and nothing waits on the operator (row 611). Nor is a
    search that did not conclude, no tracker that does not answer holding it now: nothing moves (row 892).

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
        outcome: The last search's outcome.
        found: The takeable candidates it counted.
        bucket: The bucket the row belongs in.
    """
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            status="pending",
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome=outcome,
            last_search_found=found,
        )
    )

    queue = reads.queue(_actor(ALICE))

    assert {name: len(getattr(queue, name)) for name in ("takeable", "blocked", "in_flight")} == {
        name: int(name == bucket) for name in ("takeable", "blocked", "in_flight")
    }


@pytest.mark.parametrize("kind", [TunnelKind.SEASON, TunnelKind.EPISODE, TunnelKind.MOVIE])
def test_a_wanted_whose_search_found_no_release_is_neither_in_flight_nor_on_the_operator(
    reads: CardReads, acquisitions: FakeAcquisitions, kind: TunnelKind
) -> None:
    """Ruling Q7: a release not found yet is no block; the auditor's ruling A (row 611) keeps it out of « En cours ».

    The Rookie's eight seasons, searched with nothing found, filled « À traiter » (row 393); filed under
    « En vol » they filled « En cours » with rows that move nothing. What found nothing is read on the follow.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
        kind: The wanted's kind: a season, an episode or a film.
    """
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            kind=kind,
            status="pending",
            season=None if kind is TunnelKind.MOVIE else 2,
            episode=5 if kind is TunnelKind.EPISODE else None,
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="no_candidates",
            last_search_found=0,
        )
    )

    queue = reads.queue(_actor(ALICE))

    assert queue.blocked == ()
    assert queue.in_flight == ()
    assert queue.takeable == ()


def test_a_row_whose_search_found_nothing_is_not_served_among_the_cards(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Row 611, ruling A: a search that found nothing leaves « En cours »; an outage's row stays, saying no verdict.

    Args:
        repository: The tunnels.
        acquisitions: K3's acquisitions.
    """
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            status="pending",
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="no_candidates",
            last_search_found=0,
            next_search_at=999,
        )
    )
    acquisitions.add(
        _acquisition(
            2,
            ALICE,
            status="pending",
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="trackers_unavailable",
        )
    )

    reads = _outage_reads(repository, acquisitions, FakeTrackers([TrackerDown("c411", since=500)]))

    cards = {card.wanted_id: card for card in reads.queue(_actor(ALICE)).in_flight}

    assert set(cards) == {2}
    assert (cards[2].found_nothing, cards[2].next_search_at) == (False, None)


@pytest.mark.parametrize(
    ("outcome", "found", "bucket"),
    [
        (None, None, "in_flight"),
        ("no_seeders", None, "in_flight"),
        ("no_candidates", 0, "none"),
        ("all_filtered", 0, "blocked"),
    ],
    ids=["first-search", "inconclusive-before", "nothing-before", "filtered-before"],
)
def test_a_searching_row_reads_its_last_verdict_as_its_follow_does(
    reads: CardReads, acquisitions: FakeAcquisitions, outcome: str | None, found: int | None, bucket: str
) -> None:
    """Row 891: a search running is « en vol » only where « Suivis » reads it so, never over « En attente de torrent ».

    A first search, or one after a verdict that did not conclude, is in motion now. A search after a release not
    found leaves the row where the follow reads it, waiting: in no bucket; after releases the profile rejected, in
    « À traiter », where it stood before the pass claimed it.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
        outcome: The verdict of the search before the one running.
        found: The takeable candidates it counted.
        bucket: The bucket the row belongs in.
    """
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            status="searching",
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome=outcome,
            last_search_found=found,
        )
    )

    queue = reads.queue(_actor(ALICE))

    assert {name: len(getattr(queue, name)) for name in ("takeable", "blocked", "in_flight")} == {
        name: int(name == bucket) for name in ("takeable", "blocked", "in_flight")
    }


@pytest.mark.parametrize(
    ("kind", "status"),
    [(TunnelKind.EPISODE, "grabbed"), (TunnelKind.EPISODE, "pending"), (TunnelKind.MOVIE, "searching")],
    ids=["episode-stale-grab", "episode-never-searched", "film-searching"],
)
def test_a_film_or_episode_the_library_holds_is_in_no_bucket(
    reads: CardReads, acquisitions: FakeAcquisitions, kind: TunnelKind, status: str
) -> None:
    """Row 891: « Suivis » reads an owned film or episode « À jour »; « En cours » does not draw it « en vol ».

    Ownership beats everything (``derive_episode_state``): a row still open on it is a phantom.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
        kind: The row's kind.
        status: The row's status.
    """
    acquisitions.add(
        _acquisition(1, ALICE, kind=kind, status=status, last_search_at=None, last_search_outcome=None, owned=True)
    )

    queue = reads.queue(_actor(ALICE))

    assert (queue.takeable, queue.blocked, queue.in_flight) == ((), (), ())


def test_a_row_whose_releases_all_failed_the_profile_stays_blocked_and_says_it_searched(
    reads: CardReads, acquisitions: FakeAcquisitions
) -> None:
    """Row 616: an ``all_filtered`` row stays in « À traiter », its card standing on « cherché », never « attrape ».

    Releases exist and his profile rejects them all, so only he lifts it (the auditor's ruling of 2026-12-22): the
    row is blocked, but nothing is being grabbed, so the card says the search concluded — and says why, apart from
    a search that found nothing.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
    """
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            status="pending",
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="all_filtered",
            last_search_found=0,
            next_search_at=999,
        )
    )

    queue = reads.queue(_actor(ALICE))

    card = _only(queue.blocked)
    assert queue.in_flight == ()
    assert (card.found_nothing, card.all_filtered, card.next_search_at) == (True, True, 999)


@pytest.mark.parametrize("listed", [True, False])
@pytest.mark.parametrize(
    ("row", "own_card"),
    [
        ({}, False),
        ({"status": "pending", "grabbed_hash": None, "grabbed_at": None}, True),
        ({"grabbed_hash": "b" * 40}, True),
    ],
    ids=["same torrent", "searched again", "another release"],
)
def test_a_row_searched_again_after_its_folder_was_left_as_it_is_has_its_own_card(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    folders: FakeFolders,
    listed: bool,
    row: dict[str, object],
    own_card: bool,
) -> None:
    """The set-aside card says its own torrent's row only: a request on its way again is never on no screen.

    Args:
        reads: The reads.
        repository: The tunnels.
        acquisitions: K3's acquisitions.
        folders: The staging's folders.
        listed: Whether the staging still lists the folder.
        row: What the wanted row holds beside its defaults.
        own_card: Whether the row is on its way again.
    """
    if listed:
        folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", TunnelKind.SEASON))
    acquisitions.add(_acquisition(1, ALICE, **row))
    tunnel = _tunnel("t-aside", rung=Rung.SCRAPE, state=TunnelState.RUNNING)
    tunnel.block(BlockReason.IDENTITY_PENDING, {"trigger": "no_match"}, 200)
    tunnel.done(300)
    assert tunnel.set_aside
    repository.save(tunnel)

    queue = reads.queue(_actor(ALICE))

    assert [card.journey_id for card in queue.arrivals] == (["t-aside"] if listed else [])
    rows = [card.wanted_id for card in (*queue.in_flight, *queue.blocked, *queue.takeable)]
    # The folder gone, its row has its card whatever it holds: nothing else says it.
    assert rows == ([1] if own_card or not listed else [])


@pytest.mark.parametrize("outcome", ["all_filtered", "no_candidates", None])
@pytest.mark.parametrize(("queued", "state"), [(True, StageState.WAITING), (False, StageState.NOW)])
def test_a_row_searched_again_is_in_flight_and_says_no_old_verdict(
    reads: CardReads, acquisitions: FakeAcquisitions, outcome: str | None, queued: bool, state: StageState
) -> None:
    """While 21 episodes were searched, « En cours » was empty and « À traiter » kept their old refusals.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
        outcome: What the row's older search concluded.
        queued: The search asked waits in the queue, or runs.
        state: What « cherché » reads.
    """
    row = _acquisition(
        1,
        ALICE,
        status="pending",
        grabbed_hash=None,
        grabbed_at=None,
        last_search_outcome=outcome,
        last_search_found=0,
        next_search_at=999,
        search_queued=queued,
        search_under_way=True,
    )
    acquisitions.add(row)

    queue = reads.queue(_actor(ALICE))

    card = _only(queue.in_flight)
    assert queue.blocked == ()
    assert (card.found_nothing, card.all_filtered, card.next_search_at) == (False, False, None)
    assert next(stage for stage in card.ladder if stage.rung is LadderRung.SEARCHED).state is state


def test_a_pending_row_whose_ask_waits_in_the_queue_says_so_on_its_card(
    reads: CardReads, acquisitions: FakeAcquisitions
) -> None:
    """[551]: a season asked while the machine works is « in the queue » on its served card, not in the browser."""
    acquisitions.add(
        _acquisition(1, ALICE, status="pending", grabbed_hash=None, grabbed_at=None, search_queued=True, season=2)
    )
    acquisitions.add(_acquisition(2, ALICE, status="pending", grabbed_hash=None, grabbed_at=None, season=3))

    queue = reads.queue(_actor(ALICE))

    assert {card.season: card.search_queued for card in queue.in_flight} == {2: True, 3: False}


def test_a_pending_row_every_tracker_refused_the_key_of_says_so_on_its_card(
    reads: CardReads, acquisitions: FakeAcquisitions
) -> None:
    """[888]: a search every tracker refused for its identifier blocks its card, and the card says why."""
    acquisitions.add(
        _acquisition(1, ALICE, status="pending", grabbed_hash=None, grabbed_at=None, last_search_outcome="tracker_auth")
    )
    acquisitions.add(
        _acquisition(2, ALICE, status="pending", grabbed_hash=None, grabbed_at=None, last_search_outcome="all_filtered")
    )

    queue = reads.queue(_actor(ALICE))

    assert {card.wanted_id: card.tracker_key_refused for card in queue.blocked} == {1: True, 2: False}


def test_a_search_every_tracker_refused_is_not_read_as_made(reads: CardReads, acquisitions: FakeAcquisitions) -> None:
    """Nothing was searched: « cherché » waits, and the card never says a release is being chosen."""
    acquisitions.add(
        _acquisition(1, ALICE, status="pending", grabbed_hash=None, grabbed_at=None, last_search_outcome="tracker_auth")
    )

    (card,) = reads.queue(_actor(ALICE)).blocked

    searched = next(stage for stage in card.ladder if stage.rung is LadderRung.SEARCHED)
    assert searched.state is StageState.WAITING


def test_a_request_whose_criteria_cannot_be_read_waits_for_a_hand(
    reads: CardReads, acquisitions: FakeAcquisitions
) -> None:
    """A damaged row is in « À traiter », says so, and « cherché » waits: a row never searched included."""
    acquisitions.add(
        _acquisition(1, ALICE, status="pending", grabbed_hash=None, grabbed_at=None, criteria_unreadable=True)
    )

    (card,) = reads.queue(_actor(ALICE)).blocked

    assert card.criteria_unreadable
    searched = next(stage for stage in card.ladder if stage.rung is LadderRung.SEARCHED)
    assert searched.state is StageState.WAITING


def test_a_staged_folder_no_tunnel_carries_is_in_the_staging(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """A folder in the staging with no open tunnel: a card of its own, dropped by hand, keyed by its ``mediaId``."""
    folders.held.append(StagedFolder("/staging/001-TV Shows/Dropped", series=True))
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", series=True))
    repository.save(_tunnel("t-carried", rung=Rung.SORT, state=TunnelState.RUNNING))

    staging = reads.staging(_actor(OWNER))

    assert [card.journey_id for card in staging.moving] == ["t-carried", None]
    dropped = staging.moving[1]
    assert dropped.dropped_by_hand
    assert dropped.title == "Dropped"
    assert dropped.media_id == media_id_for("001-TV Shows/Dropped")
    assert [stage.state for stage in dropped.ladder[:4]] == [StageState.SKIPPED] * 4
    assert _rung(dropped.ladder, LadderRung.ARRIVED).state is StageState.WAITING
    assert reads.staging(_actor(ALICE)).moving == ()


def test_kept_newer_names_only_what_the_pack_found_in_place(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Only a later choice in place when the pack filed: not an earlier one, another season, nor a later filing."""
    acquisitions.add(_acquisition(1, ALICE, kind=TunnelKind.SEASON, episode=None))
    climbed = (Rung.INGEST, Rung.SORT, Rung.SCRAPE, Rung.VERIFY, Rung.DISPATCH)
    pack = _tunnel(
        "t-pack",
        kind=TunnelKind.SEASON,
        season=3,
        episode=None,
        chosen_at=100,
        rung=Rung.PLEX,
        state=TunnelState.RUNNING,
        rungs=[*_passed(*climbed), RungEntry(Rung.PLEX, RungState.RUNNING, 150)],
    )
    other = _tunnel("t-other", info_hash="b" * 40, wanted_id=2, season=3, state=TunnelState.DONE)
    repository.save(other)
    repository.save(pack)
    # The pack's dispatch left at 150.
    for episode, chosen_at, filed_at in ((7, 200, 120), (8, 50, 120), (9, 300, 400)):
        repository.record_filed(
            FiledRelease(FilingUnit(SHOW, 3, episode), other.id, "b" * 40, "x", chosen_at, filed_at)
        )
    repository.record_filed(FiledRelease(FilingUnit(SHOW, 4, 1), other.id, "b" * 40, "x", 200, 120))

    card = next(card for card in reads.queue(_actor(ALICE)).arrivals if card.journey_id == "t-pack")

    assert _rung(card.ladder, LadderRung.SHELVED).kept_newer == (FilingUnit(SHOW, 3, 7),)


def test_a_plex_match_waiting_for_the_operator_is_on_the_card(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Blocked on Plex's match: the card names it; a block that names no title, or no block, names none."""
    acquisitions.add(_acquisition(1, ALICE))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="b" * 40))
    acquisitions.add(_acquisition(3, ALICE, episode=7, grabbed_hash="c" * 40))
    blocked = {"rung": Rung.PLEX, "state": TunnelState.BLOCKED, "block_reason": BlockReason.PLEX_MATCH}
    repository.save(
        _tunnel("t-match", **blocked, block_details={"match_title": "Silo (2023)", "match_key": "tvdb:403245"})
    )
    repository.save(_tunnel("t-untitled", info_hash="b" * 40, wanted_id=2, **blocked, block_details={}))
    repository.save(_tunnel("t-running", info_hash="c" * 40, wanted_id=3, rung=Rung.PLEX, state=TunnelState.RUNNING))

    cards = {card.journey_id: card for card in reads.queue(_actor(ALICE)).arrivals}

    assert cards["t-match"].plex_match == PlexMatch("Silo (2023)", "tvdb:403245")
    assert cards["t-untitled"].plex_match is None
    assert cards["t-running"].plex_match is None


def test_the_media_id_is_v0s_for_a_decomposed_name_and_a_relative_path(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """NFD names on macOS: the id is v0's ``media_id_for`` of the NFC path (constants computed from v0)."""
    acquisitions.add(_acquisition(1, ALICE))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="b" * 40))
    decomposed = unicodedata.normalize("NFD", "/staging/Séries/Am\u00e9lie")
    folders.held.append(StagedFolder(decomposed, series=True))
    folders.held.append(StagedFolder(f"{STAGING_ROOT}/001-TV Shows/Silo", series=True))
    repository.save(_tunnel("t-nfd", rung=Rung.SORT, state=TunnelState.RUNNING, staging_path=decomposed))
    repository.save(
        _tunnel(
            "t-relative",
            info_hash="b" * 40,
            wanted_id=2,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            staging_path="001-TV Shows/Silo",
        )
    )

    ids = {card.journey_id: card.media_id for card in reads.staging(_actor(ALICE)).moving}

    assert ids == {"t-nfd": "c22402104c6d04ce", "t-relative": "53a95ea1a7f1c57e"}


def test_the_staging_holds_only_open_staged_tunnels_and_settles_a_plex_block(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Closed, done or folderless tunnels stay out; a Plex block is settled; ``see.others`` reads every bucket."""
    for wanted_id in range(1, 7):
        acquisitions.add(_acquisition(wanted_id, ALICE, episode=wanted_id, grabbed_hash=f"{wanted_id}" * 40))

    def staged(tunnel_id: str, wanted_id: int, **fields: object) -> Tunnel:
        """Build a tunnel of one acquisition with its own staging folder.

        Args:
            tunnel_id: Its id.
            wanted_id: Its acquisition.
            **fields: The fields that differ.

        Returns:
            The tunnel.
        """
        values: dict[str, object] = {
            "info_hash": f"{wanted_id}" * 40,
            "wanted_id": wanted_id,
            "staging_path": f"/staging/001-TV Shows/Silo {wanted_id}",
        }
        values.update(fields)
        return _tunnel(tunnel_id, **values)

    repository.save(
        staged("t-closed", 1, state=TunnelState.CLOSED, closure_reason=ClosureReason.FILES_ABSENT, closed_at=9)
    )
    repository.save(staged("t-done", 2, state=TunnelState.DONE))
    repository.save(staged("t-nowhere", 3, rung=Rung.SORT, state=TunnelState.RUNNING, staging_path=None))
    repository.save(staged("t-plex", 4, rung=Rung.PLEX, state=TunnelState.BLOCKED, block_reason=BlockReason.PLEX_MATCH))
    repository.save(
        staged("t-stuck", 5, rung=Rung.SCRAPE, state=TunnelState.BLOCKED, block_reason=BlockReason.IDENTITY_PENDING)
    )
    repository.save(staged("t-moving", 6, rung=Rung.SORT, state=TunnelState.RUNNING))

    for reader in (_actor(ALICE), _actor(BOB, Right.ACQUISITION_SEE_OTHERS)):
        staging = reads.staging(reader)
        assert [card.journey_id for card in staging.settled] == ["t-plex"]
        assert [card.journey_id for card in staging.stuck] == ["t-stuck"]
        assert [card.journey_id for card in staging.moving] == ["t-moving"]
    bob = reads.staging(_actor(BOB))
    assert (bob.stuck, bob.moving, bob.settled) == ((), (), ())


def test_enriched_fetches_with_the_scrape_and_runs_the_trailer(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """« enrichi »: metadata and posters pending until the scrape passed, done after; the trailer runs on its rung."""
    acquisitions.add(_acquisition(1, ALICE))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="b" * 40))
    repository.save(
        _tunnel(
            "t-before",
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            rungs=[*_passed(Rung.INGEST), RungEntry(Rung.SORT, RungState.RUNNING, 110)],
        )
    )
    climbed = (Rung.INGEST, Rung.SORT, Rung.CLEAN, Rung.SCRAPE, Rung.CLEANUP, Rung.ENFORCE, Rung.VERIFY)
    repository.save(
        _tunnel(
            "t-trailer",
            info_hash="b" * 40,
            wanted_id=2,
            rung=Rung.TRAILERS,
            state=TunnelState.RUNNING,
            rungs=[*_passed(*climbed), RungEntry(Rung.TRAILERS, RungState.RUNNING, 170)],
        )
    )

    cards = {card.journey_id: card for card in reads.queue(_actor(ALICE)).arrivals}

    def enriched(journey_id: str) -> Stage:
        """Find a card's « enrichi » step.

        Args:
            journey_id: The card's journey.

        Returns:
            The step.
        """
        return _rung(_rung(cards[journey_id].ladder, LadderRung.SHELVED).steps, LadderRung.ENRICHED)

    before = enriched("t-before")
    assert [step.state for step in before.steps] == [StageState.PENDING] * 3
    assert before.state is StageState.PENDING
    during = enriched("t-trailer")
    assert [step.state for step in during.steps] == [StageState.DONE, StageState.DONE, StageState.NOW]
    assert [step.at for step in during.steps] == [140, 140, 170]
    assert during.state is StageState.NOW


def test_the_ladder_before_a_tunnel_reads_the_search_and_the_download(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Searching in motion; a download in motion, finished, or not in the client; the oldest ask first."""
    acquisitions.add(_acquisition(4, ALICE, episode=4, enqueued_at=40, grabbed_hash="d" * 40))
    acquisitions.add(_acquisition(3, ALICE, episode=3, enqueued_at=30, grabbed_hash="c" * 40))
    acquisitions.add(_acquisition(2, ALICE, episode=2, enqueued_at=20, grabbed_hash="b" * 40))
    acquisitions.add(_acquisition(1, ALICE, episode=1, enqueued_at=10, status="searching", grabbed_hash=None))
    downloads.torrents["b" * 40] = Download(progress=0.4)
    downloads.torrents["c" * 40] = Download(progress=1.0)

    in_flight = reads.queue(_actor(ALICE)).in_flight

    assert [card.episode for card in in_flight] == [1, 2, 3, 4]
    assert _rung(in_flight[0].ladder, LadderRung.SEARCHED).state is StageState.NOW
    assert [_rung(card.ladder, LadderRung.DOWNLOADING).state for card in in_flight[1:]] == [
        StageState.NOW,
        StageState.DONE,
        StageState.PENDING,
    ]


def test_an_absorbed_episode_climbs_its_seasons_ladder_before_the_season_has_a_tunnel(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """The season downloading, no tunnel yet: the episode shows the season's ladder and points to no journey."""
    acquisitions.add(_acquisition(10, ALICE, kind=TunnelKind.SEASON, episode=None, grabbed_hash="c" * 40))
    acquisitions.add(_acquisition(11, ALICE, status="absorbed", absorbed_by=10, grabbed_hash=None, grabbed_at=None))
    downloads.torrents["c" * 40] = Download(progress=0.5)

    in_flight = reads.queue(_actor(ALICE)).in_flight
    episode = _only([card for card in in_flight if card.episode == 5])
    season = _only([card for card in in_flight if card.kind is TunnelKind.SEASON])

    assert episode.absorbed_by is None
    assert episode.ladder == season.ladder
    assert _rung(episode.ladder, LadderRung.DOWNLOADING).state is StageState.NOW


def test_a_staged_torrent_no_tunnel_carries_reads_its_acquisition(
    reads: CardReads, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """A torrent's folder waiting for its tunnel: its acquisition's asker and rungs, or the owner for a direct add."""
    acquisitions.add(_acquisition(1, ALICE))
    folders.held.append(StagedFolder("/staging/001-TV Shows/Silo", info_hash="a" * 40, wanted_id=1, series=True))
    folders.held.append(StagedFolder("/staging/001-TV Shows/Direct", info_hash="b" * 40, series=True))

    asked = _only(reads.staging(_actor(ALICE)).moving)
    direct = _only(reads.staging(_actor(OWNER)).moving)

    assert asked.title == "Silo"
    assert not asked.dropped_by_hand
    assert [stage.state for stage in asked.ladder[:4]] == [StageState.DONE] * 4
    assert [stage.at for stage in asked.ladder[:3]] == [10, 20, 30]
    assert direct.requesters == (CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),)
    assert not direct.dropped_by_hand


def test_an_episode_the_pack_left_in_place_stays_named_once_filed_again(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """S03E07 left in place by the pack, then filed again by a third tunnel: the pack's « rangé » still names it."""
    acquisitions.add(_acquisition(1, ALICE, kind=TunnelKind.SEASON, episode=None))
    pack = _tunnel(
        "t-pack",
        kind=TunnelKind.SEASON,
        season=3,
        episode=None,
        chosen_at=100,
        rung=Rung.PLEX,
        state=TunnelState.RUNNING,
        rungs=[*_passed(Rung.INGEST, Rung.SORT, Rung.DISPATCH), RungEntry(Rung.PLEX, RungState.RUNNING, 130)],
    )
    newer = _tunnel("t-newer", info_hash="b" * 40, wanted_id=2, season=3, episode=7, state=TunnelState.DONE)
    third = _tunnel("t-third", info_hash="c" * 40, wanted_id=3, season=3, episode=7, state=TunnelState.DONE)
    for tunnel in (newer, third, pack):
        repository.save(tunnel)
    # The pack's dispatch left at 130: the newer E07 was in place then; the third tunnel filed E07 at 400.
    repository.record_filed(FiledRelease(FilingUnit(SHOW, 3, 7), newer.id, "b" * 40, "Silo.S03E07.2160p", 200, 120))
    repository.record_filed(FiledRelease(FilingUnit(SHOW, 3, 1), pack.id, "a" * 40, "Silo.S03.1080p", 100, 125))
    repository.record_filed(FiledRelease(FilingUnit(SHOW, 3, 7), third.id, "c" * 40, "Silo.S03E07.REPACK", 300, 400))

    card = next(card for card in reads.queue(_actor(ALICE)).arrivals if card.journey_id == "t-pack")

    assert _rung(card.ladder, LadderRung.SHELVED).kept_newer == (FilingUnit(SHOW, 3, 7),)


def test_an_episode_replaced_before_the_pack_filed_is_named_once(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """E07 filed by one later choice, then by another before the pack filed: named once, as the one in place."""
    acquisitions.add(_acquisition(1, ALICE, kind=TunnelKind.SEASON, episode=None))
    pack = _tunnel(
        "t-pack",
        kind=TunnelKind.SEASON,
        season=3,
        episode=None,
        chosen_at=100,
        rung=Rung.PLEX,
        state=TunnelState.RUNNING,
        rungs=[*_passed(Rung.INGEST, Rung.SORT, Rung.DISPATCH), RungEntry(Rung.PLEX, RungState.RUNNING, 130)],
    )
    first = _tunnel("t-first", info_hash="b" * 40, wanted_id=2, season=3, episode=7, state=TunnelState.DONE)
    second = _tunnel("t-second", info_hash="c" * 40, wanted_id=3, season=3, episode=7, state=TunnelState.DONE)
    for tunnel in (first, second, pack):
        repository.save(tunnel)
    repository.record_filed(FiledRelease(FilingUnit(SHOW, 3, 7), first.id, "b" * 40, "Silo.S03E07.1080p", 200, 110))
    repository.record_filed(FiledRelease(FilingUnit(SHOW, 3, 7), second.id, "c" * 40, "Silo.S03E07.2160p", 250, 120))

    card = next(card for card in reads.queue(_actor(ALICE)).arrivals if card.journey_id == "t-pack")

    assert _rung(card.ladder, LadderRung.SHELVED).kept_newer == (FilingUnit(SHOW, 3, 7),)


def test_a_staged_folder_its_tunnel_carries_under_another_spelling_is_one_card(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """The tunnel's path NFC and relative, the folder's NFD and absolute: one card each, the tunnel's (P12 review)."""
    acquisitions.add(_acquisition(1, ALICE))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="b" * 40))
    repository.save(
        _tunnel(
            "t-nfc",
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            staging_path=unicodedata.normalize("NFC", "001-TV Shows/Am\u00e9lie"),
        )
    )
    repository.save(
        _tunnel(
            "t-relative",
            info_hash="b" * 40,
            wanted_id=2,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            staging_path="001-TV Shows/Silo",
        )
    )
    folders.held.append(
        StagedFolder(unicodedata.normalize("NFD", f"{STAGING_ROOT}/001-TV Shows/Am\u00e9lie"), series=True)
    )
    folders.held.append(StagedFolder(f"{STAGING_ROOT}/001-TV Shows/Silo", series=True))

    moving = reads.staging(_actor(OWNER, Right.ACQUISITION_SEE_OTHERS)).moving

    assert sorted(card.journey_id or "folder" for card in moving) == ["t-nfc", "t-relative"]


def test_every_card_its_acquisition_names_carries_its_wanted_row(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, folders: FakeFolders
) -> None:
    """A tunnel's card, an acquisition's before its tunnel, a staged folder's: each carries its wanted row."""
    acquisitions.add(_acquisition(1, ALICE))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="b" * 40))
    acquisitions.add(_acquisition(3, ALICE, episode=7, grabbed_hash="e" * 40))
    repository.save(_tunnel("t-1"))
    folders.held.append(
        StagedFolder(f"{STAGING_ROOT}/001-TV Shows/Silo E7", info_hash="e" * 40, wanted_id=3, series=True)
    )

    queue = reads.queue(_actor(ALICE))
    staged = _only([card for card in reads.staging(_actor(ALICE)).moving if card.journey_id is None])

    assert _only(queue.arrivals).wanted_id == 1
    assert _only([card for card in queue.in_flight if card.episode == 6]).wanted_id == 2
    assert staged.wanted_id == 3


def test_a_direct_add_s_card_names_no_wanted_row(reads: CardReads, repository: TunnelRepository) -> None:
    """No acquisition asked for a direct add: its card carries no wanted row."""
    repository.save(_tunnel("t-direct", wanted_id=None, info_hash="d" * 40))

    assert _only(reads.queue(_actor(OWNER)).arrivals).wanted_id is None


def test_an_unidentified_tunnel_names_the_medium_and_season_its_torrent_was_grabbed_for(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Row 420: before its scrape, a tunnel's card is the medium and season the closed row grabbed its hash for.

    The Rookie's season 3 pack waits on its show's medium lock before sort: the tunnel holds no identity
    yet, and its season's wanted row is done, so it names no acquisition (row 100). Its card still
    carries that row's medium and season, so the media sheet knows the season is on its way.
    """
    acquisitions.add(
        _acquisition(1, OWNER, kind=TunnelKind.SEASON, status="done", season=3, episode=None, grabbed_hash="b" * 40)
    )
    repository.save(
        _tunnel("t-waiting", wanted_id=None, info_hash="b" * 40, media_key=None, kind=None, season=None, episode=None)
    )

    card = _only(reads.queue(_actor(OWNER)).arrivals)

    assert (card.media_key, card.kind, card.season, card.episode) == (SHOW, TunnelKind.SEASON, 3, None)
    assert card.wanted_id is None


def test_a_staged_folder_s_kind_comes_from_its_directory(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """A show's directory says « series » to the folder's card and to the tunnel carrying such a folder."""
    folders.held.append(StagedFolder(f"{STAGING_ROOT}/001-TV Shows/Dropped", series=True))
    folders.held.append(StagedFolder(f"{STAGING_ROOT}/001-TV Shows/Carried", series=True))
    folders.held.append(StagedFolder(f"{STAGING_ROOT}/001-MOVIES/Film", kind=TunnelKind.MOVIE))
    repository.save(
        _tunnel(
            "t-carried",
            wanted_id=None,
            kind=None,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            staging_path=f"{STAGING_ROOT}/001-TV Shows/Carried",
        )
    )
    repository.save(
        _tunnel(
            "t-film",
            info_hash="f" * 40,
            wanted_id=None,
            kind=None,
            rung=Rung.SORT,
            state=TunnelState.RUNNING,
            staging_path=f"{STAGING_ROOT}/001-MOVIES/Film",
        )
    )

    moving = reads.staging(_actor(OWNER, Right.ACQUISITION_SEE_OTHERS)).moving
    by_title = {card.journey_id or card.title: card for card in moving}

    assert by_title["Dropped"].series and by_title["t-carried"].series
    assert by_title["t-film"].kind is TunnelKind.MOVIE and not by_title["t-film"].series


def _gone_arrival(repository: TunnelRepository, tunnel_id: str, staging_path: str, **fields: object) -> None:
    """Save the open tunnel of a release dropped by hand, whose staging folder has left the disk.

    Args:
        repository: The tunnels.
        tunnel_id: Its id.
        staging_path: The folder it was opened on, absent from the staging now.
        **fields: The fields that differ.
    """
    values: dict[str, object] = {
        "info_hash": None,
        "wanted_id": None,
        "media_key": None,
        "kind": None,
        "season": None,
        "episode": None,
        "release_name": None,
        "rung": Rung.SCRAPE,
        "state": TunnelState.RUNNING,
        "staging_path": staging_path,
    }
    values.update(fields)
    repository.save(_tunnel(tunnel_id, **values))


def _gone_reads(
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    held_title: Callable[[Path, str], str | None] | None = None,
) -> CardReads:
    """The reads of a staging whose show and film directories are named, holding no folder.

    Args:
        repository: The tunnels.
        acquisitions: K3's acquisitions.
        held_title: Reads the title a library folder's sheet gives a medium.

    Returns:
        The reads.
    """
    return CardReads(
        repository,
        acquisitions,
        FakeDownloads(),
        FakeFolders(),
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        held_title=held_title,
        show_dirs=frozenset({"002-TVSHOWS"}),
        film_dirs=frozenset({"001-MOVIES"}),
        library_series={"films": False, "séries": True},  # french-ok: an operator's own folder names
    )


def test_a_correction_of_a_library_folder_is_what_its_category_files(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A correction names no kind: without it, a film's card led to the show that shares its TMDB number."""
    folders = {"t-film": "/disk/films/Env Proof", "t-show": "/disk/séries/Env Show", "t-else": "/disk/livres/Env Book"}
    for tunnel_id, folder in folders.items():
        _gone_arrival(repository, tunnel_id, folder, filed_path=folder, media_key="tmdb:548")

    cards = _gone_reads(repository, acquisitions).queue(_actor(OWNER)).arrivals
    served = {str(card.journey_id): QueueCardModel.from_card(card).kind for card in cards}

    assert served == {"t-film": "movie", "t-show": "show", "t-else": None}


@pytest.mark.parametrize(
    ("rung", "sheet", "title"),
    [
        (Rung.SCRAPE, "tvdb:357616", "The Virtues"),
        (Rung.SCRAPE, "tvdb:382936", "Maid"),
        (Rung.SCRAPE, None, "Maid"),
        (Rung.PLEX, "tvdb:357616", "Maid"),
    ],
    ids=["kept", "another-medium-s-sheet", "no-sheet", "corrected"],
)
def test_a_show_whose_correction_failed_is_named_as_it_is_still_held(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, rung: Rung, sheet: str | None, title: str
) -> None:
    """Its folder took the chosen show's name before the scrape failed: the card names the show its sheet does."""
    folder = "/disk/séries/Maid (2021)"
    _gone_arrival(repository, "t-show", folder, filed_path=folder, media_key="tvdb:357616", rung=rung)
    reads = _gone_reads(
        repository,
        acquisitions,
        held_title=lambda path, key: "The Virtues" if (str(path), key) == (folder, sheet) else None,
    )

    [card] = reads.queue(_actor(OWNER)).arrivals

    assert card.title == title


def test_an_arrival_whose_folder_is_gone_is_a_series_by_its_directory(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Row 529 (D7): the tunnel keeps its directory; a show's says « series » once the folder is gone."""
    _gone_arrival(repository, "t-show", f"{STAGING_ROOT}/002-TVSHOWS/Env Proof")
    _gone_arrival(repository, "t-film", f"{STAGING_ROOT}/001-MOVIES/Env Proof", info_hash="f" * 40)
    _gone_arrival(repository, "t-ingest", f"{STAGING_ROOT}/000-INGEST/Env Proof", info_hash="e" * 40)

    cards = {card.journey_id: card for card in _gone_reads(repository, acquisitions).queue(_actor(OWNER)).arrivals}

    assert cards[TunnelId("t-show")].series is True
    assert (cards[TunnelId("t-film")].kind, cards[TunnelId("t-film")].series) == (TunnelKind.MOVIE, False)
    assert (cards[TunnelId("t-ingest")].kind, cards[TunnelId("t-ingest")].series) == (None, False)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Env100.Proof.S04.MULTi.VFF.1080p.WEB.x264-FW", TunnelKind.SEASON),
        ("Env100.Proof.S04E05.MULTi.1080p.WEB.x264-FW", TunnelKind.EPISODE),
        ("Env100.Proof.Saison.4.MULTi.1080p", TunnelKind.SEASON),
        ("Env100.Proof.S01-S04.COMPLETE.1080p", TunnelKind.SEASON),
        ("Pluto.FRENCH.DVDRip.XviD-TMDEV", None),
        ("S1m0ne.2002.1080p.BluRay", None),
    ],
    ids=["season-pack", "episode", "saison-word", "span", "film", "film-with-an-s-name"],
)
def test_an_arrival_s_kind_comes_from_the_season_its_release_names(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, name: str, kind: TunnelKind | None
) -> None:
    """Row 529 (D7): a release naming a season is a series wherever its folder stands, even gone from the staging."""
    _gone_arrival(repository, "t-named", f"{STAGING_ROOT}/000-INGEST/{name}", release_name=name)

    card = _only(_gone_reads(repository, acquisitions).queue(_actor(OWNER)).arrivals)

    assert card.kind is kind


@pytest.mark.parametrize(
    ("filed_path", "title"),
    [
        ("/disk1/001-MOVIES/Nosferatu (1922)", "Nosferatu"),
        ("/disk1/001-MOVIES/Blade Runner 2049 (2017)", "Blade Runner 2049"),
        ("/disk1/001-MOVIES/Nosferatu", "Nosferatu"),
        (None, "Nosferatu.1922.MULTi.1080p.BluRay-GRP"),
    ],
    ids=["title-and-year", "a-year-in-the-title", "no-year", "not-filed"],
)
def test_a_journey_no_acquisition_names_is_titled_by_its_filed_medium(
    reads: CardReads, repository: TunnelRepository, filed_path: str | None, title: str
) -> None:
    """A tunnel naming no medium reads its filed folder's title once filed, its release's name only before.

    A torrent added by hand has no acquisition: its card kept the release's name for its whole life, even once
    its medium stood in the library under its own title.
    """
    fields: dict[str, object] = {"rung": Rung.PLEX, "state": TunnelState.RUNNING}
    if filed_path is not None:
        fields["filed_path"] = filed_path
    repository.save(
        _tunnel(
            "t-hand",
            wanted_id=None,
            kind=None,
            season=None,
            episode=None,
            media_key=None,
            release_name="Nosferatu.1922.MULTi.1080p.BluRay-GRP",
            staging_path="/staging/001-MOVIES/Nosferatu.1922.MULTi.1080p.BluRay-GRP",
            **fields,
        )
    )

    staging = reads.staging(_actor(OWNER, Right.ACQUISITION_SEE_OTHERS))

    card = _only([card for card in (*staging.stuck, *staging.moving, *staging.settled) if card.journey_id == "t-hand"])
    assert card.title == title


def _superseded(tunnel_id: str, **fields: object) -> Tunnel:
    """Build a direct add's tunnel closed ``superseded`` at its filing, its folder still staged.

    Args:
        tunnel_id: Its id.
        **fields: The fields that differ.

    Returns:
        The tunnel.
    """
    values: dict[str, object] = {
        "wanted_id": None,
        "kind": None,
        "staging_path": f"{STAGING_ROOT}/001-MOVIES/Old Film (2000)",
    }
    values.update(fields)
    tunnel = _tunnel(tunnel_id, **values)
    tunnel.advance(Rung.SCRAPE, 110)
    tunnel.advance(Rung.DISPATCH, 120)
    tunnel.close(ClosureReason.SUPERSEDED, "Newer.Release.2160p", 130)
    return tunnel


def _held_folder(folders: FakeFolders) -> None:
    """Stage the folder a superseded tunnel leaves where it is.

    Args:
        folders: The staging's folders.
    """
    folders.held.append(StagedFolder(f"{STAGING_ROOT}/001-MOVIES/Old Film (2000)", kind=TunnelKind.MOVIE))


def test_a_superseded_folder_still_staged_is_its_closed_tunnels_card(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """One card, stopped before its filing: the closed tunnel's, its closure and winner named, never « moving »."""
    _held_folder(folders)
    repository.save(_superseded("t-old"))

    staging = reads.staging(_actor(OWNER))

    assert (staging.moving, staging.settled) == ((), ())
    card = _only(staging.stuck)
    assert (card.journey_id, card.dropped_by_hand) == (TunnelId("t-old"), False)
    assert card.closure == Closure(ClosureReason.SUPERSEDED, 130, "Newer.Release.2160p")
    assert card.kind is TunnelKind.MOVIE
    assert card.ladder == reads.journey(_actor(OWNER), TunnelId("t-old"))


def test_a_superseded_closure_the_account_saw_leaves_no_staging_card_for_it(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """Seen by one, the closure is gone for everybody, and the folder is no hand-dropped medium."""
    _held_folder(folders)
    closed = _superseded("t-old")
    repository.save(closed)
    readers = [_actor(one, Right.ACQUISITION_SEE_OTHERS) for one in (ALICE, BOB)]
    assert [[card.journey_id for card in reads.staging(one).stuck] for one in readers] == [["t-old"]] * 2
    repository.mark_seen(closed.id, ALICE, now=140)

    for one in readers:
        seen = reads.staging(one)
        assert (seen.stuck, seen.moving, seen.settled) == ((), (), ())


def test_a_superseded_folder_s_card_is_read_as_its_tunnel_s_requesters_read_it(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """A direct add's closed card is the owner's: another account without ``see.others`` reads none."""
    _held_folder(folders)
    repository.save(_superseded("t-old"))

    other = reads.staging(_actor(ALICE))

    assert (other.stuck, other.moving, other.settled) == ((), (), ())


@pytest.mark.parametrize("ended", ["left", "later-closed", "later-done"])
def test_a_superseded_tunnel_that_holds_the_folder_no_longer_leaves_it_to_the_sweep(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders, ended: str
) -> None:
    """Its folder seen gone since, or a later tunnel ended otherwise: the folder waits for the sweep again."""
    _held_folder(folders)
    first = _superseded("t-old")
    if ended == "left":
        first.folder_left(150)
    repository.save(first)
    if ended != "left":
        later = _tunnel("t-later", created_at=200, info_hash="b" * 40, wanted_id=None, staging_path=first.staging_path)
        later.advance(Rung.SCRAPE, 210)
        if ended == "later-done":
            later.done(220)
        else:
            later.close(ClosureReason.FILES_ABSENT, None, 220)
        repository.save(later)

    staging = reads.staging(_actor(OWNER, Right.ACQUISITION_SEE_OTHERS))

    assert staging.stuck == ()
    assert [(card.journey_id, card.closure) for card in staging.moving] == [(None, None)]


def test_an_open_tunnel_on_a_superseded_folder_is_its_one_card(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """A torrent's tunnel carrying the held folder: its card alone, not the closed one beside it."""
    _held_folder(folders)
    first = _superseded("t-old")
    repository.save(first)
    open_one = _tunnel("t-open", created_at=200, info_hash="b" * 40, wanted_id=None, staging_path=first.staging_path)
    open_one.advance(Rung.SCRAPE, 210)
    repository.save(open_one)

    staging = reads.staging(_actor(OWNER, Right.ACQUISITION_SEE_OTHERS))

    assert [card.journey_id for card in (*staging.stuck, *staging.moving, *staging.settled)] == ["t-open"]


def test_a_superseded_folder_gone_from_the_staging_has_no_staging_card(
    reads: CardReads, repository: TunnelRepository
) -> None:
    """No folder listed, nothing to card, even before a tick records the folder gone."""
    repository.save(_superseded("t-old"))

    staging = reads.staging(_actor(OWNER))

    assert (staging.stuck, staging.moving, staging.settled) == ((), (), ())


def test_a_title_suspect_match_says_its_cause(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Plex holds the right id under another title: the match says so, and a mismatch of ids does not.

    The cause was kept in the block and never served: the card offered « Corriger » over a match whose
    identifier is already the right one, which a correction cannot change.
    """
    acquisitions.add(_acquisition(1, ALICE))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="b" * 40))
    blocked = {"rung": Rung.PLEX, "state": TunnelState.BLOCKED, "block_reason": BlockReason.PLEX_MATCH}
    match = {"match_title": "Silo (2023)", "match_key": "tvdb:403245"}
    repository.save(_tunnel("t-suspect", **blocked, block_details={"cause": "title_suspect", **match}))
    repository.save(
        _tunnel(
            "t-mismatch", info_hash="b" * 40, wanted_id=2, **blocked, block_details={"cause": "guid_mismatch", **match}
        )
    )

    cards = {card.journey_id: card for card in reads.queue(_actor(ALICE)).arrivals}

    assert cards["t-suspect"].plex_match == PlexMatch("Silo (2023)", "tvdb:403245", title_suspect=True)
    assert cards["t-mismatch"].plex_match == PlexMatch("Silo (2023)", "tvdb:403245")


def test_an_item_plex_did_not_recognise_is_no_match(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Plex lists the file under its own name and matched it to nothing: that name read as another medium's."""
    acquisitions.add(_acquisition(1, ALICE))
    details = {"cause": "unrecognised", "match_title": "Silo.S01.2160p", "held_title": "Silo", "rating_key": "42"}
    blocked = {"rung": Rung.PLEX, "state": TunnelState.BLOCKED, "block_reason": BlockReason.PLEX_MATCH}
    repository.save(_tunnel("t-unrecognised", **blocked, block_details=details))

    [card] = reads.queue(_actor(ALICE)).arrivals

    assert card.plex_match == PlexMatch("Silo", recognised=False)


def test_a_folder_no_plex_section_covers_is_said_so(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """The card names the missing section beside the medium held: nothing was found, and nothing will be."""
    acquisitions.add(_acquisition(1, ALICE))
    details = {"cause": "no_section", "held_title": "Silo", "held_key": "tvdb:403245"}
    blocked = {"rung": Rung.PLEX, "state": TunnelState.BLOCKED, "block_reason": BlockReason.PLEX_MATCH}
    repository.save(_tunnel("t-no-section", **blocked, block_details=details))

    [card] = reads.queue(_actor(ALICE)).arrivals

    assert card.plex_match == PlexMatch("Silo", None, found=False, no_section=True)


_PENDING_MATCH = LiftedBlock(
    Rung.PLEX,
    BlockReason.PLEX_MATCH,
    {"cause": "guid_mismatch", "match_title": "Silo (2023)", "match_key": "tvdb:403245"},
    200,
    300,
)
_BLIP = LiftedBlock(Rung.PLEX, BlockReason.PLEX_UNREACHABLE, {}, 310, 320)


def _on_plex(tunnel_id: str, *, state: TunnelState, updated_at: int, blocks: list[LiftedBlock]) -> Tunnel:
    """A tunnel inside its Plex check since 300.

    Args:
        tunnel_id: Its id.
        state: Whether it waits or runs.
        updated_at: When it last moved.
        blocks: The blocks it was lifted from.

    Returns:
        It.
    """
    return _tunnel(
        tunnel_id,
        rung=Rung.PLEX,
        state=state,
        updated_at=updated_at,
        rungs=[*_passed(Rung.DISPATCH), RungEntry(Rung.PLEX, RungState.RUNNING, 300)],
        blocks=blocks,
    )


_SENT = replace(_PENDING_MATCH, details={**_PENDING_MATCH.details, "rating_key": "42", "match_sent": 1})
_ASKED_AGAIN = replace(_PENDING_MATCH, details={**_PENDING_MATCH.details, "rating_key": "42"})
_NOT_FOUND = replace(_PENDING_MATCH, details={"cause": "not_found", "held_title": "Silo", "rating_key": "42"})


@pytest.mark.parametrize("state", [TunnelState.QUEUED, TunnelState.RUNNING])
@pytest.mark.parametrize(
    ("lifted", "updated_at", "until"),
    [
        ([], 310, 300 + 900 + 60),
        ([_SENT], 310, 300 + 900 + 60),
        ([_SENT, _BLIP], 310, 300 + 900 + 60),
        ([_NOT_FOUND], 310, 300 + 900 + 60),
        ([_ASKED_AGAIN], 310, 300 + 45 + 60),
    ],
    ids=["first_check", "corrected", "after_a_blip", "not_found", "asked_again"],
)
def test_a_plex_check_under_way_says_since_when_and_until_when_and_asks_nothing(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    state: TunnelState,
    lifted: list[LiftedBlock],
    updated_at: int,
    until: int,
) -> None:
    """Under check, « vérifié » is not blocked and no match is served to answer again: its dates are."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(_on_plex("t-match", state=state, updated_at=updated_at, blocks=lifted))

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    expected = StageState.NOW if state is TunnelState.RUNNING else StageState.WAITING
    assert _rung(card.ladder, LadderRung.VERIFIED).state is expected
    assert card.plex_match is None
    assert card.plex_check == PlexCheck(since=300, until=until)


def test_a_check_asked_again_that_outlives_its_short_bound_says_the_long_one(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Plex moved the item since: the rung waits on, and the card says until when at the latest."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(_on_plex("t-match", state=TunnelState.QUEUED, updated_at=360, blocks=[_ASKED_AGAIN]))

    assert _only(reads.queue(_actor(ALICE)).arrivals).plex_check == PlexCheck(since=300, until=300 + 900 + 60)


def test_a_check_asked_and_not_begun_promises_no_time(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Behind another run, nothing says when it begins: only when it was asked."""
    acquisitions.add(_acquisition(1, ALICE))
    tunnel = _on_plex("t-match", state=TunnelState.RUNNING, updated_at=300, blocks=[])
    tunnel.block(BlockReason.PLEX_MATCH, {"cause": "guid_mismatch", "match_title": "Other"}, 310)
    tunnel.resume(400)
    repository.save(tunnel)

    assert _only(reads.queue(_actor(ALICE)).arrivals).plex_check == PlexCheck(since=400, until=None)


def test_a_stopped_plex_match_is_not_under_check(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Blocked, it waits for the answer: the match with its years and numbers, no check."""
    acquisitions.add(_acquisition(1, ALICE))
    tunnel = _on_plex("t-match", state=TunnelState.RUNNING, updated_at=300, blocks=[])
    details: BlockDetails = {
        "cause": "guid_mismatch",
        "match_title": "Silo",
        "match_key": "tvdb:1",
        "match_year": 1998,
        "held_key": "tvdb:2",
        "held_year": 2023,
    }
    tunnel.block(BlockReason.PLEX_MATCH, details, 310)
    repository.save(tunnel)

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    assert card.plex_check is None
    assert card.plex_match == PlexMatch("Silo", "tvdb:1", year=1998, held_year=2023, held_key="tvdb:2")


@pytest.mark.parametrize(
    "fields",
    [
        {"state": TunnelState.DONE, "blocks": [_PENDING_MATCH]},
        {"state": TunnelState.QUEUED, "blocks": [_BLIP]},
        {"state": TunnelState.QUEUED, "blocks": []},
    ],
    ids=["checked", "only_a_blip", "first_check"],
)
def test_a_check_with_no_match_pending_does_not_keep_the_card_blocked(
    reads: CardReads, repository: TunnelRepository, fields: dict[str, object]
) -> None:
    """A check passed, or never blocked on a match: no ``plex_match`` is shown."""
    repository.save(_tunnel("t-match", wanted_id=None, rung=Rung.PLEX, **fields))

    ladder = reads.journey(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS), TunnelId("t-match"))

    assert ladder is not None
    assert _rung(ladder, LadderRung.VERIFIED).state is not StageState.BLOCKED


def test_a_not_found_block_serves_a_match_not_found(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Plex shows no item for the filed folder: the card's match says so, under the title held."""
    acquisitions.add(_acquisition(1, ALICE))
    repository.save(
        _tunnel(
            "t-match",
            rung=Rung.PLEX,
            state=TunnelState.BLOCKED,
            block_reason=BlockReason.PLEX_MATCH,
            resumes=Resumes.HAND,
            block_details={"cause": "not_found", "held_title": "Silo", "held_key": "tvdb:403245"},
        )
    )

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    assert card.plex_match == PlexMatch("Silo", None, found=False)


def test_a_reclassified_folder_has_no_staging_card(
    reads: CardReads, repository: TunnelRepository, folders: FakeFolders
) -> None:
    """A folder moved aside as no medium has no card, like any other beside it: nothing there is taken for a release.

    A film dropped by hand in the films' directory keeps its own: it waits there for its journey.
    """
    moved_to = f"{STAGING_ROOT}/098-AUTRES/Old Film (2000)"
    folders.held.append(StagedFolder(moved_to))
    folders.held.append(StagedFolder(f"{STAGING_ROOT}/098-AUTRES/Someone's Own"))
    folders.held.append(StagedFolder(f"{STAGING_ROOT}/001-MOVIES/Dropped (2020)", kind=TunnelKind.MOVIE))
    repository.record_reclassification(
        Reclassification(
            medium="medium-1",
            media_id=media_id_for("098-AUTRES/Old Film (2000)"),
            from_path=f"{STAGING_ROOT}/001-MOVIES/Old Film (2000)",
            to_path=moved_to,
            at=100,
        )
    )

    staging = reads.staging(_actor(OWNER, Right.ACQUISITION_SEE_OTHERS))

    assert (staging.stuck, staging.settled) == ((), ())
    assert [card.title for card in staging.moving] == ["Dropped (2020)"]


@dataclass
class FakeTrackers:
    """The trackers the engine's health record holds unanswered, by name."""

    down: list[TrackerDown] = field(default_factory=list)

    def unreachable_trackers(self) -> Sequence[TrackerDown]:
        """Read the trackers that do not answer.

        Returns:
            Them, in insertion order.
        """
        return list(self.down)


def _outage_reads(repository: TunnelRepository, acquisitions: FakeAcquisitions, trackers: FakeTrackers) -> CardReads:
    """The card reads over the store, the fakes and the trackers' health.

    Args:
        repository: The tunnels.
        acquisitions: K3's acquisitions.
        trackers: The trackers that do not answer.

    Returns:
        The reads.
    """
    return CardReads(
        repository,
        acquisitions,
        FakeDownloads(),
        FakeFolders(),
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        trackers=trackers,
    )


def _searched_in_outage(wanted_id: int, requester: AccountId, outcome: str = "trackers_unavailable") -> Acquisition:
    """Build an episode whose last search did not conclude: its trackers did not answer.

    Args:
        wanted_id: Its wanted row.
        requester: Who asked for it.
        outcome: The search's inconclusive verdict.

    Returns:
        The acquisition.
    """
    return _acquisition(
        wanted_id,
        requester,
        status="pending",
        episode=wanted_id,
        grabbed_hash=None,
        grabbed_at=None,
        last_search_outcome=outcome,
        last_search_found=None,
    )


def test_a_tracker_outage_is_one_card_naming_its_waiting_searches(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Ruling A (2026-12-10): ONE card per outage — « C411 injoignable — 9 recherches en attente ».

    The Rookie's searches, each left inconclusive by c411's outage, made a card each; the outage is one
    card naming the tracker, since when it does not answer and how many searches wait on it.
    """
    for wanted_id, outcome in enumerate(sorted(OUTAGE_OUTCOMES), start=1):
        acquisitions.add(_searched_in_outage(wanted_id, ALICE, outcome))
    reads = _outage_reads(repository, acquisitions, FakeTrackers([TrackerDown("c411", since=500)]))

    queue = reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS))

    assert queue.outages == (TrackerOutage(tracker="c411", since=500, waiting=4),)
    assert queue.blocked == ()


def test_a_search_an_outage_holds_stays_in_flight_with_the_reason_on_its_card(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Ruling A: the media an outage holds stay in « En cours », the reason on their card, lifted on its own."""
    acquisitions.add(_searched_in_outage(1, ALICE))
    reads = _outage_reads(repository, acquisitions, FakeTrackers([TrackerDown("c411", since=500)]))

    searched = _rung(_only(reads.queue(_actor(ALICE)).in_flight).ladder, LadderRung.SEARCHED)

    assert (searched.state, searched.reason, searched.resumes, searched.details) == (
        StageState.WAITING,
        BlockReason.TRACKER_UNREACHABLE,
        Resumes.AUTO,
        {"tracker": "c411"},
    )
    assert searched.at == 20


def test_the_outage_card_leaves_once_the_tracker_answers(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """The tracker back, the outage's card leaves, and so does the search it left inconclusive (row 892).

    Nothing moves on that search until the next pass: « En cours » holds what moves.
    """
    acquisitions.add(_searched_in_outage(1, ALICE))
    reads = _outage_reads(repository, acquisitions, FakeTrackers())

    queue = reads.queue(_actor(ALICE))

    assert queue.outages == ()
    assert queue.in_flight == ()


def test_an_outage_counts_only_the_searches_the_reader_may_see(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """By default an account sees and counts its own cards: an outage holding none of them is not its card."""
    acquisitions.add(_searched_in_outage(1, ALICE))
    acquisitions.add(_searched_in_outage(2, BOB))
    reads = _outage_reads(repository, acquisitions, FakeTrackers([TrackerDown("c411", since=500)]))

    assert reads.queue(_actor(ALICE)).outages == (TrackerOutage(tracker="c411", since=500, waiting=1),)
    assert reads.queue(_actor(OWNER)).outages == ()


def test_an_outage_counts_only_the_searches_whose_card_waits_on_it(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """« N recherches en attente » counts the cards that say they wait, and those alone (review 1215, 1 and 3).

    A search running now does not wait, an episode a season absorbed climbs the season's ladder, and a
    search that found nothing was answered: none of them says it waits, so none is counted.
    """
    acquisitions.add(_searched_in_outage(1, ALICE))
    acquisitions.add(_searched_in_outage(2, ALICE, outcome="no_candidates"))
    acquisitions.add(
        _acquisition(
            3,
            ALICE,
            status="searching",
            episode=3,
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="trackers_unavailable",
        )
    )
    acquisitions.add(_acquisition(10, ALICE, kind=TunnelKind.SEASON, episode=None, grabbed_hash="c" * 40))
    acquisitions.add(
        _acquisition(
            11,
            ALICE,
            status="absorbed",
            absorbed_by=10,
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="trackers_unavailable",
        )
    )
    reads = _outage_reads(repository, acquisitions, FakeTrackers([TrackerDown("c411", since=500)]))

    queue = reads.queue(_actor(ALICE))

    waiting = [card for card in queue.in_flight if _rung(card.ladder, LadderRung.SEARCHED).state is StageState.WAITING]
    assert [card.episode for card in waiting] == [1]
    assert queue.outages == (TrackerOutage(tracker="c411", since=500, waiting=1),)


def test_a_verdict_older_than_the_trackers_last_answer_is_not_its_outage(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A tracker that answered after a search began did not leave that search inconclusive (review 1215, 2).

    Episode 1 was searched at 20 while another tracker was down; c411 answered at 100 and stopped
    answering at 500: episode 1's verdict is not c411's, and neither its card nor c411's names it: an outage
    over, nothing moves on it, and « En cours » does not draw it (row 892). Episode 2's search began at 490, and
    that very search found c411 silent at 500: it is c411's.
    """
    acquisitions.add(_searched_in_outage(1, ALICE))
    acquisitions.add(
        _acquisition(
            2,
            ALICE,
            status="pending",
            episode=2,
            grabbed_hash=None,
            grabbed_at=None,
            last_search_at=490,
            last_search_outcome="trackers_unavailable",
            last_search_found=None,
        )
    )
    reads = _outage_reads(repository, acquisitions, FakeTrackers([TrackerDown("c411", since=500, last_ok_at=100)]))

    queue = reads.queue(_actor(ALICE))

    card = _only(queue.in_flight)
    held = _rung(card.ladder, LadderRung.SEARCHED)
    assert card.episode == 2
    assert (held.state, held.details) == (StageState.WAITING, {"tracker": "c411"})
    assert queue.outages == (TrackerOutage(tracker="c411", since=500, waiting=1),)


def test_a_tunnel_an_outage_stops_counts_in_its_one_card(
    repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Ruling A: a tunnel the tracker's outage stopped is held by the same ONE card, counted with the searches.

    With no search left inconclusive, a reader who sees only its own cards still gets the outage's card.
    """
    acquisitions.add(_acquisition(1, ALICE))
    tunnel = _tunnel("t-outage", rungs=_passed(Rung.INGEST), rung=Rung.SORT)
    tunnel.state = TunnelState.RUNNING
    tunnel.advance(Rung.SORT, 120)
    tunnel.block(BlockReason.TRACKER_UNREACHABLE, {"tracker": "c411"}, 130)
    repository.save(tunnel)
    reads = _outage_reads(repository, acquisitions, FakeTrackers([TrackerDown("c411", since=500)]))

    assert reads.queue(_actor(ALICE)).outages == (TrackerOutage(tracker="c411", since=500, waiting=1),)


@pytest.mark.parametrize(
    ("outcome", "found", "found_nothing"),
    [("no_candidates", 0, True), ("no_matching_season", 0, True), ("no_seeders", None, False)],
)
def test_a_one_off_request_waiting_on_its_next_search_keeps_a_card(
    reads: CardReads, acquisitions: FakeAcquisitions, outcome: str, found: int | None, found_nothing: bool
) -> None:
    """Row 1016: a one-off request is on no other screen, so its waiting row is served, to be seen and dropped.

    A follow whose search found nothing is read on « Suivis »; a one-off request is no follow and « Suivis »
    never lists it: with no card it could be neither seen nor abandoned. It is served in flight, saying what
    its last search found and when the next one runs.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
        outcome: The last search's outcome.
        found: The takeable candidates it counted.
        found_nothing: Whether the card says the search found nothing.
    """
    asked_once = (CardRequester(ALICE, str(ALICE), RequesterVia.REQUEST),)
    acquisitions.add(
        _acquisition(
            1,
            kind=TunnelKind.SEASON,
            season=2,
            status="pending",
            grabbed_hash=None,
            grabbed_at=None,
            requesters=asked_once,
            last_search_at=400,
            last_search_outcome=outcome,
            last_search_found=found,
            next_search_at=999,
        )
    )

    queue = reads.queue(_actor(ALICE))

    assert (queue.takeable, queue.blocked) == ((), ())
    (card,) = queue.in_flight
    assert (card.wanted_id, card.journey_id, card.requesters) == (1, None, asked_once)
    assert (card.found_nothing, card.next_search_at) == (found_nothing, 999)
    assert all(stage.state is StageState.PENDING for stage in card.ladder if stage.rung not in _BEFORE_THE_GRAB), (
        "nothing was taken: the request can be dropped"
    )


@pytest.mark.parametrize("via", [RequesterVia.FOLLOW, RequesterVia.REQUEST_REMOVED, RequesterVia.FOLLOW_REMOVED])
def test_a_follows_or_a_removed_requests_waiting_row_still_has_no_card(
    reads: CardReads, acquisitions: FakeAcquisitions, via: RequesterVia
) -> None:
    """Only a standing one-off request keeps its card: a follow's row is read on « Suivis », a removed one nowhere.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
        via: How the row's requester asked.
    """
    acquisitions.add(
        _acquisition(
            1,
            status="pending",
            grabbed_hash=None,
            grabbed_at=None,
            requesters=(CardRequester(ALICE, str(ALICE), via),),
            last_search_outcome="no_candidates",
            last_search_found=0,
        )
    )

    queue = reads.queue(_actor(ALICE))

    assert (queue.takeable, queue.blocked, queue.in_flight) == ((), (), ())


#: The rungs a request reaches before anything is taken.
_BEFORE_THE_GRAB = (LadderRung.REQUESTED, LadderRung.SEARCHED)


# --- Row 954: the rung of a download whose replacement the reswitch holds back says so ----------------------------

_HELD_BACK = ReplacementWithheld(info_hash="d" * 40, reason="all_stalled", since=100, read_at=300, progress=0.4)


def _downloading_rung(reads: CardReads) -> Stage:
    """The « téléchargement » rung of the only card in flight."""
    return _rung(_only(reads.queue(_actor(ALICE)).in_flight).ladder, LadderRung.DOWNLOADING)


def test_a_download_held_back_says_why_and_since_when_on_its_rung(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """The card in « En vol » and the journey read one ladder: its running rung carries the cause and the start."""
    acquisitions.add(_acquisition(1, ALICE, grabbed_hash="d" * 40, replacement_withheld=_HELD_BACK))
    downloads.torrents["d" * 40] = Download(progress=0.4)

    rung = _downloading_rung(reads)

    assert rung.state is StageState.NOW
    assert rung.replacement_withheld == _HELD_BACK


def test_a_finished_download_does_not_carry_the_record_a_pass_left(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """A record left behind for a download that finished is never served (the auditor's condition b)."""
    acquisitions.add(_acquisition(1, ALICE, grabbed_hash="d" * 40, replacement_withheld=_HELD_BACK))
    downloads.torrents["d" * 40] = Download(progress=1.0)

    assert _downloading_rung(reads).replacement_withheld is None


def test_a_download_moving_again_does_not_carry_the_record_a_pass_left(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """A download beyond the progress it was held back at moves again: its record waits for a pass, unserved."""
    acquisitions.add(_acquisition(1, ALICE, grabbed_hash="d" * 40, replacement_withheld=_HELD_BACK))
    downloads.torrents["d" * 40] = Download(progress=0.6)

    rung = _downloading_rung(reads)

    assert rung.state is StageState.NOW
    assert rung.replacement_withheld is None


def test_a_download_no_pass_held_back_carries_nothing_on_its_rung(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Unknown is not « held back »."""
    acquisitions.add(_acquisition(1, ALICE, grabbed_hash="d" * 40))
    downloads.torrents["d" * 40] = Download(progress=0.4)

    assert _downloading_rung(reads).replacement_withheld is None


def test_a_replacement_s_card_says_so_from_the_ask_to_the_filing(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Row 1012, condition 2: the acquisition's card, then its tunnel's, carry ``replacing``; another card does not."""
    acquisitions.add(_acquisition(1, ALICE, status="pending", grabbed_hash=None, grabbed_at=None, replacing=True))
    acquisitions.add(
        _acquisition(2, ALICE, status="pending", episode=6, grabbed_hash=None, grabbed_at=None, last_search_at=None)
    )

    before = reads.queue(_actor(ALICE))

    assert sorted((card.episode, card.replacing) for card in before.in_flight) == [(5, True), (6, False)]
    repository.save(_tunnel("t-1"))
    arrived = reads.queue(_actor(ALICE))
    assert _only(arrived.arrivals).replacing is True


def test_a_card_says_what_its_own_search_refused(reads: CardReads, acquisitions: FakeAcquisitions) -> None:
    """Row 886: each request names the cause of ITS refusal, never the latest of its follow's rows.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
    """
    refused = SearchRefusals(raw=3, causes={RefusalCause.LANGUAGE: 3}, accepted_audio=("VF",))
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            status="pending",
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="all_filtered",
            last_search_found=0,
            last_search_refusals=refused,
            last_search_at=1_700_000_000,
        )
    )
    acquisitions.add(
        _acquisition(
            2,
            ALICE,
            status="grabbed",
            last_search_outcome="all_filtered",
            last_search_refusals=refused,
            last_search_at=1_700_000_000,
        )
    )

    cards = {card.wanted_id: card for card in _every_card(reads.queue(_actor(ALICE)))}

    assert cards[1].search_refusals == refused
    assert cards[1].searched_at == 1_700_000_000
    assert cards[2].search_refusals is None, "a row no longer waiting on a search says nothing of an old one"


@pytest.mark.parametrize(
    ("outcome", "status", "tunnelled", "rung"),
    [
        ("available", "available", False, LadderRung.SEARCHED),
        ("grabbed", "grabbed", False, LadderRung.GRABBED),
        ("grabbed", "grabbed", True, LadderRung.GRABBED),
    ],
)
def test_the_ladder_names_the_tracker_silent_at_the_choice(
    reads: CardReads,
    acquisitions: FakeAcquisitions,
    repository: TunnelRepository,
    outcome: str,
    status: str,
    tunnelled: bool,
    rung: LadderRung,
) -> None:
    """The rung of the choice names it: « cherché » before the grab, « attrapé » after, a tunnel open or not.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
        repository: The tunnels.
        outcome: The verdict of the last search.
        status: The row's status.
        tunnelled: Whether its tunnel is open.
        rung: The rung that must name the tracker.
    """
    taken: dict[str, object] = {} if status == "grabbed" else {"grabbed_hash": None, "grabbed_at": None}
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            status=status,
            last_search_outcome=outcome,
            last_search_refusals=SearchRefusals(raw=1, accepted_audio=("VF",), unanswered_trackers=("v3x",)),
            **taken,
        )
    )
    if tunnelled:
        repository.save(_tunnel("t-1"))

    if tunnelled:
        ladder = reads.journey(_actor(ALICE), TunnelId("t-1"))
    else:
        ladder = _every_card(reads.queue(_actor(ALICE)))[0].ladder

    assert ladder is not None
    assert {stage.rung: stage.unanswered_trackers for stage in ladder if stage.unanswered_trackers} == {rung: ("v3x",)}


def test_a_card_keeps_the_way_to_the_releases_kept_for_a_pick(reads: CardReads, acquisitions: FakeAcquisitions) -> None:
    """A search that concluded nothing leaves the releases listed, so the card goes on saying why they wait.

    Args:
        reads: The reads.
        acquisitions: K3's acquisitions.
    """
    kept = SearchRefusals(raw=2, causes={RefusalCause.YEAR: 2}, accepted_audio=("VF",))
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            status="pending",
            grabbed_hash=None,
            grabbed_at=None,
            requesters=(CardRequester(ALICE, str(ALICE), RequesterVia.REQUEST),),
            last_search_outcome="search_api_error",
            last_search_refusals=kept,
            last_search_at=1_700_000_000,
        )
    )

    (card,) = _every_card(reads.queue(_actor(ALICE)))

    assert card.search_refusals == kept


def _every_card(queue: object) -> list[Card]:
    """Every card of a queue, whatever its bucket.

    Args:
        queue: The queue read.

    Returns:
        The cards.
    """
    return [card for bucket in ("takeable", "blocked", "in_flight", "none") for card in getattr(queue, bucket, ())]


def _reads_with_record(
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    downloads: FakeDownloads,
    folders: FakeFolders,
    ingested: set[str],
) -> CardReads:
    """The card reads, with an ingest record that lists some hashes.

    Args:
        repository: The tunnels.
        acquisitions: K3's acquisitions.
        downloads: The client.
        folders: The staging's folders.
        ingested: The hashes the ingest record lists.

    Returns:
        The reads.
    """
    return CardReads(
        repository,
        acquisitions,
        downloads,
        folders,
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        ingested=lambda info_hash: info_hash in ingested,
    )


def test_a_complete_download_the_ingest_record_already_lists_says_why_it_will_not_arrive(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads, folders: FakeFolders
) -> None:
    """The arrival watch passes by a hash the ingest record lists: its card says so in « À traiter », with a reason.

    Without it the card stood in « En cours » at « arrivée », no reason, for ever: no tunnel will open on it.
    """
    acquisitions.add(_acquisition(1, ALICE, episode=5, grabbed_hash="k" * 40))
    acquisitions.add(_acquisition(2, ALICE, episode=6, grabbed_hash="d" * 40))
    downloads.torrents["k" * 40] = Download(progress=1.0, completed_at=1_700_000_900)
    downloads.torrents["d" * 40] = Download(progress=1.0)
    reads = _reads_with_record(repository, acquisitions, downloads, folders, {"k" * 40})

    queue = reads.queue(_actor(ALICE))

    assert [card.wanted_id for card in queue.in_flight] == [2], "a complete download the watch will take is on its way"
    card = _only(queue.blocked)
    assert card.wanted_id == 1
    arrived = _rung(card.ladder, LadderRung.ARRIVED)
    assert (arrived.state, arrived.reason, arrived.resumes) == (
        StageState.WAITING,
        StageWait.ALREADY_TAKEN,
        Resumes.HAND,
    )
    assert arrived.blocked_since == 1_700_000_900


@pytest.mark.parametrize(
    ("ended", "reason"),
    [
        ({"state": TunnelState.DONE}, StageWait.ALREADY_TAKEN),
        (
            {"state": TunnelState.CLOSED, "closure_reason": ClosureReason.SUPERSEDED, "closed_at": 190},
            StageWait.SUPERSEDED,
        ),
    ],
)
def test_a_complete_download_whose_journey_ended_says_why_it_will_not_arrive(
    reads: CardReads,
    repository: TunnelRepository,
    acquisitions: FakeAcquisitions,
    downloads: FakeDownloads,
    ended: dict[str, object],
    reason: StageWait,
) -> None:
    """A torrent whose tunnel is done, or closed « superseded », never opens another: its open row says the cause.

    The done journey is an OLDER one (opened at 100, the row took the torrent again at 150): the row's own
    journey, filed, is no refusal (the test below).
    """
    acquisitions.add(_acquisition(7, ALICE, episode=5, grabbed_hash="e" * 40, grabbed_at=150))
    downloads.torrents["e" * 40] = Download(progress=1.0)
    tunnel = _tunnel("t-ended", info_hash="e" * 40, wanted_id=7, rungs=_passed(*Rung), **ended)
    repository.save(tunnel)
    if tunnel.state is TunnelState.CLOSED:
        repository.mark_seen(tunnel.id, ALICE, now=200)  # its closure card is read: the open row is what is left

    queue = reads.queue(_actor(ALICE))

    assert queue.in_flight == ()
    arrived = _rung(_only(queue.blocked).ladder, LadderRung.ARRIVED)
    assert (arrived.state, arrived.reason, arrived.resumes) == (StageState.WAITING, reason, Resumes.HAND)


def test_a_download_just_filed_is_not_said_taken_once_already_while_its_row_waits_to_be_closed(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """The row's own journey ended filed: until the reconciliation closes the row, nothing invites dropping it.

    The reading of torrent-mate#1552: a download filed normally, whose row the sweep had not closed yet and
    whose work the library did not own yet (a pack one episode short, an index that lags), read « À traiter »
    with « ce torrent a déjà été pris une fois … Abandonnez la demande ». Its tunnel was opened after the row
    took the torrent (30, then 100): that journey IS the row's, the watch refused nothing.
    """
    acquisitions.add(_acquisition(7, ALICE, episode=5, grabbed_hash="e" * 40, grabbed_at=30))
    downloads.torrents["e" * 40] = Download(progress=1.0)
    repository.save(_tunnel("t-filed", info_hash="e" * 40, wanted_id=7, rungs=_passed(*Rung), state=TunnelState.DONE))

    queue = reads.queue(_actor(ALICE))

    assert queue.blocked == ()
    card = _only(queue.in_flight)
    assert _rung(card.ladder, LadderRung.ARRIVED).reason is None


def test_a_download_still_coming_is_never_said_already_taken(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads, folders: FakeFolders
) -> None:
    """Only a COMPLETE download is left for good: one still downloading stays on its way, whatever the record lists."""
    acquisitions.add(_acquisition(1, ALICE, grabbed_hash="k" * 40))
    downloads.torrents["k" * 40] = Download(progress=0.4)
    reads = _reads_with_record(repository, acquisitions, downloads, folders, {"k" * 40})

    queue = reads.queue(_actor(ALICE))

    assert (queue.blocked, [card.wanted_id for card in queue.in_flight]) == ((), [1])


@pytest.mark.parametrize(
    ("reason", "said"),
    [
        ("chosen_release_over_size", "over_size"),
        ("chosen_release_not_freeleech", "not_freeleech"),
        ("chosen_release_gone", "gone"),
        ("chosen_release_failed", "failed"),
        ("fetch_failed", None),
        (None, None),
    ],
)
def test_a_card_says_why_the_release_a_person_picked_was_not_taken(
    reads: CardReads, acquisitions: FakeAcquisitions, reason: str | None, said: str | None
) -> None:
    """A row held for a person's pick says which hold: the limit that refused it, the release gone, its grab failed."""
    acquisitions.add(
        _acquisition(
            1,
            ALICE,
            status="available",
            grabbed_hash=None,
            grabbed_at=None,
            last_search_outcome="available",
            last_search_found=2,
            last_grab_reason=reason,
        )
    )

    card = _only(reads.queue(_actor(ALICE)).takeable)

    assert card.pick_held == said


# ---------------------------------------------------------------------------
# a film the sorter parked and that is still beside its place (row 694)
# ---------------------------------------------------------------------------


def _reads_with_parked(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads, folders: FakeFolders
) -> CardReads:
    """The card reads over a staging holding one parked film.

    Args:
        repository: The tunnels.
        acquisitions: K3's acquisitions.
        downloads: The client.
        folders: The staging's folders.

    Returns:
        The reads.
    """
    parked = ParkedFolder(str(STAGING_ROOT / "001-MOVIES" / ".tmp_sort_old_Dune (2021)"), "Dune (2021)")
    return CardReads(
        repository,
        acquisitions,
        downloads,
        folders,
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        parked=lambda: [parked],
    )


def test_a_film_the_sorter_parked_is_a_blocked_card_that_says_why_and_names_its_own_folder(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads, folders: FakeFolders
) -> None:
    """The queue serves it among the arrivals: stopped before its identification, its reason and its folder's id."""
    reads = _reads_with_parked(repository, acquisitions, downloads, folders)

    card = _only(reads.queue(_actor(OWNER)).arrivals)

    assert (card.title, card.kind, card.journey_id) == ("Dune (2021)", TunnelKind.MOVIE, None)
    assert card.failed_step is Rung.SORT
    assert card.failed_reason is not None
    assert card.failed_reason.code.value == "step.sort.parked_left"
    assert dict(card.failed_reason.params) == {
        "name": "Dune (2021)",
        "path": str(STAGING_ROOT / "001-MOVIES" / ".tmp_sort_old_Dune (2021)"),
    }
    # The parked folder's own id, never the id of the film standing at its place.
    assert card.media_id == media_id_for("001-MOVIES/.tmp_sort_old_Dune (2021)")
    assert card.media_id != media_id_for("001-MOVIES/Dune (2021)")
    stopped = _rung(card.ladder, LadderRung.IDENTIFIED)
    assert (stopped.state, stopped.reason, stopped.resumes) == (
        StageState.BLOCKED,
        BlockReason.STEP_ERROR,
        Resumes.HAND,
    )


def test_a_parked_film_is_the_owner_s_card(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads, folders: FakeFolders
) -> None:
    """Nobody asked for it: another account reads it only with ``see.others``."""
    reads = _reads_with_parked(repository, acquisitions, downloads, folders)

    assert reads.queue(_actor(ALICE)).arrivals == ()
    assert len(reads.queue(_actor(ALICE, Right.ACQUISITION_SEE_OTHERS)).arrivals) == 1


def test_no_parked_read_wired_says_none(reads: CardReads) -> None:
    """The reads built without the parked source serve no such card."""
    assert reads.queue(_actor(OWNER)).arrivals == ()


def test_a_card_says_what_its_own_release_cost(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """The tunnel's card carries the cost of the torrent it followed; one that was grabbed again since does not."""
    cost = RatioCost(4_000, 0.5)
    acquisitions.add(_acquisition(1, ALICE, release_cost=cost))
    repository.save(
        _tunnel(
            "t-1", rung=Rung.INGEST, state=TunnelState.RUNNING, rungs=[RungEntry(Rung.INGEST, RungState.RUNNING, 100)]
        )
    )
    assert _only(reads.queue(_actor(ALICE)).arrivals).release_cost == cost

    acquisitions.add(_acquisition(1, ALICE, release_cost=cost, grabbed_hash="b" * 40))
    [arrival] = reads.queue(_actor(ALICE)).arrivals
    assert arrival.release_cost is None


def test_a_season_taken_whole_for_what_it_lacks_says_so_before_and_after_its_journey_opens(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """From the grab to the filing: the sentence must not go with the opening of the journey."""
    whole = WholeSeason(SeasonReason((21,), 22, 20), 48)
    acquisitions.add(_acquisition(1, ALICE, whole_season=whole))
    assert _only(reads.queue(_actor(ALICE)).in_flight).whole_season == whole

    repository.save(
        _tunnel(
            "t-1", rung=Rung.INGEST, state=TunnelState.RUNNING, rungs=[RungEntry(Rung.INGEST, RungState.RUNNING, 100)]
        )
    )
    assert _only(reads.queue(_actor(ALICE)).arrivals).whole_season == whole


def _identified(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, key: str = "tmdb:7000002", **asked: object
) -> Tunnel:
    """Store the journey of a film asked for as « Autumn Quarry », its folder scraped as « Harbour Lights ».

    Args:
        repository: The tunnels.
        acquisitions: K3's acquisitions.
        key: The medium identified.
        **asked: The fields of the request that differ.

    Returns:
        The journey.
    """
    fields: dict[str, object] = {
        "title": "Autumn Quarry",
        "kind": TunnelKind.MOVIE,
        "media_key": "tmdb:7000001",
        "season": None,
        "episode": None,
        "poster": "https://image.tmdb.org/t/p/original/autumn.jpg",
    }
    fields.update(asked)
    acquisitions.add(_acquisition(1, ALICE, **fields))
    tunnel = _tunnel(
        "t-other",
        media_key=key,
        kind=TunnelKind.MOVIE,
        season=None,
        episode=None,
        release_name="Autumn.Quarry.2020.1080p",
        staging_path="/staging/001-MOVIES/Harbour Lights (2020)",
        rungs=_passed(Rung.INGEST, Rung.SORT, Rung.CLEAN, Rung.SCRAPE),
        rung=Rung.DISPATCH,
    )
    repository.save(tunnel)
    return tunnel


@pytest.mark.parametrize("filed", [None, "/disk/films/Harbour Lights (2020)"], ids=["staged", "filed"])
def test_a_medium_identified_otherwise_names_and_draws_its_card(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions, filed: str | None
) -> None:
    """The card linked to the film identified under the title and the poster of the one asked for."""
    tunnel = _identified(repository, acquisitions, taken_instead="Harbour Lights (2020)")
    tunnel.filed_path = filed
    repository.save(tunnel)

    card = _only(reads.queue(_actor(ALICE)).arrivals)
    body = QueueCardModel.from_card(card).model_dump(mode="json", by_alias=True, exclude_unset=True)

    assert (body["title"], body["ids"], body["poster"]) == ("Harbour Lights", {"tmdb": 7000002}, None)
    assert (body["withoutPoster"], body["askedFor"], "takenInstead" in body) == (True, "Autumn Quarry", False)
    # Filed under the other film, its request seeks nothing any more: the card carries what to search again.
    assert body.get("askedForIds") == (None if filed is None else {"tmdb": 7000001})


def test_a_medium_identified_as_asked_keeps_its_requests_title_and_poster(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Nothing was identified otherwise: the card is the request's, and says nothing of another film."""
    _identified(repository, acquisitions, key="tmdb:7000001")

    card = _only(reads.queue(_actor(ALICE)).arrivals)

    assert (card.title, card.asked_for) == ("Autumn Quarry", None)
    assert card.poster == "https://image.tmdb.org/t/p/original/autumn.jpg"


@pytest.mark.parametrize(
    ("sheet", "asked", "title"),
    [
        ({"tvdb:90", "tmdb:7000001"}, {"tmdb:7000001"}, "Autumn Quarry"),
        ({"tvdb:90"}, {"tmdb:7000001"}, "Autumn Quarry"),
        ({"tvdb:90", "tmdb:7000002"}, {"tmdb:7000001"}, "The sheet's"),
        ({"tvdb:90", "tmdb:7000002"}, {"tmdb:7000001", "tvdb:90"}, "Autumn Quarry"),
        ({"tmdb:7000002"}, {"tmdb:7000001"}, "Autumn Quarry"),
    ],
    ids=["same-by-another-id", "nothing-to-compare", "another", "same-by-one-id", "a-sheet-of-something-else"],
)
def test_two_providers_are_compared_by_every_id_the_folder_and_the_request_hold(
    repository: TunnelRepository, acquisitions: FakeAcquisitions, sheet: set[str], asked: set[str], title: str
) -> None:
    """A film keyed by TVDB and asked for by TMDB is no other film until an id of one provider says so."""
    _identified(repository, acquisitions, key="tvdb:90", asked_keys=frozenset(asked))
    read: list[Path] = []

    def _sheet(folder: Path) -> SheetMedium:
        """Read the staged folder's sheet.

        Args:
            folder: The folder.

        Returns:
            What it names.
        """
        read.append(folder)
        return SheetMedium(frozenset(sheet), "The sheet's", None)

    reads = CardReads(
        repository,
        acquisitions,
        FakeDownloads(),
        FakeFolders(),
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        sheet_medium=_sheet,
    )

    assert _only(reads.queue(_actor(ALICE)).arrivals).title == title
    assert set(read) <= {Path("/staging/001-MOVIES/Harbour Lights (2020)")}


@pytest.mark.parametrize(
    ("standing", "state"),
    [
        (DownloadStanding.RUNNING, StageState.NOW),
        (DownloadStanding.STILL, StageState.NOW),
        (DownloadStanding.PAUSED, StageState.WAITING),
        (DownloadStanding.BROKEN, StageState.WAITING),
        (DownloadStanding.REMOVED, StageState.WAITING),
    ],
)
def test_a_download_under_way_is_carried_by_its_rung(
    reads: CardReads,
    acquisitions: FakeAcquisitions,
    downloads: FakeDownloads,
    standing: DownloadStanding,
    state: StageState,
) -> None:
    """« Téléchargement » says how far it is and how it stands; its card stays in « En cours », the engine's to end."""
    acquisitions.add(_acquisition(1, ALICE, grabbed_hash="d" * 40))
    held = downloads.torrents["d" * 40] = Download(0.4, standing=standing, since=100)

    rung = _rung(_only(reads.queue(_actor(ALICE)).in_flight).ladder, LadderRung.DOWNLOADING)

    assert (rung.state, rung.download) == (state, held)


def test_a_complete_download_removed_before_its_filing_is_not_said_downloaded(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Its files are gone with it: « téléchargé » would promise a filing that cannot come."""
    acquisitions.add(_acquisition(1, ALICE, grabbed_hash="d" * 40))
    downloads.torrents["d" * 40] = Download(1.0, standing=DownloadStanding.REMOVED, since=100)

    ladder = _only(reads.queue(_actor(ALICE)).in_flight).ladder

    assert _rung(ladder, LadderRung.DOWNLOADING).state is StageState.WAITING
    assert _rung(ladder, LadderRung.ARRIVED).state is StageState.PENDING


def test_a_fallen_back_season_whose_pack_was_removed_keeps_no_card(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Its row is at its end and nothing brings the pack any more."""
    acquisitions.add(
        _acquisition(1, ALICE, kind=TunnelKind.SEASON, status="fallback_episodes", episode=None, grabbed_hash="e" * 40)
    )
    downloads.torrents["e" * 40] = Download(0.4, standing=DownloadStanding.REMOVED, since=100)

    queue = reads.queue(_actor(ALICE))

    assert (queue.in_flight, queue.blocked) == ((), ())


def test_a_settled_closure_reads_no_library_disk(repository: TunnelRepository, acquisitions: FakeAcquisitions) -> None:
    """Built again at every reading of the queue: neither an unfinished correction nor a filed film opens its folder."""
    read: list[Path] = []

    def _on_the_disk(folder: Path, *_key: object) -> None:
        """Hold what was read in the library, and refuse it.

        Args:
            folder: The folder read.
            *_key: The medium asked of it.

        Raises:
            OSError: Always.
        """
        read.append(folder)
        raise OSError("a library disk was read")

    correction = "/disk/séries/Maid (2021)"
    _gone_arrival(repository, "t-correction", correction, filed_path=correction, media_key="tvdb:357616")
    filed = _identified(repository, acquisitions)
    filed.filed_path = "/disk/films/Harbour Lights (2020)"
    repository.save(filed)
    for tunnel in repository.listed():
        tunnel.close(ClosureReason.FILES_ABSENT, None, 300)
        repository.save(tunnel)
        assert repository.mark_seen(tunnel.id, OWNER, now=400)

    queue = CardReads(
        repository,
        acquisitions,
        FakeDownloads(),
        FakeFolders(),
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
        sheet_medium=_on_the_disk,  # type: ignore[arg-type] # it never answers
        held_key=_on_the_disk,
        held_title=_on_the_disk,
    ).queue(_actor(OWNER, Right.ACQUISITION_SEE_OTHERS))

    assert read == []
    assert {card.title for card in queue.closed} == {"Maid", "Harbour Lights"}

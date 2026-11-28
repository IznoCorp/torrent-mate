"""Unit tests for :class:`CardReads` — the one card read-model (K4b P12, DESIGN § 2.9).

The tunnels live in a real ``app.db`` (``tmp_path``); the acquisitions K3 holds and the download
client are fakes. Every card is read through an actor, filtered on membership as K3 filters
(``acquisition.see.others``, else the account's own cards).
"""

from __future__ import annotations

import hashlib
import sqlite3
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingUnit,
    LiftedBlock,
    Resumes,
    Rung,
    RungEntry,
    RungState,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.app.tunnels.read_model import (
    Acquisition,
    Card,
    CardReads,
    CardRequester,
    Download,
    LadderRung,
    RequesterVia,
    Stage,
    StageState,
)
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.core.sqlite import apply_migrations, open_db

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

    def open_acquisitions(self) -> Sequence[Acquisition]:
        """Read every acquisition held.

        Returns:
            Them, in insertion order.
        """
        return list(self.rows.values())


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
def reads(repository: TunnelRepository, acquisitions: FakeAcquisitions, downloads: FakeDownloads) -> CardReads:
    """The card reads over the store and the fakes.

    Args:
        repository: The tunnels.
        acquisitions: K3's acquisitions.
        downloads: The client.

    Returns:
        The reads.
    """
    return CardReads(
        repository,
        acquisitions,
        downloads,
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
        FiledRelease(FilingUnit(SHOW, 3, 7), newer.id, newer.info_hash, "Silo.S03E07.2160p", 200, 210)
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


def test_a_closure_seen_by_the_account_is_absent(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A closed tunnel is said once per account: gone for the one that saw it, there for the other."""
    acquisitions.add(_acquisition(1, ALICE, BOB))
    closed = _tunnel("t-closed", rungs=_passed(Rung.INGEST), rung=Rung.SORT)
    closed.state = TunnelState.RUNNING
    closed.close(ClosureReason.TORRENT_REMOVED, None, 300)
    repository.save(closed)
    repository.mark_seen(closed.id, ALICE, now=310)

    assert reads.queue(_actor(ALICE)).arrivals == ()
    card = _only(reads.queue(_actor(BOB)).arrivals)
    assert card.closure is not None
    assert card.closure.reason is ClosureReason.TORRENT_REMOVED
    assert card.closure.at == 300
    assert card.closure.winner is None


def test_sorted_is_done_before_identified(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """The engine sorts before it identifies: « trié » reads done while « identifié » is in motion (O-16 A)."""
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
    assert _rung(shelved.steps, LadderRung.SORTED).at == 130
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
    assert _rung(card.ladder, LadderRung.SHELVED).resumes is Resumes.HAND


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


def test_a_done_tunnel_has_no_card_but_keeps_its_journey(
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """A tunnel at its end leaves the queue; its journey still answers, every rung done."""
    acquisitions.add(_acquisition(1, ALICE, status="done"))
    repository.save(
        _tunnel("t-done", rungs=_passed(Rung.INGEST, Rung.SORT, Rung.SCRAPE, Rung.PLEX), state=TunnelState.DONE)
    )

    assert reads.queue(_actor(ALICE)).arrivals == ()
    ladder = reads.journey(_actor(ALICE), TunnelId("t-done"))
    assert ladder is not None
    assert {stage.state for stage in ladder} == {StageState.DONE}


def test_the_acquisitions_before_a_tunnel_fill_the_three_k3_buckets(
    reads: CardReads, acquisitions: FakeAcquisitions, downloads: FakeDownloads
) -> None:
    """Takeable, searched with no release, searching and downloading: each its bucket, on its ladder."""
    acquisitions.add(_acquisition(1, ALICE, status="available", grabbed_hash=None, grabbed_at=None))
    acquisitions.add(_acquisition(2, ALICE, status="pending", episode=6, grabbed_hash=None, grabbed_at=None))
    acquisitions.add(
        _acquisition(3, ALICE, status="pending", episode=7, last_search_at=None, grabbed_hash=None, grabbed_at=None)
    )
    acquisitions.add(_acquisition(4, ALICE, episode=8, grabbed_hash="d" * 40, release_name="Silo.S02E08.1080p"))
    acquisitions.add(_acquisition(5, ALICE, status="done", episode=9))
    downloads.torrents["d" * 40] = Download(progress=0.4)

    queue = reads.queue(_actor(ALICE))

    assert [card.episode for card in queue.takeable] == [5]
    assert [card.episode for card in queue.blocked] == [6]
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
    reads: CardReads, repository: TunnelRepository, acquisitions: FakeAcquisitions
) -> None:
    """Stuck, moving and settled: each staged tunnel once, keyed by ``media_id_for`` of its folder."""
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

"""Unit tests for :class:`TunnelRepository` — the tunnel rows of ``app.db`` (K4b P2).

A tunnel saved is read back whole (row, rungs, lifted blocks); its hash names one tunnel; a closure
is seen per account; a unit never filed has no record.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingUnit,
    LiftedBlock,
    ReplacedRelease,
    Resumes,
    Rung,
    RungEntry,
    RungState,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.app.tunnels.repository import ClosureSight, TunnelRepository
from personalscraper.core.sqlite import apply_migrations, open_db
from personalscraper.reports.reasons import StepReason, StepReasonCode


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A migrated ``app.db`` holding two accounts.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    connection = open_db(tmp_path / "app.db")
    apply_migrations(connection, _MIGRATIONS_DIR)
    for account in ("account-a", "account-b"):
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
    """The repository over the migrated store.

    Args:
        conn: The connection.

    Returns:
        The repository.
    """
    return TunnelRepository(conn)


def _blocked_tunnel(tunnel_id: str = "t-1", *, info_hash: str | None = "a" * 40) -> Tunnel:
    """Build a tunnel with every field set: two rungs passed, one lifted block, blocked on the scrape.

    Args:
        tunnel_id: Its id.
        info_hash: Its torrent's hash.

    Returns:
        The tunnel.
    """
    return Tunnel(
        id=TunnelId(tunnel_id),
        created_at=100,
        updated_at=180,
        info_hash=info_hash,
        wanted_id=7,
        followed_id=3,
        media_key="tvdb:81189",
        kind=TunnelKind.EPISODE,
        season=2,
        episode=5,
        carried=((2, 5),),
        release_name="Show.S02E05.1080p",
        chosen_at=90,
        lacks=(StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {"name": "Show", "part": "poster", "cause": "none"}),),
        staging_path="/staging/001-TV Shows/Show",
        rung=Rung.SCRAPE,
        state=TunnelState.BLOCKED,
        block_reason=BlockReason.IDENTITY_PENDING,
        resumes=Resumes.HAND,
        blocked_since=170,
        block_details={"provider": "tvdb", "size": 1024},
        rungs=[
            RungEntry(Rung.INGEST, RungState.BLOCKED, 100, 110),
            RungEntry(Rung.INGEST, RungState.DONE, 120, 130),
            RungEntry(Rung.SORT, RungState.DONE, 130, 150),
            RungEntry(Rung.SCRAPE, RungState.BLOCKED, 150, 170),
        ],
        blocks=[
            LiftedBlock(Rung.INGEST, BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411", "threshold": 1.0}, 110, 120)
        ],
    )


def test_a_saved_tunnel_reads_back_whole(repository: TunnelRepository) -> None:
    """``save`` then ``get``: the row, its rungs and its lifted blocks come back equal."""
    tunnel = _blocked_tunnel()
    repository.save(tunnel)

    assert repository.get(tunnel.id) == tunnel


def test_saving_again_replaces_the_rungs_and_blocks(repository: TunnelRepository) -> None:
    """A second save writes the tunnel as it now is, not beside what it was."""
    tunnel = _blocked_tunnel()
    repository.save(tunnel)
    tunnel.state = TunnelState.CLOSED
    tunnel.block_reason = None
    tunnel.resumes = None
    tunnel.closure_reason = ClosureReason.SUPERSEDED
    tunnel.closure_winner = "Show.S02E05.2160p"
    tunnel.closed_at = 200
    tunnel.rungs = tunnel.rungs[:2]
    tunnel.blocks = []
    repository.save(tunnel)

    assert repository.get(tunnel.id) == tunnel


def test_an_instant_reads_back_to_its_last_digit(repository: TunnelRepository) -> None:
    """A tunnel is read, moved and saved again: an instant rounded by its reading would be written so."""
    tunnel = _blocked_tunnel()
    tunnel.rungs = [RungEntry(Rung.SORT, RungState.DONE, 1700005188.912637, 1700005189.0123456)]
    repository.save(tunnel)

    read = repository.get(tunnel.id)

    assert read is not None
    assert read.rungs == tunnel.rungs


def test_a_folder_seen_gone_reads_back(repository: TunnelRepository) -> None:
    """``folder_left_at`` is saved with its closed tunnel."""
    tunnel = Tunnel(id=TunnelId("t-1"), created_at=100, updated_at=100, staging_path="/staging/x")
    tunnel.close(ClosureReason.SUPERSEDED, "Film.2160p", 120)
    repository.save(tunnel)
    tunnel.folder_left(130)
    repository.save(tunnel)

    assert repository.get(tunnel.id) == tunnel


def test_a_step_error_reads_back_its_failed_step(repository: TunnelRepository) -> None:
    """A tunnel blocked on a step's error: ``failed_step`` comes back with the rest."""
    tunnel = Tunnel(id=TunnelId("t-1"), created_at=100, updated_at=100)
    tunnel.advance(Rung.SCRAPE, 110)
    tunnel.block(BlockReason.STEP_ERROR, {"error": "timeout"}, 120)
    assert tunnel.failed_step is Rung.SCRAPE
    repository.save(tunnel)

    assert repository.get(tunnel.id) == tunnel


def test_a_save_failing_partway_leaves_the_tunnel_as_it_was(
    conn: sqlite3.Connection, repository: TunnelRepository
) -> None:
    """A save whose rungs are refused after its row was written rolls the whole save back."""
    tunnel = _blocked_tunnel()
    repository.save(tunnel)
    saved = repository.get(tunnel.id)
    tunnel.updated_at = 300
    tunnel.release_name = "Show.S02E05.2160p"
    tunnel.blocks = []
    tunnel.rungs = [RungEntry(Rung.SORT, RungState.DONE, 130, 150), RungEntry(Rung.SORT, RungState.BLOCKED, 130, 160)]

    with pytest.raises(sqlite3.IntegrityError):
        repository.save(tunnel)

    assert conn.in_transaction is False
    assert repository.get(tunnel.id) == saved


def test_an_unknown_tunnel_is_none(repository: TunnelRepository) -> None:
    """No tunnel of that id, hash or path: ``None``."""
    assert repository.get(TunnelId("nope")) is None
    assert repository.by_hash("f" * 40) is None
    assert repository.by_staging_path("/nowhere") is None


def test_by_hash_finds_the_one_tunnel_of_a_hash(repository: TunnelRepository) -> None:
    """A hash names one tunnel; a second tunnel of the same hash is refused."""
    repository.save(_blocked_tunnel("t-1"))
    repository.save(_blocked_tunnel("t-2", info_hash="b" * 40))

    found = repository.by_hash("a" * 40)
    assert found is not None
    assert found.id == "t-1"
    with pytest.raises(sqlite3.IntegrityError):
        repository.save(_blocked_tunnel("t-3"))
    assert repository.get(TunnelId("t-3")) is None


def _closed_on(tunnel_id: str, created_at: int, info_hash: str = "a" * 40) -> Tunnel:
    """A tunnel on a hash, closed ``files_absent`` (DESIGN § 2.6).

    Args:
        tunnel_id: Its id.
        created_at: When it opened.
        info_hash: Its torrent's hash.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(id=TunnelId(tunnel_id), created_at=created_at, updated_at=created_at, info_hash=info_hash)
    tunnel.close(ClosureReason.FILES_ABSENT, None, created_at + 1)
    return tunnel


def test_by_hash_reads_the_open_tunnel_before_the_closed_ones(repository: TunnelRepository) -> None:
    """A release back later: its hash has closed tunnels and an open one, which it names whatever their order."""
    repository.save(Tunnel(id=TunnelId("t-open"), created_at=5, updated_at=5, info_hash="a" * 40))
    repository.save(_closed_on("t-later", 10))
    repository.save(_closed_on("t-other", 30, "b" * 40))

    found = repository.by_hash("a" * 40)
    assert found is not None
    assert found.id == "t-open"


def test_by_hash_reads_the_latest_closed_tunnel_when_none_is_open(repository: TunnelRepository) -> None:
    """Every tunnel of the hash closed: the latest opened is the one named."""
    repository.save(_closed_on("t-first", 10))
    repository.save(_closed_on("t-second", 20))

    found = repository.by_hash("a" * 40)
    assert found is not None
    assert found.id == "t-second"


def test_by_staging_path_finds_the_latest_tunnel_of_a_folder(repository: TunnelRepository) -> None:
    """A folder that came back later has several tunnels: the latest opened is the one named."""
    old = Tunnel(id=TunnelId("t-old"), created_at=10, updated_at=20, staging_path="/staging/x", state=TunnelState.DONE)
    new = Tunnel(id=TunnelId("t-new"), created_at=30, updated_at=30, staging_path="/staging/x")
    repository.save(old)
    repository.save(new)

    found = repository.by_staging_path("/staging/x")
    assert found is not None
    assert found.id == "t-new"


def test_a_closure_is_seen_once_for_everybody(repository: TunnelRepository) -> None:
    """``mark_seen`` records one sight, the first; a tunnel saved again keeps it, one not closed takes none."""
    tunnel = _blocked_tunnel()
    repository.save(tunnel)
    assert not repository.mark_seen(tunnel.id, "account-a", now=1)
    tunnel.close(ClosureReason.TORRENT_REMOVED, None, 1000)
    repository.save(tunnel)
    assert repository.closure_seen(tunnel.id) is None

    assert repository.mark_seen(tunnel.id, "account-a", now=1300)
    assert not repository.mark_seen(tunnel.id, "account-b", now=1400)
    repository.save(tunnel)

    assert repository.closure_seen(tunnel.id) == ClosureSight(AccountId("account-a"), 1300)
    assert repository.closures_seen() == {tunnel.id}


def test_a_tunnel_closed_again_is_to_be_seen_again(repository: TunnelRepository) -> None:
    """The mark is on ONE closure: a journey taken up again and closed later says so anew."""
    tunnel = _blocked_tunnel()
    tunnel.close(ClosureReason.TORRENT_REMOVED, None, 1000)
    repository.save(tunnel)
    repository.mark_seen(tunnel.id, "account-a", now=1300)

    tunnel.closed_at = 1500
    repository.save(tunnel)

    assert repository.closure_seen(tunnel.id) is None
    assert repository.closures_seen() == frozenset()
    assert repository.mark_seen(tunnel.id, "account-b", now=1600)


def test_a_unit_never_filed_has_no_record(repository: TunnelRepository) -> None:
    """``filed`` of a unit with no record is ``None``."""
    assert repository.filed(FilingUnit("tmdb:1")) is None


def test_a_filed_unit_reads_back_and_a_later_filing_replaces_it(repository: TunnelRepository) -> None:
    """``record_filed`` then ``filed``; a film (no season nor episode) and an episode are distinct units."""
    repository.save(_blocked_tunnel("t-1"))
    repository.save(_blocked_tunnel("t-2", info_hash="b" * 40))
    film = FilingUnit("tmdb:1")
    episode = FilingUnit("tvdb:2", season=1, episode=3)
    first = FiledRelease(film, TunnelId("t-1"), "a" * 40, "Film.1080p", chosen_at=50, filed_at=60)
    other = FiledRelease(episode, TunnelId("t-1"), "a" * 40, "Show.S01E03", chosen_at=50, filed_at=60)
    repository.record_filed(first)
    repository.record_filed(other)
    assert repository.filed(film) == first
    assert repository.filed(episode) == other

    later = FiledRelease(film, TunnelId("t-2"), None, "Film.2160p", chosen_at=70, filed_at=80)
    repository.record_filed(later)

    assert repository.filed(film) == later
    assert repository.filed(FilingUnit("tvdb:2", season=1)) is None


def test_listed_reads_every_tunnel_oldest_first(repository: TunnelRepository) -> None:
    """``listed`` reads every tunnel, whatever its state, by its opening: the card reads' one walk."""
    repository.save(Tunnel(id=TunnelId("t-late"), created_at=300, updated_at=300, state=TunnelState.DONE))
    repository.save(_blocked_tunnel("t-early"))

    assert [tunnel.id for tunnel in repository.listed()] == ["t-early", "t-late"]
    assert repository.listed()[0] == _blocked_tunnel("t-early")


def test_filed_of_reads_every_unit_of_a_medium(repository: TunnelRepository) -> None:
    """``filed_of`` reads the records of one medium, every season and episode, by season then episode."""
    repository.save(_blocked_tunnel("t-1"))
    later = FiledRelease(FilingUnit("tvdb:2", 1, 4), TunnelId("t-1"), "a" * 40, "Show.S01E04", 50, 60)
    earlier = FiledRelease(FilingUnit("tvdb:2", 1, 3), TunnelId("t-1"), "a" * 40, "Show.S01E03", 50, 60)
    elsewhere = FiledRelease(FilingUnit("tmdb:1"), TunnelId("t-1"), "a" * 40, "Film.1080p", 50, 60)
    for release in (later, earlier, elsewhere):
        repository.record_filed(release)

    assert repository.filed_of("tvdb:2") == [earlier, later]
    assert repository.filed_of("tvdb:9") == []


def test_a_record_replaced_by_a_later_filing_is_kept_with_its_replacement_date(repository: TunnelRepository) -> None:
    """``replaced_of`` reads what was in place before each later filing, and when the later one replaced it."""
    repository.save(_blocked_tunnel("t-1"))
    repository.save(_blocked_tunnel("t-2", info_hash="b" * 40))
    repository.save(_blocked_tunnel("t-3", info_hash="c" * 40))
    episode = FilingUnit("tvdb:2", season=1, episode=3)
    first = FiledRelease(episode, TunnelId("t-1"), "a" * 40, "Show.S01E03.720p", chosen_at=50, filed_at=60)
    second = FiledRelease(episode, TunnelId("t-2"), "b" * 40, "Show.S01E03.1080p", chosen_at=70, filed_at=80)
    third = FiledRelease(episode, TunnelId("t-3"), "c" * 40, "Show.S01E03.2160p", chosen_at=90, filed_at=95)
    for release in (first, second, third):
        repository.record_filed(release)

    assert repository.filed(episode) == third
    assert repository.replaced_of("tvdb:2") == [ReplacedRelease(first, 80), ReplacedRelease(second, 95)]
    assert repository.replaced_of("tmdb:1") == []


def _blocked_on(tunnel_id: str, reason: BlockReason, since: int) -> Tunnel:
    """Build a tunnel blocked on the ingest for *reason* since *since*.

    Args:
        tunnel_id: Its id.
        reason: Its block.
        since: When it was blocked.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(id=TunnelId(tunnel_id), created_at=100, updated_at=100, info_hash=tunnel_id.ljust(40, "0"))
    tunnel.advance(Rung.INGEST, since)
    tunnel.block(reason, {}, since)
    return tunnel


def test_the_tunnels_blocked_on_their_own_read_the_longest_blocked_first(repository: TunnelRepository) -> None:
    """The lift watch's walk: ``resumes`` auto alone, by block time, whatever the order they were stored in."""
    repository.save(_blocked_on("newer", BlockReason.CLIENT_UNREACHABLE, 300))
    repository.save(_blocked_on("by-hand", BlockReason.STEP_ERROR, 100))
    repository.save(_blocked_on("older", BlockReason.INSUFFICIENT_SPACE, 200))

    assert [tunnel.id for tunnel in repository.blocked_on_their_own()] == ["older", "newer"]


def test_the_tunnels_blocked_by_hand_read_the_longest_blocked_first(repository: TunnelRepository) -> None:
    """The lift watch's walk of the vanished: ``resumes`` hand alone, by block time."""
    repository.save(_blocked_on("newer", BlockReason.STEP_ERROR, 300))
    repository.save(_blocked_on("on-its-own", BlockReason.CLIENT_UNREACHABLE, 100))
    repository.save(_blocked_on("older", BlockReason.IDENTITY_PENDING, 200))

    assert [tunnel.id for tunnel in repository.blocked_by_hand()] == ["older", "newer"]

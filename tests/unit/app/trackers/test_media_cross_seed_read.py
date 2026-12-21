"""K6 P15 — ``readMediaCrossSeed``'s read: a medium's origins in the client, each with its pairs (DESIGN § 2.7)."""

from __future__ import annotations

import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

import personalscraper.app.store as app_store_package
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppForbidden, AppUnavailable, RefusalCode
from personalscraper.app.trackers.downloads import DownloadsRead
from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedRead
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.app.trackers.roster import TrackerRoster
from personalscraper.app.trackers.service import DownloadService
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations, open_db
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from tests.unit.app.trackers.read_fixtures import (
    HASH_A,
    HASH_B,
    HASH_C,
    HASH_D,
    NOW,
    FakeClient,
    Session,
    Stores,
    UnreachableClient,
    config_with,
    entry,
)

_MIGRATIONS = Path(app_store_package.__file__).parent / "migrations"


@pytest.fixture
def stores(tmp_path: Path) -> Iterator[Stores]:
    """``acquire.db`` on the test's directory.

    Args:
        tmp_path: The test's directory.

    Yields:
        The stores.
    """
    built = Stores(tmp_path)
    try:
        yield built
    finally:
        built.close()


@pytest.fixture
def tunnels(tmp_path: Path) -> Iterator[TunnelRepository]:
    """The tunnels of a migrated ``app.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The repository.
    """
    conn: sqlite3.Connection = open_db(tmp_path / "app.db")
    apply_migrations(conn, _MIGRATIONS)
    try:
        yield TunnelRepository(conn)
    finally:
        conn.close()


@pytest.fixture
def config(test_config: Config) -> Config:
    """C411 and v3x on, both switched on.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The configuration.
    """
    providers = {name: TrackerProviderConfig(enabled=True, cross_seed=True) for name in ("c411", "v3x")}
    tracker = TrackerConfig(providers=providers, priority=["c411", "v3x"])
    return config_with(test_config).model_copy(update={"tracker": tracker})


def _read(config: Config, stores: Stores, tunnels: TunnelRepository, client: FakeClient) -> MediaCrossSeedRead:
    """Build the read.

    Args:
        config: The configuration.
        stores: The stores.
        tunnels: The tunnels.
        client: The download client.

    Returns:
        The read.
    """
    return MediaCrossSeedRead(
        config,
        stores.open,
        tunnels,
        Session(client),
        pairs=PairsRead(tunnels, lambda: ()),
        switches=lambda: config,
    )


@pytest.mark.parametrize("asked", [MediaRef(tvdb_id=81189), MediaRef(tmdb_id=1396)])
def test_a_medium_is_found_by_any_of_its_ids(
    config: Config, stores: Stores, tunnels: TunnelRepository, asked: MediaRef
) -> None:
    """The acquisition's and the follow's ids name the origin, with its pairs; its copy is not one."""
    followed_id = stores.follow("Show", ref=MediaRef(tvdb_id=81189, tmdb_id=1396))
    stores.grabbed(HASH_A, followed_id, ref=MediaRef(tvdb_id=81189))
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash=HASH_B)
    client = FakeClient([entry(HASH_A, name="Show.S01E10", tags=["c411"]), entry(HASH_B), entry(HASH_C)])

    (origin,) = _read(config, stores, tunnels, client).read(asked)  # type: ignore[misc]

    assert (origin.info_hash, origin.name, origin.tracker, origin.title_excluded) == (
        HASH_A,
        "Show.S01E10",
        "c411",
        False,
    )
    assert [(pair.tracker, pair.state, pair.entry_hash) for pair in origin.pairs] == [("v3x", "active", HASH_B)]


def test_a_torrent_the_tunnel_identified_is_found_too(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A torrent added by hand: only its tunnel names its medium."""
    tunnels.save(
        Tunnel(
            id=TunnelId("tunnel-1"),
            info_hash=HASH_D,
            kind=TunnelKind.MOVIE,
            media_key="tmdb:603",
            created_at=NOW,
            updated_at=NOW,
        )
    )
    client = FakeClient([entry(HASH_D, name="Film.1999")])

    found = _read(config, stores, tunnels, client).read(MediaRef(tmdb_id=603))

    assert found is not None
    assert [origin.info_hash for origin in found] == [HASH_D]


def test_a_film_and_a_show_of_one_number_are_told_apart_by_the_kind(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """D14: ``tmdb/603`` names a film and a show; the kind asked keeps the torrents of that one only."""
    shared = MediaRef(tmdb_id=603)
    stores.grabbed(HASH_A, stores.follow("Show", ref=shared, kind="show"), ref=shared)
    stores.grabbed(
        HASH_B, stores.follow("Film", ref=shared, kind="movie"), kind="movie", season=None, episode=None, ref=shared
    )
    client = FakeClient([entry(HASH_A), entry(HASH_B)])
    read = _read(config, stores, tunnels, client)

    def hashes(kind: str | None) -> set[str]:
        """The origins' hashes for one kind asked."""
        return {origin.info_hash for origin in read.read(shared, kind) or ()}  # type: ignore[arg-type]

    assert (hashes("movie"), hashes("show"), hashes(None)) == ({HASH_B}, {HASH_A}, {HASH_A, HASH_B})


def test_a_medium_without_a_torrent_is_an_empty_list(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """No origin carries it: empty, not unknown."""
    stores.grabbed(HASH_A, stores.follow("Show"), ref=MediaRef(tvdb_id=81189))

    assert _read(config, stores, tunnels, FakeClient([entry(HASH_B)])).read(MediaRef(tvdb_id=81189)) == ()


def test_a_tracker_switched_on_since_the_boot_is_listed(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The pairs follow the switches asked at the read, not the configuration the process booted with."""
    off = {name: held.model_copy(update={"cross_seed": False}) for name, held in config.tracker.providers.items()}
    boot = config.model_copy(update={"tracker": config.tracker.model_copy(update={"providers": off})})
    stores.grabbed(HASH_A, stores.follow("Show"), ref=MediaRef(tvdb_id=81189))
    read = MediaCrossSeedRead(
        boot,
        stores.open,
        tunnels,
        Session(FakeClient([entry(HASH_A, tags=["c411"])])),
        pairs=PairsRead(tunnels, lambda: ()),
        switches=lambda: config,
    )

    found = read.read(MediaRef(tvdb_id=81189))

    assert found is not None
    assert [pair.tracker for pair in found[0].pairs] == ["v3x"]


def test_a_client_that_does_not_answer_is_said(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """``None``: the service refuses 503."""
    assert _read(config, stores, tunnels, UnreachableClient([])).read(MediaRef(tvdb_id=81189)) is None


def _actor(*rights: Right) -> Actor:
    """An ordinary actor holding the given rights.

    Args:
        *rights: Its role's rights.

    Returns:
        The actor, on an instance that forbids nothing.
    """
    return Actor(
        account_id=AccountId("account-someone"),
        name="Someone",
        role_id=RoleId("role-member"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(rights),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )


def _service(config: Config, stores: Stores, tunnels: TunnelRepository, client: FakeClient) -> DownloadService:
    """The service over the medium's read.

    Args:
        config: The configuration.
        stores: The stores.
        tunnels: The tunnels.
        client: The download client.

    Returns:
        The service, its other acts unwired.
    """
    return DownloadService(
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        _read(config, stores, tunnels, client),
        config=config,
        session=Session(client),  # type: ignore[arg-type]
        open_store=stores.open,
        event_bus=EventBus(),
        journal=AppDestructionJournal(Path("unused.db")),
    )


def test_the_act_asks_trackers_view(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """Without it nothing is read; with it, a client that does not answer is refused 503."""
    client = UnreachableClient([])
    service = _service(config, stores, tunnels, client)

    with pytest.raises(AppForbidden):
        service.read_media_cross_seed(_actor(Right.LIBRARY_READ), MediaRef(tvdb_id=1))
    with pytest.raises(AppUnavailable) as refused:
        service.read_media_cross_seed(_actor(Right.TRACKERS_VIEW), MediaRef(tvdb_id=1))

    assert refused.value.code is RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE


def test_none_of_the_three_reads_opens_a_connection(
    config: Config, stores: Stores, tunnels: TunnelRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No tracker is called: the pairs are ``acquire.db``'s."""

    def refuse(*args: object) -> None:
        raise AssertionError("a read opened a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    followed_id = stores.follow("Show", ref=MediaRef(tvdb_id=81189))
    stores.grabbed(HASH_A, followed_id)
    client = FakeClient([entry(HASH_A, tags=["c411"])])
    pairs = PairsRead(tunnels, lambda: ())
    wiring = {"pairs": pairs, "switches": lambda: config}

    DownloadsRead(config, stores.open, tunnels, Session(client), **wiring).read()  # type: ignore[arg-type]
    TrackerRoster(config, stores.open, Session(client), **wiring).read()  # type: ignore[arg-type]
    found = _read(config, stores, tunnels, client).read(MediaRef(tvdb_id=81189))

    assert found is not None
    assert [pair.state for pair in found[0].pairs] == ["notSearched"]

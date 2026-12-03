"""K5 P14 — ``DownloadsRead.read``: one row per client entry, and DESIGN § 2.5's fields."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

import personalscraper.app.store as app_store_package
from personalscraper.acquire.domain import WantedItem
from personalscraper.app.trackers.downloads import (
    CrossSeedQuota,
    DownloadDeferral,
    Downloads,
    DownloadsRead,
    DownloadState,
)
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.conf.staging import find_ingest_dir, staging_path
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations, open_db
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from tests.fixtures.torrent_scope import SCOPE, SCOPED_TORRENT_CONFIG
from tests.unit.app.trackers.read_fixtures import (
    FLOOR_S,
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
    """The tests' trackers over a staging whose ingest directory exists, with no ratio guard of its own.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The configuration.
    """
    built = config_with(test_config)
    staging_path(built, find_ingest_dir(built)).mkdir(parents=True, exist_ok=True)
    return built


def _read(config: Config, stores: Stores, tunnels: TunnelRepository, client: FakeClient | None) -> Downloads:
    """Read the downloads at the tests' clock.

    Args:
        config: The configuration.
        stores: The stores.
        tunnels: The tunnels.
        client: The download client, ``None`` for none configured.

    Returns:
        The read.
    """
    read = DownloadsRead(config, stores.open, tunnels, Session(client), clock=lambda: float(NOW))
    return read.read()


def _content(tmp_path: Path, name: str) -> Path:
    """Make a downloaded file.

    Args:
        tmp_path: The test's directory.
        name: Its name.

    Returns:
        Its path.
    """
    path = tmp_path / name
    path.write_text("media")
    return path


def test_one_row_per_entry_with_the_clients_own_facts(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The client is listed once; every entry has its own row with its rates, volumes and swarm."""
    item = entry(HASH_A, tags=["c411"], ratio=0.42, state="stalledDL", progress=0.5)
    item.uploaded_bytes, item.downloaded_bytes = 10, 20
    item.download_speed, item.upload_speed = 30, 40
    item.swarm_seeds, item.swarm_leechers = 0, 3
    item.eta_seconds = 90
    client = FakeClient([item, entry(HASH_B, tags=["tr4ker"])])

    read = _read(config, stores, tunnels, client)

    assert client.listings == 1
    assert read.client_available is True
    assert [row.info_hash for row in read.downloads] == [HASH_A, HASH_B]
    first = read.downloads[0]
    assert (first.state, first.ratio, first.progress, first.eta_seconds) == (DownloadState.STALLED, 0.42, 0.5, 90)
    assert (first.uploaded_bytes, first.downloaded_bytes, first.upload_rate, first.download_rate) == (10, 20, 40, 30)
    assert (first.swarm_seeds, first.swarm_leechers) == (0, 3)
    assert first.cross_seed is None


def test_a_client_error_reason_reads_errored(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """A broken torrent reads errored whatever its raw state, with the client's reason."""
    read = _read(config, stores, tunnels, FakeClient([entry(HASH_A, error_reason="missing files")]))

    assert (read.downloads[0].state, read.downloads[0].error_reason) == (DownloadState.ERRORED, "missing files")


def test_a_direct_add_matched_by_host_shows_its_tracker(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A direct add carries no tracker tag: its announce host names it; an unknown host names none."""
    client = FakeClient(
        [
            entry(HASH_A, tracker_url="https://c411.org/announce/x"),
            entry(HASH_B, tracker_url="https://elsewhere.test/announce/x"),
        ]
    )

    read = _read(config, stores, tunnels, client)

    assert [row.tracker for row in read.downloads] == ["c411", None]


def test_the_medium_is_the_wanted_rows(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """Title, ids, kind, season, episode and poster come from the wanted row that grabbed the hash."""
    followed = stores.follow("President Curtis", ref=MediaRef(tvdb_id=466198, tmdb_id=296756), poster="p.webp")
    stores.grabbed(HASH_A.upper(), followed, ref=MediaRef(tvdb_id=466198, tmdb_id=296756))

    row = _read(config, stores, tunnels, FakeClient([entry(HASH_A, tags=["c411"])])).downloads[0]

    assert (row.title, row.kind, row.season, row.episode) == ("President Curtis", "episode", 1, 10)
    assert row.ids == MediaRef(tvdb_id=466198, tmdb_id=296756)
    assert row.poster == "p.webp"


def test_else_the_tunnels_with_its_staging_folder(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """A torrent no wanted row grabbed takes its medium from its tunnel, and the folder it carries."""
    followed = stores.follow("American Dad!")
    tunnels.save(
        Tunnel(
            id=TunnelId("t-1"),
            created_at=NOW,
            updated_at=NOW,
            info_hash=HASH_A,
            followed_id=followed,
            media_key="tvdb:73141",
            kind=TunnelKind.SEASON,
            season=22,
            staging_path="/staging/002-TVSHOWS/American Dad",
        )
    )

    row = _read(config, stores, tunnels, FakeClient([entry(HASH_A)])).downloads[0]

    assert (row.title, row.kind, row.season, row.episode) == ("American Dad!", "season", 22, None)
    assert row.ids == MediaRef(tvdb_id=73141)
    assert row.folder == "/staging/002-TVSHOWS/American Dad"


def test_else_the_torrents_name(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """An entry nothing knows is named by its torrent; its kind is read from the name."""
    client = FakeClient(
        [
            entry(HASH_A, name="Show.S01E02.1080p.WEB"),
            entry(HASH_B, name="Show.S01.1080p.WEB"),
            entry(HASH_C, name="A.Movie.2020.1080p.WEB"),
        ]
    )

    rows = _read(config, stores, tunnels, client).downloads

    assert [(row.title, row.kind, row.season, row.episode) for row in rows] == [
        ("Show.S01E02.1080p.WEB", "episode", 1, 2),
        ("Show.S01.1080p.WEB", "season", 1, None),
        ("A.Movie.2020.1080p.WEB", "movie", None, None),
    ]
    assert rows[0].ids is None
    assert rows[0].poster is None
    assert rows[0].folder is None


def test_a_ratio_deferral_carries_its_tracker_and_that_trackers_own_floor(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path
) -> None:
    """The floor is the tracker's ``economy.min_ratio``, not ``ingest.min_ratio`` (0: off by default)."""
    path = _content(tmp_path, "a.mkv")
    client = FakeClient(
        [
            entry(HASH_A, tags=["c411"], ratio=0.5, content_path=path),
            entry(HASH_B, tags=["c411"], ratio=1.5, content_path=path),
        ]
    )

    rows = _read(config, stores, tunnels, client).downloads

    assert rows[0].deferral == DownloadDeferral(reason="ratio_below_threshold", tracker="c411", minimum_ratio=1.0)
    assert rows[1].deferral is None


def test_the_other_deferral_causes_name_no_tracker(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path
) -> None:
    """``content_missing`` and ``insufficient_space`` carry no tracker and no floor."""
    path = _content(tmp_path, "big.mkv")
    client = FakeClient(
        [
            entry(HASH_A, content_path=tmp_path / "gone.mkv"),
            entry(HASH_B, content_path=path, size_bytes=10**18),
        ]
    )

    rows = _read(config, stores, tunnels, client).downloads

    assert [row.deferral for row in rows] == [
        DownloadDeferral(reason="content_missing", tracker=None, minimum_ratio=None),
        DownloadDeferral(reason="insufficient_space", tracker=None, minimum_ratio=None),
    ]


def test_nothing_is_deferred_that_the_ingest_will_not_take(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path
) -> None:
    """An entry still downloading, one already ingested and a cross-seed wait on nothing."""
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    (config.paths.data_dir / "ingested_torrents.json").write_text(json.dumps({HASH_B: {}}))
    client = FakeClient(
        [
            entry(HASH_A, progress=0.5, state="downloading", content_path=tmp_path / "gone.mkv"),
            entry(HASH_B, content_path=tmp_path / "gone.mkv"),
            entry(HASH_C, tags=[SEED_PURE], content_path=tmp_path / "gone.mkv"),
        ]
    )

    rows = _read(config, stores, tunnels, client).downloads

    assert [row.deferral for row in rows] == [None, None, None]


def test_a_cross_seed_entry_says_so(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """``provenance`` is ``crossSeed`` on the cross-seed tag, else ``downloaded``."""
    client = FakeClient([entry(HASH_A, tags=[SEED_PURE]), entry(HASH_B, tags=["c411"])])

    rows = _read(config, stores, tunnels, client).downloads

    assert [row.provenance for row in rows] == ["crossSeed", "downloaded"]


def test_the_deadline_is_the_seed_time_still_owed(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """``now + (floor - seeded)`` while unmet; none when nothing is owed or it is met."""
    stores.obligation(HASH_A)
    met = stores.obligation(HASH_B)
    stores.seeding.seed.mark_satisfied(met, NOW, "ratio")
    client = FakeClient(
        [
            entry(HASH_A, seeding_time_s=1_000),
            entry(HASH_B, seeding_time_s=1_000),
            entry(HASH_C, seeding_time_s=1_000),
        ]
    )

    rows = _read(config, stores, tunnels, client).downloads

    assert [row.deadline for row in rows] == [NOW + FLOOR_S - 1_000, None, None]


def test_an_unreachable_client_is_said_and_the_quota_still_served(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """``clientAvailable`` is false on a ``TorrentClientError``; no client configured is the same."""
    read = _read(config, stores, tunnels, UnreachableClient([]))
    none = _read(config, stores, tunnels, None)

    assert (read.client_available, read.downloads) == (False, ())
    assert (none.client_available, none.downloads) == (False, ())
    assert read.cross_seed_quota.per_day == config.cross_seed.max_searches_per_day


def test_the_quota_is_the_days_count_against_the_configured_bound(
    test_config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """O-15 A: the quota is served from config and ``cross_seed_quota``."""
    config = config_with(
        test_config, cross_seed=CrossSeedConfig(max_searches_per_day=5, min_delay_between_searches_s=7)
    )
    stores.seeding.cross_seed.increment_daily_count()
    stores.seeding.cross_seed.increment_daily_count()

    read = _read(config, stores, tunnels, FakeClient([]))

    assert read.cross_seed_quota == CrossSeedQuota(used=2, per_day=5, delay_seconds=7)


def test_a_scoped_instance_reads_its_own_entries(
    test_config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Another instance's torrents in a shared client are not this instance's downloads."""
    config = config_with(test_config, SCOPED_TORRENT_CONFIG)
    tags = [*SCOPE.instance_tags, SEED_ONLY]
    client = FakeClient(
        [entry(HASH_A, category=SCOPE.category, tags=tags), entry(HASH_B, category="prod"), entry(HASH_D)]
    )

    read = _read(config, stores, tunnels, client)

    assert [(row.info_hash, row.provenance) for row in read.downloads] == [(HASH_A, "crossSeed")]


def test_an_unscoped_instance_leaves_the_sandboxes_out(
    test_config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A sandbox's torrents are not this instance's, as the watcher's poll leaves them out."""
    torrent = config_with(test_config).torrent
    entry_config = torrent.clients["qbit"].model_copy(update={"sandbox_categories": ("tm-dev",)})
    config = config_with(test_config, torrent.model_copy(update={"clients": {"qbit": entry_config}}))
    client = FakeClient([entry(HASH_A, category="tm-dev/x"), entry(HASH_B)])

    read = _read(config, stores, tunnels, client)

    assert [row.info_hash for row in read.downloads] == [HASH_B]


def test_a_standalone_wanted_row_keeps_the_torrents_name(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A wanted row with no follow has no title of its own: the torrent's name stands, its ids are kept."""
    wanted_id = stores.seeding.wanted.add(
        WantedItem(media_ref=MediaRef(tmdb_id=603), kind="movie", status="pending", enqueued_at=NOW)
    )
    stores.seeding.wanted.mark_grabbed(wanted_id, HASH_A)

    row = _read(config, stores, tunnels, FakeClient([entry(HASH_A, name="The.Matrix.1999")])).downloads[0]

    assert (row.title, row.kind, row.ids) == ("The.Matrix.1999", "movie", MediaRef(tmdb_id=603))

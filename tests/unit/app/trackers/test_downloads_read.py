"""K5 P14 — ``DownloadsRead.read``: one row per client entry, and DESIGN § 2.5's fields."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path

import guessit
import pytest

import personalscraper.acquire._cross_seed_support as cross_seed_support
import personalscraper.app.store as app_store_package
import personalscraper.app.trackers.held_poster as held_poster_module
from personalscraper.acquire._provenance_store import _ProvenanceSubStore
from personalscraper.acquire._wanted_store import _WantedSubStore
from personalscraper.acquire.domain import WantedCandidate, WantedItem
from personalscraper.acquire.ratio_cost import GrabCost, RatioCost
from personalscraper.acquire.store import _FollowSubStore
from personalscraper.api.torrent._base import TorrentErrorCode
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppForbidden
from personalscraper.app.trackers.downloads import (
    CrossSeedQuota,
    DownloadDeferral,
    Downloads,
    DownloadsRead,
    DownloadState,
)
from personalscraper.app.trackers.held_poster import held_posters, media_in
from personalscraper.app.trackers.media import composed_title, wanted_by_hash
from personalscraper.app.trackers.pairs import CrossSeedPairView, PairsRead, TorrentCrossSeed
from personalscraper.app.trackers.service import DownloadService
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.conf.models.api_config import (
    TorrentClientEntry,
    TorrentConfig,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.conf.staging import find_ingest_dir, staging_path
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations, open_db
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.indexer.library_view import IndexItem, LibraryIndex
from tests._store_chains import ACQUIRE_CHAIN, chain_upto
from tests.fixtures.acquire_rows import file_journey, place_journey
from tests.fixtures.torrent_scope import SCOPE, SCOPED_TORRENT_CONFIG
from tests.unit.app.library.world import FixtureIndex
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


def _read(
    config: Config,
    stores: Stores,
    tunnels: TunnelRepository,
    client: FakeClient | None,
    media_in: Callable[[Iterable[str]], Mapping[str, IndexItem]] | None = None,
) -> Downloads:
    """Read the downloads at the tests' clock.

    Args:
        config: The configuration.
        stores: The stores.
        tunnels: The tunnels.
        client: The download client, ``None`` for none configured.
        media_in: Reads the medium of each library folder.

    Returns:
        The read.
    """
    read = DownloadsRead(
        config,
        stores.open,
        tunnels,
        Session(client),
        pairs=PairsRead(tunnels, lambda: ()),
        switches=lambda: config,
        clock=lambda: float(NOW),
        media_in=media_in,
    )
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
    client = FakeClient([item, entry(HASH_B, tags=["draupnirr"])])

    read = _read(config, stores, tunnels, client)

    assert client.listings == 1
    assert read.client_available is True
    assert [row.info_hash for row in read.downloads] == [HASH_A, HASH_B]
    first = read.downloads[0]
    assert (first.state, first.ratio, first.progress, first.eta_seconds) == (DownloadState.STALLED, 0.42, 0.5, 90)
    assert (first.uploaded_bytes, first.downloaded_bytes, first.upload_rate, first.download_rate) == (10, 20, 40, 30)
    assert (first.swarm_seeds, first.swarm_leechers) == (0, 3)


def test_every_origin_carries_its_pairs_and_a_cross_seeds_entry_none(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """``cross_seed`` is on the origin's row; the entry its pair names is a cross-seed, without a block."""
    stores.seeding.cross_seed_pairs.write_outcome(
        HASH_A, "v3x", state="active", at=NOW, candidate="Copy", via="search", entry_hash=HASH_B
    )
    client = FakeClient([entry(HASH_A, tags=["c411"]), entry(HASH_B)])

    origin, copy = _read(config, stores, tunnels, client).downloads

    assert (origin.provenance, copy.provenance) == ("downloaded", "crossSeed")
    assert origin.cross_seed == TorrentCrossSeed(
        pairs=(
            CrossSeedPairView(tracker="v3x", state="active", candidate="Copy", via="search", at=NOW, entry_hash=HASH_B),
        ),
        title_excluded=False,
    )
    assert copy.cross_seed is None


def test_a_tracker_switched_on_since_the_boot_is_listed(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The pairs follow the switches asked at the read, not the configuration the process booted with."""
    off = {name: held.model_copy(update={"cross_seed": False}) for name, held in config.tracker.providers.items()}
    boot = config.model_copy(update={"tracker": config.tracker.model_copy(update={"providers": off})})
    read = DownloadsRead(
        boot,
        stores.open,
        tunnels,
        Session(FakeClient([entry(HASH_A, tags=["c411"])])),
        pairs=PairsRead(tunnels, lambda: ()),
        switches=lambda: config,
        clock=lambda: float(NOW),
    )

    (row,) = read.read().downloads

    assert row.cross_seed is not None
    assert [pair.tracker for pair in row.cross_seed.pairs] == ["v3x"]


def test_a_client_error_code_reads_errored(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """A broken torrent reads errored whatever its raw state, with its code."""
    read = _read(config, stores, tunnels, FakeClient([entry(HASH_A, error_code=TorrentErrorCode.MISSING_FILES)]))

    assert (read.downloads[0].state, read.downloads[0].error_code) == (
        DownloadState.ERRORED,
        TorrentErrorCode.MISSING_FILES,
    )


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


def _candidate(info_hash: str, rank: int, freeleech: bool | None) -> WantedCandidate:
    """A release a search ranked, with what its tracker said of freeleech.

    Args:
        info_hash: Its hash.
        rank: Its rank in the set.
        freeleech: ``True`` free, ``False`` counted, ``None`` not stated.

    Returns:
        The candidate.
    """
    return WantedCandidate(
        rank=rank,
        provider="c411",
        title="President.Curtis.S01E10.MULTi.1080p.WEB-NOGRP",
        info_hash=info_hash,
        size_bytes=1_000,
        seeders=5,
        resolution="1080p",
        source="WEB",
        language="MULTi",
        score=10,
        season=1,
        episode=10,
        searched_at=NOW,
        freeleech=freeleech,
    )


@pytest.mark.parametrize("stated", [True, False, None])
def test_the_release_taken_says_what_its_tracker_stated_of_freeleech(
    config: Config, stores: Stores, tunnels: TunnelRepository, stated: bool | None
) -> None:
    """The freeleech of the release taken is the one its search stored, read by the hash that was grabbed.

    The film journey of 2026-12-26: every release offered was stated freeleech, the one taken too, and neither
    the torrent's card nor its panel said so. Another candidate of the same search says nothing of this entry.
    """
    followed = stores.follow("President Curtis", ref=MediaRef(tvdb_id=466198))
    wanted_id = stores.grabbed(HASH_A.upper(), followed, ref=MediaRef(tvdb_id=466198))
    stores.seeding.candidates.replace(
        wanted_id, [_candidate(HASH_B, 1, not stated if stated is not None else True), _candidate(HASH_A, 2, stated)]
    )

    rows = _read(config, stores, tunnels, FakeClient([entry(HASH_A, tags=["c411"]), entry(HASH_C)])).downloads

    assert [row.freeleech for row in rows] == [stated, None], "an entry no search of this instance took says nothing"


def test_a_reading_older_than_the_grab_says_nothing_of_freeleech(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A candidate the grab did not read again says nothing: the search's reading is no fact of the grab.

    The freeleech is said on the torrent as a fact of its grab (« this download was not counted »). A
    candidate still dated before the grab's claim carries the SEARCH pass's reading (a grab recovered after
    a crash, a row taken before the grab kept its own): a window that closed in between would make it false.
    """
    followed = stores.follow("President Curtis", ref=MediaRef(tvdb_id=466198))
    wanted_id = stores.grabbed(HASH_A, followed, ref=MediaRef(tvdb_id=466198), claimed_at=NOW + 60)
    stores.seeding.candidates.replace(wanted_id, [_candidate(HASH_A, 1, True)])

    rows = _read(config, stores, tunnels, FakeClient([entry(HASH_A, tags=["c411"])])).downloads

    assert [row.freeleech for row in rows] == [None]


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


@pytest.mark.parametrize(
    "gone",
    [
        {"filed_path": "/library/Show"},
        {"folder_left_at": NOW},
        {"folder_taken_by": "tvdb:1"},
    ],
    ids=["filed", "left", "taken"],
)
def test_a_tunnel_whose_folder_is_gone_serves_none(
    config: Config, stores: Stores, tunnels: TunnelRepository, gone: dict[str, object]
) -> None:
    """A filed tunnel, or one whose folder left or was taken, no longer holds its staging folder."""
    tunnels.save(
        Tunnel(
            id=TunnelId("t-1"),
            created_at=NOW,
            updated_at=NOW,
            info_hash=HASH_A,
            staging_path="/staging/002-TVSHOWS/Show",
            **gone,  # type: ignore[arg-type]
        )
    )

    row = _read(config, stores, tunnels, FakeClient([entry(HASH_A)])).downloads[0]

    assert row.folder is None


def test_with_no_tunnel_the_folder_is_the_grab_records_until_dispatch(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The grab's record names the folder while the medium is in the staging, none once dispatched."""
    for info_hash in (HASH_A, HASH_B):
        stores.seeding.provenance.upsert_grab(info_hash, followed_id=None, media_ref=None, kind="movie", grabbed_at=NOW)
        place_journey(stores.seeding, info_hash, path=f"/staging/001-MOVIES/{info_hash[:4]}")
    file_journey(stores.seeding, HASH_B, dispatch_path="/library/Movie", dispatched_at=NOW)

    rows = _read(config, stores, tunnels, FakeClient([entry(HASH_A), entry(HASH_B)])).downloads

    assert [row.folder for row in rows] == [f"/staging/001-MOVIES/{HASH_A[:4]}", None]


def test_a_hash_several_rows_hold_reads_as_the_season_else_the_oldest(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A pack's season row wins over an older episode row; with no season row, the oldest row names it."""
    followed = stores.follow("The Show")
    stores.grabbed(HASH_A, followed, kind="episode", season=3, episode=1)
    stores.grabbed(HASH_A, followed, kind="season", season=3, episode=None)
    stores.grabbed(HASH_B, followed, kind="episode", season=4, episode=1)
    stores.grabbed(HASH_B, followed, kind="episode", season=4, episode=2)

    rows = _read(config, stores, tunnels, FakeClient([entry(HASH_A), entry(HASH_B)])).downloads

    assert [(row.kind, row.season, row.episode) for row in rows] == [("season", 3, None), ("episode", 4, 1)]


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


def _library(tmp_path: Path) -> Callable[[Iterable[str]], Mapping[str, IndexItem]]:
    """Build a library holding a show, a film, and a folder two titles share.

    Args:
        tmp_path: Pytest's temporary directory.

    Returns:
        The application's read of which medium a folder holds.
    """
    index = FixtureIndex(tmp_path / "library.db")
    index.mount(1, Path("/Volumes/Disk/medias"))
    index.episodes(index.item("Harbour", kind="show", tvdb="101"), 1, [1], folder="series/Harbour (2020)/Saison 01")
    index.movie_file(index.item("Heat", tmdb="949"), "films/Heat (1995)")
    for number in ("1", "2"):
        index.movie_file(index.item("Twice", tmdb=number), "films/Twice (2001)")
    index.conn.commit()
    return lambda folders: media_in(LibraryIndex(index.path), folders)


def test_else_the_library_folder_it_was_filed_in(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path
) -> None:
    """A torrent filed before the journeys were kept is the medium of the folder its seeding record names."""
    held = {
        "a" * 40: ("Harbour.S01E02.1080p.WEB", "series/Harbour (2020)"),
        "b" * 40: ("Harbour.INTEGRALE.1080p.WEB", "series/Harbour (2020)"),
        "c" * 40: ("Heat.1995.1080p", "films/Heat (1995)"),
    }
    for info_hash, (_name, folder) in held.items():
        stores.obligation(info_hash, dispatched_path=f"/Volumes/Disk/medias/{folder}")
    client = FakeClient([entry(info_hash, name=name) for info_hash, (name, _folder) in held.items()])

    rows = _read(config, stores, tunnels, client, _library(tmp_path)).downloads

    show, film = MediaRef(tvdb_id=101), MediaRef(tmdb_id=949)
    assert [(row.name, row.title, row.kind, row.season, row.episode, row.ids) for row in rows] == [
        ("Harbour.S01E02.1080p.WEB", "Harbour", "episode", 1, 2, show),
        ("Harbour.INTEGRALE.1080p.WEB", "Harbour", "season", None, None, show),
        ("Heat.1995.1080p", "Heat", "movie", None, None, film),
    ]


@pytest.mark.parametrize(
    ("name", "folders"),
    [
        ("Harbour.S01.1080p.WEB", ()),  # no record
        ("Harbour.S01.1080p.WEB", (None,)),  # a record that names no folder
        ("Harbour.S01.1080p.WEB", ("series/Harbour (2020)", None)),  # half of it is known by nothing
        ("Pack.2024.1080p", ("films/Heat (1995)", "series/Harbour (2020)")),  # filed as several media
        ("Twice.2001.1080p", ("films/Twice (2001)",)),  # a folder two titles hold
        ("Gone.2001.1080p", ("films/Gone (2001)",)),  # a folder the library holds no more
        ("Heat.S01.1080p", ("films/Heat (1995)",)),  # a season is no film
    ],
)
def test_on_a_doubt_the_folder_names_nothing(
    config: Config,
    stores: Stores,
    tunnels: TunnelRepository,
    tmp_path: Path,
    name: str,
    folders: tuple[str | None, ...],
) -> None:
    """The torrent keeps its own name and no medium: a wrong poster is worse than none."""
    for tracker, folder in zip(("c411", "other"), folders, strict=False):
        path = None if folder is None else f"/Volumes/Disk/medias/{folder}"
        stores.obligation(HASH_A, tracker=tracker, dispatched_path=path)

    (row,) = _read(config, stores, tunnels, FakeClient([entry(HASH_A, name=name)]), _library(tmp_path)).downloads

    assert (row.title, row.ids) == (name, None)


def test_a_pack_of_several_seasons_is_a_season_pack_numbering_none(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A name numbering several seasons is not a film: it is a season pack, of no one season."""
    client = FakeClient(
        [
            entry(HASH_A, name="Show.S01-S03.COMPLETE.1080p.WEB"),
            entry(HASH_B, name="Show.S01S02.1080p"),
            entry(HASH_C, name="Show.INTEGRALE.S01.S05.FRENCH"),
        ]
    )

    rows = _read(config, stores, tunnels, client).downloads

    assert [(row.kind, row.season, row.episode) for row in rows] == [("season", None, None)] * 3


def test_a_trackers_min_ratio_defers_nothing(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path
) -> None:
    """c411's ``economy.min_ratio`` 1.0 is its obligations' floor: under ``ingest.min_ratio`` 0 nothing is deferred.

    Assertion changed by rows 826/832: it asserted a ratio deferral on the tracker's 1.0, tracker named.
    """
    path = _content(tmp_path, "a.mkv")
    client = FakeClient(
        [
            entry(HASH_A, tags=["c411"], ratio=0.5, content_path=path),
            entry(HASH_B, tags=["c411"], ratio=1.5, content_path=path),
        ]
    )

    rows = _read(config, stores, tunnels, client).downloads

    assert [row.deferral for row in rows] == [None, None]


def test_the_global_floor_is_never_served_as_a_trackers_minimum(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path
) -> None:
    """Under ``ingest.min_ratio``, a tracker declaring no floor of its own and an untagged entry serve none."""
    no_floor = TrackerProviderConfig(
        enabled=True, economy=TrackerEconomyConfig(target_ratio=2.0, min_seed_time=FLOOR_S)
    )
    config = config.model_copy(
        update={
            "tracker": TrackerConfig(providers={"v3x": no_floor}),
            "ingest": config.ingest.model_copy(update={"min_ratio": 0.8}),
        }
    )
    path = _content(tmp_path, "a.mkv")
    client = FakeClient(
        [entry(HASH_A, tags=["v3x"], ratio=0.5, content_path=path), entry(HASH_B, ratio=0.5, content_path=path)]
    )

    rows = _read(config, stores, tunnels, client).downloads

    # Rows 826/832: the global floor defers both; no tracker is named, a tracker's own floor no longer existing.
    assert [row.deferral for row in rows] == [
        DownloadDeferral(reason="ratio_below_threshold", tracker=None, minimum_ratio=None),
        DownloadDeferral(reason="ratio_below_threshold", tracker=None, minimum_ratio=None),
    ]


def test_the_other_deferral_causes_name_no_tracker(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``content_missing`` and ``insufficient_space`` carry no tracker and no floor."""
    # A content ingest would clone on the same volume takes no room: copy it from another volume.
    monkeypatch.setattr("personalscraper.ingest.deferral._clones_in_place", lambda *_a: False)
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


def test_a_grab_carrying_the_cross_seed_tag_reads_downloaded(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A torrent this application grabbed is ``downloaded`` whatever its tag; a tagged one no grab knows is not.

    The tag marks what the ingest must not take again, and a grab kept for seeding carries it too: read by
    the tag alone, the grab's panel said « Cross-seed d'un torrent déjà présent ».
    """
    stores.seeding.provenance.upsert_grab(HASH_A, followed_id=None, media_ref=None, kind="movie", grabbed_at=NOW)
    client = FakeClient([entry(HASH_A, tags=[SEED_PURE]), entry(HASH_B, tags=[SEED_PURE])])

    rows = _read(config, stores, tunnels, client).downloads

    assert [row.provenance for row in rows] == ["downloaded", "crossSeed"]


def test_a_grab_kept_for_seeding_says_so_not_cross_seed(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Row 866: grabbed here then marked kept for seeding, it is ``seedOnly`` (never filed), not a cross-seed."""
    followed = stores.follow("Glass Harbour", ref=MediaRef(tmdb_id=900001))
    stores.grabbed(HASH_A, followed, ref=MediaRef(tmdb_id=900001))
    client = FakeClient(
        [entry(HASH_A, tags=[SEED_PURE]), entry(HASH_B, tags=[SEED_PURE]), entry(HASH_D, tags=["c411"])]
    )

    rows = _read(config, stores, tunnels, client).downloads

    assert [(row.info_hash, row.provenance) for row in rows] == [
        (HASH_A, "seedOnly"),
        (HASH_B, "crossSeed"),
        (HASH_D, "downloaded"),
    ]


def test_a_torrent_kept_for_the_ratio_is_named_so(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """RWK's own word, never ``crossSeed``, even for one an acquisition grabbed first."""
    followed = stores.follow("Glass Harbour", ref=MediaRef(tmdb_id=900001))
    stores.grabbed(HASH_A, followed, ref=MediaRef(tmdb_id=900001))
    client = FakeClient([entry(HASH_A, tags=["rwk-prod"]), entry(HASH_B, tags=[SEED_PURE, "rwk-prod"])])

    rows = _read(config, stores, tunnels, client).downloads

    assert [(row.info_hash, row.provenance) for row in rows] == [(HASH_A, "ratio"), (HASH_B, "ratio")]


def test_a_sandboxs_grab_kept_for_seeding_says_so_on_its_own_tag(
    test_config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Row 866, as the preprod saw it: a scoped instance's ``seed mark`` writes ``seed-only``, read ``seedOnly``."""
    config = config_with(test_config, SCOPED_TORRENT_CONFIG)
    followed = stores.follow("Glass Harbour", ref=MediaRef(tmdb_id=900001))
    stores.grabbed(HASH_A, followed, ref=MediaRef(tmdb_id=900001))
    client = FakeClient([entry(HASH_A, category=SCOPE.category, tags=[*SCOPE.instance_tags, SEED_ONLY])])

    rows = _read(config, stores, tunnels, client).downloads

    assert [(row.info_hash, row.provenance) for row in rows] == [(HASH_A, "seedOnly")]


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


def test_the_deadline_is_the_stored_reading_and_does_not_slide_with_the_clock(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Preprod reading 2026-12-26: a client counter that stands still must not push the date later at each read.

    The sweep read 5 000 s of seeding ten minutes ago. The client still answers 5 000 (an idle torrent's cached
    figure): the deadline is the sweep's instant plus what was then owed, and a read five minutes later says
    the same date.
    """
    row = stores.obligation(HASH_A)
    stores.seeding.seed.record_observed(row, 0.2, 5_000, NOW - 600)
    stores.seeding.seed.set_seeding_since(row, NOW - 600 - 5_000)
    client = FakeClient([entry(HASH_A, seeding_time_s=5_000)])
    stored = NOW - 600 + FLOOR_S - 5_000

    def read_at(clock: int) -> int | None:
        read = DownloadsRead(
            config,
            stores.open,
            tunnels,
            Session(client),
            pairs=PairsRead(tunnels, lambda: ()),
            switches=lambda: config,
            clock=lambda: float(clock),
        )
        return read.read().downloads[0].deadline

    assert [read_at(NOW), read_at(NOW + 300)] == [stored, stored]


def test_a_stored_date_already_past_is_never_served_for_seeding_still_owed(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A torrent paused since the last sweep: the stored date passes, the seed time is still owed.

    The sweep read all but one hour of the floor two days ago and none ran since; the client's counter has
    not moved. The stored reading dates the deadline two days back, for an obligation still unmet: the date
    served is ``now`` plus the hour the live counter leaves owed, never a past one.
    """
    swept = NOW - 2 * 86_400
    row = stores.obligation(HASH_A)
    stores.seeding.seed.record_observed(row, 0.2, FLOOR_S - 3_600, swept)
    stores.seeding.seed.set_seeding_since(row, swept - (FLOOR_S - 3_600))
    client = FakeClient([entry(HASH_A, seeding_time_s=FLOOR_S - 3_600)])

    [read] = _read(config, stores, tunnels, client).downloads

    assert (read.deadline_state, read.deadline) == ("dated", NOW + 3_600)


def _deadline_at(
    config: Config, stores: Stores, tunnels: TunnelRepository, client: FakeClient, clock: int
) -> int | None:
    """Read the one entry's deadline at an instant."""
    read = DownloadsRead(
        config,
        stores.open,
        tunnels,
        Session(client),
        pairs=PairsRead(tunnels, lambda: ()),
        switches=lambda: config,
        clock=lambda: float(clock),
    )
    return read.read().downloads[0].deadline


def test_before_the_first_sweep_the_deadline_stands_while_the_clients_counter_does(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Replay of 2027-01-01: complete, idle, the counter at 3 s; the date moved by a minute at each read."""
    stores.seeding.seed.set_seeding_since(stores.obligation(HASH_B), NOW)
    row = stores.obligation(HASH_A)
    added = next(one.added_at for one in stores.seeding.seed.list_unreleased() if one.id == row)
    ended = added + 60
    client = FakeClient([entry(HASH_A, state="stalledUP", seeding_time_s=3, completion_on=ended)])

    said = [_deadline_at(config, stores, tunnels, client, ended + later) for later in (60, 360, 1_200)]

    assert said == [ended + FLOOR_S] * 3


@pytest.mark.parametrize(("state", "ended"), [("pausedUP", 60), ("stalledUP", -60)])
def test_a_paused_torrent_or_one_the_client_already_held_is_never_dated_too_early(
    config: Config, stores: Stores, tunnels: TunnelRepository, state: str, ended: int
) -> None:
    """Neither seeded since its download ended, as far as anyone knows: the live figure dates it."""
    row = stores.obligation(HASH_A)
    added = next(one.added_at for one in stores.seeding.seed.list_unreleased() if one.id == row)
    client = FakeClient([entry(HASH_A, state=state, seeding_time_s=3, completion_on=added + ended)])

    assert _deadline_at(config, stores, tunnels, client, added + 600) == added + 600 + FLOOR_S - 3


def test_a_stored_date_past_leaves_the_last_sweeps_reading_to_date_it(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The stored date passes between two sweeps, a day still owed: the date said stands until the next one."""
    row = stores.obligation(HASH_A)
    stores.seeding.seed.record_observed(row, 0.2, FLOOR_S - 86_400, NOW - 600)
    stores.seeding.seed.set_seeding_since(row, NOW - 60 - FLOOR_S)
    client = FakeClient([entry(HASH_A, seeding_time_s=FLOOR_S - 86_400)])

    said = [_deadline_at(config, stores, tunnels, client, NOW + later) for later in (0, 900)]

    assert said == [NOW - 600 + 86_400] * 2


def test_a_row_only_read_while_downloading_keeps_the_live_estimate(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A sweep that read no seeding yet dates nothing.

    The seeding starts when the download ends, so the date is ``now`` plus the whole floor, as for a row no
    sweep read.
    """
    row = stores.obligation(HASH_A)
    stores.seeding.seed.record_observed(row, 0.0, 0, NOW - 600)
    client = FakeClient([entry(HASH_A, seeding_time_s=0)])

    [read] = _read(config, stores, tunnels, client).downloads

    assert read.deadline == NOW + FLOOR_S


def test_a_broken_obligation_owes_no_deadline_and_the_longest_unmet_one_wins(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A breached obligation has no deadline left; of two unmet ones, the one owing the most dates it."""
    broken = stores.obligation(HASH_A)
    stores.seeding.seed.mark_breached(broken, NOW)
    stores.obligation(HASH_B, min_seed_time_s=2 * FLOOR_S)
    stores.obligation(HASH_B, "v3x", min_seed_time_s=FLOOR_S)
    client = FakeClient([entry(HASH_A, seeding_time_s=1_000), entry(HASH_B, seeding_time_s=1_000)])

    rows = _read(config, stores, tunnels, client).downloads

    assert [row.deadline for row in rows] == [None, NOW + 2 * FLOOR_S - 1_000]


#: Invented trackers (no real name in the public repository): one whose seeding rules are written,
#: one whose rules are not.
RULED, UNRULED = "rivertrack", "quietshelf"


def _ruled_config(config: Config) -> Config:
    """The configuration with the two invented trackers alone.

    Args:
        config: The tests' configuration.

    Returns:
        The configuration: :data:`RULED` with an economy block, :data:`UNRULED` with none.
    """
    trackers = TrackerConfig(
        providers={
            RULED: TrackerProviderConfig(
                enabled=True,
                economy=TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=FLOOR_S),
            ),
            UNRULED: TrackerProviderConfig(enabled=True),
        }
    )
    return config.model_copy(update={"tracker": trackers})


def test_an_entry_with_no_obligation_row_owes_its_trackers_rules_undated(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """No row yet: a tracker with rules is owed undated, one without says so, no tracker is unknown."""
    client = FakeClient(
        [
            entry(HASH_A, tags=[RULED], seeding_time_s=1_000),
            entry(HASH_B, tags=[UNRULED], seeding_time_s=1_000),
            entry(HASH_C, seeding_time_s=1_000),
        ]
    )

    rows = _read(_ruled_config(config), stores, tunnels, client).downloads

    assert [(row.deadline, row.deadline_state, row.rules_tracker) for row in rows] == [
        (None, "owedUndated", None),
        (None, "rulesUnwritten", UNRULED),
        (None, "rulesUnknown", None),
    ]


def test_an_entry_whose_rows_are_all_released_owes_nothing(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Released rows only are not « no row at all »: the obligation is over, not undated."""
    over = stores.obligation(HASH_A, RULED, seed_rule="time_or_ratio")
    stores.seeding.seed.release(over, NOW, "removedHere")
    client = FakeClient([entry(HASH_A, tags=[RULED], seeding_time_s=1_000)])

    [row] = _read(_ruled_config(config), stores, tunnels, client).downloads

    assert (row.deadline, row.deadline_state, row.rules_tracker) == (None, "released", None)


def test_an_open_row_dates_its_deadline_or_says_the_seed_time_unknown(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """An open row with its rules written is dated by the seed time owed; with no seed time, said unknown."""
    stores.obligation(HASH_A, RULED, seed_rule="time_or_ratio")
    stores.obligation(HASH_B, RULED, seed_rule="time_only")
    client = FakeClient([entry(HASH_A, tags=[RULED], seeding_time_s=1_000), entry(HASH_B, tags=[RULED])])

    rows = _read(_ruled_config(config), stores, tunnels, client).downloads

    assert [(row.deadline, row.deadline_state) for row in rows] == [
        (NOW + FLOOR_S - 1_000, "dated"),
        (None, "seedTimeUnknown"),
    ]


def test_an_open_row_whose_rules_are_unwritten_is_never_dated(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """An open row whose rules are not written names the row's tracker, beside a dated row too."""
    stores.obligation(HASH_A, UNRULED, seed_rule="unknown")
    stores.obligation(HASH_B, RULED, seed_rule="time_or_ratio")
    stores.obligation(HASH_B, UNRULED, seed_rule="unknown")
    client = FakeClient(
        [entry(HASH_A, tags=[UNRULED], seeding_time_s=1_000), entry(HASH_B, tags=[RULED], seeding_time_s=1_000)]
    )

    rows = _read(_ruled_config(config), stores, tunnels, client).downloads

    assert [(row.deadline_state, row.rules_tracker) for row in rows] == [
        ("rulesUnwritten", UNRULED),
        ("rulesUnwritten", UNRULED),
    ]


def test_the_missing_rules_are_named_on_the_rows_tracker_not_the_entrys(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The row's tracker is served though the entry runs on none or another; unconfigured, it is unknown."""
    stores.obligation(HASH_A, UNRULED, seed_rule="unknown")
    stores.obligation(HASH_B, UNRULED, seed_rule="unknown")
    stores.obligation(HASH_C, "gonetrack", seed_rule="unknown")
    client = FakeClient(
        [
            entry(HASH_A, seeding_time_s=1_000),
            entry(HASH_B, tags=[RULED], seeding_time_s=1_000),
            entry(HASH_C, tags=[RULED], seeding_time_s=1_000),
        ]
    )

    rows = _read(_ruled_config(config), stores, tunnels, client).downloads

    assert [(row.tracker, row.deadline_state, row.rules_tracker) for row in rows] == [
        (None, "rulesUnwritten", UNRULED),
        (RULED, "rulesUnwritten", UNRULED),
        (RULED, "rulesUnknown", None),
    ]


def test_a_stamped_row_whose_rules_are_unwritten_is_never_served_met(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A stamp proves nothing once the rules are not written: unknown is served, never « met »."""
    cross_seed = stores.obligation(HASH_A, UNRULED, seed_rule="unknown")
    stores.seeding.seed.mark_satisfied(cross_seed, NOW, "seedTime")
    gone = stores.obligation(HASH_B, "gonetrack", seed_rule="time_or_ratio")
    stores.seeding.seed.mark_satisfied(gone, NOW, "seedTime")
    client = FakeClient(
        [entry(HASH_A, tags=[UNRULED], seeding_time_s=1_000), entry(HASH_B, tags=[RULED], seeding_time_s=1_000)]
    )

    rows = _read(_ruled_config(config), stores, tunnels, client).downloads

    assert [(row.deadline, row.deadline_state, row.rules_tracker) for row in rows] == [
        (None, "rulesUnwritten", UNRULED),
        (None, "rulesUnknown", None),
    ]


def test_a_met_obligation_is_met_and_a_broken_one_breached(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """No open row: met when one was satisfied, breached when every one was broken."""
    met = stores.obligation(HASH_A, RULED, seed_rule="time_or_ratio")
    stores.seeding.seed.mark_satisfied(met, NOW, "seedTime")
    broken = stores.obligation(HASH_B, RULED, seed_rule="time_or_ratio")
    stores.seeding.seed.mark_breached(broken, NOW)
    client = FakeClient(
        [entry(HASH_A, tags=[RULED], seeding_time_s=1_000), entry(HASH_B, tags=[RULED], seeding_time_s=1_000)]
    )

    rows = _read(_ruled_config(config), stores, tunnels, client).downloads

    assert [(row.deadline, row.deadline_state) for row in rows] == [(None, "met"), (None, "breached")]


def test_an_unreachable_client_is_said_and_the_quota_still_served(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """``clientAvailable`` is false on a ``TorrentClientError``; no client configured is the same."""
    read = _read(config, stores, tunnels, UnreachableClient([]))
    none = _read(config, stores, tunnels, None)

    assert (read.client_available, read.downloads) == (False, ())
    assert (none.client_available, none.downloads) == (False, ())
    assert read.cross_seed_quota.per_day == config.cross_seed.max_searches_per_day


def test_a_client_switched_off_is_told_apart_from_one_that_does_not_answer(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """``clientOff`` is true for a disabled or absent active client, false for an outage or an answering client."""
    switched_off = TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(enabled=False)})
    absent = TorrentConfig(active="", clients={})

    off = _read(config_with(config, switched_off), stores, tunnels, None)
    none = _read(config_with(config, absent), stores, tunnels, None)
    outage = _read(config, stores, tunnels, UnreachableClient([]))
    answering = _read(config, stores, tunnels, FakeClient([entry(HASH_A)]))

    assert [read.client_off for read in (off, none, outage, answering)] == [True, True, False, False]
    assert [read.client_available for read in (off, none, outage, answering)] == [False, False, False, True]


def test_the_quota_is_the_days_count_against_the_configured_bound(
    test_config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """O-15 A: the quota is served from config and ``cross_seed_quota``."""
    config = config_with(
        test_config, cross_seed=CrossSeedConfig(max_searches_per_day=5, min_delay_between_searches_s=7)
    )
    for _ in range(2):
        stores.seeding.cross_seed.claim_search(5, 0, time.time())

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
    """A wanted row whose follow holds no title has none of its own: the torrent's name stands, its ids are kept."""
    wanted_id = stores.seeding.wanted.add(
        WantedItem(
            media_ref=MediaRef(tmdb_id=603),
            kind="movie",
            status="pending",
            enqueued_at=NOW,
            followed_id=stores.follow("", ref=MediaRef(tmdb_id=603), kind="movie"),
        )
    )
    stores.seeding.wanted.mark_grabbed(wanted_id, HASH_A)

    row = _read(config, stores, tunnels, FakeClient([entry(HASH_A, name="The.Matrix.1999")])).downloads[0]

    assert (row.title, row.kind, row.ids) == ("The.Matrix.1999", "movie", MediaRef(tmdb_id=603))


def test_a_row_settled_by_migration_038_keeps_the_torrents_name(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path
) -> None:
    """A row whose follow was removed before 038 sits under the follow 038 made: the torrent's name stands.

    The store is built the way the preprod's and dev's were (the old chain, at 037), holds the orphan row
    the removal left, and is migrated by the shipped scripts: the follow under test is 038's own output.
    """
    stores.close()
    db = tmp_path / "acquire.db"
    db.unlink(missing_ok=True)
    old = sqlite3.connect(db, isolation_level=None)
    apply_migrations(old, chain_upto(ACQUIRE_CHAIN, 37, tmp_path / "chain"))
    ref = MediaRef(tmdb_id=603)
    old.execute(
        "INSERT INTO wanted (followed_id, media_ref_json, kind, status, enqueued_at, grabbed_hash)"
        " VALUES (NULL, ?, 'movie', 'done', ?, ?)",
        (json.dumps({"tvdb_id": None, "tmdb_id": 603, "imdb_id": None}), NOW, HASH_A),
    )
    old.close()
    stores.open().close()  # the store opens, and 038 settles the row

    row = _read(config, stores, tunnels, FakeClient([entry(HASH_A, name="The.Matrix.1999")])).downloads[0]

    assert (row.title, row.kind, row.ids) == ("The.Matrix.1999", "movie", ref)


def test_a_cross_seeds_own_entry_carries_its_origins_medium(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The copy shares the origin's files: the pair says whose, and the row names that medium."""
    followed = stores.follow("President Curtis", ref=MediaRef(tvdb_id=466198), poster="p.webp")
    stores.grabbed(HASH_A, followed, ref=MediaRef(tvdb_id=466198))
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash=HASH_B)
    client = FakeClient([entry(HASH_A, tags=["c411"]), entry(HASH_B, tags=[SEED_PURE])])

    origin, copy = _read(config, stores, tunnels, client).downloads

    assert (copy.title, copy.kind, copy.season, copy.episode) == ("President Curtis", "episode", 1, 10)
    assert (copy.ids, copy.poster) == (MediaRef(tvdb_id=466198), "p.webp")
    assert (copy.info_hash, copy.name, copy.provenance, copy.cross_seed) == (HASH_B, "release-bbbb", "crossSeed", None)
    assert origin.title == "President Curtis"


def test_an_entry_still_being_attempted_carries_its_origins_medium(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """An injection in progress is already the origin's copy."""
    stores.grabbed(HASH_A, stores.follow("President Curtis"))
    assert stores.seeding.cross_seed_pairs.begin_attempt(HASH_A, "v3x", HASH_B, NOW)
    client = FakeClient([entry(HASH_A, tags=["c411"]), entry(HASH_B, tags=[SEED_PURE])])

    _, copy = _read(config, stores, tunnels, client).downloads

    assert copy.title == "President Curtis"


def test_a_copy_whose_origin_left_the_client_keeps_its_own_name(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Nothing of the origin is read from the client: the entry is named by what it holds."""
    stores.grabbed(HASH_A, stores.follow("President Curtis"))
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash=HASH_B)

    (copy,) = _read(config, stores, tunnels, FakeClient([entry(HASH_B, tags=[SEED_PURE])])).downloads

    assert (copy.title, copy.ids) == ("release-bbbb", None)


@pytest.mark.parametrize(
    ("state", "provenance"),
    [
        ("sent", "published"),
        ("listed", "published"),
        ("draft", "draft"),
        ("draft_missing", "draft"),
        # Not known taken: the entry is the cross-seed it is.
        ("unanswered", "crossSeed"),
        ("refused", "crossSeed"),
    ],
)
def test_an_entry_says_what_became_of_its_publication(
    config: Config, stores: Stores, tunnels: TunnelRepository, state: str, provenance: str
) -> None:
    """A draft never reads « published »; only what the tracker took does."""
    stores.seeding.cross_seed_pairs.begin_attempt(HASH_A, "v3x", HASH_B, NOW)
    stores.publication(state)  # type: ignore[arg-type]
    client = FakeClient([entry(HASH_A, tags=["c411"]), entry(HASH_B.upper())])

    origin, copy = _read(config, stores, tunnels, client).downloads

    assert (origin.provenance, copy.provenance) == ("downloaded", provenance)


def test_the_trackers_own_torrent_reads_published(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """A site that rewrites the torrent: its hash is the publication's too."""
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash=HASH_C)
    stores.publication("sent", site_hash=HASH_C)
    client = FakeClient([entry(HASH_A, tags=["c411"]), entry(HASH_C)])

    _, copy = _read(config, stores, tunnels, client).downloads

    assert copy.provenance == "published"


def test_a_published_torrent_cut_then_found_again_is_still_published(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Read from the publication, not from the pair, whose row the search replaced."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW - 80, via="upload", entry_hash=HASH_B)
    stores.publication("listed")
    pairs.stop(HASH_A, "v3x", "removed", NOW - 50)
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, via="search", entry_hash=HASH_B)
    client = FakeClient([entry(HASH_A, tags=["c411"]), entry(HASH_B)])

    _, copy = _read(config, stores, tunnels, client).downloads

    assert copy.provenance == "published"


@pytest.mark.parametrize("other", ["refused", "draft"])
def test_one_taken_publication_marks_a_hash_two_origins_built(
    config: Config, stores: Stores, tunnels: TunnelRepository, other: str
) -> None:
    """Two origins holding the same files build one torrent: taken once, it is published.

    The other origin sorts after the taken one, so its row is the later of the two read.
    """
    stores.publication("listed")
    stores.publication(other, source=HASH_D)  # type: ignore[arg-type]
    client = FakeClient([entry(HASH_B, tags=[SEED_PURE])])

    (row,) = _read(config, stores, tunnels, client).downloads

    assert row.provenance == "published"


def test_a_row_met_under_a_looser_written_rule_is_owed_again_on_its_card(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Row 960: stamped met by ratio under a written 0.0, its tracker's 1.0 today binds — the card is not « met ».

    The sweep last read 0.36: under today's floor plus the margin the row is owed, so the card keeps a deadline,
    taken from the binding seed time.
    """
    looser = stores.obligation(HASH_A, RULED, seed_rule="time_or_ratio", min_ratio=0.0)
    stores.seeding.seed.record_observed(looser, 0.36, 1_000, NOW - 30)
    stores.seeding.seed.mark_satisfied(looser, NOW - 30, "ratio")
    stores.seeding.seed.set_seeding_since(looser, NOW - 30 - 1_000)
    client = FakeClient([entry(HASH_A, tags=[RULED], seeding_time_s=1_000, ratio=0.36)])

    [row] = _read(_ruled_config(config), stores, tunnels, client).downloads

    assert (row.deadline_state, row.deadline) == ("dated", NOW - 30 + FLOOR_S - 1_000)


# --- Row 954: the replacement of a dead download held back by the reswitch says so --------------------------------


def _held_back_read(
    config: Config, stores: Stores, tunnels: TunnelRepository, *, progress: float = 0.3, record: bool = True
) -> Downloads:
    """Read one grabbed download that the last reswitch pass held the replacement of back, unless told not to."""
    followed = stores.follow("Invented Harbour")
    stores.grabbed(HASH_A, followed)
    if record:
        stores.seeding.stall_watch.settle_withheld("all_stalled", {HASH_A: 0.3}, {HASH_A}, NOW - 600)
    client = FakeClient([entry(HASH_A, progress=progress, state="stalledDL")])
    return _read(config, stores, tunnels, client)


def test_a_download_the_last_pass_held_back_serves_its_cause_and_since(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The cause, the start of the run and the last reading are served on the download itself."""
    stores.seeding.stall_watch.settle_withheld("client_idle", {HASH_A: 0.3}, {HASH_A}, NOW - 7_200)
    row = _held_back_read(config, stores, tunnels).downloads[0]

    held = row.replacement_withheld
    assert held is not None
    assert (held.reason, held.since, held.read_at) == ("all_stalled", NOW - 7_200, NOW - 600)


def test_a_download_no_pass_held_back_serves_nothing(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """Unknown is not « held back »: a download no pass recorded carries no field."""
    row = _held_back_read(config, stores, tunnels, record=False).downloads[0]

    assert row.replacement_withheld is None


def test_a_finished_download_is_never_served_as_held_back(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A record left behind for a download that has finished is not served (the auditor's condition b)."""
    row = _held_back_read(config, stores, tunnels, progress=1.0).downloads[0]

    assert row.replacement_withheld is None


def test_a_download_moving_again_is_never_served_as_held_back(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """A download beyond the progress it was held back at moves again: its record waits for a pass, unserved."""
    row = _held_back_read(config, stores, tunnels, progress=0.6).downloads[0]

    assert row.replacement_withheld is None


def test_a_download_whose_grab_is_gone_is_never_served_as_held_back(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The record outlives a requeue that dropped the grab: the client still holds the torrent, no row grabbed it."""
    followed = stores.follow("Invented Harbour")
    wanted_id = stores.grabbed(HASH_A, followed)
    stores.seeding.stall_watch.settle_withheld("all_stalled", {HASH_A: 0.3}, {HASH_A}, NOW - 600)
    assert stores.seeding.wanted.requeue_for_reswitch(wanted_id, HASH_A, NOW)

    row = _read(config, stores, tunnels, FakeClient([entry(HASH_A, progress=0.3, state="stalledDL")])).downloads[0]

    assert row.replacement_withheld is None


def test_what_a_torrent_cost_is_its_grabs_record(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """The recorded cost is served; our own older grab reads unknown, and an entry added by hand says nothing."""
    followed = stores.follow("President Curtis", ref=MediaRef(tvdb_id=466198))
    stores.grabbed(HASH_A.upper(), followed, ref=MediaRef(tvdb_id=466198))
    stores.seeding.grab_costs.record(GrabCost(HASH_A, NOW, "c411", RatioCost(4_000, 0.5)))
    older = stores.follow("American Dad!")
    stores.grabbed(HASH_B, older)

    rows = _read(config, stores, tunnels, FakeClient([entry(HASH_A), entry(HASH_B), entry(HASH_C)])).downloads

    assert [row.ratio_cost for row in rows] == [RatioCost(4_000, 0.5), RatioCost(1_000, None), None]


def test_a_known_freeleech_grab_older_than_the_record_cost_nothing(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """The freeleech its own search read is enough to say nil; « not free » is not, it may be half counted."""
    ref = MediaRef(tvdb_id=466198)
    wanted_id = stores.grabbed(HASH_A, stores.follow("President Curtis", ref=ref), ref=ref)
    for stated, factor in ((True, 0.0), (False, None)):
        stores.seeding.candidates.replace(wanted_id, [_candidate(HASH_A, 1, stated)])

        [row] = _read(config, stores, tunnels, FakeClient([entry(HASH_A)])).downloads

        assert row.ratio_cost == RatioCost(1_000, factor)


@pytest.mark.parametrize("dated", [True, False])
def test_a_torrent_of_another_film_is_named_by_what_it_holds(
    config: Config, stores: Stores, tunnels: TunnelRepository, dated: bool
) -> None:
    """« Avatar » of 2009, taken for « Avatar 5 »: neither its title, nor its ids, nor its poster are « Avatar 5 »'s.

    A follow removed before its film's date was read holds none, as on the preprod.
    """
    ref = MediaRef(tmdb_id=393209)
    followed = stores.follow(
        "Avatar 5",
        ref=ref,
        kind="movie",
        poster="https://image.tmdb.org/t/p/w342/five.jpg",
        original_title="Avatar 5",
    )
    if dated:
        stores.seeding.follow.set_release(followed, release_date="2031-12-17", unreleased=True, read_at=NOW)
    stores.grabbed(HASH_A, followed, kind="movie", season=None, episode=None, ref=ref)
    stores.seeding.provenance.upsert_grab(
        HASH_A,
        followed_id=followed,
        media_ref=ref,
        kind="movie",
        grabbed_at=NOW,
        release_name="Avatar.2009.Extended.MULTi.1080p.BluRay.x264-GRP",
    )

    (row,) = _read(config, stores, tunnels, FakeClient([entry(HASH_A)])).downloads
    (wanted,) = wanted_by_hash(stores.seeding, [HASH_A]).values()

    assert (row.title, row.kind, row.ids, row.poster) == ("Avatar (2009)", "movie", None, None)
    # AND ITS ROW SAYS WHICH FILM IT WAS TAKEN FOR, as the request's own card does.
    assert row.asked_for == "Avatar 5"
    assert composed_title(stores.seeding, wanted, None) == "Avatar (2009)"


def test_a_release_name_is_parsed_once_however_often_the_list_is_read(
    config: Config, stores: Stores, tunnels: TunnelRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parsed at every reading, the names of several hundred torrents held one core most of each reading."""
    parsed: list[str] = []

    def count(real: Callable[[str], dict[str, object]]) -> Callable[[str], dict[str, object]]:
        def counted(name: str) -> dict[str, object]:
            parsed.append(name)
            return real(name)

        return counted

    monkeypatch.setattr(guessit, "guessit", count(guessit.guessit))
    monkeypatch.setattr(cross_seed_support, "guess", count(cross_seed_support.guess))
    name = "Invented.Lighthouse.S02E03.1080p.WEB-NOGRP"
    client = FakeClient([entry(HASH_A, name=name, tags=["c411"])])

    first = _read(config, stores, tunnels, client)
    once = len(parsed)
    second = _read(config, stores, tunnels, client)

    assert once and len(parsed) == once
    assert second == first


def test_one_reading_asks_each_follow_record_and_library_once(
    config: Config, stores: Stores, tunnels: TunnelRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each torrent of one show asked its follow again, and each one without a poster read every poster again."""
    index = FixtureIndex(tmp_path / "library.db")
    show = index.item("Invented Lighthouse", kind="show", tvdb="81189")
    index.movie_file(show, "medias/series/Invented Lighthouse")
    followed = stores.follow("Invented Lighthouse", ref=MediaRef(tvdb_id=81189))
    hashes = (HASH_A, HASH_B, HASH_C)
    for number, info_hash in enumerate(hashes, start=1):
        stores.grabbed(info_hash, followed, episode=number)
    asked: Counter[str] = Counter()

    def counting(owner: type | object, name: str) -> None:
        real = getattr(owner, name)

        def counted(*args: object) -> object:
            asked[name] += 1
            return real(*args)

        monkeypatch.setattr(owner, name, counted)

    for owner, name in (
        (_FollowSubStore, "get"),
        (_FollowSubStore, "card"),
        (_ProvenanceSubStore, "by_hash"),
        (_WantedSubStore, "list_by_grabbed_hashes"),
        (held_poster_module, "read_follow_posters"),
        (held_poster_module, "open_reader"),
    ):
        counting(owner, name)
    library = LibraryIndex(index.path)

    read = DownloadsRead(
        config,
        stores.open,
        tunnels,
        Session(FakeClient([entry(info_hash, tags=["c411"]) for info_hash in hashes])),
        pairs=PairsRead(tunnels, lambda: ()),
        switches=lambda: config,
        clock=lambda: float(NOW),
        held_posters=lambda: held_posters(library, stores.open().db_path),
    ).read()
    index.conn.close()

    assert [row.held_poster is not None for row in read.downloads] == [True, True, True]
    assert asked == {
        "get": 1,
        "card": 1,
        "by_hash": 3,
        "list_by_grabbed_hashes": 1,
        "read_follow_posters": 1,
        "open_reader": 1,
    }


def test_readers_asking_together_share_a_listing_and_the_right_is_asked_of_each(
    config: Config, stores: Stores, tunnels: TunnelRepository
) -> None:
    """Eight pages at once held one core eight listings long; an account without the right reads none of it."""
    listing, release = threading.Event(), threading.Event()
    real = DownloadsRead(
        config,
        stores.open,
        tunnels,
        Session(FakeClient([entry(HASH_A)])),
        pairs=PairsRead(tunnels, lambda: ()),
        switches=lambda: config,
    )
    readings: list[int] = []

    class Held:
        def read(self) -> Downloads:
            readings.append(1)
            listing.set()
            assert release.wait(5)
            return real.read()

    service = DownloadService(
        Held(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        config=config,
        session=Session(FakeClient([])),  # type: ignore[arg-type]
        open_store=stores.open,
        event_bus=EventBus(),
        journal=AppDestructionJournal(Path("unused.db")),
    )

    def account(right: Right) -> Actor:
        return Actor(
            account_id=AccountId("account-someone"),
            name="Someone",
            role_id=RoleId("role-member"),
            role_kind=RoleKind.ORDINARY,
            role_rights=frozenset({right}),
            ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
        )

    got: list[Downloads] = []
    threads = [
        threading.Thread(target=lambda: got.append(service.read(account(Right.TRACKERS_VIEW)))) for _ in range(8)
    ]
    threads[0].start()
    assert listing.wait(5)
    for thread in threads[1:]:
        thread.start()
    with pytest.raises(AppForbidden):
        service.read(account(Right.LIBRARY_READ))
    time.sleep(0.2)
    release.set()
    for thread in threads:
        thread.join(5)

    assert len(readings) == 2
    assert len(got) == 8
    assert {tuple(row.info_hash for row in one.downloads) for one in got} == {(HASH_A,)}


def test_a_cross_seed_entry_owes_nothing(config: Config, stores: Stores, tunnels: TunnelRepository) -> None:
    """No deadline, its own state, whatever its row's tracker writes (ruling 2027-01-01)."""
    stores.obligation(HASH_A, cross_seed_of=HASH_D)
    stores.obligation(HASH_B, "unheard-of", cross_seed_of=HASH_D)
    client = FakeClient([entry(HASH_A, seeding_time_s=10), entry(HASH_B, seeding_time_s=10)])

    rows = _read(config, stores, tunnels, client).downloads

    assert [(row.deadline, row.deadline_state, row.rules_tracker) for row in rows] == [(None, "nothingOwed", None)] * 2

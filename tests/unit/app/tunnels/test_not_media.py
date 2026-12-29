"""Nothing the application was not asked to take, and cannot tell is a film or a show, is ever touched.

A staging directory holds more than films and shows: games, disc images, books, albums, installers, and folders a
person keeps there. Each automatic writer that walks the staging is run over such a tree, and the tree must come out
as it went in: same names, same sizes, same dates.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.arrivals import ArrivalWatch, StagingTree
from personalscraper.app.tunnels.blocks import DETAIL_STEP_REASON, RungOwned, RungRefused, step_reason_json
from personalscraper.app.tunnels.facts import ProvenanceGrabDates
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import CardReads, CardRequester, RequesterVia, staging_media_id
from personalscraper.app.tunnels.service import JourneyNotFiled, TunnelService
from personalscraper.app.tunnels.staged_contents import Confirmed, videos_in
from personalscraper.app.tunnels.staging import StagedMedia
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.dispatch.run import _sweep_dispatch_orphans
from personalscraper.process.run import clean_item, run_clean, run_cleanup
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.sorter.file_type import detect_dir_type
from personalscraper.trailers.cli import _discover_fs_orphan_trailers
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

#: What a staging holds that is neither a film nor a show, path below the staging root.
_HOARD = (
    "003-EBOOKS/A Quiet Harbour.epub",
    "003-EBOOKS/Collected Letters (1998)/letters.epub",
    "003-EBOOKS/Collected Letters (1998)/cover.jpg",
    "004-AUDIO/The Band - First Album (2004) [FLAC]/01 - Opening.flac",
    "004-AUDIO/The Band - First Album (2004) [FLAC]/cover.jpg",
    "005-APPS/Photo Editor 12.4.2/setup.exe",
    "005-APPS/Photo Editor 12.4.2/Photo Editor.app/Contents/Info.plist",
    "098-AUTRES/Harbour Quest [NPEB01234]/Harbour.Quest.PS3-GRP.pkg",
    "098-AUTRES/Harbour Quest [NPEB01234]/clip.mp4",
    "098-AUTRES/Rally Masters [BLUS30999]/PS3_DISC.SFB",
    "098-AUTRES/Rally Masters [BLUS30999]/PS3_GAME/USRDIR/EBOOT.BIN",
    "098-AUTRES/Rally Masters [BLUS30999]/PS3_GAME/ICON1.PAM",
    "098-AUTRES/Space.Miners.2011.1080p.PS3-GRP/disc.iso",
    "098-AUTRES/Puzzle Night-trailer/Puzzle Night-trailer.mp4",
    "098-AUTRES/Saves 2019.old.tmp/slot1.bin",
    "098-AUTRES/_tmp_dispatch_notes/notes.txt",
    "098-AUTRES/Cart Racing.xci",
    "098-AUTRES/Install Disc.iso",
    "097-TEMP/Desert Run [BLES00999]/PS3_GAME/USRDIR/EBOOT.BIN",
    "099-SCRIPTS/tidy.sh",
)

#: The directories a game leaves empty: they are part of it.
_EMPTY_INSIDE = "098-AUTRES/Rally Masters [BLUS30999]/PS3_UPDATE"


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A configuration whose staging, under the test's directory, holds what no film nor show is.

    Args:
        tmp_path: The test's directory.

    Returns:
        The configuration.
    """
    staging = tmp_path / "staging"
    for one in _HOARD:
        file = staging / one
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"\x01" * 200_000)
    (staging / _EMPTY_INSIDE).mkdir()
    for category in ("001-MOVIES", "002-TVSHOWS", "006-ANDROID"):
        (staging / category).mkdir()
    (tmp_path / "disk_a").mkdir()
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(staging),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


def _tree(config: Config) -> dict[str, tuple[int, int]]:
    """Every file and folder of the staging, with what a write would change of it.

    Args:
        config: The configuration.

    Returns:
        By path below the staging, its size and its last modification.
    """
    root = config.paths.staging_dir
    return {str(one.relative_to(root)): (one.stat().st_size, one.stat().st_mtime_ns) for one in sorted(root.rglob("*"))}


def _staged(config: Config, category: str, name: str) -> Path:
    """Stage one folder holding a video.

    Args:
        config: The configuration.
        category: Its category folder.
        name: Its name.

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / f"{name}.mkv").write_bytes(b"\x00" * 1024)
    return folder


def _kernels(config: Config) -> EngineKernels:
    """The engine's kernels over the configuration.

    Args:
        config: The configuration.

    Returns:
        Them.
    """
    return EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        destruction=RecordingJournal(),
    )


def _on(path: Path, *, wanted_id: int | None = None) -> Tunnel:
    """A journey standing on a staged path.

    Args:
        path: The path.
        wanted_id: The request it answers, if any.

    Returns:
        The tunnel.
    """
    return Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, staging_path=str(path), wanted_id=wanted_id)


# ---------------------------------------------------------------------------
# the arrivals and their cards
# ---------------------------------------------------------------------------


def test_the_arrivals_take_the_films_and_the_shows_alone(config: Config, store: AppStore) -> None:
    """The defect: games kept in « other » were each given a journey one minute after the first start."""
    film = _staged(config, "001-MOVIES", "Heat (1995)")
    show = _staged(config, "002-TVSHOWS", "Silo")
    before = _tree(config)
    watch = ArrivalWatch.for_environment(
        config, store=store, service=TunnelService(store=store, event_bus=EventBus()), actor=lambda: _ADMIN
    )

    for at in range(2000, 9000, 1000):
        watch.tick(None, at)

    assert {one.staging_path for one in store.tunnels.listed()} == {str(film), str(show)}
    assert _tree(config) == before


def test_what_no_journey_carries_has_no_card(config: Config, store: AppStore) -> None:
    """A card « on its way » for a folder nothing will ever take is a promise nobody keeps."""
    film = _staged(config, "001-MOVIES", "Heat (1995)")
    root = PurePosixPath(config.paths.staging_dir)
    reads = CardReads(
        store.tunnels,
        MagicMock(),
        MagicMock(),
        StagingTree(config),
        owner=CardRequester(AccountId("account-owner"), "Owner", RequesterVia.QBITTORRENT),
        staging_root=root,
    )

    buckets = reads.staging(_ADMIN)

    cards = [*buckets.stuck, *buckets.moving, *buckets.settled]
    assert [card.media_id for card in cards] == [staging_media_id(str(film), root)]


# ---------------------------------------------------------------------------
# a release sorted into « other »
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "098-AUTRES/Rally Masters [BLUS30999]",
        "098-AUTRES/Harbour Quest [NPEB01234]",
        "098-AUTRES/Space.Miners.2011.1080p.PS3-GRP",
        "098-AUTRES/Install Disc.iso",
        "097-TEMP/Desert Run [BLES00999]",
    ],
)
@pytest.mark.parametrize("rung", ["clean", "scrape"])
def test_a_journey_on_what_is_no_medium_stops_and_says_so(config: Config, name: str, rung: str) -> None:
    """It is told, with where the thing is and where a film or a show goes; nothing is renamed nor removed."""
    path = config.paths.staging_dir / name
    before = _tree(config)

    with pytest.raises(RungRefused) as refused:
        getattr(_kernels(config), rung)(_on(path), path)

    assert _tree(config) == before
    assert refused.value.code is RunErrorCode.NOT_A_MEDIUM
    assert refused.value.step_reason == StepReason(
        StepReasonCode.NOT_A_MEDIUM,
        {"name": path.name, "directory": path.parent.name, "movies": "001-MOVIES", "shows": "002-TVSHOWS"},
    )


@pytest.mark.parametrize(
    "name",
    [
        "003-EBOOKS/Collected Letters (1998)",
        "004-AUDIO/The Band - First Album (2004) [FLAC]",
        "005-APPS/Photo Editor 12.4.2",
    ],
)
def test_a_book_an_album_an_application_is_at_its_place(config: Config, name: str) -> None:
    """Filed in its own directory, nothing is left to do: its journey ends. One a request waits on is told."""
    path = config.paths.staging_dir / name
    before = _tree(config)

    with pytest.raises(RungOwned):
        _kernels(config).clean(_on(path), path)
    with pytest.raises(RungRefused) as refused:
        _kernels(config).clean(_on(path, wanted_id=7), path)

    assert not isinstance(refused.value, RungOwned)
    assert refused.value.code is RunErrorCode.NOT_A_MEDIUM
    assert _tree(config) == before


def test_the_clean_itself_refuses_what_is_no_medium(config: Config) -> None:
    """Whoever calls it: a folder outside the film and show directories is not cleaned."""
    before = _tree(config)

    with pytest.raises(ValueError, match="not a staged movie or TV medium"):
        clean_item(
            config.paths.staging_dir / "098-AUTRES" / "Rally Masters [BLUS30999]",
            config,
            event_bus=EventBus(),
            journal=RecordingJournal(),
        )

    assert _tree(config) == before


# ---------------------------------------------------------------------------
# the sweeps
# ---------------------------------------------------------------------------


def test_the_batch_clean_and_cleanup_leave_it_as_it_is(config: Config) -> None:
    """A folder a game holds empty is part of it: only a tree that holds no file at all is debris."""
    before = _tree(config)
    debris = config.paths.staging_dir / "098-AUTRES" / "TV SHOWS" / "deeper"
    debris.mkdir(parents=True)

    run_clean(MagicMock(), config, event_bus=EventBus(), journal=RecordingJournal())
    run_cleanup(MagicMock(), config, event_bus=EventBus(), journal=RecordingJournal())

    after = _tree(config)
    assert after.keys() == before.keys()
    assert {name: size for name, (size, _) in after.items()} == {name: size for name, (size, _) in before.items()}


def test_the_recovery_after_a_crash_takes_no_folder_for_its_own(config: Config) -> None:
    """Names an older version gave its own leftovers, borne by a person's folders outside the media directories."""
    ours = config.paths.staging_dir / "001-MOVIES" / "_tmp_dispatch_Heat (1995)"
    ours.mkdir()
    before = {name: seen for name, seen in _tree(config).items() if not name.startswith("001-MOVIES")}

    swept = _sweep_dispatch_orphans(
        config, config.paths.staging_dir, dry_run=False, recover_orphans=True, destruction=RecordingJournal()
    )

    assert swept == 1 and not ours.exists()
    assert {name: seen for name, seen in _tree(config).items() if not name.startswith("001-MOVIES")} == before


def test_the_purge_of_orphan_trailers_looks_at_the_media_alone(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A lone clip named as a trailer among other things is a person's file, never an orphan."""
    left = config.paths.staging_dir / "001-MOVIES" / "Heat (1995)" / "Heat (1995)-trailer.mp4"
    left.parent.mkdir()
    left.write_bytes(b"\x01" * 200_000)
    monkeypatch.setattr("personalscraper.trailers.cli._live_item_dirs", lambda *args, **kwargs: set())

    orphans, _ = _discover_fs_orphan_trailers(
        config, SimpleNamespace(event_bus=EventBus()), disk=None, seasons_enabled=True, min_size=1
    )

    assert orphans == [left]


# ---------------------------------------------------------------------------
# the sort
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "files"),
    [
        ("Harbour Quest [NPEB01234]", ["clip.mp4"]),
        ("Space Miners Season 1 [BLES00999]", ["disc.iso"]),
        ("Rally Masters", ["PS3_GAME/USRDIR/EBOOT.BIN", "intro.mkv"]),
        ("Cart Racing", ["Cart Racing.xci", "clip.mp4"]),
    ],
)
def test_a_game_that_holds_a_video_is_not_sorted_as_a_film(tmp_path: Path, name: str, files: list[str]) -> None:
    """A clip is no proof: its console's serial or its own files say what it is."""
    folder = tmp_path / name
    for one in files:
        (folder / one).parent.mkdir(parents=True, exist_ok=True)
        (folder / one).write_bytes(b"\x01")

    assert detect_dir_type(folder) is FileType.OTHER


# ---------------------------------------------------------------------------
# the way out of a card already there
# ---------------------------------------------------------------------------


def _blocked_on(store: AppStore, path: Path, details: dict[str, str]) -> TunnelId:
    """Store a journey stopped at the scrape on what is no medium.

    Args:
        store: The store.
        path: Where it is.
        details: What its block kept.

    Returns:
        Its id.
    """
    tunnel = _on(path)
    tunnel.advance(Rung.SCRAPE, 1000)
    tunnel.block(BlockReason.STEP_ERROR, details, 1100)
    store.tunnels.save(tunnel)
    return tunnel.id


def test_its_journey_is_abandoned_and_nothing_on_the_disk_moves(config: Config, store: AppStore) -> None:
    """« Abandonner » takes the card away: the folder stays, by its name, and no new journey opens on it."""
    path = config.paths.staging_dir / "098-AUTRES" / "Rally Masters [BLUS30999]"
    before = _tree(config)
    reason = StepReason(StepReasonCode.NOT_A_MEDIUM, {"name": path.name, "directory": "098-AUTRES"})
    tunnel_id = _blocked_on(store, path, {DETAIL_STEP_REASON: step_reason_json(reason)})
    service = TunnelService(store=store, event_bus=EventBus())

    ended = service.abandon_filed(_ADMIN, tunnel_id)
    watch = ArrivalWatch.for_environment(config, store=store, service=service, actor=lambda: _ADMIN)
    opened = [watch.tick(None, at) for at in range(2000, 6000, 1000)]

    assert ended.state is TunnelState.DONE
    assert opened == [(), (), (), ()]
    assert _tree(config) == before


def test_a_card_opened_before_is_abandoned_with_every_file_kept(config: Config, store: AppStore) -> None:
    """One that failed under the former version keeps its folder's act: set aside whole, nothing deleted."""
    path = config.paths.staging_dir / "098-AUTRES" / "Rally Masters [BLUS30999]"
    held = {one.relative_to(path) for one in path.rglob("*")}
    tunnel_id = _blocked_on(store, path, {"error": "not a staged movie or TV medium"})
    service = TunnelService(store=store, event_bus=EventBus())
    with pytest.raises(JourneyNotFiled):
        service.abandon_filed(_ADMIN, tunnel_id)
    media = StagedMedia(
        config=config,
        store=store,
        tunnels=service,
        journal=MagicMock(),
        search=lambda kind, title, year: [],
        client=None,
        tracker_path=config.paths.data_dir / "ingested_torrents.json",
        grabs=MagicMock(spec=ProvenanceGrabDates),
        bus=EventBus(),
        askers=lambda _folder, _journeys: [],
        clock=lambda: 4500.0,
    )
    media_id = staging_media_id(str(path), PurePosixPath(config.paths.staging_dir))
    listed = {staging_media_id(one.path, config.paths.staging_dir) for one in StagingTree(config).staged_folders()}
    assert media_id in listed, "its card would name no folder, and offer no act"

    put = media.discard(_ADMIN, media_id, Confirmed(videos_in(path)))

    assert {one.relative_to(put.quarantine_path) for one in put.quarantine_path.rglob("*")} == held
    ended = store.tunnels.get(tunnel_id)
    assert ended is not None and ended.state is TunnelState.DONE

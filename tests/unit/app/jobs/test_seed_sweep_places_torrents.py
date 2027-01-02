"""A torrent added by hand and filed with no record is found in the library by its files, and its folder is kept.

The real sweep over real stores under ``tmp_path``, its client a stand-in; every medium and tracker is invented.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.standing import tracker_economies
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.jobs import seed_sweep
from personalscraper.app.notifications.wiring import AttachedRelay
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.delete_permit import ALLOW, PermitDecision, _Veto
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations
from tests.fixtures.torrent_scope import PRODUCTION_TORRENT_CONFIG

_HASH = "ab" * 20
_MIGRATIONS = Path(seed_sweep.__file__).parents[2] / "indexer" / "migrations"
#: The episodes of the pack, under the names its release gives them.
_PACK = [("Beyond.S04/beyond.s04e01.mkv", 2_500_000_001), ("Beyond.S04/beyond.s04e02.mkv", 2_600_000_002)]


class _Client:
    """A torrent client holding one completed torrent.

    Attributes:
        files: What the torrent holds; ``None`` does not answer.
        tags: Its tags, which name its tracker.
        held: Whether it holds the torrent; ``None`` does not answer.
        checking: Whether it is still checking the torrent, which is then no completed one.
    """

    def __init__(self) -> None:
        """Hold the pack."""
        self.files: list[tuple[str, int]] | None = list(_PACK)
        self.tags = ["c411"]
        self.held: bool | None = True
        self.checking = False

    def get_completed(self) -> list[TorrentItem]:
        """List it.

        Returns:
            It, added by hand two hours ago.

        Raises:
            ConnectionError: It does not answer.
        """
        if self.held is None:
            raise ConnectionError("away")
        return [] if self.checking else self._listed()

    def get_all_hashes(self) -> set[str]:
        """List the hash of it, in any state.

        Returns:
            It.
        """
        return {one.hash for one in self._listed()}

    def _listed(self) -> list[TorrentItem]:
        """List it, in any state.

        Returns:
            It.

        Raises:
            ConnectionError: The client does not answer.
        """
        if self.held is None:
            raise ConnectionError("away")
        if not self.held:
            return []
        added = datetime.fromtimestamp(time.time() - 7_200)
        return [
            TorrentItem(
                hash=_HASH,
                name="Beyond.S04",
                size_bytes=5_100_000_003,
                progress=0.2 if self.checking else 1.0,
                state="checkingUP" if self.checking else "uploading",
                tags=self.tags,
                added_on=added,
            )
        ]

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """List it, asked by its hash.

        Args:
            hashes: The hashes.

        Returns:
            It, when it is among them.
        """
        return self._listed() if _HASH in hashes else []

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """List its files.

        Args:
            info_hash: The torrent.

        Returns:
            Them.

        Raises:
            ConnectionError: It does not answer.
        """
        if self.files is None:
            raise ConnectionError("away")
        return self.files


class _World:
    """The two stores, the client, and the job over them.

    Attributes:
        config: The configuration.
        disk: The library's disk.
        client: The client.
        store: The acquire store.
        awaits_client: Whether the authority is built for an application with a torrent client.
    """

    awaits_client = False

    def __init__(self, tmp_path: Path, test_config: Config) -> None:
        """Make an empty library on one disk.

        Args:
            tmp_path: The test's directory.
            test_config: The configuration to start from.
        """
        economy = TrackerEconomyConfig(target_ratio=1.0, min_ratio=1.0, min_seed_time=259_200)
        self.config = test_config.model_copy(
            update={
                "indexer": test_config.indexer.model_copy(update={"db_path": tmp_path / "library.db"}),
                "torrent": PRODUCTION_TORRENT_CONFIG,
                "tracker": TrackerConfig(providers={"c411": TrackerProviderConfig(enabled=True, economy=economy)}),
            }
        )
        self.disk, self.client = tmp_path / "disk", _Client()
        self.store: ConcreteAcquireStore = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        with closing(sqlite3.connect(tmp_path / "library.db")) as conn:
            apply_migrations(conn, _MIGRATIONS)
            conn.execute(
                "INSERT INTO disk (id, uuid, label, mount_path, is_mounted) VALUES (1, 'u', 'd', ?, 1)",
                (str(self.disk),),
            )
            conn.commit()

    def file(self, place: str, size: int) -> Path:
        """File one video in the library, index included.

        Args:
            place: Its path below the disk.
            size: What the index knows it by.

        Returns:
            Its medium's folder.
        """
        path = self.disk / place
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as video:
            video.truncate(size)  # sparse: its size, and no byte on the disk
        with closing(sqlite3.connect(self.config.indexer.db_path)) as conn:
            folder = str(Path(place).parent)
            conn.execute("INSERT OR IGNORE INTO path (disk_id, rel_path) VALUES (1, ?)", (folder,))
            conn.execute(
                "INSERT INTO media_file (path_id, filename, size_bytes, mtime_ns, scan_generation, last_verified_at)"
                " SELECT id, ?, ?, 0, 1, 0 FROM path WHERE rel_path = ?",
                (path.name, size, folder),
            )
            conn.commit()
        return self.disk.joinpath(*Path(place).parts[:2])

    def sweep(self, *, client_is_whole: bool = False, code: int = 0) -> None:
        """Run the job once, no tracker read.

        Args:
            client_is_whole: A person said that the client will hold no more.
            code: The code it ends with.
        """
        context = SimpleNamespace(
            torrent_client=self.client, acquire=SimpleNamespace(store=self.store), event_bus=EventBus()
        )

        def boundary(*_args: object, **_kwargs: object) -> object:
            return nullcontext(context)

        done = seed_sweep.run(
            self.config,
            SimpleNamespace(),  # type: ignore[arg-type]
            event_bus=EventBus(),
            row=None,
            step_boundary=boundary,  # type: ignore[arg-type]
            attach_relay=lambda *_args, **_kwargs: AttachedRelay(None),
            silent=True,
            client_is_whole=client_is_whole,
        )
        assert done.code == code

    def ask(self, folder: Path) -> PermitDecision:
        """Ask whether a folder may be deleted.

        Args:
            folder: It.

        Returns:
            The authority's answer.
        """
        economies = tracker_economies(self.config.tracker.providers)
        return DeleteAuthority(
            self.store, economy=economies, event_bus=EventBus(), awaits_client=self.awaits_client
        ).may_delete(folder)


@pytest.fixture
def world(tmp_path: Path, test_config: Config) -> Iterator[_World]:
    """Yield a library, its stores and a client holding the pack.

    Args:
        tmp_path: The test's directory.
        test_config: The configuration to start from.

    Yields:
        The world.
    """
    made = _World(tmp_path, test_config)
    try:
        yield made
    finally:
        made.store.close()


def _filed(world: _World) -> tuple[Path, Path]:
    """File the pack under names its release does not bear, beside another show.

    Args:
        world: The world.

    Returns:
        The pack's show folder, and the other's.
    """
    world.file("series/L'Au-delà (2022)/Saison 04/S04E01 - L'arrivée.mkv", _PACK[0][1])
    held = world.file("series/L'Au-delà (2022)/Saison 04/S04E02 - La peur.mkv", _PACK[1][1])
    return held, world.file("series/Beyond (2019)/Saison 04/S04E01 - Other.mkv", 2_500_000_009)


@pytest.mark.parametrize("known", [False, True], ids=["no row", "a row with no folder"])
def test_the_folder_of_a_torrent_added_by_hand_is_kept_until_its_seeding_is_met(world: _World, known: bool) -> None:
    """Its files say where it was filed, whatever they are called there; no other folder is held for it."""
    held, other = _filed(world)
    if known:
        world.store.seed.add(SeedObligation(_HASH, "c411", 259_200, 1.0, int(time.time()) - 7_200))

    world.sweep()

    answer = world.ask(held)
    assert isinstance(answer, _Veto)
    assert answer.owed_until is not None, "its folder is known: the day it is free is said"
    assert world.ask(other) is ALLOW
    [row] = world.store.seed.list_unreleased()
    assert row.dispatched_path == str(held)


def test_a_torrent_whose_tracker_is_not_known_keeps_its_folder(world: _World) -> None:
    """No row can be written for it: what it owes is unknown, which is not free."""
    held, other = _filed(world)
    world.client.tags = []

    world.sweep()

    answer = world.ask(held)
    assert isinstance(answer, _Veto) and answer.state_unrecorded
    assert world.ask(other) is ALLOW


def test_a_pack_filed_in_several_folders_keeps_each(world: _World) -> None:
    """Two films of one torrent: neither is free."""
    first = world.file("films/One (2001)/One.mkv", _PACK[0][1])
    second = world.file("films/Two (2002)/Two.mkv", _PACK[1][1])

    world.sweep()

    assert [isinstance(world.ask(one), _Veto) for one in (first, second)] == [True, True]


@pytest.mark.parametrize("known", [True, False], ids=["tracker known", "tracker unknown"])
def test_a_folder_the_index_learns_of_later_is_kept_too(world: _World, known: bool) -> None:
    """One film of the pack is indexed, the other not yet: the first folder is not taken for the whole answer."""
    if not known:
        world.client.tags = []
    first = world.file("films/One (2001)/One.mkv", _PACK[0][1])
    world.sweep()
    assert isinstance(world.ask(first), _Veto)

    second = world.file("films/Two (2002)/Two.mkv", _PACK[1][1])
    world.sweep()

    assert [isinstance(world.ask(one), _Veto) for one in (first, second)] == [True, True]


def test_a_sample_filed_nowhere_does_not_hide_the_folder(world: _World) -> None:
    """The library keeps no sample: every other video found in one folder names it."""
    held, _other = _filed(world)
    world.client.files = [*_PACK, ("Beyond.S04/Sample/beyond-sample.mkv", 30_000_001)]

    world.sweep()

    [row] = world.store.seed.list_unreleased()
    assert row.dispatched_path == str(held)


def test_what_is_in_no_folder_of_the_library_holds_none(world: _World) -> None:
    """A game, or a pack not filed yet; the files are asked for again at the next pass, which may find them."""
    held, other = _filed(world)
    world.client.files = [("Game/disc.iso", 2_500_000_001)]
    world.sweep()
    assert world.ask(held) is ALLOW and world.ask(other) is ALLOW

    world.client.files = None
    world.sweep()
    world.client.files = list(_PACK)
    world.sweep()

    assert isinstance(world.ask(held), _Veto)

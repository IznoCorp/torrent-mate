"""Unit tests for :class:`ArrivalWatch` — a tunnel per release, on its own completion (K4b P8, DESIGN § 2.4, row 29).

A fake torrent client (only ``get_completed`` may be read: a client-wide count raises), a fake staging
and a ``tmp_path`` ``app.db``: each tick asks one tunnel per completed torrent of the scope past its own
settle with no tunnel yet and not ingested, and one per staged folder no tunnel carries (dropped by
hand), never twice, never on a client-wide quiescence.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import pytest

from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import Lane, RunTrigger, TunnelAction
from personalscraper.app.tunnels.arrivals import ArrivalWatch, StagingTree
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind, TunnelState
from personalscraper.app.tunnels.read_model import StagedFolder
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.conf.models.config import Config
from personalscraper.core.tags import SEED_PURE
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

#: The settle: a release's own completion must be this old before its tunnel is asked.
_SETTLE_S = 60

_STAGING_ROOT = PurePosixPath("/staging")


class _Client:
    """A torrent client whose only readable listing is the completed torrents'.

    Attributes:
        torrents: Every torrent it holds, downloading or completed.
    """

    def __init__(self, *torrents: TorrentItem) -> None:
        """Hold the torrents.

        Args:
            *torrents: The torrents.
        """
        self.torrents = list(torrents)

    def get_completed(self) -> list[TorrentItem]:
        """The torrents whose download is complete.

        Returns:
            Them.
        """
        return [torrent for torrent in self.torrents if torrent.progress >= 1.0]

    @property
    def downloading_count(self) -> int:
        """A client-wide count: an arrival never reads one (DESIGN § 2.4).

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("the arrivals read a client-wide count")

    def get_all_hashes(self) -> set[str]:
        """Every hash: a client-wide read the arrivals never make.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("the arrivals read every hash of the client")


class _Ingested:
    """The ingest tracker's record.

    Attributes:
        hashes: The hashes ingested.
    """

    def __init__(self) -> None:
        """Nothing ingested."""
        self.hashes: set[str] = set()

    def is_ingested(self, torrent_hash: str) -> bool:
        """Whether a torrent was ingested.

        Args:
            torrent_hash: Its hash.

        Returns:
            True once it was.
        """
        return torrent_hash in self.hashes


class _Folders:
    """The staging's folders.

    Attributes:
        held: The folders it holds.
    """

    def __init__(self) -> None:
        """No folder."""
        self.held: list[StagedFolder] = []

    def staged_folders(self) -> Sequence[StagedFolder]:
        """Read them.

        Returns:
            The folders.
        """
        return list(self.held)


class _Ids:
    """Tunnel ids in sequence: ``tunnel-1``, ``tunnel-2`` and on."""

    def __init__(self) -> None:
        """Start at one."""
        self._next = 0

    def __call__(self) -> TunnelId:
        """The next id.

        Returns:
            It.
        """
        self._next += 1
        return TunnelId(f"tunnel-{self._next}")


def _torrent(
    letter: str, *, progress: float = 1.0, completed_at: int | None = 0, speed: int = 0, tags: list[str] | None = None
) -> TorrentItem:
    """A torrent of the client.

    Args:
        letter: The hash's letter (40 of it) and the release's name.
        progress: Its progress.
        completed_at: Its completion epoch; ``None`` when never completed.
        speed: Its download speed.
        tags: Its tags.

    Returns:
        The torrent.
    """
    return TorrentItem(
        hash=letter * 40,
        name=f"Release.{letter}",
        size_bytes=1024,
        progress=progress,
        state="uploading" if progress >= 1.0 else "downloading",
        tags=tags or [],
        added_on=datetime.fromtimestamp(500, tz=UTC),
        completion_on=completed_at if progress >= 1.0 else None,
        download_speed=speed,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


class _World:
    """The watch and what it reads.

    Attributes:
        watch: The arrival watch.
        ingested: The ingest record.
        folders: The staging's folders.
        quiet: Whether no worker moves a staged folder now.
    """

    def __init__(self, store: AppStore) -> None:
        """Build the watch over the store and the fakes.

        Args:
            store: The store.
        """
        self.ingested = _Ingested()
        self.folders = _Folders()
        self.quiet = True
        self.watch = ArrivalWatch(
            tunnels=store.tunnels,
            service=TunnelService(store=store),
            actor=lambda: _ADMIN,
            folders=self.folders,
            ingested=lambda: self.ingested,
            scope=None,
            settle_s=_SETTLE_S,
            staging_root=_STAGING_ROOT,
            quiet=lambda: self.quiet,
            new_id=_Ids(),
        )


@pytest.fixture
def world(store: AppStore) -> _World:
    """The watch over the test's store.

    Args:
        store: The store.

    Returns:
        The world.
    """
    return _World(store)


def _asked(store: AppStore) -> list[tuple[str | None, TunnelAction]]:
    """The tunnel requests queued, by their tunnel's hash.

    Args:
        store: The store.

    Returns:
        ``(info_hash, action)`` per queued request, oldest first.
    """
    asked = []
    for request in store.runs.queued(Lane.TUNNEL):
        tunnel = store.tunnels.get(TunnelId(request.tunnel_job.tunnel_id))
        assert tunnel is not None
        asked.append((tunnel.info_hash, request.tunnel_job.action))
    return asked


def test_a_stalled_torrent_delays_no_other_release(store: AppStore, world: _World) -> None:
    """Row 29: one torrent downloading for ever never holds back a release that completed beside it."""
    stalled = _torrent("s", progress=0.4, speed=50_000)
    done = _torrent("d", completed_at=1000)
    client = _Client(stalled, done)

    opened = world.watch.tick(client, 1000 + _SETTLE_S)

    assert _asked(store) == [("d" * 40, TunnelAction.START)]
    assert len(opened) == 1
    for tick in range(1, 11):
        world.watch.tick(client, 1000 + _SETTLE_S + tick * 30)
    third = _torrent("t", completed_at=1400)
    client.torrents.append(third)

    world.watch.tick(client, 1400 + _SETTLE_S)

    assert stalled in client.torrents, "the slow torrent left the client: the proof needs it still downloading"
    assert _asked(store) == [("d" * 40, TunnelAction.START), ("t" * 40, TunnelAction.START)]


def test_a_hash_already_tunnelled_is_not_asked_twice(store: AppStore, world: _World) -> None:
    """A second tick, or a tunnel the hash already has whatever its state: no second ask."""
    store.tunnels.save(
        Tunnel(id=TunnelId("old"), created_at=1, updated_at=1, info_hash="o" * 40, state=TunnelState.DONE)
    )
    client = _Client(_torrent("d", completed_at=1000), _torrent("o", completed_at=1000))

    world.watch.tick(client, 2000)
    world.watch.tick(client, 2100)

    assert _asked(store) == [("d" * 40, TunnelAction.START)]


def test_a_torrent_completed_inside_its_settle_waits(store: AppStore, world: _World) -> None:
    """Completed less than the settle ago: no tunnel yet; past it, its tunnel."""
    client = _Client(_torrent("d", completed_at=1000))

    world.watch.tick(client, 1000 + _SETTLE_S - 1)
    assert _asked(store) == []

    world.watch.tick(client, 1000 + _SETTLE_S)
    assert _asked(store) == [("d" * 40, TunnelAction.START)]


def test_an_ingested_or_triage_skipped_torrent_is_not_asked(store: AppStore, world: _World) -> None:
    """Ingested by the batch already, or one the ingest's triage leaves alone (seed-pure): no tunnel."""
    world.ingested.hashes.add("i" * 40)
    client = _Client(_torrent("i", completed_at=1000), _torrent("p", completed_at=1000, tags=[SEED_PURE]))

    world.watch.tick(client, 2000)

    assert _asked(store) == []


def test_the_tunnel_carries_its_release(store: AppStore, world: _World) -> None:
    """The tunnel opened names its torrent, its release and its choice date (the client's add date)."""
    world.watch.tick(_Client(_torrent("d", completed_at=1000)), 2000)

    tunnel = store.tunnels.by_hash("d" * 40)
    assert tunnel is not None
    assert (tunnel.release_name, tunnel.chosen_at, tunnel.state, tunnel.created_at) == (
        "Release.d",
        500,
        TunnelState.QUEUED,
        2000,
    )
    request = store.runs.queued(Lane.TUNNEL)[0]
    assert request.trigger is RunTrigger.COMPLETION


def test_a_staged_folder_in_no_tunnel_gets_one_dropped_by_hand(store: AppStore, world: _World) -> None:
    """A folder no tunnel carries: one tunnel on it, no torrent; a second tick asks nothing more."""
    world.folders.held.append(StagedFolder("/staging/001-MOVIES/Dropped (2020)", kind=TunnelKind.MOVIE))

    world.watch.tick(None, 2000)
    world.watch.tick(None, 2100)

    assert _asked(store) == [(None, TunnelAction.START)]
    tunnel = store.tunnels.by_staging_path("/staging/001-MOVIES/Dropped (2020)")
    assert tunnel is not None
    assert (tunnel.info_hash, tunnel.wanted_id, tunnel.kind, tunnel.release_name) == (
        None,
        None,
        TunnelKind.MOVIE,
        "Dropped (2020)",
    )
    assert store.runs.queued(Lane.TUNNEL)[0].trigger is RunTrigger.SYSTEM


def test_a_folder_its_tunnel_carries_under_another_spelling_gets_none(store: AppStore, world: _World) -> None:
    """The tunnel's path relative and NFC, the folder's absolute and NFD: the same medium, no second tunnel."""
    store.tunnels.save(
        Tunnel(
            id=TunnelId("carrier"),
            created_at=1,
            updated_at=1,
            info_hash="c" * 40,
            staging_path=unicodedata.normalize("NFC", "002-TVSHOWS/Amélie"),
            state=TunnelState.BLOCKED,
        )
    )
    world.folders.held.append(StagedFolder(unicodedata.normalize("NFD", "/staging/002-TVSHOWS/Amélie")))

    world.watch.tick(None, 2000)

    assert _asked(store) == []


def test_no_folder_is_asked_while_a_worker_may_be_moving_one(store: AppStore, world: _World) -> None:
    """A tunnel or a step at work may hold a folder its row does not name yet: the folders wait; the torrents do not."""
    world.folders.held.append(StagedFolder("/staging/001-MOVIES/Dropped (2020)"))
    world.quiet = False

    world.watch.tick(_Client(_torrent("d", completed_at=1000)), 2000)

    assert _asked(store) == [("d" * 40, TunnelAction.START)]


def test_a_refused_ask_stops_the_tick(store: AppStore) -> None:
    """An instance that forbids piloting the pipeline refuses the ask: nothing is opened, nothing raises out."""
    read_only = Actor.system(
        InstanceCeiling(forbidden=frozenset({Right.PIPELINE_CONTROL}), read_only=True),
        account_id=AccountId("account-admin"),
        name="admin",
    )
    watch = ArrivalWatch(
        tunnels=store.tunnels,
        service=TunnelService(store=store),
        actor=lambda: read_only,
        folders=_Folders(),
        ingested=_Ingested,
        scope=None,
        settle_s=_SETTLE_S,
        staging_root=_STAGING_ROOT,
        quiet=lambda: True,
    )

    assert watch.tick(_Client(_torrent("d", completed_at=1000), _torrent("e", completed_at=1000)), 2000) == ()
    assert store.tunnels.listed() == []


# ---------------------------------------------------------------------------
# the staging's folders
# ---------------------------------------------------------------------------


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose staging is under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


def _stage(config: Config, category: str, name: str, *, content: bool = True) -> Path:
    """Put one folder in the staging.

    Args:
        config: The config.
        category: Its category folder.
        name: Its name.
        content: Whether it holds a video (else only junk).

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / (f"{name}.mkv" if content else ".DS_Store")).write_bytes(b"\x00" * 16)
    return folder


def test_the_staging_tree_lists_each_media_folder(config: Config) -> None:
    """Each first-level folder of a media category and of the ingest directory; a film's kind said."""
    movie = _stage(config, "001-MOVIES", "Inception (2010)")
    show = _stage(config, "002-TVSHOWS", "Silo")
    unsorted = _stage(config, "097-TEMP", "Some.Release.1080p")

    folders = {folder.path: folder.kind for folder in StagingTree(config).staged_folders()}

    assert folders == {str(movie): TunnelKind.MOVIE, str(show): None, str(unsorted): None}


def test_the_staging_tree_leaves_out_what_is_not_a_medium(config: Config) -> None:
    """A loose file, an empty folder, a hidden one, a parked category's folder: none is a medium on its way."""
    (config.paths.staging_dir / "001-MOVIES").mkdir(parents=True)
    (config.paths.staging_dir / "001-MOVIES" / "loose.mkv").write_bytes(b"\x00")
    _stage(config, "001-MOVIES", "Empty", content=False)
    _stage(config, "001-MOVIES", ".hidden")
    _stage(config, "003-EBOOKS", "A Book")

    assert StagingTree(config).staged_folders() == []


def test_the_staging_tree_of_a_missing_staging_is_empty(config: Config) -> None:
    """No staging directory yet: no folder, no error."""
    assert StagingTree(config).staged_folders() == []

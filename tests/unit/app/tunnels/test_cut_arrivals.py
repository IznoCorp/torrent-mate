"""A worker killed while a release is copied into the staging, or sorted there: the same journey goes on by itself.

The kill is played at one exact instant by what the engine calls right after it. The release, the staging, the ingest
tracker, the provenance and the journey's store are real.
"""

from __future__ import annotations

import itertools
import os
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent import TorrentUnreachableError
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.arrivals import ArrivalWatch, StagingTree
from personalscraper.app.tunnels.folder_mark import bears, find_moved, mark_of
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.delete_permit import ObligationState
from personalscraper.core.event_bus import EventBus
from personalscraper.ingest import ingest as ingest_module
from personalscraper.ingest.ingest import STAGING_TMP_PREFIX, copy_verified
from tests._destruction_journal import RecordingJournal
from tests.dispatch.test_filing_precedence import config, disk

__all__ = ["config", "disk"]

_HASH = "a" * 40
_ID = TunnelId("journey-1")
_FILM, _SHOW = "Basalt.2021.1080p.WEB-GRP", "Drift.S01E02.1080p.WEB-GRP"

#: By case: the release's name, the video in it (``None``: the release is the file), and where the sort puts it.
_RELEASES = {
    "film-folder": (_FILM, f"{_FILM}.mkv", "001-MOVIES/Basalt (2021)"),
    "film-file": (f"{_FILM}.mkv", None, "001-MOVIES/Basalt (2021)"),
    "episode-folder": (_SHOW, f"{_SHOW}.mkv", "002-TVSHOWS/Drift"),
    "episode-file": (f"{_SHOW}.mkv", None, "002-TVSHOWS/Drift"),
}


def _killed(*_args: object, **_kwargs: object) -> None:
    """The process ends here.

    Raises:
        SystemExit: Always.
    """
    raise SystemExit(137)


class _World:
    """One completed release, its journey, and the real records around them."""

    def __init__(self, tmp_path: Path, config: Config, case: str) -> None:
        """Lay the download, open the stores and save the journey.

        Args:
            tmp_path: The test's directory.
            config: The config.
            case: Which release (``_RELEASES``).
        """
        self.config = config
        name, video, root = _RELEASES[case]
        self.root = config.paths.staging_dir / root
        self.download = tmp_path / "torrents" / name
        file = self.download if video is None else self.download / video
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"0" * 4096)
        self.store = AppStore(tmp_path / "app.db")
        self.acquire: ConcreteAcquireStore = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        self.torrent = SimpleNamespace(
            hash=_HASH, name=name, category=None, ratio=2.0, tags=[], content_path=str(self.download), progress=1.0
        )
        self.listed = [self.torrent]
        self.client = MagicMock()
        self.client.get_completed.side_effect = lambda: list(self.listed)
        self.client.get_by_hashes.side_effect = lambda _hashes: list(self.listed)
        self.client.get_content_path.return_value = self.download
        self.client.is_seeding.return_value = True
        self.client.delete.side_effect = lambda *_args, **_kwargs: self.listed.clear()
        self.authority = MagicMock()
        self.authority.obligation_state.return_value = ObligationState.UNKNOWN
        self.store.tunnels.save(Tunnel(id=_ID, created_at=900, updated_at=900, info_hash=_HASH, release_name=name))
        self._clock = itertools.count(1000).__next__

    def stop_seeding(self) -> None:
        """Let the ingest move the release: it seeds no more and owes nothing."""
        self.client.is_seeding.return_value = False
        self.authority.obligation_state.return_value = ObligationState.FREE

    def kernels(self) -> EngineKernels:
        """The engine's own steps over this world.

        Returns:
            Them.
        """
        return EngineKernels(
            config=self.config,
            settings=Settings(),
            event_bus=EventBus(),
            registry=MagicMock(),
            torrent_client=self.client,
            acquire=cast("object", SimpleNamespace(store=self.acquire, delete_authority=self.authority)),  # type: ignore[arg-type]
            destruction=RecordingJournal(),
            filings=self.store.tunnels,
        )

    def run(self) -> TunnelRunOutcome:
        """Run the journey through its ingest and its sort.

        Returns:
            How it ended.
        """
        built = self.kernels().by_rung()
        return run_tunnel(
            _ID,
            TunnelRunContext(
                tunnels=self.store.tunnels,
                kernels={Rung.INGEST: built[Rung.INGEST], Rung.SORT: built[Rung.SORT]},
                data_dir=self.config.paths.data_dir,
                event_bus=EventBus(),
                clock=self._clock,
                writer_running=lambda: False,
            ),
        )

    def journey(self) -> Tunnel:
        """Read the journey.

        Returns:
            It.
        """
        found = self.store.tunnels.get(_ID)
        assert found is not None
        return found

    def dropped(self) -> list[str]:
        """Read what the arrivals take for a new release once the settle has passed.

        Returns:
            The folders' names.
        """
        watch = ArrivalWatch(
            tunnels=self.store.tunnels,
            service=MagicMock(),
            actor=MagicMock(),
            folders=StagingTree(self.config),
            ingested=MagicMock(),
            grabs=MagicMock(),
            scope=None,
            settle_s=10,
            staging_root=PurePosixPath(self.config.paths.staging_dir),
            quiet=lambda: True,
        )
        now = time.time()
        return [Path(one.path).name for one in [watch._dropped(now + later) for later in (0, 5, 60)][-1]]

    def assert_sorted(self) -> None:
        """The journey is done, the medium at its place, and every record names that place."""
        journey, row = self.journey(), self.acquire.provenance
        assert journey.state is TunnelState.DONE and journey.staging_path == str(self.root)
        assert journey.folder_mark is None and len(journey.brought_files) == 1
        assert [one.stat().st_size for one in self.root.rglob("*.mkv")] == [4096]
        assert row.ingest_path_of(_HASH) is not None
        [current] = row._conn.execute("SELECT current_path FROM staging_provenance").fetchone()
        assert current == str(self.root)
        ingest_dir = self.config.paths.staging_dir / "097-TEMP"
        assert list(ingest_dir.iterdir()) == []

    def close(self) -> None:
        """Close the stores."""
        self.store.close()
        self.acquire.close()


@pytest.fixture
def world(tmp_path: Path, config: Config, disk: Path) -> Iterator[Callable[[str], _World]]:
    """Build a world by its release.

    Args:
        tmp_path: The test's directory.
        config: The config.
        disk: The library disk.

    Yields:
        What builds it.
    """
    built: list[_World] = []

    def build(case: str) -> _World:
        built.append(_World(tmp_path, config, case))
        return built[-1]

    yield build
    for one in built:
        one.close()


def _cut(one: _World, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    """Run the journey until the process is killed where *target* is called.

    Args:
        one: The world.
        monkeypatch: The test's monkeypatch.
        target: What is called at that instant.
    """
    with monkeypatch.context() as kill:
        kill.setattr(target, _killed)
        with pytest.raises(SystemExit):
            one.run()
    assert one.journey().state is TunnelState.RUNNING


@pytest.mark.parametrize("case", _RELEASES)
@pytest.mark.parametrize(
    "instant",
    [
        "personalscraper.ingest.ingest._verify_transfer",
        "personalscraper.ingest.ingest._record_staged",
        "personalscraper.ingest.ingest._mark_taken",
        "personalscraper.sorter.run._record_sort_terminal",
        "personalscraper.ingest.tracker.IngestTracker.prune_consumed_dest_paths",
    ],
    ids=["copied-not-in-place", "in-place-not-recorded", "recorded-not-kept", "sorted-not-recorded", "sorted-not-kept"],
)
def test_a_release_whose_worker_was_killed_is_sorted_by_the_same_journey(
    world: Callable[[str], _World], monkeypatch: pytest.MonkeyPatch, instant: str, case: str
) -> None:
    """Whatever the instant: no hand, no second journey, and the provenance names the folder the medium is in."""
    one = world(case)
    _cut(one, monkeypatch, instant)

    assert one.dropped() == []
    assert one.run() is TunnelRunOutcome.DONE
    one.assert_sorted()


def test_a_release_moved_then_taken_out_of_the_client_is_found_by_its_records(
    world: Callable[[str], _World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its files were moved and its torrent left the client before the journey kept the place: it is not « removed »."""
    one = world("film-folder")
    one.stop_seeding()
    real = ingest_module._remove_moved_torrent

    def removed_then_killed(torrent: object, ctx: object) -> None:
        """The torrent leaves the client, then the process ends."""
        real(torrent, ctx)  # type: ignore[arg-type]
        _killed()

    with monkeypatch.context() as kill:
        kill.setattr(ingest_module, "_remove_moved_torrent", removed_then_killed)
        with pytest.raises(SystemExit):
            one.run()
    assert one.listed == [] and not one.download.exists()

    assert one.run() is TunnelRunOutcome.DONE
    one.assert_sorted()


def test_a_release_moved_whose_torrent_is_still_listed_leaves_the_client(
    world: Callable[[str], _World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Killed between the record of its move and its leaving the client: both are finished."""
    one = world("film-folder")
    one.stop_seeding()
    _cut(one, monkeypatch, "personalscraper.ingest.ingest._remove_moved_torrent")
    assert one.listed == [one.torrent]

    assert one.run() is TunnelRunOutcome.DONE
    one.assert_sorted()
    assert one.listed == []


def test_a_staged_folder_that_is_not_the_torrents_is_never_taken_for_it(
    world: Callable[[str], _World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another content under the recorded name proves nothing: the journey is left to a hand, the folder untouched."""
    one = world("film-folder")
    _cut(one, monkeypatch, "personalscraper.ingest.ingest._mark_taken")
    [staged] = (one.config.paths.staging_dir / "097-TEMP").rglob("*.mkv")
    staged.write_bytes(b"other")

    assert one.run() is TunnelRunOutcome.BLOCKED
    assert one.journey().block_reason is BlockReason.STEP_ERROR and staged.read_bytes() == b"other"


@pytest.mark.parametrize("case", ["episode-folder", "episode-file"])
@pytest.mark.parametrize(
    "instant",
    [
        "personalscraper.sorter.run._record_sort_terminal",
        "personalscraper.ingest.tracker.IngestTracker.prune_consumed_dest_paths",
    ],
    ids=["sorted-not-recorded", "sorted-not-kept"],
)
def test_an_episode_cut_at_its_sort_is_not_lost_when_a_sibling_works_on_the_show_first(
    world: Callable[[str], _World], monkeypatch: pytest.MonkeyPatch, instant: str, case: str
) -> None:
    """The sibling's first step says where the episode is, before any of its steps puts it in its season's folder."""
    one = world(case)
    _cut(one, monkeypatch, instant)
    sibling = Tunnel(id=TunnelId("journey-2"), created_at=950, updated_at=950, staging_path=str(one.root))
    sibling.advance(Rung.CLEAN, 960)
    one.store.tunnels.save(sibling)

    one.kernels().by_rung()[Rung.CLEAN](sibling, one.root)

    assert one.journey().staging_path == str(one.root) and one.journey().carried == ((1, 2),)
    [current] = one.acquire.provenance._conn.execute("SELECT current_path FROM staging_provenance").fetchone()
    assert current == str(one.root), "the filing would leave the seeding obligation with no path"
    # What the sibling's scrape does next.
    [video] = one.root.rglob("*.mkv")
    (one.root / "Saison 01").mkdir()
    video.rename(one.root / "Saison 01" / "S01E02 - Second.mkv")
    for left in [each for each in one.root.iterdir() if each.name != "Saison 01"]:
        shutil.rmtree(left)
    assert one.run() is TunnelRunOutcome.DONE
    one.assert_sorted()


def test_the_room_a_cut_copy_took_is_counted_free_for_the_next(
    world: Callable[[str], _World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a nearly full disk, the copy does not wait for the room its own leftover holds."""
    one = world("film-folder")
    _cut(one, monkeypatch, "personalscraper.ingest.ingest._verify_transfer")
    ingest_dir = one.config.paths.staging_dir / "097-TEMP"
    assert list(ingest_dir.glob(f"{STAGING_TMP_PREFIX}*"))
    monkeypatch.setattr(
        ingest_module, "_check_disk_space", lambda *_args: not list(ingest_dir.glob(f"{STAGING_TMP_PREFIX}*"))
    )

    assert one.run() is TunnelRunOutcome.DONE
    one.assert_sorted()


def test_a_client_away_while_the_place_is_proven_is_waited_for(
    world: Callable[[str], _World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is the client that is away, which lifts alone: never a failure that asks for a hand."""
    one = world("film-folder")
    _cut(one, monkeypatch, "personalscraper.ingest.ingest._mark_taken")
    one.client.get_content_path.side_effect = TorrentUnreachableError(
        provider="qbittorrent", http_status=0, message="away"
    )

    assert one.run() is TunnelRunOutcome.BLOCKED
    assert one.journey().block_reason is BlockReason.CLIENT_UNREACHABLE


@pytest.mark.parametrize("instant", ["_record_staged", "_mark_taken"])
def test_a_release_found_in_its_category_is_taken_up_after_a_cut(
    world: Callable[[str], _World], monkeypatch: pytest.MonkeyPatch, instant: str
) -> None:
    """Its files had left the download for the staging already: the journey stands on them again."""
    one = world("film-folder")
    there = one.config.paths.staging_dir / "001-MOVIES" / _FILM
    there.parent.mkdir(parents=True, exist_ok=True)
    os.rename(one.download, there)
    _cut(one, monkeypatch, f"personalscraper.ingest.ingest.{instant}")

    assert one.run() is TunnelRunOutcome.DONE
    assert one.journey().staging_path == str(there)


def test_a_leftover_no_note_names_is_kept_and_the_copy_is_made_beside_it(tmp_path: Path) -> None:
    """Nothing proves it is a copy of ours: it stays as it is, and the release comes in all the same."""
    source, dest = tmp_path / "torrents" / "Basalt", tmp_path / "staging" / "Basalt"
    source.mkdir(parents=True)
    (source / "film.mkv").write_bytes(b"0" * 64)
    unknown = dest.with_name(f"{STAGING_TMP_PREFIX}Basalt")
    unknown.mkdir(parents=True)
    (unknown / "film.mkv").write_bytes(b"a person's")

    assert copy_verified(source, dest, clone=False)

    assert (dest / "film.mkv").stat().st_size == 64
    assert sorted(one.name for one in dest.parent.iterdir()) == [unknown.name, "Basalt"]
    assert (unknown / "film.mkv").read_bytes() == b"a person's"


def test_a_copy_under_way_is_never_removed_by_another(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two copies to one place: the second is refused, the first ends whole."""
    source, dest = tmp_path / "torrents" / "Basalt", tmp_path / "staging" / "Basalt"
    source.mkdir(parents=True)
    dest.parent.mkdir()
    (source / "film.mkv").write_bytes(b"0" * 64)
    real, refused = shutil.copytree, []

    def beside(*args: object, **kwargs: object) -> object:
        """Copy, another copy to the same place being tried once this one has begun."""
        copied = real(*args, **kwargs)  # type: ignore[arg-type]
        monkeypatch.setattr(shutil, "copytree", real)
        with pytest.raises(OSError, match="under way"):
            copy_verified(source, dest, clone=False)
        refused.append(True)
        return copied

    monkeypatch.setattr(shutil, "copytree", beside)

    assert copy_verified(source, dest, clone=False)
    assert refused == [True] and (dest / "film.mkv").stat().st_size == 64
    assert [one.name for one in dest.parent.iterdir()] == ["Basalt"]


def test_a_lone_file_is_known_by_itself_alone(tmp_path: Path) -> None:
    """Its mark follows it into a folder; a copy of it does not bear it."""
    file, show = tmp_path / "Drift.S01E02.mkv", tmp_path / "shows" / "Drift"
    show.mkdir(parents=True)
    file.write_bytes(b"0" * 64)
    mark = mark_of(file)
    assert mark is not None and bears(file, mark)
    shutil.copy(file, show / "copy.mkv")
    assert find_moved([tmp_path / "shows"], mark) is None

    moved = file.rename(show / file.name)

    assert find_moved([tmp_path / "shows"], mark) == moved

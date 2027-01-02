"""A store restored from last night's backup: what was taken since is known again before anything is deleted.

The real sweep over real stores under ``tmp_path``, its client a stand-in; every medium and tracker is invented.
"""

from __future__ import annotations

import ast
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire import unplaced_obligations
from personalscraper.acquire.client_comparison import ComparisonHeld
from personalscraper.acquire.delete_authority import StrictDeletePermit
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.restored_store import client_short, place_again
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.jobs.seed_sweep import awaits_comparison
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.delete_permit import ALLOW, ObligationsUnreadable, _Veto
from personalscraper.ingest.tracker import IngestTracker, tracker_file
from tests.unit.app.jobs.test_seed_sweep_places_torrents import _HASH, _filed, _World


def _backed_up(world: _World, into: Path) -> None:
    """Copy both stores as the nightly backup does.

    Args:
        world: The world.
        into: The folder of the copies.
    """
    into.mkdir()
    for name in ("acquire.db", "library.db"):
        with closing(sqlite3.connect(world.disk.parent / name)) as live, closing(sqlite3.connect(into / name)) as copy:
            live.backup(copy)


def _restored(world: _World, kept: Path, *names: str) -> None:
    """Put copies back as the page says: the store set aside with its journals, the copy in its place.

    Args:
        world: The world.
        kept: The folder of the copies.
        *names: The stores restored.
    """
    data = world.disk.parent
    world.store.close()
    aside = data / "aside"
    aside.mkdir()
    for name in names:
        for suffix in ("", "-wal", "-shm"):
            if (data / f"{name}{suffix}").exists():
                shutil.move(data / f"{name}{suffix}", aside)
        shutil.copy(kept / name, data / name)
    world.store = build_acquire_store(AcquireConfig(db_path=data / "acquire.db"))


@pytest.fixture
def world(tmp_path: Path, test_config: Config) -> _World:
    """Make a library whose store has been compared with the client, which holds nothing yet.

    Args:
        tmp_path: The test's directory.
        test_config: The configuration to start from.

    Returns:
        The world.
    """
    folders = {"movies": "films", "tv_shows": "series"}
    made = _World(
        tmp_path,
        test_config.model_copy(
            update={
                "paths": test_config.paths.model_copy(update={"data_dir": tmp_path}),
                "disks": [test_config.disks[0].model_copy(update={"path": tmp_path / "disk"})],
                "categories": {
                    one: kept.model_copy(update={"folder_name": folders.get(one, kept.folder_name)})
                    for one, kept in test_config.categories.items()
                },
            }
        ),
    )
    made.disk.mkdir()
    made.awaits_client = True
    made.client.held = False
    made.sweep()
    return made


@pytest.mark.parametrize("names", [("acquire.db",), ("acquire.db", "library.db")], ids=["one store", "both stores"])
def test_what_was_filed_since_the_backup_is_not_free(world: _World, tmp_path: Path, names: tuple[str, ...]) -> None:
    """Refused before the client is read, then held by its obligation, though the restored index knows no such file."""
    _backed_up(world, tmp_path / "kept")
    world.client.held = True
    held, other = _filed(world)
    world.sweep()
    assert isinstance(world.ask(held), _Veto)

    _restored(world, tmp_path / "kept", *names)

    with pytest.raises(ObligationsUnreadable):
        world.ask(held)
    world.sweep()
    answer = world.ask(held)
    assert isinstance(answer, _Veto) and answer.owed_until is not None
    assert world.ask(other) is ALLOW


def test_what_was_grabbed_before_the_backup_and_filed_since_is_held(world: _World, tmp_path: Path) -> None:
    """The restored provenance says « grabbed, never ingested »: that is yesterday's word, not where its files are."""
    world.store.provenance.upsert_grab(
        _HASH, followed_id=None, media_ref=None, kind="season", grabbed_at=1, release_name="Beyond.S04"
    )
    _backed_up(world, tmp_path / "kept")
    world.client.held = True
    held, other = _filed(world)

    _restored(world, tmp_path / "kept", "acquire.db", "library.db")
    world.sweep()

    assert isinstance(world.ask(held), _Veto)
    assert world.ask(other) is ALLOW


def test_a_client_that_does_not_answer_frees_nothing(world: _World, tmp_path: Path) -> None:
    """The store stays unknown until the client was read."""
    _backed_up(world, tmp_path / "kept")
    held, _other = _filed(world)
    _restored(world, tmp_path / "kept", "acquire.db")
    world.client.held = None

    world.sweep()

    with pytest.raises(ObligationsUnreadable):
        world.ask(held)


def _hours_later(world: _World, hours: int) -> None:
    """Move back every date the sweep wrote, as if it had run that long ago.

    Args:
        world: The world.
        hours: How long.
    """
    with closing(sqlite3.connect(world.store.db_path)) as conn:
        conn.execute("UPDATE seed_obligation SET absent_since = absent_since - ?", (hours * 3600,))
        conn.commit()


def _owing(world: _World, kept: Path) -> tuple[Path, Path]:
    """Restore a store that knows what the filed torrent owes.

    Args:
        world: The world.
        kept: The folder of the copies.

    Returns:
        The folder held, and another.
    """
    world.client.held = True
    held, other = _filed(world)
    world.sweep()
    _backed_up(world, kept)
    _restored(world, kept, "acquire.db")
    return held, other


def test_a_client_put_in_place_empty_breaks_and_frees_nothing(world: _World, tmp_path: Path) -> None:
    """A new machine, its client not filled yet: two hourly sweeps wrote every obligation as broken, for good."""
    held, other = _owing(world, tmp_path / "kept")
    world.client.held = False

    for _ in range(2):
        world.sweep(code=1)
        _hours_later(world, 1)

    assert world.store.comparison_held == ComparisonHeld("client_short", owed=1, present=0)
    with pytest.raises(ObligationsUnreadable):
        world.ask(other)
    (row,) = world.store.seed.list_unreleased()
    assert (row.breached_at, row.absent_since) == (None, None)

    world.client.held = True
    world.sweep()
    assert world.store.comparison_held is None
    assert isinstance(world.ask(held), _Veto)
    assert world.ask(other) is ALLOW


@pytest.mark.parametrize(
    ("owed", "present", "trusted"),
    [(10, 6, False), (100, 89, False), (100, 90, True), (10, 9, True), (3, 1, False), (3, 2, True), (2, 1, True)]
    + [(2, 0, False), (1, 0, False), (1, 1, True)],
)
def test_nearly_all_of_what_owes_must_be_in_the_client(world: _World, owed: int, present: int, trusted: bool) -> None:
    """At six in ten the four others were written as broken half an hour later, for good."""
    hashes = [f"{n:040x}" for n in range(owed)]
    for one in hashes:
        world.store.seed.add(SeedObligation(one, "c411", 259_200, 1.0, 5))
    there = SimpleNamespace(
        get_by_hashes=lambda asked: [SimpleNamespace(hash=one) for one in hashes[:present] if one in asked]
    )

    held = client_short(world.store, there, scope=None)  # type: ignore[arg-type]

    assert held == (None if trusted else ComparisonHeld("client_short", owed=owed, present=present))


@pytest.mark.parametrize(("present", "trusted"), [(0, False), (49, False), (50, True), (79, True)])
def test_a_store_no_sweep_ever_read_may_name_torrents_gone_long_ago(world: _World, present: int, trusted: bool) -> None:
    """The previous version closed none of them: its first sweep would be refused at the switchover."""
    with closing(sqlite3.connect(world.store.db_path)) as conn:
        conn.execute("DELETE FROM watch_state")
        conn.commit()
    hashes = [f"{n:040x}" for n in range(100)]
    for one in hashes:
        world.store.seed.add(SeedObligation(one, "c411", 259_200, 1.0, 5))
    there = SimpleNamespace(
        get_by_hashes=lambda asked: [SimpleNamespace(hash=one) for one in hashes[:present] if one in asked]
    )

    held = client_short(world.store, there, scope=None)  # type: ignore[arg-type]

    assert (held is None) is trusted


def test_a_client_that_will_stay_empty_is_said_so_by_a_person(world: _World, tmp_path: Path) -> None:
    """The way out: without it every deletion would stay refused for good."""
    _held, other = _owing(world, tmp_path / "kept")
    world.client.held = False

    world.sweep(client_is_whole=True)

    assert world.store.comparison_held is None
    assert world.ask(other) is ALLOW


@pytest.mark.parametrize("column", ["breached_at", "absent_since", "satisfied_at"])
def test_a_torrent_nobody_expects_back_holds_no_deletion(world: _World, tmp_path: Path, column: str) -> None:
    """Broken, gone before the backup, or its seeding done: the client is right not to hold it."""
    _owing(world, tmp_path / "kept")
    with closing(sqlite3.connect(world.store.db_path)) as conn:
        conn.execute(f"UPDATE seed_obligation SET {column} = 1")
        conn.commit()
    world.client.held = False

    world.sweep()

    assert world.store.comparison_held is None


def test_a_torrent_still_being_checked_frees_nothing(world: _World, tmp_path: Path) -> None:
    """The supervisor asks the sweep a minute after its start: the client is then checking what it was given back."""
    _backed_up(world, tmp_path / "kept")
    world.client.held = True
    held, other = _filed(world)
    _restored(world, tmp_path / "kept", "acquire.db", "library.db")

    for checking in (True, False):
        world.client.checking = checking
        world.sweep()
        assert isinstance(world.ask(held), _Veto)
        assert world.ask(other) is ALLOW
    assert [row.source_tracker for row in world.store.seed.list_unreleased()] == ["c411"]


def test_a_torrent_checked_that_the_store_knows_to_owe_holds_its_folder_alone(world: _World, tmp_path: Path) -> None:
    """Its obligation is there, and its folder found: nothing waits for the end of the check."""
    held, other = _owing(world, tmp_path / "kept")
    with closing(sqlite3.connect(world.store.db_path)) as conn:
        conn.execute("UPDATE seed_obligation SET dispatched_path = NULL")
        conn.commit()
    world.client.checking = True

    world.sweep()

    assert isinstance(world.ask(held), _Veto)
    assert world.ask(other) is ALLOW


def test_a_torrent_still_downloading_holds_nothing(world: _World, tmp_path: Path) -> None:
    """None of its files is in the library."""
    _backed_up(world, tmp_path / "kept")
    _restored(world, tmp_path / "kept", "acquire.db")
    world.client.held = world.client.checking = True

    world.sweep()

    assert world.store.comparison_held is None


#: A release in archives: a video of 2,500,000,001 bytes, stored in three volumes with their headers.
_VOLUMES = [
    ("Beyond.S04E01/beyond.rar", 1_000_000_000),
    ("Beyond.S04E01/beyond.r00", 1_000_000_000),
    ("Beyond.S04E01/beyond.r01", 500_100_000),
    ("Beyond.S04E01/Sample/beyond-sample.mkv", 20_000_000),
]


def test_a_release_in_archives_is_found_by_its_name_whatever_weighs_as_much(world: _World, tmp_path: Path) -> None:
    """Its video was unpacked in the staging, two in one set: a film of their weight hid the folder, left free."""
    _backed_up(world, tmp_path / "kept")
    world.client.held, world.client.files = True, _VOLUMES
    held = world.file("series/Beyond (2022)/Saison 04/S04E01 - One.mkv", 1_250_000_000)
    heavy = world.file("films/Else (2019)/Else.mkv", 2_450_000_000)
    other = world.file("films/Other (2019)/Other.mkv", 1_500_000_009)
    _restored(world, tmp_path / "kept", "acquire.db", "library.db")

    world.sweep()

    assert isinstance(world.ask(held), _Veto)
    assert isinstance(world.ask(heavy), _Veto)
    assert world.ask(other) is ALLOW


@pytest.mark.parametrize("weight", [1_200_000_000, 2_450_000_000], ids=["no weight", "a weight"])
@pytest.mark.parametrize("unreadable", [False, True], ids=["no sheet", "a sheet that cannot be read"])
def test_a_release_in_archives_no_name_fits_waits_for_a_person(
    world: _World, tmp_path: Path, weight: int, unreadable: bool
) -> None:
    """Filed under another title, it may be any folder: none is free before someone says so."""
    _backed_up(world, tmp_path / "kept")
    world.client.held, world.client.files = True, _VOLUMES
    world.file("series/L'Au-delà (2022)/Saison 04/S04E01 - L'arrivée.mkv", weight)
    other = world.file("films/Other (2019)/Other.mkv", 1_500_000_009)
    if unreadable:
        (world.disk / "series" / "L'Au-delà (2022)" / "tvshow.nfo").write_text("<tvshow", encoding="utf-8")
    _restored(world, tmp_path / "kept", "acquire.db", "library.db")

    world.sweep()
    assert world.store.comparison_held == ComparisonHeld("unsettled")
    with pytest.raises(ObligationsUnreadable):
        world.ask(other)

    world.sweep(client_is_whole=True)
    assert world.store.comparison_held is None
    assert world.ask(other) is ALLOW


def test_an_episode_moved_to_another_folder_since_the_backup_is_found_there(world: _World, tmp_path: Path) -> None:
    """The folder the restored row names still stands with the other episode: it does not hold the whole torrent."""
    first, other = _owing(world, tmp_path / "kept")
    moved = world.disk / "series" / "Elsewhere (2020)" / "Saison 01"
    moved.mkdir(parents=True)
    (first / "Saison 04" / "S04E02 - La peur.mkv").rename(moved / "S01E01 - Moved.mkv")

    world.sweep()

    assert isinstance(world.ask(moved.parent), _Veto)
    assert isinstance(world.ask(first), _Veto)
    assert world.ask(other) is ALLOW


def test_a_torrent_whose_tracker_cannot_be_told_is_not_free(
    world: _World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live store kept it through its provenance, which the backup does not know."""
    monkeypatch.setattr(EntryTracker, "of", lambda _self, _item: None)
    _backed_up(world, tmp_path / "kept")
    world.client.held = True
    held, other = _filed(world)
    _restored(world, tmp_path / "kept", "acquire.db", "library.db")

    world.sweep()

    assert world.store.comparison_held is None
    assert isinstance(world.ask(held), _Veto)
    assert world.ask(other) is ALLOW


def test_a_disk_that_is_away_frees_nothing(world: _World, tmp_path: Path) -> None:
    """What it holds cannot be told: the store stays unknown until it is back."""
    _backed_up(world, tmp_path / "kept")
    world.client.held = True
    held, other = _filed(world)
    _restored(world, tmp_path / "kept", "acquire.db", "library.db")
    world.disk.rename(tmp_path / "away")

    world.sweep()
    with pytest.raises(ObligationsUnreadable):
        world.ask(other)

    (tmp_path / "away").rename(world.disk)
    world.sweep()
    assert isinstance(world.ask(held), _Veto)
    assert world.ask(other) is ALLOW


def test_a_folder_the_restored_store_names_and_that_moved_is_found_again(world: _World, tmp_path: Path) -> None:
    """Filed elsewhere since the backup: the row names a folder that is gone, which would hold nothing."""
    world.client.held = True
    first, _other = _filed(world)
    world.sweep()
    _backed_up(world, tmp_path / "kept")
    moved = first.with_name("The Beyond (2022)")
    first.rename(moved)
    _restored(world, tmp_path / "kept", "acquire.db", "library.db")

    world.sweep()

    assert isinstance(world.ask(moved), _Veto)


@pytest.mark.parametrize("names", [("acquire.db",), ("acquire.db", "library.db")], ids=["index of today", "old index"])
@pytest.mark.parametrize("checking", [False, True], ids=["checked", "being checked"])
def test_what_is_filed_already_is_not_taken_in_again(
    world: _World, tmp_path: Path, names: tuple[str, ...], checking: bool
) -> None:
    """The journal of the ingest is as old as the store: what the library holds whole is written in it, for good."""
    _backed_up(world, tmp_path / "kept")
    world.client.held = True
    _filed(world)
    _restored(world, tmp_path / "kept", *names)

    world.client.checking = checking
    world.sweep()

    assert IngestTracker(tracker_file(tmp_path)).is_ingested(_HASH)


def test_a_copy_over_the_file_in_use_is_told_too(world: _World, tmp_path: Path) -> None:
    """Written over the store rather than put in its place, it keeps the inode: the word it holds is the older one."""
    _backed_up(world, tmp_path / "kept")
    world.sweep()
    world.store.close()
    for suffix in ("-wal", "-shm"):
        (tmp_path / f"acquire.db{suffix}").unlink(missing_ok=True)
    shutil.copyfile(tmp_path / "kept" / "acquire.db", tmp_path / "acquire.db")
    world.store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))

    with pytest.raises(ObligationsUnreadable):
        world.ask(world.disk / "series")


def test_the_permit_of_the_screens_refuses_as_well(world: _World, tmp_path: Path) -> None:
    """The library's deletion reads the store on its own connection, and judges it the same."""
    permit = StrictDeletePermit(tmp_path / "acquire.db", economies={}, awaits_client=True)
    assert permit.may_delete(world.disk / "series") is ALLOW
    _backed_up(world, tmp_path / "kept")
    _restored(world, tmp_path / "kept", "acquire.db")

    with pytest.raises(ObligationsUnreadable):
        permit.may_delete(world.disk / "series")


def test_the_supervisor_asks_the_sweep_of_a_restored_store_at_its_start(
    world: _World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else every deletion would stay refused until the next hour's pass; and a sound store asks nothing."""
    acquire = world.config.acquire.model_copy(update={"db_path": tmp_path / "acquire.db"})
    config = world.config.model_copy(update={"acquire": acquire})
    monkeypatch.setattr(type(config.torrent), "client_off", lambda _self: False)
    assert not awaits_comparison(config)
    _backed_up(world, tmp_path / "kept")

    _restored(world, tmp_path / "kept", "acquire.db")

    assert awaits_comparison(config)


def test_every_deleter_says_whether_it_awaits_the_client() -> None:
    """A builder that says nothing would let a restored store free what it forgot."""
    root = Path(__file__).parents[4] / "personalscraper"
    silent = []
    for source in root.rglob("*.py"):
        text = source.read_text(encoding="utf-8")
        if source.name == "delete_authority.py" or not ("DeletePermit(" in text or "build_delete_authority(" in text):
            continue
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id in {"StrictDeletePermit", "DeleteAuthority", "build_delete_authority"}:
                if "awaits_client" not in {one.arg for one in node.keywords}:
                    silent.append(f"{source.relative_to(root)}:{node.lineno}")
    assert silent == []


class _ArchiveClient:
    """A client holding several releases in archives, none of whose names fits a folder."""

    def __init__(self, releases: int) -> None:
        """Hold them.

        Args:
            releases: How many.
        """
        self.items = [
            TorrentItem(
                hash=f"{number:040x}", name=f"Unknown.Set.{number}", size_bytes=1, progress=1.0, state="uploading"
            )
            for number in range(1, releases + 1)
        ]

    def get_all_hashes(self) -> set[str]:
        """List the hashes.

        Returns:
            Them.
        """
        return {one.hash for one in self.items}

    def get_completed(self) -> list[TorrentItem]:
        """List the torrents.

        Returns:
            Them.
        """
        return self.items

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """List the torrents asked.

        Args:
            hashes: Their hashes.

        Returns:
            Them.
        """
        return [one for one in self.items if one.hash in hashes]

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """List the volumes of one.

        Args:
            info_hash: The torrent.

        Returns:
            Two volumes.
        """
        return [("set.rar", 40_000_000), ("set.r00", 40_000_000)]


def test_releases_in_archives_read_each_folder_once(
    world: _World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A library of production size read once a release in archives is minutes of disk for each of them."""
    folders = {}
    for number in range(3):
        folder = world.disk / "films" / f"Film {number} (2020)"
        folder.mkdir(parents=True)
        (folder / f"Film {number}.mkv").write_bytes(b"")
        (folder / f"Film {number}.nfo").write_text(
            f'<movie><title>Film {number}</title><uniqueid type="tmdb">{number + 1}</uniqueid></movie>'
        )
        folders[folder] = {1}
    read: list[Path] = []
    walked: list[Path] = []
    read_roots, walk = unplaced_obligations.read_nfo_roots, os.walk
    monkeypatch.setattr(unplaced_obligations, "read_nfo_roots", lambda path: read.append(path) or read_roots(path))
    monkeypatch.setattr(os, "walk", lambda path, **kw: walked.append(path) or walk(path, **kw))

    found = place_again(world.store, _ArchiveClient(4), scope=None, library=lambda: folders)

    assert found.whole and found.unsettled == 4
    # Its sheet is read to tell the film's kind, and once more for its ids.
    assert len(read) == 2 * len(folders)
    assert sorted(walked) == sorted(folders)

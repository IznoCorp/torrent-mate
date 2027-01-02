"""What left the disks leaves Plex too: its category folder stays, and Plex is told until it lists it no more."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.app.library import category_folders, plex_gone
from personalscraper.app.library.category_folders import CategoryFolders
from personalscraper.app.library.deletion import TrashKept
from personalscraper.app.library.plex_gone import PlexGone, PlexKeeps
from personalscraper.app.store.plex_gone_repository import PlexGoneRow
from personalscraper.app.store.store import AppStore
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.core.dispatch_marks import PLEX_SCAN_MARK
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.indexer.scanner._exclusions import _should_exclude
from tests.unit.app.library.plex_fakes import FakePlex, FakeTime
from tests.unit.app.library.world import FixtureIndex

_HOUR = 3600.0
_DAY = 24 * _HOUR


@dataclass
class _Shelf:
    """A disk of two categories in one Plex section, its index, its store and its Plex.

    Attributes:
        root: The disk's root.
        index: The library's index.
        store: ``app.db``.
        plex: The Plex server.
        config: The configuration, as far as it is read.
        mounted: Whether the disk answers as mounted.
        now: The time.
    """

    root: Path
    index: FixtureIndex
    store: AppStore
    plex: FakePlex
    config: SimpleNamespace
    mounted: bool = True
    now: list[float] = field(default_factory=lambda: [1_000_000.0])

    def gone(self) -> PlexGone:
        """The service, as the deletion and the hourly job build it."""
        time = FakeTime()
        return PlexGone(
            self.plex,  # type: ignore[arg-type]
            LibraryIndex(self.index.path),
            store=self.store,
            config=self.config,  # type: ignore[arg-type]
            sleep=time.sleep,
            monotonic=time.clock,
            clock=lambda: self.now[0],
        )

    def causes(self) -> dict[str, str | None]:
        """Why Plex still lists each thing written down, by its name."""
        return {row.path.name: row.cause for row in self.store.plex_gone.rows()}


@pytest.fixture
def shelf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Shelf]:
    """The « séries » and « animations » of one disk, one section of Plex; the first holds a show."""
    root = tmp_path / "Disk1" / "medias"
    (root / "series" / "Kept (2001)").mkdir(parents=True)
    (root / "animations").mkdir()
    index = FixtureIndex(tmp_path / "library.db")
    index.conn.execute("UPDATE disk SET mount_path = ? WHERE id = 1", (str(root),))
    index.conn.execute("DELETE FROM disk WHERE id = 2")
    store = AppStore(store_path(tmp_path, StoreName.APP))
    plex = FakePlex({str(root / "series"): "19", str(root / "animations"): "19"})
    plex.extra_locations["19"] = [str(root / "series"), str(root / "animations")]
    names = {"tv_shows": "series", "tv_shows_animation": "animations"}
    config = SimpleNamespace(
        disks=[SimpleNamespace(id="d1", path=root, categories=list(names))],
        category=lambda one: SimpleNamespace(folder_name=names[one]),
        app_db_path=store_path(tmp_path, StoreName.APP),
    )
    made = _Shelf(root, index, store, plex, config)
    for module in (category_folders, plex_gone):
        monkeypatch.setattr(module, "get_disk_status", lambda _disk: SimpleNamespace(is_mounted=made.mounted))
    yield made
    store.close()
    index.conn.close()


def test_the_trash_is_emptied_with_a_category_folder_gone_from_a_disk_that_is_there(shelf: _Shelf) -> None:
    """The emptied category's folder lacked: every later deletion of the section kept its trash, for ever."""
    (shelf.root / "animations").rmdir()
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    gone = shelf.gone()

    gone.owe([folder])
    steps = gone.tell([folder])

    assert steps[folder].trash_kept is None and ("empty_trash", "19") in shelf.plex.calls
    assert (shelf.root / "animations").is_dir()
    assert shelf.store.plex_gone.rows() == []


@pytest.mark.parametrize("disk", ["mounted", "away"])
def test_a_section_s_trash_is_kept_while_its_disk_is_away_whatever_the_index_still_says(
    shelf: _Shelf, disk: str
) -> None:
    """The index's flag lags: a disk unplugged since the last scan leaves its folders, and reads mounted there."""
    shelf.mounted = disk == "mounted"
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    gone = shelf.gone()

    gone.owe([folder])
    steps = gone.tell([folder])

    assert (("empty_trash", "19") in shelf.plex.calls) is (disk == "mounted")
    assert (steps[folder].trash_kept is TrashKept.DISK_UNMOUNTED) is (disk == "away")


@pytest.mark.parametrize("why", ["disk away", "media indexed there", "disk unknown to the index", "not configured"])
def test_a_folder_whose_absence_may_be_a_disk_away_is_never_made(shelf: _Shelf, why: str) -> None:
    """The guard stays: made there, the folder would have the trash emptied of a disk's whole library."""
    (shelf.root / "animations").rmdir()
    if why == "disk away":
        shelf.mounted = False
    elif why == "media indexed there":
        item = shelf.index.item("Held", kind="show", tvdb="5")
        shelf.index.episodes(item, 1, [1], folder="animations/Held/Saison 01")
    elif why == "disk unknown to the index":
        shelf.index.conn.execute("UPDATE disk SET mount_path = '/Volumes/Another'")
    else:
        shelf.config.disks[0].categories.remove("tv_shows_animation")
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    gone = shelf.gone()

    gone.owe([folder])
    gone.tell([folder])

    assert not (shelf.root / "animations").exists()
    assert ("empty_trash", "19") not in shelf.plex.calls
    said = PlexKeeps.DISK_UNMOUNTED if why == "disk away" else PlexKeeps.LOCATION_MISSING
    assert shelf.causes() == {"Gone (2002)": said}


def test_a_disk_root_that_does_not_answer_makes_nothing(shelf: _Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """« No such file » is no proof: only a listing of the root that lacks the folder is one."""
    (shelf.root / "animations").rmdir()
    monkeypatch.setattr("os.listdir", lambda _path: (_ for _ in ()).throw(OSError("I/O error")))
    section = shelf.plex.section_for(shelf.root / "series" / "X")
    assert section is not None

    made = CategoryFolders(shelf.config, LibraryIndex(shelf.index.path)).restore(section)  # type: ignore[arg-type]

    assert made == ()


def test_what_plex_kept_is_told_again_until_it_lists_it_no_more(shelf: _Shelf) -> None:
    """A disk away at the deletion: the medium is owed to Plex, waits longer each time, and leaves by itself."""
    shelf.index.conn.execute(
        "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (3, 'u3', 'Disk3', NULL, 0)"
    )
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    gone = shelf.gone()
    gone.owe([folder])
    gone.tell([folder])
    [row] = shelf.store.plex_gone.rows()
    assert (row.cause, row.attempts, row.next_try) == (PlexKeeps.DISK_UNMOUNTED, 1, shelf.now[0] + _HOUR)

    shelf.plex.calls.clear()
    gone.run()
    assert shelf.plex.calls == []  # its time has not come

    shelf.now[0] += _HOUR
    assert gone.run() == {"plex_told_again": 1, "plex_still_lists": 1}
    [row] = shelf.store.plex_gone.rows()
    assert (row.attempts, row.next_try) == (2, shelf.now[0] + 3 * _HOUR)

    shelf.index.conn.execute("DELETE FROM disk WHERE id = 3")
    shelf.now[0] += 3 * _HOUR
    assert gone.run() == {"plex_told_again": 1, "plex_still_lists": 0}


def test_the_retry_never_ends(shelf: _Shelf) -> None:
    """Plex accepts everything and lists it all the same: it is told once a day, however long."""
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.listed, shelf.plex.trash_keeps = {f"{folder}/S01E01.mkv"}, True
    gone = shelf.gone()
    gone.owe([folder])
    for _ in range(12):
        gone.tell([folder])

    [row] = shelf.store.plex_gone.rows()
    assert (row.cause, row.next_try) == (PlexKeeps.STILL_LISTED, shelf.now[0] + _DAY)


def test_a_plex_that_does_not_answer_is_asked_again(shelf: _Shelf) -> None:
    """Its silence is not « nothing listed »."""
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.answers = False
    gone = shelf.gone()
    gone.owe([folder])
    gone.tell([folder])
    assert shelf.causes() == {"Gone (2002)": PlexKeeps.UNANSWERED}

    shelf.plex.answers = True
    shelf.now[0] += _HOUR
    gone.run()
    assert shelf.causes() == {}


def test_a_deletion_stopped_before_plex_was_told_is_taken_up(shelf: _Shelf) -> None:
    """The process stopped once the folder went: what it wrote down first is told by the next pass."""
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    shelf.gone().owe([folder])

    shelf.now[0] += _HOUR
    shelf.gone().run()

    assert ("empty_trash", "19") in shelf.plex.calls and shelf.causes() == {}


def test_a_medium_filed_again_is_dropped(shelf: _Shelf) -> None:
    """The folder is back: what Plex lists there is the library's, and its section's trash is left alone."""
    folder = shelf.root / "series" / "Kept (2001)"
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    shelf.gone().owe([folder])

    shelf.now[0] += _HOUR
    shelf.gone().run()

    assert shelf.causes() == {} and shelf.plex.calls == []


def test_the_deletions_already_forgotten_are_found_in_the_journal(shelf: _Shelf) -> None:
    """Deleted before anything was written down, and still listed: found by the daily look, then taken out.

    One whose folder is back, one Plex lists no more and an index row's own removal are left alone.
    """
    (shelf.root / "animations").rmdir()
    journal = AppDestructionJournal(shelf.config.app_db_path)
    stuck = shelf.root / "animations" / "Stuck (2003)"
    left = shelf.root / "series" / "Left (2004)"
    for path in (str(stuck), str(left), str(shelf.root / "series" / "Kept (2001)"), "index:media_item/7"):
        journal.record_strict(op="delete", path=path, actor="web:owner", detail=None)
    shelf.plex.listed = {f"{stuck}/S01E01.mkv", f"{shelf.root}/series/Kept (2001)/S01E01.mkv"}

    counts = shelf.gone().run()

    assert counts == {"plex_told_again": 1, "plex_still_lists": 0}
    assert shelf.plex.listed == set() or stuck.name not in str(shelf.plex.listed)
    assert (shelf.root / "animations").is_dir()


def test_the_journal_is_looked_at_once_a_day(shelf: _Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whole the first time, then what it gained since; a Plex that does not answer has it looked at again."""
    asked: list[float] = []

    def since(_db: Path, moment: float) -> dict[Path, float]:
        """Remember what is asked, and answer one deletion."""
        asked.append(moment)
        return {shelf.root / "series" / "Gone (2002)": 1.0}

    monkeypatch.setattr(plex_gone, "folders_deleted_since", since)
    first = shelf.now[0]
    shelf.plex.answers = False
    shelf.gone().run()
    shelf.plex.answers = True
    shelf.gone().run()
    shelf.gone().run()
    shelf.now[0] += _DAY
    shelf.gone().run()

    assert asked == [0.0, 0.0, first - _DAY]


def test_a_store_that_refuses_never_fails_the_deletion(shelf: _Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """The folders are gone: Plex is told all the same."""

    def refuse(*_args: object) -> None:
        """Refuse as a locked store does."""
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(shelf.store.plex_gone, "save", refuse)
    folder = shelf.root / "series" / "Gone (2002)"
    gone = shelf.gone()
    gone.owe([folder])

    assert gone.tell([folder])[folder].trash_emptied


def _old_deletion(shelf: _Shelf) -> Path:
    """A medium deleted before anything was written down, journaled, and still listed by Plex."""
    folder = shelf.root / "series" / "Old (1999)"
    AppDestructionJournal(shelf.config.app_db_path).record_strict(
        op="delete", path=str(folder), actor="web:owner", detail=None
    )
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    return folder


@pytest.mark.parametrize("why", ["disk away", "folder unread", "plex silent"])
def test_what_the_first_look_could_not_read_is_looked_for_again(
    shelf: _Shelf, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    """Noted as done with a disk away, the look never came back to the older deletions (review of 2026-12-29).

    A disk is noted as looked at only once everything deleted from it could be judged; the run counts it.
    """
    folder = _old_deletion(shelf)
    with monkeypatch.context() as broken:
        if why == "disk away":
            shelf.mounted = False
        elif why == "folder unread":
            broken.setattr("os.listdir", lambda _path: (_ for _ in ()).throw(OSError("I/O error")))
        else:
            shelf.plex.answers = False
        assert shelf.gone().run()["plex_disks_unread"] == 1
    assert shelf.causes() == {}

    shelf.mounted = shelf.plex.answers = True
    shelf.now[0] += _HOUR
    counts = shelf.gone().run()

    assert counts == {"plex_told_again": 1, "plex_still_lists": 0}
    assert folder.name not in str(shelf.plex.listed)


def test_a_journal_that_cannot_be_read_is_read_again(shelf: _Shelf) -> None:
    """An unreadable journal answered « nothing deleted », and the look was noted as done."""
    _old_deletion(shelf)
    shelf.store.owed._conn.execute("ALTER TABLE destructive_op RENAME TO away")
    assert shelf.gone().run()["plex_disks_unread"] == 1

    shelf.store.owed._conn.execute("ALTER TABLE away RENAME TO destructive_op")
    shelf.now[0] += _HOUR

    assert shelf.gone().run() == {"plex_told_again": 1, "plex_still_lists": 0}


def test_a_disk_away_holds_back_no_other(shelf: _Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each disk is noted for itself, and one nothing was deleted from has nothing to be read again."""
    other = shelf.root.parent.parent / "Disk2" / "medias"
    shelf.config.disks.append(SimpleNamespace(id="d2", path=other, categories=[]))
    monkeypatch.setattr(
        plex_gone, "get_disk_status", lambda disk: SimpleNamespace(is_mounted=disk.id == "d1" or shelf.mounted)
    )
    shelf.mounted = False
    _old_deletion(shelf)

    assert shelf.gone().run() == {"plex_told_again": 1, "plex_still_lists": 0}

    shelf.now[0] += 2 * _DAY
    AppDestructionJournal(shelf.config.app_db_path).record_strict(
        op="delete", path=str(other / "series" / "Far (2000)"), actor="web:owner", detail=None
    )
    assert shelf.gone().run()["plex_disks_unread"] == 1
    assert shelf.store.owed.looked_at("plex_gone:d1") == shelf.now[0]
    assert shelf.store.owed.looked_at("plex_gone:d2") != shelf.now[0]


def test_a_medium_filed_again_is_dropped_before_its_time(shelf: _Shelf) -> None:
    """Plex told a day apart: the medium filed again meanwhile was counted as still listed until then."""
    folder = shelf.root / "series" / "Kept (2001)"
    shelf.store.plex_gone.save(PlexGoneRow(folder, 1.0, "still_listed", 5, shelf.now[0] + _DAY))

    assert shelf.gone().run() == {"plex_told_again": 0, "plex_still_lists": 0}
    assert shelf.causes() == {}


def _last_of_animations(shelf: _Shelf) -> Path:
    """The last medium of « animations », deleted: its category folder is there, empty, and Plex lists it still."""
    folder = shelf.root / "animations" / "Last (2005)"
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    return folder


def _seen_at_the_scan(shelf: _Shelf, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """What « animations » holds at each reading of the section's scan state."""
    seen: list[list[str]] = []
    asked = shelf.plex.section_refreshing

    def reading(section_key: str) -> bool | None:
        """Look at the folder, then answer."""
        seen.append(os.listdir(shelf.root / "animations"))
        return asked(section_key)

    monkeypatch.setattr(shelf.plex, "section_refreshing", reading)
    return seen


def test_the_last_medium_of_a_category_leaves_plex(shelf: _Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plex takes nothing out of an empty location: it was told every day, and listed it for ever (2026-12-29).

    The folder holds the mark for as long as the scan runs, and nothing after.
    """
    folder = _last_of_animations(shelf)
    shelf.plex._scans["19"] = [True, True, False]
    seen = _seen_at_the_scan(shelf, monkeypatch)
    gone = shelf.gone()

    gone.owe([folder])
    gone.tell([folder])

    assert shelf.plex.listed == set() and shelf.causes() == {}
    assert seen == [[PLEX_SCAN_MARK]] * 3
    assert os.listdir(shelf.root / "animations") == []


@pytest.mark.parametrize(
    "why", ["disk away", "media indexed there", "disk unknown to the index", "index unread", "not configured"]
)
def test_an_empty_folder_that_may_be_a_disk_away_is_never_marked(shelf: _Shelf, why: str) -> None:
    """Marked there, the scan would have Plex forget media that are only out of reach."""
    if why == "disk away":
        shelf.mounted = False
    elif why == "media indexed there":
        item = shelf.index.item("Held", kind="show", tvdb="5")
        shelf.index.episodes(item, 1, [1], folder="animations/Held/Saison 01")
    elif why == "disk unknown to the index":
        shelf.index.conn.execute("UPDATE disk SET mount_path = '/Volumes/Another'")
    elif why == "index unread":
        shelf.index.conn.execute("ALTER TABLE media_file RENAME TO away")
    else:
        shelf.config.disks[0].categories.remove("tv_shows_animation")
    folder = _last_of_animations(shelf)
    gone = shelf.gone()

    gone.owe([folder])
    gone.tell([folder])

    assert os.listdir(shelf.root / "animations") == []
    assert shelf.plex.listed == {f"{folder}/S01E01.mkv"}
    assert set(shelf.causes()) == {"Last (2005)"}


def test_a_category_that_still_holds_media_is_not_marked(shelf: _Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nor is another category of the section, empty and not scanned: Plex keeps protecting it as it does."""
    put: list[Path] = []
    monkeypatch.setattr(Path, "touch", lambda self, *_args, **_kwargs: put.append(self))
    folder = shelf.root / "series" / "Gone (2002)"
    away = f"{shelf.root}/animations/Away (2006)/S01E01.mkv"
    shelf.plex.listed = {f"{folder}/S01E01.mkv", away}

    shelf.gone().tell([folder])

    assert put == [] and shelf.plex.listed == {away}


@pytest.mark.parametrize("states", [[True] * 100, [None]], ids=["still running", "state unread"])
def test_the_mark_stays_while_the_scan_may_be_running_and_the_next_pass_takes_it_out(
    shelf: _Shelf, states: list[bool | None]
) -> None:
    """Taken back under a running scan, the folder would be empty again when Plex reads it."""
    folder = _last_of_animations(shelf)
    shelf.plex._scans["19"] = states
    gone = shelf.gone()
    gone.owe([folder])
    gone.tell([folder])
    mark = shelf.root / "animations" / PLEX_SCAN_MARK
    assert mark.exists()

    shelf.plex._scans.clear()
    shelf.now[0] += _HOUR
    shelf.gone().run()

    assert not mark.exists() and shelf.plex.listed == set()


def test_a_mark_left_behind_is_swept_whatever_is_owed(shelf: _Shelf) -> None:
    """A process killed under the scan: with nothing left to tell, the next pass takes the mark out all the same.

    One just put is another pass's, whose scan runs: it stays.
    """
    mark = shelf.root / "animations" / PLEX_SCAN_MARK
    mark.touch()
    os.utime(mark, (shelf.now[0], shelf.now[0]))

    shelf.gone().run()
    assert mark.exists()

    shelf.now[0] += _HOUR
    shelf.gone().run()
    assert not mark.exists() and shelf.plex.calls == []


@pytest.mark.parametrize("refused", ["touch", "unlink"])
def test_a_disk_that_refuses_the_mark_fails_nothing(
    shelf: _Shelf, monkeypatch: pytest.MonkeyPatch, refused: str
) -> None:
    """Not put, Plex lists the medium still and is told again; not taken back, the next pass sweeps it."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        """Refuse as a disk read only does."""
        raise OSError("read-only file system")

    folder = _last_of_animations(shelf)
    gone = shelf.gone()
    gone.owe([folder])
    monkeypatch.setattr(Path, refused, refuse)
    gone.tell([folder])

    assert shelf.causes() == ({"Last (2005)": PlexKeeps.STILL_LISTED} if refused == "touch" else {})


def test_the_indexer_never_sees_the_mark() -> None:
    """Every walk of the indexer skips what bears a known name."""
    assert _should_exclude(PLEX_SCAN_MARK)


def test_what_falls_due_a_minute_after_the_pass_is_told_by_it(shelf: _Shelf) -> None:
    """Told at 21:56 by the pass of 21:55, it was due at 22:56 and waited for 23:55 (2026-12-29)."""
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.listed, shelf.plex.trash_keeps = {f"{folder}/S01E01.mkv"}, True
    shelf.gone().owe([folder])
    shelf.gone().tell([folder])  # by the deletion, whose hour ends a minute after a pass

    began = shelf.now[0] = shelf.now[0] + _HOUR - 60
    shelf.now[0] += 30  # the pass had other work first
    assert shelf.gone().run(began)["plex_told_again"] == 1

    [row] = shelf.store.plex_gone.rows()
    assert row.next_try == began + 3 * _HOUR


def test_a_deletion_still_telling_plex_is_left_to_it(shelf: _Shelf) -> None:
    """Its row is written before Plex is told: a pass that runs meanwhile does not tell it twice."""
    folder = shelf.root / "series" / "Gone (2002)"
    shelf.plex.listed = {f"{folder}/S01E01.mkv"}
    shelf.gone().owe([folder])

    assert shelf.gone().run()["plex_told_again"] == 0

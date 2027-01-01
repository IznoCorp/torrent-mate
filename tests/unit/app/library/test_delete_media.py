"""Deletion by medium: a medium named by its provider id goes from the disks, the index and Plex (K2-10).

Temporary folders, a temporary index, a fake Plex and a fake deletion authority only.
"""

from __future__ import annotations

import errno
import logging
import os
import shutil
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.errors import AppConflict, AppInternalError, AppNotFound, RefusalCode
from personalscraper.app.library import deleting
from personalscraper.app.library.completeness import CatalogueView
from personalscraper.app.library.deleting import LIBRARY_FOLDER_WAIT_S, LibraryDeletion
from personalscraper.app.library.deletion import DeletionPreview, FollowUps, KeptReason, PlexOutcome, TrashKept
from personalscraper.app.library.identity import ref_key
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import MaintenanceJob, RunKind, RunOptions, RunRequest, RunTrigger
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.delete_permit import ALLOW, PermitDecision, veto
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import _lock as sqlite_lock
from personalscraper.http_v1.models.library import LibraryDeletion as LibraryDeletionBody
from personalscraper.indexer.destructive_journal import INTENT_PREFIX, AppDestructionJournal
from personalscraper.indexer.events import LibraryItemsDeleted
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.indexer.ownership import IndexerOwnershipChecker
from personalscraper.lock import acquire_tunnel_lock, library_folder_lock, release_tunnel_lock, tunnel_locks_dir_for
from tests.unit.app.library.plex_fakes import FakePlex, FakeTime
from tests.unit.app.library.world import FixtureIndex


class _Clock(FakeTime):
    """A fake clock whose sleeping also runs what a test hangs on it: the holder that lets go meanwhile."""

    def __init__(self) -> None:
        """Start at zero, nothing slept, nothing hung."""
        super().__init__()
        self.on_sleep: list[Callable[[], None]] = []

    def sleep(self, seconds: float) -> None:
        """Advance the clock, then run what is hung on it."""
        super().sleep(seconds)
        for hook in list(self.on_sleep):
            hook()


class _Permit:
    """A deletion authority vetoing the paths it is told to keep."""

    def __init__(self) -> None:
        """Keep nothing."""
        self.kept: set[Path] = set()
        self.asked: list[Path] = []

    def may_delete(self, path: Path) -> PermitDecision:
        """Veto a kept path, allow any other."""
        self.asked.append(path)
        return veto("seed obligation") if path in self.kept else ALLOW


def as_read(shelf: Shelf) -> None:
    """The index holds every file of the shelf's disk as it is now, its headers just read: what a keep proves.

    Args:
        shelf: The shelf.
    """
    for file_id, rel_path, name in shelf.index.conn.execute(
        "SELECT f.id, p.rel_path, f.filename FROM media_file f JOIN path p ON p.id = f.path_id"
        " WHERE f.deleted_at IS NULL"
    ).fetchall():
        path = shelf.root / rel_path / name
        if path.is_file():
            held = path.stat()
            shelf.index.conn.execute(
                "UPDATE media_file SET size_bytes = ?, mtime_ns = ?, enriched_at = ? WHERE id = ?",
                (held.st_size, held.st_mtime_ns, int(held.st_ctime) + 60, file_id),
            )
    shelf.index.conn.commit()


@dataclass
class Shelf:
    """Everything one deletion test touches."""

    index: FixtureIndex
    view: CatalogueView
    deletion: LibraryDeletion
    plex: FakePlex
    time: FakeTime
    permit: _Permit
    root: Path
    data_dir: Path
    actor: Actor
    mounts: set[Path]
    bus: EventBus

    def movie(self, title: str, tmdb: str, *, folder: str | None = None, disk: int = 1) -> tuple[int, Path]:
        """A movie row with one file, its folder on disk holding the film and its artwork.

        Args:
            title: The row's title, and its folder's name when *folder* is absent.
            tmdb: Its TMDB id.
            folder: Its folder below the disk's root; ``films/<title>`` when absent.
            disk: The index disk holding it.

        Returns:
            The row id and the folder's path.
        """
        rel = folder or f"films/{title}"
        item = self.index.item(title, tmdb=tmdb)
        self.index.movie_file(item, rel, disk=disk)
        path = self.root / rel
        path.mkdir(parents=True, exist_ok=True)
        for name in ("movie.mkv", "poster.jpg", "fanart.jpg", "clearlogo.png", "movie.nfo"):
            (path / name).write_bytes(b"x")
        return item, path

    def rows(self) -> list[int]:
        """The ids of every ``media_item`` row."""
        return [r[0] for r in self.index.conn.execute("SELECT id FROM media_item ORDER BY id")]

    def journal_details(self) -> list[str]:
        """The ``detail`` of every ``destructive_op`` row of ``app.db``, oldest first."""
        conn = sqlite3.connect(self.data_dir / "app.db")
        try:
            return [str(row[0]) for row in conn.execute("SELECT detail FROM destructive_op ORDER BY id")]
        finally:
            conn.close()

    def journal(self) -> list[tuple[str, str, str]]:
        """Every ``destructive_op`` row of ``app.db``: op, path, actor (none when the journal was never made)."""
        journal = self.data_dir / "app.db"
        if not journal.exists():
            return []
        conn = sqlite3.connect(journal)
        try:
            return conn.execute("SELECT op, path, actor FROM destructive_op ORDER BY id").fetchall()
        finally:
            conn.close()


@pytest.fixture
def shelf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Shelf]:
    """A service over a temporary index whose disk 1 is a temporary folder, with a fake Plex.

    Shaped as on prod: the index's disk root is ``<tmp>/Disk1/medias``, a folder below the
    mount point ``<tmp>/Disk1``; ``os.path.ismount`` answers true for the folders of
    ``Shelf.mounts`` alone (that mount point and the system root).

    Args:
        tmp_path: Pytest's temporary directory.
        monkeypatch: Pytest's patcher, faking the mount points.

    Yields:
        The shelf; its stores are closed after the test.
    """
    root = tmp_path / "Disk1" / "medias"
    root.mkdir(parents=True)
    mounts = {root.parent.resolve(), Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    index = FixtureIndex(tmp_path / "library.db")
    index.conn.execute("UPDATE disk SET mount_path = ? WHERE id = 1", (str(root),))
    index.conn.execute("DELETE FROM disk WHERE id = 2")
    store = CatalogueStore(tmp_path / "acquire.db")
    ownership = IndexerOwnershipChecker(index.path)
    plex = FakePlex({str(root): "1"})
    clock = _Clock()
    permit = _Permit()
    view = CatalogueView(catalogue=store, ownership=ownership)
    bus = EventBus()
    # The application opens ``app.db`` before it serves: a folder deletion refuses while its journal does not answer.
    ensure_app_schema(tmp_path / "app.db")
    deletion = LibraryDeletion(
        index=LibraryIndex(index.path),
        index_db=index.path,
        journal=AppDestructionJournal(tmp_path / "app.db"),
        data_dir=tmp_path,
        bus=bus,
        plex=plex,  # type: ignore[arg-type]
        delete_permit=permit,
        sleep=clock.sleep,
        monotonic=clock.clock,
    )
    actor = Actor.system(InstanceCeiling(forbidden=frozenset(), read_only=False), account_id="owner", name="Owner")
    yield Shelf(index, view, deletion, plex, clock, permit, root, tmp_path, actor, mounts, bus)
    view.close()
    ownership.close()
    store.close()
    index.conn.close()


def test_one_movie_goes_from_the_disk_the_index_and_plex(shelf: Shelf) -> None:
    """Folder and every artwork gone, one journal row with the actor, rows gone, Plex rescanned then cleaned."""
    item, folder = shelf.movie("Movie (2020)", "11")
    _, other = shelf.movie("Other (2019)", "12")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert other.is_dir()
    assert shelf.rows() == [item + 1]
    # The intent, then the act, for the one thing deleted, the folder that names it: the index row's removal
    # is not a third line.
    assert shelf.journal() == [("delete", str(folder), "web:owner")] * 2
    assert shelf.journal_details()[0].startswith(INTENT_PREFIX)
    assert shelf.plex.calls == [
        ("refresh", str(shelf.root / "films")),
        ("scan_state", "1"),
        ("empty_trash", "1"),
        ("clean_bundles", ""),
    ]
    assert report.deleted == 1
    [one] = report.media
    assert (one.folders_deleted, one.folders_vetoed, one.rows_removed) == (1, 0, 1)
    assert one.plex is PlexOutcome.REFRESHED
    assert one.plex_steps is not None and one.plex_steps.section == "1"
    assert shelf.permit.asked == [folder]


def test_the_deletion_is_answered_while_plex_still_scans(shelf: Shelf) -> None:
    """Plex's scan outlives a large copy: the answer says the folders gone, and Plex told apart, all the same."""
    _, folder = shelf.movie("Movie (2020)", "11")
    scans = threading.Event()
    asked = shelf.plex.section_for

    def section_for(path: Path) -> object:
        """Hold Plex's first answer until the test lets it go."""
        assert scans.wait(10)
        return asked(path)

    shelf.plex.section_for = section_for  # type: ignore[method-assign, assignment]
    shelf.deletion._follow_ups = FollowUps()

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert (report.deleted, report.media[0].plex) == (1, PlexOutcome.FOLLOWING)
    assert LibraryDeletionBody.from_deletion(report.media[0]).plex_follows is True
    assert shelf.plex.calls == []
    # Its folder is held no more: the next act on it does not wait for Plex either.
    with library_folder_lock(folder, shelf.data_dir, timeout=0):
        pass
    scans.set()
    shelf.deletion.wait_for_plex()
    assert ("empty_trash", "1") in shelf.plex.calls


def test_what_went_is_written_down_before_plex_is_told_apart(shelf: Shelf) -> None:
    """The process may stop while Plex is told: the retry then finds the folder written down."""
    _, folder = shelf.movie("Movie (2020)", "11")
    store = AppStore(shelf.data_dir / "app.db")
    shelf.deletion._store = store
    let_go = threading.Event()

    def section_for(path: Path) -> object:
        """Hold Plex's first answer until the test lets it go."""
        assert let_go.wait(10)

    shelf.plex.section_for = section_for  # type: ignore[method-assign, assignment]
    shelf.deletion._follow_ups = FollowUps()
    try:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])
        written = [(row.path, row.cause, row.attempts) for row in store.plex_gone.rows()]
    finally:
        let_go.set()
        shelf.deletion.wait_for_plex()
        store.close()

    assert written == [(folder, None, 0)]


def test_a_plex_that_breaks_apart_is_logged_and_stops_nothing(shelf: Shelf) -> None:
    """Nobody is left to hear it: the deletion was answered, and the wait for Plex ends."""
    shelf.movie("Movie (2020)", "11")

    def section_for(path: Path) -> object:
        """Break."""
        raise RuntimeError("Plex broke")

    shelf.plex.section_for = section_for  # type: ignore[method-assign, assignment]
    shelf.deletion._follow_ups = FollowUps()

    assert shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)]).deleted == 1
    shelf.deletion.wait_for_plex()


def test_the_folders_that_went_are_told_and_a_kept_one_is_not(shelf: Shelf) -> None:
    """What waits for a word on a folder hears it was deleted, before Plex; a folder kept tells nothing."""
    _, folder = shelf.movie("Movie (2020)", "11")
    _, owed = shelf.movie("Other (2019)", "12")
    shelf.permit.kept.add(owed)
    told: list[tuple[str, ...]] = []
    shelf.deletion.on_deleted = lambda folders: told.append((*folders, f"plex calls: {len(shelf.plex.calls)}"))

    shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11), MediaRef(tmdb_id=12)])

    assert told == [(str(folder), "plex calls: 0")]


def test_the_last_medium_of_a_category_leaves_its_folder(shelf: Shelf) -> None:
    """The category folder is a location of a Plex section: emptied, it stays, and Plex rescans it."""
    _, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert report.deleted == 1
    assert list(folder.parent.iterdir()) == []
    assert shelf.plex.calls[0] == ("refresh", str(folder.parent))


def test_a_show_folder_goes_whole(shelf: Shelf) -> None:
    """A show's media folder goes with its seasons, its episodes and its season posters."""
    item = shelf.index.item("Show", kind="show", tvdb="77")
    shelf.index.episodes(item, 1, [1, 2], folder="series/Show/Saison 01")
    season = shelf.root / "series" / "Show" / "Saison 01"
    season.mkdir(parents=True)
    (season / "s1e1.mkv").write_bytes(b"x")
    (shelf.root / "series" / "Show" / "season01-poster.jpg").write_bytes(b"x")
    (shelf.root / "series" / "Keep").mkdir()

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tvdb_id=77)])

    assert not (shelf.root / "series" / "Show").exists()
    assert (shelf.root / "series" / "Keep").is_dir()
    assert report.deleted == 1
    assert shelf.index.conn.execute("SELECT COUNT(*) FROM episode").fetchone()[0] == 0


def test_a_vetoed_folder_is_kept_counted_and_not_deleted(shelf: Shelf) -> None:
    """The deletion authority keeps the folder: rows kept, Plex left alone, the medium not counted."""
    item, folder = shelf.movie("Movie (2020)", "11")
    shelf.permit.kept.add(folder)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    assert shelf.journal() == []
    assert shelf.plex.calls == []
    assert report.deleted == 0
    [one] = report.media
    assert (one.folders_deleted, one.folders_vetoed, one.rows_removed, one.plex) == (0, 1, 0, PlexOutcome.NOT_NEEDED)


@pytest.mark.parametrize("shape", ["two-rows", "two-folders"])
def test_an_ambiguous_id_touches_nothing(shelf: Shelf, shape: str) -> None:
    """Two rows, or one row in two folders, hold the id: 409 ``media.ambiguous`` naming it, nothing deleted."""
    item, folder = shelf.movie("Friends", "5")
    if shape == "two-rows":
        shelf.index.item("Friends [UNCUT]", tmdb="5")
    else:
        # Both folders on the disk: one the disk no longer lists is not a folder the deletion removes.
        shelf.index.movie_file(item, "films/Friends [UNCUT]")
        (shelf.root / "films" / "Friends [UNCUT]").mkdir()

    with pytest.raises(AppConflict) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)])

    assert refused.value.code is RefusalCode.MEDIA_AMBIGUOUS
    assert refused.value.params == {"provider": "tmdb", "providerId": "5"}
    assert (folder / "movie.mkv").is_file()
    assert len(shelf.rows()) == (2 if shape == "two-rows" else 1)
    assert shelf.journal() == []
    assert shelf.plex.calls == []


def test_a_tmdb_id_a_show_and_a_film_both_hold_is_ambiguous_and_touches_nothing(shelf: Shelf) -> None:
    """A show and a film hold one TMDB number (two id spaces): 409 ``media.ambiguous``, neither deleted.

    Row 662 (N-6): the wire names no kind, and the film was preferred, so confirming the show's
    deletion deleted the film's folder and left the show.
    """
    show = shelf.index.item("Show", kind="show", tmdb="5")
    shelf.index.episodes(show, 1, [1], folder="series/Show/Saison 01")
    season = shelf.root / "series" / "Show" / "Saison 01"
    season.mkdir(parents=True)
    (season / "s1e1.mkv").write_bytes(b"x")
    film, folder = shelf.movie("Film (2020)", "5")

    with pytest.raises(AppConflict) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)])

    assert refused.value.code is RefusalCode.MEDIA_AMBIGUOUS
    assert refused.value.params == {"provider": "tmdb", "providerId": "5"}
    assert (folder / "movie.mkv").is_file() and (season / "s1e1.mkv").is_file()
    assert shelf.rows() == [show, film]
    assert shelf.journal() == []
    assert shelf.plex.calls == []


def test_every_ref_is_checked_before_anything_goes(shelf: Shelf) -> None:
    """A valid medium then an unknown id: 404 ``media.not_found`` naming it, the valid one untouched."""
    item, folder = shelf.movie("Movie (2020)", "11")

    with pytest.raises(AppNotFound) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11), MediaRef(tvdb_id=404)])

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND
    assert refused.value.params == {"provider": "tvdb", "providerId": "404"}
    assert folder.is_dir()
    assert shelf.rows() == [item]
    assert shelf.journal() == []


def _writer(shelf: Shelf, kind: RunKind = RunKind.PIPELINE) -> RunRequest:
    """A pipeline-lane request the supervisor admitted, its worker this very process: a live writer.

    Args:
        shelf: The shelf, whose data folder holds the environment's ``app.db``.
        kind: What it asks for.

    Returns:
        The request, ``running``.
    """
    asked = (
        MaintenanceJob(action="library-keep-best-copy", dry_run=False) if kind is RunKind.MAINTENANCE else RunOptions()
    )
    request = RunRequest.ask(kind, RunTrigger.WEB, asked, AccountId("account-a"), time.time() - 1)
    request.admit(os.getpid(), time.time())
    store = AppStore(store_path(shelf.data_dir, StoreName.APP))
    try:
        store.runs.insert(request)
    finally:
        store.close()
    return request


def _untouched(shelf: Shelf, item: int, folder: Path) -> None:
    """Assert a refused deletion left the folder, the rows, the journal and Plex as they were.

    Args:
        shelf: The shelf.
        item: The row that stays.
        folder: Its folder, which stays whole.
    """
    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    assert shelf.journal() == []
    assert shelf.plex.calls == []


def test_a_tunnel_filing_another_medium_does_not_refuse_the_deletion(
    shelf: Shelf, caplog: pytest.LogCaptureFixture
) -> None:
    """A tunnel holds its item lock and the folder lock of ANOTHER medium: this one is deleted (F1; was 409)."""
    caplog.set_level(logging.INFO)
    item, folder = shelf.movie("Movie (2020)", "11")
    _, other = shelf.movie("Other (2019)", "12")
    claimed = acquire_tunnel_lock(
        shelf.data_dir / "staging" / "Other (2019)", lambda: False, tunnel_locks_dir_for(shelf.data_dir)
    )
    assert claimed is not None
    try:
        with library_folder_lock(other, shelf.data_dir, timeout=0):
            report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])
    finally:
        release_tunnel_lock(claimed)

    assert report.deleted == 1
    assert not folder.exists()
    assert (other / "movie.mkv").is_file()
    assert shelf.rows() == [item + 1]
    assert "library_folder_waiting" not in caplog.text, "the deletion waited for a folder that was free"


def test_a_tunnel_filing_into_the_folder_is_waited_for_then_the_medium_is_deleted(
    shelf: Shelf, caplog: pytest.LogCaptureFixture
) -> None:
    """The folder's lock is held by a dispatch that ends within the bound: the deletion waits, then deletes."""
    caplog.set_level(logging.INFO)
    item, folder = shelf.movie("Movie (2020)", "11")
    filing = ExitStack()
    filing.enter_context(library_folder_lock(folder, shelf.data_dir, timeout=0))
    # The dispatch ends at the third pause of the deletion.
    shelf.time.on_sleep.append(lambda: filing.close() if len(shelf.time.slept) == 3 else None)  # type: ignore[attr-defined]
    try:
        report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])
    finally:
        filing.close()

    assert report.deleted == 1
    assert not folder.exists()
    assert shelf.rows() == []
    assert 3 <= len(shelf.time.slept) and sum(shelf.time.slept) < LIBRARY_FOLDER_WAIT_S
    assert "library_folder_waiting" in caplog.text


def test_a_folder_still_held_past_the_bound_refuses_and_touches_nothing(shelf: Shelf) -> None:
    """A dispatch holds the folder beyond ``LIBRARY_FOLDER_WAIT_S``: 409 ``library.locked``, nothing deleted."""
    item, folder = shelf.movie("Movie (2020)", "11")
    _, other = shelf.movie("Other (2019)", "12")

    with library_folder_lock(folder, shelf.data_dir, timeout=0):
        with pytest.raises(AppConflict) as refused:
            shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11), MediaRef(tmdb_id=12)])

    assert refused.value.code is RefusalCode.LIBRARY_LOCKED
    assert LIBRARY_FOLDER_WAIT_S <= sum(shelf.time.slept) < LIBRARY_FOLDER_WAIT_S + 1
    assert (folder / "movie.mkv").is_file() and (other / "movie.mkv").is_file()
    assert shelf.rows() == [item, item + 1]
    assert shelf.journal() == []
    assert shelf.plex.calls == []
    # What the refused request took, it gave back: the other medium's folder is free again.
    with library_folder_lock(other, shelf.data_dir, timeout=0):
        pass


@pytest.mark.parametrize("code", [errno.EMFILE, errno.EACCES])
def test_a_folder_lock_that_cannot_be_opened_refuses_and_touches_nothing(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    """The lock file of a folder cannot be opened (EMFILE, EACCES): it never reads free, 409 ``library.locked``."""
    item, folder = shelf.movie("Movie (2020)", "11")
    real = sqlite_lock._try_flock

    def refuse(lock_path: Path, timeout: float) -> int | None:
        if lock_path.parent.name == "library":
            raise OSError(code, os.strerror(code))
        return real(lock_path, timeout)

    monkeypatch.setattr(sqlite_lock, "_try_flock", refuse)

    with pytest.raises(AppConflict) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert refused.value.code is RefusalCode.LIBRARY_LOCKED
    _untouched(shelf, item, folder)


def test_a_folder_held_under_the_index_spelling_is_waited_for(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The index spells the disk through a symlink: a dispatch locking that spelling still refuses the deletion.

    The deletion resolves the folder, so its resolved path is a second lock key: the one the dispatch took is
    the index's, and only locking that spelling too makes the deletion wait for it.
    """
    item, folder = shelf.movie("Movie (2020)", "11")
    link = tmp_path / "link"
    link.symlink_to(shelf.root)
    shelf.index.conn.execute("UPDATE disk SET mount_path = ? WHERE id = 1", (str(link),))
    monkeypatch.setattr(deleting, "LIBRARY_FOLDER_WAIT_S", 1.0)

    with library_folder_lock(link / "films" / "Movie (2020)", shelf.data_dir, timeout=0):
        with pytest.raises(AppConflict) as refused:
            shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert refused.value.code is RefusalCode.LIBRARY_LOCKED
    _untouched(shelf, item, folder)
    shelf.time.slept.clear()
    assert shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)]).deleted == 1
    assert not folder.exists()


def test_the_deletion_holds_its_folders_until_plex_is_told(shelf: Shelf) -> None:
    """While Plex is told, a dispatch asking for the deleted folder still waits; once the request ends it is free."""
    _, folder = shelf.movie("Movie (2020)", "11")
    seen: list[bool] = []

    def probe() -> None:
        try:
            with library_folder_lock(folder, shelf.data_dir, timeout=0):
                seen.append(False)
        except Exception:
            seen.append(True)

    original = shelf.plex.refresh

    def refresh(target: Path) -> bool:
        probe()
        return original(target)

    shelf.plex.refresh = refresh  # type: ignore[method-assign]

    shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert seen == [True]
    with library_folder_lock(folder, shelf.data_dir, timeout=0):
        pass


@pytest.mark.parametrize("kind", [RunKind.PIPELINE, RunKind.RESCRAPE, RunKind.MAINTENANCE])
def test_a_pipeline_lane_request_running_refuses_and_touches_nothing(shelf: Shelf, kind: RunKind) -> None:
    """A run, a rescrape or a maintenance write is admitted: 409 ``library.locked``, nothing deleted, no lock kept."""
    item, folder = shelf.movie("Movie (2020)", "11")
    _writer(shelf, kind)

    with pytest.raises(AppConflict) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert refused.value.code is RefusalCode.LIBRARY_LOCKED
    _untouched(shelf, item, folder)
    assert shelf.time.slept == [], "a writer is refused at once, never waited for"
    with library_folder_lock(folder, shelf.data_dir, timeout=0):
        pass


def test_a_deletion_under_its_own_request_is_not_refused_by_it(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """A maintenance command's own deletion runs under its request: ``PERSONALSCRAPER_RUN_UID`` names it, it deletes."""
    _item, folder = shelf.movie("Movie (2020)", "11")
    request = _writer(shelf, RunKind.MAINTENANCE)
    monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", request.uid)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert report.deleted == 1
    assert not folder.exists()


def test_another_request_is_still_a_writer_under_a_maintenance_command(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The variable names ONE request: another admitted one still refuses the deletion."""
    item, folder = shelf.movie("Movie (2020)", "11")
    own = _writer(shelf, RunKind.MAINTENANCE)
    _writer(shelf, RunKind.PIPELINE)
    monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", own.uid)

    with pytest.raises(AppConflict) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert refused.value.code is RefusalCode.LIBRARY_LOCKED
    _untouched(shelf, item, folder)


@pytest.mark.parametrize("down", ["refresh_ok", "trash_ok", "bundles_ok"])
def test_plex_down_leaves_the_files_gone_and_reports_failed(shelf: Shelf, down: str) -> None:
    """A Plex step fails: the files and rows are gone all the same, the medium deleted, its Plex outcome failed."""
    shelf.plex = FakePlex({str(shelf.root): "1"}, **{down: False})  # type: ignore[arg-type]
    shelf.deletion._plex = shelf.plex  # type: ignore[assignment]
    _, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert shelf.rows() == []
    assert report.deleted == 1
    assert report.media[0].plex is PlexOutcome.FAILED


def test_no_plex_configured_is_reported(shelf: Shelf) -> None:
    """No Plex server: the medium goes, its Plex outcome is « not configured »."""
    shelf.deletion._plex = None
    _, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert report.media[0].plex is PlexOutcome.NOT_CONFIGURED


def test_two_media_in_one_section_ask_plex_once(shelf: Shelf) -> None:
    """Two media of one section: one rescan of their shared parent, one wait, one trash, one bundle clean."""
    shelf.movie("A (2020)", "11")
    shelf.movie("B (2021)", "12")
    shelf.movie("C (2022)", "13")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11), MediaRef(tmdb_id=12)])

    assert report.deleted == 2
    assert shelf.plex.calls == [
        ("refresh", str(shelf.root / "films")),
        ("scan_state", "1"),
        ("empty_trash", "1"),
        ("clean_bundles", ""),
    ]


def test_a_folder_on_an_unmounted_disk_is_kept_and_counted(shelf: Shelf) -> None:
    """The index says the disk is not mounted: no refusal, the folder counted unreachable, the rows kept."""
    shelf.index.conn.execute(
        "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (2, 'u2', 'Disk2', NULL, 0)"
    )
    item = shelf.index.item("Away", tmdb="21")
    shelf.index.movie_file(item, "films/Away", disk=2)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=21)])

    assert shelf.rows() == [item]
    assert report.deleted == 0
    assert (report.media[0].folders_unreachable, report.media[0].plex) == (1, PlexOutcome.NOT_NEEDED)


def test_a_row_without_files_goes_from_the_index(shelf: Shelf) -> None:
    """A row holding no live file: its row goes, Plex is not asked, the medium counted."""
    item = shelf.index.item("Phantom", tmdb="31")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=31)])

    assert shelf.rows() == []
    assert shelf.journal() == [("delete", f"index:media_item/{item}", "web:owner")]
    assert shelf.plex.calls == []
    assert report.deleted == 1


def test_a_medium_named_twice_is_deleted_once(shelf: Shelf) -> None:
    """The same id twice in one request: one deletion, one report."""
    shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11), MediaRef(tmdb_id=11)])

    assert (report.deleted, len(report.media)) == (1, 1)


def test_a_folder_escaping_its_disk_is_never_deleted(shelf: Shelf, tmp_path: Path) -> None:
    """A media folder that is a symlink out of the disk: nothing outside is touched, the folder counted failed."""
    outside = tmp_path / "outside" / "precious"
    outside.mkdir(parents=True)
    (outside / "keep.txt").write_bytes(b"x")
    (shelf.root / "films").mkdir()
    (shelf.root / "films" / "Evil").symlink_to(outside, target_is_directory=True)
    item = shelf.index.item("Evil", tmdb="66")
    shelf.index.movie_file(item, "films/Evil")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=66)])

    assert (outside / "keep.txt").is_file()
    assert shelf.rows() == [item]
    assert (report.deleted, report.media[0].folders_failed) == (0, 1)


def test_under_staging_the_preprod_guard_refuses_a_folder_outside_its_roots(
    shelf: Shelf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preprod's roots do not hold the folder: the guard refuses it, nothing is deleted, the folder counted refused."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    shelf.deletion._config = SimpleNamespace(  # type: ignore[assignment]
        disks=[SimpleNamespace(path=tmp_path / "preprod")],
        paths=SimpleNamespace(staging_dir=tmp_path / "preprod-staging"),
        torrent=SimpleNamespace(clients={}),
    )
    item, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    assert shelf.journal() == []
    assert (report.deleted, report.media[0].folders_failed, report.media[0].folders_refused) == (0, 0, 1)


def test_no_deletion_authority_refuses_and_touches_nothing(shelf: Shelf) -> None:
    """No permit wired: the request is refused before the lock is taken; folder, rows and Plex untouched."""
    item, folder = shelf.movie("Movie (2020)", "11")
    service = LibraryDeletion(
        index=LibraryIndex(shelf.index.path),
        index_db=shelf.index.path,
        journal=AppDestructionJournal(shelf.data_dir / "app.db"),
        data_dir=shelf.data_dir,
        bus=EventBus(),
        plex=shelf.plex,  # type: ignore[arg-type]
    )

    with pytest.raises(AppInternalError) as refused:
        service.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert refused.value.code is RefusalCode.INTERNAL
    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    assert shelf.journal() == []
    assert shelf.plex.calls == []


def test_one_row_named_by_two_ids_is_deleted_once(shelf: Shelf) -> None:
    """One show row named by its TVDB id and its TMDB id: one deletion, one report, the medium deleted."""
    item = shelf.index.item("Show", kind="show", tvdb="77", tmdb="11")
    shelf.index.episodes(item, 1, [1], folder="series/Show/Season 01")
    folder = shelf.root / "series" / "Show"
    (folder / "Season 01").mkdir(parents=True)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tvdb_id=77), MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert shelf.rows() == []
    assert (report.deleted, len(report.media)) == (1, 1)
    assert report.media[0].ref == MediaRef(tvdb_id=77)


def test_another_rows_files_in_the_folder_refuse_and_touch_nothing(shelf: Shelf) -> None:
    """Another row holds live files in the medium's folder: 409 ``media.ambiguous``, nothing deleted."""
    item, folder = shelf.movie("Movie (2020)", "11")
    other = shelf.index.item("Movie (2020) [Extended]", tmdb="12")
    shelf.index.movie_file(other, "films/Movie (2020)/extended")

    with pytest.raises(AppConflict) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert refused.value.code is RefusalCode.MEDIA_AMBIGUOUS
    assert refused.value.params == {"provider": "tmdb", "providerId": "11"}
    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item, other]
    assert shelf.journal() == []
    assert shelf.plex.calls == []


def test_two_unicode_spellings_of_one_folder_delete_it_once(shelf: Shelf) -> None:
    """The index spells the folder NFC and NFD, the disk holds it once: deleted once, rows gone, medium deleted."""
    nfc = unicodedata.normalize("NFC", "Am\u00e9lie (2001)")
    nfd = unicodedata.normalize("NFD", nfc)
    item, folder = shelf.movie(nfc, "11")
    if not (shelf.root / "films" / nfd).is_dir():
        pytest.skip("this filesystem tells NFC and NFD names apart: the two spellings are two folders")
    shelf.index.movie_file(item, f"films/{nfd}")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert shelf.rows() == []
    assert report.deleted == 1
    [one] = report.media
    assert (one.folders_deleted, one.folders_failed, one.rows_removed) == (1, 0, 1)


def test_a_disk_root_that_is_no_mount_point_is_never_deleted_from(shelf: Shelf, tmp_path: Path) -> None:
    """The index says disk 2 is mounted, its root a leftover folder on the system root: kept, failed, rows kept."""
    plain = tmp_path / "Disk2" / "medias"
    folder = plain / "films" / "Away"
    folder.mkdir(parents=True)
    (folder / "movie.mkv").write_bytes(b"x")
    shelf.index.conn.execute(
        "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (2, 'u2', 'Disk2', ?, 1)", (str(plain),)
    )
    item = shelf.index.item("Away", tmdb="21")
    shelf.index.movie_file(item, "films/Away", disk=2)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=21)])

    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    assert shelf.journal() == []
    assert shelf.plex.calls == []
    assert (report.deleted, report.media[0].folders_failed) == (0, 1)


@pytest.mark.parametrize("linked", ["media-folder", "category"])
def test_a_folder_reached_through_a_symlink_on_its_disk_is_never_deleted(shelf: Shelf, linked: str) -> None:
    """The folder, or its category, links to a sibling on the same disk: the sibling intact, failed, rows kept."""
    _, sibling = shelf.movie("Good (2020)", "12")
    if linked == "media-folder":
        (shelf.root / "films" / "Evil").symlink_to(sibling, target_is_directory=True)
        rel = "films/Evil"
    else:
        (shelf.root / "linked").symlink_to(shelf.root / "films", target_is_directory=True)
        rel = "linked/Good (2020)"
    item = shelf.index.item("Evil", tmdb="66")
    shelf.index.movie_file(item, rel)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=66)])

    assert (sibling / "movie.mkv").is_file()
    assert item in shelf.rows()
    assert shelf.journal() == []
    assert (report.deleted, report.media[0].folders_failed) == (0, 1)


def test_a_folder_live_in_the_index_but_absent_from_its_listed_category_is_already_gone(shelf: Shelf) -> None:
    """The category lists, the folder is not in it: already gone, rows removed with their journal line, deleted."""
    item = shelf.index.item("Gone (2020)", tmdb="41")
    shelf.index.movie_file(item, "films/Gone (2020)")
    (shelf.root / "films").mkdir()

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=41)])

    assert shelf.rows() == []
    assert shelf.journal() == [("delete", f"index:media_item/{item}", "web:owner")]
    assert shelf.plex.calls == []
    assert report.deleted == 1
    [one] = report.media
    assert (one.folders_deleted, one.folders_failed, one.rows_removed, one.plex) == (0, 0, 1, PlexOutcome.NOT_NEEDED)


@pytest.mark.parametrize("case", ["disk-off-its-volume", "category-symlink"])
def test_an_absent_folder_is_not_read_gone_off_a_real_media_folder_of_a_mounted_disk(shelf: Shelf, case: str) -> None:
    """Its disk dropped off its volume, or its category a symlink: the absence is not read, failed, rows kept."""
    rel = "films/Gone (2020)"
    (shelf.root / "films").mkdir()
    if case == "disk-off-its-volume":
        shelf.mounts.discard(shelf.root.parent.resolve())
    else:
        elsewhere = shelf.root / "elsewhere"
        elsewhere.mkdir()
        (shelf.root / "linked").symlink_to(elsewhere, target_is_directory=True)
        rel = "linked/Gone (2020)"
    item = shelf.index.item("Gone (2020)", tmdb="43")
    shelf.index.movie_file(item, rel)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=43)])

    assert shelf.rows() == [item]
    assert shelf.journal() == []
    [one] = report.media
    assert (report.deleted, one.folders_failed, one.rows_removed) == (0, 1, 0)


def test_a_folder_absent_under_a_category_that_cannot_be_listed_is_failed(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The category cannot be listed, so absence is not read: failed, rows kept, nothing journaled."""
    item = shelf.index.item("Gone (2020)", tmdb="41")
    shelf.index.movie_file(item, "films/Gone (2020)")
    films = shelf.root / "films"
    films.mkdir()
    real_listdir = os.listdir

    def unlistable(path: object) -> list[str]:
        if Path(str(path)) == films:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real_listdir(path)  # type: ignore[arg-type]

    monkeypatch.setattr(deleting.os, "listdir", unlistable)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=41)])

    assert shelf.rows() == [item]
    assert shelf.journal() == []
    [one] = report.media
    assert (report.deleted, one.folders_failed, one.rows_removed) == (0, 1, 0)


def test_a_folder_its_category_lists_but_that_does_not_resolve_is_failed(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ghost entry: listed by its category in another spelling, yet not resolved: failed, rows kept."""
    item = shelf.index.item("Cafe (2020)", tmdb="42")
    shelf.index.movie_file(item, "films/Cafe (2020)")
    folder = shelf.root / "films" / "CAFE (2020)"
    folder.mkdir(parents=True)
    (folder / "movie.mkv").write_bytes(b"x")
    monkeypatch.setattr(deleting, "deletable_folder", lambda mounted: None)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=42)])

    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    assert shelf.journal() == []
    [one] = report.media
    assert (report.deleted, one.folders_failed, one.rows_removed) == (0, 1, 0)


def test_a_folder_its_category_lists_in_another_normal_form_is_failed(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ghost entry spelled NFD on the disk, NFC in the index, and not resolved: failed, rows kept."""
    indexed = unicodedata.normalize("NFC", "Amélie (2020)")
    on_disk = unicodedata.normalize("NFD", indexed)
    assert on_disk != indexed
    item = shelf.index.item(indexed, tmdb="43")
    shelf.index.movie_file(item, f"films/{indexed}")
    folder = shelf.root / "films" / on_disk
    folder.mkdir(parents=True)
    (folder / "movie.mkv").write_bytes(b"x")
    assert os.listdir(shelf.root / "films") == [on_disk]
    monkeypatch.setattr(deleting, "deletable_folder", lambda mounted: None)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=43)])

    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    assert shelf.journal() == []
    [one] = report.media
    assert (report.deleted, one.folders_failed, one.rows_removed) == (0, 1, 0)


def test_a_folder_removed_part_way_is_journaled_partial_and_kept(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """One file the kernel cannot unlink, the rest gone: intent and partial lines, failed, rows kept."""
    from personalscraper.indexer import deletion as primitive

    item, folder = shelf.movie("Ghost (2020)", "51")
    real_unlink = primitive.os.unlink

    def ghost_unlink(path: str | Path) -> None:
        if str(path).endswith("movie.nfo"):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))
        real_unlink(path)

    monkeypatch.setattr(primitive.os, "unlink", ghost_unlink)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=51)])

    assert not (folder / "movie.mkv").exists() and (folder / "movie.nfo").exists()
    assert shelf.journal() == [("delete", str(folder), "web:owner")] * 2
    assert shelf.rows() == [item]
    [one] = report.media
    assert (report.deleted, one.folders_deleted, one.folders_failed) == (0, 0, 1)


def test_an_index_write_failure_is_reported_and_the_request_goes_on(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first medium's rows fail to go: it is reported not deleted, the second still goes, Plex told of both."""
    from personalscraper.app.library import deleting as service_module

    real = service_module.remove_items
    calls: list[int] = []

    def failing_once(db_path: Path, item_ids: list[int], *, journal: object, actor: str, reason: str) -> int:
        calls.append(item_ids[0])
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(db_path, item_ids, journal=journal, actor=actor, reason=reason)

    monkeypatch.setattr(service_module, "remove_items", failing_once)
    first, a = shelf.movie("A (2020)", "11")
    second, b = shelf.movie("B (2021)", "12")
    shelf.movie("C (2022)", "13")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11), MediaRef(tmdb_id=12)])

    assert not a.exists() and not b.exists()
    assert first in shelf.rows() and second not in shelf.rows()
    assert report.deleted == 2
    one, two = report.media
    assert (one.folders_deleted, one.rows_removed, one.deleted) == (1, 0, True)
    assert (two.folders_deleted, two.rows_removed, two.deleted) == (1, 1, True)
    assert one.plex is PlexOutcome.REFRESHED and two.plex is PlexOutcome.REFRESHED
    assert ("refresh", str(shelf.root / "films")) in shelf.plex.calls


@pytest.mark.parametrize("last_of_its_category", [False, True])
def test_an_index_write_failure_says_gone_and_the_identical_call_retires_the_rows(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, last_of_its_category: bool
) -> None:
    """The folder went but its rows did not: told deleted; the same call again finds it gone and removes them.

    A category folder gone too (deletions removed the ones they emptied) is read as absent from the disk's root.
    """
    from personalscraper.app.library import deleting as service_module

    real = service_module.remove_items
    calls: list[int] = []

    def failing_once(db_path: Path, item_ids: list[int], *, journal: object, actor: str, reason: str) -> int:
        calls.append(item_ids[0])
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(db_path, item_ids, journal=journal, actor=actor, reason=reason)

    monkeypatch.setattr(service_module, "remove_items", failing_once)
    item, folder = shelf.movie("A (2020)", "11")
    others = [] if last_of_its_category else [shelf.movie("B (2021)", "12")[0]]

    first = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists() and shelf.rows() == [item, *others]
    if last_of_its_category:
        (shelf.root / "films").rmdir()
    [one] = first.media
    assert (first.deleted, one.folders_deleted, one.rows_removed, one.folders_failed) == (1, 1, 0, 0)

    second = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert item not in shelf.rows()
    [again] = second.media
    assert (second.deleted, again.folders_deleted, again.rows_removed, again.folders_failed) == (1, 0, 1, 0)


def _sandboxed(shelf: Shelf, monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    """Run the shelf's deletion as a sandbox whose one marked, mounted root is the shelf.

    Args:
        shelf: The shelf whose service is re-configured.
        monkeypatch: The pytest monkeypatch fixture.
        environment: ``staging`` or ``dev``.
    """
    from personalscraper.conf import sandbox_guard
    from personalscraper.conf.environment import Environment

    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    (shelf.root / sandbox_guard.root_marker(Environment(environment))).write_bytes(b"")
    shelf.deletion._config = SimpleNamespace(  # type: ignore[assignment]
        disks=[SimpleNamespace(id="d1", path=shelf.root, categories=[])],
        paths=SimpleNamespace(staging_dir=shelf.root),
        torrent=SimpleNamespace(clients={}),
    )


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_sandbox_tells_its_own_plex_sections_and_never_cleans_the_bundles(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """The preprod and dev delete inside their roots and tell Plex; the server-wide bundle clean is never asked."""
    _sandboxed(shelf, monkeypatch, environment)
    _, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert shelf.rows() == []
    assert report.deleted == 1
    assert [call for call, _ in shelf.plex.calls] == ["refresh", "scan_state", "empty_trash"]
    assert report.media[0].plex is PlexOutcome.REFRESHED
    assert report.media[0].plex_steps is not None and report.media[0].plex_steps.bundles_skipped


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_sandbox_keeps_the_trash_of_a_section_reaching_outside_its_roots(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """A section with a location outside the sandbox's marked roots is prod's too: its trash is never emptied."""
    _sandboxed(shelf, monkeypatch, environment)
    prod_location = shelf.data_dir / "ProdDisk" / "films"
    prod_location.mkdir(parents=True)
    shelf.plex.extra_locations["1"] = [str(prod_location)]
    _, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert ("empty_trash", "1") not in shelf.plex.calls
    assert report.media[0].plex is PlexOutcome.TRASH_KEPT
    assert report.media[0].plex_steps is not None
    assert report.media[0].plex_steps.trash_kept is TrashKept.NOT_OWN_SECTION


def test_a_sandboxed_delete_logs_its_plex_outcome(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The Plex outcome of each deleted medium reaches the log, in a sandbox too.

    It is not on the wire: the log is where an operator reads it.
    """
    _sandboxed(shelf, monkeypatch, "dev")
    item_id, _ = shelf.movie("Movie (2020)", "11")
    caplog.set_level(logging.INFO)

    shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    lines = [
        dict(record.msg)
        for record in caplog.records
        if record.name == "app.library.deleting"
        and isinstance(record.msg, dict)
        and record.msg.get("event") == "app.library.delete_plex"
    ]
    assert [(line["item_id"], line["outcome"]) for line in lines] == [(item_id, "refreshed")]


def test_in_prod_plex_is_told(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """In prod, with no marker anywhere, the deletion asks Plex as before."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    _, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert ("clean_bundles", "") in shelf.plex.calls
    assert report.media[0].plex is PlexOutcome.REFRESHED


def _category_sections(shelf: Shelf) -> FakePlex:
    """Point the service at a Plex whose one section indexes the ``films`` category, as on prod.

    Args:
        shelf: The shelf whose service is re-pointed.

    Returns:
        The fake Plex.
    """
    plex = FakePlex({str(shelf.root / "films"): "1"})
    shelf.plex = plex
    shelf.deletion._plex = plex  # type: ignore[assignment]
    return plex


def test_the_last_medium_of_a_category_section_tells_plex_its_location(shelf: Shelf) -> None:
    """The section indexes the category the deletion emptied: its location rescanned, trash, bundles."""
    plex = _category_sections(shelf)
    _, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert folder.parent.is_dir()
    assert plex.calls == [
        ("refresh", str(shelf.root / "films")),
        ("scan_state", "1"),
        ("empty_trash", "1"),
        ("clean_bundles", ""),
    ]
    [one] = report.media
    assert one.plex is PlexOutcome.REFRESHED


def test_two_deletions_that_empty_a_category_rescan_it_once(shelf: Shelf) -> None:
    """A then B empty one category: it is rescanned once, when both are gone."""
    shelf.movie("A (2020)", "11")
    shelf.movie("B (2021)", "12")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11), MediaRef(tmdb_id=12)])

    assert [call for call in shelf.plex.calls if call[0] == "refresh"] == [("refresh", str(shelf.root / "films"))]
    assert [one.plex for one in report.media] == [PlexOutcome.REFRESHED, PlexOutcome.REFRESHED]


def test_a_disk_the_index_knows_unmounted_keeps_the_plex_trash(shelf: Shelf) -> None:
    """Another disk is unmounted: the medium goes, Plex rescans, its trash is kept for that reason."""
    shelf.index.conn.execute(
        "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (2, 'u2', 'Disk2', NULL, 0)"
    )
    _, folder = shelf.movie("Movie (2020)", "11")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert ("empty_trash", "1") not in shelf.plex.calls
    assert ("clean_bundles", "") in shelf.plex.calls
    [one] = report.media
    assert one.deleted
    assert one.plex is PlexOutcome.TRASH_KEPT
    assert one.plex_steps is not None and one.plex_steps.trash_kept is TrashKept.DISK_UNMOUNTED


def test_one_folder_deleted_and_one_failed_keeps_the_rows_and_tells_plex_of_the_deleted_one(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A medium in two folders, one removal failing: the rows kept, Plex told where the deleted one stood only."""
    from personalscraper.app.library import deleting as service_module
    from personalscraper.app.library.deleting import _DeletionPlan
    from personalscraper.indexer.deletion import DeleteOutcome, DeleteResult

    item, kept = shelf.movie("Movie (2020)", "11", folder="docs/Movie (2020)")
    gone = shelf.root / "films" / "Movie (2020)"
    gone.mkdir(parents=True)
    real = service_module.delete_media_folder

    def failing_on_kept(path: Path, **kwargs: object) -> DeleteResult:
        if path == kept.resolve():
            return DeleteResult(DeleteOutcome.FAILED, error="busy")
        return real(path, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(service_module, "delete_media_folder", failing_on_kept)
    plan = _DeletionPlan(
        ref=MediaRef(tmdb_id=11),
        item_id=item,
        targets=((shelf.root.resolve(), gone.resolve()), (shelf.root.resolve(), kept.resolve())),
        unresolved=0,
        unreachable=0,
        kind="movie",
        ids={},
    )

    report = shelf.deletion._told_plex([shelf.deletion._delete_one(shelf.actor, plan, shelf.permit)])

    assert not gone.exists()
    assert (kept / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    assert [call for call in shelf.plex.calls if call[0] == "refresh"] == [("refresh", str(gone.parent.resolve()))]
    [one] = report.media
    assert (one.folders_deleted, one.folders_failed, one.rows_removed, one.deleted) == (1, 1, 0, False)
    assert one.plex is PlexOutcome.REFRESHED


def test_a_deletion_that_removed_something_is_announced_and_a_kept_one_is_not(shelf: Shelf) -> None:
    """``LibraryItemsDeleted`` once per order that removed a folder or a row; a vetoed order says nothing."""
    shelf.movie("Movie (2020)", "11")
    _, kept = shelf.movie("Kept (2019)", "12")
    shelf.permit.kept.add(kept)
    said: list[LibraryItemsDeleted] = []
    shelf.bus.subscribe(LibraryItemsDeleted, said.append)

    shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])
    shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=12)])

    assert [one.media_count for one in said] == [1]


# ── Row 718: a folder the sandbox guard refuses is kept for its own reason, never counted failed ──


def _tree(root: Path) -> dict[str, bytes | None]:
    """Every entry under *root*, byte for byte: a file's bytes, ``None`` for a directory.

    Args:
        root: The folder read.

    Returns:
        ``{path below root: bytes or None}``.
    """
    return {
        str(path.relative_to(root)): None if path.is_dir() else path.read_bytes() for path in sorted(root.rglob("*"))
    }


def _sandboxed_elsewhere(shelf: Shelf, monkeypatch: pytest.MonkeyPatch, environment: str) -> Path:
    """Run the shelf's deletion as a sandbox whose one marked, mounted root is NOT the shelf's disk.

    The shelf's disk then stands for prod's copied library: its folders lie outside every root
    of the sandbox, and hold no marker of its own.

    Args:
        shelf: The shelf whose service is re-configured.
        monkeypatch: The pytest monkeypatch fixture.
        environment: ``staging`` or ``dev``.

    Returns:
        The sandbox's own root.
    """
    from personalscraper.conf import sandbox_guard
    from personalscraper.conf.environment import Environment

    own = shelf.data_dir / "SandboxDisk"
    own.mkdir()
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    (own / sandbox_guard.root_marker(Environment(environment))).write_bytes(b"")
    shelf.deletion._config = SimpleNamespace(  # type: ignore[assignment]
        disks=[SimpleNamespace(path=own)],
        paths=SimpleNamespace(staging_dir=own),
        torrent=SimpleNamespace(clients={}),
    )
    return own


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_folder_inside_the_sandbox_roots_goes_its_rows_retired_and_journaled(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """Inside the sandbox's own marked root: the folder goes, its rows are retired, the journal says it."""
    _sandboxed(shelf, monkeypatch, environment)
    item, folder = shelf.movie("Invented Film (2031)", "9101")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=9101)])

    assert not folder.exists()
    assert item not in shelf.rows()
    assert shelf.journal() == [("delete", str(folder.resolve()), "web:owner")] * 2
    [one] = report.media
    assert (report.deleted, one.folders_deleted, one.folders_failed, one.folders_refused) == (1, 1, 0, 0)
    assert one.kept_reason is None


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_folder_outside_the_sandbox_roots_is_kept_for_its_own_reason_and_untouched(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """Outside every root: refused WITH its reason, counted apart from failed; no byte, row or journal line moves."""
    from personalscraper.app.library.deletion import KeptReason
    from personalscraper.http_v1.models.library import LibraryDeletion as WireDeletion

    _sandboxed_elsewhere(shelf, monkeypatch, environment)
    item, folder = shelf.movie("Invented Film (2031)", "9101")
    other, _ = shelf.movie("Another Invented Film (2032)", "9102")
    before = _tree(shelf.data_dir / "Disk1")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=9101)])

    assert _tree(shelf.data_dir / "Disk1") == before
    assert (folder / "movie.mkv").read_bytes() == b"x"
    assert shelf.rows() == [item, other]
    assert shelf.journal() == []
    assert shelf.plex.calls == []
    [one] = report.media
    assert (report.deleted, one.folders_deleted, one.folders_failed, one.folders_refused) == (0, 0, 0, 1)
    assert one.kept_reason is KeptReason.OUTSIDE_SANDBOX
    wire = WireDeletion.from_deletion(one).model_dump(by_alias=True, mode="json")
    assert (wire["outcome"], wire["reason"], wire["owedUntil"]) == ("kept", "outside_sandbox", None)


def test_an_os_error_on_the_removal_inside_the_roots_still_reads_failed(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kernel refuses the removal inside the sandbox's root: failed, never the sandbox's reason; rows kept."""
    from personalscraper.app.library.deletion import KeptReason
    from personalscraper.indexer import deletion as primitive

    _sandboxed(shelf, monkeypatch, "staging")
    item, folder = shelf.movie("Invented Film (2031)", "9101")

    def refusing(path: Path, **_kwargs: object) -> None:
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(primitive, "_scandir_rmtree", refusing)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=9101)])

    assert (folder / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    [one] = report.media
    assert (report.deleted, one.folders_failed, one.folders_refused) == (0, 1, 0)
    assert one.kept_reason is KeptReason.FAILED


def _mixed(shelf: Shelf) -> tuple[int, Path, Path, object]:
    """A medium in two folders: the first inside the sandbox's root (the shelf), the second on a disk outside it.

    Args:
        shelf: The shelf, sandboxed on its own root.

    Returns:
        The row, the folder inside, the folder outside, and the plan deleting both, the inside one first.
    """
    from personalscraper.app.library.deleting import _DeletionPlan

    item, inside = shelf.movie("Invented Film (2031)", "9101")
    elsewhere = shelf.data_dir / "CopiedDisk"
    outside = elsewhere / "films" / "Invented Film (2031)"
    outside.mkdir(parents=True)
    (outside / "movie.mkv").write_bytes(b"y")
    plan = _DeletionPlan(
        ref=MediaRef(tmdb_id=9101),
        item_id=item,
        targets=((shelf.root.resolve(), inside.resolve()), (elsewhere.resolve(), outside.resolve())),
        unresolved=0,
        unreachable=0,
        kind="movie",
        ids={},
    )
    return item, inside, outside, plan


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_medium_with_one_folder_outside_the_roots_keeps_every_folder(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """One folder inside the roots, one outside: neither is removed, nothing journaled, rows live, its own reason."""
    from personalscraper.app.library.deletion import KeptReason

    _sandboxed(shelf, monkeypatch, environment)
    item, inside, outside, plan = _mixed(shelf)
    before = (_tree(inside), _tree(outside))

    report = shelf.deletion._told_plex([shelf.deletion._delete_one(shelf.actor, plan, shelf.permit)])

    assert (_tree(inside), _tree(outside)) == before
    assert shelf.journal() == []
    assert shelf.rows() == [item]
    [one] = report.media
    assert (one.folders_deleted, one.folders_failed, one.folders_refused, one.deleted) == (0, 0, 1, False)
    assert one.kept_reason is KeptReason.OUTSIDE_SANDBOX


def test_a_folder_the_sandbox_cannot_judge_keeps_every_folder_as_failed(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ``OSError`` reading a folder's real path is no pass: nothing removed, the medium failed, never refused."""
    from personalscraper.app.library import deleting as service_module
    from personalscraper.app.library.deletion import KeptReason

    _sandboxed(shelf, monkeypatch, "staging")
    item, inside, outside, plan = _mixed(shelf)
    before = (_tree(inside), _tree(outside))

    def unreadable(config: object, path: Path) -> None:
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(service_module, "assert_within_sandbox", unreadable)

    report = shelf.deletion._told_plex([shelf.deletion._delete_one(shelf.actor, plan, shelf.permit)])

    assert (_tree(inside), _tree(outside)) == before
    assert shelf.journal() == []
    assert shelf.rows() == [item]
    [one] = report.media
    assert (one.folders_deleted, one.folders_failed, one.folders_refused) == (0, 2, 0)
    assert one.kept_reason is KeptReason.FAILED


def test_a_sandbox_without_its_config_keeps_every_folder(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sandbox that does not know its roots refuses before any folder goes: nothing removed, rows live."""
    _sandboxed(shelf, monkeypatch, "staging")
    item, inside, outside, plan = _mixed(shelf)
    before = (_tree(inside), _tree(outside))
    shelf.deletion._config = None

    report = shelf.deletion._told_plex([shelf.deletion._delete_one(shelf.actor, plan, shelf.permit)])

    assert (_tree(inside), _tree(outside)) == before
    assert shelf.journal() == []
    assert shelf.rows() == [item]
    [one] = report.media
    assert (one.folders_deleted, one.folders_refused) == (0, 2)


def test_a_guard_refusal_after_a_folder_went_reads_failed(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
    """The kernel's own guard refuses a folder after another went (a link moved): failed, never « nothing tried »."""
    from personalscraper.app.library import deleting as service_module
    from personalscraper.app.library.deleting import _DeletionPlan
    from personalscraper.app.library.deletion import KeptReason
    from personalscraper.conf.sandbox_guard import SandboxGuardError
    from personalscraper.indexer.deletion import DeleteOutcome, DeleteResult

    item, refused = shelf.movie("Invented Film (2031)", "9101", folder="docs/Invented Film (2031)")
    went = shelf.root / "films" / "Invented Film (2031)"
    went.mkdir(parents=True)

    def guarded(path: Path, **_kwargs: object) -> DeleteResult:
        if path == refused.resolve():
            raise SandboxGuardError(f"{path} is outside every sandbox root")
        return DeleteResult(DeleteOutcome.DELETED, deleted_count=1)

    monkeypatch.setattr(service_module, "delete_media_folder", guarded)
    plan = _DeletionPlan(
        ref=MediaRef(tmdb_id=9101),
        item_id=item,
        targets=((shelf.root.resolve(), went.resolve()), (shelf.root.resolve(), refused.resolve())),
        unresolved=0,
        unreachable=0,
        kind="movie",
        ids={},
    )

    report = shelf.deletion._told_plex([shelf.deletion._delete_one(shelf.actor, plan, shelf.permit)])

    assert shelf.rows() == [item]
    [one] = report.media
    assert (one.folders_deleted, one.folders_failed, one.folders_refused, one.deleted) == (1, 1, 0, False)
    assert one.kept_reason is KeptReason.FAILED


@pytest.mark.parametrize(
    ("failed", "reason"),
    [(0, "outside_sandbox"), (1, "failed")],
    ids=["refused alone", "refused beside failed"],
)
def test_a_refused_folder_keeps_the_medium_and_a_failed_one_outranks_it(failed: int, reason: str) -> None:
    """A refused folder is a kept folder, whatever else went; a folder that failed beside it names the medium failed."""
    from personalscraper.app.library.deletion import KeptReason, MediaDeletion

    medium = MediaDeletion(
        ref=MediaRef(tmdb_id=9101),
        folders_deleted=1,
        folders_vetoed=0,
        folders_failed=failed,
        folders_unreachable=0,
        rows_removed=1,
        plex=PlexOutcome.REFRESHED,
        folders_refused=1,
    )

    assert medium.deleted is False
    assert medium.kept_reason is KeptReason(reason)


@pytest.mark.parametrize(
    ("tracker", "unrecorded", "unplaced", "reason"),
    [
        (None, True, False, "seed_state_unrecorded"),
        (None, True, True, "seed_filing_unknown"),
        (None, False, False, "seed_owed"),
        ("tracker-bare", True, True, "seed_rules_unwritten"),
    ],
    ids=[
        "every vetoed folder unrecorded",
        "every one may hold a lost torrent",
        "a debt known on one folder",
        "rules unwritten speak first",
    ],
)
def test_a_seeding_state_recorded_nowhere_names_the_medium_only_when_no_debt_is_known(
    tracker: str | None, unrecorded: bool, unplaced: bool, reason: str
) -> None:
    """Row 873: ``seed_state_unrecorded`` when every vetoed folder's state is unrecorded; a known debt speaks first."""
    from personalscraper.app.library.deletion import KeptReason, MediaDeletion

    medium = MediaDeletion(
        ref=MediaRef(tmdb_id=9102),
        folders_deleted=0,
        folders_vetoed=1,
        folders_failed=0,
        folders_unreachable=0,
        rows_removed=0,
        plex=PlexOutcome.REFRESHED,
        rules_unwritten_tracker=tracker,
        state_unrecorded=unrecorded,
        filing_unknown=unplaced,
    )

    assert medium.kept_reason is KeptReason(reason)


def _outbox(shelf: Shelf, status: str = "pending") -> int:
    """How many index events of ``library.db`` stand in *status*, read on its own connection.

    Args:
        shelf: The shelf.
        status: The outbox status counted.

    Returns:
        The count.
    """
    conn = sqlite3.connect(shelf.index.path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM index_outbox WHERE status = ?", (status,)).fetchone()[0])
    finally:
        conn.close()


def test_a_web_deletion_drains_the_event_it_published(shelf: Shelf, caplog: pytest.LogCaptureFixture) -> None:
    """Row 885: the folder's deletion event is applied by the deletion itself, on the real ``library.db`` file.

    The System page counted it one index write waiting until the next pass that drains, up to a week.
    """
    caplog.set_level(logging.INFO)
    shelf.movie("Drained (2031)", "71")

    shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=71)])

    assert (_outbox(shelf, "pending"), _outbox(shelf, "failed"), _outbox(shelf, "done")) == (0, 0, 1)
    assert "app.library.delete_outbox_drained" in caplog.text


def test_a_folder_removed_part_way_has_its_gone_files_retired_at_once(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 885: a partial removal keeps its rows; the files that left the disk are retired by its drained event."""
    from personalscraper.indexer import deletion as primitive

    item, _folder = shelf.movie("Halfway (2031)", "72")
    real_unlink = primitive.os.unlink

    def ghost_unlink(path: str | Path) -> None:
        if str(path).endswith("movie.nfo"):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))
        real_unlink(path)

    monkeypatch.setattr(primitive.os, "unlink", ghost_unlink)

    shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=72)])

    assert shelf.rows() == [item]
    live = shelf.index.conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0]
    assert (live, _outbox(shelf)) == (0, 0)


def test_a_drain_that_fails_leaves_the_answer_and_the_event_counted(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Row 885: the drain raising changes nothing of the deletion's answer; its event stays, read « to clean »."""
    from personalscraper.app.system.reads import IndexState, _counted

    caplog.set_level(logging.WARNING)
    item, folder = shelf.movie("Undrained (2031)", "73")

    def broken(db_path: Path, config: object = None) -> int:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(deleting, "drain_library", broken)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=73)])

    assert not folder.exists() and item not in shelf.rows()
    [one] = report.media
    assert (report.deleted, one.folders_deleted, one.rows_removed, one.plex) == (1, 1, 1, PlexOutcome.REFRESHED)
    assert "app.library.delete_outbox_drain_failed" in caplog.text
    with LibraryIndex(shelf.index.path).reader() as reader:
        pending = reader.index_figures().outbox_pending
    assert (pending, _counted("outbox", pending).state) == (1, IndexState.TO_CLEAN)


# A medium in several folders: all of it or none of it (rows 750, 840), and the verdict before the act.


def _two_folders(shelf: Shelf) -> tuple[int, Path, Path]:
    """One row whose live files sit in two media folders, both on disk.

    Args:
        shelf: The test's shelf.

    Returns:
        The row id and the two folders.
    """
    item, first = shelf.movie("Friends", "5")
    shelf.index.movie_file(item, "films/Friends [UNCUT]")
    second = shelf.root / "films" / "Friends [UNCUT]"
    second.mkdir()
    (second / "uncut.mkv").write_bytes(b"x")
    return item, first, second


def test_a_medium_in_two_folders_goes_whole_when_the_request_names_their_count(shelf: Shelf) -> None:
    """One row in two folders, the request saying it knows both: both folders and the row go (row 750)."""
    item, first, second = _two_folders(shelf)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)], known_folders={("tmdb", "5"): 2})

    assert not first.exists() and not second.exists()
    assert item not in shelf.rows()
    [one] = report.media
    assert (one.deleted, one.folders_deleted) == (True, 2)


@pytest.mark.parametrize("known", [None, {("tmdb", "5"): 1}, {("tmdb", "5"): 3}])
def test_a_medium_in_two_folders_stays_ambiguous_for_a_request_that_does_not_know_them(
    shelf: Shelf, known: dict[tuple[str, str], int] | None
) -> None:
    """No count, or another count than the folders the deletion would remove: refused, nothing deleted (O-5 B)."""
    _item, first, second = _two_folders(shelf)

    with pytest.raises(AppConflict) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)], known_folders=known)

    assert refused.value.code is RefusalCode.MEDIA_AMBIGUOUS
    assert (first / "movie.mkv").is_file() and (second / "uncut.mkv").is_file()


def _told(preview: DeletionPreview) -> dict[tuple[str, str], int]:
    """The folder count a client sends after a preview: the folders it listed, when more than one.

    Args:
        preview: One medium's preview.

    Returns:
        The ``known_folders`` of the deletion that follows the preview.
    """
    provider, provider_id = ref_key(preview.ref)
    return {(provider.value, provider_id): len(preview.folders)} if len(preview.folders) > 1 else {}


def test_a_medium_whose_second_folder_left_the_disk_goes_as_its_preview_said(shelf: Shelf) -> None:
    """The index holds two folders, the disk lists one: the preview says « deletes », and the deletion deletes.

    The count asked of the request was the index's (two) while the preview listed the one folder
    still there, so the dialog offered a deletion the server then refused ``media.ambiguous``.
    """
    item, first, second = _two_folders(shelf)
    shutil.rmtree(second)
    [preview] = shelf.deletion.preview_deletion(shelf.actor, [MediaRef(tmdb_id=5)])
    assert (preview.verdict, preview.folders, preview.folders_gone) == ("deletes", ("films/Friends",), 1)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)], known_folders=_told(preview))

    assert not first.exists()
    assert item not in shelf.rows()
    [one] = report.media
    assert (one.deleted, one.folders_deleted) == (True, 1)


def test_a_medium_in_three_folders_one_gone_goes_for_the_count_its_preview_listed(shelf: Shelf) -> None:
    """Three folders in the index, two on the disk: the count that deletes is the two the preview listed."""
    item, first, second = _two_folders(shelf)
    shelf.index.movie_file(item, "films/Friends [LOST]")
    [preview] = shelf.deletion.preview_deletion(shelf.actor, [MediaRef(tmdb_id=5)])
    assert (preview.verdict, len(preview.folders), preview.folders_gone) == ("deletes", 2, 1)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)], known_folders=_told(preview))

    assert not first.exists() and not second.exists()
    assert item not in shelf.rows()
    assert report.media[0].folders_deleted == 2


def test_a_medium_with_a_folder_on_an_unmounted_disk_is_kept_as_its_preview_said(shelf: Shelf) -> None:
    """One folder here, one on a disk that is not mounted: the preview says « keeps », the deletion keeps whole.

    The deletion refused the whole request ``media.ambiguous`` for a medium its preview had answered
    « kept », since the one folder listed asks no count of the client.
    """
    shelf.index.conn.execute(
        "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (2, 'u2', 'Disk2', NULL, 0)"
    )
    item, first = shelf.movie("Friends", "5")
    shelf.index.movie_file(item, "films/Friends [UNCUT]", disk=2)
    [preview] = shelf.deletion.preview_deletion(shelf.actor, [MediaRef(tmdb_id=5)])
    assert (preview.verdict, preview.folders) == ("keeps", ("films/Friends",))

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)], known_folders=_told(preview))

    assert (first / "movie.mkv").is_file()
    assert shelf.rows() == [item]
    [one] = report.media
    assert (one.deleted, one.folders_deleted, one.folders_unreachable) == (False, 0, 1)


def test_two_rows_holding_one_id_stay_ambiguous_whatever_the_request_knows(shelf: Shelf) -> None:
    """Two index rows under one id are two media: no count makes them one deletion."""
    _item, folder = shelf.movie("Friends", "5")
    shelf.index.item("Friends [UNCUT]", tmdb="5")

    with pytest.raises(AppConflict) as refused:
        shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)], known_folders={("tmdb", "5"): 2})

    assert refused.value.code is RefusalCode.MEDIA_AMBIGUOUS
    assert (folder / "movie.mkv").is_file()


def test_one_vetoed_folder_keeps_every_folder_of_its_medium(shelf: Shelf) -> None:
    """A medium in two folders, one owed to a tracker: neither goes, and the answer « kept » is true (row 840).

    The allowed folder was deleted and the medium answered « kept, seed owed »: a folder had gone
    under an answer saying nothing had.
    """
    item, first, second = _two_folders(shelf)
    shelf.permit.kept.add(second)

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)], known_folders={("tmdb", "5"): 2})

    assert (first / "movie.mkv").is_file() and (second / "uncut.mkv").is_file()
    assert shelf.rows() == [item]
    assert shelf.journal() == []
    [one] = report.media
    assert (one.deleted, one.folders_deleted, one.folders_vetoed) == (False, 0, 1)


def test_the_preview_says_what_a_deletion_would_do_and_touches_nothing(shelf: Shelf) -> None:
    """Each medium's verdict is the permit's own, read without deleting: goes, kept and why, or refused."""
    _free, free_folder = shelf.movie("Free (2020)", "11")
    _owed, owed_folder = shelf.movie("Owed (2021)", "12")
    shelf.permit.kept.add(owed_folder)
    _item, first, second = _two_folders(shelf)
    shelf.index.item("Twice", tmdb="7")
    shelf.index.item("Twice again", tmdb="7")
    gone = shelf.index.item("Gone (2020)", tmdb="41")
    shelf.index.movie_file(gone, "films/Gone (2020)")
    asked = [MediaRef(tmdb_id=number) for number in (11, 12, 5, 7, 99, 41)]

    previews = shelf.deletion.preview_deletion(shelf.actor, asked)

    read = [(one.verdict, one.reason, one.folders, one.folders_gone) for one in previews]
    assert read == [
        ("deletes", None, ("films/Free (2020)",), 0),
        ("keeps", "seed_owed", ("films/Owed (2021)",), 0),
        ("deletes", None, ("films/Friends", "films/Friends [UNCUT]"), 0),
        ("refused", "media.ambiguous", (), 0),
        ("refused", "media.not_found", (), 0),
        ("deletes", None, (), 1),
    ]
    assert free_folder.is_dir() and owed_folder.is_dir() and first.is_dir() and second.is_dir()
    assert shelf.journal() == []
    assert len(shelf.rows()) == 6


def test_the_preview_of_unreadable_obligations_refuses_the_medium(shelf: Shelf) -> None:
    """A permit that cannot read the seed obligations gives no verdict: the preview says so, per medium."""
    _item, _folder = shelf.movie("Movie (2020)", "11")

    def unreadable(path: Path) -> PermitDecision:
        raise RuntimeError("acquire.db is locked")

    shelf.permit.may_delete = unreadable  # type: ignore[method-assign]

    [one] = shelf.deletion.preview_deletion(shelf.actor, [MediaRef(tmdb_id=11)])

    assert (one.verdict, one.reason) == ("refused", "library.obligations_unreadable")


# ---------------------------------------------------------------------------
# A folder whose NFO names another medium: never taken, whatever the index says
# ---------------------------------------------------------------------------


def _nfo(folder: Path, *ids: tuple[str, str], name: str | None = None) -> None:
    """Write a film's NFO naming these ids.

    Args:
        folder: The film's folder.
        *ids: ``(provider, id)`` pairs.
        name: The file's name; the folder's, as the scraper writes it, when absent.
    """
    uniqueids = "".join(f'<uniqueid type="{provider}">{value}</uniqueid>' for provider, value in ids)
    (folder / (name or f"{folder.name}.nfo")).write_text(f"<movie><title>Film</title>{uniqueids}</movie>")


@pytest.mark.parametrize("name", [None, "movie.nfo", "Friends.mkv.nfo"])
def test_a_folder_corrected_by_hand_is_not_taken_with_its_first_medium(shelf: Shelf, name: str | None) -> None:
    """Two folders under one id, one of them renamed another medium in its NFO: it stays, the other goes, both said.

    Killed by: believing the index, which files the corrected folder under the medium deleted until the next indexing.
    """
    item, first, corrected = _two_folders(shelf)
    _nfo(first, ("tmdb", "5"))
    _nfo(corrected, ("tmdb", "77"), name=name)
    ref = MediaRef(tmdb_id=5)

    [preview] = shelf.deletion.preview_deletion(shelf.actor, [ref])
    report = shelf.deletion.delete_media(shelf.actor, [ref], known_folders=_told(preview))

    assert (corrected / "uncut.mkv").is_file()
    assert not first.exists()
    assert (preview.verdict, preview.folders, preview.folders_of_another) == (
        "deletes",
        ("films/Friends",),
        ("films/Friends [UNCUT]",),
    )
    [one] = report.media
    assert (one.deleted, one.folders_deleted, one.kept_reason) == (True, 1, None)
    wire = LibraryDeletionBody.from_deletion(one).model_dump(by_alias=True)
    assert (wire["outcome"], wire["foldersOfAnotherMedium"]) == ("deleted", ["films/Friends [UNCUT]"])
    assert item not in shelf.rows()
    assert {path for _op, path, _actor in shelf.journal()} == {str(first)}


def test_a_medium_whose_only_folder_names_another_is_kept_and_says_why(shelf: Shelf) -> None:
    """The one folder of the medium was corrected: nothing goes, the row stays, the reason is its own.

    Killed by: removing the row of a medium none of whose folders went.
    """
    item, folder = shelf.movie("Film (2020)", "11")
    _nfo(folder, ("tmdb", "12"))
    _, other = shelf.movie("Other (2019)", "13")
    refs = [MediaRef(tmdb_id=11), MediaRef(tmdb_id=13)]

    [preview, _other] = shelf.deletion.preview_deletion(shelf.actor, refs)
    report = shelf.deletion.delete_media(shelf.actor, refs)

    assert (folder / "movie.mkv").is_file()
    assert not other.exists()
    assert (preview.verdict, preview.reason) == ("keeps", "another_medium")
    kept, gone = report.media
    assert (kept.deleted, kept.kept_reason, kept.folders_of_another) == (
        False,
        KeptReason.ANOTHER_MEDIUM,
        ("films/Film (2020)",),
    )
    assert gone.deleted
    assert shelf.rows() == [item]


def test_the_nfo_is_read_when_the_folder_is_about_to_go(shelf: Shelf) -> None:
    """The NFO is corrected after the dialog and while the deletion waits for the folder: the folder stays.

    Killed by: reading the NFO with the plan, before the folder locks.
    """
    item, folder = shelf.movie("Film (2020)", "11")
    _nfo(folder, ("tmdb", "11"))
    with ExitStack() as held:
        held.enter_context(library_folder_lock(folder, shelf.data_dir, timeout=0))

        def let_go() -> None:
            """Correct the NFO, then give the folder back."""
            _nfo(folder, ("tmdb", "12"))
            held.close()

        shelf.time.on_sleep.append(let_go)  # type: ignore[attr-defined]
        report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert (folder / "movie.mkv").is_file()
    assert report.media[0].kept_reason is KeptReason.ANOTHER_MEDIUM
    assert shelf.rows() == [item]


@pytest.mark.parametrize(
    "ids",
    [
        pytest.param([("tmdb", "11")], id="agrees"),
        pytest.param([("tmdb", "011")], id="agrees-written-otherwise"),
        pytest.param([("imdb", "tt0000012")], id="no-provider-in-common"),
        pytest.param([("tmdb", "0"), ("imdb", "tt0000012")], id="a-placeholder"),
        pytest.param([], id="names-nothing"),
        pytest.param(None, id="unreadable"),
    ],
)
def test_a_nfo_that_contradicts_nothing_changes_nothing(shelf: Shelf, ids: list[tuple[str, str]] | None) -> None:
    """No contradiction on a shared provider: the folder goes as it always did."""
    _, folder = shelf.movie("Film (2020)", "11")
    if ids is None:
        (folder / "Film.nfo").write_text("<movie><uniqueid")
    else:
        _nfo(folder, *ids, name="Film.nfo")

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert not folder.exists()
    assert report.media[0].folders_of_another == ()


def test_another_provider_than_the_one_asked_contradicts_too(shelf: Shelf) -> None:
    """The medium is asked by its TVDB id, its NFO names no TVDB id and another TMDB one: the folder stays."""
    show = shelf.index.item("Show", kind="show", tvdb="77", tmdb="88")
    shelf.index.episodes(show, 1, [1], folder="series/Show/Saison 01")
    season = shelf.root / "series" / "Show" / "Saison 01"
    season.mkdir(parents=True)
    (season / "s1e1.mkv").write_bytes(b"x")
    (season.parent / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">99</uniqueid></tvshow>')

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tvdb_id=77)])

    assert (season / "s1e1.mkv").is_file()
    assert report.media[0].kept_reason is KeptReason.ANOTHER_MEDIUM


def test_a_folder_spared_when_planned_stays_whatever_its_nfo_says_later(shelf: Shelf) -> None:
    """The corrected NFO is being written while the deletion waits for the folder: it names nothing, the folder stays.

    Killed by: judging the folders by the reading under the locks alone, with a count that never covered this one.
    """
    _item, first, corrected = _two_folders(shelf)
    _nfo(first, ("tmdb", "5"))
    _nfo(corrected, ("tmdb", "77"))
    with ExitStack() as held:
        held.enter_context(library_folder_lock(first, shelf.data_dir, timeout=0))

        def let_go() -> None:
            """Truncate the NFO, then give the folder back."""
            (corrected / f"{corrected.name}.nfo").write_text("<movie><uniqueid")
            held.close()

        shelf.time.on_sleep.append(let_go)  # type: ignore[attr-defined]
        report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)])

    assert (corrected / "uncut.mkv").is_file()
    assert not first.exists()
    [one] = report.media
    assert (one.folders_deleted, one.folders_of_another) == (1, ("films/Friends [UNCUT]",))


def test_a_copy_whose_other_id_is_stale_is_the_same_medium(shelf: Shelf) -> None:
    """Two folders of one TMDB id, an IMDB id wrong in one NFO: the index never parts them, both go.

    Killed by: asking every provider the two sides share to agree, where the index asks for the canonical id alone.
    """
    item, first, copy = _two_folders(shelf)
    shelf.index.conn.execute(
        "UPDATE media_item SET external_ids_json = ? WHERE id = ?",
        ('{"tmdb": {"series_id": "5"}, "imdb": {"series_id": "tt0000001"}}', item),
    )
    shelf.index.conn.commit()
    _nfo(first, ("tmdb", "5"), ("imdb", "tt0000001"))
    _nfo(copy, ("tmdb", "5"), ("imdb", "tt0000002"))

    [preview] = shelf.deletion.preview_deletion(shelf.actor, [MediaRef(tmdb_id=5)])
    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=5)], known_folders=_told(preview))

    assert not first.exists() and not copy.exists()
    assert (report.media[0].folders_deleted, report.media[0].folders_of_another) == (2, ())


def test_another_canonical_id_beside_a_shared_one_is_another_medium(shelf: Shelf) -> None:
    """The TMDB id corrected, the IMDB id left as it was: the index files the folder apart, so it stays."""
    item, folder = shelf.movie("Film (2020)", "11")
    shelf.index.conn.execute(
        "UPDATE media_item SET external_ids_json = ? WHERE id = ?",
        ('{"tmdb": {"series_id": "11"}, "imdb": {"series_id": "tt0000001"}}', item),
    )
    shelf.index.conn.commit()
    _nfo(folder, ("tmdb", "12"), ("imdb", "tt0000001"))

    report = shelf.deletion.delete_media(shelf.actor, [MediaRef(tmdb_id=11)])

    assert (folder / "movie.mkv").is_file()
    assert report.media[0].kept_reason is KeptReason.ANOTHER_MEDIUM

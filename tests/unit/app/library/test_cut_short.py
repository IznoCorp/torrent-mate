"""A library deletion whose process dies half way is settled by what the disks show, one test for each kill point.

The process « dies » by an exception nothing of the application catches, raised before the Nth thing the deletion does:
its folder locks are given back, as the kernel gives them back, and nothing it had still to do is done.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acts.service import CUT_SHORT_SHOWN_S, HandActs
from personalscraper.app.errors import AppNotFound
from personalscraper.app.library import cut_short, deleting
from personalscraper.app.library.copies import CopyReport, CopyVerdict, GroupReport
from personalscraper.app.library.deletion import FollowUps, MediaDeletion
from personalscraper.app.library.same_id import SameIdFolders
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.act_end import CUT_SHORT, UNPROVEN, ActEnd, ActResult
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import RUN_UID_ENV
from personalscraper.app.supervisor.model import (
    ActVerb,
    HandAct,
    MaintenanceJob,
    RunKind,
    RunRequest,
    RunTrigger,
    Settlement,
)
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.models.acts import QueuedActModel
from personalscraper.indexer.destructive_journal import read_page
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.lock import library_folder_lock
from tests.unit.app.library.test_delete_media import Shelf, _two_folders, _writer, as_read
from tests.unit.app.library.test_delete_media import shelf as shelf  # the fixture

_FILM = MediaRef(tmdb_id=11)
_SHOW = MediaRef(tvdb_id=77)


class _Killed(BaseException):
    """The process is gone: nothing catches it."""


class _Kill:
    """Ends the process before the Nth thing the deletion does to a disk or a store."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Count nothing yet.

        Args:
            monkeypatch: Pytest's patcher.
        """
        self._monkeypatch = monkeypatch

    def before(self, count: int, *names: str) -> None:
        """Arm it.

        Args:
            count: Which call ends the process, from one.
            names: The calls counted, among ``unlink``, ``rmdir``, ``folders`` (one a media folder), ``rows`` (the
                index rows' removal), ``files`` (a copy's) and ``plex``.
        """
        done = 0

        def counted(call: Callable[..., Any]) -> Callable[..., Any]:
            def run(*args: Any, **kwargs: Any) -> Any:
                nonlocal done
                # The deletion's own files alone, on the disk: a lock's or a store's file is no step of it.
                if isinstance(args[0], str | Path) and call.__module__ == "posix" and "/medias/" not in str(args[0]):
                    return call(*args, **kwargs)
                done += 1
                if done == count:
                    raise _Killed
                return call(*args, **kwargs)

            return run

        targets: dict[str, tuple[Any, str]] = {
            "unlink": (os, "unlink"),
            "rmdir": (os, "rmdir"),
            "folders": (deleting, "delete_media_folder"),
            "rows": (deleting, "remove_items"),
            "files": (deleting, "forget_copy_files"),
            "plex": (deleting.LibraryDeletion, "_told_plex"),
        }
        for name in names:
            owner, attribute = targets[name]
            self._monkeypatch.setattr(owner, attribute, counted(getattr(owner, attribute)))


class _World:
    """The shelf over the environment's store, with what a kill and a restart do."""

    def __init__(self, shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> None:
        """Open the store.

        Args:
            shelf: The shelf.
            monkeypatch: Pytest's patcher.
        """
        self.shelf = shelf
        self.store = AppStore(shelf.data_dir / "app.db")
        shelf.deletion._store = self.store
        shelf.deletion._follow_ups = FollowUps()
        self.patch = monkeypatch
        self.act_uid: str | None = None

    def die(self, ref: MediaRef, count: int, *names: str, known: int | None = None) -> None:
        """Ask a deletion whose process ends before the Nth of these calls.

        Args:
            ref: The medium.
            count: Which call.
            names: The calls counted (:meth:`_Kill.before`).
            known: How many folders the request says it knows.
        """
        key = ("tvdb", str(ref.tvdb_id)) if ref.tvdb_id is not None else ("tmdb", str(ref.tmdb_id))
        with self.patch.context() as patch, pytest.raises(_Killed):
            if self.act_uid is not None:
                patch.setenv(RUN_UID_ENV, self.act_uid)
            _Kill(patch).before(count, *names)
            self.shelf.deletion.delete_media(
                self.shelf.actor, [ref], known_folders=None if known is None else {key: known}
            )
        self.shelf.plex.calls.clear()

    def look(self) -> int:
        """Look at what was cut short, as the restarted process does.

        Returns:
            How many were settled.
        """
        settled = self.shelf.deletion.settle_cut_short(self.shelf.actor)
        self.shelf.deletion.wait_for_plex()
        return settled

    def live(self) -> list[str]:
        """The names of the files the index holds live."""
        rows = self.shelf.index.conn.execute("SELECT filename FROM media_file WHERE deleted_at IS NULL ORDER BY 1")
        return [str(row[0]) for row in rows]

    def told(self) -> list[tuple[ActVerb, str, ActEnd | None]]:
        """The acts that ended, as the person reads them: without what a later read of the list needs."""
        ends = [(one.hand_act, ActEnd.of(one)) for one in self.store.runs.acts(0.0)]
        for _act, end in ends:
            if end is not None and end.code == CUT_SHORT:
                assert end.params.pop("look")  # type: ignore[attr-defined]
        return [(act.verb, act.title, end) for act, end in ends]

    def owed(self) -> list[Path]:
        """What Plex is still to be told of."""
        return [row.path for row in self.store.plex_gone.rows()]

    def unconfirmed(self) -> list[str]:
        """The journal's acts whose end is not known."""
        _total, page = read_page(self.shelf.data_dir / "app.db", limit=50, offset=0)
        return [one.path for one in page if one.unconfirmed]

    def film(self, title: str, tmdb: str) -> tuple[int, Path]:
        """A film, its file named in the index as it is on the disk.

        Args:
            title: Its title.
            tmdb: Its id.

        Returns:
            Its row and its folder.
        """
        item, folder = self.shelf.movie(title, tmdb)
        self.shelf.index.conn.execute(
            "UPDATE media_file SET filename = 'movie.mkv' WHERE id = (SELECT MAX(id) FROM media_file)"
        )
        return item, folder

    def two_folders(self) -> tuple[int, Path, Path]:
        """A film in two folders of one row, its files named in the index as they are on the disk.

        Returns:
            Its row and its folders.
        """
        item, first, second = _two_folders(self.shelf)
        (second / "uncut.mkv").rename(second / "movie.mkv")
        (second / "poster.jpg").write_bytes(b"x")
        self.shelf.index.conn.execute("UPDATE media_file SET filename = 'movie.mkv'")
        return item, first, second

    def show(self, episodes: int = 4) -> tuple[int, Path]:
        """A show of one season, its episodes, sheet and poster on disk.

        Args:
            episodes: How many episodes.

        Returns:
            Its row and its folder.
        """
        item = self.shelf.index.item("Show", kind="show", tvdb="77")
        numbers = list(range(1, episodes + 1))
        self.shelf.index.episodes(item, 1, numbers, folder="series/Show/Saison 01")
        folder = self.shelf.root / "series" / "Show"
        season = folder / "Saison 01"
        season.mkdir(parents=True)
        for number in numbers:
            (season / f"s1e{number}.mkv").write_bytes(b"x")
            (season / f"s1e{number}.nfo").write_bytes(b"x")
        (folder / "poster.jpg").write_bytes(b"x")
        return item, folder


@pytest.fixture
def world(shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    """The world of one test, its store closed after.

    Args:
        shelf: The shelf.
        monkeypatch: Pytest's patcher.

    Yields:
        The world.
    """
    world = _World(shelf, monkeypatch)
    yield world
    world.store.close()


def _cut(left: int, before: int, *, stay: Sequence[str] = (), kept: str | None = None, again: bool = False) -> ActEnd:
    """What the person is told of a deletion cut short.

    Args:
        left: The videos still there.
        before: How many there were.
        stay: The folders that stay with files nothing deletes.
        kept: The folder kept, when the others alone were to go.
        again: Whether files came since.

    Returns:
        It.
    """
    said = {"videosLeft": left, "videosBefore": before, "foldersLeft": list(stay), "folderKept": kept}
    return ActEnd(ActResult.INTERRUPTED, CUT_SHORT, {**said, "filedAgain": again})


def _keeper(world: _World) -> SameIdFolders:
    """What settles the ids several folders hold.

    Args:
        world: The world.

    Returns:
        It.
    """
    return SameIdFolders(
        index=LibraryIndex(world.shelf.index.path),
        deletion=world.shelf.deletion,
        ranking=RankingConfig(),
        identify=lambda *_: (_ for _ in ()).throw(AppNotFound("unused")),
    )


def _keep(world: _World, kept: Path) -> MediaDeletion:
    """« Garder ce dossier », on the film every folder of which bears the id 5.

    Args:
        world: The world.
        kept: The folder that stays.

    Returns:
        The answer.
    """
    keeper = _keeper(world)
    as_read(world.shelf)
    [medium] = keeper.read(world.shelf.actor)
    keep = next(one.id for one in medium.folders if one.id.endswith(f"/{kept.name}"))
    return keeper.keep(world.shelf.actor, "tmdb", "5", "movie", keep=keep, seen=medium.seen)


def _files(folder: Path) -> list[str]:
    """The names in a folder; none when it is gone."""
    return sorted(one.name for one in folder.iterdir()) if folder.exists() else []


def _listed_first(patch: pytest.MonkeyPatch, *names: str) -> None:
    """Have the deletion meet these files first, whatever order the disk lists them in.

    Args:
        patch: Pytest's patcher.
        names: The names, in order.
    """
    scandir = os.scandir

    class _Listing:
        def __init__(self, path: Any) -> None:
            with scandir(path) as found:
                self._entries = sorted(
                    found, key=lambda one: (names.index(one.name) if one.name in names else len(names), one.name)
                )

        def __enter__(self) -> _Listing:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def __iter__(self) -> _Listing:
            return self

        def __next__(self) -> os.DirEntry[str]:
            if not self._entries:
                raise StopIteration
            return self._entries.pop(0)

        def close(self) -> None:
            return None

    patch.setattr(os, "scandir", _Listing)


@pytest.mark.parametrize("point", [1, 3])
def test_a_film_whose_video_is_still_there_is_not_deleted_and_the_person_is_told(world: _World, point: int) -> None:
    """Dead before the first file, or after two images: the film stays whole in the index, and the act says it."""
    item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "poster.jpg", "fanart.jpg")
    world.die(_FILM, point, "unlink")

    assert world.look() == 1

    assert (folder / "movie.mkv").is_file()
    assert (folder / "movie.nfo").is_file(), "nothing of a medium still there is cleared"
    assert world.shelf.rows() == [item]
    assert world.live() == ["movie.mkv"]
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Movie (2020)", _cut(1, 1))]
    assert world.unconfirmed() == []
    assert (world.look(), len(world.told())) == (0, 1), "it is settled, and said, once"


@pytest.mark.parametrize(
    ("point", "calls"),
    [(2, ("unlink",)), (5, ("unlink",)), (1, ("rmdir",)), (1, ("rows",)), (1, ("plex",))],
    ids=["video gone", "one file left", "empty folder", "before the row", "before Plex"],
)
def test_a_film_whose_video_is_gone_leaves_the_library_its_folder_and_plex(
    world: _World, point: int, calls: tuple[str, ...]
) -> None:
    """Dead after the video, whatever was left to do: no card, no folder, Plex told, and nothing to tell the person."""
    _item, folder = world.film("Movie (2020)", "11")
    world.film("Other (2019)", "12")
    world.shelf.plex.listed = {str(folder / "movie.mkv")}
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, point, *calls)
    assert world.owed() == [folder], "what Plex is owed is written before the first file goes"

    world.look()

    assert not folder.exists()
    assert folder.parent.is_dir()
    assert world.live() == ["movie.mkv"], "the other film's"
    assert len(world.shelf.rows()) == 1
    assert world.told() == []
    assert world.unconfirmed() == []
    if calls != ("plex",):
        assert (world.shelf.plex.listed, world.owed()) == (set(), [])


def test_a_show_half_gone_loses_its_gone_episodes_alone_and_says_how_many_remain(world: _World) -> None:
    """Two of four episodes went: those leave the index and Plex, the two others stay, on the disk above all."""
    item, folder = world.show()
    season = folder / "Saison 01"
    world.shelf.plex.listed = {str(season / f"s1e{number}.mkv") for number in range(1, 5)}
    _listed_first(world.patch, "s1e1.mkv", "s1e2.mkv")
    world.die(_SHOW, 3, "unlink")

    assert world.look() == 1

    assert sorted(one.name for one in season.glob("*.mkv")) == ["s1e3.mkv", "s1e4.mkv"]
    assert (folder / "poster.jpg").is_file()
    assert world.shelf.rows() == [item]
    assert world.live() == ["s1e3.mkv", "s1e4.mkv"]
    assert world.shelf.plex.listed == {str(season / "s1e3.mkv"), str(season / "s1e4.mkv")}
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Show", _cut(2, 4))]
    assert world.unconfirmed() == []


def test_a_second_deletion_finishes_what_was_cut_short_before_or_after_the_look(world: _World) -> None:
    """« Supprimer » tapped again works as ever, and the first one then has nothing left to say."""
    for looked in (False, True):
        _item, folder = world.show()
        world.die(_SHOW, 3, "unlink")
        if looked:
            world.look()

        assert world.shelf.deletion.delete_media(world.shelf.actor, [_SHOW]).deleted == 1
        world.look()

        assert not folder.exists()
        assert (world.shelf.rows(), world.live()) == ([], [])
        assert world.store.begun_deletions.rows() == []
        assert len(world.told()) == int(looked)


def test_a_disk_away_settles_nothing_until_it_is_back(world: _World) -> None:
    """An absent disk is never « every video is gone »: nothing moves in the index, then the look does it."""
    item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 2, "unlink")
    mount = world.shelf.root.parent.resolve()
    world.shelf.mounts.remove(mount)

    assert world.look() == 0
    assert (world.shelf.rows(), world.live(), world.told()) == ([item], ["movie.mkv"], [])

    world.shelf.mounts.add(mount)
    assert world.look() == 1
    assert (world.shelf.rows(), folder.exists()) == ([], False)


def test_a_folder_that_cannot_be_read_settles_nothing(world: _World) -> None:
    """A listing refused half way says nothing of the videos."""
    item, folder = world.show()
    world.die(_SHOW, 3, "unlink")
    before = world.live()
    (folder / "Saison 01").chmod(0)
    try:
        assert world.look() == 0
    finally:
        (folder / "Saison 01").chmod(0o755)
    assert (world.shelf.rows(), world.live(), world.told()) == ([item], before, [])


@pytest.mark.parametrize("name", ["movie.mkv", "Movie.2020.MULTi.1080p.mkv"], ids=["same name", "another name"])
def test_a_film_filed_again_since_is_left_as_it_is(world: _World, name: str) -> None:
    """The person asked it again and it came: nothing of it is touched, and nothing is said of the old deletion."""
    item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 3, "unlink")
    (folder / name).write_bytes(b"again")
    before = sorted(folder.iterdir())

    assert world.look() == 1

    assert sorted(folder.iterdir()) == before
    assert world.shelf.rows() == [item]
    assert world.live() == (["movie.mkv"] if name == "movie.mkv" else [])
    assert (world.told(), world.unconfirmed()) == ([], [])


def test_a_folder_corrected_into_another_medium_since_is_left_as_it_is(world: _World) -> None:
    """Its sheet names another medium: nothing in it is a leaving of this one."""
    _item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 2, "unlink")
    (folder / "movie.nfo").write_text("<movie><uniqueid type='tmdb'>99</uniqueid></movie>")

    world.look()

    assert (folder / "movie.nfo").is_file()
    assert (folder / "poster.jpg").is_file()


def test_a_large_file_of_an_unknown_kind_is_never_a_leaving(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A disc image may be the film: it stays, and it is counted; a small one of the medium's goes with it."""
    monkeypatch.setattr("personalscraper.app.library.copies._MAY_BE_A_VIDEO_BYTES", 5)
    _item, folder = world.film("Movie (2020)", "11")
    (folder / "film.iso").write_bytes(b"x" * 10)
    (folder / "theme.mp3").write_bytes(b"x")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 2, "unlink")

    world.look()

    assert (folder / "film.iso").is_file()
    # NO SECOND DELETION TAKES IT: the index knows no video there, so the folder is named, to be looked at by hand.
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Movie (2020)", _cut(0, 1, stay=["Disk1:films/Movie (2020)"]))]
    acts = _acts(world, [time.time()])
    assert len(acts.read(world.shelf.actor)) == 1, "and it is shown, until the folder goes"

    (folder / "film.iso").unlink()
    _other, small = world.film("Small (2020)", "13")
    (small / "theme.mp3").write_bytes(b"x")
    world.die(MediaRef(tmdb_id=13), 2, "unlink")
    world.look()
    assert not small.exists()

    for one in folder.iterdir():
        one.unlink()
    folder.rmdir()
    assert acts.read(world.shelf.actor) == ()


def test_a_deletion_still_at_work_or_a_writer_is_left_alone(world: _World) -> None:
    """Its folder held, its process lives; and beside a writer of the library nothing is judged gone."""
    item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 2, "unlink")

    with library_folder_lock(folder, world.shelf.data_dir, timeout=0):
        assert world.look() == 0
    _writer(world.shelf)
    assert world.look() == 0
    assert world.shelf.rows() == [item]


def test_two_folders_one_gone_the_other_whole(world: _World) -> None:
    """Dead between two folders of one medium: the gone one leaves the index, the other is counted and stays."""
    item, first, second = world.two_folders()
    world.die(MediaRef(tmdb_id=5), 2, "folders", known=2)
    [kept] = [one for one in (first, second) if one.exists()]

    assert world.look() == 1

    assert (kept / "movie.mkv").is_file()
    assert world.shelf.rows() == [item]
    assert world.live() == ["movie.mkv"]
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Friends", _cut(1, 2))]


def test_the_look_itself_may_be_cut_short(world: _World) -> None:
    """Dead again while it settles: the next look ends the same."""
    _item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 2, "unlink")
    with world.patch.context() as patch, pytest.raises(_Killed):
        patch.setattr(cut_short, "remove_items", lambda *_args, **_kwargs: (_ for _ in ()).throw(_Killed()))
        world.look()
    assert not folder.exists()

    assert world.look() == 1
    assert (world.shelf.rows(), world.live(), world.unconfirmed()) == ([], [], [])


def test_an_index_that_cannot_be_written_is_told_later(world: _World) -> None:
    """The folder went and the row's removal failed, the process alive: the next look removes it."""
    item, _folder = world.film("Movie (2020)", "11")
    with world.patch.context() as patch:

        def refused(*_args: object, **_kwargs: object) -> int:
            raise sqlite3.OperationalError("database is locked")

        patch.setattr(deleting, "remove_items", refused)
        assert world.shelf.deletion.delete_media(world.shelf.actor, [_FILM]).media[0].rows_removed == 0
    assert world.shelf.rows() == [item]

    assert world.look() == 1
    assert (world.shelf.rows(), world.told()) == ([], [])


def test_nothing_is_deleted_when_it_cannot_be_written_down(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A store that refuses the line: the medium is kept whole and the answer says it failed."""
    item, folder = world.film("Movie (2020)", "11")

    def refused(*_args: object) -> int:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr("personalscraper.app.store.begun_deletion_repository.BegunDeletionRepository.insert", refused)

    [answer] = world.shelf.deletion.delete_media(world.shelf.actor, [_FILM]).media

    assert (answer.folders_deleted, answer.folders_failed) == (0, 1)
    assert (folder / "movie.mkv").is_file()
    assert world.shelf.rows() == [item]


def test_a_whole_deletion_leaves_nothing_written_down(world: _World) -> None:
    """Nothing cut it: no line of it is left to settle, and Plex, told, is owed nothing."""
    world.film("Movie (2020)", "11")
    world.shelf.deletion.delete_media(world.shelf.actor, [_FILM])
    world.shelf.deletion.wait_for_plex()

    assert (world.store.begun_deletions.rows(), world.owed()) == ([], [])


def _settled(world: _World, request: RunRequest, how: Settlement) -> None:
    """The supervisor found the worker dead.

    Args:
        world: The world.
        request: Its request.
        how: How it settles it.
    """
    saved = world.store.runs.get(request.uid)
    assert saved is not None
    saved.settle(how, 3.0)
    world.store.runs.save(saved)


def _asked(world: _World, act: HandAct | None = None) -> RunRequest:
    """The act a deletion runs under, begun.

    Args:
        world: The world.
        act: It; the show's deletion by default.

    Returns:
        Its request.
    """
    act = act or HandAct(ActVerb.DELETE_LIBRARY, "1", "Show", {"provider": "tvdb", "provider_id": "77", "item_id": 1})
    request = RunRequest.ask(RunKind.ACT, RunTrigger.WEB, act, world.shelf.actor.account_id, 1.0, RunUid("act-1"))
    request.admit(None, 2.0)
    world.store.runs.insert(request)
    world.store.runs.record_outcome(request.uid, ActEnd(ActResult.STARTED).to_json())
    world.act_uid = request.uid
    return request


@pytest.mark.parametrize(("point", "end"), [(3, _cut(2, 4)), (9, ActEnd(ActResult.DONE))])
def test_the_act_a_deletion_ran_under_says_how_it_ended(world: _World, point: int, end: ActEnd) -> None:
    """« Sans fin connue » is put right once it is settled: cut short with what remains, or done."""
    world.show()
    request = _asked(world)
    _listed_first(world.patch, "Saison 01", "s1e1.mkv", "s1e2.mkv", "s1e3.mkv", "s1e4.mkv")
    world.die(_SHOW, point, "unlink")
    assert world.look() == 0, "the supervisor has not settled it yet"
    _settled(world, request, Settlement.INTERRUPTED)

    assert world.look() == 1

    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Show", end)]


def _acts(world: _World, now: list[float]) -> HandActs:
    """What lists the acts, over the world's stores.

    Args:
        world: The world.
        now: The clock.

    Returns:
        It.
    """
    none: Any = SimpleNamespace()
    return HandActs(
        store=world.store,
        runs=none,
        deletion=world.shelf.deletion,
        same_id=none,
        corrections=none,
        tunnels=none,
        staged=none,
        quarantine=none,
        decisions=none,
        sessions=none,
        index=LibraryIndex(world.shelf.index.path),
        data_dir=world.shelf.data_dir,
        bus=world.shelf.bus,
        clock=lambda: now[0],
    )


def test_a_deletion_cut_short_is_listed_until_it_is_finished(world: _World) -> None:
    """The person has a week to read it; it leaves the list once the medium does."""
    world.show()
    world.die(_SHOW, 3, "unlink")
    world.look()
    now = [time.time() + CUT_SHORT_SHOWN_S - 3600]
    acts = _acts(world, now)

    assert [one.act.title for one in acts.read(world.shelf.actor)] == ["Show"]
    now[0] += 7200
    assert acts.read(world.shelf.actor) == ()
    now[0] = time.time()
    world.shelf.deletion.delete_media(world.shelf.actor, [_SHOW])
    assert acts.read(world.shelf.actor) == ()


@pytest.mark.parametrize("point", [1, 2], ids=["its video there", "its video gone"])
def test_the_other_folder_of_a_medium_is_settled_the_same_and_its_row_stays(world: _World, point: int) -> None:
    """« Garder ce dossier » cut short: the folder kept and the row are never touched."""
    _item, kept, other = world.two_folders()
    _listed_first(world.patch, "movie.mkv")
    with world.patch.context() as patch, pytest.raises(_Killed):
        _Kill(patch).before(point, "unlink")
        _keep(world, kept)

    assert world.look() == 1

    assert len(_files(kept)) == 5
    assert len(world.shelf.rows()) == 1
    if point == 1:
        assert (other / "movie.mkv").is_file()
        assert world.told() == [(ActVerb.KEEP_FOLDER, "Friends", _cut(1, 1, kept="Disk1:films/Friends"))]
    else:
        assert not other.exists()
        assert (world.live(), world.told()) == (["movie.mkv"], [])


def _twins(world: _World) -> list[tuple[int, Path]]:
    """Three entries of the library under one id, each in a folder of its own, the first the one to keep.

    Args:
        world: The world.

    Returns:
        Each one's row and folder.
    """
    return [world.film(title, "5") for title in ("Twin A", "Twin B", "Twin C")]


@pytest.mark.parametrize("queued", [False, True], ids=["answered at once", "at its turn"])
@pytest.mark.parametrize(
    ("point", "call", "left"),
    [(1, "unlink", 2), (2, "unlink", 1), (5, "unlink", 1), (1, "rmdir", 1), (1, "rows", 1), (6, "unlink", 1)]
    + [(7, "unlink", 0), (2, "rows", 0), (1, "plex", 0)],
    ids=[
        "nothing gone",
        "B's video",
        "B's last file",
        "B empty",
        "B's row",
        "before C",
        "C's video",
        "C's row",
        "Plex",
    ],
)
def test_keeping_one_of_three_folders_is_settled_whole_at_each_point(
    world: _World, point: int, call: str, left: int, queued: bool
) -> None:
    """What it had not begun on is said to remain, the folder kept is whole, and the same act again finishes it."""
    (row_a, kept), (row_b, second), (row_c, third) = _twins(world)
    _listed_first(world.patch, "movie.mkv")
    asked = {"provider": "tmdb", "provider_id": "5", "kind": "movie", "keep": "Disk1:films/Twin A", "seen": "x"}
    act = HandAct(ActVerb.KEEP_FOLDER, "movie:tmdb:5", "Twin A", asked)
    request = _asked(world, act) if queued else None
    with world.patch.context() as patch, pytest.raises(_Killed):
        if request is not None:
            patch.setenv(RUN_UID_ENV, request.uid)
        _Kill(patch).before(point, call)
        _keep(world, kept)
    if request is not None:
        _settled(world, request, Settlement.INTERRUPTED)

    # DEAD BEFORE PLEX, all is done: answered at once, nobody waits for a word; under an act, its end is read back.
    assert world.look() == (0 if call == "plex" and not queued else 1)

    assert _files(kept) == ["clearlogo.png", "fanart.jpg", "movie.mkv", "movie.nfo", "poster.jpg"]
    assert (second / "movie.mkv").exists() is (left == 2)
    assert second.exists() is (left == 2), "a folder with no video left goes"
    assert len(_files(third)) == (5 if left else 0)
    assert world.shelf.rows() == [row_a, *([row_b] if left == 2 else []), *([row_c] if left else [])]
    assert world.unconfirmed() == []
    acts = _acts(world, [time.time()])
    if left == 0:
        if call == "plex" and not queued:
            assert set(world.owed()) == {second, third}
            return
        assert [end.result for _verb, _title, end in world.told() if end is not None] == [ActResult.DONE] * queued
        return
    [(verb, _title, end)] = world.told()
    assert (verb, end) == (ActVerb.KEEP_FOLDER, _cut(left, 2, kept="Disk1:films/Twin A"))
    assert len(acts.read(world.shelf.actor)) == 1

    assert _keep(world, kept).kept_reason is None
    assert (world.shelf.rows(), second.exists(), third.exists()) == ([row_a], False, False)
    assert acts.read(world.shelf.actor) == ()


def _best_copy(world: _World, monkeypatch: pytest.MonkeyPatch, kept: Path) -> None:
    """``library-keep-best-copy --apply``, the copy it chooses being *kept*.

    Args:
        world: The world.
        monkeypatch: Pytest's patcher.
        kept: The best copy.
    """
    keeper = _keeper(world)

    def judged(_self: object, reader: Any, group: Any, _ranking: object) -> tuple[GroupReport, Any]:
        held = keeper._held(reader, group)
        [plan] = keeper._plans(group, held, next(one for one in held if one.copy.folder.endswith(kept.name)))
        copies = tuple(
            CopyReport(
                f"{one.copy.disk_label}:{one.copy.folder}",
                CopyVerdict.KEPT if one.copy.folder.endswith(kept.name) else CopyVerdict.DELETE,
                (),
            )
            for one in held
        )
        report = GroupReport("tmdb", "5", 1, "Friends", None, None, copies)
        return report, replace(plan, origin="cli")  # type: ignore[call-arg]

    monkeypatch.setattr(deleting.LibraryDeletion, "_judge", judged)
    world.shelf.deletion.delete_lesser_copies(world.shelf.actor, RankingConfig(), apply=True)


@pytest.mark.parametrize("asked", [False, True], ids=["by hand", "from Maintenance"])
@pytest.mark.parametrize(
    ("point", "call", "left"),
    [(1, "unlink", 1), (2, "unlink", 0), (1, "rmdir", 0), (1, "files", 0), (1, "plex", 0)],
    ids=["nothing gone", "its video", "empty", "before the index", "before Plex"],
)
def test_the_best_copy_command_cut_short_keeps_its_own_end(
    world: _World, monkeypatch: pytest.MonkeyPatch, point: int, call: str, left: int, asked: bool
) -> None:
    """The maintenance request says what became of the command, and what remains is told by an act of its own."""
    item, kept, other = world.two_folders()
    _listed_first(world.patch, "movie.mkv")
    who = AccountId("who-asked")
    request = RunRequest.ask(
        RunKind.MAINTENANCE, RunTrigger.WEB, MaintenanceJob("library-keep-best-copy", False), who, 1.0
    )
    request.admit(None, 2.0)
    if asked:
        world.store.runs.insert(request)
    with world.patch.context() as patch, pytest.raises(_Killed):
        if asked:
            patch.setenv(RUN_UID_ENV, request.uid)
        _Kill(patch).before(point, call)
        _best_copy(world, patch, kept)
    if asked:
        _settled(world, request, Settlement.INTERRUPTED)

    assert world.look() == (0 if call == "plex" else 1)

    if asked:
        ended = world.store.runs.get(request.uid)
        assert ended is not None
        assert (ended.settlement, ended.outcome_json, ended.settled_at) == (Settlement.INTERRUPTED, None, 3.0)
    assert (len(_files(kept)), (other / "movie.mkv").exists(), other.exists()) == (5, bool(left), bool(left))
    assert (world.shelf.rows(), len(world.live())) == ([item], 1 + left)
    acts = world.store.runs.acts(0.0)
    assert [one.asked_by for one in acts] == ([who if asked else world.shelf.actor.account_id] if left else [])
    assert [told[2] for told in world.told()] == ([_cut(1, 1, kept="Disk1:films/Friends")] if left else [])


def test_leavings_that_stay_are_tried_again_then_the_folder_is_said(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file nothing can take: the settling stays open a few looks, an hour at most, then the person is told."""
    now = [time.time()]
    _item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 2, "unlink")
    monkeypatch.setattr(cut_short, "time", SimpleNamespace(time=lambda: now[0]))
    folder.chmod(0o555)
    try:
        for look in range(1, cut_short.LEAVINGS_LOOKS):
            assert world.look() == 0
            assert (world.live(), len(world.shelf.rows()), world.told()) == ([], 1, []), look
            assert world.look() == 0, "not before its time"
            assert [one.looks for one in world.store.begun_deletions.rows()] == [look]
            now[0] += cut_short.LEAVINGS_WAIT_S + 1
        assert world.look() == 1
    finally:
        folder.chmod(0o755)

    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Movie (2020)", _cut(0, 1, stay=["Disk1:films/Movie (2020)"]))]
    assert (world.shelf.rows(), world.unconfirmed()) == ([], [])
    assert [line for line in world.shelf.journal_details() if line.startswith("partial: ")]
    acts = _acts(world, now)
    assert len(acts.read(world.shelf.actor)) == 1
    for one in folder.iterdir():
        one.unlink()
    folder.rmdir()
    assert acts.read(world.shelf.actor) == ()


def test_leavings_whose_seeding_is_owed_wait_and_nobody_is_told_to_delete_them(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The authority keeps the folder: however many looks, it is neither emptied nor said to be deleted by hand."""
    now = [time.time()]
    _item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 2, "unlink")
    monkeypatch.setattr(cut_short, "time", SimpleNamespace(time=lambda: now[0]))
    with world.patch.context() as patch:
        patch.setattr(type(world.shelf.permit), "may_delete", lambda *_: object())
        for _look in range(cut_short.LEAVINGS_LOOKS + 2):
            assert world.look() == 0
            now[0] += cut_short.LEAVINGS_WAIT_S + 1
    assert (len(_files(folder)), world.told(), world.live()) == (4, [], [])

    assert world.look() == 1
    assert (folder.exists(), world.shelf.rows(), world.told()) == (False, [], [])


def test_leavings_let_go_meanwhile_go_at_the_next_look(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The file that held them is closed: the deletion ends, and nobody has anything to read."""
    _item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    world.die(_FILM, 2, "unlink")
    folder.chmod(0o555)
    assert world.look() == 0
    folder.chmod(0o755)
    later = time.time() + cut_short.LEAVINGS_WAIT_S + 1
    monkeypatch.setattr(cut_short, "time", SimpleNamespace(time=lambda: later))

    assert world.look() == 1
    assert (folder.exists(), world.shelf.rows(), world.told(), world.unconfirmed()) == (False, [], [], [])


def test_a_folder_emptied_by_the_look_has_its_line(world: _World) -> None:
    """The deletion never reached it, and it held no video: its files go, and the journal says so."""
    _item, first, second = world.two_folders()
    (second / "movie.mkv").unlink()
    world.die(MediaRef(tmdb_id=5), 2, "folders", known=2)
    assert (first.exists(), second.exists()) == (False, True)

    assert world.look() == 1

    assert not second.exists()
    lines = [path for op, path, _actor in world.shelf.journal() if op == "delete"]
    assert (lines.count(str(first)), lines.count(str(second))) == (2, 2), "its intent and its end, each"
    assert world.unconfirmed() == []


def test_a_row_whose_folder_went_with_no_line_has_its_own(world: _World) -> None:
    """The folder was taken by other hands before the deletion reached it: the row's removal is the trace."""
    item, folder = world.film("Movie (2020)", "11")
    world.die(_FILM, 1, "folders")
    for one in folder.iterdir():
        one.unlink()
    folder.rmdir()

    assert world.look() == 1

    assert world.shelf.rows() == []
    assert [path for _op, path, _actor in world.shelf.journal()] == [f"index:media_item/{item}"]


def test_former_videos_beside_a_new_file_are_said(world: _World) -> None:
    """Two of four episodes went, another one came: nothing is touched, and the two former ones are said a day."""
    _item, folder = world.show()
    _listed_first(world.patch, "s1e1.mkv", "s1e2.mkv")
    world.die(_SHOW, 3, "unlink")
    (folder / "Saison 01" / "s1e9.mkv").write_bytes(b"new")

    assert world.look() == 1

    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Show", _cut(2, 4, again=True))]
    now = [time.time()]
    acts = _acts(world, now)
    assert len(acts.read(world.shelf.actor)) == 1
    now[0] += 25 * 3600
    assert acts.read(world.shelf.actor) == ()


@pytest.mark.parametrize("params", ["{}", "nonsense"])
def test_an_act_that_cannot_be_read_never_hides_the_others(
    world: _World, monkeypatch: pytest.MonkeyPatch, params: str
) -> None:
    """It is listed by its title, its end not known, and logged once."""
    world.show()
    world.die(_SHOW, 3, "unlink")
    world.look()
    act = HandAct(ActVerb.KEEP_FOLDER, "x", "Unread", {"provider": "tmdb"})
    request = RunRequest.ask(RunKind.ACT, RunTrigger.WEB, act, world.shelf.actor.account_id, 1.0)
    request.admit(None, 2.0)
    request.settle(Settlement.ERROR, time.time())
    request.outcome_json = f'{{"result": "interrupted", "code": "{CUT_SHORT}", "params": {params}}}'
    world.store.runs.insert(request)
    acts = _acts(world, [time.time()])

    logged = Mock()
    monkeypatch.setattr("personalscraper.app.acts.service.log", logged)
    read = [acts.read(world.shelf.actor) for _ in range(2)][-1]

    assert {one.act.title for one in read} == {"Unread", "Show"}
    [bare] = [one for one in read if one.act.title == "Unread"]
    assert (bare.end, dict(bare.act.confirmed)) == (ActEnd(ActResult.INTERRUPTED), {})
    assert QueuedActModel.from_view(bare).outcome == "interrupted"
    assert [call.args for call in logged.warning.call_args_list] == [("app.acts.unreadable",)]


_WINDOW = ["before the index drain", "before Plex", "before the act's end"]


def _die_ended(world: _World, act: Callable[[], object], request: RunRequest, step: str) -> None:
    """Run a deletion whole under its act, the worker dying before it says the act's end.

    Args:
        world: The world.
        act: The deletion.
        request: The act.
        step: Before what the process ends.
    """
    with world.patch.context() as patch:
        patch.setenv(RUN_UID_ENV, request.uid)
        if step == "before the act's end":
            act()
        else:
            name = "_drain_outbox" if step == "before the index drain" else "_told_plex"
            patch.setattr(deleting.LibraryDeletion, name, lambda *_a, **_k: (_ for _ in ()).throw(_Killed()))
            with pytest.raises(_Killed):
                act()
    world.shelf.deletion.wait_for_plex()


@pytest.mark.parametrize("step", _WINDOW)
@pytest.mark.parametrize("keeps", [False, True], ids=["delete", "keep"])
def test_an_act_dead_once_all_was_deleted_is_read_back_done(world: _World, step: str, keeps: bool) -> None:
    """Its worker dies with nothing left to delete: the journal and the disks say it whole, and so does the act."""
    if keeps:
        (_row, kept), *others = _twins(world)
        gone = [folder for _item, folder in others]
        verb = ActVerb.KEEP_FOLDER
    else:
        _item, folder = world.film("Movie (2020)", "11")
        gone, verb = [folder], ActVerb.DELETE_LIBRARY
    request = _asked(world, HandAct(verb, "x", "Asked", {"provider": "tmdb", "provider_id": "5"}))
    if keeps:
        _die_ended(world, lambda: _keep(world, kept), request, step)
    else:
        _die_ended(world, lambda: world.shelf.deletion.delete_media(world.shelf.actor, [_FILM]), request, step)

    assert world.look() == 0, "its worker may still say it"
    _settled(world, request, Settlement.INTERRUPTED)
    lines = world.shelf.journal()
    assert world.look() == 1

    assert world.told() == [(verb, "Asked", ActEnd(ActResult.DONE))]
    assert [one.exists() for one in gone] == [False] * len(gone)
    assert world.shelf.journal() == lines, "read back: nothing is done, nothing is written"
    assert (world.owed(), world.store.begun_deletions.rows()) == ([], []), "Plex is told of it now"
    if keeps:
        assert len(_files(kept)) == 5


def test_an_act_that_said_its_end_keeps_it(world: _World) -> None:
    """The line goes at the next look, and what the worker wrote is not touched, its request settled or not."""
    world.film("Movie (2020)", "11")
    request = _asked(world, HandAct(ActVerb.DELETE_LIBRARY, "x", "Asked", {}))
    _die_ended(
        world, lambda: world.shelf.deletion.delete_media(world.shelf.actor, [_FILM]), request, "before the act's end"
    )
    assert len(world.store.begun_deletions.rows()) == 1
    end = ActEnd(ActResult.DONE, params={"plexFollows": True}, ended_at=9.0)
    world.store.runs.record_outcome(request.uid, end.to_json())

    world.look()

    assert (world.told(), world.store.begun_deletions.rows()) == ([(ActVerb.DELETE_LIBRARY, "Asked", end)], [])


@pytest.mark.parametrize("proof", ["no line", "in part", "of another moment"])
def test_an_act_the_journal_does_not_prove_stays_interrupted_with_its_reason(world: _World, proof: str) -> None:
    """The folder is gone, and nothing says that this deletion took it whole: it is not said done."""
    _item, folder = world.film("Movie (2020)", "11")
    request = _asked(world, HandAct(ActVerb.DELETE_LIBRARY, "x", "Asked", {}))
    _die_ended(world, lambda: world.shelf.deletion.delete_media(world.shelf.actor, [_FILM]), request, _WINDOW[0])
    _settled(world, request, Settlement.INTERRUPTED)
    change = {
        "no line": "DELETE FROM destructive_op",
        "in part": "UPDATE destructive_op SET detail = 'partial: ' || detail WHERE detail NOT LIKE 'intent: %'",
        "of another moment": "UPDATE destructive_op SET ts = 1",
    }[proof]
    with sqlite3.connect(world.shelf.data_dir / "app.db") as conn:
        conn.execute(change)

    assert world.look() == 1

    assert not folder.exists()
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Asked", ActEnd(ActResult.INTERRUPTED, UNPROVEN))]


def test_an_act_whose_disk_is_away_waits_to_be_read_back(world: _World) -> None:
    """An absent disk proves nothing: the act keeps its missing end until the disk answers."""
    world.film("Movie (2020)", "11")
    request = _asked(world, HandAct(ActVerb.DELETE_LIBRARY, "x", "Asked", {}))
    _die_ended(world, lambda: world.shelf.deletion.delete_media(world.shelf.actor, [_FILM]), request, _WINDOW[0])
    _settled(world, request, Settlement.INTERRUPTED)
    mount = world.shelf.root.parent.resolve()
    world.shelf.mounts.remove(mount)

    assert world.look() == 0
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Asked", ActEnd(ActResult.STARTED))]
    world.shelf.mounts.add(mount)
    assert world.look() == 1
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Asked", ActEnd(ActResult.DONE))]


@pytest.mark.parametrize("name", ["movie.nfo", "movie.mkv"])
def test_a_folder_made_again_since_loses_nothing_to_the_reading(world: _World, name: str) -> None:
    """What is in it came after the deletion, whatever it is: it is not touched, and a filed film is not doubted."""
    _item, folder = world.film("Movie (2020)", "11")
    request = _asked(world, HandAct(ActVerb.DELETE_LIBRARY, "x", "Asked", {}))
    _die_ended(world, lambda: world.shelf.deletion.delete_media(world.shelf.actor, [_FILM]), request, _WINDOW[0])
    _settled(world, request, Settlement.INTERRUPTED)
    folder.mkdir()
    (folder / name).write_bytes(b"new")

    assert world.look() == 1

    assert _files(folder) == [name]
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Asked", ActEnd(ActResult.DONE))]


def test_a_deletion_that_failed_on_the_way_is_never_read_back_done(world: _World) -> None:
    """Its process met a file it could not remove, then died: what stays is named, and nothing more is taken."""
    _item, folder = world.film("Movie (2020)", "11")
    _listed_first(world.patch, "movie.mkv")
    request = _asked(world, HandAct(ActVerb.DELETE_LIBRARY, "x", "Asked", {"provider": "tmdb", "provider_id": "11"}))
    unlink = os.unlink

    def refused(path: Any, *args: Any, **kwargs: Any) -> None:
        if str(path).endswith("poster.jpg"):
            raise PermissionError("held")
        unlink(path, *args, **kwargs)

    with world.patch.context() as patch:
        patch.setattr(os, "unlink", refused)
        _die_ended(world, lambda: world.shelf.deletion.delete_media(world.shelf.actor, [_FILM]), request, _WINDOW[2])
    _settled(world, request, Settlement.INTERRUPTED)
    before = _files(folder)
    assert "poster.jpg" in before

    assert world.look() == 1

    assert _files(folder) == before
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Asked", _cut(0, 1, stay=["Disk1:films/Movie (2020)"]))]

"""A library deletion whose process dies half way is settled by what the disks show, one test for each kill point.

The process « dies » by an exception nothing of the application catches, raised before the Nth thing the deletion does:
its folder locks are given back, as the kernel gives them back, and nothing it had still to do is done.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.app.acts.service import CUT_SHORT_SHOWN_S, HandActs
from personalscraper.app.errors import AppNotFound
from personalscraper.app.library import cut_short, deleting
from personalscraper.app.library.deletion import FollowUps
from personalscraper.app.library.same_id import SameIdFolders
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.act_end import CUT_SHORT, ActEnd, ActResult
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import RUN_UID_ENV
from personalscraper.app.supervisor.model import ActVerb, HandAct, RunKind, RunRequest, RunTrigger, Settlement
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.destructive_journal import read_page
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.lock import library_folder_lock
from tests.unit.app.library.test_delete_media import Shelf, _two_folders, _writer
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
        """The acts that ended, as the person reads them."""
        return [(one.hand_act.verb, one.hand_act.title, ActEnd.of(one)) for one in self.store.runs.acts(0.0)]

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


def _cut(left: int, before: int) -> ActEnd:
    """What the person is told of a deletion cut short.

    Args:
        left: The videos still there.
        before: How many there were.

    Returns:
        It.
    """
    return ActEnd(ActResult.INTERRUPTED, CUT_SHORT, {"videosLeft": left, "videosBefore": before})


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
    assert world.told() == [(ActVerb.DELETE_LIBRARY, "Movie (2020)", _cut(1, 2))]

    (folder / "film.iso").unlink()
    _other, small = world.film("Small (2020)", "13")
    (small / "theme.mp3").write_bytes(b"x")
    world.die(MediaRef(tmdb_id=13), 2, "unlink")
    world.look()
    assert not small.exists()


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


def _asked(world: _World) -> RunRequest:
    """The act a deletion runs under, its worker dead and its request settled by the supervisor.

    Args:
        world: The world.

    Returns:
        Its request.
    """
    act = HandAct(ActVerb.DELETE_LIBRARY, "1", "Show", {"provider": "tvdb", "provider_id": "77", "item_id": 1})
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
    saved = world.store.runs.get(request.uid)
    assert saved is not None
    saved.settle(Settlement.INTERRUPTED, 3.0)
    world.store.runs.save(saved)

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
    index = LibraryIndex(world.shelf.index.path)
    keeper = SameIdFolders(
        index=index,
        deletion=world.shelf.deletion,
        ranking=RankingConfig(),
        identify=lambda *_: (_ for _ in ()).throw(AppNotFound("unused")),  # type: ignore[arg-type]
    )
    [medium] = keeper.read(world.shelf.actor)
    keep = next(one.id for one in medium.folders if one.id.endswith(kept.name))
    _listed_first(world.patch, "movie.mkv")
    with world.patch.context() as patch, pytest.raises(_Killed):
        _Kill(patch).before(point, "unlink")
        keeper.keep(world.shelf.actor, "tmdb", "5", "movie", keep=keep, seen=medium.seen)

    assert world.look() == 1

    assert (kept / "movie.mkv").is_file()
    assert len(world.shelf.rows()) == 1
    if point == 1:
        assert (other / "movie.mkv").is_file()
        assert world.told() == [(ActVerb.KEEP_FOLDER, "Friends", _cut(1, 1))]
    else:
        assert not other.exists()
        assert (world.live(), world.told()) == (["movie.mkv"], [])

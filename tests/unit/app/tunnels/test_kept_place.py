"""The place a correction keeps files in, cut at every step and reached by two acts at once: no file is ever lost.

The stores, the locks and the disk are real, as in the tests of the correction itself; what fails, dies or acts in the
middle is put where the code under test calls out.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from personalscraper import former_files
from personalscraper.app.errors import AppConflict, RefusalCode
from personalscraper.app.tunnels.model import BlockReason, TunnelState
from personalscraper.app.tunnels.quarantine import QuarantineKept
from personalscraper.app.tunnels.staging import LibraryJournal, WriterRunning
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.former_files import KEPT_DIR, LeftKept
from personalscraper.lock import is_library_folder_held, library_folder_lock
from personalscraper.scraper.nfo_generator import NFOGenerator
from tests.unit.app.tunnels.test_correct_any_filed import (
    _CHOSEN,
    _content,
    _dies,
    _ids_said,
    _Unrecorded,
    chain,
    config,
    disk,
    filed,
)
from tests.unit.app.tunnels.test_decisions import _SYSTEM

__all__ = ["chain", "config", "disk", "filed"]

_Filed = Callable[[str], _Unrecorded]


def _refused(*_asked: object, **_options: object) -> None:
    """Refuse to write.

    Raises:
        OSError: Always.
    """
    raise OSError("no")


def _relaunch(medium: _Unrecorded) -> TunnelRunOutcome:
    """Run the correction again after its process died, as the supervisor's next pass does.

    Args:
        medium: The medium.

    Returns:
        How it ended.
    """
    journey = medium.journey
    if journey.state is not TunnelState.BLOCKED:
        journey.block(BlockReason.STEP_ERROR, {}, 9000)
        medium.medium.store.tunnels.save(journey)
    return medium.run()


def _killed_before_the_sheet(medium: _Unrecorded, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Correct a medium, its process killed once its files are apart and before its new sheet is written.

    Args:
        medium: The medium.
        monkeypatch: The test's monkeypatch.

    Returns:
        Its folder then.
    """
    medium.correct()
    with monkeypatch.context() as patched:
        patched.setattr(NFOGenerator, "generate_movie_nfo", _dies)
        patched.setattr(NFOGenerator, "generate_tvshow_nfo", _dies)
        with pytest.raises(SystemExit):
            medium.run()
    [folder] = [one for one in medium.folder.parent.iterdir() if one.is_dir()]
    return folder


class TestCutWhileTheyArePutBack:
    """The new sheet could not be written, and the files are on their way back when something stops them."""

    @pytest.mark.parametrize("kind", ["movie", "tvshow"])
    @pytest.mark.parametrize("step", [0, 1, 3])
    @pytest.mark.parametrize("how", ["killed", "refused"])
    def test_the_next_pass_loses_none_of_them(
        self, filed: _Filed, monkeypatch: pytest.MonkeyPatch, kind: str, step: int, how: str
    ) -> None:
        """Killed before one goes back, or one refused: what went back is moved out again before the new sheet.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
            kind: ``movie`` or ``tvshow``.
            step: How many had gone back.
            how: Whether the process dies there, or the disk refuses every move from there on.
        """
        medium = filed(kind)
        listed, before = medium.listed(), _content(medium.folder)
        medium.correct()
        done, move = iter(range(step)), former_files._move

        def moved(source: Path, target: Path) -> None:
            """Move out freely, and back until it is stopped."""
            if KEPT_DIR in source.parts and next(done, None) is None:
                (_dies if how == "killed" else _refused)()
            move(source, target)

        with monkeypatch.context() as patched:
            patched.setattr(former_files, "_move", moved)
            patched.setattr(NFOGenerator, "write_nfo", _refused)
            if how == "killed":
                with pytest.raises(SystemExit):
                    medium.run()
            else:
                assert medium.run() is TunnelRunOutcome.BLOCKED
        assert set(before.values()) <= set(_content(medium.disk).values())

        assert _relaunch(medium) is TunnelRunOutcome.DONE, medium.journey.block_details

        assert _ids_said(medium.now) == {str(_CHOSEN)}
        assert medium.kept() == {name: before[name] for name in listed}

    def test_the_mark_that_cannot_be_taken_off_leaves_them_apart(
        self, filed: _Filed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Were one put back under a place said whole, the next pass would write over it.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("tvshow")
        listed, before = medium.listed(), _content(medium.folder)
        medium.correct()
        write, whole = former_files.atomic_write_text, []

        def told(path: Path, text: str) -> None:
            """Write the record until it says the place whole, then no more."""
            if whole:
                _refused()
            write(path, text)
            whole.extend(["done"] if '"done"' in text else [])

        with monkeypatch.context() as patched:
            patched.setattr(former_files, "atomic_write_text", told)
            patched.setattr(NFOGenerator, "write_nfo", _refused)
            assert medium.run() is TunnelRunOutcome.BLOCKED
        assert medium.kept() == {name: before[name] for name in listed}

        assert _relaunch(medium) is TunnelRunOutcome.DONE, medium.journey.block_details
        assert medium.kept() == {name: before[name] for name in listed}

    def test_a_pass_that_goes_on_puts_back_what_the_one_before_moved(
        self, filed: _Filed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Killed after two moves, then refused its sheet: the folder has all its files, not the last ones only.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("tvshow")
        before = _content(medium.folder)
        medium.correct()
        done, move = iter(range(2)), former_files._move

        def moved(source: Path, target: Path) -> None:
            """Move two, then die."""
            if next(done, None) is None:
                _dies()
            move(source, target)

        with monkeypatch.context() as patched:
            patched.setattr(former_files, "_move", moved)
            with pytest.raises(SystemExit):
                medium.run()
        with monkeypatch.context() as patched:
            patched.setattr(NFOGenerator, "write_nfo", _refused)
            assert _relaunch(medium) is TunnelRunOutcome.BLOCKED

        [folder] = [one for one in medium.folder.parent.iterdir() if one.is_dir()]
        assert _content(folder) == before
        assert medium.kept() == {}


class TestASheetPutSince:
    """A person's sheet that came after the choice was shown bears the name the new one takes."""

    MINE = b"<tvshow><title>Written by hand</title></tvshow>"

    def test_between_a_pass_killed_and_the_next(self, filed: _Filed, monkeypatch: pytest.MonkeyPatch) -> None:
        """The place is said whole: nothing more was to move, and this one was written over.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("tvshow")
        former = (medium.folder / "tvshow.nfo").read_bytes()
        folder = _killed_before_the_sheet(medium, monkeypatch)
        (folder / "tvshow.nfo").write_bytes(self.MINE)

        assert _relaunch(medium) is TunnelRunOutcome.DONE, medium.journey.block_details

        assert _ids_said(medium.now) == {str(_CHOSEN)}
        assert {self.MINE, former} <= set(medium.kept().values())

    @pytest.mark.parametrize("bare", [False, True])
    def test_between_the_choice_and_its_turn(self, filed: _Filed, bare: bool) -> None:
        """Nobody was shown it, so nobody confirmed it moves; it is kept apart all the same.

        Args:
            filed: What files a medium.
            bare: Whether the folder held no file to show at all.
        """
        medium = filed("tvshow")
        (medium.folder / "tvshow.nfo").unlink()
        if bare:
            for name in medium.listed():
                (medium.folder / name).unlink()
        medium.correct()
        (medium.folder / "tvshow.nfo").write_bytes(self.MINE)

        assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

        assert _ids_said(medium.now) == {str(_CHOSEN)}
        assert medium.kept()["tvshow.nfo"] == self.MINE


class TestTwoActsAtOnce:
    """One place, one act: the second finds it held, and touches nothing."""

    def _during(self, monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, act: Callable[[], None]) -> None:
        """Have an act happen right before a call of the one under way, once.

        Args:
            monkeypatch: The test's monkeypatch.
            owner: What has the call.
            name: Its name.
            act: The other act.
        """
        real, left = getattr(owner, name), [act]

        def called(*asked: Any, **options: Any) -> Any:
            """Act, then go on."""
            if left:
                left.pop()()
            return real(*asked, **options)

        monkeypatch.setattr(owner, name, called)

    def test_a_deletion_during_a_correction_that_goes_on(self, filed: _Filed, monkeypatch: pytest.MonkeyPatch) -> None:
        """The place a killed pass left is listed; asked gone while the next pass fills it, it is refused.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("tvshow")
        listed, before = medium.listed(), _content(medium.folder)
        _killed_before_the_sheet(medium, monkeypatch)
        met: list[object] = []

        def deleted() -> None:
            """Ask it gone, as it is listed at that very moment."""
            [entry] = medium.quarantine.read(_SYSTEM)
            try:
                met.append(medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state))
            except WriterRunning as exc:
                met.append(exc)

        self._during(monkeypatch, NFOGenerator, "generate_tvshow_nfo", deleted)
        assert _relaunch(medium) is TunnelRunOutcome.DONE, medium.journey.block_details

        assert isinstance(met[0], WriterRunning)
        assert medium.kept() == {name: before[name] for name in listed}

    def test_a_deletion_during_a_return(self, filed: _Filed, monkeypatch: pytest.MonkeyPatch) -> None:
        """The files on their way back are not deleted under it.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("movie")
        before = _content(medium.folder)
        medium.correct()
        medium.run()
        met: list[object] = []

        def deleted() -> None:
            """Ask it gone, as it is listed at that very moment."""
            [entry] = medium.quarantine.read(_SYSTEM)
            try:
                met.append(medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state))
            except WriterRunning as exc:
                met.append(exc)

        self._during(monkeypatch, former_files, "_move", deleted)
        medium.give_back()

        assert isinstance(met[0], WriterRunning)
        assert set(before.values()) <= set(_content(medium.disk).values())

    def test_a_return_during_a_deletion(self, filed: _Filed, monkeypatch: pytest.MonkeyPatch) -> None:
        """What is being deleted is not given back in part.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        after = _content(medium.now)
        met: list[AppConflict] = []

        def given() -> None:
            """Ask them back."""
            with pytest.raises(AppConflict) as held:
                medium.give_back()
            met.append(held.value)

        [entry] = medium.quarantine.read(_SYSTEM)
        self._during(monkeypatch, LibraryJournal, "record", given)
        assert medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state).deleted

        assert met[0].code is RefusalCode.LIBRARY_LOCKED
        assert _content(medium.now) == after

    def test_a_correction_whose_place_is_held_waits_its_turn(
        self, filed: _Filed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing moves, and it goes on once the place is free.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("movie")
        before = _content(medium.disk)
        medium.correct()
        with closing(sqlite3.connect(medium.config.app_db_path)) as conn:
            [(choice,)] = conn.execute("SELECT resolution_json FROM scrape_decision").fetchall()
        key = json.loads(choice)["former"]["key"]
        monkeypatch.setattr("personalscraper.app.tunnels.kernels.CORRECTION_WAIT_S", 0.0)
        held = former_files.lock_of(medium.disk / KEPT_DIR / f"{key}-x")

        with library_folder_lock(held, medium.config.paths.data_dir, timeout=0):
            assert medium.run() is TunnelRunOutcome.LOCKED
        assert _content(medium.disk) == before

        assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    def test_the_folder_is_held_while_it_is_corrected(self, filed: _Filed, monkeypatch: pytest.MonkeyPatch) -> None:
        """The library's deletion takes that lock alone: without it, the folder went under the correction.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("movie")
        medium.correct()
        held: list[bool] = []
        self._during(
            monkeypatch,
            NFOGenerator,
            "generate_movie_nfo",
            lambda: held.append(is_library_folder_held(medium.folder, medium.config.paths.data_dir)),
        )
        medium.run()
        assert held == [True]
        assert not is_library_folder_held(medium.folder, medium.config.paths.data_dir)

    def test_a_folder_renamed_before_it_is_held(self, filed: _Filed, monkeypatch: pytest.MonkeyPatch) -> None:
        """A correction renamed it while the return waited: no folder of the former name is made for its files.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        kept, now = medium.kept(), medium.now
        self._during(monkeypatch, LibraryJournal, "reachable", lambda: now.rename(now.with_name("Elsewhere")))

        with pytest.raises(AppConflict):
            medium.give_back()

        assert not now.exists()
        assert medium.kept() == kept


class TestOnlyWhatWasShownIsDeleted:
    """A deletion takes the files it judged, one by one."""

    def _place(self, medium: _Unrecorded) -> Path:
        """The one place kept.

        Args:
            medium: The medium.

        Returns:
            It.
        """
        [place] = (medium.disk / KEPT_DIR).iterdir()
        return place

    @pytest.mark.parametrize("name", ["arrived.txt", "Autumn Quarry-poster.jpg"])
    def test_a_file_that_arrives_meanwhile_stays(
        self, filed: _Filed, monkeypatch: pytest.MonkeyPatch, name: str
    ) -> None:
        """New, or written over one that was shown: nobody saw it, and it is still there, listed.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
            name: Its name.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        [entry] = medium.quarantine.read(_SYSTEM)
        record, arrived = LibraryJournal.record, []

        def recorded(journal: LibraryJournal, path: Path, *said: Any, **options: Any) -> bool:
            """Journal the intent, a file arriving after what was judged."""
            if not arrived:
                arrived.append(self._place(medium) / name)
                arrived[0].write_bytes(b"nobody saw me")
            return record(journal, path, *said, **options)

        monkeypatch.setattr(LibraryJournal, "record", recorded)
        end = medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state)

        assert end.kept is QuarantineKept.FAILED and not end.deleted
        assert medium.kept() == {name: b"nobody saw me"}
        [left] = medium.quarantine.read(_SYSTEM)
        assert left.former and left.files == 1

    def test_a_link_to_a_folder_is_part_of_what_is_shown(self, filed: _Filed, tmp_path: Path) -> None:
        """Put there since the list was read, it changes the entry; confirmed, it goes and what it names stays.

        Args:
            filed: What files a medium.
            tmp_path: The test's folder.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        [entry] = medium.quarantine.read(_SYSTEM)
        named = tmp_path / "elsewhere"
        named.mkdir()
        (named / "mine.jpg").write_bytes(b"mine")
        os.symlink(named, self._place(medium) / "link")

        assert medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state).kept is QuarantineKept.CHANGED

        [entry] = medium.quarantine.read(_SYSTEM)
        assert medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state).deleted
        assert (named / "mine.jpg").read_bytes() == b"mine"

    def test_an_exchange_cut_short_is_ended_before_anything_goes(
        self, filed: _Filed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The image of today waits in the place, its folder without it: deleted there, it would be lost.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        today = medium.now / "Winter Harbour-landscape.jpg"
        today.write_bytes(b"chosen since")
        move = former_files._move

        def moved(source: Path, target: Path) -> None:
            """Take the image of today out of the way, then die."""
            if target == today:
                _dies()
            move(source, target)

        with monkeypatch.context() as patched:
            patched.setattr(former_files, "_move", moved)
            with pytest.raises(SystemExit):
                medium.give_back()
        assert not today.exists()
        [entry] = medium.quarantine.read(_SYSTEM)

        assert medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state).kept is QuarantineKept.CHANGED

        assert today.read_bytes() == b"chosen since"
        [entry] = medium.quarantine.read(_SYSTEM)
        assert medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state).deleted
        assert today.read_bytes() == b"chosen since"


def test_a_return_stopped_on_the_way_says_what_went_back(filed: _Filed, monkeypatch: pytest.MonkeyPatch) -> None:
    """One file refused: those that moved are said back, that one still kept.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
    """
    medium = filed("movie")
    medium.correct()
    medium.run()
    kept = medium.kept()
    move = former_files._move

    def moved(source: Path, target: Path) -> None:
        """Refuse the trailer alone."""
        if source.name == "Autumn Quarry (2018)-trailer.mp4":
            _refused()
        move(source, target)

    monkeypatch.setattr(former_files, "_move", moved)

    done = medium.give_back()

    assert set(done.back) == {"Winter Harbour-poster.jpg", "Winter Harbour-landscape.jpg"}
    assert dict(done.kept)["Autumn Quarry (2018)-trailer.mp4"] is LeftKept.NOT_MOVED
    assert medium.kept()["Autumn Quarry (2018)-trailer.mp4"] == kept["Autumn Quarry (2018)-trailer.mp4"]


def test_a_disk_away_is_named_with_what_is_kept(filed: _Filed) -> None:
    """What it keeps cannot be listed: it is said, or the page would call the list empty.

    Args:
        filed: What files a medium.
    """
    medium = filed("movie")
    medium.correct()
    medium.run()
    assert medium.quarantine.disks_away(_SYSTEM) == ()
    medium.mounted = False
    assert medium.quarantine.read(_SYSTEM) == ()
    assert set(medium.quarantine.disks_away(_SYSTEM)) == {one.id for one in medium.config.disks}

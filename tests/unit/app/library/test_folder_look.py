"""A folder read apart from the sheet: never an answer begun before the question, never a wait without end."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.library.folder_look import FolderLook, Looked
from personalscraper.core.image_file import ImageState

_UNREAD = Looked(None, False)


class _Disk:
    """A judge that remembers what it judged by size and date, over a disk that gives an image when it pleases."""

    def __init__(self) -> None:
        """Hold the disk."""
        self.free = threading.Event()
        self.reached = threading.Event()
        self.marks: dict[Path, tuple[tuple[int, int], ImageState]] = {}
        self.at_once = self.most = self.opened = 0
        self.raises: Exception | None = None

    def state(self, path: Path) -> ImageState:
        """Judge an image: a real one says so."""
        try:
            found = path.stat()
        except FileNotFoundError:
            return ImageState.ABSENT
        if (mark := self.marks.get(path)) is not None and mark[0] == (found.st_size, found.st_mtime_ns):
            return mark[1]
        state = ImageState.REAL if path.read_bytes().startswith(b"real") else ImageState.BROKEN
        self.at_once += 1
        self.opened += 1
        self.most = max(self.most, self.at_once)
        self.reached.set()
        self.free.wait(10)
        self.at_once -= 1
        if self.raises is not None:
            raise self.raises
        self.marks[path] = ((found.st_size, found.st_mtime_ns), state)
        return state

    def keep(self) -> None:
        """Keep nothing."""


@pytest.fixture
def disk() -> _Disk:
    """The disk, held."""
    return _Disk()


@pytest.fixture
def show(tmp_path: Path) -> Path:
    """One episode and its broken image."""
    season = tmp_path / "tv" / "Owl (2002)" / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E01 - A.mkv").write_bytes(b"x")
    (season / "S01E01 - A-thumb.jpg").write_bytes(b"broken")
    return season


def _asker(look: FolderLook, tmp_path: Path) -> Callable[[], Looked | None]:
    """Give the question a sheet asks."""
    return lambda: look.look([(str(tmp_path), "tv/Owl (2002)")], "show")


def _told(ask: Callable[[], Looked | None]) -> Looked:
    """Ask as the page does, until told."""
    until = time.monotonic() + 10
    while (found := ask()) is None:
        assert time.monotonic() < until
        time.sleep(0.01)
    return found


def _parts(found: Looked) -> set[object]:
    """The parts said to lack."""
    assert found.lacks is not None
    return {one.params["part"] for one in found.lacks}


@pytest.mark.parametrize("ended", [False, True], ids=["still running", "ended, told to nobody"])
def test_an_image_written_during_the_reading_is_never_said_missing(
    disk: _Disk, show: Path, tmp_path: Path, ended: bool
) -> None:
    """The rescrape replaces the image IN PLACE, which no date of its folder shows, then the sheet is asked again."""
    ask = _asker(FolderLook(lambda: disk, wait_s=0.05), tmp_path)
    assert ask() is None
    assert disk.reached.wait(10)
    if ended:
        disk.free.set()
        while not disk.marks:
            time.sleep(0.01)
        time.sleep(0.1)

    (show / "S01E01 - A-thumb.jpg").write_bytes(b"real, written since")
    first = ask()
    disk.free.set()

    assert "episode_image" not in _parts(first if first is not None else _told(ask))


def test_many_tabs_make_one_reading_at_a_time_and_each_is_told(disk: _Disk, show: Path, tmp_path: Path) -> None:
    """Twenty tabs, asking again each: one image opened once, and nobody left waiting."""
    ask = _asker(FolderLook(lambda: disk, wait_s=0.05), tmp_path)
    told: list[Looked] = []
    tabs = [threading.Thread(target=lambda: told.append(_told(ask))) for _ in range(20)]
    for tab in tabs:
        tab.start()
    assert disk.reached.wait(10)
    disk.free.set()
    for tab in tabs:
        tab.join(10)

    assert (len(told), disk.most, disk.opened) == (20, 1, 1)


def test_a_disk_that_never_answers_is_said_and_may_be_tried_again(disk: _Disk, show: Path, tmp_path: Path) -> None:
    """Past the bound the folder is said unread; a later sheet reads it, and what the first one finds is not told."""
    ask = _asker(FolderLook(lambda: disk, wait_s=0.02, stuck_after_s=0.2), tmp_path)
    assert ask() is None
    assert _told(ask) == _UNREAD

    assert ask() is None, "tried again"
    disk.free.set()
    assert "episode_image" in _parts(_told(ask))


def test_a_dead_disk_holds_no_more_than_three_threads(disk: _Disk, show: Path, tmp_path: Path) -> None:
    """Each try leaves one behind: past three the folder is said unread at once, until the disk gives one back."""
    ask = _asker(FolderLook(lambda: disk, wait_s=0.01, stuck_after_s=0.05), tmp_path)
    for _ in range(5):
        assert _told(ask) == _UNREAD
    assert disk.at_once == 3
    disk.free.set()


def test_a_thread_that_does_not_start_leaves_no_reading_behind(
    disk: _Disk, show: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder is said unread, and read the next time."""
    ask = _asker(FolderLook(lambda: disk), tmp_path)
    disk.free.set()

    def refused(_self: threading.Thread) -> None:
        """Refuse, as a machine out of threads."""
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as machine:
        machine.setattr(threading.Thread, "start", refused)
        assert ask() == _UNREAD
    assert "episode_image" in _parts(_told(ask))


def test_a_folder_never_read_in_time_is_said_after_a_few_tries(
    disk: _Disk, show: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every reading outlasts every wait, held until its sheet gave up: the page is told so, and stops asking."""
    ask = _asker(FolderLook(lambda: disk, wait_s=0.01, again_wait_s=0.01), tmp_path)
    readings: list[threading.Thread] = []

    def held(_path: Path) -> ImageState:
        """Judge once the sheet gave up: a time slept would race a sheet that wakes late."""
        readings.append(threading.current_thread())
        disk.reached.set()
        assert disk.free.wait(10)
        return ImageState.REAL

    monkeypatch.setattr(disk, "state", held)
    for _ in range(3):
        disk.free.clear()
        disk.reached.clear()
        assert ask() is None
        assert disk.reached.wait(10)
        disk.free.set()
        readings[-1].join(10)

    assert ask() == _UNREAD
    assert len(set(readings)) == 3


def test_the_sheet_asked_again_waits_for_the_reading_that_only_lists(
    disk: _Disk, show: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The images were judged, the listing alone outlasts the first wait: one question more is enough, by one judge."""
    judges: list[int] = []

    def judging() -> _Disk:
        """Count the judges: a second one would judge every image anew where none can be remembered."""
        judges.append(1)
        return disk

    ask = _asker(FolderLook(judging, wait_s=0.01), tmp_path)
    # HELD UNTIL THE FIRST ANSWER WAS GIVEN, never a delay: a loaded machine outlasted one.
    answered = threading.Event()
    monkeypatch.setattr(disk, "state", lambda _path: ImageState.REAL if answered.wait(10) else None)
    ended = threading.Event()
    monkeypatch.setattr(disk, "keep", ended.set)
    assert ask() is None
    answered.set()
    assert ended.wait(10)
    time.sleep(0.1)

    assert ask() is not None
    assert judges == [1]


def test_what_the_reading_raised_is_raised_to_the_sheet(disk: _Disk, show: Path, tmp_path: Path) -> None:
    """A defect is not a folder being read for ever."""
    disk.raises = ValueError("a defect")
    disk.free.set()
    with pytest.raises(ValueError, match="a defect"):
        _told(_asker(FolderLook(lambda: disk), tmp_path))

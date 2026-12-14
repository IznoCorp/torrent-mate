"""Tests for the per-item tunnel lock, the per-disk dispatch lock (K4b P6) and the library folder locks.

The tunnel lock is of the scrape-resolve family: one ``<sha1(staging_path)>.lock`` per staging
item under ``<data_dir>/locks/tunnel/``, claimed first and then checked against
``pipeline.lock``, and :func:`acquire_pipeline_lock` backs off from a live one as it does from
a live resolve. The real lock files are written on disk:

* a *live* pid = the current process pid (``os.getpid()``) — ``os.kill(pid, 0)`` succeeds.
* a *dead* pid = ``999999999`` (the ``tests/test_lock.py`` convention) — the lock is stale.

The per-disk dispatch lock is a blocking flock on ``<data_dir>/locks/disk/<disk_id>.lock``: two
holders on one disk serialise, holders on two disks run side by side. The library folder lock is the same
flock, one file per folder under ``<data_dir>/locks/library/``: two holders of one folder serialise, of two
folders do not.
"""

from __future__ import annotations

import errno
import hashlib
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

import pytest

import personalscraper.lock
from personalscraper.core.sqlite import SqliteLockError
from personalscraper.lock import (
    acquire_pipeline_lock,
    acquire_tunnel_lock,
    any_library_folder_held,
    any_tunnel_active,
    dispatch_disk_lock,
    is_dispatch_disk_lock_held,
    is_lock_held,
    library_folder_lock,
    library_folders_lock,
    release_tunnel_lock,
    release_tunnel_locks_of,
    scrape_locks_dir_for,
    tunnel_locks_dir_for,
)
from tests.conftest import LoggedEvents

#: A pid that is guaranteed not to belong to any live process.
_DEAD_PID = "999999999"

#: How long a test waits for a thread to reach a point it must reach.
_REACH_S = 5.0

#: How long a test watches a thread that must NOT get through.
_BLOCKED_S = 0.3


# ---------------------------------------------------------------------------
# The tunnel lock against pipeline.lock
# ---------------------------------------------------------------------------


def test_tunnel_locks_dir_for_computes_path(tmp_path: Path) -> None:
    """The tunnel locks live beside the scrape locks, under ``<data_dir>/locks/tunnel/``."""
    result = tunnel_locks_dir_for(tmp_path)

    assert result == tmp_path / "locks" / "tunnel"
    assert result.parent == scrape_locks_dir_for(tmp_path).parent
    assert not result.exists()


def test_pipeline_lock_backs_off_when_a_tunnel_lock_is_live(tmp_path: Path) -> None:
    """A live tunnel lock makes ``acquire_pipeline_lock`` refuse, and leave no ``pipeline.lock``."""
    pipeline_lock = tmp_path / "pipeline.lock"
    tunnel_dir = tunnel_locks_dir_for(tmp_path)
    tunnel_dir.mkdir(parents=True)
    (tunnel_dir / "abc123.lock").write_text(str(os.getpid()))

    assert acquire_pipeline_lock(pipeline_lock, scrape_locks_dir_for(tmp_path)) is False
    assert not pipeline_lock.exists()


def test_pipeline_lock_is_taken_over_a_stale_tunnel_lock(tmp_path: Path) -> None:
    """A tunnel lock left by a dead worker does not block the pipeline."""
    pipeline_lock = tmp_path / "pipeline.lock"
    tunnel_dir = tunnel_locks_dir_for(tmp_path)
    tunnel_dir.mkdir(parents=True)
    (tunnel_dir / "dead.lock").write_text(_DEAD_PID)

    assert acquire_pipeline_lock(pipeline_lock, scrape_locks_dir_for(tmp_path)) is True
    assert pipeline_lock.read_text().strip() == str(os.getpid())


def test_a_stale_tunnel_lock_is_reclaimed(tmp_path: Path) -> None:
    """A dead worker's lock on the same staging item is reclaimed by the next tunnel."""
    pipeline_lock = tmp_path / "pipeline.lock"
    tunnel_dir = tunnel_locks_dir_for(tmp_path)
    staging_path = tmp_path / "staging" / "Dune (2021)"
    first = acquire_tunnel_lock(staging_path, lambda: is_lock_held(pipeline_lock), tunnel_dir)
    assert first is not None
    first.write_text(_DEAD_PID)

    second = acquire_tunnel_lock(staging_path, lambda: is_lock_held(pipeline_lock), tunnel_dir)

    assert second == first
    assert second.read_text().strip() == str(os.getpid())


def test_a_tunnel_lock_is_refused_while_pipeline_lock_is_held(tmp_path: Path) -> None:
    """Claim first, then check: a live ``pipeline.lock`` refuses the tunnel and leaves no item lock."""
    pipeline_lock = tmp_path / "pipeline.lock"
    pipeline_lock.write_text(str(os.getpid()))
    tunnel_dir = tunnel_locks_dir_for(tmp_path)

    assert acquire_tunnel_lock(tmp_path / "item-a", lambda: is_lock_held(pipeline_lock), tunnel_dir) is None
    assert list(tunnel_dir.glob("*.lock")) == []


def test_two_items_lock_side_by_side_and_one_item_once(tmp_path: Path) -> None:
    """Two staging items take two locks; a second lock on the same item is refused."""
    pipeline_lock = tmp_path / "pipeline.lock"
    tunnel_dir = tunnel_locks_dir_for(tmp_path)

    lock_a = acquire_tunnel_lock(tmp_path / "item-a", lambda: is_lock_held(pipeline_lock), tunnel_dir)
    lock_b = acquire_tunnel_lock(tmp_path / "item-b", lambda: is_lock_held(pipeline_lock), tunnel_dir)

    assert lock_a is not None
    assert lock_b is not None
    assert lock_a != lock_b
    assert acquire_tunnel_lock(tmp_path / "item-a", lambda: is_lock_held(pipeline_lock), tunnel_dir) is None
    assert any_tunnel_active(tunnel_dir) is True


def test_a_released_tunnel_lock_lets_the_pipeline_in(tmp_path: Path) -> None:
    """Once the tunnel releases its item, ``acquire_pipeline_lock`` succeeds."""
    pipeline_lock = tmp_path / "pipeline.lock"
    tunnel_dir = tunnel_locks_dir_for(tmp_path)
    item_lock = acquire_tunnel_lock(tmp_path / "item-a", lambda: is_lock_held(pipeline_lock), tunnel_dir)
    assert item_lock is not None

    release_tunnel_lock(item_lock)

    assert not item_lock.exists()
    assert any_tunnel_active(tunnel_dir) is False
    assert acquire_pipeline_lock(pipeline_lock, scrape_locks_dir_for(tmp_path)) is True


def test_any_tunnel_active_on_a_missing_dir_is_false(tmp_path: Path) -> None:
    """No tunnel ever ran: the directory is absent and nothing is active."""
    assert any_tunnel_active(tunnel_locks_dir_for(tmp_path)) is False


# ---------------------------------------------------------------------------
# The per-disk dispatch lock
# ---------------------------------------------------------------------------


class _Holder(threading.Thread):
    """A thread that takes ``dispatch_disk_lock`` on one disk and keeps it until told to go."""

    def __init__(self, disk_id: str, data_dir: Path) -> None:
        """Prepare the holder.

        Args:
            disk_id: The disk to lock.
            data_dir: The pipeline data directory.
        """
        super().__init__(daemon=True)
        self._disk_id = disk_id
        self._data_dir = data_dir
        self.inside = threading.Event()
        self.leave = threading.Event()

    def run(self) -> None:
        """Take the lock, signal it, wait to be told to leave, release it."""
        with dispatch_disk_lock(self._disk_id, self._data_dir):
            self.inside.set()
            self.leave.wait(_REACH_S)


def test_a_holder_releases_its_own_tunnel_locks_only(tmp_path: Path) -> None:
    """``release_tunnel_locks_of``: the caller's locks go, another process's stays (K4b P21, a kill's leftovers)."""
    locks_dir = tunnel_locks_dir_for(tmp_path)
    own = acquire_tunnel_lock(Path("tunnel-1"), lambda: False, locks_dir)
    assert own is not None
    foreign = locks_dir / "foreign.lock"
    foreign.write_text(_DEAD_PID)

    assert release_tunnel_locks_of(os.getpid(), locks_dir) == 1

    assert not own.exists()
    assert foreign.exists()


def test_the_disk_lock_lives_under_the_data_dir(tmp_path: Path) -> None:
    """The lock file is ``<data_dir>/locks/disk/<disk_id>.lock``."""
    with dispatch_disk_lock("disk1", tmp_path):
        assert (tmp_path / "locks" / "disk" / "disk1.lock").exists()


def test_two_holders_on_one_disk_serialise(tmp_path: Path) -> None:
    """The second holder of a disk waits until the first leaves, then gets in."""
    first = _Holder("disk1", tmp_path)
    second = _Holder("disk1", tmp_path)
    first.start()
    assert first.inside.wait(_REACH_S)

    second.start()
    assert not second.inside.wait(_BLOCKED_S)

    first.leave.set()
    assert second.inside.wait(_REACH_S)
    second.leave.set()
    first.join(_REACH_S)
    second.join(_REACH_S)


def test_holders_on_two_disks_do_not_wait_for_each_other(tmp_path: Path) -> None:
    """A holder of disk2 gets in while disk1 is held."""
    first = _Holder("disk1", tmp_path)
    other = _Holder("disk2", tmp_path)
    first.start()
    assert first.inside.wait(_REACH_S)

    other.start()
    assert other.inside.wait(_REACH_S)
    assert not first.leave.is_set()

    first.leave.set()
    other.leave.set()
    first.join(_REACH_S)
    other.join(_REACH_S)


def test_a_holder_that_waits_for_its_disk_says_so(tmp_path: Path, logged_events: LoggedEvents) -> None:
    """A second holder of a held disk logs that it waits for the lock, naming the disk."""
    first = _Holder("disk1", tmp_path)
    second = _Holder("disk1", tmp_path)
    with logged_events() as events:
        first.start()
        assert first.inside.wait(_REACH_S)
        second.start()
        assert not second.inside.wait(_BLOCKED_S)
        first.leave.set()
        assert second.inside.wait(_REACH_S)
        second.leave.set()
        first.join(_REACH_S)
        second.join(_REACH_S)

    waiting = [e for e in events if e["event"] == "dispatch.disk_lock_waiting"]
    assert len(waiting) == 1
    assert waiting[0]["disk_id"] == "disk1"


def test_a_free_disk_is_taken_without_a_wait_line(tmp_path: Path, logged_events: LoggedEvents) -> None:
    """A disk nobody holds is taken at once: no waiting line."""
    with logged_events() as events, dispatch_disk_lock("disk1", tmp_path):
        pass

    assert [e for e in events if e["event"] == "dispatch.disk_lock_waiting"] == []


def test_a_disk_is_being_filed_onto_while_its_lock_is_held(tmp_path: Path) -> None:
    """The probe answers held under the disk's lock and free once it is released."""
    with dispatch_disk_lock("disk1", tmp_path):
        assert is_dispatch_disk_lock_held("disk1", tmp_path)
    assert not is_dispatch_disk_lock_held("disk1", tmp_path)
    assert not is_dispatch_disk_lock_held("disk2", tmp_path)


def test_a_sidecar_left_by_a_crashed_holder_holds_nothing(tmp_path: Path) -> None:
    """A crash leaves its sidecar: whatever pid it names, dead or reused by a live process, the lock is free."""
    disk_locks = tmp_path / "locks" / "disk"
    disk_locks.mkdir(parents=True)
    (disk_locks / "disk1.lock").write_text("")
    for pid in (_DEAD_PID, str(os.getpid())):
        (disk_locks / "disk1.lock.json").write_text(f'{{"pid": {pid}, "started_at": 0, "hostname": "h"}}')
        assert not is_dispatch_disk_lock_held("disk1", tmp_path)


# ---------------------------------------------------------------------------
# The library folder locks
# ---------------------------------------------------------------------------

_FOLDER_A = Path("/Volumes/Disk1/Movies/Dune (2021)")
_FOLDER_B = Path("/Volumes/Disk1/Movies/Arrival (2016)")


class _FolderHolder(threading.Thread):
    """A thread that holds ``library_folder_lock`` on one folder until told to go."""

    def __init__(self, folder: Path, data_dir: Path) -> None:
        """Prepare the holder.

        Args:
            folder: The folder to lock.
            data_dir: The pipeline data directory.
        """
        super().__init__(daemon=True)
        self._folder = folder
        self._data_dir = data_dir
        self.inside = threading.Event()
        self.leave = threading.Event()

    def run(self) -> None:
        """Take the lock, signal it, wait to be told to leave, release it."""
        with library_folder_lock(self._folder, self._data_dir, timeout=_REACH_S):
            self.inside.set()
            self.leave.wait(_REACH_S)


def test_the_folder_lock_lives_under_the_data_dir_by_the_sha1_of_the_folder(tmp_path: Path) -> None:
    """The lock file is ``<data_dir>/locks/library/<sha1(folder)>.lock``."""
    digest = hashlib.sha1(str(_FOLDER_A).casefold().encode()).hexdigest()
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        assert (tmp_path / "locks" / "library" / f"{digest}.lock").exists()


def test_two_holders_of_one_folder_serialise(tmp_path: Path) -> None:
    """The second holder of a folder waits until the first leaves, then gets in."""
    first = _FolderHolder(_FOLDER_A, tmp_path)
    second = _FolderHolder(_FOLDER_A, tmp_path)
    first.start()
    assert first.inside.wait(_REACH_S)

    second.start()
    assert not second.inside.wait(_BLOCKED_S)

    first.leave.set()
    assert second.inside.wait(_REACH_S)
    second.leave.set()
    first.join(_REACH_S)
    second.join(_REACH_S)


def test_holders_of_two_folders_do_not_wait_for_each_other(tmp_path: Path) -> None:
    """A holder of folder B gets in while folder A is held."""
    first = _FolderHolder(_FOLDER_A, tmp_path)
    other = _FolderHolder(_FOLDER_B, tmp_path)
    first.start()
    assert first.inside.wait(_REACH_S)

    other.start()
    assert other.inside.wait(_REACH_S)
    assert not first.leave.is_set()

    first.leave.set()
    other.leave.set()
    first.join(_REACH_S)
    other.join(_REACH_S)


def test_a_folder_held_is_refused_at_once_with_no_timeout(tmp_path: Path) -> None:
    """``timeout=0`` raises on a held folder instead of waiting; the same folder is the same lock however spelled."""
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        with pytest.raises(SqliteLockError):
            with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
                pass
        respelled = Path(str(_FOLDER_A).upper() + "/../Dune (2021)")
        with pytest.raises(SqliteLockError):
            with library_folder_lock(respelled, tmp_path, timeout=0):
                pass
        with library_folder_lock(_FOLDER_B, tmp_path, timeout=0):
            pass


def test_a_folder_held_past_the_timeout_is_refused(tmp_path: Path) -> None:
    """A holder that outlasts the wait's bound refuses the second."""
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        with pytest.raises(SqliteLockError):
            with library_folder_lock(_FOLDER_A, tmp_path, timeout=_BLOCKED_S):
                pass


def test_a_holder_that_waits_for_its_folder_says_so(tmp_path: Path, logged_events: LoggedEvents) -> None:
    """A second holder of a held folder logs that it waits, naming the folder; a free folder logs nothing."""
    with logged_events() as events:
        with library_folder_lock(_FOLDER_B, tmp_path, timeout=0):
            pass
        first = _FolderHolder(_FOLDER_A, tmp_path)
        second = _FolderHolder(_FOLDER_A, tmp_path)
        first.start()
        assert first.inside.wait(_REACH_S)
        second.start()
        assert not second.inside.wait(_BLOCKED_S)
        first.leave.set()
        assert second.inside.wait(_REACH_S)
        second.leave.set()
        first.join(_REACH_S)
        second.join(_REACH_S)

    waiting = [e for e in events if e["event"] == "dispatch.library_folder_lock_waiting"]
    assert len(waiting) == 1
    assert waiting[0]["folder"] == str(_FOLDER_A)


_KILLED_HOLDER = """
import os, sys
from pathlib import Path
from personalscraper.lock import library_folder_lock

with library_folder_lock(Path(sys.argv[1]), Path(sys.argv[2]), timeout=0):
    print("held", flush=True)
    sys.stdin.readline()
    os._exit(0)  # killed outright: the lock's context never exits, its sidecar stays
"""


def test_a_holder_killed_outright_frees_its_folder(tmp_path: Path) -> None:
    """A child process holds the folder, then ``os._exit``s without releasing it: the folder is free again."""
    child = subprocess.Popen(
        [sys.executable, "-c", _KILLED_HOLDER, str(_FOLDER_A), str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        # The package under test, not another checkout the interpreter may have installed.
        env={**os.environ, "PYTHONPATH": str(Path(personalscraper.lock.__file__).parents[1])},
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "held"
        with pytest.raises(SqliteLockError):
            with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
                pass

        assert child.stdin is not None
        child.stdin.write("\n")
        child.stdin.flush()
        assert child.wait(_REACH_S) == 0
    finally:
        child.kill()

    sidecars = list((tmp_path / "locks" / "library").glob("*.lock.json"))
    assert len(sidecars) == 1  # the killed holder's, left behind
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        pass


def test_the_probe_reads_held_then_free(tmp_path: Path) -> None:
    """``any_library_folder_held``: held under a folder's lock, free once it is released, free before any."""
    assert not any_library_folder_held(tmp_path)
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        assert any_library_folder_held(tmp_path)
    assert not any_library_folder_held(tmp_path)


def test_the_probe_reads_one_held_folder_among_free_ones(tmp_path: Path) -> None:
    """Every folder's file is probed: one held among several that were taken and released reads held."""
    with library_folder_lock(_FOLDER_B, tmp_path, timeout=0):
        pass
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        assert any_library_folder_held(tmp_path)


def test_a_sidecar_left_by_a_crashed_folder_holder_holds_nothing(tmp_path: Path) -> None:
    """The probe trusts the kernel's flock: a sidecar naming a dead or reused pid holds nothing."""
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        pass
    (lock_file,) = (tmp_path / "locks" / "library").glob("*.lock")
    for pid in (_DEAD_PID, str(os.getpid())):
        lock_file.with_name(lock_file.name + ".json").write_text(f'{{"pid": {pid}, "started_at": 0, "hostname": "h"}}')
        assert not any_library_folder_held(tmp_path)


def test_pipeline_lock_backs_off_while_a_library_folder_is_held(tmp_path: Path) -> None:
    """A deletion holds its folders and takes no file: a pipeline holder backs off from them, leaving no file."""
    pipeline_lock = tmp_path / "pipeline.lock"

    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        assert acquire_pipeline_lock(pipeline_lock, scrape_locks_dir_for(tmp_path)) is False
        assert not pipeline_lock.exists()

    assert acquire_pipeline_lock(pipeline_lock, scrape_locks_dir_for(tmp_path)) is True


def test_an_unreadable_folder_lock_never_reads_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """EMFILE / EACCES on a folder's lock file: the probe cannot tell, so it reads held (review-1286-r1)."""
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        pass
    real_open = os.open
    for code in (errno.EMFILE, errno.EACCES):

        def refuse(path: str | os.PathLike[str], *args: int, _code: int = code, **kwargs: int) -> int:
            if str(path).endswith(".lock"):
                raise OSError(_code, os.strerror(_code))
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(os, "open", refuse)

        assert any_library_folder_held(tmp_path), os.strerror(code)

    monkeypatch.setattr(os, "open", real_open)
    assert not any_library_folder_held(tmp_path)


def test_a_folder_lock_that_vanishes_between_the_listing_and_the_open_is_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENOENT is the one error that reads free: a lock file that is no longer there holds nothing."""
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        pass
    real_open = os.open

    def gone(path: str | os.PathLike[str], *args: int, **kwargs: int) -> int:
        if str(path).endswith(".lock"):
            raise FileNotFoundError(errno.ENOENT, "gone", str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", gone)

    assert not any_library_folder_held(tmp_path)


def test_a_folder_locks_directory_that_cannot_be_listed_never_reads_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The directory of the folder locks cannot be listed (EACCES): the probe cannot tell, so it reads held."""
    with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
        pass

    def refuse(path: object = ".") -> object:
        raise PermissionError(errno.EACCES, "denied", str(path))

    monkeypatch.setattr(os, "scandir", refuse)

    assert any_library_folder_held(tmp_path)


class _Pauses:
    """A clock that sleeping advances, running what a test hangs on each pause."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0
        self.slept: list[float] = []
        self.on_sleep: list[Callable[[], None]] = []

    def sleep(self, seconds: float) -> None:
        """Advance the clock, then run the hooks."""
        self.slept.append(seconds)
        self.now += seconds
        for hook in list(self.on_sleep):
            hook()

    def clock(self) -> float:
        """Read the clock."""
        return self.now


def test_the_folders_are_held_together_and_given_back_together(tmp_path: Path) -> None:
    """Several folders held for one block: each is held inside it, none after it."""
    with library_folders_lock([_FOLDER_B, _FOLDER_A], tmp_path, timeout=0):
        for folder in (_FOLDER_A, _FOLDER_B):
            with pytest.raises(SqliteLockError), library_folder_lock(folder, tmp_path, timeout=0):
                pass
    for folder in (_FOLDER_A, _FOLDER_B):
        with library_folder_lock(folder, tmp_path, timeout=0):
            pass


def test_two_spellings_of_one_folder_are_held_once(tmp_path: Path) -> None:
    """The index and the resolved path of one folder share a lock: holding both never waits for itself."""
    respelled = Path(str(_FOLDER_A).upper())

    with library_folders_lock([_FOLDER_A, respelled, _FOLDER_A], tmp_path, timeout=0):
        pass


def test_a_folder_held_for_a_while_is_waited_for_within_the_bound(tmp_path: Path) -> None:
    """The holder lets go at the second pause: the folders are held, nothing past the bound was slept."""
    pauses = _Pauses()
    holder = ExitStack()
    holder.enter_context(library_folder_lock(_FOLDER_B, tmp_path, timeout=0))
    pauses.on_sleep.append(lambda: holder.close() if len(pauses.slept) == 2 else None)
    try:
        with library_folders_lock(
            [_FOLDER_A, _FOLDER_B], tmp_path, timeout=30, sleep=pauses.sleep, monotonic=pauses.clock
        ):
            assert len(pauses.slept) == 2
    finally:
        holder.close()


def test_a_folder_held_past_the_bound_raises_and_gives_back_what_it_took(tmp_path: Path) -> None:
    """Still held at the bound: ``SqliteLockError`` after the bound, the folders taken before it free again."""
    pauses = _Pauses()
    with library_folder_lock(_FOLDER_B, tmp_path, timeout=0):
        with pytest.raises(SqliteLockError):
            with library_folders_lock(
                [_FOLDER_A, _FOLDER_B], tmp_path, timeout=3, sleep=pauses.sleep, monotonic=pauses.clock
            ):
                pytest.fail("the block ran with a folder held by another")
        assert 3 <= sum(pauses.slept) < 4
        with library_folder_lock(_FOLDER_A, tmp_path, timeout=0):
            pass


def test_a_writer_that_cannot_be_read_leaves_no_item_lock(tmp_path: Path) -> None:
    """The check after the claim raised: the claim is released, so the item is not locked for ever."""
    tunnel_dir = tunnel_locks_dir_for(tmp_path)

    def unreadable() -> bool:
        raise OSError("app.db is locked")

    with pytest.raises(OSError, match="app.db is locked"):
        acquire_tunnel_lock(tmp_path / "item-a", unreadable, tunnel_dir)

    assert not any_tunnel_active(tunnel_dir)


def test_a_writer_alive_refuses_the_tunnel_lock_without_any_file(tmp_path: Path) -> None:
    """The writer is whatever the caller reads: no ``pipeline.lock`` need exist, and the claim is not kept."""
    tunnel_dir = tunnel_locks_dir_for(tmp_path)

    assert acquire_tunnel_lock(tmp_path / "item-a", lambda: True, tunnel_dir) is None
    assert not any_tunnel_active(tunnel_dir)

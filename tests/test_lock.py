"""Tests for personalscraper.lock — PID-based pipeline lock file."""

import os
import signal
import subprocess
import sys
import time
from contextlib import nullcontext

import pytest

from personalscraper import lock
from personalscraper.lock import (
    PARENT_LOCK_ENV,
    acquire_lock,
    acquire_pipeline_lock,
    command_under_parent_lock,
    is_lock_held,
    release_lock,
)


def test_acquire_creates_lock(tmp_path):
    """acquire_lock creates a lock file containing the current PID."""
    lock_file = tmp_path / "pipeline.lock"
    assert acquire_lock(lock_file)
    assert lock_file.exists()
    assert lock_file.read_text().strip() == str(os.getpid())


def test_release_removes_lock(tmp_path):
    """release_lock deletes the lock file."""
    lock_file = tmp_path / "pipeline.lock"
    acquire_lock(lock_file)
    release_lock(lock_file)
    assert not lock_file.exists()


def test_stale_lock_detected(tmp_path):
    """A lock from a dead process is treated as stale and overwritten."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text("999999999")  # Non-existent PID
    assert acquire_lock(lock_file)
    assert lock_file.read_text().strip() == str(os.getpid())


def test_live_lock_blocks(tmp_path):
    """A lock from a live process (ourselves) blocks acquisition."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text(str(os.getpid()))  # Our own PID — alive
    assert not acquire_lock(lock_file)


def test_release_missing_file(tmp_path):
    """Releasing a non-existent lock does not raise."""
    lock_file = tmp_path / "pipeline.lock"
    release_lock(lock_file)  # Should not raise


def test_acquire_creates_parent_dir(tmp_path):
    """acquire_lock creates parent directory if missing."""
    lock_file = tmp_path / "subdir" / "pipeline.lock"
    assert acquire_lock(lock_file)
    assert lock_file.exists()


def test_invalid_pid_in_lock(tmp_path):
    """A lock with invalid content is treated as stale."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text("not_a_number")
    assert acquire_lock(lock_file)


def test_toctou_race_lost(tmp_path, monkeypatch):
    """Simulate the narrow race between exists() and O_CREAT|O_EXCL.

    Pre-create the lock file after forcing exists() to report False, so
    acquire_lock passes the stale-check path and reaches os.open(),
    which fails with FileExistsError — the code path that keeps two
    racing processes from both thinking they own the lock.
    """
    lock_file = tmp_path / "pipeline.lock"
    # Competitor PID owns the lock from their perspective
    lock_file.write_text(str(os.getpid() + 1))

    from pathlib import Path as _Path

    real_exists = _Path.exists

    def _fake_exists(self, *args, **kwargs):
        # Hide the lock from the stale-check phase only, keep default
        # behaviour for every other path (mkdir -> exists_ok handling etc.)
        if self == lock_file:
            return False
        return real_exists(self, *args, **kwargs)

    monkeypatch.setattr(_Path, "exists", _fake_exists)

    assert acquire_lock(lock_file) is False
    # Competitor's lock content is preserved — we did not overwrite it
    assert lock_file.read_text().strip() == str(os.getpid() + 1)


def test_default_lock_file_uses_config(tmp_path, monkeypatch):
    """_default_lock_file derives lock path from configured paths.data_dir."""
    from unittest.mock import MagicMock

    fake_config = MagicMock()
    fake_config.paths.data_dir = tmp_path / "data"

    monkeypatch.setattr("personalscraper.conf.loader.resolve_config_path", lambda: tmp_path / "config")
    monkeypatch.setattr("personalscraper.conf.loader.load_config", lambda _path: fake_config)

    from personalscraper.lock import _default_lock_file

    result = _default_lock_file()
    assert result == tmp_path / "data" / "pipeline.lock"


def test_acquire_lock_uses_default_when_none(tmp_path, monkeypatch):
    """acquire_lock(None) falls back to _default_lock_file()."""
    target = tmp_path / "default.lock"

    monkeypatch.setattr("personalscraper.lock._default_lock_file", lambda: target)

    assert acquire_lock(None) is True
    assert target.exists()
    # Cleanup via release_lock(None) — also exercises default path
    monkeypatch.setattr("personalscraper.lock._default_lock_file", lambda: target)
    release_lock(None)
    assert not target.exists()


def test_acquire_lock_permission_error_other_user(tmp_path, monkeypatch):
    """A live lock owned by another user (PermissionError on os.kill) blocks acquisition."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text("12345")

    def _raise_permission(_pid, _sig):
        raise PermissionError("not allowed")

    monkeypatch.setattr("personalscraper.lock.os.kill", _raise_permission)

    assert acquire_lock(lock_file) is False
    # Lock file untouched
    assert lock_file.read_text().strip() == "12345"


# ---------------------------------------------------------------------------
# is_lock_held — read-only probe (5 direct tests)
# ---------------------------------------------------------------------------


def test_is_lock_held_missing_file_returns_false(tmp_path):
    """is_lock_held returns False when the lock file does not exist."""
    lock_file = tmp_path / "pipeline.lock"
    assert is_lock_held(lock_file) is False


def test_is_lock_held_corrupt_pid_returns_false(tmp_path):
    """is_lock_held returns False when the lock file contains non-integer text."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text("not_a_number")
    assert is_lock_held(lock_file) is False


def test_is_lock_held_stale_dead_pid_returns_false(tmp_path, monkeypatch):
    """is_lock_held returns False when the stored PID belongs to a dead process."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text(str(os.getpid()))

    def _raise_process_lookup(_pid, _sig):
        raise ProcessLookupError("no such process")

    monkeypatch.setattr("personalscraper.lock.os.kill", _raise_process_lookup)
    assert is_lock_held(lock_file) is False


def test_is_lock_held_live_pid_returns_true(tmp_path):
    """is_lock_held returns True when the stored PID is the current process."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text(str(os.getpid()))
    assert is_lock_held(lock_file) is True


def test_is_lock_held_permission_error_returns_true(tmp_path, monkeypatch):
    """is_lock_held returns True on PermissionError — lock held by another user."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text("12345")

    def _raise_permission(_pid, _sig):
        raise PermissionError("not allowed")

    monkeypatch.setattr("personalscraper.lock.os.kill", _raise_permission)
    assert is_lock_held(lock_file) is True


def test_is_lock_held_oserror_read_failure_returns_false(tmp_path, monkeypatch):
    """is_lock_held returns False on OSError from read_text and logs lock_read_failed.

    Regression test for the watcher loop's is_lock_held probe: when the lock
    file exists but read_text raises OSError (I/O error, not a corrupt PID),
    is_lock_held must return False and log lock_read_failed rather than
    letting the exception propagate to the daemon loop.
    """
    from pathlib import Path as _Path

    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text("12345")

    real_read_text = _Path.read_text

    def _fake_read_text(self, *args, **kwargs):
        if self == lock_file:
            raise OSError(5, "Input/output error")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(_Path, "read_text", _fake_read_text)

    assert is_lock_held(lock_file) is False


def _under_parent(tmp_path, monkeypatch):
    """A lock this process's parent holds for it, as the worker sets it for its command."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text(str(os.getppid()))
    monkeypatch.setenv(PARENT_LOCK_ENV, str(os.getppid()))
    return lock_file


def test_a_child_takes_its_parents_lock_over_and_hands_it_back(tmp_path, monkeypatch):
    """While the command writes, the lock names it; at its release the parent holds it again."""
    lock_file = _under_parent(tmp_path, monkeypatch)

    assert acquire_pipeline_lock(lock_file, tmp_path / "locks" / "scrape") is True
    assert lock_file.read_text() == str(os.getpid())

    release_lock(lock_file)

    assert lock_file.read_text() == str(os.getppid())
    assert [entry.name for entry in tmp_path.iterdir() if entry.is_file()] == ["pipeline.lock"]


def test_a_child_that_claimed_nothing_leaves_its_parents_lock(tmp_path, monkeypatch):
    """A command that releases without having claimed removes nothing."""
    lock_file = _under_parent(tmp_path, monkeypatch)

    release_lock(lock_file)

    assert lock_file.read_text() == str(os.getppid())


def test_a_lock_taken_by_another_meanwhile_is_not_handed_back(tmp_path, monkeypatch):
    """The hand-back never overwrites another holder."""
    lock_file = _under_parent(tmp_path, monkeypatch)
    acquire_pipeline_lock(lock_file, tmp_path / "locks" / "scrape")
    lock_file.write_text("999999")

    release_lock(lock_file)

    assert lock_file.read_text() == "999999"


def test_a_child_removes_a_lock_it_claimed_itself(tmp_path, monkeypatch):
    """Only the lock taken over from the parent goes back to it: the child's item locks are removed."""
    _under_parent(tmp_path, monkeypatch)
    item_lock = tmp_path / "item.lock"
    assert acquire_lock(item_lock) is True

    release_lock(item_lock)

    assert not item_lock.exists()


_COMMAND = """
import pathlib, sys, time
from personalscraper.lock import acquire_pipeline_lock, release_lock

root = pathlib.Path(sys.argv[1])
assert acquire_pipeline_lock(root / "pipeline.lock", root / "locks" / "scrape")
(root / "claimed").write_text(str(__import__("os").getpid()))
while not (root / "go").exists():
    time.sleep(0.02)
release_lock(root / "pipeline.lock")
(root / "done").touch()
"""

_WORKER = """
import os, pathlib, subprocess, sys, time

root = pathlib.Path(sys.argv[1])
(root / "pipeline.lock").write_text(str(os.getpid()))
env = {**os.environ, "PERSONALSCRAPER_PIPELINE_LOCK_PARENT": str(os.getpid())}
subprocess.Popen([sys.executable, "-c", sys.argv[2], str(root)], env=env, start_new_session=True)
time.sleep(60)
"""


def _wait_for(path):
    """Wait up to 30 seconds for a file another process writes."""
    deadline = time.monotonic() + 30
    while not (path.exists() and (path.name == "done" or path.read_text())):
        assert time.monotonic() < deadline, f"{path.name} never came"
        time.sleep(0.02)


def test_a_killed_worker_leaves_the_lock_held_by_its_writing_command(tmp_path):
    """SIGKILL of the worker: the command still writes, so no second writer may claim the lock."""
    worker = subprocess.Popen([sys.executable, "-c", _WORKER, str(tmp_path), _COMMAND])
    lock_file = tmp_path / "pipeline.lock"
    try:
        _wait_for(tmp_path / "claimed")
        worker.kill()
        worker.wait()

        assert acquire_pipeline_lock(lock_file, tmp_path / "locks" / "scrape") is False
        assert lock_file.read_text() == (tmp_path / "claimed").read_text()
    finally:
        worker.kill()
        (tmp_path / "go").touch()
    _wait_for(tmp_path / "done")
    assert not lock_file.exists(), "the orphan left the lock it had taken over"


@pytest.mark.parametrize(
    ("declared", "holder"),
    [
        ("other", "other"),  # a grandchild inherits the variable: both name a holder that is not its parent
        ("parent", "other"),  # the lock changed hands
        (None, "parent"),  # nothing declared: today's refusal
    ],
)
def test_only_the_declared_parent_holding_the_lock_is_honoured(tmp_path, monkeypatch, declared, holder):
    """Anything else is a foreign holder."""
    pids = {"parent": os.getppid(), "other": os.getpid()}
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text(str(pids[holder]))
    if declared is not None:
        monkeypatch.setenv(PARENT_LOCK_ENV, str(pids[declared]))

    assert acquire_pipeline_lock(lock_file, tmp_path / "locks" / "scrape") is False
    assert lock_file.read_text() == str(pids[holder])


def test_a_child_whose_parent_died_never_removes_the_next_holders_lock(tmp_path, monkeypatch):
    """An orphaned command ends after the supervisor removed the lock and another claimed it."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text(str(os.getppid()))  # the next holder: not this process, not the declared parent
    monkeypatch.setenv(PARENT_LOCK_ENV, "999999")

    release_lock(lock_file)

    assert lock_file.read_text() == str(os.getppid())


def test_a_command_told_of_no_parent_is_left_as_it_was(monkeypatch):
    """v0's runner, a command typed by hand, a cron: no lock looked up, no signal handler changed."""
    monkeypatch.delenv(PARENT_LOCK_ENV, raising=False)
    monkeypatch.setattr(lock, "_default_lock_file", lambda: pytest.fail("the lock was looked up"))
    handler = signal.getsignal(signal.SIGTERM)

    with command_under_parent_lock():
        assert signal.getsignal(signal.SIGTERM) is handler


@pytest.mark.parametrize("way_out", [None, RuntimeError, SystemExit])
def test_a_command_holds_the_lock_to_its_end_past_its_own_claim(tmp_path, monkeypatch, way_out):
    """A command that claims and releases the lock itself leaves it to the take-over, handed back at the end."""
    lock_file = _under_parent(tmp_path, monkeypatch)
    monkeypatch.setattr(lock, "_default_lock_file", lambda: lock_file)

    with pytest.raises(way_out) if way_out else nullcontext():
        with command_under_parent_lock():
            assert acquire_pipeline_lock(lock_file, tmp_path / "locks" / "scrape") is True
            release_lock()
            assert lock_file.read_text() == str(os.getpid())
            if way_out:
                raise way_out

    assert lock_file.read_text() == str(os.getppid())


@pytest.mark.parametrize("holder", ["999999", None])
def test_a_command_whose_parent_no_longer_holds_the_lock_runs_nothing(tmp_path, monkeypatch, logged_events, holder):
    """The parent is dead, its lock still there or already removed: refused, and the log says why."""
    lock_file = tmp_path / "pipeline.lock"
    if holder:
        lock_file.write_text(holder)
    monkeypatch.setenv(PARENT_LOCK_ENV, "999999")
    monkeypatch.setattr(lock, "_default_lock_file", lambda: lock_file)
    monkeypatch.setattr(lock, "configure_logging", lambda: None)
    ran = []

    with logged_events() as events, pytest.raises(SystemExit) as refused:
        with command_under_parent_lock():
            ran.append(True)

    assert (refused.value.code, ran) == (3, [])
    assert (lock_file.read_text() if lock_file.exists() else None) == holder
    assert [event["event"] for event in events] == ["command_refused_parent_lock_lost"]


_STOPPED_COMMAND = """
import pathlib, signal, sys
from personalscraper import lock

lock._default_lock_file = lambda: pathlib.Path(sys.argv[1])
with lock.command_under_parent_lock():
    signal.raise_signal(signal.SIGTERM)
"""


def test_a_stopped_command_hands_the_lock_back_and_dies_of_the_signal(tmp_path):
    """SIGTERM, as the worker's kill sends it."""
    lock_file = tmp_path / "pipeline.lock"
    lock_file.write_text(str(os.getpid()))
    env = {**os.environ, PARENT_LOCK_ENV: str(os.getpid())}

    stopped = subprocess.run([sys.executable, "-c", _STOPPED_COMMAND, str(lock_file)], env=env, timeout=60)

    assert stopped.returncode == -signal.SIGTERM
    assert lock_file.read_text() == str(os.getpid())

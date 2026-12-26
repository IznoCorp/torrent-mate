"""Tests for personalscraper.lock — the PID-based lock file primitive."""

import os

from personalscraper.lock import acquire_lock, is_lock_held, release_lock


def test_acquire_creates_lock(tmp_path):
    """acquire_lock creates a lock file containing the current PID."""
    lock_file = tmp_path / "item.lock"
    assert acquire_lock(lock_file)
    assert lock_file.exists()
    assert lock_file.read_text().splitlines()[0] == str(os.getpid())


def test_release_removes_lock(tmp_path):
    """release_lock deletes the lock file."""
    lock_file = tmp_path / "item.lock"
    acquire_lock(lock_file)
    release_lock(lock_file)
    assert not lock_file.exists()


def test_stale_lock_detected(tmp_path):
    """A lock from a dead process is treated as stale and overwritten."""
    lock_file = tmp_path / "item.lock"
    lock_file.write_text("999999999")  # Non-existent PID
    assert acquire_lock(lock_file)
    assert lock_file.read_text().splitlines()[0] == str(os.getpid())


def test_live_lock_blocks(tmp_path):
    """A lock from a live process (ourselves) blocks acquisition."""
    lock_file = tmp_path / "item.lock"
    lock_file.write_text(str(os.getpid()))  # Our own PID — alive
    assert not acquire_lock(lock_file)


def test_release_missing_file(tmp_path):
    """Releasing a non-existent lock does not raise."""
    lock_file = tmp_path / "item.lock"
    release_lock(lock_file)  # Should not raise


def test_acquire_creates_parent_dir(tmp_path):
    """acquire_lock creates parent directory if missing."""
    lock_file = tmp_path / "subdir" / "item.lock"
    assert acquire_lock(lock_file)
    assert lock_file.exists()


def test_invalid_pid_in_lock(tmp_path):
    """A lock with invalid content is treated as stale."""
    lock_file = tmp_path / "item.lock"
    lock_file.write_text("not_a_number")
    assert acquire_lock(lock_file)


def test_toctou_race_lost(tmp_path, monkeypatch):
    """A name taken between the stale check and the link is never written over.

    A rival that does not take the claim guard creates the lock file right before this claim links its
    own: the link fails on the existing name, and the rival's lock stays as it wrote it.
    """
    import personalscraper.lock as lock_module

    lock_file = tmp_path / "item.lock"
    real_link = os.link

    def _link_after_a_rival(src, dst):
        lock_file.write_text(str(os.getppid()))
        return real_link(src, dst)

    monkeypatch.setattr(lock_module.os, "link", _link_after_a_rival)

    assert acquire_lock(lock_file) is False
    assert lock_file.read_text() == str(os.getppid())
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [".claim.guard", "item.lock"]


def test_acquire_lock_permission_error_other_user(tmp_path, monkeypatch):
    """A live lock owned by another user (PermissionError on os.kill) blocks acquisition."""
    lock_file = tmp_path / "item.lock"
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
    lock_file = tmp_path / "item.lock"
    assert is_lock_held(lock_file) is False


def test_is_lock_held_corrupt_pid_returns_false(tmp_path):
    """is_lock_held returns False when the lock file contains non-integer text."""
    lock_file = tmp_path / "item.lock"
    lock_file.write_text("not_a_number")
    assert is_lock_held(lock_file) is False


def test_is_lock_held_stale_dead_pid_returns_false(tmp_path, monkeypatch):
    """is_lock_held returns False when the stored PID belongs to a dead process."""
    lock_file = tmp_path / "item.lock"
    lock_file.write_text(str(os.getpid()))

    def _raise_process_lookup(_pid, _sig):
        raise ProcessLookupError("no such process")

    monkeypatch.setattr("personalscraper.lock.os.kill", _raise_process_lookup)
    assert is_lock_held(lock_file) is False


def test_is_lock_held_live_pid_returns_true(tmp_path):
    """is_lock_held returns True when the stored PID is the current process."""
    lock_file = tmp_path / "item.lock"
    lock_file.write_text(str(os.getpid()))
    assert is_lock_held(lock_file) is True


def test_is_lock_held_permission_error_returns_true(tmp_path, monkeypatch):
    """is_lock_held returns True on PermissionError — lock held by another user."""
    lock_file = tmp_path / "item.lock"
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

    lock_file = tmp_path / "item.lock"
    lock_file.write_text("12345")

    real_read_text = _Path.read_text

    def _fake_read_text(self, *args, **kwargs):
        if self == lock_file:
            raise OSError(5, "Input/output error")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(_Path, "read_text", _fake_read_text)

    assert is_lock_held(lock_file) is False


# ---------------------------------------------------------------------------
# One holder at a time (row 665)
# ---------------------------------------------------------------------------


def test_a_claim_made_while_another_is_writing_its_file_leaves_one_holder(tmp_path, monkeypatch):
    """Two claims interleaved at the first one's write give the lock to one of them only.

    The lock file was created empty, then written: a second claimant reading it in between took the
    empty file for a corrupt one, removed it and created its own, and both held the lock.
    """
    import personalscraper.lock as lock_module

    lock_file = tmp_path / "item.lock"
    real_write = os.write
    nested: list[bool] = []

    def _write_after_a_rival_claim(fd, data):
        if not nested:
            nested.append(False)
            nested[0] = acquire_lock(lock_file)
        return real_write(fd, data)

    monkeypatch.setattr(lock_module.os, "write", _write_after_a_rival_claim)

    first = acquire_lock(lock_file)

    assert [first, nested[0]].count(True) == 1


def test_a_lock_file_is_never_seen_empty(tmp_path, monkeypatch):
    """The lock file appears whole: no reader can meet it before its holder is written in it."""
    import personalscraper.lock as lock_module

    lock_file = tmp_path / "item.lock"
    real_write = os.write
    seen: list[bool] = []

    def _look_then_write(fd, data):
        seen.append(lock_file.exists())
        return real_write(fd, data)

    monkeypatch.setattr(lock_module.os, "write", _look_then_write)

    assert acquire_lock(lock_file)
    assert seen == [False]


def test_release_leaves_a_lock_another_process_holds(tmp_path):
    """A release removes only the caller's own lock: another holder's file stays."""
    lock_file = tmp_path / "item.lock"
    lock_file.write_text(str(os.getppid()))

    release_lock(lock_file)

    assert lock_file.read_text() == str(os.getppid())


def test_a_lock_naming_a_reused_pid_is_not_held(tmp_path, monkeypatch):
    """A lock whose process number now belongs to another process, started later, is stale.

    The lock was judged on the process number alone: a number the system gave again to an unrelated
    process kept the lock of a dead holder for as long as that process lived.
    """
    import personalscraper.lock as lock_module

    lock_file = tmp_path / "item.lock"
    assert acquire_lock(lock_file)
    monkeypatch.setattr(lock_module, "_process_started", lambda pid: "another start")

    assert not is_lock_held(lock_file)
    assert acquire_lock(lock_file)


def test_a_lock_whose_holders_start_cannot_be_read_stays_held(tmp_path, monkeypatch):
    """A live process number whose start cannot be read is a holder: unknown is never « free »."""
    import personalscraper.lock as lock_module

    lock_file = tmp_path / "item.lock"
    assert acquire_lock(lock_file)
    monkeypatch.setattr(lock_module, "_process_started", lambda pid: None)

    assert is_lock_held(lock_file)
    assert not acquire_lock(lock_file)


def test_a_held_lock_reads_as_a_process_number_alone(tmp_path):
    """The lock file holds the process number and nothing else, as every earlier reader expects.

    The holder's start was written on a second line of the file: a process still running the code
    before it (the seconds of a deploy, a hand command started earlier) read ``int(text.strip())``,
    met a corrupt file, removed it and took a lock that was held.
    """
    lock_file = tmp_path / "item.lock"
    assert acquire_lock(lock_file)

    assert int(lock_file.read_text().strip()) == os.getpid()


def test_a_start_recorded_for_another_lock_file_is_not_read(tmp_path, monkeypatch):
    """A start left beside the name by an earlier holder says nothing of a lock written since.

    A reader of the earlier code removes a stale lock and writes its own, the number alone: the
    start still recorded beside the name is its dead predecessor's, never a reason to read the
    live holder as gone.
    """
    import personalscraper.lock as lock_module

    lock_file = tmp_path / "item.lock"
    assert acquire_lock(lock_file)
    lock_file.unlink()
    lock_file.write_text(str(os.getpid()))
    monkeypatch.setattr(lock_module, "_process_started", lambda pid: "another start")

    assert is_lock_held(lock_file)
    assert not acquire_lock(lock_file)


def test_release_removes_the_recorded_start(tmp_path):
    """A release leaves nothing beside the lock's name but the directory's claim guard."""
    lock_file = tmp_path / "item.lock"
    assert acquire_lock(lock_file)

    release_lock(lock_file)

    assert sorted(path.name for path in tmp_path.iterdir()) == [".claim.guard"]

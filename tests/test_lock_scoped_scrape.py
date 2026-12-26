"""Adversarial concurrency tests for the per-staging-item scrape lock.

Constructs the real races between a writer of the staging (whose liveness the caller reads from the
store: here a stand-in) and the per-staging-item scrape locks (taken by
:func:`acquire_scrape_resolve_lock`) using real lock files on disk:

* a *live* pid = the current process pid (``os.getpid()``) — ``os.kill(pid, 0)``
  succeeds, so the lock is held.
* a *dead* pid = ``999999999`` (matches the ``tests/test_lock.py`` convention) —
  ``os.kill`` raises ``ProcessLookupError``, so the lock is stale/inactive.

The invariant proven here: the resolve creates its claim BEFORE asking for the writer, so a
writer admitted in the window between the two is seen by that check and the resolve backs off,
leaving no item lock behind. The writer's own side of the claim (the supervisor's admission,
which refuses while an item lock is live) is tested with the supervisor.
"""

import os
from pathlib import Path

from personalscraper.lock import (
    acquire_scrape_resolve_lock,
    any_scrape_resolve_active,
    release_scrape_resolve_lock,
    scrape_locks_dir_for,
)

#: A pid that is guaranteed not to belong to any live process (mirrors the
#: ``tests/test_lock.py`` convention).
_DEAD_PID = "999999999"


class _Writer:
    """A stand-in for the store's answer to « is a writer of the staging alive ».

    Attributes:
        alive: Whether a writer is alive now.
    """

    def __init__(self, *, alive: bool = False) -> None:
        """Set the answer.

        Args:
            alive: Whether a writer is alive now.
        """
        self.alive = alive

    def __call__(self) -> bool:
        """Answer.

        Returns:
            Whether a writer is alive now.
        """
        return self.alive


def _scrape_dir(tmp_path: Path) -> Path:
    """Return the ``<data_dir>/locks/scrape/`` dir for *tmp_path* as data_dir."""
    return scrape_locks_dir_for(tmp_path)


# ---------------------------------------------------------------------------
# scrape_locks_dir_for
# ---------------------------------------------------------------------------


def test_scrape_locks_dir_for_computes_path(tmp_path):
    """scrape_locks_dir_for returns <data_dir>/locks/scrape/ without creating it."""
    result = scrape_locks_dir_for(tmp_path)
    assert result == tmp_path / "locks" / "scrape"
    # Path helper is pure — it must not create the directory itself.
    assert not result.exists()


# ---------------------------------------------------------------------------
# 1. Two distinct staging paths → both succeed (parallel)
# ---------------------------------------------------------------------------


def test_two_distinct_staging_paths_both_acquire(tmp_path):
    """Two acquire_scrape_resolve_lock on DISTINCT paths both succeed (parallel).

    No writer is alive, so the fail-closed post-claim check passes
    for both — they take different sha1-named locks and run concurrently.
    """
    writer = _Writer()
    scrape_dir = _scrape_dir(tmp_path)
    path_a = tmp_path / "item-a"
    path_b = tmp_path / "item-b"

    lock_a = acquire_scrape_resolve_lock(path_a, writer, scrape_dir)
    lock_b = acquire_scrape_resolve_lock(path_b, writer, scrape_dir)

    assert lock_a is not None
    assert lock_b is not None
    assert lock_a != lock_b
    assert lock_a.exists()
    assert lock_b.exists()


# ---------------------------------------------------------------------------
# 2. Same staging path twice → second returns None (idempotent guard)
# ---------------------------------------------------------------------------


def test_same_staging_path_twice_second_returns_none(tmp_path):
    """A second acquire on the SAME staging path returns None (idempotent guard)."""
    writer = _Writer()
    scrape_dir = _scrape_dir(tmp_path)
    path = tmp_path / "item-a"

    first = acquire_scrape_resolve_lock(path, writer, scrape_dir)
    second = acquire_scrape_resolve_lock(path, writer, scrape_dir)

    assert first is not None
    assert second is None
    # The first lock is still intact — the refused second acquire must not have
    # removed or overwritten it.
    assert first.exists()
    assert first.read_text().splitlines()[0] == str(os.getpid())


# ---------------------------------------------------------------------------
# 3. A writer alive → resolve returns None AND leaves no item lock
# ---------------------------------------------------------------------------


def test_scrape_resolve_refuses_when_a_writer_is_alive(tmp_path):
    """acquire_scrape_resolve_lock returns None when a writer is alive.

    The item lock is registered first (claim-first), then the writer probe
    trips → the just-created item lock must be released so it is NOT left behind
    (no leaked lock that would block future resolves forever).
    """
    writer = _Writer(alive=True)
    scrape_dir = _scrape_dir(tmp_path)
    path = tmp_path / "item-a"

    result = acquire_scrape_resolve_lock(path, writer, scrape_dir)

    assert result is None
    # Fail-closed cleanup: no item lock is left behind in the scrape dir.
    assert list(scrape_dir.glob("*.lock")) == []


# ---------------------------------------------------------------------------
# 6. any_scrape_resolve_active — stale (dead-pid) locks are inactive
# ---------------------------------------------------------------------------


def test_any_scrape_resolve_active_missing_dir_is_false(tmp_path):
    """any_scrape_resolve_active returns False when the dir does not exist."""
    assert any_scrape_resolve_active(_scrape_dir(tmp_path)) is False


def test_any_scrape_resolve_active_stale_lock_is_inactive(tmp_path):
    """A dead-pid item lock is treated as inactive by any_scrape_resolve_active."""
    scrape_dir = _scrape_dir(tmp_path)
    scrape_dir.mkdir(parents=True, exist_ok=True)
    (scrape_dir / "dead.lock").write_text(_DEAD_PID)

    assert any_scrape_resolve_active(scrape_dir) is False


def test_any_scrape_resolve_active_live_lock_is_active(tmp_path):
    """A live-pid item lock is treated as active by any_scrape_resolve_active."""
    scrape_dir = _scrape_dir(tmp_path)
    scrape_dir.mkdir(parents=True, exist_ok=True)
    (scrape_dir / "live.lock").write_text(str(os.getpid()))

    assert any_scrape_resolve_active(scrape_dir) is True


def test_any_scrape_resolve_active_mixed_live_and_stale_is_active(tmp_path):
    """One live lock among stale ones still makes the dir active."""
    scrape_dir = _scrape_dir(tmp_path)
    scrape_dir.mkdir(parents=True, exist_ok=True)
    (scrape_dir / "dead.lock").write_text(_DEAD_PID)
    (scrape_dir / "live.lock").write_text(str(os.getpid()))

    assert any_scrape_resolve_active(scrape_dir) is True


# ---------------------------------------------------------------------------
# release_scrape_resolve_lock
# ---------------------------------------------------------------------------


def test_release_scrape_resolve_lock_removes_item_lock(tmp_path):
    """release_scrape_resolve_lock removes the item lock so the item can re-resolve."""
    writer = _Writer()
    scrape_dir = _scrape_dir(tmp_path)
    path = tmp_path / "item-a"

    lock = acquire_scrape_resolve_lock(path, writer, scrape_dir)
    assert lock is not None
    release_scrape_resolve_lock(lock)
    assert not lock.exists()

    # After release the SAME item can be resolved again (the idempotent guard
    # only blocks while the prior resolve is in flight).
    again = acquire_scrape_resolve_lock(path, writer, scrape_dir)
    assert again is not None
    assert again == lock


# ---------------------------------------------------------------------------
# Order-inversion race guards — prove CLAIM-FIRST-THEN-VERIFY is required
#
# This simulates the interleaving where the writer's admission lands in the window
# between our claim and our check.  Only the claim-first-then-verify ordering
# survives: if the code inverted to check-then-claim, it would have already
# passed its (then-clear) check and would wrongly proceed.  Injecting the
# admission as a side effect of OUR claim reproduces that exact window.
# ---------------------------------------------------------------------------


def test_scrape_resolve_backs_off_when_a_writer_appears_during_claim(tmp_path, monkeypatch):
    """A writer admitted WHILE the resolve claims its item lock → back off.

    Reproduces the race an inverted (check-then-claim) resolve would miss: a writer is
    admitted in the window between the resolve's check and its claim.  We inject it as a
    side effect of the item-lock ``acquire_lock`` call, so a correct claim-first-then-verify
    resolve asks for the writer AFTER claiming and backs off; an inverted resolve (which
    checked before claiming, when no writer was alive) would wrongly return the item lock.
    """
    writer = _Writer()
    scrape_dir = _scrape_dir(tmp_path)
    path = tmp_path / "item-a"

    import personalscraper.lock as lock_mod

    real_acquire = lock_mod.acquire_lock

    def _acquire_and_race(lock_file, *args, **kwargs):
        result = real_acquire(lock_file, *args, **kwargs)
        # After the ITEM lock is claimed, a writer is admitted: exactly the window a
        # check-then-claim ordering misses.
        if result:
            writer.alive = True
        return result

    monkeypatch.setattr(lock_mod, "acquire_lock", _acquire_and_race)

    result = acquire_scrape_resolve_lock(path, writer, scrape_dir)

    # Claim-first-then-verify: the resolve asks for the writer after claiming, sees the
    # one admitted meanwhile, and backs off (no leaked item lock).
    assert result is None
    assert list(scrape_dir.glob("*.lock")) == []

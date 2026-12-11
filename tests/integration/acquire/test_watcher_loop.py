"""Integration tests for the watch daemon loop and watch-now sentinel command.

Tests use fake AppContext, patched subprocess, and controlled time to
exercise the watch loop without real qBittorrent, subprocesses, or sleeps.
"""

from __future__ import annotations

import subprocess as _subprocess_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent.qbittorrent import QBitClient
from personalscraper.conf.models.watch_seed import CrossSeedConfig, WatchConfig
from personalscraper.core.tags import SEED_PURE
from tests.fixtures.torrent_scope import (
    OTHER_CATEGORY_HASH,
    PREPROD_HASH,
    PROD_HASH,
    SCOPE,
    SCOPED_TORRENT_CONFIG,
    UNSCOPED_TORRENT_CONFIG,
    shared_client,
    torrent,
)

# ---------------------------------------------------------------------------
# autouse — reset the module-global _shutdown_requested before/after each test
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_shutdown_flag() -> Any:
    """Reset ``_shutdown_requested`` before and after each test.

    The watch loop exits when this flag is True.  Leaving it set from a
    previous test would cause the next test's loop to exit immediately.
    """
    import personalscraper.commands.watch as _wm

    _wm._shutdown_requested = False
    yield
    _wm._shutdown_requested = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_watch_config(
    tmp_path: Path,
    *,
    enabled: bool = True,
    poll_interval_s: int = 10,
    debounce_s: int = 60,
    safety_net_hours: int = 24,
    verify_timeout_s: int = 900,
) -> SimpleNamespace:
    """Build a minimal config stub with only the attributes ``watch()`` reads.

    Args:
        tmp_path: Pytest temp dir used as ``paths.data_dir``.
        enabled: ``WatchConfig.enabled``.
        poll_interval_s: ``WatchConfig.poll_interval_s``.
        debounce_s: ``WatchConfig.debounce_s``.
        safety_net_hours: ``WatchConfig.safety_net_hours``.
        verify_timeout_s: ``CrossSeedConfig.verify_timeout_s``.

    Returns:
        A ``SimpleNamespace`` with ``watch`` (real ``WatchConfig``),
        ``cross_seed`` (real ``CrossSeedConfig``), and ``paths``
        (``SimpleNamespace`` with ``data_dir=tmp_path``).
    """
    watch_cfg = WatchConfig(
        enabled=enabled,
        poll_interval_s=poll_interval_s,
        debounce_s=debounce_s,
        safety_net_hours=safety_net_hours,
    )
    cross_seed_cfg = CrossSeedConfig(
        verify_timeout_s=verify_timeout_s,
    )
    return SimpleNamespace(
        watch=watch_cfg,
        cross_seed=cross_seed_cfg,
        paths=SimpleNamespace(data_dir=tmp_path),
        web=SimpleNamespace(enabled=False),
        torrent=UNSCOPED_TORRENT_CONFIG,
    )


def _make_fake_app_context(
    *,
    completed: list[TorrentItem] | None = None,
    store_watch: MagicMock | None = None,
) -> SimpleNamespace:
    """Build a fake ``AppContext`` stub for the watch loop.

    Args:
        completed: Torrents returned by ``torrent_client.get_completed()``.
        store_watch: Pre-configured mock for ``acquire.store.watch``.

    Returns:
        A ``SimpleNamespace`` with ``torrent_client``, ``acquire``, and
        ``provider_registry``, ``event_bus`` and a ``None`` ``tracker_health`` — the attributes ``watch()`` accesses.
    """
    if completed is None:
        completed = []
    if store_watch is None:
        store_watch = MagicMock()
        store_watch.get_last_successful_run_at.return_value = None

    torrent_client = MagicMock()
    torrent_client.get_completed.return_value = completed

    acquire = SimpleNamespace(
        store=SimpleNamespace(watch=store_watch),
        close=MagicMock(),
    )
    provider_registry = MagicMock()

    return SimpleNamespace(
        torrent_client=torrent_client,
        acquire=acquire,
        provider_registry=provider_registry,
        event_bus=MagicMock(),  # K5: ``watch()`` attaches the context's tracker health to its bus
        tracker_health=None,
    )


def _make_ctx(tmp_path: Path, *, enabled: bool = True, **kw: Any) -> SimpleNamespace:
    """Build a stub ``typer.Context`` carrying our minimal config.

    Args:
        tmp_path: Pytest temp dir.
        enabled: Passed through to :func:`_make_watch_config`.
        **kw: Passed through to :func:`_make_watch_config`.

    Returns:
        ``SimpleNamespace(obj=SimpleNamespace(config=...))``.
    """
    config = _make_watch_config(tmp_path, enabled=enabled, **kw)
    return SimpleNamespace(obj=SimpleNamespace(config=config))


def _completed_item(
    hash: str = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0",
    name: str = "test-torrent",
    tags: list[str] | None = None,
) -> TorrentItem:
    """Build a minimal ``TorrentItem`` with only the fields the loop reads.

    Args:
        hash: Info hash string (default: 40-char hex).
        name: Display name.
        tags: Tag list (default ``[]``).

    Returns:
        A ``TorrentItem`` with ``hash``, ``name``, ``tags``, and neutral
        defaults for required fields the loop does not read.
    """
    if tags is None:
        tags = []
    return TorrentItem(
        hash=hash,
        name=name,
        size_bytes=0,
        progress=1.0,
        state="uploading",
        tags=tags,
    )


# ---------------------------------------------------------------------------
# Standard patch-set context manager (used by most loop tests)
# ---------------------------------------------------------------------------


class _WatchPatches:
    """Bundle of patches needed to invoke ``watch()`` in a test.

    Attributes:
        mock_time: Patched ``personalscraper.commands.watch.time`` mock.
        mock_subprocess: Patched ``personalscraper.commands.watch.subprocess`` mock.
        mock_build: Patched ``build_app_context`` mock.
        mock_tracker_cls: Patched ``IngestTracker`` mock.
        mock_is_lock_held: Patched ``is_lock_held`` mock.
        mock_get_settings: Patched ``cli_helpers.get_settings`` mock.
        mock_signal: Patched ``signal.signal`` mock.
        fake_app: The fake AppContext returned by ``build_app_context``.
    """

    def __init__(
        self,
        fake_app: SimpleNamespace,
        *,
        is_lock_held: bool = False,
        ingested: dict[str, Any] | None = None,
    ) -> None:
        """Create the patch bundle (does NOT activate patches).

        Args:
            fake_app: Returned by ``build_app_context``.
            is_lock_held: Return value for the patched ``is_lock_held``.
            ingested: Dict returned by ``IngestTracker.load()``.
        """
        if ingested is None:
            ingested = {}
        self.fake_app = fake_app
        self._is_lock_held = is_lock_held
        self._ingested = ingested

        self.mock_time = MagicMock()
        self.mock_subprocess = MagicMock()
        self.mock_subprocess.TimeoutExpired = _subprocess_module.TimeoutExpired
        self.mock_build = MagicMock(return_value=fake_app)
        self.mock_is_lock_held = MagicMock(return_value=is_lock_held)
        self.mock_get_settings = MagicMock()
        self.mock_signal = MagicMock()

        # IngestTracker mock — the class is instantiated inside the loop.
        self._mock_tracker = MagicMock()
        self._mock_tracker.load.return_value = ingested
        self.mock_tracker_cls = MagicMock(return_value=self._mock_tracker)

        self._patches: list[Any] = []

    def _enter(self) -> _WatchPatches:
        """Activate all patches.  Returns self for use as a context manager."""
        self._patches = [
            patch("personalscraper.commands.watch.time", self.mock_time),
            patch("personalscraper.app.supervisor.watching.time", self.mock_time),
            patch("personalscraper.commands.watch.subprocess", self.mock_subprocess),
            patch("personalscraper.commands.watch.build_app_context", self.mock_build),
            patch("personalscraper.app.supervisor.watching.IngestTracker", self.mock_tracker_cls),
            patch("personalscraper.app.supervisor.watching.is_lock_held", self.mock_is_lock_held),
            patch("personalscraper.commands.watch.cli_helpers.get_settings", self.mock_get_settings),
            patch("personalscraper.commands.watch.signal.signal", self.mock_signal),
        ]
        for p in self._patches:
            p.start()
        return self

    def _exit(self, *exc_info: Any) -> None:
        """Deactivate all patches."""
        for p in self._patches:
            p.stop()

    def __enter__(self) -> _WatchPatches:
        return self._enter()

    def __exit__(self, *exc_info: Any) -> None:
        self._exit(*exc_info)

    def set_time_sequence(
        self,
        times: list[float],
        *,
        shutdown_after_sleeps: int = 1,
    ) -> None:
        """Configure the time mock for N cycles then shutdown.

        Args:
            times: Values returned by successive ``time.time()`` calls.
            shutdown_after_sleeps: Set ``_shutdown_requested`` after this many
                ``time.sleep()`` calls (default 1 → one cycle).
        """
        self.mock_time.time.side_effect = times + [times[-1] + 1.0]  # safety pad

        sleep_count = [0]

        def _fake_sleep(_seconds: float) -> None:
            sleep_count[0] += 1
            if sleep_count[0] >= shutdown_after_sleeps:
                import personalscraper.commands.watch as _wm

                _wm._shutdown_requested = True

        self.mock_time.sleep.side_effect = _fake_sleep

    def set_single_cycle(self) -> None:
        """Shortcut: one cycle at t=0 then shutdown."""
        self.set_time_sequence([0.0], shutdown_after_sleeps=1)


# ---------------------------------------------------------------------------
# 1.  test_sentinel_written_by_watch_now  (ACC-9)
# ---------------------------------------------------------------------------


def test_sentinel_written_by_watch_now(tmp_path: Path) -> None:
    """ACC-9: ``watch-now`` writes the ``watch.trigger`` sentinel file."""
    from personalscraper.commands.watch import watch_now

    config = _make_watch_config(tmp_path, enabled=True)
    ctx = SimpleNamespace(obj=SimpleNamespace(config=config))

    watch_now(ctx)

    sentinel = tmp_path / "watch.trigger"
    assert sentinel.exists(), f"Expected sentinel at {sentinel}"
    assert sentinel.read_text() == ""


# ---------------------------------------------------------------------------
# 2.  test_sentinel_consumed_after_manual_fire
# ---------------------------------------------------------------------------


def test_sentinel_consumed_after_manual_fire(tmp_path: Path) -> None:
    """Sentinel pre-created → 1 cycle → Popen called with ``--trigger-reason manual`` → sentinel gone."""
    from personalscraper.commands.watch import watch

    # Pre-create the sentinel.
    (tmp_path / "watch.trigger").write_text("")

    fake_app = _make_fake_app_context()

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False) as p:
        p.set_single_cycle()

        watch(ctx)

    # Popen must have been called with the manual trigger reason.
    p.mock_subprocess.Popen.assert_called_once()
    popen_args = p.mock_subprocess.Popen.call_args[0][0]
    assert "--trigger-reason" in popen_args
    reason_idx = popen_args.index("--trigger-reason")
    assert popen_args[reason_idx + 1] == "manual"

    # Sentinel must be consumed.
    assert not (tmp_path / "watch.trigger").exists(), "Sentinel should have been unlinked"


# ---------------------------------------------------------------------------
# 3.  test_sentinel_kept_on_requeue
# ---------------------------------------------------------------------------


def test_sentinel_kept_on_requeue(tmp_path: Path) -> None:
    """Sentinel present + pipeline lock held → REQUEUE → NO Popen → sentinel persists."""
    from personalscraper.commands.watch import watch

    (tmp_path / "watch.trigger").write_text("")

    fake_app = _make_fake_app_context()

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=True) as p:
        p.set_single_cycle()

        watch(ctx)

    # No Popen because the lock was held (REQUEUE decision).
    p.mock_subprocess.Popen.assert_not_called()

    # Sentinel must still exist.
    assert (tmp_path / "watch.trigger").exists(), "Sentinel should NOT have been unlinked on requeue"


# ---------------------------------------------------------------------------
# 3b.  test_watcher_paused_sentinel_skips_cycle
# ---------------------------------------------------------------------------


def test_watcher_paused_sentinel_skips_cycle(tmp_path: Path) -> None:
    """watcher.paused present → no poll, no Popen, trigger sentinel preserved."""
    from personalscraper.commands.watch import watch

    # A manual trigger that WOULD fire a run if the watcher were not paused.
    (tmp_path / "watch.trigger").write_text("")
    # The web pause lever.
    (tmp_path / "watcher.paused").write_text("")

    fake_app = _make_fake_app_context()

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False) as p:
        p.set_single_cycle()

        watch(ctx)

    # Paused → nothing spawned, torrent client never polled.
    p.mock_subprocess.Popen.assert_not_called()
    fake_app.torrent_client.get_completed.assert_not_called()
    # The manual trigger is NOT consumed while paused.
    assert (tmp_path / "watch.trigger").exists()


# ---------------------------------------------------------------------------
# 4.  test_new_completion_spawns_cross_seed
# ---------------------------------------------------------------------------


def test_new_completion_spawns_cross_seed(tmp_path: Path) -> None:
    """Fresh completion → cycle 1 spawns ``cross-seed --hash H`` → dedup on cycle 2."""
    from personalscraper.commands.watch import watch

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        # 2 cycles: first for cross-seed, second for idle (dedup).
        # _interruptible_sleep slices poll_interval_s=10 into 1 s chunks →
        #   11 slices = 10 (cycle 1 full sleep) + 1 (cycle 2 early exit).
        p.set_time_sequence([0.0, 0.0], shutdown_after_sleeps=11)

        # Simulate a successful cross-seed spawn (returncode=0) so the hash
        # stays in the dispatched set — no retry on cycle 2.
        p.mock_subprocess.run.return_value.returncode = 0

        watch(ctx)

    # Cycle 1: cross-seed via subprocess.run (synchronous).
    p.mock_subprocess.run.assert_called_once()
    run_args = p.mock_subprocess.run.call_args[0][0]
    assert "--hash" in run_args
    hash_idx = run_args.index("--hash")
    assert run_args[hash_idx + 1] == h

    # Cycle 2: should NOT call run again (hash already in cross_seed_dispatched).
    assert p.mock_subprocess.run.call_count == 1, "cross-seed should only fire once per hash"


# ---------------------------------------------------------------------------
# 5.  test_debounce_fires_run
# ---------------------------------------------------------------------------


def test_debounce_fires_run(tmp_path: Path) -> None:
    """After cross-seed + debounce expiry → ``subprocess.Popen`` with ``run --no-console``."""
    from personalscraper.commands.watch import watch

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    # debounce_s=60 (WatchConfig minimum), poll_interval_s=10.
    # Time jump from t=10 (START_DEBOUNCE) to t=70 to satisfy now >= debounce_until.
    ctx = _make_ctx(tmp_path, enabled=True, poll_interval_s=10, debounce_s=60)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        # Cycle 1 (t=0):  FIRE_CROSS_SEED
        # Cycle 2 (t=10): START_DEBOUNCE  (debounce_until = 10 + 60 = 70)
        # Cycle 3 (t=70): FIRE_RUN         (70 >= 70)
        # _interruptible_sleep slices poll_interval_s=10 into 1 s chunks →
        #   21 slices = 10+10 (cycles 1-2 full) + 1 (cycle 3 early exit).
        p.set_time_sequence([0.0, 10.0, 70.0], shutdown_after_sleeps=21)

        # Simulate a successful cross-seed spawn so the debounce transition
        # proceeds to FIRE_RUN on cycle 3.
        p.mock_subprocess.run.return_value.returncode = 0

        watch(ctx)

    # Popen must have been called for the run.
    assert p.mock_subprocess.Popen.call_count >= 1, "Expected at least one Popen call for the debounced run"
    popen_args = p.mock_subprocess.Popen.call_args[0][0]
    assert "--no-console" in popen_args
    assert "--trigger-reason" in popen_args
    reason_idx = popen_args.index("--trigger-reason")
    assert popen_args[reason_idx + 1] == "completion"


def test_zero_speed_stalled_download_does_not_block_the_run(tmp_path: Path) -> None:
    """A 0 B/s ``stalledDL`` torrent beside a completed one: the cycle no longer returns IDLE."""
    from personalscraper.commands.watch import watch

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    stalled = TorrentItem(
        hash="stalled", name="dead.torrent", size_bytes=1, progress=0.0, state="stalledDL", download_speed=0
    )
    fake_app = _make_fake_app_context(completed=completed)
    fake_app.torrent_client.get_all_hashes.return_value = [h, stalled.hash]
    fake_app.torrent_client.get_by_hashes.return_value = [stalled]

    ctx = _make_ctx(tmp_path, enabled=True, poll_interval_s=10, debounce_s=60)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        # Same three cycles as test_debounce_fires_run: cross-seed, debounce, run.
        p.set_time_sequence([0.0, 10.0, 70.0], shutdown_after_sleeps=21)
        p.mock_subprocess.run.return_value.returncode = 0

        watch(ctx)

    popen_args = p.mock_subprocess.Popen.call_args[0][0]
    assert "--no-console" in popen_args
    assert popen_args[popen_args.index("--trigger-reason") + 1] == "completion"


# ---------------------------------------------------------------------------
# 6.  test_run_success_recorded
# ---------------------------------------------------------------------------


def test_run_success_recorded(tmp_path: Path) -> None:
    """Tracked Popen returns 0 on poll → ``store.watch.set_last_successful_run_at`` called."""
    from personalscraper.commands.watch import watch

    # Sentinel present → manual run (simplest path to FIRE_RUN).
    (tmp_path / "watch.trigger").write_text("")

    fake_popen = MagicMock()
    fake_popen.poll.return_value = 0  # success

    store_watch_mock = MagicMock()
    store_watch_mock.get_last_successful_run_at.return_value = None
    fake_app = _make_fake_app_context(store_watch=store_watch_mock)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False) as p:
        p.mock_subprocess.Popen.return_value = fake_popen
        p.set_single_cycle()

        watch(ctx)

    # The successful run must be persisted.
    store_watch_mock.set_last_successful_run_at.assert_called_once()


# ---------------------------------------------------------------------------
# 7.  test_run_failure_does_not_persist_or_reset_state  (ACC 10.4e)
# ---------------------------------------------------------------------------


def test_run_failure_does_not_persist_or_reset_state(tmp_path: Path) -> None:
    """Tracked Popen returns non-zero → ``set_last_successful_run_at`` NOT called, state untouched.

    The machine owns debounce/backoff resets (W7 anti-storm).  A failed run
    must neither persist the timestamp nor touch debounce/backoff fields.
    """
    from personalscraper.commands.watch import watch

    (tmp_path / "watch.trigger").write_text("")

    fake_popen = MagicMock()
    fake_popen.poll.return_value = 1  # failure

    store_watch_mock = MagicMock()
    store_watch_mock.get_last_successful_run_at.return_value = None
    fake_app = _make_fake_app_context(store_watch=store_watch_mock)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False) as p:
        p.mock_subprocess.Popen.return_value = fake_popen
        p.set_single_cycle()

        watch(ctx)

    # Failure must NOT persist the timestamp.
    store_watch_mock.set_last_successful_run_at.assert_not_called()


# ---------------------------------------------------------------------------
# 8.  test_poll_error_skips_cycle
# ---------------------------------------------------------------------------


def test_poll_error_skips_cycle(tmp_path: Path) -> None:
    """``get_completed()`` raises a TORRENT_LISTING_ERRORS member → cycle skipped, loop continues."""
    from personalscraper.commands.watch import watch

    fake_app = _make_fake_app_context(completed=[])

    # Make get_completed raise on first call, return [] on subsequent.
    fake_app.torrent_client.get_completed.side_effect = [
        ConnectionError("fake connection error"),
        [],
    ]

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False) as p:
        # 2 cycles: first hits the error, second succeeds normally.
        # _interruptible_sleep slices poll_interval_s=10 into 1 s chunks →
        #   11 slices = 10 (cycle 1 sleep) + 1 (cycle 2 early exit).
        p.set_time_sequence([0.0, 0.0], shutdown_after_sleeps=11)

        # Must not crash.
        watch(ctx)

    # 10 slices for cycle 1 (error path sleep) + 1 slice for cycle 2
    # (shutdown flag set during first chunk).
    assert p.mock_time.sleep.call_count == 11, (
        f"Expected 11 sleep calls (10 + 1 interrupt), got {p.mock_time.sleep.call_count}"
    )


# ---------------------------------------------------------------------------
# 9.  test_disabled_exits_immediately
# ---------------------------------------------------------------------------


def test_disabled_idles_until_shutdown(tmp_path: Path) -> None:
    """WatchConfig(enabled=False) → idle-sleep loop (no PM2 crash-loop).

    No app context, no poll, no spawn; exits cleanly on shutdown.
    """
    from personalscraper.commands.watch import watch

    fake_app = _make_fake_app_context()
    ctx = _make_ctx(tmp_path, enabled=False)

    with _WatchPatches(fake_app) as p:
        p.set_single_cycle()  # shutdown after the first sleep — bounds the idle loop
        watch(ctx)

    # Disabled → never builds the app context and never spawns a run…
    p.mock_build.assert_not_called()
    p.mock_subprocess.Popen.assert_not_called()
    # …but it DID idle (slept ≥ once) rather than returning immediately.
    assert p.mock_time.sleep.call_count >= 1


# ---------------------------------------------------------------------------
# 10.  test_sigterm_flag_stops_loop
# ---------------------------------------------------------------------------


def test_sigterm_flag_stops_loop(tmp_path: Path) -> None:
    """Set ``_shutdown_requested`` via sleep side-effect after 1 cycle → graceful shutdown."""
    from personalscraper.commands.watch import watch

    fake_app = _make_fake_app_context()
    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False) as p:
        p.set_single_cycle()

        watch(ctx)

    # After shutdown, acquire.close() and provider_registry.close() must have been called.
    fake_app.acquire.close.assert_called_once()
    fake_app.provider_registry.close.assert_called_once()


# ---------------------------------------------------------------------------
# 11.  _interruptible_sleep
# ---------------------------------------------------------------------------


def test_interruptible_sleep_returns_early_when_shutdown_requested() -> None:
    """``_interruptible_sleep`` returns early when ``_shutdown_requested`` is set mid-sleep.

    The shutdown flag (set by SIGTERM handler) is polled between 1 s slices.
    Patching ``time.sleep`` to count calls and set the flag after 2 slices
    must result in fewer calls than the duration (5) — i.e. the function
    exits early instead of sleeping the full 5 s.
    """
    import personalscraper.commands.watch as _wm

    call_count = [0]

    def _counting_sleep(secs: float) -> None:
        call_count[0] += 1
        if call_count[0] >= 2:
            _wm._shutdown_requested = True

    with patch.object(_wm.time, "sleep", side_effect=_counting_sleep):
        _wm._interruptible_sleep(5.0)

    # Flag set after 2 calls — must return in well under the 5 full slices.
    assert call_count[0] < 5, f"Expected _interruptible_sleep to return early (<5 calls), got {call_count[0]}"


# ---------------------------------------------------------------------------
# 12.  test_corrupt_tracker_skips_cycle  (ACC 10.8)
# ---------------------------------------------------------------------------


def test_corrupt_tracker_skips_cycle(tmp_path: Path) -> None:
    """Corrupt (non-empty, invalid JSON) tracker file → cycle skipped, no spawns.

    When ``ingested_torrents.json`` exists, has content, but ``load()`` returns
    ``{}`` (degradation on JSON errors), the watcher must skip the cycle
    entirely — treating the library as fresh would trigger mass cross-seed
    dispatch.
    """
    from personalscraper.commands.watch import watch

    # Write corrupt JSON to the tracker file (non-empty but unparseable).
    tracker_file = tmp_path / "ingested_torrents.json"
    tracker_file.write_text("{corrupt garbage", encoding="utf-8")

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()

        watch(ctx)

    # Guard must have skipped the cycle — no subprocess calls at all.
    p.mock_subprocess.Popen.assert_not_called()
    p.mock_subprocess.run.assert_not_called()


def test_valid_empty_tracker_proceeds_normally(tmp_path: Path) -> None:
    """Valid empty tracker (``{}``) → cycle proceeds normally (no skip).

    A tracker file containing valid JSON ``{}`` (e.g. after entry pruning or
    a fresh library with no ingested torrents yet) must NOT trigger the cycle
    guard.  The watcher must proceed to evaluate completed torrents and spawn
    as usual.
    """
    from personalscraper.commands.watch import watch

    # Write valid empty JSON to the tracker file.
    tracker_file = tmp_path / "ingested_torrents.json"
    tracker_file.write_text("{}", encoding="utf-8")

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()

        watch(ctx)

    # Guard must NOT have skipped — cross-seed must have been spawned.
    p.mock_subprocess.run.assert_called_once()
    run_args = p.mock_subprocess.run.call_args[0][0]
    assert "--hash" in run_args
    hash_idx = run_args.index("--hash")
    assert run_args[hash_idx + 1] == h


# ---------------------------------------------------------------------------
# 12b.  test_whitespace_tracker_skips_cycle  (ACC 11.1)
# ---------------------------------------------------------------------------


def test_whitespace_tracker_skips_cycle(tmp_path: Path) -> None:
    r"""Whitespace-only tracker file (``\n``) → cycle skipped, no spawns.

    A truncated write can leave a whitespace-only file with ``st_size > 0``.
    ``load()`` degrades to ``{}`` which would trigger mass dispatch.  The
    guard must detect this and skip the cycle before ``.keys()`` produces an
    empty frozenset.
    """
    from personalscraper.commands.watch import watch

    tracker_file = tmp_path / "ingested_torrents.json"
    tracker_file.write_text("\n", encoding="utf-8")

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()

        watch(ctx)

    # Guard must have skipped the cycle — no subprocess calls at all.
    p.mock_subprocess.Popen.assert_not_called()
    p.mock_subprocess.run.assert_not_called()


# ---------------------------------------------------------------------------
# 12c.  test_non_dict_tracker_skips_cycle  (ACC 11.1)
# ---------------------------------------------------------------------------


def test_non_dict_tracker_skips_cycle(tmp_path: Path) -> None:
    """Non-dict JSON tracker (``[1,2,3]``) → cycle skipped without crash.

    Before the guard, ``load()`` returned the list and ``.keys()`` raised
    ``AttributeError`` → daemon crash loop.  The guard must detect non-dict
    JSON and skip the cycle before reaching ``.keys()``.
    """
    from personalscraper.commands.watch import watch

    tracker_file = tmp_path / "ingested_torrents.json"
    tracker_file.write_text("[1,2,3]", encoding="utf-8")

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()

        watch(ctx)

    # Guard must have skipped the cycle — no subprocess calls at all.
    p.mock_subprocess.Popen.assert_not_called()
    p.mock_subprocess.run.assert_not_called()


# ---------------------------------------------------------------------------
# 12d.  test_io_error_tracker_skips_cycle  (ACC 11.1)
# ---------------------------------------------------------------------------


def test_io_error_tracker_skips_cycle(tmp_path: Path, monkeypatch: Any) -> None:
    """OSError on tracker ``read_text`` → cycle skipped, no spawns.

    When the tracker file exists but cannot be read (I/O error), the guard
    must skip the cycle with ``cause="io_error"`` instead of crashing.
    """
    from pathlib import Path as _Path

    from personalscraper.commands.watch import watch

    tracker_file = tmp_path / "ingested_torrents.json"
    tracker_file.write_text("{}", encoding="utf-8")

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    real_read_text = _Path.read_text

    def _fake_read_text(self: Any, *args: Any, **kwargs: Any) -> str:
        if self == tracker_file:
            raise OSError(5, "Input/output error")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(_Path, "read_text", _fake_read_text)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()

        watch(ctx)

    # Guard must have skipped the cycle — no subprocess calls at all.
    p.mock_subprocess.Popen.assert_not_called()
    p.mock_subprocess.run.assert_not_called()


# ---------------------------------------------------------------------------
# 12e.  test_undecodable_tracker_skips_cycle  (ACC 11.1)
# ---------------------------------------------------------------------------


def test_undecodable_tracker_skips_cycle(tmp_path: Path) -> None:
    """Invalid UTF-8 bytes in tracker file → cycle skipped, no spawns.

    A tracker file with invalid UTF-8 bytes raises ``UnicodeDecodeError``
    on ``read_text(encoding="utf-8")`` — a ``ValueError`` subclass that
    escapes ``except OSError``.  The guard must catch it with
    ``cause="undecodable"`` instead of crashing the daemon.
    """
    from personalscraper.commands.watch import watch

    tracker_file = tmp_path / "ingested_torrents.json"
    tracker_file.write_bytes(b"\xff\xfe\x00 garbage")

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()

        watch(ctx)

    # Guard must have skipped the cycle — no subprocess calls at all.
    p.mock_subprocess.Popen.assert_not_called()
    p.mock_subprocess.run.assert_not_called()


# ---------------------------------------------------------------------------
# 12f.  test_valid_nonempty_tracker_proceeds  (ACC 11.1)
# ---------------------------------------------------------------------------


def test_valid_nonempty_tracker_proceeds(tmp_path: Path) -> None:
    """Valid non-empty tracker (``{"abc123": {...}}``) → cycle proceeds normally.

    A tracker with real ingested entries must pass the guard and let the
    watcher evaluate completed torrents.  The guard validates the raw JSON
    on disk, not the output of ``load()``.
    """
    from personalscraper.commands.watch import watch

    tracker_file = tmp_path / "ingested_torrents.json"
    tracker_file.write_text(
        '{"abc123": {"name": "test", "action": "copied", "date": "2024-01-01"}}',
        encoding="utf-8",
    )

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()

        watch(ctx)

    # Guard must NOT have skipped — cross-seed must have been spawned
    # (the completed hash is not in the mocked ingested set).
    p.mock_subprocess.run.assert_called_once()
    run_args = p.mock_subprocess.run.call_args[0][0]
    assert "--hash" in run_args
    hash_idx = run_args.index("--hash")
    assert run_args[hash_idx + 1] == h


# ---------------------------------------------------------------------------
# 13.  test_cross_seed_child_timeout_retries  (ACC 10.8)
# ---------------------------------------------------------------------------


def test_cross_seed_child_timeout_retries(tmp_path: Path) -> None:
    """``subprocess.run`` raises ``TimeoutExpired`` → hash removed, retried next cycle.

    The daemon must not crash on a hung child.  Removing the hash from
    ``cross_seed_dispatched`` lets it retry next cycle; the acquire.db
    exclude-recent guard prevents tracker hammering.
    """
    from personalscraper.commands.watch import watch

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        # 2 cycles: first times out (hash removed), second retries.
        # poll_interval_s=10 → 10 sleep calls per cycle → 20 for two cycles.
        p.set_time_sequence([0.0, 0.0], shutdown_after_sleeps=11)

        # Cycle 1: TimeoutExpired → hash removed from dispatched.
        # Cycle 2: hash no longer in dispatched → FIRE_CROSS_SEED again.
        p.mock_subprocess.run.side_effect = _subprocess_module.TimeoutExpired(
            cmd=["fake"],
            timeout=1800,
        )

        watch(ctx)

    # run must have been called twice — retry on cycle 2.
    assert p.mock_subprocess.run.call_count == 2, (
        f"Expected 2 cross-seed spawns (initial + retry), got {p.mock_subprocess.run.call_count}"
    )


# ---------------------------------------------------------------------------
# 14.  test_cross_seed_child_failure_retries  (ACC 10.8)
# ---------------------------------------------------------------------------


def test_cross_seed_child_failure_retries(tmp_path: Path) -> None:
    """Child ``returncode != 0`` → stderr logged, hash removed, retried next cycle.

    After a failed spawn the hash must be removed from
    ``cross_seed_dispatched`` so the next cycle re-attempts it.  The stderr
    tail (≤500 chars) is included in the warning log for diagnostics.
    """
    from personalscraper.commands.watch import watch

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        # 2 cycles: first fails (hash removed), second retries.
        p.set_time_sequence([0.0, 0.0], shutdown_after_sleeps=11)

        # Non-zero returncode with stderr.
        fake_result = MagicMock()
        fake_result.returncode = 1
        fake_result.stderr = b"Error: tracker unreachable\nTraceback (most recent call last):\n..."
        p.mock_subprocess.run.return_value = fake_result

        watch(ctx)

    # run must have been called twice — retry on cycle 2.
    assert p.mock_subprocess.run.call_count == 2, (
        f"Expected 2 cross-seed spawns (initial + retry), got {p.mock_subprocess.run.call_count}"
    )


# ---------------------------------------------------------------------------
# 14a.  test_child_timeout_derived_from_config  (ACC 11.2)
# ---------------------------------------------------------------------------


def test_child_timeout_derived_from_config(tmp_path: Path) -> None:
    """Child timeout = max(1800, 2*verify_timeout_s + 300) from config.

    With ``verify_timeout_s=1200``, the computed timeout must be
    ``max(1800, 2×1200 + 300) = 2700``.
    """
    from personalscraper.commands.watch import watch

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True, verify_timeout_s=1200)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()
        p.mock_subprocess.run.return_value.returncode = 0

        watch(ctx)

    p.mock_subprocess.run.assert_called_once()
    _, kwargs = p.mock_subprocess.run.call_args
    assert kwargs.get("timeout") == 2700, (
        f"Expected child timeout=2700 (max(1800, 2×1200+300)), got {kwargs.get('timeout')}"
    )


# ---------------------------------------------------------------------------
# 14b.  test_shutdown_flag_mid_spawn_stops_remaining_hashes  (ACC 11.2)
# ---------------------------------------------------------------------------


def test_shutdown_flag_mid_spawn_stops_remaining_hashes(tmp_path: Path) -> None:
    """_shutdown_requested mid-list stops remaining spawns after first hash.

    Three hashes queued, shutdown flag set after the first spawn → only
    one subprocess.run call, remaining two hashes removed from dispatched.
    """
    import personalscraper.commands.watch as _wm
    from personalscraper.commands.watch import watch

    h1 = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    h2 = "b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b1"
    h3 = "c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b2"
    completed = [_completed_item(hash=h, name=f"t{i}") for i, h in enumerate([h1, h2, h3])]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()

        # Set shutdown after the first spawn completes.
        def _run_side_effect(*args: Any, **kwargs: Any) -> MagicMock:
            _wm._shutdown_requested = True
            result = MagicMock()
            result.returncode = 0
            return result

        p.mock_subprocess.run.side_effect = _run_side_effect

        watch(ctx)

    # Only the first hash must have been spawned; the other two are skipped.
    assert p.mock_subprocess.run.call_count == 1, (
        f"Expected 1 spawn before shutdown interrupt, got {p.mock_subprocess.run.call_count}"
    )


# ---------------------------------------------------------------------------
# 14c.  test_third_failure_gives_up  (ACC 11.2)
# ---------------------------------------------------------------------------


def test_third_failure_gives_up(tmp_path: Path) -> None:
    """After 3 consecutive failures, hash is NOT retried on cycle 4.

    The first 3 failures remove the hash from dispatched (retry), but the
    3rd increments the counter to 3 → gave_up → hash left in dispatched →
    cycle 4 skips it.
    """
    from personalscraper.commands.watch import watch

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        # 4 cycles: 3 retries + 1 skip.
        # poll_interval_s=10 → 10 sleeps per cycle → 31 sleeps total.
        p.set_time_sequence([0.0, 0.0, 0.0, 0.0], shutdown_after_sleeps=31)

        p.mock_subprocess.run.return_value.returncode = 1  # always fails

        watch(ctx)

    # After 3 failures, the 4th cycle must NOT spawn.
    assert p.mock_subprocess.run.call_count == 3, (
        f"Expected 3 spawns (3 retries then gave_up), got {p.mock_subprocess.run.call_count}"
    )


# ---------------------------------------------------------------------------
# 14d.  test_timeout_expired_handles_stderr_tail  (ACC 11.2)
# ---------------------------------------------------------------------------


def test_timeout_expired_handles_stderr_tail(tmp_path: Path) -> None:
    """TimeoutExpired with stderr → daemon survives, hash retries.

    The TimeoutExpired path must extract stderr_tail from exc.stderr
    and log it without crashing.  The hash is removed from dispatched
    (failure < 3) so the next cycle retries.
    """
    from personalscraper.commands.watch import watch

    h = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
    completed = [_completed_item(hash=h, name="fresh.torrent")]
    fake_app = _make_fake_app_context(completed=completed)

    ctx = _make_ctx(tmp_path, enabled=True)

    with _WatchPatches(fake_app, is_lock_held=False, ingested={}) as p:
        # 2 cycles: first times out (hash removed), second retries.
        p.set_time_sequence([0.0, 0.0], shutdown_after_sleeps=11)

        stderr_bytes = b"recheck failed: disk full\n" * 50  # >500 bytes
        p.mock_subprocess.run.side_effect = _subprocess_module.TimeoutExpired(
            cmd=["fake"],
            timeout=1800,
            stderr=stderr_bytes,
        )

        watch(ctx)

    # Must have retried on cycle 2 (one failure < 3).
    assert p.mock_subprocess.run.call_count == 2, (
        f"Expected 2 spawns (initial + retry after timeout), got {p.mock_subprocess.run.call_count}"
    )


# ---------------------------------------------------------------------------
# 15.  ACC-8 — help tests via CliRunner
# ---------------------------------------------------------------------------


def test_watch_help(tmp_path: Path) -> None:
    """ACC-8: ``personalscraper watch --help`` exits 0."""
    from personalscraper.cli_app import app

    config = _make_watch_config(tmp_path, enabled=True)

    with (
        patch("personalscraper.conf.loader.load_config", return_value=config),
        patch("personalscraper.conf.loader.resolve_config_path", return_value=Path("/fake/config.json5")),
    ):
        runner = CliRunner()
        result = runner.invoke(app, ["watch", "--help"])

    assert result.exit_code == 0, f"watch --help failed:\n{result.output}"


def test_watch_now_help(tmp_path: Path) -> None:
    """ACC-8: ``personalscraper watch-now --help`` exits 0."""
    from personalscraper.cli_app import app

    config = _make_watch_config(tmp_path, enabled=True)

    with (
        patch("personalscraper.conf.loader.load_config", return_value=config),
        patch("personalscraper.conf.loader.resolve_config_path", return_value=Path("/fake/config.json5")),
    ):
        runner = CliRunner()
        result = runner.invoke(app, ["watch-now", "--help"])

    assert result.exit_code == 0, f"watch-now --help failed:\n{result.output}"


# ---------------------------------------------------------------------------
# Client scope — one poll cycle reads only the instance's own category
# ---------------------------------------------------------------------------


def _poll_once(tmp_path: Path, torrent_config: Any, client: Any) -> Any:
    """Run one poll cycle against *client* under the given ``config.torrent``.

    Args:
        tmp_path: Pytest temporary directory (the daemon data dir; no tracker file).
        torrent_config: The ``config.torrent`` section the poll reads its scope from.
        client: The torrent client to poll.

    Returns:
        The cycle's ``WatcherInput``.
    """
    from personalscraper.app.supervisor.watching import _poll  # noqa: PLC0415

    config = MagicMock()
    config.torrent = torrent_config
    inp, _ = _poll(client, config, tmp_path, [], None, {})
    assert inp is not None
    return inp


def test_poll_under_scope_sees_only_its_own_completed_torrent(tmp_path: Path) -> None:
    """Under a scope the other instance's completed torrent is not in the cycle's input."""
    inp = _poll_once(tmp_path, SCOPED_TORRENT_CONFIG, shared_client())
    assert inp.completed_hashes == {PREPROD_HASH}


def test_poll_without_scope_sees_every_completed_torrent(tmp_path: Path) -> None:
    """Characterisation: no scope, every completed torrent is in the input."""
    inp = _poll_once(tmp_path, UNSCOPED_TORRENT_CONFIG, shared_client())
    assert inp.completed_hashes == {PREPROD_HASH, PROD_HASH, OTHER_CATEGORY_HASH}


def test_poll_under_scope_counts_only_its_own_downloads(tmp_path: Path) -> None:
    """Under a scope the other instance's running download does not hold the quiescence gate."""
    inp = _poll_once(tmp_path, SCOPED_TORRENT_CONFIG, shared_client(progress=0.5))
    assert inp.downloading_count == 1


def test_poll_without_scope_counts_every_download(tmp_path: Path) -> None:
    """Characterisation: no scope, every running download counts."""
    inp = _poll_once(tmp_path, UNSCOPED_TORRENT_CONFIG, shared_client(progress=0.5))
    assert inp.downloading_count == 3


def test_poll_without_scope_ignores_the_sandboxes_downloads(tmp_path: Path) -> None:
    """Prod counts only the torrents outside the sandbox categories: a sandbox download holds nothing."""
    from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig  # noqa: PLC0415

    prod_config = TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(sandbox_categories=("tm-preprod",))})
    inp = _poll_once(tmp_path, prod_config, shared_client(progress=0.5))
    assert inp.downloading_count == 2  # prod's and the other category's; not the sandbox's


def test_poll_without_scope_ignores_a_sandbox_subcategory_download(tmp_path: Path) -> None:
    """A sandbox torrent in a qBittorrent subcategory (``tm-preprod/x``) is the sandbox's: it holds nothing."""
    from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig  # noqa: PLC0415

    prod_config = TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(sandbox_categories=("tm-preprod",))})
    client = shared_client(progress=0.5)
    sub = torrent("d" * 40, "tm-preprod/x", progress=0.5)
    sibling = torrent("e" * 40, "tm-preprod-other", progress=0.5)
    items = [*client.get_by_hashes(client.get_all_hashes()), sub, sibling]
    client.get_all_hashes.return_value = {i.hash for i in items}
    client.get_by_hashes.side_effect = lambda hs: [i for i in items if i.hash in hs]
    inp = _poll_once(tmp_path, prod_config, client)
    # prod's, the other category's and a sibling whose name merely starts with the sandbox's; not the subcategory
    assert inp.downloading_count == 3


@pytest.mark.parametrize(("torrent_config", "popens"), [(SCOPED_TORRENT_CONFIG, 0), (UNSCOPED_TORRENT_CONFIG, 1)])
def test_watch_builds_a_scoped_service_on_a_scoped_config(tmp_path: Path, torrent_config: Any, popens: int) -> None:
    """The daemon scopes its decision engine from the config: no safety-net run on a scoped boot, one otherwise."""
    from personalscraper.commands.watch import watch  # noqa: PLC0415

    ctx = _make_ctx(tmp_path, enabled=True)
    ctx.obj.config.torrent = torrent_config
    with _WatchPatches(_make_fake_app_context(), is_lock_held=False, ingested={}) as p:
        p.set_single_cycle()
        watch(ctx)

    assert p.mock_subprocess.Popen.call_count == popens


def _poll_scoped_items(tmp_path: Path, items: list[Any]) -> Any:
    """Run one scoped poll cycle over completed torrents of the scope's category.

    Args:
        tmp_path: Pytest temporary directory.
        items: The completed torrents the client lists.

    Returns:
        The cycle's ``WatcherInput``.
    """
    client = MagicMock(spec=QBitClient)
    client.get_completed.return_value = items
    client.get_by_category.return_value = items
    client.get_by_hashes.side_effect = lambda hs: [i for i in items if i.hash in hs]
    return _poll_once(tmp_path, SCOPED_TORRENT_CONFIG, client)


def test_poll_under_scope_works_own_grab_and_skips_seed_only_and_untagged(tmp_path: Path) -> None:
    """Under a scope an own grab (seed-pure for v0) is work; an own seed-only and an untagged one are skipped."""
    grab, cross_seed, untagged = "1" * 40, "2" * 40, "3" * 40
    inp = _poll_scoped_items(
        tmp_path,
        [
            torrent(grab, SCOPE.category, tags=["c411", *SCOPE.grab_tags]),
            torrent(cross_seed, SCOPE.category, tags=list(SCOPE.cross_seed_tags)),
            torrent(untagged, SCOPE.category, tags=["c411"]),
        ],
    )
    assert inp.triage_skipped_hashes == {cross_seed, untagged}


def test_poll_without_scope_skips_seed_pure_only(tmp_path: Path) -> None:
    """Characterisation: no scope, a seed-pure torrent is skipped and an untagged one is work."""
    items = [torrent(PROD_HASH, None, tags=[SEED_PURE]), torrent(OTHER_CATEGORY_HASH, None, tags=[])]
    client = MagicMock(spec=QBitClient)
    client.get_completed.return_value = items
    client.get_all_hashes.return_value = {i.hash for i in items}
    inp = _poll_once(tmp_path, UNSCOPED_TORRENT_CONFIG, client)
    assert inp.triage_skipped_hashes == {PROD_HASH}

"""CLI tests for ``personalscraper grab``."""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

from typer.testing import CliRunner

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.cli import app
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests._follows import seeded

runner = CliRunner()


# ── 1. Smoke ────────────────────────────────────────────────────────────────────


def test_grab_command_registered() -> None:
    """The ``grab`` command must appear in the app's help output."""
    result = runner.invoke(app, ["--help"])
    assert "grab" in result.output, f"Expected 'grab' in help output; got:\n{result.output}"


def test_grab_help_exits_zero() -> None:
    """``grab --help`` exits 0 and mentions --dry-run / --limit."""
    result = runner.invoke(app, ["grab", "--help"])
    assert result.exit_code == 0, result.output
    assert "--dry-run" in result.output
    assert "--limit" in result.output


# ── 2. Dry-run E2E — side-effect-free ───────────────────────────────────────────


def _make_mock_app_context(*, acquire):
    """Build a minimal AppContext with the given acquire context."""
    from personalscraper.core.app_context import AppContext
    from personalscraper.core.event_bus import EventBus

    return AppContext(
        config=MagicMock(),
        settings=MagicMock(),
        event_bus=EventBus(),
        provider_registry=MagicMock(),
        acquire=acquire,
    )


def test_grab_dry_run_prints_top_candidate(tmp_path: Path, monkeypatch) -> None:
    """E2E: --dry-run prints top candidate without side effects.

    Seeded wanted item stays 'available' — no state change, no add call.
    """
    # 1. Seed a real acquire.db with one item a search found a release for.
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = seeded(build_acquire_store(cfg), "Movie", 2020)
    seed_store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=12345),
            kind="movie",
            status="available",
            enqueued_at=int(time.time()),
            followed_id=1,
        )
    )
    seed_store.close()

    # 2. Build a mock tracker registry that returns one candidate.
    mock_result = TrackerResult(
        provider="c411",
        tracker_id="t1",
        title="Movie 2020 MULTi 1080p BluRay x265-GRP",
        size=ByteSize(5_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash="abc123",
        download_url="https://c411.test/t/1",
    )
    mock_outcome = SearchOutcome(results=[mock_result], trackers_queried=1, trackers_errored=0)

    mock_registry = MagicMock()
    mock_registry.search_candidates.return_value = mock_outcome
    # F4: the dry-run now runs the real hard-filter → dedup → rank tail and reads
    # the registry's ranking (config.ranking in prod). With a single candidate the
    # ranked Top is that candidate, so this still asserts it is printed.
    mock_registry.ranking = RankingConfig()

    # Re-open a store pointing at the same seeded DB (lazy open — reads existing data).
    test_store = build_acquire_store(cfg)

    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(
        tracker_registry=mock_registry,
        store=test_store,
        grab=None,  # dry-run: no torrent client needed
    )
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    # 3. Run grab --dry-run.
    result = runner.invoke(app, ["grab", "--dry-run"])

    # 4. Assert the output contains the top candidate info.
    assert result.exit_code == 0, f"Expected exit 0; got {result.exit_code}:\n{result.output}"
    assert "Movie 2020" in result.output, f"Expected 'Movie 2020' in dry-run output; got:\n{result.output}"

    # 5. Side-effect-free: the wanted item must still be 'available'.
    test_store2 = build_acquire_store(cfg)
    pending = test_store2.wanted.list_available()
    assert len(pending) == 1, f"Expected 1 available item; got {len(pending)}"
    assert pending[0].grabbed_hash is None, f"Expected grabbed_hash=None (no add); got {pending[0].grabbed_hash!r}"
    test_store2.close()
    test_store.close()


def test_grab_dry_run_asks_for_what_the_grab_would_take(tmp_path: Path, monkeypatch) -> None:
    """Only a request a search found a release for is asked: the others wait for their search, as in a real grab.

    The trial of the switchover's rehearsal searched the trackers for every request waiting, which a grab never does.
    """
    from personalscraper.acquire.context import AcquireContext

    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    store = seeded(build_acquire_store(cfg), "Show", 2020)
    now = int(time.time())

    def ask(kind: str, status: str, season: int | None = None, episode: int | None = None, age: int = 0) -> int:
        """Write one request of the follow."""
        return store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=1),
                kind=kind,
                status=status,
                season=season,
                episode=episode,
                enqueued_at=now - age,
                followed_id=1,
            )
        )

    ask("episode", "pending", 1, 1)
    ask("episode", "available", 1, 2)
    ask("season", "available", 2, age=400 * 86400)
    ask("season", "pending", 3)
    ask("episode", "available", 3, 1)
    held = ask("episode", "available", 1, 3)
    store.wanted.record_grab_failure(held, "chosen_release_gone", now)
    registry = MagicMock()
    registry.search_candidates.return_value = SearchOutcome(results=[], trackers_queried=1, trackers_errored=0)
    registry.ranking = RankingConfig()
    context = _make_mock_app_context(acquire=AcquireContext(tracker_registry=registry, store=store, grab=None))

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield context

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])

    assert result.exit_code == 0, result.output
    asked = {call.args[0] for call in registry.search_candidates.call_args_list}
    assert asked == {"Show S01E02"}
    assert "Would fall back to episodes:" in result.output
    assert "Would be left to its season's request:" in result.output
    store.close()


def test_grab_dry_run_nothing_to_take(tmp_path: Path, monkeypatch) -> None:
    """--dry-run with nothing found by a search says so, and how many requests still wait for one."""
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    empty_store = seeded(build_acquire_store(cfg), "Movie", 2020)
    empty_store.wanted.add(
        WantedItem(media_ref=MediaRef(tvdb_id=1), kind="movie", status="pending", enqueued_at=1, followed_id=1)
    )

    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(
        tracker_registry=MagicMock(),
        store=empty_store,
        grab=None,
    )
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "no request has a found release (1 still to be searched)" in " ".join(result.output.split())
    empty_store.close()


# ── 3. No-torrent-client path ───────────────────────────────────────────────────


def test_grab_fails_loud_when_no_torrent_client(monkeypatch) -> None:
    """Without torrent client (grab is None), grab (non-dry-run) exits with error."""
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(
        tracker_registry=MagicMock(),
        store=None,
        grab=None,
    )
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab"])

    assert result.exit_code != 0 or "No torrent client" in result.output, (
        f"Expected non-zero exit or 'No torrent client' message; got exit={result.exit_code}:\n{result.output}"
    )


# ── 4. --limit flag ─────────────────────────────────────────────────────────────


def test_grab_dry_run_respects_limit(tmp_path: Path, monkeypatch) -> None:
    """--limit 1 over 2 takeable items processes only the first."""
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = seeded(build_acquire_store(cfg), "Movie", 2020)
    now = int(time.time())
    seed_store.wanted.add(
        WantedItem(media_ref=MediaRef(tvdb_id=111), kind="movie", status="available", enqueued_at=now, followed_id=1)
    )
    seed_store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=222), kind="movie", status="available", enqueued_at=now + 1, followed_id=1
        )
    )
    seed_store.close()

    mock_result = TrackerResult(
        provider="c411",
        tracker_id="t1",
        title="Limited Movie 2024 1080p x265-GRP",
        size=ByteSize(3_000_000_000),
        seeders=10,
        leechers=0,
        resolution="1080p",
        info_hash="def456",
        download_url="https://c411.test/t/2",
    )
    mock_outcome = SearchOutcome(results=[mock_result], trackers_queried=1, trackers_errored=0)

    mock_registry = MagicMock()
    mock_registry.search_candidates.return_value = mock_outcome
    # F4: dry-run runs the real filter→dedup→rank tail and reads registry.ranking.
    mock_registry.ranking = RankingConfig()

    test_store = build_acquire_store(cfg)

    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(
        tracker_registry=mock_registry,
        store=test_store,
        grab=None,
    )
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run", "--limit", "1"])

    assert result.exit_code == 0, result.output
    # Should only print one "Item:" line
    item_lines = [line for line in result.output.split("\n") if line.strip().startswith("Item:")]
    assert len(item_lines) == 1, f"Expected 1 item with --limit 1; got {len(item_lines)}:\n{result.output}"
    assert "tvdb_id=111" in result.output or "111" in item_lines[0]
    test_store.close()


# ── RedisEventPublisher wiring (F3 / F12 / F29 — tm-shell dispatch C) ──────


def test_grab_wires_publisher_and_closes(tmp_path: Path, monkeypatch) -> None:
    """A grab tells the open interfaces what it does, then closes its publisher; a dry run tells nobody."""
    from unittest.mock import patch

    from personalscraper.acquire.context import AcquireContext
    from personalscraper.core.app_context import AppContext
    from personalscraper.core.event_bus import EventBus

    event_bus = EventBus()
    mock_acquire = AcquireContext(
        tracker_registry=MagicMock(),
        store=None,
        grab=None,
    )
    app_ctx = AppContext(
        config=MagicMock(),
        settings=MagicMock(),
        event_bus=event_bus,
        provider_registry=MagicMock(),
        acquire=mock_acquire,
    )
    mock_publisher = MagicMock()

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    with patch(
        "personalscraper.commands.grab.build_redis_publisher",
        return_value=mock_publisher,
    ) as mock_build:
        assert runner.invoke(app, ["grab", "--dry-run"]).exit_code == 0
        mock_build.assert_not_called()
        result = runner.invoke(app, ["grab"])

    assert result.exit_code == 1, "no torrent client here: the grab stops there"
    mock_build.assert_called_once()
    # The event_bus argument must be the same instance we wired.
    assert mock_build.call_args[0][0] is app_ctx.event_bus
    mock_publisher.close.assert_called_once()


def test_grab_no_close_when_publisher_is_none(tmp_path: Path, monkeypatch) -> None:
    """When ``build_redis_publisher`` returns None, no .close() is attempted."""
    from unittest.mock import patch

    from personalscraper.acquire.context import AcquireContext
    from personalscraper.core.app_context import AppContext
    from personalscraper.core.event_bus import EventBus

    event_bus = EventBus()
    mock_acquire = AcquireContext(
        tracker_registry=MagicMock(),
        store=None,
        grab=None,
    )
    app_ctx = AppContext(
        config=MagicMock(),
        settings=MagicMock(),
        event_bus=event_bus,
        provider_registry=MagicMock(),
        acquire=mock_acquire,
    )

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    with patch(
        "personalscraper.commands.grab.build_redis_publisher",
        return_value=None,
    ) as mock_build:
        result = runner.invoke(app, ["grab"])

    assert isinstance(result.exception, SystemExit) and result.exit_code == 1, "no torrent client: it stops there"
    mock_build.assert_called_once()
    # No .close() on a None return — the guard must prevent it.


# ── 5. The tunnels handed to the reconcile (K4b P10) ────────────────────────────


def test_grab_hands_the_environment_s_tunnels_to_the_reconcile(monkeypatch) -> None:
    """The real grab's reconcile gets what ``VanishedTunnels.for_environment`` opens, closed after."""
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.acquire.reconcile import ReconcileSummary
    from personalscraper.acquire.service import RunSummary
    from personalscraper.app.tunnels.closures import VanishedTunnels

    tunnels = object()
    opened: list[str] = []

    @contextmanager
    def _for_environment(config, event_bus):
        opened.append("opened")
        yield tunnels
        opened.append("closed")

    handed: dict[str, object] = {}

    def _reconcile(acquire, event_bus, console, **kwargs):
        handed.update(kwargs, open=opened[:])
        return ReconcileSummary()

    grab_core = MagicMock()
    grab_core.service.run.return_value = RunSummary()
    app_ctx = _make_mock_app_context(acquire=AcquireContext(tracker_registry=MagicMock(), store=None, grab=grab_core))

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)
    monkeypatch.setattr("personalscraper.commands.grab.acquisition_queue.supervised", lambda config, console: False)
    monkeypatch.setattr("personalscraper.commands.grab._reconcile_before_run", _reconcile)
    monkeypatch.setattr("personalscraper.commands.grab._reswitch_before_run", lambda *args, **kwargs: None)
    monkeypatch.setattr("personalscraper.commands.grab.grab_counts", lambda summary, reconcile: {})
    monkeypatch.setattr(VanishedTunnels, "for_environment", _for_environment)

    result = runner.invoke(app, ["grab"])

    assert result.exit_code == 0, result.output
    assert handed["vanished"] is tunnels
    assert handed["open"] == ["opened"]
    assert opened == ["opened", "closed"]

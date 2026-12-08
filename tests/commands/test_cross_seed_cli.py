"""CLI tests for ``personalscraper cross-seed`` commands.

Covers the ``--sweep`` and ``--hash`` sub-commands registered in
:mod:`personalscraper.commands.cross_seed`, including mutual-exclusion
gating, the ``--help`` output (ACC-5), and the "no compatible torrent
client" path.
"""

import os
import time
from collections.abc import Iterator
from dataclasses import fields
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from personalscraper.acquire.cross_seed import CrossSeedResult, SweepResult
from personalscraper.acquire.events import CrossSeedRejected
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import (
    CrossSeedJob,
    RequestState,
    RunKind,
    RunRequest,
    RunTrigger,
    Settlement,
    WaitReason,
)
from personalscraper.cli_state import AppCtx
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from tests.integration.acquire.test_cross_seed_service import (
    _SOURCE_HASH,
    _TRACKER_C411,
    _TRACKER_DRAUPNIRR,
    FakeTorrentClient,
    FakeTracker,
    FakeTransport,
    _build_service,
    _candidate_result,
    _source_item,
    make_config,
    make_registry,
    make_torrent_bytes,
)

runner = CliRunner()


def _make_app() -> Any:
    """Import the root CLI app, triggering ``cross-seed`` registration."""
    import personalscraper.cli as _cli  # noqa: F401
    from personalscraper.cli_app import app

    return app


def _invoke(args: list[str], *, cross_seed_service: Any = None) -> Any:
    """Invoke ``cross-seed`` with mocked ``per_step_boundary`` and ``get_settings``.

    Patches both so no real ``config/`` or torrent client is needed.  The
    autouse ``_mock_cli_config_load`` fixture in ``tests/commands/conftest.py``
    already patches ``load_config`` → ``test_config`` for CI safety; this
    helper replaces the context-manager boundary that would otherwise try to
    build a real :class:`~personalscraper.acquire.context.AcquireContext`.

    Args:
        args: CLI args (e.g. ``["cross-seed", "--sweep"]``).
        cross_seed_service: Mock :class:`CrossSeedService` to inject, or
            ``None`` to simulate "not configured"
            (``acquire.cross_seed is None``).

    Returns:
        The :class:`typer.testing.Result` from ``CliRunner.invoke``.
    """
    app = _make_app()

    mock_acquire = MagicMock()
    mock_acquire.cross_seed = cross_seed_service

    mock_app_context = MagicMock()
    mock_app_context.acquire = mock_acquire

    with (
        patch("personalscraper.commands.cross_seed.per_step_boundary") as mock_boundary,
        patch("personalscraper.commands.cross_seed.cli_helpers.get_settings", return_value=MagicMock()),
    ):
        mock_boundary.return_value.__enter__ = MagicMock(return_value=mock_app_context)
        mock_boundary.return_value.__exit__ = MagicMock(return_value=False)

        obj = AppCtx(config=MagicMock(), config_override=None)
        result = runner.invoke(app, args, obj=obj)

    return result


# ── 1.  --sweep ────────────────────────────────────────────────────────────


def test_cross_seed_sweep_exits_zero() -> None:
    """``cross-seed --sweep`` exits 0 when the sweep completes successfully."""
    mock_service = MagicMock()
    mock_service.sweep.return_value = SweepResult(checked=0, injected=0, quota_exhausted=False)

    result = _invoke(["cross-seed", "--sweep"], cross_seed_service=mock_service)

    assert result.exit_code == 0, f"Expected exit 0; got {result.exit_code}:\n{result.output}"
    mock_service.sweep.assert_called_once()


# ── 2.  --hash ─────────────────────────────────────────────────────────────


def test_cross_seed_hash_exits_zero() -> None:
    """``cross-seed --hash H`` exits 0 when the check returns skipped."""
    mock_service = MagicMock()
    mock_service.check.return_value = CrossSeedResult(
        injected=[],
        rejected=[],
        skipped=True,
        skip_reason="disabled",
    )

    result = _invoke(["cross-seed", "--hash", "abc123"], cross_seed_service=mock_service)

    assert result.exit_code == 0, f"Expected exit 0; got {result.exit_code}:\n{result.output}"
    mock_service.check.assert_called_once_with("abc123")


# ── 3.  No args (mutual exclusion) ─────────────────────────────────────────


def test_cross_seed_no_args_exits_two() -> None:
    """``cross-seed`` with no args exits 2 — at least one flag required."""
    result = _invoke(["cross-seed"])

    assert result.exit_code == 2, f"Expected exit 2; got {result.exit_code}:\n{result.output}"


# ── 4.  Both --sweep and --hash (mutual exclusion) ─────────────────────────


def test_cross_seed_both_args_exits_two() -> None:
    """``cross-seed --sweep --hash H`` exits 2 — mutual exclusion."""
    result = _invoke(["cross-seed", "--sweep", "--hash", "abc123"])

    assert result.exit_code == 2, f"Expected exit 2; got {result.exit_code}:\n{result.output}"


# ── 5.  --help (ACC-5) ─────────────────────────────────────────────────────


def test_cross_seed_help_shows_options() -> None:
    """ACC-5: ``--sweep`` and ``--hash`` are documented in help output."""
    app = _make_app()
    result = runner.invoke(app, ["cross-seed", "--help"])

    assert result.exit_code == 0, result.output
    assert "--sweep" in result.output, f"Expected --sweep in help output; got:\n{result.output}"
    assert "--hash" in result.output, f"Expected --hash in help output; got:\n{result.output}"


# ── 6.  Service handle is None ─────────────────────────────────────────────


def test_cross_seed_service_none_exits_one() -> None:
    """When ``acquire.cross_seed is None``, exits 1 with clear message."""
    result = _invoke(["cross-seed", "--sweep"], cross_seed_service=None)

    assert result.exit_code == 1, f"Expected exit 1; got {result.exit_code}:\n{result.output}"
    assert "no compatible torrent client" in result.output.lower() or "not available" in result.output.lower(), (
        f"Expected 'not available' or 'no compatible torrent client' in output; got:\n{result.output}"
    )


# ── 7.  Sweep lister failure → exit 1 (sub-phase 10.7b) ───────────────────


def test_cross_seed_sweep_lister_failed_exits_one() -> None:
    """``cross-seed --sweep`` exits 1 when ``lister_failed`` is True."""
    mock_service = MagicMock()
    mock_service.sweep.return_value = SweepResult(
        checked=0,
        injected=0,
        quota_exhausted=False,
        lister_failed=True,
    )

    result = _invoke(["cross-seed", "--sweep"], cross_seed_service=mock_service)

    assert result.exit_code == 1, f"Expected exit 1 for lister_failed; got {result.exit_code}:\n{result.output}"
    assert "could not enumerate" in result.output.lower() or "failed" in result.output.lower(), (
        f"Expected red error about enumeration failure; got:\n{result.output}"
    )


# ── 8.  Sweep item_errors → yellow warning, total-failure exit (11.4) ────────


def test_sweep_item_errors_yellow_warning_exit_zero() -> None:
    """Item errors > 0 but checked > 0 → yellow warning, exit 0 (partial success)."""
    mock_service = MagicMock()
    mock_service.sweep.return_value = SweepResult(
        checked=5,
        injected=3,
        item_errors=2,
        quota_exhausted=False,
    )

    result = _invoke(["cross-seed", "--sweep"], cross_seed_service=mock_service)

    assert result.exit_code == 0, f"Expected exit 0 for partial success; got {result.exit_code}:\n{result.output}"
    assert "2 item error" in result.output.lower(), (
        f"Expected yellow warning about 2 item errors; got:\n{result.output}"
    )
    assert "Sweep complete" in result.output, f"Expected green Sweep complete; got:\n{result.output}"


def test_sweep_all_items_errored_exit_one() -> None:
    """All items errored (item_errors > 0, checked == 0) → exit 1 (total failure)."""
    mock_service = MagicMock()
    mock_service.sweep.return_value = SweepResult(
        checked=0,
        injected=0,
        item_errors=3,
        quota_exhausted=False,
    )

    result = _invoke(["cross-seed", "--sweep"], cross_seed_service=mock_service)

    assert result.exit_code == 1, f"Expected exit 1 for total failure; got {result.exit_code}:\n{result.output}"
    assert "all items raised errors" in result.output.lower() or "sweep failed" in result.output.lower(), (
        f"Expected red 'all items raised errors' or 'Sweep failed'; got:\n{result.output}"
    )


# ── 9.  A candidate is never named by its URL ──────────────────────────────


@pytest.mark.parametrize(
    ("tracker_id", "expected_id"),
    [
        pytest.param("456", "draupnirr:456", id="id"),
        pytest.param("", "unknown", id="no-id"),
        pytest.param("https://dl.example.com/get?apikey=SENTINEL", "unknown", id="url-as-id"),
        pytest.param("/get/456?apikey=SENTINEL", "unknown", id="relative-url-as-id"),
    ],
)
def test_cross_seed_hash_never_names_a_candidate_by_its_url(
    tmp_path: Path,
    tracker_id: str,
    expected_id: str,
) -> None:
    """A rejected candidate with no hash shows neither its URL nor the key it holds, in the event or the output."""
    url = "https://dl.example.com/get?apikey=SENTINEL&id=456"
    source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
    client = FakeTorrentClient(completed=[_source_item()])
    client.seed_files(_SOURCE_HASH, source_files)
    client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

    transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
    # Another piece length: the candidate is fetched, then rejected by the structural match.
    transport.seed(url, make_torrent_bytes(name=_source_item().name, files=source_files, piece_length=524288))
    registry = make_registry(
        {
            _TRACKER_C411: FakeTracker(provider=_TRACKER_C411),
            _TRACKER_DRAUPNIRR: FakeTracker(
                provider=_TRACKER_DRAUPNIRR,
                transport=transport,
                results=[_candidate_result(download_url=url, info_hash=None, tracker_id=tracker_id)],
            ),
        }
    )

    rejections: list[CrossSeedRejected] = []
    bus = EventBus()
    bus.subscribe(CrossSeedRejected, rejections.append)

    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        service = _build_service(make_config(tmp_path), store, client, registry, event_bus=bus)
        result = _invoke(["cross-seed", "--hash", _SOURCE_HASH], cross_seed_service=service)
    finally:
        store.close()

    assert result.exit_code == 0, result.output
    # The console wraps at its width: a leaked value could be cut across two lines.
    output = "".join(result.output.split())
    assert [event.info_hash for event in rejections] == [expected_id]
    assert expected_id in output
    for shown in (output, rejections[0].info_hash):
        assert "SENTINEL" not in shown
        assert "://" not in shown


# ── 10.  --hash under a supervisor's lease ─────────────────────────────────


def _run_hash(config: Config, service: Any) -> Any:
    """Invoke ``cross-seed --hash`` over *config*, its engine boundary patched.

    Args:
        config: The configuration the command loads.
        service: The engine the boundary hands.

    Returns:
        The result and the patched boundary.
    """
    app = _make_app()
    context = MagicMock()
    context.acquire.cross_seed = service
    with (
        patch("personalscraper.conf.loader.load_config", return_value=config),
        patch("personalscraper.commands.cross_seed.per_step_boundary") as boundary,
        patch("personalscraper.commands.cross_seed.cli_helpers.get_settings") as settings,
    ):
        settings.return_value = MagicMock(fcm_service_account_file=None)
        boundary.return_value.__enter__ = MagicMock(return_value=context)
        boundary.return_value.__exit__ = MagicMock(return_value=False)
        return runner.invoke(app, ["cross-seed", "--hash", "ABC123"]), boundary


@pytest.fixture
def app_store(test_config: Config) -> Iterator[AppStore]:
    """The ``app.db`` of the environment the command runs in.

    Args:
        test_config: The synthetic configuration.

    Yields:
        The store.
    """
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    store = AppStore(test_config.paths.data_dir / "app.db")
    try:
        yield store
    finally:
        store.close()


def test_without_a_lease_the_hash_is_checked_here(test_config: Config, app_store: AppStore) -> None:
    """A lapsed lease is none: nothing is queued."""
    app_store.lease.claim(os.getpid(), "host", time.time() - 3600, 60.0, lambda _pid: True)
    service = MagicMock()
    service.check.return_value = CrossSeedResult()

    result, _ = _run_hash(test_config, service)

    assert result.exit_code == 0, result.output
    service.check.assert_called_once_with("ABC123")
    assert app_store.runs.queued() == ()


@pytest.mark.parametrize(
    ("settlement", "exit_code"), [(Settlement.SUCCESS, 0), (Settlement.ERROR, 1)], ids=["success", "error"]
)
def test_under_a_lease_the_hash_is_asked_of_the_queue_and_followed(
    test_config: Config,
    app_store: AppStore,
    monkeypatch: pytest.MonkeyPatch,
    settlement: Settlement,
    exit_code: int,
) -> None:
    """The worker checks it: no engine and no torrent client here; the request's end is the command's."""
    app_store.lease.claim(os.getpid(), "host", time.time(), 600.0, lambda _pid: True)
    asked: list[RunRequest] = []

    def _supervisor(seconds: float) -> None:
        """Run the queued request to its end, as a supervisor and its worker would."""
        (request,) = app_store.runs.queued()
        asked.append(RunRequest(**{f.name: getattr(request, f.name) for f in fields(request) if f.init}))
        request.admit(None, time.time())
        request.settle(settlement, time.time())
        app_store.runs.save(request)

    monkeypatch.setattr("personalscraper.commands.run_follow.time.sleep", _supervisor)
    service = MagicMock()

    result, boundary = _run_hash(test_config, service)

    assert result.exit_code == exit_code, result.output
    service.check.assert_not_called()
    boundary.assert_not_called()
    (request,) = asked
    assert (request.kind, request.trigger) == (RunKind.CROSS_SEED, RunTrigger.CLI)
    assert request.cross_seed_job == CrossSeedJob("abc123", None, False)
    assert request.uid in result.output


def test_under_a_lease_a_spent_quota_is_not_waited_for(
    test_config: Config, app_store: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request waits for tomorrow; the command says so and leaves it queued."""
    app_store.lease.claim(os.getpid(), "host", time.time(), 600.0, lambda _pid: True)

    def _supervisor(seconds: float) -> None:
        """Record why the request waits, as the admission does with the quota spent."""
        (request,) = app_store.runs.queued()
        request.wait(WaitReason.QUOTA_SPENT)
        app_store.runs.save(request)

    monkeypatch.setattr("personalscraper.commands.run_follow.time.sleep", _supervisor)

    result, _ = _run_hash(test_config, MagicMock())

    assert result.exit_code == 0, result.output
    assert "quota" in result.output.lower()
    assert [request.state for request in app_store.runs.queued()] == [RequestState.QUEUED]

"""``grab`` and ``search`` on a blind library exit 1 and say why on their run row (row 703, correction round 1).

The row of a CLI invocation is finalized with the exception's text, and ``str(typer.Exit(1))`` is the bare
``'1'``: a pass refused for an unreadable library must carry its reason code instead.
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from personalscraper.acquire.context import AcquireContext
from personalscraper.acquire.reconcile import ReconcileSummary
from personalscraper.cli import app
from personalscraper.core.app_context import AppContext
from personalscraper.core.event_bus import EventBus

runner = CliRunner()

#: A sweep that read nothing (a row left unknown, or the sweep itself failed) and the reason the row must carry.
_BLIND_SWEEPS = [
    pytest.param(ReconcileSummary(unknown=1, unknown_reason="never_scanned"), "never_scanned", id="a-row-unknown"),
    pytest.param(ReconcileSummary(unknown=1, failed=True), "reconcile_failed", id="the-sweep-failed"),
]


def _boundary(app_ctx: AppContext):  # noqa: ANN202
    """A ``per_step_boundary`` stand-in yielding *app_ctx*."""

    @contextmanager
    def _fake(config, settings, *, build_torrent_client=False, trial=False):  # noqa: ANN001, ANN202
        yield app_ctx

    return _fake


def _row_writer(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Swap the run-row writer for a mock, so what the CLI finalizes its row with can be read."""
    writer = MagicMock()
    monkeypatch.setattr(
        "personalscraper.commands._cli_run_row.build_engine_ports", lambda config: SimpleNamespace(run_history=writer)
    )
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    return writer


def _assert_row_names_the_code(writer: MagicMock, reason: str) -> None:
    """The row was finalized once, ``error``, with the code and its reason, not the exit's bare ``1``."""
    writer.finalize.assert_called_once()
    args, kwargs = writer.finalize.call_args
    assert args[1] == "error"
    assert kwargs["error"] == f"ownership_unknown ({reason})"


@pytest.mark.parametrize(("sweep", "reason"), _BLIND_SWEEPS)
def test_grab_exits_one_and_its_row_says_ownership_unknown(
    monkeypatch: pytest.MonkeyPatch, sweep: ReconcileSummary, reason: str
) -> None:
    """A blind reconcile: no grab, exit 1, and the row's error is the code."""
    writer = _row_writer(monkeypatch)
    grab_core = MagicMock()
    ctx = AppContext(
        config=MagicMock(),
        settings=MagicMock(),
        event_bus=EventBus(),
        provider_registry=MagicMock(),
        acquire=AcquireContext(tracker_registry=MagicMock(), store=None, grab=grab_core),
    )
    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _boundary(ctx))
    monkeypatch.setattr("personalscraper.commands.grab.acquisition_queue.supervised", lambda config, console: False)
    monkeypatch.setattr("personalscraper.commands.grab._reconcile_before_run", lambda *args, **kwargs: sweep)

    @contextmanager
    def _no_tunnels(config, event_bus):  # noqa: ANN001, ANN202
        yield None

    monkeypatch.setattr("personalscraper.app.tunnels.closures.VanishedTunnels.for_environment", _no_tunnels)

    result = runner.invoke(app, ["grab"])

    assert result.exit_code == 1, result.output
    grab_core.service.run.assert_not_called()
    _assert_row_names_the_code(writer, reason)


@pytest.mark.parametrize(("sweep", "reason"), _BLIND_SWEEPS)
def test_search_exits_one_and_its_row_says_ownership_unknown(
    monkeypatch: pytest.MonkeyPatch, sweep: ReconcileSummary, reason: str
) -> None:
    """A blind reconcile: no search, exit 1, and the row's error is the code."""
    writer = _row_writer(monkeypatch)
    service = MagicMock()
    ctx = AppContext(
        config=MagicMock(),
        settings=MagicMock(),
        event_bus=EventBus(),
        provider_registry=MagicMock(),
        acquire=AcquireContext(tracker_registry=MagicMock(), store=MagicMock()),
    )
    monkeypatch.setattr("personalscraper.commands.search.per_step_boundary", _boundary(ctx))
    monkeypatch.setattr("personalscraper.commands.search.acquisition_queue.supervised", lambda config, console: False)
    monkeypatch.setattr("personalscraper.commands.search._build_search_service", lambda *args, **kwargs: service)
    monkeypatch.setattr("personalscraper.commands.search._reconcile_before_search", lambda *args, **kwargs: sweep)

    result = runner.invoke(app, ["search"])

    assert result.exit_code == 1, result.output
    service.run_search.assert_not_called()
    _assert_row_names_the_code(writer, reason)

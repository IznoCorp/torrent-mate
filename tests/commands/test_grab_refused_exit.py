"""``grab`` refused by its torrent scope exits 1 and says why on its run row (row 701, audit SV-5).

The pass that the scope refuses skips every row and returns zero counts. The command printed « complete »
over those zeros, exited 0 and closed its row ``success``: it now exits 1 and the row carries the reason.
"""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from click.testing import Result
from typer.testing import CliRunner

from personalscraper.acquire.context import AcquireContext
from personalscraper.acquire.reconcile import ReconcileSummary
from personalscraper.acquire.service import RunSummary
from personalscraper.cli import app
from personalscraper.core.app_context import AppContext
from personalscraper.core.event_bus import EventBus
from tests.commands.test_blind_exits import _boundary, _row_writer

runner = CliRunner()


def _invoke_grab(monkeypatch: pytest.MonkeyPatch, summary: RunSummary) -> tuple[Result, MagicMock]:
    """Run ``grab`` over a service answering *summary* and a sweep that read the library.

    Returns:
        The command's result and the row writer.
    """
    writer = _row_writer(monkeypatch)
    grab_core = MagicMock()
    grab_core.service.run.return_value = summary
    ctx = AppContext(
        config=MagicMock(),
        settings=MagicMock(),
        event_bus=EventBus(),
        provider_registry=MagicMock(),
        acquire=AcquireContext(tracker_registry=MagicMock(), store=None, grab=grab_core),
    )
    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _boundary(ctx))
    monkeypatch.setattr("personalscraper.commands.grab.acquisition_queue.supervised", lambda config, console: False)
    monkeypatch.setattr("personalscraper.commands.grab._reconcile_before_run", lambda *a, **k: ReconcileSummary())
    monkeypatch.setattr("personalscraper.commands.grab._reswitch_before_run", lambda *a, **k: None)

    @contextmanager
    def _no_tunnels(config, event_bus):  # noqa: ANN001, ANN202
        yield None

    monkeypatch.setattr("personalscraper.app.tunnels.closures.VanishedTunnels.for_environment", _no_tunnels)
    return runner.invoke(app, ["grab"]), writer


@pytest.mark.parametrize("reason", ["category_missing", "category_save_path", "category_check_failed"])
def test_a_grab_the_scope_refused_exits_one_and_its_row_says_why(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    """Exit 1, no « complete » line, and the row's error names the refusal and its reason."""
    result, writer = _invoke_grab(monkeypatch, RunSummary(refused=reason))

    assert result.exit_code == 1, result.output
    assert "complete" not in result.output.lower()
    writer.finalize.assert_called_once()
    args, kwargs = writer.finalize.call_args
    assert args[1] == "error"
    assert kwargs["error"] == f"grab_pass_refused ({reason}): the grab pass grabs nothing"


def test_a_grab_that_ran_with_nothing_to_grab_still_exits_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """Control: zero counts with no refusal is a quiet pass, not an error."""
    result, writer = _invoke_grab(monkeypatch, RunSummary())

    assert result.exit_code == 0, result.output
    args, _ = writer.finalize.call_args
    assert args[1] == "success"

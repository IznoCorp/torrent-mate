"""Every way the trailers step fails has its code, one test per code."""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.models import StepReport
from personalscraper.reports.reasons import PROBLEM_CODES, StepReason, StepReasonCode
from personalscraper.trailers.state import TrailerStateLocked
from personalscraper.trailers.step import run_trailers
from tests.trailers.test_step import _mk_registry, config  # noqa: F401 — fixtures


def _run_raising(config: Any, tmp_path: Path, raised: Exception) -> StepReport:
    """Run the step with an orchestrator that raises.

    Args:
        config: The test's config.
        tmp_path: The staging root.
        raised: What the orchestrator raises.

    Returns:
        The step's report.
    """
    with patch("personalscraper.trailers.orchestrator.TrailersOrchestrator") as orchestrator:
        orchestrator.return_value.run.side_effect = raised
        return run_trailers(config, tmp_path, [], event_bus=EventBus(), registry=_mk_registry())


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (TrailerStateLocked(Path("state.lock"), 42), StepReason(StepReasonCode.TRAILERS_STATE_LOCKED)),
        (
            PermissionError(13, "denied"),
            StepReason(StepReasonCode.TRAILERS_STATE_WRITE_FAILED, {"errorClass": "PermissionError"}),
        ),
        (
            RuntimeError("url?key=x"),
            StepReason(StepReasonCode.CRASHED, {"errorClass": "RuntimeError"}),
        ),
    ],
)
def test_a_failed_step_gives_its_code(
    config: Any,
    tmp_path: Path,
    raised: Exception,
    expected: StepReason,
) -> None:
    """An error report is never silent about why."""
    report = _run_raising(config, tmp_path, raised)

    assert report.status == "error"
    assert report.reasons == [expected]


def test_a_locked_state_is_a_problem() -> None:
    """A capped list keeps it."""
    assert StepReasonCode.TRAILERS_STATE_LOCKED in PROBLEM_CODES

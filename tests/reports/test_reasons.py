"""Step reasons: the codes, their parameters, and how a step report carries them."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from personalscraper.core.event_bus import EventBus, event_to_envelope
from personalscraper.models import StepReport
from personalscraper.pipeline_events import StepCompleted
from personalscraper.pipeline_protocol import record
from personalscraper.pipeline_step_codes import StepCode
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.fixtures.event_decoder import event_from_envelope

#: The codes that belong to no one step: any may give the first six; the detection, the Plex check, the grab the rest.
_ANY_STEP = {
    "step.more",
    "step.crashed",
    "step.skipped",
    "step.stopped",
    "step.not_started",
    "step.settings_unread",
    "step.folder_lost",
    "step.not_a_medium",
    "step.nfo_no_id",
    "step.follow.film_ended",
    "step.follow.show_ended",
    "step.grab.replaced",
    "step.grab.stopped",
    "step.ratio.took",
}


def test_every_code_names_its_step() -> None:
    """A code is ``step.<step>.<reason>``, save those that belong to no one step."""
    steps = {step.value for step in StepCode}
    for code in StepReasonCode:
        if code.value in _ANY_STEP:
            continue
        prefix, step, reason = code.value.split(".")
        assert prefix == "step"
        assert step in steps, code.value
        assert reason, code.value


def test_every_step_has_a_code() -> None:
    """The list is drawn up for the nine steps, so the interface can word it."""
    assert {code.value.split(".")[1] for code in StepReasonCode if code.value not in _ANY_STEP} == {
        step.value for step in StepCode
    }


def test_a_parameter_is_a_string_a_number_or_a_list_of_names() -> None:
    """The three accepted shapes are kept as given."""
    reason = StepReason(StepReasonCode.CRASHED, {"errorClass": "OSError", "count": 2, "gb": 1.5, "files": ["a", "b"]})

    assert reason.params == {"errorClass": "OSError", "count": 2, "gb": 1.5, "files": ["a", "b"]}


@pytest.mark.parametrize(
    "value",
    [
        OSError("https://provider.invalid/?api_key=x"),
        [OSError("boom")],
        Path("somewhere"),
        None,
        True,
        {"nested": "dict"},
    ],
    ids=["exception", "exception_in_list", "path", "none", "bool", "dict"],
)
def test_the_constructor_refuses_anything_else(value: object) -> None:
    """An exception object (whose message may carry a key) never becomes a parameter."""
    with pytest.raises(TypeError, match="errorClass"):
        StepReason(StepReasonCode.CRASHED, {"errorClass": value})  # type: ignore[dict-item]


def test_a_report_starts_with_no_reason_and_merges_them() -> None:
    """``reasons`` is empty by default and a merge keeps both sides, in order."""
    first = StepReason(StepReasonCode.CLEANUP_REMOVED, {"path": "a"})
    second = StepReason(StepReasonCode.CLEANUP_REMOVED, {"path": "b"})

    assert StepReport(name="cleanup").reasons == []

    merged = StepReport(name="cleanup", reasons=[first]).merge(StepReport(name="cleanup", reasons=[second]))

    assert merged.reasons == [first, second]


def test_record_keeps_the_reason_beside_the_text() -> None:
    """``record`` takes ``reason=`` and appends it; without one it appends nothing."""
    report = StepReport(name="dispatch")
    reason = StepReason(StepReasonCode.DISPATCH_MOVED, {"name": "Film (2000)", "disk": "disk_1"})

    record(report, EventBus(), step="dispatch", item="Film (2000)", status="moved", detail="moved", reason=reason)
    record(report, EventBus(), step="dispatch", item="Film (2001)", status="moved")

    assert report.reasons == [reason]
    assert report.details == ["moved"]


def test_reasons_survive_the_event_envelope() -> None:
    """A step's report travels the bus: its reasons round-trip with their codes."""
    report = StepReport(name="verify", reasons=[StepReason(StepReasonCode.VERIFY_BLOCKED, {"checks": ["nfo_ids"]})])
    event = StepCompleted(step="verify", report=report, elapsed_s=0.0)

    decoded = event_from_envelope(json.loads(json.dumps(event_to_envelope(event))))

    assert decoded == event

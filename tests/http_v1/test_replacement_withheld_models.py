"""Row 954: the contract's ``ReplacementWithheld``, on a journey's « downloading » rung and on a download.

The server derives the fact once (the reswitch's record); these tests pin how a rung carries it on the wire and
that a cause the contract does not name is left unsaid, never invented.
"""

from __future__ import annotations

import pytest

from personalscraper.acquire._stall_watch import ReplacementWithheld
from personalscraper.app.tunnels.read_model import LadderRung, Stage, StageState
from personalscraper.http_v1.models.cards import JourneyStageModel, ReplacementWithheldModel


def _record(reason: str) -> ReplacementWithheld:
    """A record of the invented download ``dead0001``."""
    return ReplacementWithheld(info_hash="dead0001", reason=reason, since=100, read_at=300, progress=0.2)


def test_a_running_downloading_rung_serves_the_record_in_camel_case() -> None:
    """The cause, the start of the run and the last reading ride the rung."""
    stage = Stage(LadderRung.DOWNLOADING, StageState.NOW, replacement_withheld=_record("all_stalled"))

    body = JourneyStageModel.from_stage(stage).model_dump(by_alias=True, exclude_none=True)

    assert body["replacementWithheld"] == {"reason": "all_stalled", "since": 100.0, "readAt": 300.0}


def test_a_rung_with_no_record_serves_no_field() -> None:
    """Unknown is not « held back »: a rung no pass held back carries nothing."""
    stage = Stage(LadderRung.DOWNLOADING, StageState.NOW)

    body = JourneyStageModel.from_stage(stage).model_dump(by_alias=True, exclude_none=True)

    assert "replacementWithheld" not in body


@pytest.mark.parametrize("reason", ["client_unavailable", "an_invented_cause"])
def test_a_cause_the_contract_does_not_name_is_left_unsaid(reason: str) -> None:
    """``client_unavailable`` records nothing, and a stray code is never served as a cause."""
    assert ReplacementWithheldModel.from_record(_record(reason)) is None

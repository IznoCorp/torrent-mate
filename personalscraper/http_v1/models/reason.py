"""A step's reason on the wire: a code and its facts, worded by the interface."""

from __future__ import annotations

from typing import Annotated

from pydantic import WithJsonSchema

from personalscraper.app.history.reads import ReasonParam, StepReasonCode
from personalscraper.http_v1.contract import ContractModel

#: A reason's fact. The contract's ``number`` covers an integer, which the union keeps as one on the wire.
ReasonFact = Annotated[
    ReasonParam,
    WithJsonSchema({"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "array", "items": {"type": "string"}}]}),
]


class StepReason(ContractModel):
    """One reason of a step (the contract's ``StepReason``): a code and its facts.

    Attributes:
        code: What happened.
        params: The facts the code's words name.
    """

    code: StepReasonCode
    params: dict[str, ReasonFact]

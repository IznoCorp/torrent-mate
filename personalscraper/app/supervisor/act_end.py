"""What became of an act asked by hand: what its worker records, and every reader reads back.

A code and its facts, never a sentence: the interface words them (product-intent § 14.3).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from personalscraper.app.supervisor.model import RunRequest, Settlement

#: Why a deletion ended interrupted with videos of its medium still there: its process stopped half way. Its facts are
#: ``videosLeft`` and ``videosBefore``.
CUT_SHORT: Final = "library.deletion_cut_short"


class ActResult(StrEnum):
    """Where an act stands, as its worker says it."""

    #: The worker is about to touch what the act acts on: from here it is never run a second time.
    STARTED = "started"
    #: Done, whole.
    DONE = "done"
    #: What it asked to delete was kept, for a reason.
    KEPT = "kept"
    #: Judged again at its turn and refused: nothing was touched.
    REFUSED = "refused"
    #: Begun, then failed on the way: part of it may be done, and it is never run a second time.
    INTERRUPTED = "interrupted"


@dataclass(frozen=True)
class ActEnd:
    """What became of one act.

    Attributes:
        result: Where it stands.
        code: Why it was kept (a ``KeptReason``), refused or interrupted (a refusal code); ``None`` when it is done.
        params: The facts its words name.
        ended_at: When it ended, epoch seconds; ``None`` when its worker did not say. Its request settles later, once
            Plex was told.
    """

    result: ActResult
    code: str | None = None
    params: Mapping[str, Any] = field(default_factory=dict)
    ended_at: float | None = None

    @classmethod
    def of(cls, request: RunRequest) -> ActEnd | None:
        """Read what a request's worker recorded.

        Args:
            request: The request.

        Returns:
            It; ``None`` when nothing was recorded.
        """
        if request.outcome_json is None:
            return None
        data = json.loads(request.outcome_json)
        return cls(
            result=ActResult(data["result"]), code=data["code"], params=data["params"], ended_at=data.get("endedAt")
        )

    @property
    def said(self) -> bool:
        """Whether the act is over: its worker said what became of it, begun being no end.

        Returns:
            Whether it did.
        """
        return self.result is not ActResult.STARTED

    @property
    def settlement(self) -> Settlement:
        """How it settles its request.

        Returns:
            ``success`` for an act done, ``error`` for any other end.
        """
        return Settlement.SUCCESS if self.result is ActResult.DONE else Settlement.ERROR

    def to_json(self) -> str:
        """Write it for the store.

        Returns:
            Its JSON.
        """
        data: dict[str, Any] = {"result": self.result.value, "code": self.code, "params": dict(self.params)}
        if self.ended_at is not None:
            data["endedAt"] = self.ended_at
        return json.dumps(data, sort_keys=True)

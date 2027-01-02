"""RWK's page: the last pass read, « look now » and « take » asked of the supervisor.

Nothing here searches or downloads: both gestures queue a request the supervisor's acquisition lane runs
(:mod:`personalscraper.app.supervisor.ratio_execution`).
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING

from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppConflict, AppNotFound, RefusalCode
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind, RunKind
from personalscraper.app.trackers.ratio_pass import RatioPass, last_pass

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.conf.models.config import Config

__all__ = ["RatioControlService", "RatioPassState"]


@dataclass(frozen=True)
class RatioPassState:
    """The contract's ``RatioPassState``.

    Attributes:
        pending_run_uid: The pass or take queued or running, ``None`` when none is.
        pending_candidate_id: The candidate that take is for; ``None`` for a pass.
        last: The latest pass, ``None`` when none ran.
    """

    pending_run_uid: str | None
    pending_candidate_id: str | None
    last: RatioPass | None


class RatioControlService:
    """``readRatioPass``, ``runRatioPass`` and ``takeRatioCandidate``."""

    def __init__(
        self,
        open_store: Callable[[], AcquireStore],
        runs: RunService,
        *,
        switches: Callable[[], Config],
    ) -> None:
        """Bind the gestures.

        Args:
            open_store: Opens ``acquire.db``.
            runs: The supervisor's queue.
            switches: The settings as the files say them now.
        """
        self._open_store = open_store
        self._runs = runs
        self._switches = switches

    def _last(self) -> RatioPass | None:
        """Read the latest pass.

        Returns:
            It, ``None`` when none ran.
        """
        with closing(self._open_store()) as store:
            return last_pass(store)

    def _refuse_off(self) -> None:
        """Refuse a gesture while RWK is off.

        Raises:
            AppConflict: ``ratio.off``.
        """
        if self._switches().rwk.mode == "off":
            raise AppConflict("RWK is off.", code=RefusalCode.RATIO_OFF)

    @requires("readRatioPass")
    def read(self, actor: Actor) -> RatioPassState:
        """Read the latest pass and what is pending.

        Args:
            actor: Who asks; needs ``trackers.view``.

        Returns:
            Both.
        """
        view = self._runs.queue_view()
        waiting = [view.acquisition_running, *view.acquisition_queued]
        pending = next(
            (
                request
                for request in waiting
                if request is not None and request.kind is RunKind.ACQUISITION and request.job.kind is JobKind.RATIO
            ),
            None,
        )
        last = self._last()
        if last is not None and last.ended_at is None and (pending is None or str(pending.uid) != last.run_uid):
            # ITS PROCESS DIED BEFORE ITS END: nobody is at it, and the next pass may be a day away.
            asked = self._runs.request(RunUid(last.run_uid))
            settled = None if asked is None else asked.settled_at
            last.ended_at = last.started_at if settled is None else int(settled)
            last.stopped_reason = "interrupted"
        return RatioPassState(
            pending_run_uid=None if pending is None else str(pending.uid),
            pending_candidate_id=None if pending is None else pending.job.candidate,
            last=last,
        )

    @requires("runRatioPass")
    def run(self, actor: Actor) -> str:
        """Ask a pass now.

        Args:
            actor: Who asks; needs ``trackers.control``.

        Returns:
            The request's uid.

        Raises:
            AppConflict: ``ratio.off``, or ``ratio.no_tracker`` with no tracker switched on.
        """
        self._refuse_off()
        if not self._switches().rwk.active_trackers():
            raise AppConflict("No tracker is switched on for RWK.", code=RefusalCode.RATIO_NO_TRACKER)
        return str(self._runs.ask_acquisition(actor, AcquisitionJob(JobKind.RATIO)).uid)

    @requires("takeRatioCandidate")
    def take(self, actor: Actor, candidate_id: str) -> str:
        """Ask the take of one candidate of the latest pass.

        Args:
            actor: Who asks; needs ``trackers.control``.
            candidate_id: The candidate.

        Returns:
            The request's uid.

        Raises:
            AppConflict: ``ratio.off``.
            AppNotFound: ``ratio.candidate_not_found``.
        """
        self._refuse_off()
        said = self._last()
        if said is None or all(candidate.id != candidate_id for candidate in said.candidates):
            raise AppNotFound("The last pass lists no such candidate.", code=RefusalCode.RATIO_CANDIDATE_NOT_FOUND)
        job = AcquisitionJob(JobKind.RATIO, candidate=candidate_id)
        return str(self._runs.ask_acquisition(actor, job).uid)

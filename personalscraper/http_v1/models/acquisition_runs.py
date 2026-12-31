"""The ``acquisition`` tag's run bodies: the passes asked, the season taken and the schedule.

Every pass asked is queued in the supervisor: an answer names the request (``runUid``), never a result.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Literal

from pydantic import Field, WithJsonSchema

from personalscraper.app.acquisition.seasons import SeasonAsked
from personalscraper.app.acquisition.triggers import AcquisitionSchedule
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.http_v1.contract import ContractModel

#: A run's ``runState``, with the ``null`` the contract lists among its enum members.
_RunState = Annotated[
    Literal["queued", "running", "settled"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["queued", "running", "settled", None]}),
]


class DetectionLaunched(ContractModel):
    """The contract's ``runDetection`` answer.

    Attributes:
        run_uid: The request answering the ask, whose figures are read from the run.
    """

    run_uid: str


class GrabLaunched(ContractModel):
    """The contract's ``grabForFollow`` answer.

    Attributes:
        run_uid: The request answering the ask. The contract lets ``null`` through (the maquette's mock
            holds no runner); the service always names one.
    """

    run_uid: str | None


class SearchQueued(ContractModel):
    """The contract's ``searchForFollow`` answer (O-6 B): the search is « en file ».

    What it found is read afterwards, from the follow and its releases.

    Attributes:
        queued: The search waits in the supervisor's queue.
        run_uid: The request answering the ask.
    """

    queued: bool
    run_uid: str


class GrabReleaseBody(ContractModel):
    """The contract's ``grabForFollow`` body, optional.

    Attributes:
        release_id: The chosen release, by its ``Release.id``; absent, the grab takes what the last
            search marked takeable.
    """

    release_id: str | None = None


class SeasonGrabbed(ContractModel):
    """The contract's ``grabSeasonForFollow`` answer, on its 201 and its 200.

    Attributes:
        season: The season asked.
        absorbed_count: Its aired episodes the library does not hold.
        queued: The ask is WAITING on the pipeline. Never here: a prime runs in the supervisor's
            acquisition lane, which takes no pipeline lock.
        run_uid: That request's uid; ``None`` when none was asked (a season already being recovered
            that the ask did not turn on, one the library holds whole, or an ask the supervisor refused).
        reused: Whether the season was already on its way, its Plex check included, or its search queued or running
            (a 200); false on a 201, a season asked before whose search ended with nothing included.
    """

    season: int
    absorbed_count: int
    queued: bool
    run_uid: str | None
    reused: bool

    @classmethod
    def from_asked(cls, asked: SeasonAsked) -> SeasonGrabbed:
        """Map the service's answer.

        Args:
            asked: What the season ask answered.

        Returns:
            The body.
        """
        return cls(
            season=asked.season,
            absorbed_count=asked.absorbed_count,
            queued=False,
            run_uid=asked.run_uid,
            reused=asked.reused,
        )


class SearchCounts(ContractModel):
    """The contract's ``SearchCounts``: what a run's search counted and its grab took.

    Attributes:
        available: Items found with a release to take.
        waiting: Items left waiting.
        waiting_tried: Those that found only releases already tried.
        waiting_removed: Those that found only releases somebody removed.
        unverified: Items whose search did not conclude.
        unverified_no_seeders: Of those, releases nobody shares.
        unverified_key_refused: Of those, a tracker refused the key.
        unverified_not_asked: Of those, no tracker was asked.
        unverified_silent: Of those, no tracker answered.
        unverified_partly: Of those, a tracker did not answer.
        unverified_failed: Of those, the search failed.
        grabbed: Releases the grab took.
    """

    available: int
    waiting: int
    waiting_tried: int
    waiting_removed: int
    unverified: int
    unverified_no_seeders: int
    unverified_key_refused: int
    unverified_not_asked: int
    unverified_silent: int
    unverified_partly: int
    unverified_failed: int
    grabbed: int


class AcquisitionStatusModel(ContractModel):
    """The contract's ``readAcquisitionStatus`` answer.

    Attributes:
        cadence: The cron the search pass runs on.
        next_search: When the next search runs, ISO 8601 with its offset; ``None`` on an instance that
            schedules none.
        run_state: Where the acquisition run asked about stands; ``None`` when none is.
        run_error: Why that run, once settled, did not do what it was asked; ``None`` when it did.
        search_counts: What that run's search counted, once settled; ``None`` when it searched nothing.
    """

    cadence: str = Field(description="the cron expression the scheduler runs on")
    next_search: str | None = Field(description="when the next search runs")
    run_state: _RunState = Field(
        description="where the acquisition run named by `runUid` stands; null with no `runUid`, or when it names none"
        " the account may hear of"
    )
    run_error: RunErrorCode | None = Field(
        description="why the settled run named by `runUid` did not do what it was asked; null otherwise"
    )
    search_counts: SearchCounts | None = Field(
        description="what the search of the settled run named by `runUid` counted; null when it searched nothing, or"
        " is not over"
    )

    @classmethod
    def from_schedule(cls, schedule: AcquisitionSchedule) -> AcquisitionStatusModel:
        """Map the service's schedule.

        Args:
            schedule: The schedule.

        Returns:
            The body.
        """
        return cls(
            cadence=schedule.cadence,
            next_search=schedule.next_search,
            run_state=None if schedule.run_state is None else schedule.run_state.value,
            run_error=schedule.run_error,
            search_counts=None if schedule.search_counts is None else SearchCounts(**asdict(schedule.search_counts)),
        )

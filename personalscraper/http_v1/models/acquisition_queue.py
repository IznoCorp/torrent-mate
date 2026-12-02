"""The queue's and the journeys' bodies: the four buckets, a relaunch's answer, the Plex match's ask and answer.

Written from the contract's ``readAcquisitionQueue``, ``requeueJourney``, ``rescrapeJourney``,
``resolvePlexMatch`` and ``dismissClosure``.
"""

from __future__ import annotations

from typing import Literal

from personalscraper.app.supervisor.service import RunAsked
from personalscraper.app.tunnels.read_model import Queue
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.cards import PlexMatchModel, QueueCardModel, spelt


class AcquisitionQueueModel(ContractModel):
    """``readAcquisitionQueue``'s answer: K3's three buckets and every arrival.

    Attributes:
        takeable: What a last search found and nothing grabbed yet.
        blocked: Searched, with no release to take.
        in_flight: Searching, downloading, or carried by a season.
        arrivals: Every tunnel's card, on its ladder.
    """

    takeable: list[QueueCardModel]
    blocked: list[QueueCardModel]
    in_flight: list[QueueCardModel]
    arrivals: list[QueueCardModel]

    @classmethod
    def from_queue(cls, queue: Queue) -> AcquisitionQueueModel:
        """Map the buckets.

        Args:
            queue: The read model's queue.

        Returns:
            The body.
        """
        return cls(
            takeable=spelt(queue.takeable),
            blocked=spelt(queue.blocked),
            in_flight=spelt(queue.in_flight),
            arrivals=spelt(queue.arrivals),
        )


class JourneyAsked(ContractModel):
    """The 202 of ``requeueJourney`` and ``rescrapeJourney``: the ask is accepted, running or in file.

    Attributes:
        queued: The request answering waits in the supervisor's queue rather than running now.
        run_uid: That request's uid, never ``None``.
    """

    queued: bool
    run_uid: str | None

    @classmethod
    def from_asked(cls, asked: RunAsked) -> JourneyAsked:
        """Map the supervisor's answer.

        Args:
            asked: The answer: a new request, or the one joined.

        Returns:
            The body.
        """
        return cls(queued=asked.state == "queued", run_uid=asked.uid)


class PlexMatchAsk(ContractModel):
    """``resolvePlexMatch``'s body.

    Attributes:
        outcome: ``confirm`` (the match is the medium) or ``correct``.
        identity: The identity held, which a correction carries.
    """

    outcome: Literal["confirm", "correct"]
    identity: PlexMatchModel | None = None


class PlexMatchAnswered(ContractModel):
    """``resolvePlexMatch``'s answer.

    Attributes:
        ok: True.
        outcome: The outcome answered.
    """

    ok: bool
    outcome: Literal["confirm", "correct"]

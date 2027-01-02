"""The queue's and the journeys' bodies: the buckets and outages, a relaunch's answer, the Plex match's ask and answer.

Written from the contract's ``readAcquisitionQueue``, ``requeueJourney``, ``rescrapeJourney``,
``resolvePlexMatch`` and ``dismissClosure``.
"""

from __future__ import annotations

from typing import Literal

from personalscraper.app.acquisition.long_waits import LongWait
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.supervisor.service import RunAsked
from personalscraper.app.tunnels.read_model import LostSeed, Queue, TrackerOutage
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.cards import PlexMatchModel, QueueCardModel, spelt


class TrackerOutageModel(ContractModel):
    """The contract's ``TrackerOutage``: one tracker that does not answer, ONE card (ruling A, 2026-12-10).

    Attributes:
        tracker: The tracker's name.
        since: When it stopped answering, epoch seconds; ``None`` when unknown.
        waiting: The acquisitions it holds that the reader may see, searches and tunnels.
    """

    tracker: str
    since: float | None
    waiting: int

    @classmethod
    def from_outage(cls, outage: TrackerOutage) -> TrackerOutageModel:
        """Map one outage.

        Args:
            outage: The read model's outage.

        Returns:
            The body.
        """
        return cls(tracker=outage.tracker, since=outage.since, waiting=outage.waiting)


class LostSeedModel(ContractModel):
    """The contract's ``LostSeed``: a torrent still in the client whose files left the disk while it was owed.

    Attributes:
        info_hash: The torrent.
        tracker: The tracker the seeding is owed to.
        title: What the engine names it.
        since: When its obligation was marked broken, epoch seconds.
        files_back: Whether the files are on the disk again while the client seeds nothing yet.
    """

    info_hash: str
    tracker: str
    title: str
    since: float
    files_back: bool

    @classmethod
    def from_lost(cls, lost: LostSeed) -> LostSeedModel:
        """Map one lost seed.

        Args:
            lost: The read model's.

        Returns:
            The body.
        """
        return cls(
            info_hash=lost.info_hash,
            tracker=lost.tracker,
            title=lost.title,
            since=lost.since,
            files_back=lost.files_back,
        )


class LongWaitModel(ContractModel):
    """The contract's ``LongWait``: a show the reader follows that nothing has come of for two years.

    Attributes:
        key: The show's key, by which it is kept or left.
        title: Its title.
        year: Its year, ``None`` when unknown.
        poster: Its poster, ``None`` when none is known.
        last_aired: The day of its last aired episode, ISO-8601.
    """

    key: str
    title: str
    year: int | None
    poster: str | None
    last_aired: str

    @classmethod
    def from_wait(cls, wait: LongWait) -> LongWaitModel:
        """Map one show.

        Args:
            wait: The read model's.

        Returns:
            The body.
        """
        return cls(
            key=AcquisitionKey.of(wait.media_ref, "show").wire,
            title=wait.title,
            year=wait.year,
            poster=wait.poster,
            last_aired=wait.last_aired.isoformat(),
        )


class AcquisitionQueueModel(ContractModel):
    """``readAcquisitionQueue``'s answer: K3's three buckets and every arrival.

    Attributes:
        takeable: What a last search found and nothing grabbed yet.
        blocked: Searched, with no release to take.
        in_flight: Searching, downloading, or carried by a season.
        arrivals: Every tunnel's card, on its ladder.
        outages: One card per tracker that does not answer.
        lost_seeds: One card per torrent whose files left the disk while it was owed.
        long_waits: One card per show the reader follows that nothing has come of for two years.
        closed: The closed journeys somebody already marked seen, the latest first.
    """

    takeable: list[QueueCardModel]
    blocked: list[QueueCardModel]
    in_flight: list[QueueCardModel]
    arrivals: list[QueueCardModel]
    outages: list[TrackerOutageModel]
    lost_seeds: list[LostSeedModel]
    long_waits: list[LongWaitModel]
    closed: list[QueueCardModel]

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
            outages=[TrackerOutageModel.from_outage(outage) for outage in queue.outages],
            lost_seeds=[LostSeedModel.from_lost(lost) for lost in queue.lost_seeds],
            long_waits=[LongWaitModel.from_wait(wait) for wait in queue.long_waits],
            closed=spelt(queue.closed),
        )


class JourneyAsked(ContractModel):
    """The 202 of ``requeueJourney`` and ``rescrapeJourney``: the ask is accepted, running or in file.

    Attributes:
        queued: Something keeps the request answering from starting now: every ask goes through the queue, which
            alone is no wait.
        run_uid: That request's uid, never ``None``.
    """

    queued: bool
    run_uid: str | None

    @classmethod
    def from_asked(cls, asked: RunAsked, *, waits: bool) -> JourneyAsked:
        """Map the supervisor's answer.

        Args:
            asked: The answer: a new request, or the one joined.
            waits: Whether something keeps it from starting (``RunService.tunnel_held_back``).

        Returns:
            The body.
        """
        return cls(queued=waits, run_uid=asked.uid)


class JourneyYear(ContractModel):
    """``setJourneyYear``'s body.

    Attributes:
        year: The film's year, from 1888 to next year.
    """

    year: int


class JourneyAudio(ContractModel):
    """``answerJourneyAudio``'s body.

    Attributes:
        answer: ``keep`` the files as they are, or ``replace``: set them aside and search for another release,
            or ``leave``: set the broken episodes of a pack aside and file its others.
    """

    answer: Literal["keep", "replace", "leave"]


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

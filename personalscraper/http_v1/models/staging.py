"""The staging's bodies: its buckets, the staged verbs' asks and answers, its destinations and a folder's copies.

Written from the contract's ``staging`` operations. Two names stay as the contract spells them:
``quarantine_path`` (``discardStagedMedia``'s answer) is snake_case on the wire.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import Field, ValidationError, WithJsonSchema

from personalscraper.app.tunnels.read_model import Card, StagingBuckets
from personalscraper.app.tunnels.staging import Copies, Destination, Discarded, Enqueued
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.cards import QueueCardModel
from personalscraper.logger import get_logger

log = get_logger("http_v1.models.staging")

#: ``enqueueForResolution``'s asked kind, with the ``null`` the contract lists among its members.
_AskedKind = Annotated[
    Literal["movie", "tvshow"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["movie", "tvshow", None]}),
]


class StagingBucketsModel(ContractModel):
    """``readStaging``'s answer: the staging's three buckets.

    Attributes:
        stuck: Stopped before its filing.
        moving: On its way through the steps.
        settled: Filed, at its Plex check.
    """

    stuck: list[QueueCardModel]
    moving: list[QueueCardModel]
    settled: list[QueueCardModel]

    @classmethod
    def from_buckets(cls, buckets: StagingBuckets) -> StagingBucketsModel:
        """Map the buckets.

        Args:
            buckets: The read model's buckets.

        Returns:
            The body.
        """
        return cls(
            stuck=_spelt(buckets.stuck),
            moving=_spelt(buckets.moving),
            settled=_spelt(buckets.settled),
        )


def _spelt(cards: Sequence[Card]) -> list[QueueCardModel]:
    """Map a bucket's cards; one the contract cannot spell is logged and left out, the rest served.

    One card's mapping failing must not make the whole staging a 500: the operator still sees every
    other medium, and the log names the one left out.

    Args:
        cards: The read model's cards.

    Returns:
        Their bodies, in order.
    """
    spelt: list[QueueCardModel] = []
    for card in cards:
        try:
            spelt.append(QueueCardModel.from_card(card))
        except ValidationError as exc:
            log.error(
                "http_v1.staging.card_unspellable",
                journey_id=card.journey_id,
                media_id=card.media_id,
                errors=exc.error_count(),
            )
    return spelt


class ContinueAsk(ContractModel):
    """``continueStagedMedia``'s ask.

    Attributes:
        outcome: ``resolved`` (agreed with a candidate) or ``left`` (agreed with the machine).
        choice: The title picked, when one was.
    """

    outcome: Literal["resolved", "left"] | None = None
    choice: str | None = None


class Acknowledged(ContractModel):
    """An answer saying the verb was done (``continueStagedMedia``, ``restoreReclassifiedMedia``).

    Attributes:
        ok: True.
    """

    ok: bool


class DiscardedModel(ContractModel):
    """``discardStagedMedia``'s answer: the folder in the quarantine.

    Attributes:
        ok: True.
        journaled: Whether the move was read back from the deletion journal.
        quarantine_path: Where the folder was put (snake_case on the wire, as the contract spells it).
    """

    ok: bool
    journaled: bool
    quarantine_path: str = Field(alias="quarantine_path")

    @classmethod
    def from_discarded(cls, discarded: Discarded) -> DiscardedModel:
        """Map the discard.

        Args:
            discarded: The verb's answer.

        Returns:
            The body.
        """
        return cls(ok=True, journaled=discarded.journaled, quarantine_path=str(discarded.quarantine_path))


class DeletedModel(ContractModel):
    """``deleteStagedMedia``'s answer: the folder gone from the disk.

    Attributes:
        ok: True.
        journaled: Whether the deletion was read back from the deletion journal.
    """

    ok: bool
    journaled: bool


class ReclassifyAsk(ContractModel):
    """``reclassifyStagedMedia``'s ask.

    Attributes:
        destination: The label of a destination ``readStagingDestinations`` lists.
    """

    destination: str


class ReclassifiedModel(ContractModel):
    """``reclassifyStagedMedia``'s answer.

    Attributes:
        ok: True.
        destination: Where it was filed.
        media_id: The medium's ``mediaId`` where it was filed: the address ``restoreReclassifiedMedia``
            takes, which the client cannot compose (the id hashes the folder's path).
    """

    ok: bool
    destination: str
    media_id: str


class EnqueueAsk(ContractModel):
    """``enqueueForResolution``'s ask.

    Attributes:
        media_kind: The kind an unsorted item is enqueued under; ignored for a film or a show.
    """

    media_kind: _AskedKind = None


class EnqueuedModel(ContractModel):
    """``enqueueForResolution``'s answer: the decision filed, or the one already pending.

    Attributes:
        ok: True.
        media_kind: The kind it is filed under.
        title: The folder-derived title sent to arbitration.
        decision_id: The pending decision, so the candidates screen opens on it.
        candidates_count: How many candidates it carries.
        candidates_seeded: False when no provider answered.
    """

    ok: bool
    media_kind: Literal["movie", "tvshow", "ebook", "audio", "app", "other", "unsorted"]
    title: str
    decision_id: str | None = None
    candidates_count: int
    candidates_seeded: bool

    @classmethod
    def from_enqueued(cls, enqueued: Enqueued) -> EnqueuedModel:
        """Map the enqueue.

        Args:
            enqueued: The verb's answer; its kind is ``movie`` or ``tvshow``.

        Returns:
            The body.
        """
        return cls(
            ok=True,
            media_kind=enqueued.media_kind,  # type: ignore[arg-type]  # movie | tvshow, by the verb
            title=enqueued.title,
            decision_id=enqueued.decision_id,
            candidates_count=enqueued.candidates_count,
            candidates_seeded=enqueued.candidates_seeded,
        )


class StagingDestinationModel(ContractModel):
    """The contract's ``StagingDestination``: a directory a non-medium folder is filed into.

    Attributes:
        id: The directory's numeric prefix.
        name: Its label.
        file_type: The kind of file the sort files there.
    """

    id: int
    name: str
    file_type: str

    @classmethod
    def from_destination(cls, destination: Destination) -> StagingDestinationModel:
        """Map one destination.

        Args:
            destination: The verb's destination.

        Returns:
            The body.
        """
        return cls(id=destination.id, name=destination.name, file_type=destination.file_type)


class CopiesModel(ContractModel):
    """``readStagedMediaCopies``'s answer: whether the staging holds the only copy.

    Attributes:
        case: ``keeps_files``, ``only_copy`` or ``unknown``.
    """

    case: Literal["keeps_files", "only_copy", "unknown"]

    @classmethod
    def from_copies(cls, copies: Copies) -> CopiesModel:
        """Map the case.

        Args:
            copies: The verb's case.

        Returns:
            The body.
        """
        return cls(case=copies.value)

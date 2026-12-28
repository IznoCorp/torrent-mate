"""The staging's bodies: its buckets, the staged verbs' asks and answers, its destinations and a folder's copies.

Written from the contract's ``staging`` operations. Two names stay as the contract spells them:
``quarantine_path`` (``discardStagedMedia``'s answer) is snake_case on the wire.
"""

from __future__ import annotations

import unicodedata
from typing import Annotated, Literal

from pydantic import Field, WithJsonSchema

from personalscraper.app.tunnels.folder_parts import Confirmed, StagedVideo
from personalscraper.app.tunnels.model import TunnelId
from personalscraper.app.tunnels.read_model import StagingBuckets
from personalscraper.app.tunnels.staging import Contents, Destination, Discarded, Enqueued
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.cards import QueueCardModel, spelt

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
            stuck=spelt(buckets.stuck),
            moving=spelt(buckets.moving),
            settled=spelt(buckets.settled),
        )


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


class StagedVideoModel(ContractModel):
    """The contract's ``StagedVideo``: one video of a staged folder.

    Attributes:
        name: Its path below the folder.
        size_bytes: Its size.
    """

    name: str
    size_bytes: int = Field(ge=0)

    @classmethod
    def from_video(cls, video: StagedVideo) -> StagedVideoModel:
        """Map one video.

        Args:
            video: The video.

        Returns:
            The body.
        """
        return cls(name=video.name, size_bytes=video.size_bytes)


class RemovalAsk(ContractModel):
    """``discardStagedMedia``'s and ``deleteStagedMedia``'s ask: what was shown as going.

    Attributes:
        videos: Every video the confirmation listed; null for a folder shown as one that cannot be read.
        journey_id: The journey whose own videos go, the folder and the others staying; null for the whole folder.
    """

    videos: list[StagedVideoModel] | None
    journey_id: str | None

    def confirmed(self) -> Confirmed:
        """Map the ask.

        Returns:
            What the removal was confirmed on.
        """
        return Confirmed(
            videos=None
            if self.videos is None
            else tuple(StagedVideo(unicodedata.normalize("NFC", one.name), one.size_bytes) for one in self.videos),
            journey_id=None if self.journey_id is None else TunnelId(self.journey_id),
        )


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


#: Whether the staging holds the only copy of some files.
_Case = Literal["keeps_files", "only_copy", "unknown"]


class StagedPartModel(ContractModel):
    """The contract's ``StagedPart``: what of a shared folder is one journey's own.

    Attributes:
        journey_id: The journey.
        label: Its show and its episodes.
        case: Whether these files are the only copy.
        videos: Its videos.
    """

    journey_id: str
    label: str
    case: _Case
    videos: list[StagedVideoModel]


class CopiesModel(ContractModel):
    """``readStagedMediaCopies``'s answer: what the folder holds, and whether the staging holds the only copy.

    Attributes:
        case: ``keeps_files``, ``only_copy`` or ``unknown``.
        label: Its show or film, and every episode or video it holds.
        videos: Every video of it; null when it cannot be read whole.
        parts: Each journey's own part, the card's first; empty when no journey's files can go alone.
        holds_others: The folder also holds files other accounts asked for, which the reader does not see: the rest
            speaks of their own alone, and the whole folder is not theirs to remove.
    """

    case: _Case
    label: str
    videos: list[StagedVideoModel] | None
    parts: list[StagedPartModel]
    holds_others: bool

    @classmethod
    def from_contents(cls, contents: Contents) -> CopiesModel:
        """Map what a folder holds.

        Args:
            contents: The read's answer.

        Returns:
            The body.
        """
        return cls(
            case=contents.copies.value,
            label=contents.label,
            videos=None if contents.videos is None else [StagedVideoModel.from_video(one) for one in contents.videos],
            parts=[
                StagedPartModel(
                    journey_id=one.journey_id,
                    label=one.label,
                    case=one.copies.value,
                    videos=[StagedVideoModel.from_video(video) for video in one.videos],
                )
                for one in contents.parts
            ],
            holds_others=contents.holds_others,
        )

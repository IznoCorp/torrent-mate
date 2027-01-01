"""The staging's bodies: its buckets, the staged verbs' asks and answers, its destinations and a folder's copies.

Written from the contract's ``staging`` operations. Two names stay as the contract spells them:
``quarantine_path`` (``discardStagedMedia``'s answer) is snake_case on the wire.
"""

from __future__ import annotations

import unicodedata
from typing import Annotated, Literal

from pydantic import Field, WithJsonSchema

from personalscraper.app.acts.service import NotTried, QuarantinedAnswer, QueuedAct
from personalscraper.app.tunnels.quarantine import GivenBack, LeftKept, Quarantined, QuarantineKept
from personalscraper.app.tunnels.read_model import StagingBuckets
from personalscraper.app.tunnels.staged_contents import Confirmed, StagedVideo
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
        journey_id: The journey whose card asked it: while others use the folder, its own files go alone. Left out, the
            folder goes whole, and is refused while several journeys use it.
        journeys: Every journey of the folder, as ``readStagedMediaCopies`` named them, when the confirmation showed
            the whole folder: it goes whole and all of them end; refused when they are not exactly those that use it.
    """

    videos: list[StagedVideoModel] | None
    journey_id: str | None = None
    journeys: list[str] | None = None

    def confirmed(self) -> Confirmed:
        """Map the ask.

        Returns:
            What the removal was confirmed on.
        """
        return Confirmed(
            videos=None
            if self.videos is None
            else tuple(StagedVideo(unicodedata.normalize("NFC", one.name), one.size_bytes) for one in self.videos),
            journeys=None if self.journeys is None else tuple(self.journeys),
        )


class DiscardedModel(ContractModel):
    """``discardStagedMedia``'s answer: the folder in the quarantine.

    Attributes:
        ok: True.
        journaled: Whether the move was read back from the deletion journal.
        quarantine_path: Where it was put (snake_case on the wire, as the contract spells it); null when no file was
            surely the journey's: none moved.
    """

    ok: bool
    journaled: bool
    quarantine_path: str | None = Field(alias="quarantine_path")

    @classmethod
    def from_discarded(cls, discarded: Discarded) -> DiscardedModel:
        """Map the discard.

        Args:
            discarded: The verb's answer.

        Returns:
            The body.
        """
        put = discarded.quarantine_path
        return cls(ok=True, journaled=discarded.journaled, quarantine_path=None if put is None else str(put))


class DeletedModel(ContractModel):
    """``deleteStagedMedia``'s answer: the folder gone from the disk.

    Attributes:
        ok: True.
        journaled: Whether the deletion was read back from the deletion journal.
    """

    ok: bool
    journaled: bool


#: Why an entry stays, with the ``null`` the contract lists among its members.
_KeptOrNone = Annotated[
    QuarantineKept | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*(reason.value for reason in QuarantineKept), None]}),
]


class QuarantinedModel(ContractModel):
    """One entry of the staging's quarantine.

    Attributes:
        id: What names it.
        title: The staged folder it was; its name in the quarantine when nothing says.
        origin: Where it was: relative to the staging, or for a library folder's files the name the folder had when
            they left it, with its category and disk; ``None`` when nothing says.
        set_aside_at: When it was put aside; ``None`` when nothing says.
        size_bytes: What its files weigh.
        files: How many they are.
        state: What it holds now: handed back with its deletion, which refuses anything else.
        kept: Why it would not be deleted; ``None`` when it would.
        deletion_queued: Whether its deletion is asked already, and waits its turn or runs.
        former: Whether it is what a correction moved out of a library folder: ``returnQuarantined`` gives it back.
        vertical_trailer: Whether what was moved out is a vertical trailer taken out by hand, no identity corrected.
    """

    id: str
    title: str
    origin: str | None
    set_aside_at: float | None = Field(description="epoch seconds")
    size_bytes: int
    files: int
    state: str
    kept: _KeptOrNone
    deletion_queued: bool
    return_queued: bool
    former: bool
    vertical_trailer: bool

    @classmethod
    def from_entry(cls, entry: Quarantined, *, deletion_queued: bool, return_queued: bool) -> QuarantinedModel:
        """Map one entry.

        Args:
            entry: The service's entry.
            deletion_queued: Whether its deletion waits its turn.
            return_queued: Whether its return to its folder does.

        Returns:
            The body.
        """
        return cls(
            id=entry.id,
            title=entry.title,
            origin=entry.origin,
            set_aside_at=entry.set_aside_at,
            size_bytes=entry.size_bytes,
            files=entry.files,
            state=entry.state,
            kept=entry.kept,
            deletion_queued=deletion_queued,
            return_queued=return_queued,
            former=entry.former,
            vertical_trailer=entry.vertical_trailer,
        )


class QuarantineModel(ContractModel):
    """``readQuarantine``'s answer.

    Attributes:
        entries: What the quarantine holds, the heaviest first.
        disks_away: The library disks that could not be read: what they keep is not in the list.
    """

    entries: list[QuarantinedModel]
    disks_away: list[str]


class QuarantinedChoice(ContractModel):
    """One entry chosen.

    Attributes:
        id: Its name.
        state: Its ``state`` as it was shown.
    """

    id: str
    state: str


class ReturnedFileModel(ContractModel):
    """A file ``returnQuarantined`` left where it is kept.

    Attributes:
        name: The name it had in its folder.
        reason: Why it stays.
    """

    name: str
    reason: LeftKept


class ReturnQuarantinedResult(ContractModel):
    """``returnQuarantined``'s answer.

    Attributes:
        back: The files in their folder again, by the name they have there now.
        kept: Those still kept.
        act: The act that waits its turn, nothing having moved yet; ``None`` when it was done.
    """

    back: list[str]
    kept: list[ReturnedFileModel]
    act: str | None

    @classmethod
    def from_given(cls, given: GivenBack | QueuedAct) -> ReturnQuarantinedResult:
        """Map what the service gave back.

        Args:
            given: Its answer, or the act that waits.

        Returns:
            The body.
        """
        if isinstance(given, QueuedAct):
            return cls(back=[], kept=[], act=given.uid)
        kept = [ReturnedFileModel(name=name, reason=why) for name, why in given.kept]
        return cls(back=list(given.back), kept=kept, act=None)


class DeleteQuarantinedAsk(ContractModel):
    """``deleteQuarantined``'s ask.

    Attributes:
        entries: The entries chosen.
    """

    entries: list[QuarantinedChoice] = Field(min_length=1)


class QuarantinedDeletion(ContractModel):
    """What became of one entry.

    Attributes:
        id: Its name.
        outcome: ``deleted``; ``gone``, it was there no more; ``kept``; ``queued``, it waits its turn;
            ``not_tried``, the request stopped before it and nothing of it was touched.
        reason: Why it was kept; ``None`` otherwise.
        act: On ``queued``, the act that waits; ``None`` otherwise.
        refusal: On ``not_tried``, the refusal that stopped the request; ``None`` otherwise.
    """

    id: str
    outcome: Literal["deleted", "gone", "kept", "queued", "not_tried"]
    reason: _KeptOrNone
    act: str | None
    refusal: str | None

    @classmethod
    def from_answer(cls, answer: QuarantinedAnswer) -> QuarantinedDeletion:
        """Map one entry's answer.

        Args:
            answer: The service's answer.

        Returns:
            The body.
        """
        end = answer.end
        if isinstance(end, QueuedAct):
            return cls(id=answer.entry, outcome="queued", reason=None, act=end.uid, refusal=None)
        if isinstance(end, NotTried):
            return cls(id=answer.entry, outcome="not_tried", reason=None, act=None, refusal=end.code.value)
        if end.kept is not None:
            return cls(id=answer.entry, outcome="kept", reason=end.kept, act=None, refusal=None)
        outcome: Literal["deleted", "gone"] = "deleted" if end.deleted else "gone"
        return cls(id=answer.entry, outcome=outcome, reason=None, act=None, refusal=None)


class DeleteQuarantinedResult(ContractModel):
    """``deleteQuarantined``'s answer.

    Attributes:
        entries: What became of each, in request order.
    """

    entries: list[QuarantinedDeletion]


class ReclassifyAsk(ContractModel):
    """``reclassifyStagedMedia``'s ask.

    Attributes:
        destination: The label of a destination ``readStagingDestinations`` lists.
        journey_id: The journey said to be no medium: while others use the folder, its own files go alone. Left out,
            the folder goes whole, and is refused while several journeys use it unless they are all named.
        journeys: Every journey of the folder, as ``readStagedMediaCopies`` named them: it goes whole.
    """

    destination: str
    journey_id: str | None = None
    journeys: list[str] | None = None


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


class RestoredModel(ContractModel):
    """``restoreReclassifiedMedia``'s answer.

    Attributes:
        ok: True.
        left: The files that stay where they were filed, by path: another file has their place.
    """

    ok: bool
    left: list[str]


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
    """``readStagedMediaCopies``'s answer: what the folder holds, and whether the staging holds the only copy.

    Attributes:
        case: ``keeps_files``, ``only_copy`` or ``unknown``.
        label: Its show or film, and every episode or video it holds.
        videos: Every video of it; null when it cannot be read whole.
        holds_others: The folder also holds files other accounts asked for, which the reader does not see: nothing
            of it is named, and it is not theirs to remove.
        staying: While other journeys use the folder, the files an act leaves there because nobody can say whose they
            are, by path below it; null when the whole folder goes.
        journeys: The journeys that end with it: every one of the folder's, or the one asked for whose files go alone;
            null when nothing is named.
    """

    case: Literal["keeps_files", "only_copy", "unknown"]
    label: str
    videos: list[StagedVideoModel] | None
    holds_others: bool
    staying: list[str] | None
    journeys: list[str] | None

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
            holds_others=contents.holds_others,
            staying=None if contents.staying is None else list(contents.staying),
            journeys=None if contents.journeys is None else list(contents.journeys),
        )

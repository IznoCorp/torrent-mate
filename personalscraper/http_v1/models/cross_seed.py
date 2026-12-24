"""The cross-seed's bodies: the medium's block, the gestures' and the upload's requests and answers.

The pairs are the downloads' own :class:`~personalscraper.http_v1.models.downloads.CrossSeedPairModel`, as
the contract's ``MediaCrossSeedOrigin`` names the same ``CrossSeedPair``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import StrictBool

from personalscraper.app.trackers.cross_seed import Cut, Exclusion, SearchAsked
from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedSheet
from personalscraper.app.trackers.publication import DraftDiscarded, UploadQueued, UploadSettled, UploadSheet
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.downloads import CrossSeedPairModel, UploadIssueName


class MediaCrossSeedOriginModel(ContractModel):
    """The contract's ``MediaCrossSeedOrigin``: one origin torrent of a medium in the client.

    Attributes:
        info_hash: The origin's hash.
        name: The torrent's name in the client.
        tracker: The tracker it was grabbed on, ``None`` for none of the configured ones.
        pairs: One per other tracker.
        title_excluded: Whether the whole title is excluded.
    """

    info_hash: str
    name: str
    tracker: str | None
    pairs: list[CrossSeedPairModel]
    title_excluded: bool


class MediaCrossSeedModel(ContractModel):
    """The contract's ``MediaCrossSeed``: the media sheet's cross-seed block.

    Attributes:
        torrents: The medium's origin torrents still in the client.
        client_off: Whether nobody asked the torrent client to answer (the active client is switched off or
            none is configured), so that no torrent is read; an outage is a refusal, never this.
    """

    torrents: list[MediaCrossSeedOriginModel]
    client_off: bool

    @classmethod
    def from_sheet(cls, sheet: MediaCrossSeedSheet) -> MediaCrossSeedModel:
        """Map the read model.

        Args:
            sheet: What the block reads.

        Returns:
            The body.
        """
        return cls(
            torrents=[MediaCrossSeedOriginModel.model_validate(one, from_attributes=True) for one in sheet.origins],
            client_off=sheet.client_off,
        )


class CrossSeedTrackerBody(ContractModel):
    """The request naming one pair, or all: ``searchCrossSeed`` and the exclusion's two writes.

    Attributes:
        tracker: The pair's tracker, ``None`` for every pair or the whole title; sent either way.
    """

    tracker: str | None


class CrossSeedCutModel(ContractModel):
    """What ``cutCrossSeed`` did.

    Attributes:
        removed: The hashes of the client entries that left.
        released: The hashes whose running obligation was released.
    """

    removed: list[str]
    released: list[str]

    @classmethod
    def from_cut(cls, cut: Cut) -> CrossSeedCutModel:
        """Map the service's answer.

        Args:
            cut: What the cut did.

        Returns:
            The body.
        """
        return cls(removed=list(cut.removed), released=list(cut.released))


class CrossSeedSearchQueuedModel(ContractModel):
    """``searchCrossSeed``'s acceptance.

    Attributes:
        queued: Always true: the ask is in the engine's queue.
        trackers: The pairs the search covers.
        starts_at: ``None`` when it may start now, else when the quota opens again (epoch seconds).
    """

    queued: bool
    trackers: list[str]
    starts_at: float | None

    @classmethod
    def from_asked(cls, asked: SearchAsked) -> CrossSeedSearchQueuedModel:
        """Map the service's answer.

        Args:
            asked: The search as it was queued.

        Returns:
            The body.
        """
        return cls(queued=True, trackers=list(asked.trackers), starts_at=asked.starts_at)


class CrossSeedExclusionModel(ContractModel):
    """An exclusion as it reads after a write.

    Attributes:
        info_hash: The origin's hash.
        tracker: The pair's tracker, ``None`` for the whole title.
        excluded: Whether it is now excluded.
    """

    info_hash: str
    tracker: str | None
    excluded: bool

    @classmethod
    def from_exclusion(cls, exclusion: Exclusion) -> CrossSeedExclusionModel:
        """Map the service's answer.

        Args:
            exclusion: The exclusion.

        Returns:
            The body.
        """
        return cls(info_hash=exclusion.info_hash, tracker=exclusion.tracker, excluded=exclusion.excluded)


class PublicationFileModel(ContractModel):
    """The contract's ``PublicationFile``: one file a publication would share.

    Attributes:
        name: Its path inside the torrent.
        size: Bytes.
    """

    name: str
    size: int


class PublicationSheetModel(ContractModel):
    """The contract's ``PublicationSheet``: what a publication would send but the ``.torrent``.

    Attributes:
        tracker: Where it would be published.
        digest: A hash of the whole sheet, sent back with the ask.
        title: The release's own name.
        category: The tracker's category in its words, ``None`` when unknown.
        language: The languages declared, ``None`` when unknown.
        quality: The source and definition declared, ``None`` when unknown.
        nfo: The information file's text.
        mediainfo: MediaInfo's text report of the main video, ``None`` when there is none.
        description: The description, in the tracker's language.
        files: The files it would share.
        total_size: Their bytes together.
        issues: What keeps TorrentMate from sending it.
        drafts: Whether this tracker keeps drafts and TorrentMate can write them.
        draft_issues: What stops a draft.
    """

    tracker: str
    digest: str
    title: str
    category: str | None
    language: str | None
    quality: str | None
    nfo: str | None
    mediainfo: str | None
    description: str | None
    files: list[PublicationFileModel]
    total_size: int
    issues: list[UploadIssueName]
    drafts: bool
    draft_issues: list[UploadIssueName]

    @classmethod
    def from_sheet(cls, sheet: UploadSheet) -> PublicationSheetModel:
        """Map the service's answer.

        Args:
            sheet: The sheet as it was read.

        Returns:
            The body.
        """
        return cls.model_validate(sheet, from_attributes=True)


class UploadCrossSeedBody(ContractModel):
    """``uploadCrossSeed``'s body.

    Attributes:
        sheet: The digest of the sheet the person read.
        act: What is asked; it has no default, so a request that does not say publishes nothing.
    """

    sheet: str
    act: Literal["publication", "draft"]


class CrossSeedUploadQueuedModel(ContractModel):
    """``uploadCrossSeed``'s acceptance.

    Attributes:
        queued: Always true: the ask is in the engine's queue.
        tracker: Where the torrent will be published.
    """

    queued: bool
    tracker: str

    @classmethod
    def from_queued(cls, queued: UploadQueued) -> CrossSeedUploadQueuedModel:
        """Map the service's answer.

        Args:
            queued: The ask as it was queued.

        Returns:
            The body.
        """
        return cls(queued=True, tracker=queued.tracker)


class SettleCrossSeedUploadBody(ContractModel):
    """``settleCrossSeedUpload``'s body.

    Attributes:
        published: Whether it is on the tracker's site. Strict: « not there » removes an entry, so a
            string or a number is refused ``request.invalid``, never read as a boolean.
    """

    published: StrictBool


class CrossSeedUploadSettledModel(ContractModel):
    """``settleCrossSeedUpload``'s answer.

    Attributes:
        tracker: The pair's tracker.
        published: What was recorded.
    """

    tracker: str
    published: bool

    @classmethod
    def from_settled(cls, settled: UploadSettled) -> CrossSeedUploadSettledModel:
        """Map the service's answer.

        Args:
            settled: The word as it was written.

        Returns:
            The body.
        """
        return cls(tracker=settled.tracker, published=settled.published)


class CrossSeedDraftDiscardedModel(ContractModel):
    """``discardCrossSeedDraft``'s answer.

    Attributes:
        tracker: The pair's tracker.
    """

    tracker: str

    @classmethod
    def from_discarded(cls, discarded: DraftDiscarded) -> CrossSeedDraftDiscardedModel:
        """Map the service's answer.

        Args:
            discarded: The deletion.

        Returns:
            The body.
        """
        return cls(tracker=discarded.tracker)

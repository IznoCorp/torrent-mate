"""The cross-seed's bodies: the medium's block and the four gestures' requests and answers.

The pairs are the downloads' own :class:`~personalscraper.http_v1.models.downloads.CrossSeedPairModel`, as
the contract's ``MediaCrossSeedOrigin`` names the same ``CrossSeedPair``.
"""

from __future__ import annotations

from collections.abc import Sequence

from personalscraper.app.trackers.cross_seed import Cut, Exclusion, SearchAsked
from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedOrigin
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.downloads import CrossSeedPairModel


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
    """

    torrents: list[MediaCrossSeedOriginModel]

    @classmethod
    def from_origins(cls, origins: Sequence[MediaCrossSeedOrigin]) -> MediaCrossSeedModel:
        """Map the read model.

        Args:
            origins: The medium's origins.

        Returns:
            The body.
        """
        return cls(torrents=[MediaCrossSeedOriginModel.model_validate(one, from_attributes=True) for one in origins])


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

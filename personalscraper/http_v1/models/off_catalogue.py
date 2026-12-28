"""The bodies of the episodes the provider's catalogue does not know: the queue, and what is said right."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from personalscraper.app.library.identity import Provider
from personalscraper.app.library.off_catalogue import (
    AcceptedEpisode,
    CatalogueEpisode,
    OffCatalogueFile,
    OffCatalogueQueue,
    OffCatalogueShow,
    ShownFile,
    UnplacedShow,
)
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.library import MediaRefModel

_Epoch = Annotated[float, Field(description="epoch seconds")]
_Number = Annotated[int, Field(ge=0, le=9999)]

#: How many episodes one answer takes: a whole show, and more than any season.
MAX_ACCEPTED = 2000


class CatalogueSeasonModel(ContractModel):
    """What the catalogue holds of one season.

    Attributes:
        season: Its number, 0 for the specials.
        episodes: How many episodes.
        last: The last one's number.
    """

    season: int
    episodes: int
    last: int


class CatalogueEpisodeModel(ContractModel):
    """One episode of the catalogue.

    Attributes:
        season: Its season.
        episode: Its number.
        title: Its title, ``None`` when the catalogue has none.
        air_date: Its date, ``YYYY-MM-DD``, ``None`` when the catalogue has none.
    """

    season: int
    episode: int
    title: str | None
    air_date: str | None

    @classmethod
    def of(cls, one: CatalogueEpisode) -> CatalogueEpisodeModel:
        """Map an episode.

        Args:
            one: The catalogue's.

        Returns:
            The body.
        """
        aired = None if one.air_date is None else one.air_date.isoformat()
        return cls(season=one.season, episode=one.episode, title=one.title, air_date=aired)


class OffCatalogueFileModel(ContractModel):
    """One file of the library the catalogue does not know.

    Attributes:
        id: What tells it from the others of the answer.
        name: Its name.
        folder: Its folder below the disk's root.
        disk: Its disk.
        size_bytes: Its size.
        season: The season it is filed under, 0 for a special.
        episode: Its number there, the first one when it holds several.
        last_episode: The last one, ``episode`` itself for a single one.
        nearby: The catalogued episodes nearest to its number.
    """

    id: int
    name: str
    folder: str
    disk: str
    size_bytes: int
    season: int
    episode: int
    last_episode: int
    nearby: list[CatalogueEpisodeModel]

    @classmethod
    def of(cls, one: OffCatalogueFile) -> OffCatalogueFileModel:
        """Map a file.

        Args:
            one: The service's.

        Returns:
            The body.
        """
        file = one.file
        return cls(
            id=file.file_id,
            name=file.name,
            folder=file.directory.strip("/"),
            disk=file.disk,
            size_bytes=file.size_bytes,
            season=file.season,
            episode=file.first,
            last_episode=file.last,
            nearby=[CatalogueEpisodeModel.of(near) for near in one.nearby],
        )


class OffCatalogueShowModel(ContractModel):
    """A show and its files the catalogue does not know.

    Attributes:
        ref: Whose catalogue it is, and its id there.
        title: Its title.
        year: Its year.
        seasons: What the catalogue holds.
        files: The files, by season then episode.
        catalogue_read_at: When the catalogue was last read at its provider: an episode listed since is not known yet.
    """

    ref: MediaRefModel
    title: str
    year: int | None
    seasons: list[CatalogueSeasonModel]
    files: list[OffCatalogueFileModel]
    catalogue_read_at: _Epoch | None

    @classmethod
    def of(cls, show: OffCatalogueShow) -> OffCatalogueShowModel:
        """Map a show.

        Args:
            show: The service's.

        Returns:
            The body.
        """
        return cls(
            ref=MediaRefModel(provider=Provider(show.provider), provider_id=show.provider_id),
            title=show.title,
            year=show.year,
            seasons=[CatalogueSeasonModel.model_validate(_fields(one)) for one in show.seasons],
            files=[OffCatalogueFileModel.of(one) for one in show.files],
            catalogue_read_at=show.read_at,
        )


class UnplacedFileModel(ContractModel):
    """One video of a show that no episode holds.

    Attributes:
        id: What tells it from the others of the answer.
        name: Its name.
        folder: Its folder below the disk's root.
        disk: Its disk.
        size_bytes: Its size.
    """

    id: int
    name: str
    folder: str
    disk: str
    size_bytes: int


class UnplacedShowModel(ContractModel):
    """A show and its videos that no episode holds.

    Attributes:
        ref: What its sheet is addressed by; ``None`` when it carries no provider id.
        title: Its title.
        year: Its year.
        files: The videos, by folder then name.
    """

    ref: MediaRefModel | None
    title: str
    year: int | None
    files: list[UnplacedFileModel]

    @classmethod
    def of(cls, show: UnplacedShow) -> UnplacedShowModel:
        """Map a show.

        Args:
            show: The service's.

        Returns:
            The body.
        """
        return cls(
            ref=None if show.key is None else MediaRefModel(provider=Provider(show.key[0]), provider_id=show.key[1]),
            title=show.title,
            year=show.year,
            files=[
                UnplacedFileModel(
                    id=one.file_id,
                    name=one.name,
                    folder=one.directory.strip("/"),
                    disk=one.disk,
                    size_bytes=one.size_bytes,
                )
                for one in show.files
            ],
        )


class OffCatalogueAnswer(ContractModel):
    """``readOffCatalogue``'s answer.

    Attributes:
        shows: The shows with a file nobody answered.
        accepted: The shows with a file somebody said is right, and those files.
        uncompared: How many shows have no provider id, or no catalogue read or filled: none of their files is listed.
        unplaced: The shows with a video no episode holds.
    """

    shows: list[OffCatalogueShowModel]
    accepted: list[OffCatalogueShowModel]
    uncompared: int
    unplaced: list[UnplacedShowModel]

    @classmethod
    def of(cls, queue: OffCatalogueQueue) -> OffCatalogueAnswer:
        """Map the queue.

        Args:
            queue: The queue.

        Returns:
            The body.
        """
        return cls(
            shows=[OffCatalogueShowModel.of(show) for show in queue.shows],
            accepted=[OffCatalogueShowModel.of(show) for show in queue.accepted],
            uncompared=queue.uncompared,
            unplaced=[UnplacedShowModel.of(show) for show in queue.unplaced],
        )


class OffCatalogueEpisode(ContractModel):
    """A file of the queue as it was shown: its show, its numbers, its name and its size.

    Attributes:
        ref: Whose catalogue it is, and the show's id there.
        season: Its season.
        episode: Its first number.
        last_episode: Its last one.
        name: Its name.
        size_bytes: Its size.
    """

    ref: MediaRefModel
    season: _Number
    episode: _Number
    last_episode: _Number
    name: Annotated[str, Field(max_length=1000)]
    size_bytes: Annotated[int, Field(ge=0)]

    def shown(self) -> ShownFile:
        """The service's name for it.

        Returns:
            The file, as it was shown.
        """
        ref = self.ref
        episodes = AcceptedEpisode(ref.provider.value, ref.provider_id, self.season, self.episode, self.last_episode)
        return ShownFile(episodes, self.name, self.size_bytes)


class AcceptOffCatalogueBody(ContractModel):
    """``acceptOffCatalogue``'s request.

    Attributes:
        episodes: The files answered, every one shown under their numbers.
        accepted: ``true`` when they are right as they are; ``false`` takes that back.
    """

    episodes: Annotated[list[OffCatalogueEpisode], Field(min_length=1, max_length=MAX_ACCEPTED)]
    accepted: bool


class AcceptedOffCatalogue(ContractModel):
    """``acceptOffCatalogue``'s answer.

    Attributes:
        episodes: How many files were taken: all of those named.
    """

    episodes: int


def _fields(one: object) -> dict[str, object]:
    """The fields of a slotted dataclass, for a body of the same names.

    Args:
        one: The dataclass.

    Returns:
        Its fields.
    """
    return {name: getattr(one, name) for name in one.__dataclass_fields__}  # type: ignore[attr-defined]

"""The bodies of what the filed media still miss: a medium and the whole list."""

from __future__ import annotations

from typing import Literal

from personalscraper.app.library.identity import ref_key
from personalscraper.app.library.plex_gone import PlexKeeps
from personalscraper.app.owed.reads import OwedMediumFact, StillInPlex
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.library import MediaRefModel
from personalscraper.http_v1.models.media import OwedThingModel


class OwedMediumModel(ContractModel):
    """A medium of the library that misses something.

    Attributes:
        ref: Its provider identity.
        kind: A film or a show.
        title: Its title.
        year: Its year.
        things: What it misses, one at least.
    """

    ref: MediaRefModel
    kind: Literal["movie", "show"]
    title: str
    year: int | None
    things: list[OwedThingModel]

    @classmethod
    def of(cls, fact: OwedMediumFact) -> OwedMediumModel:
        """Map a medium.

        Args:
            fact: The service's.

        Returns:
            The body.
        """
        item = fact.item
        ref = item.media_ref()
        assert ref is not None  # the library lists identified media only
        provider, provider_id = ref_key(ref)
        return cls(
            ref=MediaRefModel(provider=provider, provider_id=provider_id),
            kind=item.kind,
            title=item.title,
            year=item.year,
            things=[OwedThingModel.of(thing) for thing in fact.things],
        )


class DeletedMediumModel(ContractModel):
    """The provider identity a deleted medium is known by.

    Attributes:
        ref: It.
        kind: A film or a show.
    """

    ref: MediaRefModel
    kind: Literal["movie", "show"]


class StillInPlexModel(ContractModel):
    """A medium that left the disks and that Plex still lists.

    Attributes:
        name: The folder it was in, or its file without the extension.
        gone_at: When it was deleted, epoch seconds.
        cause: Why Plex keeps it.
        next_try_at: When Plex is told again, epoch seconds.
        medium: What it was; null when its deletion does not name it.
    """

    name: str
    gone_at: float
    cause: PlexKeeps
    next_try_at: float
    medium: DeletedMediumModel | None

    @classmethod
    def of(cls, fact: StillInPlex) -> StillInPlexModel:
        """Map one.

        Args:
            fact: The service's.

        Returns:
            The body.
        """
        was = fact.medium
        return cls(
            name=fact.name,
            gone_at=fact.gone_at,
            cause=fact.cause,
            next_try_at=fact.next_try_at,
            medium=None
            if was is None
            else DeletedMediumModel(
                ref=MediaRefModel(provider=was.provider, provider_id=was.provider_id), kind=was.kind
            ),
        )


class OwedMediaModel(ContractModel):
    """``readOwedMedia``'s answer.

    Attributes:
        media: The media, by title.
        still_in_plex: What was deleted and Plex still lists, the oldest deletion first.
    """

    media: list[OwedMediumModel]
    still_in_plex: list[StillInPlexModel]

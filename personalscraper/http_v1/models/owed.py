"""The bodies of what the filed media still miss: a medium and the whole list."""

from __future__ import annotations

from typing import Literal

from personalscraper.app.library.identity import ref_key
from personalscraper.app.owed.reads import OwedMediumFact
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


class OwedMediaModel(ContractModel):
    """``readOwedMedia``'s answer.

    Attributes:
        media: The media, by title.
    """

    media: list[OwedMediumModel]

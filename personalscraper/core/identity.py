# personalscraper/core/identity.py
"""Neutral provider-ID value object for the acquisition lobe.

``MediaRef`` is deliberately NOT named ``ExternalIds`` — that name is taken
by ``indexer/external_ids.py`` (column-bound, series/episode hierarchical) and
``scraper/models.py::ScraperExternalIds`` (flat).  acquire/ may import neither
(layering), so a new neutral name is required.

tvdb_id is the primary identifier per the multi-provider separation rule:
TVDB primary (scrape), TMDB info+fallback, IMDB info only.

Import direction: stdlib + typing only (mirror core/_contracts.py).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import NewType

#: A ``media_item`` row's id in ``library.db``: never a provider id.
ItemId = NewType("ItemId", int)


@dataclass(frozen=True)
class MediaRef:
    """Neutral provider-ID value object keyed on tvdb_id (primary).

    At least one of tvdb_id, tmdb_id, imdb_id must be provided.

    Attributes:
        tvdb_id: TVDB series/movie ID (primary identifier).
        tmdb_id: TMDB series/movie ID (info + fallback).
        imdb_id: IMDB ID string e.g. ``"tt0000001"`` (info only).

    Raises:
        ValueError: If all three identifiers are None.
    """

    tvdb_id: int | None = None
    tmdb_id: int | None = None
    imdb_id: str | None = None

    def __post_init__(self) -> None:
        """Validate that at least one provider ID is set.

        Raises:
            ValueError: If tvdb_id, tmdb_id, and imdb_id are all None.
        """
        if self.tvdb_id is None and self.tmdb_id is None and self.imdb_id is None:
            raise ValueError("MediaRef requires at least one of tvdb_id, tmdb_id, imdb_id")

    @property
    def name(self) -> str:
        """What stands for the medium where nothing else names it: ``"tvdb:81189"``, its first id.

        Returns:
            Its provider and its id there.
        """
        if self.tvdb_id is not None:
            return f"tvdb:{self.tvdb_id}"
        return f"tmdb:{self.tmdb_id}" if self.tmdb_id is not None else f"imdb:{self.imdb_id}"


__all__ = ["ItemId", "MediaRef"]


def keys_of(ids: MediaRef | Mapping[str, object]) -> frozenset[str]:
    """Name a medium by each id it is known by, as a journey names it: THE ONE spelling two media are compared by.

    Args:
        ids: Its reference, or its ids by provider (``tvdb``, or ``tvdb_id`` as a stored reference spells it).

    Returns:
        ``"<provider>:<id>"`` for each id held.
    """
    if isinstance(ids, MediaRef):
        ids = {"tvdb": ids.tvdb_id, "tmdb": ids.tmdb_id, "imdb": ids.imdb_id}
    return frozenset(
        f"{provider}:{value}"
        for provider in ("tvdb", "tmdb", "imdb")
        if (value := ids.get(provider, ids.get(f"{provider}_id"))) is not None
    )

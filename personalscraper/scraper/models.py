"""Pydantic models for the scraper service boundary.

These models type the data flowing into the scraper layer from the API
clients and out toward the NFO generator. They are distinct from the
indexer-layer :mod:`personalscraper.indexer.external_ids` models which
reflect the *DB column* shape.

One model is exported:

- :class:`ScraperExternalIds` — flat series-level cross-provider IDs as
  they exist at the scraper boundary: ``tvdb_id`` (int), ``tmdb_id``
  (int), ``imdb_id`` (string). Optional fields; ``None`` means the
  scraper did not resolve that provider family.
"""

from __future__ import annotations

from pydantic import BaseModel


class ScraperExternalIds(BaseModel):
    """Series-level cross-provider IDs at the scraper boundary.

    Flat shape: one optional field per provider family. ``None`` means
    the scraper has not resolved that provider. Numeric IDs use ``int``
    because TVDB and TMDB return integers from their API; the IMDb ID
    is always a ``tt``-prefixed string.

    Attributes:
        tvdb_id: TVDB series identifier (integer), or None.
        tmdb_id: TMDB series identifier (integer), or None.
        imdb_id: IMDb identifier (e.g. ``"tt0000000"``), or empty string.
    """

    tvdb_id: int | None = None
    tmdb_id: int | None = None
    imdb_id: str = ""


__all__ = [
    "ScraperExternalIds",
]

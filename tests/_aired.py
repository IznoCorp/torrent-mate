"""Seed and read the one aired catalogue for a followed show, in tests."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from personalscraper.acquire.catalogue import CatalogueEpisode, CatalogueStore, follow_keys


def seed_aired(
    store: Any,
    followed_id: int,
    episodes: Sequence[tuple[int, int, str | None, str]],
    *,
    now: float = 1,
    undated_seasons: Sequence[int] = (),
) -> None:
    """Replace the catalogue of a follow's show with ``(season, episode, title, air_date)`` rows.

    Args:
        store: The acquire store.
        followed_id: The follow.
        episodes: The rows; an empty date is no date. The first of a ``(season, episode)`` wins.
        now: When the show was read.
        undated_seasons: The seasons listed with an episode of no date.
    """
    row = store.follow.get(followed_id)
    listed: dict[tuple[int, int], CatalogueEpisode] = {}
    for season, episode, title, air_date in episodes:
        day = date.fromisoformat(air_date) if air_date else None
        listed.setdefault((season, episode), CatalogueEpisode(season, episode, day, title))
    store.catalogue.replace_show(
        *follow_keys(row.media_ref)[0],
        store.catalogue.followed(followed_id).status,
        list(listed.values()),
        now,
        undated_seasons=undated_seasons,
    )


def seed_status(store: Any, followed_id: int, status: str) -> None:
    """Keep the production status of a follow's show.

    Args:
        store: The acquire store.
        followed_id: The follow.
        status: The provider's status.
    """
    store.catalogue.note_status(*follow_keys(store.follow.get(followed_id).media_ref)[0], status)


def listed(store: Any, followed_id: int) -> list[CatalogueEpisode]:
    """The episodes a follow lists.

    Args:
        store: The acquire store.
        followed_id: The follow.

    Returns:
        Them, by season then number.
    """
    return list(store.catalogue.followed(followed_id).episodes)


def seed_show(acquire_db: Path, tvdb_id: int, pairs: Sequence[tuple[int, int]]) -> None:
    """Catalogue a show the library holds, each ``(season, episode)`` pair long aired.

    Args:
        acquire_db: The test's ``acquire.db``.
        tvdb_id: The show's TVDB id.
        pairs: Its episodes; none is a show read with nothing aired.
    """
    catalogue = CatalogueStore(acquire_db)
    try:
        episodes = [CatalogueEpisode(season, episode, date(2020, 1, 1), None) for season, episode in pairs]
        catalogue.replace_show("tvdb", str(tvdb_id), "Continuing", episodes, 1)
    finally:
        catalogue.close()

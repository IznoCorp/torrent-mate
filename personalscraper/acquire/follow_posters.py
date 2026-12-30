"""The poster each follow holds, read by the medium it names.

A follow's poster is resolved by the application's provider clients, in the metadata language
(``scraper.language``), and kept on its ``followed_series`` row, which stays after the follow is removed.
The library folder's poster file is taken in the artwork language (``scraper.artwork_language``, the
medium's own by default), which may differ: one film was drawn with two posters, the folder's on its
library tile and the follow's on its torrent card. The follow's is the one both draw; the folder's file
stands in where no follow holds one.

Read-only and fail-soft: a store that is absent, locked or older than the columns read answers nothing,
and every screen then draws the folder's file.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

log = get_logger("acquire.follow_posters")

__all__ = ["FollowPosters", "poster_for", "read_follow_posters"]

#: ``(kind, provider, id as text)`` → the poster's address.
FollowPosters = Mapping[tuple[str, str, str], str]

#: The ids a follow's ``media_ref_json`` may carry, with the provider each names.
_PROVIDERS: tuple[tuple[str, str], ...] = (("tvdb_id", "tvdb"), ("tmdb_id", "tmdb"), ("imdb_id", "imdb"))


def read_follow_posters(db_path: Path) -> dict[tuple[str, str, str], str]:
    """Read the poster of every follow that holds one, keyed by each id of its medium.

    A medium followed twice (a follow removed, then made again) answers its latest row's poster.

    Args:
        db_path: ``acquire.db``.

    Returns:
        The posters; empty when the store cannot be read.
    """
    posters: dict[tuple[str, str, str], str] = {}
    try:
        with closing(connect_read_only(db_path)) as conn:
            rows = conn.execute(
                "SELECT media_ref_json, kind, poster_url FROM followed_series"
                " WHERE poster_url IS NOT NULL AND poster_url != '' ORDER BY id"
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("acquire.follow_posters.unread", error=str(exc), error_type=type(exc).__name__)
        return posters
    for ref_json, kind, poster_url in rows:
        try:
            ref = json.loads(ref_json)
        except (TypeError, ValueError):
            continue
        if not isinstance(ref, dict):
            continue
        for field, provider in _PROVIDERS:
            value = ref.get(field)
            if value is not None and value != "":
                posters[(str(kind), provider, str(value))] = str(poster_url)
    return posters


def poster_for(posters: FollowPosters, kind: str, ids: Mapping[str, int | str]) -> str | None:
    """The poster a follow holds for one medium.

    Args:
        posters: What :func:`read_follow_posters` answered.
        kind: ``"movie"`` or ``"show"``: a film and a show can share a provider number.
        ids: The medium's provider ids, by provider name.

    Returns:
        The poster's address, an ``https`` one only; ``None`` when no follow of that medium holds one.
    """
    for provider, value in ids.items():
        found = posters.get((kind, provider, str(value)))
        if found is not None and found.startswith("https://"):
            return found
    return None

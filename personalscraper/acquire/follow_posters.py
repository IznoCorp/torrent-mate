"""The poster and the original language each follow holds, read by the medium it names.

A follow's poster is chosen when it is asked, by the rule the scrape files one with
(``scraper.artwork_language``), and kept on its ``followed_series`` row, which stays after the follow is removed.
It is the poster of a medium no folder holds yet. Once the folder holds its file, which Plex shows, every
screen draws that file: a tile drawing one and a torrent card the other gave one film two posters.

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

__all__ = [
    "FollowPosters",
    "OriginalLanguages",
    "original_language_for",
    "poster_for",
    "read_follow_posters",
    "read_original_languages",
]

#: ``(kind, provider, id as text)`` → the poster's address.
FollowPosters = Mapping[tuple[str, str, str], str]

#: ``(kind, provider, id as text)`` → the code of the medium's original language.
OriginalLanguages = Mapping[tuple[str, str, str], str]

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
    return _read_by_medium(db_path, "poster_url")


def read_original_languages(db_path: Path) -> dict[tuple[str, str, str], str]:
    """Read the original language of every followed medium whose provider gave one, keyed by each of its ids.

    A follow removed since still says it: a film filed leaves the follows, and keeps its language.

    Args:
        db_path: ``acquire.db``.

    Returns:
        The languages; empty when the store cannot be read.
    """
    return _read_by_medium(db_path, "original_language")


def _read_by_medium(db_path: Path, column: str) -> dict[tuple[str, str, str], str]:
    """Read one text the follows hold, keyed by each id of their medium, the latest row's last.

    Args:
        db_path: ``acquire.db``.
        column: The column of ``followed_series``, one of this module's own.

    Returns:
        The texts; empty when the store cannot be read.
    """
    found: dict[tuple[str, str, str], str] = {}
    try:
        with closing(connect_read_only(db_path)) as conn:
            rows = conn.execute(
                f"SELECT media_ref_json, kind, {column} FROM followed_series"  # noqa: S608 — a name of this module
                f" WHERE {column} IS NOT NULL AND {column} != '' ORDER BY id"
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("acquire.follow_posters.unread", column=column, error=str(exc), error_type=type(exc).__name__)
        return found
    for ref_json, kind, text in rows:
        try:
            ref = json.loads(ref_json)
        except (TypeError, ValueError):
            continue
        if not isinstance(ref, dict):
            continue
        for field, provider in _PROVIDERS:
            value = ref.get(field)
            if value is not None and value != "":
                found[(str(kind), provider, str(value))] = str(text)
    return found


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


def original_language_for(languages: OriginalLanguages, kind: str, ids: Mapping[str, int | str]) -> str | None:
    """The original language recorded for one medium.

    Args:
        languages: What :func:`read_original_languages` answered.
        kind: ``"movie"`` or ``"show"``: a film and a show can share a provider number.
        ids: The medium's provider ids, by provider name.

    Returns:
        Its code; ``None`` when no follow of that medium says one.
    """
    keys = ((kind, provider, str(value)) for provider, value in ids.items())
    return next((languages[key] for key in keys if key in languages), None)

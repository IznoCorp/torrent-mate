"""The keys a torrent's TITLE is excluded by (backend brief § 5 Q15).

A title is keyed by every provider id known of it and by the torrent's own hash: a medium grabbed again
under another release is still the same title, and a torrent nobody identified can still be excluded.
"""

from __future__ import annotations

from personalscraper.acquire.domain import FollowKind
from personalscraper.core.identity import MediaRef


def title_keys(info_hash: str, kind: FollowKind | None = None, media_ref: MediaRef | None = None) -> tuple[str, ...]:
    """Return the title keys of one torrent.

    A provider id is keyed with the medium's kind, since a film and a series may bear the same number;
    without the kind, an id says nothing and is left out.

    Args:
        info_hash: The torrent's info-hash, in any case.
        kind: ``"movie"`` or ``"show"`` (a season's or an episode's torrent is its show's), ``None``
            when unknown.
        media_ref: The provider ids known of the medium, ``None`` when the torrent is unidentified.

    Returns:
        ``hash:<hash>``, then one ``<kind>:<provider>:<id>`` per known id (TVDB, TMDB, IMDb).
    """
    keys = [f"hash:{info_hash.lower()}"]
    if kind is not None and media_ref is not None:
        ids = (("tvdb", media_ref.tvdb_id), ("tmdb", media_ref.tmdb_id), ("imdb", media_ref.imdb_id))
        keys.extend(f"{kind}:{provider}:{value}" for provider, value in ids if value is not None)
    return tuple(keys)


__all__ = ["title_keys"]

"""One title as a provider's list gives it, and the words it is compared by.

What the library, the follows and the refusals are asked about a title nobody follows yet.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from personalscraper.acquire.domain import FollowKind
from personalscraper.core.identity import MediaRef
from personalscraper.core.letters import without_accents

__all__ = ["ProviderTitle", "title_words"]

_WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True)
class ProviderTitle:
    """A film or a show, as the provider gave it.

    Attributes:
        kind: ``"movie"`` or ``"show"``.
        tmdb_id: Its TMDB id.
        title: Its title in the metadata language.
        release_date: Its release (or first air) date, ISO; ``None`` when the provider gives none.
        tvdb_id: Its TVDB id, when known.
        imdb_id: Its IMDb id, when known.
        original_title: Its original title, empty when the provider gives none.
    """

    kind: FollowKind
    tmdb_id: int
    title: str
    release_date: str | None = None
    tvdb_id: int | None = None
    imdb_id: str | None = None
    original_title: str = ""

    @property
    def key(self) -> tuple[FollowKind, int]:
        """Its identity: its kind and its TMDB id."""
        return (self.kind, self.tmdb_id)

    @property
    def ref(self) -> MediaRef:
        """The ids the library and the follows know it by."""
        return MediaRef(tvdb_id=self.tvdb_id, tmdb_id=self.tmdb_id, imdb_id=self.imdb_id)

    @property
    def year(self) -> int | None:
        """The year of its release, ``None`` when it has no date."""
        head = (self.release_date or "")[:4]
        return int(head) if head.isascii() and head.isdigit() else None


def title_words(text: str) -> tuple[str, ...]:
    """Split a title into the words it is compared by: no accent, no case, no punctuation.

    Args:
        text: The title.

    Returns:
        Its words.
    """
    return tuple(_WORD.findall(without_accents(text).casefold()))

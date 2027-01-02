"""What Plex holds of a film or a show, found by provider ids and never by title, kept for a minute.

Plex's own keys change, so nothing here outlives a short while. A medium no id finds is not known.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from functools import partial
from typing import Final, TypeVar

from personalscraper.api.plex_playback import PlexMedium, PlexPlayback
from personalscraper.app.errors import AppUnavailable, RefusalCode
from personalscraper.core.identity import MediaRef

__all__ = ["PlexShelf"]

#: Seconds a listing of Plex is good for.
_FRESH_S: Final = 60.0

_T = TypeVar("_T")


class PlexShelf:
    """The listings of one Plex server that the remote and the pictures share."""

    def __init__(self, plex: PlexPlayback, *, clock: Callable[[], float] = time.time) -> None:
        """Keep what is read.

        Args:
            plex: The server's reads.
            clock: Epoch seconds.
        """
        self._plex = plex
        self._clock = clock
        self._lock = threading.Lock()
        self._kept: dict[tuple[str, str], tuple[float, object]] = {}

    def _read(self, kind: str, key: str, read: Callable[[], _T | None]) -> _T | None:
        """Give a reading kept while fresh; one Plex did not answer is not kept.

        Args:
            kind: What is read.
            key: Of what.
            read: Reads it.

        Returns:
            It; ``None`` when Plex did not answer.
        """
        with self._lock:
            kept = self._kept.get((kind, key))
        if kept is not None and self._clock() - kept[0] < _FRESH_S:
            return kept[1]  # type: ignore[return-value]  # put under this kind alone
        found = read()
        if found is not None:
            with self._lock:
                self._kept[(kind, key)] = (self._clock(), found)
        return found

    def find(self, ref: MediaRef, kind: str) -> PlexMedium | None:
        """Find a film or a show by its provider ids.

        Args:
            ref: Its ids.
            kind: ``movie`` or ``show``.

        Returns:
            The item; ``None`` when Plex holds none.

        Raises:
            AppUnavailable: ``playback.plex_away`` when Plex lists no section.
        """
        ids = {"tvdb": ref.tvdb_id, "tmdb": ref.tmdb_id, "imdb": ref.imdb_id}
        wanted = {f"{provider}://{one}" for provider, one in ids.items() if one}
        sections = self._read("sections", "", lambda: self._plex.sections() or None)
        if not sections:
            raise AppUnavailable("Plex did not list its sections.", code=RefusalCode.PLAYBACK_PLEX_AWAY)
        for section in sections:
            listed = self._read("ids", section.key, partial(self._plex.library_ids, section.key))
            for key, guids in (listed or {}).items():
                if wanted.isdisjoint(guids):
                    continue
                medium = self.medium(key)
                if medium is not None and medium.kind == kind:
                    return medium
        return None

    def medium(self, rating_key: str) -> PlexMedium | None:
        """Read one item.

        Args:
            rating_key: The item.

        Returns:
            It, or ``None``.
        """
        return self._read("medium", rating_key, lambda: self._plex.medium(rating_key)) if rating_key else None

    def episodes(self, show_key: str) -> list[PlexMedium] | None:
        """List a show's episodes as aired, specials first.

        Args:
            show_key: The show's item.

        Returns:
            Them; ``None`` when Plex did not answer.
        """
        found = self._read("episodes", show_key, lambda: self._plex.episodes(show_key))
        return None if found is None else sorted(found, key=lambda one: (one.season or 0, one.episode or 0))

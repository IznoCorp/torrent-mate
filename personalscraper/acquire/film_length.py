"""How long a film lasts, as TMDB knows it: what tells a fake release that is alone for its film.

Beside other releases, a fake is told by its size (``_filters._too_small``). Alone, only the film's length can: 400 MB
is a whole « La Jetée » in 1080p, and no film of two hours. TMDB is asked only when a release is small enough to be
doubted, so most searches cost nothing.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, cast

from personalscraper.acquire._catalogue_titles import CACHE_ENTRIES, CACHE_SECONDS, ProviderLookup, monotonic
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.core.identity import MediaRef

log = get_logger(__name__)


class ProviderFilmLength:
    """Answers « how many minutes does this film last » from TMDB, each answer kept a day."""

    def __init__(self, providers: ProviderLookup, *, clock: Callable[[], float] = monotonic) -> None:
        """Read through *providers*.

        Args:
            providers: The process's metadata registry.
            clock: A monotonic clock, for the answers' ages.
        """
        self._providers = providers
        self._clock = clock
        self._lock = threading.Lock()
        self._read: dict[int, tuple[float, int]] = {}

    def __call__(self, media_ref: MediaRef) -> int | None:
        """Read a film's length.

        Args:
            media_ref: The film's provider ids.

        Returns:
            Its minutes; 0 when TMDB gives none, or the film holds no TMDB id: nothing is judged by it. ``None`` when
            TMDB could not be read.
        """
        tmdb_id = media_ref.tmdb_id
        if tmdb_id is None:
            return 0
        now = self._clock()
        with self._lock:
            held = self._read.get(tmdb_id)
        if held is not None and now - held[0] < CACHE_SECONDS:
            return held[1]
        try:
            minutes = cast("TMDBClient", self._providers.get("tmdb")).film_facts(tmdb_id).runtime_minutes or 0
        except Exception as exc:  # noqa: BLE001 — any failure is « not read », never « no length »
            log.warning("acquire.film_length.unread", tmdb_id=tmdb_id, error=str(exc))
            return None
        with self._lock:
            if len(self._read) >= CACHE_ENTRIES:
                self._read.clear()
            self._read[tmdb_id] = (now, minutes)
        return minutes


__all__ = ["ProviderFilmLength"]

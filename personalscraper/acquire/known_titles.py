"""The other titles a metadata provider knows a followed medium by: its English title, translations and aliases.

A follow holds the title shown and the original one. A release may carry a third: « Frieren » (葬送のフリーレン) is
released as ``Frieren.Beyond.Journeys.End.S01.MULTI``, « L'Amour ouf » as ``Beating.Hearts.2024.FRENCH``. The
identity filters refused them as other media, and the search said nothing of the right releases it had read.

Read from the provider the follow holds an id of, by that id: TMDB's translations and alternative titles, or TVDB's
as its series search gives them. Asked only when a release found bears none of the follow's titles, and kept
:data:`~personalscraper.acquire._catalogue_titles.CACHE_SECONDS`, so most searches cost nothing.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import TYPE_CHECKING, Literal, cast

from personalscraper.acquire._catalogue_titles import (
    CACHE_ENTRIES,
    CACHE_SECONDS,
    FAILURE_SECONDS,
    ProviderLookup,
    monotonic,
)
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.core.identity import MediaRef

log = get_logger(__name__)


class ProviderKnownTitles:
    """Answers « what else is this medium called » from its provider."""

    def __init__(self, providers: ProviderLookup, *, clock: Callable[[], float] = monotonic) -> None:
        """Read through *providers*.

        Args:
            providers: The process's metadata registry.
            clock: A monotonic clock, for the cache's ages.
        """
        self._providers = providers
        self._clock = clock
        self._lock = threading.Lock()
        # (kind, the ids) → (read at, the titles, or None for a failed read).
        self._cache: OrderedDict[tuple[str, MediaRef], tuple[float, tuple[str, ...] | None]] = OrderedDict()

    def __call__(self, media_ref: MediaRef, kind: Literal["movie", "show"], title: str) -> tuple[str, ...]:
        """Return the titles the provider knows the medium by, its English one first when it has one.

        Args:
            media_ref: The follow's provider ids.
            kind: The follow's kind.
            title: The follow's title, which TVDB is searched by.

        Returns:
            The titles; empty when the follow holds no id a provider answers, or the provider could not be read
            (the releases then stay judged by the follow's own titles, as if nothing had been asked).
        """
        key = (kind, media_ref)
        now = self._clock()
        with self._lock:
            held = self._cache.get(key)
            if held is not None and now - held[0] < (CACHE_SECONDS if held[1] is not None else FAILURE_SECONDS):
                self._cache.move_to_end(key)
                return held[1] or ()
        titles = self._read(media_ref, kind, title)
        with self._lock:
            self._cache[key] = (now, titles)
            self._cache.move_to_end(key)
            while len(self._cache) > CACHE_ENTRIES:
                self._cache.popitem(last=False)
        return titles or ()

    def _read(self, media_ref: MediaRef, kind: str, title: str) -> tuple[str, ...] | None:
        """Ask the provider, fail-soft.

        Args:
            media_ref: The follow's provider ids.
            kind: The follow's kind.
            title: The follow's title.

        Returns:
            The titles, or ``None`` when the provider could not be read.
        """
        try:
            if media_ref.tmdb_id is not None:
                tmdb = cast("TMDBClient", self._providers.get("tmdb"))
                return tmdb.titles_of("movie" if kind == "movie" else "tv", media_ref.tmdb_id)
            if kind == "show" and media_ref.tvdb_id is not None:
                found = cast("TVDBClient", self._providers.get("tvdb")).search_series(title)
                own = next((one for one in found if one.provider_id == str(media_ref.tvdb_id)), None)
                named = () if own is None else (own.original_title, own.title, own.display_title, *own.aliases)
                return tuple(dict.fromkeys(name for name in named if name))
        except Exception as exc:  # noqa: BLE001 — any failure is « not read »; the search goes on with what it knows
            log.warning("acquire.known_titles.unread", title=title, kind=kind, error=str(exc))
            return None
        return ()


__all__ = ["ProviderKnownTitles"]

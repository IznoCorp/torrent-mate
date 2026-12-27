"""Whether a release's title is another series' own, read from the metadata provider (row 798).

A release that names a followed show and adds words to its title is either that show (a season's
subtitle, a country, a studio's prefix) or a spin-off whose name holds the show's
(« Fear the Walking Dead » for « The Walking Dead », « NCIS Sydney » for « NCIS »). The spelling
cannot tell; the catalogue can: the release is another show's when its whole title is the exact
title of a series the provider knows under ANOTHER id than the follow's.

The reader asks the providers the follow holds an id of (TVDB, TMDB), one search per title, kept
in a bounded cache for :data:`CACHE_SECONDS`. A provider that cannot be read answers nothing, and
the others' answer is then no verdict either (the unread one may know the follow by that title):
the release goes through, as it did before the catalogue was read.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import TYPE_CHECKING, Protocol, cast

from personalscraper.acquire._filters import title_words
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.core.identity import MediaRef

log = get_logger(__name__)

#: How long one title's catalogue answer is kept: a spin-off does not appear within a day of its releases.
CACHE_SECONDS = 24 * 3600.0

#: How many titles' answers are kept; the oldest leaves first.
CACHE_ENTRIES = 512

#: How long a failed read is remembered, so one outage is not asked again for every release of a pass.
FAILURE_SECONDS = 300.0

#: One series of a provider's answer: its id there, and every title it is known by.
_Series = tuple[str, tuple[tuple[str, ...], ...]]


class _ProviderLookup(Protocol):
    """The metadata registry's by-name lookup (``ProviderRegistry.get``)."""

    def get(self, provider_name: str) -> object:
        """Return the named provider client.

        Args:
            provider_name: The provider's registry name.

        Returns:
            The provider client.
        """
        ...


def _names(result: object) -> Iterable[str]:
    """Yield every title a provider's search result is known by.

    Args:
        result: A provider ``SearchResult``.

    Yields:
        Its title, original title, display title and aliases, the empty ones aside.
    """
    for name in (
        getattr(result, "title", ""),
        getattr(result, "original_title", ""),
        getattr(result, "display_title", ""),
        *(getattr(result, "aliases", ()) or ()),
    ):
        if isinstance(name, str) and name:
            yield name


class ProviderOtherSeries:
    """Answers « is this title another series' own » from the providers' series search."""

    def __init__(self, providers: _ProviderLookup, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Read through *providers*.

        Args:
            providers: The process's metadata registry.
            clock: A monotonic clock, for the cache's ages.
        """
        self._providers = providers
        self._clock = clock
        self._lock = threading.Lock()
        # (provider, title words) → (read at, the series found, or None for a failed read).
        self._cache: OrderedDict[tuple[str, tuple[str, ...]], tuple[float, tuple[_Series, ...] | None]] = OrderedDict()

    def __call__(self, media_ref: MediaRef, title: str) -> bool | None:
        """Tell whether *title* is the exact title of another series than the follow's.

        Args:
            media_ref: The followed show's provider ids.
            title: A release's parsed title.

        Returns:
            ``True`` when every provider asked was read, one knows a series of exactly that
            title under another id and none knows the follow by it; ``False`` when a provider
            knows the follow by it, or every provider asked was read and none knows such a
            series; ``None`` when no provider could be asked or one could not be read.
        """
        words = tuple(title_words(title))
        if not words:
            return None
        asked: list[tuple[str, str]] = []
        if media_ref.tvdb_id is not None:
            asked.append(("tvdb", str(media_ref.tvdb_id)))
        if media_ref.tmdb_id is not None:
            asked.append(("tmdb", str(media_ref.tmdb_id)))
        other = False
        unread = not asked
        for provider, own_id in asked:
            found = self._series(provider, title, words)
            if found is None:
                unread = True
                continue
            exact = [series_id for series_id, names in found if words in names]
            if own_id in exact:
                # The follow itself is known by this title (an alias, a translation): its own release.
                return False
            other = other or bool(exact)
        # IN DOUBT THE RELEASE GOES THROUGH. A provider left unread may know the follow by this very title
        # (an alias, a translation): another series' exact title read on half the catalogue refuses nothing.
        if unread:
            return None
        return other

    def _series(self, provider: str, title: str, words: tuple[str, ...]) -> tuple[_Series, ...] | None:
        """Return the series *provider* finds for *title*, from the cache or one search.

        Args:
            provider: ``tvdb`` or ``tmdb``.
            title: The title to search.
            words: Its comparable words, the cache's key.

        Returns:
            Each series' id and titles as comparable words, or ``None`` when the provider
            could not be read.
        """
        key = (provider, words)
        now = self._clock()
        with self._lock:
            held = self._cache.get(key)
            if held is not None:
                read_at, found = held
                if now - read_at < (CACHE_SECONDS if found is not None else FAILURE_SECONDS):
                    self._cache.move_to_end(key)
                    return found
        found = self._search(provider, title)
        with self._lock:
            self._cache[key] = (now, found)
            self._cache.move_to_end(key)
            while len(self._cache) > CACHE_ENTRIES:
                self._cache.popitem(last=False)
        return found

    def _search(self, provider: str, title: str) -> tuple[_Series, ...] | None:
        """Search *provider*'s series for *title*, fail-soft.

        Args:
            provider: ``tvdb`` or ``tmdb``.
            title: The title to search.

        Returns:
            Each series' id and titles as comparable words, or ``None`` when the provider
            is not registered or its call failed (an open circuit included).
        """
        try:
            client = self._providers.get(provider)
            if provider == "tvdb":
                results = cast("TVDBClient", client).search_series(title)
            else:
                results = cast("TMDBClient", client).search_tv(title, max_pages=1)
        except Exception as exc:  # noqa: BLE001 — any failure is « not read », never « no other series »
            log.warning("acquire.other_series.unread", provider=provider, title=title, error=str(exc))
            return None
        return tuple(
            (str(getattr(result, "provider_id", "")), tuple(tuple(title_words(name)) for name in _names(result)))
            for result in results
        )


__all__ = ["CACHE_ENTRIES", "CACHE_SECONDS", "FAILURE_SECONDS", "ProviderOtherSeries"]

"""The titles a metadata provider's search answers, one search per title, kept in a bounded cache.

Two questions are asked of the catalogue while a search's releases are judged: whether a release's title is
another series' own (``other_series.py``), and whether another film bears the wanted film's title
(``other_film.py``). Both compare whole titles word by word, and neither may cost a request per release.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire._filters import title_words
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

log = get_logger(__name__)

#: How long one title's catalogue answer is kept: a namesake does not appear within a day of its releases.
CACHE_SECONDS = 24 * 3600.0

#: How many titles' answers are kept; the oldest leaves first.
CACHE_ENTRIES = 512

#: How long a failed read is remembered, so one outage is not asked again for every release of a pass.
FAILURE_SECONDS = 300.0


class ProviderLookup(Protocol):
    """The metadata registry's by-name lookup (``ProviderRegistry.get``)."""

    def get(self, provider_name: str) -> object:
        """Return the named provider client.

        Args:
            provider_name: The provider's registry name.

        Returns:
            The provider client.
        """
        ...


@dataclass(frozen=True)
class CatalogueEntry:
    """One medium of a provider's answer.

    Attributes:
        provider_id: Its id at the provider.
        names: Every title it is known by, as comparable words.
        year: Its year, ``None`` when the provider names none.
    """

    provider_id: str
    names: tuple[tuple[str, ...], ...]
    year: int | None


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


class CatalogueTitles:
    """What providers answer to a title, from the cache or one search."""

    def __init__(self, search: Callable[[str, str], Iterable[object]], *, clock: Callable[[], float]) -> None:
        """Read through *search*.

        Args:
            search: ``(provider, title)`` → the provider's search results; it may raise.
            clock: A monotonic clock, for the cache's ages.
        """
        self._search = search
        self._clock = clock
        self._lock = threading.Lock()
        # (provider, title words) → (read at, what was found, or None for a failed read).
        self._cache: OrderedDict[tuple[str, tuple[str, ...]], tuple[float, tuple[CatalogueEntry, ...] | None]] = (
            OrderedDict()
        )

    def of(self, provider: str, title: str) -> tuple[CatalogueEntry, ...] | None:
        """Return what *provider* finds for *title*.

        Args:
            provider: The provider's registry name.
            title: The title to search; its comparable words are the cache's key.

        Returns:
            The media found, or ``None`` when the provider is not registered or its call failed (an open
            circuit included).
        """
        key = (provider, tuple(title_words(title)))
        now = self._clock()
        with self._lock:
            held = self._cache.get(key)
            if held is not None:
                read_at, found = held
                if now - read_at < (CACHE_SECONDS if found is not None else FAILURE_SECONDS):
                    self._cache.move_to_end(key)
                    return found
        found = self._read(provider, title)
        with self._lock:
            self._cache[key] = (now, found)
            self._cache.move_to_end(key)
            while len(self._cache) > CACHE_ENTRIES:
                self._cache.popitem(last=False)
        return found

    def _read(self, provider: str, title: str) -> tuple[CatalogueEntry, ...] | None:
        """Search *provider* for *title*, fail-soft.

        Args:
            provider: The provider's registry name.
            title: The title to search.

        Returns:
            The media found, or ``None`` when the provider could not be read.
        """
        try:
            results = self._search(provider, title)
        except Exception as exc:  # noqa: BLE001 — any failure is « not read », never « no other medium »
            log.warning("acquire.catalogue_titles.unread", provider=provider, title=title, error=str(exc))
            return None
        return tuple(
            CatalogueEntry(
                provider_id=str(getattr(result, "provider_id", "")),
                names=tuple(tuple(title_words(name)) for name in _names(result)),
                year=year if isinstance(year := getattr(result, "year", None), int) else None,
            )
            for result in results
        )


#: The clock both readers age their answers by.
monotonic = time.monotonic

__all__ = [
    "CACHE_ENTRIES",
    "CACHE_SECONDS",
    "FAILURE_SECONDS",
    "CatalogueEntry",
    "CatalogueTitles",
    "ProviderLookup",
    "monotonic",
]

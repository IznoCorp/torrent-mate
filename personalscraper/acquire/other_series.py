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

from collections.abc import Iterable
from typing import TYPE_CHECKING, cast

from personalscraper.acquire._catalogue_titles import (
    CACHE_ENTRIES,
    CACHE_SECONDS,
    FAILURE_SECONDS,
    CatalogueTitles,
    ProviderLookup,
    monotonic,
)
from personalscraper.acquire._filters import title_words

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.core.identity import MediaRef


class ProviderOtherSeries:
    """Answers « is this title another series' own » from the providers' series search."""

    def __init__(self, providers: ProviderLookup, *, clock: Callable[[], float] = monotonic) -> None:
        """Read through *providers*.

        Args:
            providers: The process's metadata registry.
            clock: A monotonic clock, for the cache's ages.
        """

        def search(provider: str, title: str) -> Iterable[object]:
            """Search a provider's series for a title.

            Args:
                provider: ``tvdb`` or ``tmdb``.
                title: The title to search.

            Returns:
                Its search results.
            """
            client = providers.get(provider)
            if provider == "tvdb":
                return cast("TVDBClient", client).search_series(title)
            return cast("TMDBClient", client).search_tv(title, max_pages=1)

        self._catalogue = CatalogueTitles(search, clock=clock)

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
            found = self._catalogue.of(provider, title)
            if found is None:
                unread = True
                continue
            exact = [entry.provider_id for entry in found if words in entry.names]
            if own_id in exact:
                # The follow itself is known by this title (an alias, a translation): its own release.
                return False
            other = other or bool(exact)
        # IN DOUBT THE RELEASE GOES THROUGH. A provider left unread may know the follow by this very title
        # (an alias, a translation): another series' exact title read on half the catalogue refuses nothing.
        if unread:
            return None
        return other


__all__ = ["CACHE_ENTRIES", "CACHE_SECONDS", "FAILURE_SECONDS", "ProviderOtherSeries"]

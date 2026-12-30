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

It also names the other shows of a followed show's very title (:meth:`ProviderOtherSeries.namesakes`), for one whose
title carries a year to be told from them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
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
from personalscraper.acquire._query import undated_title
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.core.identity import MediaRef

log = get_logger(__name__)

#: The year a provider adds to a show's title that others bear.
_YEAR = re.compile(r"(?:19|20)\d{2}")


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
        self._providers = providers
        self._clock = clock
        # (provider, show) → (read at, its seasons, or None for a failed read).
        self._seasons: dict[tuple[str, str], tuple[float, frozenset[int] | None]] = {}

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
        asked = _own_ids(media_ref)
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

    def namesakes(
        self, media_ref: MediaRef, titles: Sequence[str | None], season: int
    ) -> tuple[int | None, ...] | None:
        """Name the other shows of a followed show's title that hold a season, by their years.

        Args:
            media_ref: The followed show's provider ids.
            titles: Its known titles, empty entries ignored; the year one carries is no part of it.
            season: The season wanted: a show that never had it cannot be mistaken for the followed one.

        Returns:
            Their years, that of their title included, ``None`` for one the provider does not date; empty when there
            is none. ``None`` when no provider could be asked, or one could not be read.
        """
        years: list[int | None] = []
        asked = _own_ids(media_ref)
        for provider, own_id in asked:
            for title in dict.fromkeys(undated_title(one) for one in titles if one):
                words = tuple(title_words(title))
                found = self._catalogue.of(provider, title)
                if found is None:
                    return None
                for entry in found:
                    # « Doctor Who (2023) » bears « Doctor Who »: the year is the provider's, not the title's.
                    bears = [
                        name[len(words) :]
                        for name in entry.names
                        if name[: len(words)] == words and all(_YEAR.fullmatch(one) for one in name[len(words) :])
                    ]
                    if entry.provider_id == own_id or not bears:
                        continue
                    seasons = self._seasons_of(provider, entry.provider_id)
                    if seasons is None:
                        return None
                    # A show the provider lists no season of may hold any.
                    if not seasons or season in seasons:
                        # The one its title carries may not be the one it began (« The Killing (2011) », 2010).
                        years += [entry.year, *(int(year) for name in bears for year in name)]
        return tuple(dict.fromkeys(years)) if asked else None

    def _seasons_of(self, provider: str, show_id: str) -> frozenset[int] | None:
        """Read which seasons a show has, fail-soft, each answer kept as long as a title's.

        Args:
            provider: ``tvdb`` or ``tmdb``.
            show_id: The show's id there.

        Returns:
            Their numbers; ``None`` when the provider could not be read.
        """
        key = (provider, show_id)
        now = self._clock()
        held = self._seasons.get(key)
        if held is not None and now - held[0] < (CACHE_SECONDS if held[1] is not None else FAILURE_SECONDS):
            return held[1]
        seasons: frozenset[int] | None = None
        try:
            client = self._providers.get(provider)
            details = (
                cast("TVDBClient", client).get_series(int(show_id))
                if provider == "tvdb"
                else cast("TMDBClient", client).get_tv(show_id)
            )
            seasons = frozenset(one.season_number for one in details.seasons)
        except Exception as exc:  # noqa: BLE001 — any failure is « not read », never « it has no such season »
            log.warning("acquire.namesakes.unread", provider=provider, show_id=show_id, error=str(exc))
        if len(self._seasons) >= CACHE_ENTRIES:
            self._seasons.clear()
        self._seasons[key] = (now, seasons)
        return seasons


def _own_ids(media_ref: MediaRef) -> list[tuple[str, str]]:
    """List the providers a followed show is asked of, with its id there.

    Args:
        media_ref: Its provider ids.

    Returns:
        ``(provider, id)`` pairs, TVDB first.
    """
    own = (("tvdb", media_ref.tvdb_id), ("tmdb", media_ref.tmdb_id))
    return [(provider, str(one)) for provider, one in own if one is not None]


__all__ = ["CACHE_ENTRIES", "CACHE_SECONDS", "FAILURE_SECONDS", "ProviderOtherSeries"]

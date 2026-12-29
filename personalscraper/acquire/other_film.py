"""Whether the catalogue knows another film of the wanted film's very title.

``Mulan.MULTi.1080p`` names the film of 1998 as well as the one of 2020: the name states no year, and no word of it
tells them apart. Where TMDB knows another film of that title, the engine never takes such a release by itself
(``RefusalCause.YEAR``); a person still can, from the list the search keeps.

The reader asks TMDB by the film's titles, at most :data:`_TITLES_ASKED` searches of one page each, kept a day by
:class:`~personalscraper.acquire._catalogue_titles.CatalogueTitles`. It is asked only when no release found states
a year, so most searches cost nothing. It also says whether a release's longer title is another film's
(:meth:`ProviderOtherFilm.names_another`).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, cast

from personalscraper.acquire._catalogue_titles import CatalogueTitles, ProviderLookup, monotonic
from personalscraper.acquire._filters import title_words

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.core.identity import MediaRef

#: The display title and the original one.
_TITLES_ASKED = 2


class ProviderOtherFilm:
    """Answers « does another film bear this title » from TMDB's film search."""

    def __init__(self, providers: ProviderLookup, *, clock: Callable[[], float] = monotonic) -> None:
        """Read through *providers*.

        Args:
            providers: The process's metadata registry.
            clock: A monotonic clock, for the cache's ages.
        """

        def search(provider: str, title: str) -> Iterable[object]:
            """Search a provider's films, one page: a namesake is among the closest titles.

            Args:
                provider: The provider's registry name.
                title: The title to search.

            Returns:
                Its search results.
            """
            return cast("TMDBClient", providers.get(provider)).search_movie(title, max_pages=1)

        self._catalogue = CatalogueTitles(search, clock=clock)

    def __call__(self, media_ref: MediaRef, titles: Sequence[str | None], year: int | None) -> bool | None:
        """Tell whether another film than the wanted one bears one of its titles, word for word.

        Args:
            media_ref: The wanted film's provider ids.
            titles: Its known titles, empty entries ignored.
            year: Its year, which stands in for a TMDB id it does not hold; ``None`` when unknown.

        Returns:
            ``True`` when TMDB knows such a film; ``False`` when it was read and knows none; ``None`` when it
            could not be read.
        """
        own = None if media_ref.tmdb_id is None else str(media_ref.tmdb_id)
        unread = False
        for title in list(dict.fromkeys(one for one in titles if one))[:_TITLES_ASKED]:
            words = tuple(title_words(title))
            found = self._catalogue.of("tmdb", title)
            if found is None:
                unread = True
                continue
            for entry in found:
                if words not in entry.names:
                    continue
                if own is not None:
                    another = entry.provider_id != own
                else:
                    # The film's own entry cannot be told by its id: only another year is another film.
                    another = year is not None and entry.year is not None and abs(entry.year - year) > 1
                if another:
                    return True
        return None if unread else False

    def names_another(self, media_ref: MediaRef, title: str) -> bool | None:
        """Tell whether a release's title is another film's own.

        A release may add words to the wanted film's title: a part's name (``Dune.Premiere.Partie.2021``), or
        what makes it another film of the same year (``L.Odyssee.de.Celeste.2026`` for « L'Odyssée »). The
        spelling cannot tell, the catalogue can, as :mod:`~personalscraper.acquire.other_series` does for shows.

        Args:
            media_ref: The wanted film's provider ids.
            title: The release's parsed title.

        Returns:
            ``True`` when TMDB knows a film of exactly that title under another id, and not the wanted one by it;
            ``False`` when it was read and says otherwise; ``None`` when it could not be read or the wanted film
            holds no TMDB id.
        """
        words = tuple(title_words(title))
        if media_ref.tmdb_id is None or not words:
            return None
        found = self._catalogue.of("tmdb", title)
        if found is None:
            return None
        exact = {entry.provider_id for entry in found if words in entry.names}
        return bool(exact) and str(media_ref.tmdb_id) not in exact


__all__ = ["ProviderOtherFilm"]

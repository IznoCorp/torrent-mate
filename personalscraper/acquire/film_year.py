"""A followed film's year, read from the metadata provider when its follow holds none (row 851).

The year is the identity filter's discriminator between a sequel and its first film
(:func:`~personalscraper.acquire._filters.filter_to_movie`): a film searched without one
is judged by its title alone. A follow created with no year therefore has it read, once,
at the moment its search would start, and stored. A read that fails is not an answer: the
film is not searched until a later read succeeds (:class:`FilmYearUnresolved`); a provider
that answers with no year lets the search run under the word-for-word title rule.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast

from personalscraper.core._contracts import ApiError
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.core.identity import MediaRef

log = get_logger(__name__)


class FilmYearUnresolved(Exception):
    """The provider could not be read for a film's year: the film is not searched on this pass."""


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


#: The HTTP status of an id TMDB does not know.
_NOT_FOUND = 404


def tmdb_film_year(providers: _ProviderLookup) -> Callable[[MediaRef], int | None]:
    """Build the reader of a film's year from TMDB, by the film's own TMDB id.

    Args:
        providers: The process's metadata registry.

    Returns:
        A reader that returns the film's year, or ``None`` when TMDB answers with no
        year, does not know the id (a 404) or the film has no TMDB id (nothing to read
        it by), and raises
        :class:`FilmYearUnresolved` when TMDB is not registered or its call fails
        (an open circuit included).
    """

    def read(media_ref: MediaRef) -> int | None:
        """Read one film's year.

        Args:
            media_ref: The follow's provider ids.

        Returns:
            The year, or ``None`` when TMDB has none, does not know the id, or the film
            has no TMDB id.

        Raises:
            FilmYearUnresolved: When TMDB could not be read.
        """
        if media_ref.tmdb_id is None:
            return None
        try:
            details = cast("TMDBClient", providers.get("tmdb")).get_movie(media_ref.tmdb_id)
        except ApiError as exc:
            if exc.http_status != _NOT_FOUND:
                log.warning("acquire.film_year.unresolved", tmdb_id=media_ref.tmdb_id, error=str(exc))
                raise FilmYearUnresolved(str(exc)) from exc
            # TMDB answered: it does not know this id, and asking again will not change that. Reading it as
            # « not read » would park the follow on search_api_error for ever; the search runs instead under
            # the word-for-word rule of a film with no year (row 861). A 401, a 503 stay unresolved.
            log.info("acquire.film_year.unknown_id", tmdb_id=media_ref.tmdb_id)
            return None
        except Exception as exc:  # noqa: BLE001 — any failure is « not read », never « no year »
            log.warning("acquire.film_year.unresolved", tmdb_id=media_ref.tmdb_id, error=str(exc))
            raise FilmYearUnresolved(str(exc)) from exc
        year = getattr(details, "year", None)
        return year if isinstance(year, int) else None

    return read


__all__ = ["FilmYearUnresolved", "tmdb_film_year"]

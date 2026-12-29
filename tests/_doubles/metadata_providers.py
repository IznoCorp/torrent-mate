"""Metadata providers that answer without being called: neither knows any medium."""

from __future__ import annotations

from personalscraper.api._contracts import ApiError

__all__ = ["ProvidersThatKnowNothing"]


class _KnowsNothing:
    """TMDB and TVDB as they answer about a medium neither knows: no result to a search, « not found » to an id."""

    def _none(self, *_args: object, **_kwargs: object) -> list[object]:
        return []

    def _not_found(self, *_args: object, **_kwargs: object) -> object:
        raise ApiError(provider="test", http_status=404, message="not found")

    search_movie = search_tv = search_series = _none
    get_movie = get_tv = get_series = _not_found


class ProvidersThatKnowNothing:
    """The metadata providers of the process, both of them knowing nothing."""

    def get(self, _provider: str) -> _KnowsNothing:
        """Return a provider's client.

        Returns:
            It.
        """
        return _KnowsNothing()

    def close(self) -> None:
        """Hold nothing to close."""

"""``Refusals``: whether an account refused a title, by any id each of the two is known by."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.provider_title import title_words
from personalscraper.app.acquisition.suggestions import rejection_keys

if TYPE_CHECKING:
    from personalscraper.acquire.provider_title import ProviderTitle
    from personalscraper.app.acquisition.suggestions import SuggestionKey

__all__ = ["Refusals"]

#: The providers whose ids are numbers, in the order two titles are told apart by.
_NUMBERED_BY: Final = ("tmdb", "tvdb", "imdb")


class Refusals:
    """The titles an account refused, looked up by any id each is known by."""

    def __init__(self, refusals: Sequence[tuple[SuggestionKey, ...]]) -> None:
        """Index them.

        Args:
            refusals: The keys of each refused title, the one it was refused under first.
        """
        self._by_key: dict[SuggestionKey, list[tuple[SuggestionKey, ...]]] = {}
        for one in refusals:
            for key in one:
                self._by_key.setdefault(key, []).append(one)

    def of(self, title: ProviderTitle) -> list[SuggestionKey]:
        """Find the refusals of a title.

        AN ID THAT DIFFERS SETTLES IT: two shows of one name share a slug, and refusing one refuses not the other.
        The slug Trakt makes of a title speaks only for a refusal no other id is known of.

        Args:
            title: The title.

        Returns:
            What each was refused under; empty when it is not refused.
        """
        if not self._by_key:
            return []
        ids = {provider: one for provider, one, _kind in rejection_keys(title.ref, title.kind)}
        found: dict[SuggestionKey, None] = {}
        for key in (*rejection_keys(title.ref, title.kind), *_slugs(title)):
            for refusal in self._by_key.get(key, ()):
                known = {provider: one for provider, one, _kind in refusal if provider in _NUMBERED_BY}
                shared = next((provider for provider in _NUMBERED_BY if provider in known and provider in ids), None)
                if ids[shared] == known[shared] if shared is not None else not known:
                    found[refusal[0]] = None
        return list(found)


def _slugs(title: ProviderTitle) -> list[SuggestionKey]:
    """Name a title by the slugs Trakt makes of its titles.

    Args:
        title: The title.

    Returns:
        The keys a card refused before its other ids were kept beside it may be known by. Each says the year: a slug
        without one is any title of that name.
    """
    slugs = {"-".join(title_words(name)) for name in (title.title, title.original_title)} - {""}
    if title.year is None:
        return []
    return [("trakt", f"{slug}-{title.year}", title.kind) for slug in sorted(slugs)]

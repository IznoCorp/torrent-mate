"""The titles popular now, taken into the suggestions deck where the personal ones leave a kind short.

The deck holds what the titles held or followed recommend. Where that leaves a reader fewer films, or fewer shows,
than a floor, what is popular at TMDB completes that kind, after the personal ones and never in their place. The
deck is every account's: a kind is short when ANY account would be left short of it.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Final, Protocol

from personalscraper.acquire.domain import FollowKind, SuggestionReason, SuggestionRow
from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import Recommendation

#: The reason a card of this module carries.
POPULAR: Final[SuggestionReason] = "popular_now"

#: What such a card holds in place of a seed: no title brought it.
POPULAR_SEED: Final[str] = "popular"

#: The cards of each kind a reader must be left with: three hands of twenty of one kind, six of both, for a
#: reader asking for other suggestions.
POPULAR_FLOOR: Final[int] = 60

#: The pages of twenty titles one run reads of each kind, at the most.
MAX_PAGES: Final[int] = 5

#: A title's key in a rejection: ``(provider, id, kind)``.
type RejectedKey = tuple[str, str, str]


class PopularReader(Protocol):
    """A source that says what is popular now (TMDB)."""

    provider_name: str

    def get_popular(self, media_type: MediaType, page: int) -> list[Recommendation]:
        """Read one page of the titles popular now.

        Args:
            media_type: Films or shows.
            page: The page, from 1.

        Returns:
            The titles, the most popular first; empty past the last page.
        """
        ...


def row_tokens(row: SuggestionRow) -> set[tuple[str, ...]]:
    """Return the tokens by which a card is recognised as a title held or followed.

    TMDB and TVDB number films and shows apart, so their ids are tokens within a kind; an IMDb id numbers both.

    Args:
        row: The card.

    Returns:
        One token per id it carries.
    """
    ids = {**row.external_ids, row.provider: row.provider_id}
    tokens: set[tuple[str, ...]] = {(row.kind, name, ids[name]) for name in ("tmdb", "tvdb") if name in ids}
    imdb = ids.get("imdb") or (row.provider_id if row.provider_id.startswith("tt") else None)
    if imdb is not None:
        tokens.add(("imdb", imdb))
    return tokens


def is_short(
    rows: Sequence[SuggestionRow],
    kind: FollowKind,
    standing: Collection[tuple[str, ...]],
    rejected: Sequence[Collection[RejectedKey]],
    floor: int,
) -> bool:
    """Say whether an account would be left with fewer than ``floor`` cards of one kind.

    Args:
        rows: The cards counted.
        kind: The kind.
        standing: The tokens of the titles held or followed, which no account is offered.
        rejected: Each account's rejections; none counts as one account that rejected nothing.
        floor: The fewest cards.

    Returns:
        ``True`` when one account is left short.
    """
    offered = [
        {(row.provider, row.provider_id, kind), *((name, one, kind) for name, one in row.external_ids.items())}
        for row in rows
        if row.kind == kind and row_tokens(row).isdisjoint(standing)
    ]
    return any(sum(keys.isdisjoint(refused) for keys in offered) < floor for refused in rejected or [()])

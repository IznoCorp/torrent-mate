"""The order the deck is read in: films and shows in turn, each kind's cards from most to least the reader's own.

Those from what the reader watched come first, then those from what is held or followed, then the popular ones.

What was never shown comes whole before what was, whatever its kind.

What the account asked to see others than stands behind what it was not shown, the longest ago first.

A reader's place is kept per kind, as the key of the last card of that kind it was served, and whose turn it is:
a card left out or added between two pages moves no other.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from personalscraper.acquire.domain import FollowKind, SuggestionRow

#: The width of one tier: a card of what the reader watched stands in the first, by its rank; a held or followed
#: title's in the second, by its key; a popular one's in the third.
_TIER: Final[int] = 1 << 40

#: A card shown in a later round stands behind every card of an earlier one, and of none.
_ROUND: Final[int] = 1 << 42

#: How a cursor names the deck's place: the films' key, the shows' key, the kind of the last card.
_MARK: Final[str] = "d"


def _place(row: SuggestionRow, seen: Mapping[tuple[str, str, str], int]) -> int:
    """Return a card's place among its kind: by the round it was shown in, then its tier, then rank or key."""
    assert row.id is not None  # read from the store
    shown = seen.get((row.provider, row.provider_id, row.kind), 0) * _ROUND
    if row.rank is not None:
        return shown + row.rank + 1
    return shown + (2 if row.reason == "popular_now" else 1) * _TIER + row.id


def in_turn(
    rows: Sequence[SuggestionRow], cursor: str | None, seen: Mapping[tuple[str, str, str], int]
) -> list[tuple[SuggestionRow, str]]:
    """Lay the deck's cards past a place, a film and a show in turn while both are left.

    Args:
        rows: The cards the reader may be served.
        cursor: The place to continue past, ``None`` for the head. A place in a deck since replaced is the head.
        seen: The round each title was shown to the reader in; one never shown is absent.

    Returns:
        The cards, each with the key its cursor continues past.
    """
    movies, shows, last = 0, 0, ""
    if cursor is not None:
        first, second, last = cursor.removeprefix(_MARK).split("-")
        oldest = min((row.id for row in rows if row.id is not None and row.rank is None), default=0)
        # A RANK OUTLIVES THE DECK'S REBUILD; a key of a deck since replaced does not.
        movies, shows = (
            one if one % _ROUND < _TIER or one % _TIER >= oldest else 0 for one in (int(first), int(second))
        )
    places = {"movie": movies, "show": shows}

    def place(row: SuggestionRow) -> int:
        return _place(row, seen)

    queues: dict[str, list[SuggestionRow]] = {
        letter: sorted((r for r in rows if r.kind == kind and _place(r, seen) > places[kind]), key=place)
        for letter, kind in (("m", "movie"), ("s", "show"))
    }
    if not last:
        heads = [queue[0] for queue in queues.values() if queue]
        last = "s" if heads and min(heads, key=place).kind == "movie" else "m"
    laid: list[tuple[SuggestionRow, str]] = []
    while queues["m"] or queues["s"]:
        # ONLY THE EARLIEST ROUND TAKES TURNS: a kind whose unseen are spent waits for the other's.
        rounds = {letter: place(queue[0]) // _ROUND for letter, queue in queues.items() if queue}
        due = [letter for letter, shown in rounds.items() if shown == min(rounds.values())]
        turn = "s" if last == "m" else "m"
        last = turn if turn in due else due[0]
        row = queues[last].pop(0)
        kind: FollowKind = row.kind
        places[kind] = place(row)
        laid.append((row, f"{_MARK}{places['movie']}-{places['show']}-{last}"))
    return laid

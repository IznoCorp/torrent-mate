"""The order the deck is read in: films and shows in turn, each kind's personal cards before its popular ones.

What was never shown comes whole before what was, whatever its kind.

What the account asked to see others than stands behind what it was not shown, the longest ago first. The
watchlist's cards lead the deck's among the ones not shown, and again among the ones shown.

A reader's place is kept per kind, as the key of the last card of that kind it was served, and whose turn it is:
a card left out or added between two pages moves no other.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from personalscraper.acquire.domain import FollowKind, SuggestionRow

#: A popular card's key stands above every personal one's.
_POPULAR_TIER: Final[int] = 1 << 40

#: A card shown in a later round stands behind every card of an earlier one, and of none.
_ROUND: Final[int] = 1 << 41

#: How a cursor names the deck's place: the films' key, the shows' key, the kind of the last card.
_MARK: Final[str] = "d"


def _place(row: SuggestionRow, seen: Mapping[tuple[str, str, str], int]) -> int:
    """Return a card's place among its kind: by the round it was shown in, then personal before popular, then key."""
    assert row.id is not None  # read from the store
    tier = _POPULAR_TIER if row.reason == "popular_now" else 0
    return seen.get((row.provider, row.provider_id, row.kind), 0) * _ROUND + tier + row.id


def watched_place(row: SuggestionRow, seen: Mapping[tuple[str, str, str], int]) -> int:
    """Return a watchlist card's place: by the round it was shown in, then the watchlist's own order."""
    assert row.id is not None  # read from the store
    return seen.get((row.provider, row.provider_id, row.kind), 0) * _ROUND + row.id


def was_shown(place: int) -> bool:
    """Whether a place, of the deck or of the watchlist, is a card's the account was shown."""
    return place >= _ROUND


def cursor_was_shown(cursor: str) -> bool:
    """Whether the deck's cursor stands past a card the account was shown."""
    movies, shows, last = cursor.removeprefix(_MARK).split("-")
    return was_shown(int(movies if last == "m" else shows))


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
        oldest = min((row.id for row in rows if row.id is not None), default=0)
        movies, shows = (one if one % _POPULAR_TIER >= oldest else 0 for one in (int(first), int(second)))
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

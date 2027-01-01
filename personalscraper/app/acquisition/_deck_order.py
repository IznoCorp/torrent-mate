"""The order the deck is read in: films and shows in turn, each kind's personal cards before its popular ones.

A reader's place is kept per kind, as the key of the last card of that kind it was served, and whose turn it is:
a card left out or added between two pages moves no other.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from personalscraper.acquire.domain import FollowKind, SuggestionRow

#: A popular card's key stands above every personal one's.
_POPULAR_TIER: Final[int] = 1 << 40

#: How a cursor names the deck's place: the films' key, the shows' key, the kind of the last card.
_MARK: Final[str] = "d"


def _place(row: SuggestionRow) -> int:
    """Return a card's place among its kind: its key, above all personal ones when it is popular."""
    assert row.id is not None  # read from the store
    return (_POPULAR_TIER if row.reason == "popular_now" else 0) + row.id


def in_turn(rows: Sequence[SuggestionRow], cursor: str | None) -> list[tuple[SuggestionRow, str]]:
    """Lay the deck's cards past a place, a film and a show in turn while both are left.

    Args:
        rows: The cards the reader may be served.
        cursor: The place to continue past, ``None`` for the head. A place in a deck since replaced is the head.

    Returns:
        The cards, each with the key its cursor continues past.
    """
    movies, shows, last = 0, 0, ""
    if cursor is not None:
        first, second, last = cursor.removeprefix(_MARK).split("-")
        oldest = min((row.id for row in rows if row.id is not None), default=0)
        movies, shows = (one if one % _POPULAR_TIER >= oldest else 0 for one in (int(first), int(second)))
    places = {"movie": movies, "show": shows}
    queues: dict[str, list[SuggestionRow]] = {
        letter: sorted((r for r in rows if r.kind == kind and _place(r) > places[kind]), key=_place)
        for letter, kind in (("m", "movie"), ("s", "show"))
    }
    if not last:
        heads = [queue[0] for queue in queues.values() if queue]
        last = "s" if heads and min(heads, key=_place).kind == "movie" else "m"
    laid: list[tuple[SuggestionRow, str]] = []
    while queues["m"] or queues["s"]:
        turn = "s" if last == "m" else "m"
        last = turn if queues[turn] else last
        row = queues[last].pop(0)
        kind: FollowKind = row.kind
        places[kind] = _place(row)
        laid.append((row, f"{_MARK}{places['movie']}-{places['show']}-{last}"))
    return laid

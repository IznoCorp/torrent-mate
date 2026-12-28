"""The seasons whose remembered episode count is not the number of their episode rows, named and corrected.

``season.episode_count`` is held equal to the rows by the triggers of the index's baseline; a write that goes round
them leaves it wrong. Every correction goes through here, so each one says which season it was.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from personalscraper.logger import get_logger

log = get_logger("indexer.season_counts")

_ROWS = "(SELECT COUNT(*) FROM episode WHERE episode.season_id = season.id)"


@dataclass(frozen=True)
class WrongSeasonCount:
    """One season whose count is not its rows'.

    Attributes:
        title: Its show, as the index titles it.
        season: Its number.
        old_count: The count the index remembers.
        actual_count: The episode rows it holds.
    """

    title: str
    season: int
    old_count: int
    actual_count: int


def wrong_season_counts(
    conn: sqlite3.Connection, *, only: str = "", params: Sequence[object] = (), correct: bool
) -> list[WrongSeasonCount]:
    """Name the seasons whose count is wrong, and correct them when asked. Each one is logged.

    A caller that corrects holds the write transaction, so what is named is what is corrected.

    Args:
        conn: The index.
        only: A further condition on ``season``, written ``AND …``; every season without one.
        params: What its placeholders bind.
        correct: Whether the counts are corrected, rather than only read.

    Returns:
        The seasons, by title and number, with the counts as they were.
    """
    where = f"WHERE season.episode_count != {_ROWS} {only}"
    found = [
        WrongSeasonCount(title=str(title), season=int(number), old_count=int(old), actual_count=int(actual))
        for title, number, old, actual in conn.execute(
            f"SELECT media_item.title, season.number, season.episode_count, {_ROWS} FROM season"  # noqa: S608 — fixed text, values bound
            f" JOIN media_item ON media_item.id = season.item_id {where} ORDER BY media_item.title, season.number",
            params,
        )
    ]
    if correct and found:
        conn.execute(f"UPDATE season SET episode_count = {_ROWS} {where}", params)  # noqa: S608 — fixed text, values bound
    for one in found:
        log.info("season_count_wrong", corrected=correct, **asdict(one))
    return found

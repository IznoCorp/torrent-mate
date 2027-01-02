"""``rows_at_once``: a long read handed over in one piece.

SQLite is stepped with the interpreter's lock let go and taken back around EVERY row. Alone, that costs nothing. When
a page asks several long reads together, each row of one is a change of thread for the others: reads of 60 ms each
took 5 s. Gathered by SQLite, the rows cross once.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

__all__ = ["rows_at_once"]


def rows_at_once(conn: sqlite3.Connection, sql: str, parameters: Sequence[Any] = (), *, width: int) -> list[list[Any]]:
    """Read every row of a query in one step.

    Args:
        conn: The open connection.
        sql: The query: numbers, texts and NULL, never a BLOB.
        parameters: What it is bound to.
        width: How many columns it has.

    Returns:
        Its rows, IN NO SURE ORDER, whatever the query asks: the reader sorts them.
    """
    columns = ", ".join(f"c{number}" for number in range(width))
    gathered = f"WITH asked({columns}) AS ({sql}) SELECT json_group_array(json_array({columns})) FROM asked"  # noqa: S608
    rows: list[list[Any]] = json.loads(conn.execute(gathered, parameters).fetchone()[0])
    return rows

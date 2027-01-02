"""``rows_at_once``: a long read handed over in one piece.

SQLite is stepped with the interpreter's lock let go and taken back around EVERY row. Alone, that costs nothing. When
a page asks several long reads together, each row of one is a change of thread for the others: reads of 60 ms each
took 5 s. Gathered by SQLite, the rows cross once.

FOR A LONG READ WHOSE EVERY ROW IS USED, asked for by name: any other read stays a cursor. All its rows are in memory at
once, and none is given before the last is read.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

__all__ = ["rows_at_once"]


def _refuse(decimal: str) -> Any:
    """Refuse a decimal.

    Args:
        decimal: It, as SQLite wrote it.

    Raises:
        TypeError: Always.
    """
    raise TypeError(f"rows_at_once: {decimal} is a decimal, which SQLite's JSON rounds")


def rows_at_once(conn: sqlite3.Connection, sql: str, parameters: Sequence[Any] = (), *, width: int) -> list[list[Any]]:
    """Read every row of a query in one step.

    Args:
        conn: The open connection.
        sql: The query: whole numbers, texts and NULL. Never an instant: SQLite's JSON keeps fifteen digits of it.
        parameters: What it is bound to.
        width: How many columns it has.

    Returns:
        Its rows, IN NO SURE ORDER, whatever the query asks: the reader sorts them.

    Raises:
        TypeError: When a value is a decimal.
        sqlite3.Error: What the query raises, a BLOB's included.
    """
    columns = ", ".join(f"c{number}" for number in range(width))
    gathered = f"WITH asked({columns}) AS ({sql}) SELECT json_group_array(json_array({columns})) FROM asked"  # noqa: S608
    rows: list[list[Any]] = json.loads(conn.execute(gathered, parameters).fetchone()[0], parse_float=_refuse)
    return rows

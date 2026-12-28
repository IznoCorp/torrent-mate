"""Reads one ``scan_run`` row back, for the tests of what a scan recorded."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace


def scan_run(connection: sqlite3.Connection, run_id: int) -> SimpleNamespace:
    """The row of one scan, its columns as attributes.

    Args:
        connection: The open library database.
        run_id: The scan's id.

    Returns:
        The row.
    """
    cursor = connection.execute("SELECT * FROM scan_run WHERE id = ?", (run_id,))
    names = [column[0] for column in cursor.description]
    return SimpleNamespace(**dict(zip(names, tuple(cursor.fetchone()), strict=True)))

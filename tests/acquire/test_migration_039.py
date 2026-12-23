"""Migration 039 of ``acquire.db``: ``tracker_health.stats_refusal`` (row 535).

A tracker whose account read is refused for want of a right (c411's key without ``profile:read``) used to leave no
trace: the card said « Ratio inconnu » and never why. 039 adds the column the stats poll writes the outcome of its
last account read in. A store at 038 (dev's, preprod's) takes it with its rows untouched.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations


def _shipped_upto(number: int, where: Path) -> Path:
    """Copy the shipped scripts numbered up to *number* into *where*.

    Args:
        number: The last script to keep.
        where: A directory that does not exist yet.

    Returns:
        *where*.
    """
    where.mkdir()
    for script in sorted(Path(_MIGRATIONS_DIR).glob("*.sql")):
        if int(script.name.split("_", 1)[0]) <= number:
            shutil.copy(script, where / script.name)
    return where


def test_a_store_at_038_takes_039_and_keeps_its_health_rows(tmp_path: Path) -> None:
    """The column is added empty: a row written before it reads as « no refusal recorded », the rest unchanged."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(38, tmp_path / "at38"))
    conn.execute(
        "INSERT INTO tracker_health (tracker, reachable, last_ok_at, failure_kind, updated_at)"
        " VALUES ('c411', 1, 100, 'api', 101)"
    )
    before = conn.execute("SELECT * FROM tracker_health").fetchall()

    apply_migrations(conn, _shipped_upto(39, tmp_path / "at39"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 39
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 39").fetchone() is not None
    columns = [row[1] for row in conn.execute("PRAGMA table_info(tracker_health)")]
    assert columns[-1] == "stats_refusal"
    after = conn.execute("SELECT * FROM tracker_health").fetchall()
    assert [row[:-1] for row in after] == before
    assert [row[-1] for row in after] == [None]

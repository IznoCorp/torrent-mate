"""Migration 047 of ``acquire.db``: a wanted row's outage streak and whether the reprise carried it.

A store at 046 takes both columns with its rows kept: every streak starts at zero, and the rows that name no
trigger (the reprise's, v1 always names one) read as carried.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations

#: The last version before 047 the shipped chain holds.
_BEFORE = 46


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


def test_a_store_before_047_takes_it_and_marks_the_rows_the_reprise_wrote(tmp_path: Path) -> None:
    """Rows are kept; the one with no trigger is carried, the one v1 wrote is not, no streak is invented."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(_BEFORE, tmp_path / "before"))
    conn.execute(
        "INSERT INTO followed_series (id, media_ref_json, title, added_at) VALUES (1, '{\"tvdb_id\": 99}', 'Show', 1)"
    )
    for episode, trigger in ((1, None), (2, "automatic")):
        conn.execute(
            "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, status, enqueued_at, trigger) "
            "VALUES (1, '{\"tvdb_id\": 99}', 'episode', 1, ?, 'done', 1, ?)",
            (episode, trigger),
        )

    apply_migrations(conn, _shipped_upto(47, tmp_path / "at47"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 47
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 47").fetchone() is not None
    assert conn.execute("SELECT episode, carried, outage_streak FROM wanted ORDER BY episode").fetchall() == [
        (1, 1, 0),
        (2, 0, 0),
    ]

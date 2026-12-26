"""Migration 049 of ``acquire.db``: a stored candidate keeps whether its release is freeleech.

The search pass dropped the fact the tracker client read, so the release picker could not say it and
nothing could tell a free release from a counted one after the search. 049 adds a nullable
``wanted_candidate.freeleech``: 1 free, 0 counted, NULL when the tracker did not say — and on every row
stored before it, whose fact was never kept.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations
from personalscraper.core.sqlite._migrate import _migration_version

_FOLLOW = (
    "INSERT INTO followed_series (media_ref_json, title, active, added_at, kind) VALUES ('{}', 'Silo', 1, 10, 'show')"
)
_WANTED = (
    "INSERT INTO wanted (media_ref_json, kind, status, enqueued_at, followed_id)"
    " VALUES ('{}', 'movie', 'pending', 1, ?)"
)
_CANDIDATE = (
    "INSERT INTO wanted_candidate"
    " (wanted_id, rank, provider, title, size_bytes, seeders, score, searched_at{column})"
    " VALUES (?, ?, 'c411', 'Silo.1080p', 1, 1, 1, 1{value})"
)


def _scripts_before_049(where: Path) -> Path:
    """Copy the shipped scripts numbered under 049 into *where*.

    Args:
        where: A directory that does not exist yet.

    Returns:
        *where*, holding the chain a store at 048 was built by.
    """
    where.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if _migration_version(script) < 49:
            shutil.copy(script, where / script.name)
    return where


def test_a_store_at_048_gains_a_null_freeleech_on_its_candidates(tmp_path: Path) -> None:
    """A candidate stored before 049 reads NULL (not said), and a new one keeps 1 or 0."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    apply_migrations(conn, _scripts_before_049(tmp_path / "before"))
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 48
    follow = conn.execute(_FOLLOW).lastrowid
    wanted = conn.execute(_WANTED, (follow,)).lastrowid
    conn.execute(_CANDIDATE.format(column="", value=""), (wanted, 1))

    apply_migrations(conn, _MIGRATIONS_DIR)

    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 49
    conn.execute(_CANDIDATE.format(column=", freeleech", value=", 1"), (wanted, 2))
    conn.execute(_CANDIDATE.format(column=", freeleech", value=", 0"), (wanted, 3))
    kept = conn.execute("SELECT freeleech FROM wanted_candidate WHERE wanted_id = ? ORDER BY rank", (wanted,))
    assert [row[0] for row in kept] == [None, 1, 0]
    conn.close()

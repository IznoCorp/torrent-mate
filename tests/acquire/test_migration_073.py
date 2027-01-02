"""Migration 073: a requester may ask for every resolution, and the asks already there are kept."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import personalscraper.acquire.migrations as migrations
from personalscraper.core.sqlite import apply_migrations

MIGRATIONS_DIR = Path(migrations.__file__).parent


def test_the_asks_are_kept_and_every_resolution_may_be_asked(tmp_path: Path) -> None:
    """Before, 0 was refused; after, it is held, a resolution nobody offers still is not, and no ask is lost."""
    before = tmp_path / "before"
    before.mkdir()
    for script in MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name[:3]) < 73:
            (before / script.name).write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, before)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "INSERT INTO followed_series (id, media_ref_json, title, active, added_at, kind) "
        "VALUES (1, '{\"tvdb_id\": 1}', 'A show', 1, 10, 'show')"
    )
    asks = [(1, "one", "follow", None, 0, 10), (1, "two", "request", 1080, 1, 20)]
    columns = "followed_id, account_id, via, floor, paused, since"
    insert = f"INSERT INTO acquisition_requester ({columns}) VALUES (?,?,?,?,?,?)"
    conn.executemany(insert, asks)
    every = (1, "three", "follow", 0, 0, 30)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, every)

    apply_migrations(conn, MIGRATIONS_DIR)

    held = f"SELECT {columns} FROM acquisition_requester ORDER BY since"
    assert conn.execute(held).fetchall() == asks
    conn.execute(insert, every)
    assert conn.execute(held).fetchall() == [*asks, every]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, (1, "four", "follow", 480, 0, 40))
    # THE FOLLOW STILL TAKES ITS ASKS WITH IT.
    conn.execute("DELETE FROM followed_series WHERE id = 1")
    assert conn.execute(held).fetchall() == []

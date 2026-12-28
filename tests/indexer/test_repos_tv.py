"""Repo-specific tests for tv_repo: the season upsert and its trigger."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Literal

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import item_repo, tv_repo
from personalscraper.indexer.schema import MediaItemRow, SeasonRow

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB seeded with the full migration chain.

    Returns:
        An open :class:`sqlite3.Connection` with the full schema applied.
    """
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    return c


def _insert_item(c: sqlite3.Connection, kind: Literal["movie", "show"]) -> int:
    """Insert a media_item with the given kind and return its id.

    Args:
        c: Open SQLite connection.
        kind: ``'show'`` or ``'movie'``.

    Returns:
        The rowid of the inserted media item.
    """
    now = int(time.time())
    return item_repo.insert(
        c,
        MediaItemRow(
            id=0,
            kind=kind,
            title="Test Title",
            title_sort="Test Title",
            original_title=None,
            year=2024,
            category_id="tv_shows" if kind == "show" else "movies",
            external_ids_json="{}",
            ratings_json=None,
            canonical_provider=None,
            nfo_status=None,
            artwork_json=None,
            date_created=now,
            date_modified=now,
            date_metadata_refreshed=None,
            is_locked=0,
            preferred_lang="en",
        ),
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_trg_season_requires_show_rejects_movie_parent(conn: sqlite3.Connection) -> None:
    """trg_season_requires_show fires and raises IntegrityError when parent kind='movie'."""
    movie_id = _insert_item(conn, "movie")
    season_row = SeasonRow(id=0, item_id=movie_id, number=1, episode_count=0, has_poster=0, episodes_with_nfo=0)

    with pytest.raises(sqlite3.IntegrityError):
        tv_repo.upsert_season(conn, season_row)


def test_upsert_season_writes_then_refreshes_the_one_row(conn: sqlite3.Connection) -> None:
    """The first call writes the season, the second refreshes its flags on the same row, never its episode count."""
    show_id = _insert_item(conn, "show")
    first = tv_repo.upsert_season(
        conn, SeasonRow(id=0, item_id=show_id, number=2, episode_count=0, has_poster=0, episodes_with_nfo=0)
    )

    again = tv_repo.upsert_season(
        conn, SeasonRow(id=0, item_id=show_id, number=2, episode_count=5, has_poster=1, episodes_with_nfo=3)
    )

    assert again == first
    rows = conn.execute(
        "SELECT id, item_id, number, episode_count, has_poster, episodes_with_nfo FROM season"
    ).fetchall()
    assert [tuple(row) for row in rows] == [(first, show_id, 2, 0, 1, 3)]

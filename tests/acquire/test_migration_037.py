"""Migration 037 drops ``ux_followed_media_ref`` and keeps every row (k9 P17a, DESIGN § 2.6, K3)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from personalscraper.core.sqlite import apply_migrations

_MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"
_REF = '{"tvdb_id": 7, "tmdb_id": null, "imdb_id": null}'


def _chain_before_037(tmp_path: Path) -> Path:
    """Stage the migration scripts 001–036 in a folder of their own.

    Args:
        tmp_path: The test's folder.

    Returns:
        The folder holding every script but 037.
    """
    subset = tmp_path / "before_037"
    subset.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if not script.name.startswith("037_"):
            (subset / script.name).write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    return subset


def _index_names(conn: sqlite3.Connection) -> set[str]:
    """Return the names of the indexes of ``followed_series``.

    Args:
        conn: An open connection to the store.

    Returns:
        The index names.
    """
    return {row[1] for row in conn.execute("PRAGMA index_list(followed_series)")}


def test_a_store_at_036_loses_the_index_and_keeps_its_rows(tmp_path: Path) -> None:
    """037 on a populated store: the index goes, every follow stays, the version is 37."""
    conn = sqlite3.connect(tmp_path / "acquire.db")
    apply_migrations(conn, _chain_before_037(tmp_path))
    conn.execute(
        "INSERT INTO followed_series (media_ref_json, title, active, added_at, kind) "
        "VALUES (?, 'A show', 1, 1, 'show')",
        (_REF,),
    )
    conn.commit()
    assert "ux_followed_media_ref" in _index_names(conn)

    apply_migrations(conn, _MIGRATIONS_DIR)

    assert "ux_followed_media_ref" not in _index_names(conn)
    assert conn.execute("SELECT title FROM followed_series").fetchall() == [("A show",)]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 37
    conn.close()


def test_two_rows_may_hold_the_same_ids(tmp_path: Path) -> None:
    """With the index gone, a film and a show holding the same text are two rows, not a conflict."""
    conn = sqlite3.connect(tmp_path / "acquire.db")
    apply_migrations(conn, _MIGRATIONS_DIR)

    for kind in ("show", "movie"):
        conn.execute(
            "INSERT INTO followed_series (media_ref_json, title, active, added_at, kind) VALUES (?, 'T', 1, 1, ?)",
            (_REF, kind),
        )
    conn.commit()

    assert conn.execute("SELECT COUNT(*) FROM followed_series").fetchone()[0] == 2
    conn.close()

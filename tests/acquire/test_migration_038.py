"""Migration 038 of ``acquire.db``: every wanted row has its follow (k9 P17b, K3, DESIGN § 2.6).

Following removal used to null ``wanted.followed_id`` (``ON DELETE SET NULL``), leaving closed rows with no
follow. 038 settles them first, one follow each, no row deleted, then rebuilds ``wanted`` with
``followed_id NOT NULL``. A store at 037 (the preprod's and dev's, made by the old chain) takes it.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations
from tests._store_chains import ACQUIRE_CHAIN, chain_upto

_SHOW = json.dumps({"tvdb_id": 81189, "tmdb_id": None, "imdb_id": None})
_FILM = json.dumps({"tvdb_id": None, "tmdb_id": 603, "imdb_id": None})
_OTHER = json.dumps({"tvdb_id": None, "tmdb_id": None, "imdb_id": "tt0000001"})


def _at_037(tmp_path: Path) -> sqlite3.Connection:
    """Build a store the old chain left at 037, the shape of the preprod's and dev's.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        An open connection to the store.
    """
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    apply_migrations(conn, chain_upto(ACQUIRE_CHAIN, 37, tmp_path / "chain"))
    return conn


def _follow(
    conn: sqlite3.Connection, ref: str, title: str, *, kind: str = "show", removed_at: int | None = None
) -> int:
    """Insert a follow and return its id.

    Args:
        conn: The store.
        ref: Its ``media_ref_json``.
        title: Its title.
        kind: ``show`` or ``movie``.
        removed_at: Its removal stamp, ``None`` for a standing follow.

    Returns:
        The rowid.
    """
    cursor = conn.execute(
        "INSERT INTO followed_series (media_ref_json, title, active, added_at, kind, removed_at)"
        " VALUES (?, ?, ?, 10, ?, ?)",
        (ref, title, 0 if removed_at else 1, kind, removed_at),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _wanted(
    conn: sqlite3.Connection, ref: str, *, followed_id: int | None, kind: str = "episode", status: str = "done", at: int
) -> int:
    """Insert a wanted row and return its id.

    Args:
        conn: The store.
        ref: Its ``media_ref_json``.
        followed_id: Its follow, ``None`` for a row whose follow was removed.
        kind: Its kind.
        status: Its status.
        at: Its ``enqueued_at``.

    Returns:
        The rowid.
    """
    cursor = conn.execute(
        "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, status, enqueued_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (followed_id, ref, kind, None if kind == "movie" else 1, None if kind == "movie" else at, status, at),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _migrated(conn: sqlite3.Connection) -> None:
    """Apply the shipped scripts up to 038 over the store (a later script is not this file's).

    Args:
        conn: The store at 037.
    """
    upto = Path(tempfile.mkdtemp(prefix="acquire-upto-038-"))
    try:
        for script in sorted(Path(_MIGRATIONS_DIR).glob("*.sql")):
            if int(script.name.split("_", 1)[0]) <= 38:
                shutil.copy(script, upto / script.name)
        apply_migrations(conn, upto)
    finally:
        shutil.rmtree(upto)


#: The columns 038 copies, in the table's order; ``followed_id`` is the one it may change.
_COPIED = (
    "id, media_ref_json, kind, season, episode, status, criteria_json, enqueued_at, last_search_at, attempts, "
    "grabbed_hash, last_search_outcome, last_search_found, tried_hashes_json, absorbed_by, last_search_best_json, "
    "last_grab_reason, last_grab_at, trigger"
)


def test_a_store_at_037_takes_038_and_keeps_every_row(tmp_path: Path) -> None:
    """Every column of a row, none left empty, is the same after: ids, values, candidates, version, snapshot."""
    conn = _at_037(tmp_path)
    follow = _follow(conn, _SHOW, "Show")
    conn.execute(
        "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, status, criteria_json, enqueued_at,"
        " last_search_at, attempts, grabbed_hash, last_search_outcome, last_search_found, tried_hashes_json,"
        " absorbed_by, last_search_best_json, last_grab_reason, last_grab_at, trigger)"
        " VALUES (?, ?, 'episode', 3, 4, 'grabbed', '{\"c\": 1}', 101, 102, 5, 'abcdef0123', 'available', 6,"
        " '[\"h1\"]', 7, '{\"best\": 2}', 'reason', 103, 'manual')",
        (follow, _SHOW),
    )
    kept = conn.execute("SELECT max(id) FROM wanted").fetchone()[0]
    orphan = _wanted(conn, _SHOW, followed_id=None, at=200)
    conn.execute(
        "INSERT INTO wanted_candidate (wanted_id, rank, provider, title, size_bytes, seeders, score, searched_at)"
        " VALUES (?, 1, 'p', 'Release', 1, 1, 1, 1)",
        (kept,),
    )
    before = conn.execute(f"SELECT {_COPIED} FROM wanted ORDER BY id").fetchall()  # noqa: S608 — constant column list
    assert all(value is not None for value in before[0]), "the seeded row leaves no column empty"

    _migrated(conn)

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 38
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 38").fetchone() is not None
    assert [r[0] for r in conn.execute("SELECT id FROM wanted ORDER BY id")] == [kept, orphan]
    assert conn.execute(f"SELECT {_COPIED} FROM wanted ORDER BY id").fetchall() == before  # noqa: S608
    assert conn.execute("SELECT followed_id FROM wanted WHERE id = ?", (kept,)).fetchone()[0] == follow
    assert conn.execute("SELECT count(*) FROM wanted_candidate WHERE wanted_id = ?", (kept,)).fetchone()[0] == 1
    assert (tmp_path / "acquire.db.pre-migration-38.bak").exists()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_a_row_whose_follow_was_removed_gets_a_removed_follow_of_its_own(tmp_path: Path) -> None:
    """One follow per medium, soft-removed, kind read from the rows, no wanted row of it lost."""
    conn = _at_037(tmp_path)
    first = _wanted(conn, _SHOW, followed_id=None, at=200)
    second = _wanted(conn, _SHOW, followed_id=None, at=300)
    film = _wanted(conn, _FILM, followed_id=None, kind="movie", at=400)

    _migrated(conn)

    follows = conn.execute(
        "SELECT id, media_ref_json, kind, active, scope, removed_at, added_at FROM followed_series ORDER BY id"
    ).fetchall()
    assert [(f[1], f[2], f[3], f[4], f[5], f[6]) for f in follows] == [
        (_SHOW, "show", 0, "follow", 300, 200),
        (_FILM, "movie", 0, "follow", 400, 400),
    ]
    by_row = dict(conn.execute("SELECT id, followed_id FROM wanted"))
    assert by_row[first] == by_row[second] == follows[0][0]
    assert by_row[film] == follows[1][0]


def test_a_row_takes_the_follow_that_already_holds_its_medium(tmp_path: Path) -> None:
    """The follow of the same ids and kind is reused, standing or removed; none is added."""
    conn = _at_037(tmp_path)
    standing = _follow(conn, _SHOW, "Show")
    removed = _follow(conn, _FILM, "Film", kind="movie", removed_at=50)
    show_row = _wanted(conn, _SHOW, followed_id=None, at=200)
    film_row = _wanted(conn, _FILM, followed_id=None, kind="movie", at=300)

    _migrated(conn)

    assert conn.execute("SELECT count(*) FROM followed_series").fetchone()[0] == 2
    assert dict(conn.execute("SELECT id, followed_id FROM wanted")) == {show_row: standing, film_row: removed}


def test_a_film_and_a_show_of_the_same_text_keep_their_own_follows(tmp_path: Path) -> None:
    """The kind is part of the match: a show's follow never takes a film's row."""
    conn = _at_037(tmp_path)
    show = _follow(conn, _OTHER, "Show")
    row = _wanted(conn, _OTHER, followed_id=None, kind="movie", at=200)

    _migrated(conn)

    film = conn.execute("SELECT id, kind FROM followed_series WHERE id != ?", (show,)).fetchone()
    assert film is not None and film[1] == "movie"
    assert conn.execute("SELECT followed_id FROM wanted WHERE id = ?", (row,)).fetchone()[0] == film[0]


def test_the_title_of_a_settled_follow_is_left_empty_not_invented(tmp_path: Path) -> None:
    """The deleted follow's title is gone: the new one holds none, and every reader falls back to the row's own name."""
    conn = _at_037(tmp_path)
    _wanted(conn, _SHOW, followed_id=None, at=200)
    _wanted(conn, _FILM, followed_id=None, kind="movie", at=300)
    _wanted(conn, _OTHER, followed_id=None, at=400)

    _migrated(conn)

    assert [r[0] for r in conn.execute("SELECT title FROM followed_series ORDER BY id")] == ["", "", ""]


def test_a_follow_is_required_and_a_follow_with_rows_cannot_be_deleted(tmp_path: Path) -> None:
    """After 038 the base refuses a wanted row with no follow and a follow deleted under its rows."""
    conn = _at_037(tmp_path)
    follow = _follow(conn, _SHOW, "Show")
    _wanted(conn, _SHOW, followed_id=follow, at=100)
    _migrated(conn)

    with pytest.raises(sqlite3.IntegrityError):
        _wanted(conn, _SHOW, followed_id=None, at=200)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM followed_series WHERE id = ?", (follow,))


def test_the_partial_index_and_the_candidates_survive_the_rebuild(tmp_path: Path) -> None:
    """The rebuild leaves ``idx_wanted_pending`` and the candidates' foreign key to ``wanted`` as they were."""
    conn = _at_037(tmp_path)
    _migrated(conn)

    assert conn.execute("SELECT sql FROM sqlite_master WHERE name = 'idx_wanted_pending'").fetchone() is not None
    assert [r[2] for r in conn.execute("PRAGMA foreign_key_list(wanted_candidate)")] == ["wanted"]
    assert [(r[2], r[3], r[6]) for r in conn.execute("PRAGMA foreign_key_list(wanted)")] == [
        ("followed_series", "followed_id", "NO ACTION")
    ]


def test_a_fresh_store_is_built_by_the_baseline_then_038(tmp_path: Path) -> None:
    """An empty store gets 037 then 038, with no snapshot: it reads the same as one migrated."""
    fresh = sqlite3.connect(tmp_path / "fresh.db", isolation_level=None)
    _migrated(fresh)
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    old = sqlite3.connect(old_dir / "acquire.db", isolation_level=None)
    apply_migrations(old, chain_upto(ACQUIRE_CHAIN, 37, old_dir / "chain"))
    _migrated(old)

    def shape(conn: sqlite3.Connection) -> list[tuple[str, str]]:
        """Read a store's objects, comments and layout left aside.

        Args:
            conn: The store.

        Returns:
            ``(type, name)`` per object, sorted.
        """
        return sorted(
            (r[0], r[1]) for r in conn.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")
        )

    assert shape(fresh) == shape(old)
    assert fresh.execute("PRAGMA user_version").fetchone()[0] == 38
    assert not list(tmp_path.glob("*.bak"))
    shutil.rmtree(old_dir)

"""062: the detection's own episode lists are folded into the one catalogue, then dropped."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations


def _shipped_upto(version: int, where: Path) -> Path:
    where.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) <= version:
            shutil.copy(script, where)
    return where


def _follow(conn: sqlite3.Connection, fid: int, tvdb: int, status: str | None) -> None:
    ref = json.dumps({"tvdb_id": tvdb, "tmdb_id": None, "imdb_id": None})
    conn.execute(
        "INSERT INTO followed_series (id, media_ref_json, title, added_at, series_status) VALUES (?, ?, 'Show', 1, ?)",
        (fid, ref, status),
    )


def _aired(conn: sqlite3.Connection, fid: int, season: int, episode: int, air_date: str, at: int) -> None:
    conn.execute(
        "INSERT INTO aired_episode (followed_id, season, episode, title, air_date, updated_at) VALUES (?,?,?,NULL,?,?)",
        (fid, season, episode, air_date, at),
    )


def test_the_union_of_both_lists_is_kept_and_what_differed_is_said(tmp_path: Path) -> None:
    """Show 10: both lists, the detection read last. Show 20: the detection alone. Show 30: a status alone."""
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(61, tmp_path / "before"))
    conn.execute(
        "INSERT INTO catalogue_show (provider, provider_id, status, fetched_at, last_attempt_at) "
        "VALUES ('tvdb', '10', 'Ended', 100, 100)"
    )
    for season, episode, air_date in [(0, 1, "2020-01-01"), (1, 1, "2020-01-01"), (1, 2, "2020-01-08"), (1, 3, None)]:
        conn.execute("INSERT INTO catalogue_episode VALUES ('tvdb', '10', ?, ?, ?, NULL)", (season, episode, air_date))
    _follow(conn, 1, 10, "Continuing")
    _aired(conn, 1, 1, 1, "2020-01-02", 200)
    _aired(conn, 1, 2, 1, "2020-02-01", 200)
    conn.execute("INSERT INTO aired_season_undated VALUES (1, 2)")
    _follow(conn, 2, 20, "Ended")
    _aired(conn, 2, 1, 1, "", 300)
    _follow(conn, 3, 30, "Continuing")
    wanted = conn.execute("SELECT COUNT(*) FROM wanted").fetchone()

    apply_migrations(conn, _shipped_upto(62, tmp_path / "at62"))

    assert conn.execute(
        "SELECT provider_id, status, fetched_at, undated_seasons FROM catalogue_show ORDER BY provider_id"
    ).fetchall() == [("10", "Continuing", 200, "[2]"), ("20", "Ended", 300, "[]"), ("30", "Continuing", None, "[]")]
    assert conn.execute(
        "SELECT provider_id, season, episode, air_date FROM catalogue_episode ORDER BY 1, 2, 3"
    ).fetchall() == [
        ("10", 0, 1, "2020-01-01"),
        ("10", 1, 1, "2020-01-02"),
        ("10", 1, 2, "2020-01-08"),
        ("10", 1, 3, None),
        ("10", 2, 1, "2020-02-01"),
        ("20", 1, 1, None),
    ]
    assert conn.execute(
        "SELECT season, episode, difference FROM catalogue_union_difference ORDER BY difference, season, episode"
    ).fetchall() == [(1, 1, "air_date"), (1, 2, "only_catalogue"), (2, 1, "only_detection"), (None, None, "status")]
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not names & {"aired_episode", "aired_season_undated"}
    assert "series_status" not in {row[1] for row in conn.execute("PRAGMA table_info(followed_series)")}
    assert conn.execute("SELECT COUNT(*) FROM wanted").fetchone() == wanted

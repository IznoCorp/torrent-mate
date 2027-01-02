"""070: the follow rules' tables go; what a rule asked for stays, asked for by the account the rule belonged to."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations
from personalscraper.core.sqlite.errors import SqliteMigrationError


def _at_69(tmp_path: Path) -> sqlite3.Connection:
    """A base at 69: two rules, a deleted one, what they matched, and the follows they and a person asked for."""
    before = tmp_path / "before"
    before.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) <= 69:
            shutil.copy(script, before)
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, before)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executemany(
        "INSERT INTO followed_series (id, media_ref_json, title, active, added_at, kind) VALUES (?, ?, ?, 1, 10, ?)",
        [(1, '{"tmdb_id": 1}', "One", "movie"), (2, '{"tvdb_id": 2}', "Two", "show"), (3, "{}", "Three", "movie")],
    )
    conn.executemany(
        "INSERT INTO acquisition_requester (followed_id, account_id, via, since) VALUES (?, ?, 'follow', 10)",
        [(1, "alice"), (2, "bob"), (2, "carol"), (3, "carol")],
    )
    conn.executemany(
        "INSERT INTO follow_rule (id, account_id, criterion, value, label, kinds, created_at, deleted_at)"
        " VALUES (?, ?, 'studio', '1', 'A studio', 'movie', 10, ?)",
        [(1, "alice", None), (2, "bob", 20), (3, "bob", None)],
    )
    conn.executemany(
        "INSERT INTO follow_rule_match (rule_id, kind, tmdb_id, title, found_at) VALUES (?, ?, ?, 'A title', 10)",
        [(1, "movie", 1), (1, "movie", 9), (2, "show", 8)],
    )
    conn.executemany(
        "INSERT INTO follow_rule_request (rule_id, kind, tmdb_id, automatic, requested_at, followed_id)"
        " VALUES (?, ?, ?, ?, 10, ?)",
        [(1, "movie", 1, 1, 1), (2, "show", 8, 0, 2)],
    )
    conn.execute("INSERT INTO explore_kept (key, read_at, body) VALUES ('person:1', 10, '{}')")
    return conn


def _everything_else(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Every table's rows but the rules' own, and the schema's record of itself."""
    names = [name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    return {
        name: sorted(conn.execute(f'SELECT * FROM "{name}"').fetchall(), key=repr)  # noqa: S608
        for name in names
        if not name.startswith("follow_rule") and name not in ("schema_version", "sqlite_sequence")
    }


def test_the_rules_go_and_what_they_asked_for_stays(tmp_path: Path) -> None:
    """No table of the rules is left; every other row is as it was, each follow with its requesters."""
    conn = _at_69(tmp_path)
    before = _everything_else(conn)

    apply_migrations(conn, _MIGRATIONS_DIR)

    assert conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '%follow_rule%'").fetchall() == []
    assert conn.execute("SELECT name FROM sqlite_sequence WHERE name LIKE 'follow_rule%'").fetchall() == []
    after = _everything_else(conn)
    assert {name: after[name] for name in before} == before  # later migrations add tables of their own
    asked = conn.execute("SELECT followed_id, account_id, via FROM acquisition_requester ORDER BY 1, 2").fetchall()
    assert asked == [(1, "alice", "follow"), (2, "bob", "follow"), (2, "carol", "follow"), (3, "carol", "follow")]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_interrupted_it_leaves_every_rule(tmp_path: Path) -> None:
    """One transaction: cut after the first table, the base is at 69 with its rules, and passes the next time."""
    conn = _at_69(tmp_path)
    script = next(_MIGRATIONS_DIR.glob("070_*.sql")).read_text()
    cut = tmp_path / "cut"
    cut.mkdir()
    at = script.index("DROP TABLE follow_rule_match")
    (cut / "070_cut.sql").write_text(script[:at] + "SELECT * FROM no_such_table;\n" + script[at:])

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, cut)

    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 69
    assert conn.execute("SELECT COUNT(*) FROM follow_rule_request").fetchone()[0] == 2
    apply_migrations(conn, _MIGRATIONS_DIR)
    assert conn.execute("SELECT COUNT(*) FROM followed_series").fetchone()[0] == 3
    conn.close()

"""067: a follow rule may name an actor; the table is rebuilt around that, and nothing it holds moves."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations


def _shipped_upto(version: int, where: Path) -> Path:
    """Copy the shipped scripts up to one of them."""
    where.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) <= version:
            shutil.copy(script, where)
    return where


def _held(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Every rule table's rows, and the sequences."""
    names = [
        name
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'follow_rule%'")
    ]
    held = {name: conn.execute(f'SELECT * FROM "{name}" ORDER BY 1, 2').fetchall() for name in names}  # noqa: S608
    held["sequence"] = conn.execute(
        "SELECT * FROM sqlite_sequence WHERE name LIKE 'follow_rule%' ORDER BY 1"
    ).fetchall()
    return held


def _columns(conn: sqlite3.Connection, table: str) -> list[tuple[object, ...]]:
    """A table's columns as SQLite describes them."""
    return conn.execute(f"PRAGMA table_info({table})").fetchall()


def _at_65(tmp_path: Path) -> tuple[sqlite3.Connection, Path]:
    """A base at 65 holding two rules, a deleted one between them, and a row of every table that points at one."""
    path = tmp_path / "acquire.db"
    conn = sqlite3.connect(path, isolation_level=None)
    apply_migrations(conn, _shipped_upto(65, tmp_path / "before"))
    conn.execute("PRAGMA foreign_keys = ON")
    for table in ("follow_rule",):
        required = {
            name: ("0" if kind.startswith(("INT", "REAL")) else f"'{name}'")
            for _, name, kind, notnull, default, key in _columns(conn, table)
            if notnull and default is None and not key
        }
        for number, criterion in enumerate(("studio", "director", "title")):
            values = {**required, "criterion": f"'{criterion}'", "value": f"'{number}'", "kinds": "'movie'"}
            conn.execute(
                f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(values.values())})"  # noqa: S608
            )
    conn.execute("DELETE FROM follow_rule WHERE criterion = 'director'")
    children = [
        name
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'follow_rule'")
        if any(row[2] == "follow_rule" for row in conn.execute(f"PRAGMA foreign_key_list({name})"))
    ]
    for table in children:
        parents = {row[3] for row in conn.execute(f"PRAGMA foreign_key_list({table})") if row[2] == "follow_rule"}
        values = {
            name: "1" if name in parents else ("0" if kind.startswith(("INT", "REAL")) else f"'{name}'")
            for _, name, kind, notnull, default, _key in _columns(conn, table)
            if name in parents or (notnull and default is None)
        }
        conn.execute("PRAGMA ignore_check_constraints = ON")
        conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(values.values())})")  # noqa: S608
        conn.execute("PRAGMA ignore_check_constraints = OFF")
    return conn, path


def test_the_rules_keep_their_rows_ids_and_children(tmp_path: Path) -> None:
    """Every row and the next id as before; an actor is now accepted."""
    conn, _ = _at_65(tmp_path)
    before, columns = _held(conn), _columns(conn, "follow_rule")

    apply_migrations(conn, _shipped_upto(67, tmp_path / "at67"))

    assert conn.execute("PRAGMA user_version").fetchone() == (67,)
    assert _held(conn) == before
    assert _columns(conn, "follow_rule") == columns
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.execute("PRAGMA ignore_check_constraints = OFF")
    created = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'follow_rule'").fetchone()[0]
    assert "'actor'" in created
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'ux_follow_rule_standing'").fetchone()


def test_a_migration_cut_half_way_leaves_the_base_as_it_was(tmp_path: Path) -> None:
    """Cut after the old table is dropped: the rules are whole at 65, and the next run finishes the job."""
    conn, path = _at_65(tmp_path)
    before = _held(conn)
    cut = _shipped_upto(65, tmp_path / "cut")
    script = (_MIGRATIONS_DIR / "067_actor_rule_explore_kept.sql").read_text()
    at = script.index("ALTER TABLE follow_rule_rebuilt")
    (cut / "067_actor_rule_explore_kept.sql").write_text(script[:at] + "SELECT * FROM no_such_table;\n" + script[at:])

    with pytest.raises(Exception, match="67"):
        apply_migrations(conn, cut)

    again = sqlite3.connect(path, isolation_level=None)
    assert again.execute("PRAGMA user_version").fetchone() == (65,)
    assert _held(again) == before
    apply_migrations(again, _shipped_upto(67, tmp_path / "at67"))
    assert _held(again) == before

"""Migration 029 of ``app.db``: a tunnel closes on the triage's two reasons (row 866).

029 rebuilds ``tunnel`` (SQLite cannot change a CHECK in place) so that ``closure_reason`` takes
``kept_for_seeding`` and ``not_own``. A store at 28, the preprod's and dev's, takes it with every row of
``tunnel`` and of each table that references it (``closure_seen``, ``filed_release``,
``filed_release_history``, ``tunnel_block``, ``tunnel_rung``) kept as it was, no foreign key broken, and
every other schema object left identical. A statement that fails leaves the store at 28, unchanged. The
enum the code closes on is walked against the CHECK, so a later value cannot reach a store as an
``IntegrityError`` at closing time.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path
from typing import Final

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR as APP_DIR
from personalscraper.app.tunnels.model import ClosureReason
from personalscraper.core.sqlite import SqliteMigrationError, _migrate, apply_migrations

#: The tables 029 must leave whole: ``tunnel`` and every table that references it.
_KEPT: Final = ("tunnel", "closure_seen", "filed_release", "filed_release_history", "tunnel_block", "tunnel_rung")

#: The closure reasons a store at 28 accepts.
_AT_28: Final = ("torrent_removed", "files_absent", "superseded")


def _scripts_upto(number: int, where: Path) -> Path:
    """Copy the shipped scripts numbered up to *number* into *where*.

    Args:
        number: The last script kept.
        where: A directory that does not exist yet.

    Returns:
        *where*.
    """
    where.mkdir()
    for script in sorted(Path(APP_DIR).glob("*.sql")):
        if int(script.name.split("_", 1)[0]) <= number:
            shutil.copy(script, where / script.name)
    return where


def _store(path: Path, scripts: Path) -> sqlite3.Connection:
    """Open the store at *path* with its foreign keys on, and apply *scripts*.

    Args:
        path: The store file.
        scripts: The scripts to apply.

    Returns:
        An open connection.
    """
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    apply_migrations(conn, scripts)
    return conn


def _tunnel(conn: sqlite3.Connection, tunnel_id: str, state: str, **columns: object) -> None:
    """Insert one tunnel, every column filled unless *columns* says otherwise.

    Args:
        conn: The store.
        tunnel_id: Its id.
        state: Its state.
        **columns: Columns to set over the defaults.
    """
    row: dict[str, object] = {
        "id": tunnel_id,
        "info_hash": f"{tunnel_id:0<40}"[:40],
        "wanted_id": 7,
        "followed_id": 3,
        "media_key": "tmdb:movie:101",
        "kind": "movie",
        "season": None,
        "episode": None,
        "release_name": f"Invented.Film.2024.1080p-{tunnel_id}",
        "chosen_at": 100,
        "staging_path": f"/staging/001-MOVIES/{tunnel_id}",
        "rung": "sort",
        "state": state,
        "block_reason": None,
        "resumes": None,
        "blocked_since": None,
        "block_details_json": "{}",
        "failed_step": None,
        "closure_reason": None,
        "closed_at": None,
        "closure_winner": None,
        "created_at": 90,
        "updated_at": 110,
        "folder_left_at": None,
        "filed_path": None,
        "folder_taken_by": None,
        "carried_json": '[{"season": 1, "episode": 2}]',
    }
    row.update(columns)
    names = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO tunnel ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608 — names are constants


def _populated_at_28(tmp_path: Path) -> sqlite3.Connection:
    """A store at 28 holding tunnels in every state, each closure reason, and rows in every table referencing them.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        An open connection to ``app.db``.
    """
    return _populate(_store(tmp_path / "app.db", _scripts_upto(28, tmp_path / "upto-28")))


def _populate(conn: sqlite3.Connection) -> sqlite3.Connection:
    """Fill a store at 28 with tunnels in every state, each closure reason, and rows in every table referencing them.

    Args:
        conn: A store at 28, empty.

    Returns:
        *conn*.
    """
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 28
    conn.execute(
        "INSERT INTO account (id, name, email, role_id, created_at, updated_at)"
        " VALUES ('account-1', 'Reader', 'reader@example.invalid', 'admin', 1.0, 1.0)"
    )
    _tunnel(conn, "queued", "queued", rung="ingest")
    _tunnel(conn, "running", "running", rung="scrape")
    _tunnel(
        conn,
        "blocked",
        "blocked",
        rung="ingest",
        block_reason="step_error",
        resumes="hand",
        blocked_since=105,
        block_details_json='{"error": "ingest failed"}',
        failed_step="ingest",
    )
    _tunnel(conn, "done", "done", rung="plex", filed_path="/disk/Movies/Invented Film (2024)")
    for reason in _AT_28:
        _tunnel(
            conn,
            f"closed-{reason}",
            "closed",
            closure_reason=reason,
            closed_at=120,
            closure_winner="Invented.Film.2024.2160p-WIN" if reason == "superseded" else None,
            folder_left_at=130 if reason == "files_absent" else None,
            folder_taken_by="tmdb:movie:102" if reason == "files_absent" else None,
        )
    tunnels = [row[0] for row in conn.execute("SELECT id FROM tunnel ORDER BY id")]
    for at, tunnel_id in enumerate(tunnels):
        conn.execute(
            "INSERT INTO tunnel_rung (tunnel_id, rung, state, entered_at, left_at) VALUES (?, 'ingest', 'done', ?, ?)",
            (tunnel_id, 100 + at, 101 + at),
        )
        conn.execute(
            "INSERT INTO tunnel_block (tunnel_id, rung, reason, details_json, blocked_at, resumed_at)"
            " VALUES (?, 'ingest', 'client_unreachable', '{\"client\": \"qbittorrent\"}', ?, ?)",
            (tunnel_id, 102 + at, 103 + at),
        )
        conn.execute(
            "INSERT INTO filed_release (media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at,"
            " filed_at) VALUES (?, NULL, NULL, ?, 'h', 'Invented.Release', 1, 2)",
            (f"tmdb:movie:{200 + at}", tunnel_id),
        )
        conn.execute(
            "INSERT INTO filed_release_history (media_key, season, episode, tunnel_id, info_hash, release_name,"
            " chosen_at, filed_at, replaced_at) VALUES (?, 1, 2, ?, 'h', 'Invented.Old', 1, 2, 3)",
            (f"tmdb:movie:{200 + at}", tunnel_id),
        )
    for reason in _AT_28:
        conn.execute(
            "INSERT INTO closure_seen (tunnel_id, account_id, seen_at) VALUES (?, 'account-1', 140)",
            (f"closed-{reason}",),
        )
    return conn


def _contents(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Read every row of the tables 029 must keep, sorted.

    Args:
        conn: The store.

    Returns:
        Table → its rows.
    """
    return {name: sorted(conn.execute(f"SELECT * FROM {name}").fetchall(), key=repr) for name in _KEPT}  # noqa: S608


def _schema(conn: sqlite3.Connection) -> dict[tuple[str, str], str | None]:
    """Read every schema object of a store.

    Args:
        conn: The store.

    Returns:
        ``(type, name)`` → its statement.
    """
    rows = conn.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    return {(kind, name): sql for kind, name, sql in rows}


def _closure_check(conn: sqlite3.Connection) -> set[str]:
    """Read the values the ``closure_reason`` CHECK of ``tunnel`` accepts.

    Args:
        conn: The store.

    Returns:
        The values listed.
    """
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tunnel'").fetchone()[0]
    found = re.search(r"closure_reason\s+TEXT\s+CHECK\s*\(\s*closure_reason\s+IN\s*\(([^)]*)\)", sql)
    assert found is not None, sql
    return set(re.findall(r"'([^']+)'", found.group(1)))


def _without_closure_check(sql: str | None) -> str:
    """Return a ``CREATE TABLE`` statement free of layout and quotes, its ``closure_reason`` CHECK taken out.

    Args:
        sql: The statement.

    Returns:
        What remains, to compare.
    """
    text = re.sub(r"\s+", " ", (sql or "").replace('"', "")).strip()
    text = re.sub(r"\s*([(),])\s*", r"\1", text)
    return re.sub(r"CHECK\(closure_reason IN\([^)]*\)\)", "", text)


def test_a_populated_store_at_28_takes_029_with_every_row_kept(tmp_path: Path) -> None:
    """Row counts and contents equal before and after in each table, no foreign key broken, version 29."""
    conn = _populated_at_28(tmp_path)
    before = _contents(conn)
    assert all(before[name] for name in _KEPT), "every kept table holds rows"
    assert {row[0] for row in conn.execute("SELECT DISTINCT state FROM tunnel")} == {
        "queued",
        "running",
        "blocked",
        "closed",
        "done",
    }

    # 029 ALONE: a later script is another migration's to prove.
    apply_migrations(conn, _scripts_upto(29, tmp_path / "upto-29"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 29
    assert _contents(conn) == before
    assert {name: len(rows) for name, rows in _contents(conn).items()} == {
        name: len(rows) for name, rows in before.items()
    }
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert (tmp_path / "app.db.pre-migration-29.bak").exists()
    # The keys still bind: deleting a tunnel still cascades to its rows.
    conn.execute("DELETE FROM tunnel WHERE id = 'closed-superseded'")
    assert conn.execute("SELECT count(*) FROM closure_seen WHERE tunnel_id = 'closed-superseded'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM tunnel_rung WHERE tunnel_id = 'closed-superseded'").fetchone()[0] == 0


def test_the_migrated_store_has_a_fresh_stores_schema_and_only_the_check_differs_from_28(tmp_path: Path) -> None:
    """Indexes and triggers identical to a fresh store's; against 28, only ``tunnel``'s statement changed."""
    conn = _populated_at_28(tmp_path)
    at_28 = _schema(conn)
    # 029 ALONE: a later script is another migration's to prove.
    upto_29 = _scripts_upto(29, tmp_path / "upto-29")
    apply_migrations(conn, upto_29)
    migrated = _schema(conn)
    fresh = _schema(_store(tmp_path / "fresh.db", upto_29))

    assert migrated == fresh
    assert migrated.keys() == at_28.keys()
    changed = {key for key in migrated if migrated[key] != at_28[key]}
    assert changed == {("table", "tunnel")}
    assert _closure_check(conn) == {*_AT_28, "kept_for_seeding", "not_own"}
    assert _without_closure_check(migrated[("table", "tunnel")]) == _without_closure_check(at_28[("table", "tunnel")])


def test_a_failing_statement_leaves_the_store_at_28_unchanged(tmp_path: Path) -> None:
    """A name the rebuild needs already taken: the migration fails, the store keeps its version, schema and rows."""
    conn = _populated_at_28(tmp_path)
    conn.execute("CREATE TABLE tunnel_new (id TEXT)")  # the rebuild's own name, taken: its CREATE fails
    schema, rows = _schema(conn), _contents(conn)

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, APP_DIR)

    again = sqlite3.connect(tmp_path / "app.db")
    assert again.execute("PRAGMA user_version").fetchone()[0] == 28
    assert _schema(again) == schema
    assert _contents(again) == rows


def test_a_statement_failing_after_the_drop_leaves_the_store_at_28_with_every_row(tmp_path: Path) -> None:
    """The auditor's case: the script fails AFTER ``DROP TABLE tunnel``, when the old table is already gone.

    A copy of 029 with a bad statement injected right after the drop, applied by ``apply_migrations`` from a
    temporary directory: the store reopens at 28 with every row of the six tables and its schema.
    """
    conn = _populated_at_28(tmp_path)
    schema, rows = _schema(conn), _contents(conn)
    (shipped,) = Path(APP_DIR).glob("029_*.sql")
    script = shipped.read_text()
    assert script.count("DROP TABLE tunnel;\n") == 1
    scripts = _scripts_upto(28, tmp_path / "broken")
    (scripts / shipped.name).write_text(
        script.replace("DROP TABLE tunnel;\n", "DROP TABLE tunnel;\nINSERT INTO no_such_table VALUES (1);\n")
    )

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, scripts)

    again = sqlite3.connect(tmp_path / "app.db")
    assert again.execute("PRAGMA user_version").fetchone()[0] == 28
    assert _schema(again) == schema
    assert _contents(again) == rows
    assert all(rows[name] for name in _KEPT), "every table held rows before: the check is not vacuous"


def test_without_a_snapshot_the_transaction_alone_undoes_a_statement_failing_after_the_drop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review c1, finding 4: the script's own transaction is proved, with no snapshot to restore behind it.

    The snapshot is taken away (``apply_migrations`` then rolls back and closes, as for a store it could not copy),
    so only the script's ``BEGIN TRANSACTION`` … ``COMMIT`` stands between a failure after ``DROP TABLE tunnel``
    and a store that lost ``tunnel``: the rollback must give back the table, its schema, every row of the six
    tables and version 28.
    """
    conn = _populated_at_28(tmp_path)
    schema, rows = _schema(conn), _contents(conn)
    (shipped,) = Path(APP_DIR).glob("029_*.sql")
    script = shipped.read_text()
    assert script.count("DROP TABLE tunnel;\n") == 1
    scripts = _scripts_upto(28, tmp_path / "broken")
    (scripts / shipped.name).write_text(
        script.replace("DROP TABLE tunnel;\n", "DROP TABLE tunnel;\nINSERT INTO no_such_table VALUES (1);\n")
    )
    monkeypatch.setattr(_migrate, "_snapshot", lambda _conn, _bak: None)

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, scripts)

    assert not list(tmp_path.glob("*.bak*")), "no snapshot was taken: the transaction alone is under test"
    again = sqlite3.connect(tmp_path / "app.db")
    assert again.execute("PRAGMA user_version").fetchone()[0] == 28
    assert _schema(again) == schema
    assert _contents(again) == rows
    assert all(rows[name] for name in _KEPT), "every table held rows before: the check is not vacuous"


@pytest.mark.parametrize("reason", list(ClosureReason))
def test_every_closure_reason_the_code_closes_on_is_one_the_store_accepts(
    tmp_path: Path, reason: ClosureReason
) -> None:
    """Walks the enum against the CHECK: a value added to one and not the other fails here, never at closing time."""
    conn = _store(tmp_path / "app.db", APP_DIR)

    assert _closure_check(conn) == {one.value for one in ClosureReason}
    _tunnel(conn, "closed", "closed", closure_reason=reason.value, closed_at=1)
    assert conn.execute("SELECT closure_reason FROM tunnel").fetchone()[0] == reason.value

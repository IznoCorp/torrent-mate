"""Constraints of today's ``app.db``, held on a store the baseline built (k9 P17b).

The tunnel store (014) and the history, decision and journal tables (027) used to be proved by tests that
applied the whole chain. The chain left for ``tests/fixtures/store_chains/``; these behaviours did not: a
closed set is CHECKed, a hash and a staging path are unique, a tunnel's children go with it. They are held
here over the shipped scripts, so a later migration that rebuilds one of these tables without its CHECK,
UNIQUE or CASCADE falls on them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_TABLES = ("tunnel", "tunnel_rung", "tunnel_block", "closure_seen", "filed_release", "reclassification")

_TUNNEL = (
    "INSERT INTO tunnel (id, info_hash, wanted_id, kind, rung, state, block_reason, resumes, closure_reason,"
    " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A new ``app.db`` built by the shipped scripts (the baseline).

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection (canonical PRAGMAs, ``foreign_keys=ON``).
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _MIGRATIONS_DIR)
    try:
        yield conn
    finally:
        conn.close()


def _tunnel_row(
    tunnel_id: str = "t-1",
    *,
    info_hash: str | None = "a" * 40,
    state: str = "queued",
    block_reason: str | None = None,
    resumes: str | None = None,
    closure_reason: str | None = None,
    rung: str | None = None,
    kind: str | None = None,
) -> tuple[object, ...]:
    """Build the values of one ``tunnel`` row for :data:`_TUNNEL`.

    Args:
        tunnel_id: The tunnel's id.
        info_hash: Its torrent's hash; ``None`` for a folder dropped by hand.
        state: Its state.
        block_reason: Its block's code.
        resumes: How its block resumes.
        closure_reason: Its closure's code.
        rung: Its current rung.
        kind: What the release carries.

    Returns:
        The row's values.
    """
    return (tunnel_id, info_hash, 7, kind, rung, state, block_reason, resumes, closure_reason, 100, 100)


def test_a_new_store_has_the_six_tunnel_tables(store: sqlite3.Connection) -> None:
    """Every tunnel table exists and ``user_version`` reads the baseline's number."""
    assert store.execute("PRAGMA user_version").fetchone()[0] == 31
    names = {row[0] for row in store.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert set(_TABLES) <= names


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("state", "paused"),
        ("block_reason", "disk_on_fire"),
        ("resumes", "later"),
        ("closure_reason", "forgotten"),
        ("rung", "teleport"),
        ("kind", "show"),
    ],
)
def test_an_unknown_value_of_a_closed_set_is_refused(store: sqlite3.Connection, column: str, value: str) -> None:
    """The state, the reasons, ``resumes``, the rung and the kind are closed sets.

    Args:
        store: The migrated store.
        column: The checked column.
        value: A value outside its set.
    """
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(_TUNNEL, _tunnel_row(**{column: value}))


def test_every_known_value_is_accepted(store: sqlite3.Connection) -> None:
    """The closed sets hold DESIGN § 2.2, § 2.5 and § 2.6's codes."""
    store.execute(_TUNNEL, _tunnel_row("t-q", info_hash=None, rung="ingest", kind="movie"))
    store.execute(
        _TUNNEL,
        _tunnel_row("t-b", info_hash="b" * 40, state="blocked", block_reason="ratio_below_threshold", resumes="auto"),
    )
    store.execute(
        _TUNNEL,
        _tunnel_row("t-c", info_hash="c" * 40, state="closed", closure_reason="superseded", kind="season", rung="plex"),
    )
    assert store.execute("SELECT count(*) FROM tunnel").fetchone()[0] == 3


def test_an_info_hash_belongs_to_one_tunnel_and_a_dropped_folder_has_none(store: sqlite3.Connection) -> None:
    """``info_hash`` is unique when present; any number of tunnels have none."""
    store.execute(_TUNNEL, _tunnel_row("t-1"))
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(_TUNNEL, _tunnel_row("t-2"))
    store.execute(_TUNNEL, _tunnel_row("t-3", info_hash=None))
    store.execute(_TUNNEL, _tunnel_row("t-4", info_hash=None))


def test_a_filed_unit_has_one_record_even_without_season_or_episode(store: sqlite3.Connection) -> None:
    """A film's season and episode are NULL: the COALESCE index still makes its record unique."""
    store.execute(_TUNNEL, _tunnel_row("t-1"))
    insert = (
        "INSERT INTO filed_release"
        " (media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at)"
        " VALUES (?, ?, ?, 't-1', NULL, 'Release', 1, 2)"
    )
    store.execute(insert, ("movie:tmdb:1", None, None))
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(insert, ("movie:tmdb:1", None, None))
    store.execute(insert, ("show:tvdb:2", 1, 1))
    store.execute(insert, ("show:tvdb:2", 1, 2))
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(insert, ("show:tvdb:2", 1, 2))


def test_the_children_go_with_their_tunnel(store: sqlite3.Connection) -> None:
    """Deleting a tunnel deletes its rungs, blocks, seen closures and filed records (``foreign_keys=ON``)."""
    assert store.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    store.execute(
        "INSERT INTO account (id, name, email, role_id, created_at, updated_at)"
        " VALUES ('account-1', 'Alice', 'alice@example.test', 'household', 1.0, 1.0)"
    )
    store.execute(_TUNNEL, _tunnel_row("t-1"))
    store.execute(
        "INSERT INTO tunnel_rung (tunnel_id, rung, state, entered_at, left_at) VALUES ('t-1', 'ingest', 'done', 1, 2)"
    )
    store.execute(
        "INSERT INTO tunnel_block (tunnel_id, rung, reason, details_json, blocked_at, resumed_at)"
        " VALUES ('t-1', 'ingest', 'insufficient_space', '{}', 2, 3)"
    )
    store.execute("INSERT INTO closure_seen (tunnel_id, account_id, seen_at) VALUES ('t-1', 'account-1', 4)")
    store.execute(
        "INSERT INTO filed_release"
        " (media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at)"
        " VALUES ('movie:tmdb:1', NULL, NULL, 't-1', NULL, 'Release', 1, 2)"
    )

    store.execute("DELETE FROM tunnel WHERE id = 't-1'")

    for table in ("tunnel_rung", "tunnel_block", "closure_seen", "filed_release"):
        assert store.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table  # noqa: S608 — fixed names


def test_a_child_of_no_tunnel_is_refused(store: sqlite3.Connection) -> None:
    """A rung row naming an unknown tunnel is refused by its foreign key."""
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(
            "INSERT INTO tunnel_rung (tunnel_id, rung, state, entered_at) VALUES ('nope', 'ingest', 'running', 1)"
        )


def test_the_state_and_wanted_indexes_exist(store: sqlite3.Connection) -> None:
    """The reads by state and by wanted row are indexed."""
    indexed = {
        tuple(row[2] for row in store.execute(f"PRAGMA index_info({name})"))  # noqa: S608 — names read from the schema
        for (name,) in store.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'tunnel'")
    }
    assert ("state",) in indexed
    assert ("wanted_id",) in indexed


def _columns(conn: sqlite3.Connection, table: str) -> dict[str, tuple[str, int, object]]:
    """Read a table's columns as ``name -> (type, notnull, default)``.

    Args:
        conn: The store.
        table: A table name.

    Returns:
        The columns.
    """
    return {row[1]: (row[2], row[3], row[4]) for row in conn.execute(f"PRAGMA table_info('{table}')")}  # noqa: S608


def test_the_run_uid_is_unique(store: sqlite3.Connection) -> None:
    """Two rows of one run are refused: the writers' ``INSERT OR IGNORE`` relies on it."""
    insert = "INSERT INTO pipeline_run (run_uid, trigger, started_at) VALUES ('same', 'cli', 1)"
    store.execute(insert)

    with pytest.raises(sqlite3.IntegrityError):
        store.execute(insert)


def test_the_partial_index_over_open_runs_backs_the_open_run_probe(store: sqlite3.Connection) -> None:
    """The index is partial (``ended_at IS NULL``) and the planner uses it for the open-run probe."""
    row = store.execute(
        "SELECT tbl_name, sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_pipeline_run_open_command'"
    ).fetchone()
    assert row is not None
    assert row[0] == "pipeline_run"
    assert "WHERE ended_at IS NULL" in row[1]

    plan = " ".join(
        str(part)
        for line in store.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM pipeline_run WHERE command = ? AND ended_at IS NULL", ("grab",)
        )
        for part in line
    )
    assert "idx_pipeline_run_open_command" in plan


def test_scrape_decision_columns_and_index(store: sqlite3.Connection) -> None:
    """The decision queue keeps its columns, its unique staging path and its status index."""
    columns = _columns(store, "scrape_decision")

    assert columns["staging_path"][:2] == ("TEXT", 1)
    assert columns["status"] == ("TEXT", 1, "'pending'")
    assert columns["extracted_year"][:2] == ("INTEGER", 0)
    assert columns["created_at"][:2] == ("REAL", 1)
    assert columns["resolved_at"][:2] == ("REAL", 0)
    assert columns["settled_by"][:2] == ("TEXT", 0)
    assert store.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_scrape_decision_status'"
    ).fetchall() == [("idx_scrape_decision_status",)]


_DECISION = (
    'INSERT INTO scrape_decision (staging_path, media_kind, extracted_title, "trigger", candidates_json,'
    " created_at, updated_at, settled_by) VALUES (?, 'movie', 'T', 'ambiguous', '[]', 1, 1, ?)"
)


@pytest.mark.parametrize("settler", ["operator", "engine", None])
def test_a_decision_is_settled_by_an_operator_an_engine_or_nobody(
    store: sqlite3.Connection, settler: str | None
) -> None:
    """``settled_by`` takes ``operator``, ``engine`` or NULL.

    Args:
        store: The head store.
        settler: A value the column takes.
    """
    store.execute(_DECISION, ("/staging/a", settler))

    assert store.execute("SELECT settled_by FROM scrape_decision").fetchall() == [(settler,)]


@pytest.mark.parametrize("settler", ["robot", "", "Operator"])
def test_any_other_settler_is_refused(store: sqlite3.Connection, settler: str) -> None:
    """Any other value is refused by the CHECK.

    Args:
        store: The head store.
        settler: An unknown settler.
    """
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(_DECISION, ("/staging/a", settler))


def test_the_staging_path_of_a_decision_is_unique(store: sqlite3.Connection) -> None:
    """One decision per folder: the writer's ``ON CONFLICT(staging_path)`` relies on it."""
    store.execute(_DECISION, ("/staging/a", None))

    with pytest.raises(sqlite3.IntegrityError):
        store.execute(_DECISION, ("/staging/a", None))


def test_destructive_op_columns_and_index(store: sqlite3.Connection) -> None:
    """The journal keeps its six columns and its date index; every line is appended, none is unique."""
    assert set(_columns(store, "destructive_op")) == {"id", "ts", "op", "path", "actor", "detail", "run_uid"}
    assert store.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_destructive_op_ts'"
    ).fetchall() == [("idx_destructive_op_ts",)]
    line = "INSERT INTO destructive_op (ts, op, path, actor) VALUES (1.0, 'delete', '/p', 'a')"
    store.execute(line)
    store.execute(line)
    assert store.execute("SELECT COUNT(*) FROM destructive_op").fetchone()[0] == 2

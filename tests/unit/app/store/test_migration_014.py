"""Unit tests for ``014_tunnels.sql`` — the tunnel store (K4b P2, DESIGN § 2.2, rulings O-1 A, O-2 A).

Additive: six new tables, no row of an existing table touched. The migration applies on a fresh
store and on a store one version behind, whose rows it keeps; the closed sets (state, block and closure reasons,
``resumes``, the rung names) are CHECKed; every child row goes with its tunnel
(``ON DELETE CASCADE``, the connection's ``foreign_keys=ON``).
"""

from __future__ import annotations

import shutil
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


def _scripts_up_to(tmp_path: Path, version: int) -> Path:
    """Copy the shipped scripts numbered at or below *version* into a directory of their own.

    Args:
        tmp_path: The test's temporary directory.
        version: The last migration to copy.

    Returns:
        The directory holding the copies.
    """
    scripts = tmp_path / f"scripts-{version}"
    scripts.mkdir(exist_ok=True)
    for script in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        if int(script.stem.split("_")[0]) <= version:
            shutil.copy(script, scripts / script.name)
    return scripts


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


@pytest.fixture
def store(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A fresh store migrated with every shipped script.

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


def test_a_fresh_store_has_the_six_tables_at_version_14(store: sqlite3.Connection) -> None:
    """Every table exists and ``user_version`` reads 21 (the latest, 021 on top)."""
    assert store.execute("PRAGMA user_version").fetchone()[0] == 21
    names = {row[0] for row in store.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert set(_TABLES) <= names


def test_the_store_before_keeps_its_rows(tmp_path: Path) -> None:
    """Applied on the store as the scripts before it leave it, the migration touches no existing row.

    Args:
        tmp_path: The test's temporary directory.
    """
    conn = open_db(tmp_path / "app.db")
    try:
        apply_migrations(conn, _scripts_up_to(tmp_path, 13))
        assert conn.execute("PRAGMA user_version").fetchone()[0] < 14
        conn.execute(
            "INSERT INTO account (id, name, email, role_id, created_at, updated_at)"
            " VALUES ('account-1', 'Alice', 'alice@example.test', 'household', 1.0, 1.0)"
        )
        conn.execute(
            "INSERT INTO suggestion_rejection (account_id, provider, provider_id, kind, rejected_at)"
            " VALUES ('account-1', 'tmdb', '42', 'movie', 2.0)"
        )
        conn.commit()
        before = {
            table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in ("account", "suggestion_rejection")
        }  # noqa: S608 — fixed names

        apply_migrations(conn, _scripts_up_to(tmp_path, 14))

        assert conn.execute("PRAGMA user_version").fetchone()[0] == 14
        after = {table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in before}  # noqa: S608 — fixed names
        assert after == before
    finally:
        conn.close()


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

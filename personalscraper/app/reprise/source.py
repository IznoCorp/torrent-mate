"""v0's files, read and never written: two stores opened ``mode=ro`` and the ingest tracker.

The stores are never migrated: they are read at the schema numbers production's v0 left them at, and
another number is refused. A file that is absent or unreadable is refused too, never read as empty.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from personalscraper.app.reprise.refusals import Refusal, RepriseRefused
from personalscraper.conf.environment import Environment, StoreName, store_filename
from personalscraper.ingest.tracker import tracker_file

#: The schema numbers of v0's stores this code knows how to read.
ACQUIRE_SCHEMA: Final = 24
LIBRARY_SCHEMA: Final = 16

#: The primary result code of « unable to open database file » (``SQLITE_CANTOPEN``).
_CANTOPEN: Final = 14

#: v0's trailers state, beside its stores.
_TRAILERS_FILE: Final = "trailers_state.json"

Row = Mapping[str, Any]


class LeftBehind(StrEnum):
    """What the reprise carries nothing of, counted in the report."""

    RUNS = "runs"
    DECISIONS = "decisions"
    INDEX_FILES = "index_files"
    REPAIR_QUEUE = "repair_queue"
    DELETED_TITLES = "deleted_titles"
    WATCHER_STATE = "watcher_state"
    DOWNLOAD_MARKS = "download_marks"
    QUOTAS = "quotas"
    AIRED_CACHE = "aired_cache"
    TRAILERS = "trailers"


#: The tables behind each count of what is left, by store.
_LEFT_IN_ACQUIRE: Final = {
    LeftBehind.WATCHER_STATE: "watch_state",
    LeftBehind.DOWNLOAD_MARKS: "download_marks",
    LeftBehind.QUOTAS: "cross_seed_quota",
    LeftBehind.AIRED_CACHE: "aired_episode",
}
_LEFT_IN_LIBRARY: Final = {
    LeftBehind.RUNS: "pipeline_run",
    LeftBehind.DECISIONS: "scrape_decision",
    LeftBehind.INDEX_FILES: "media_file",
    LeftBehind.REPAIR_QUEUE: "repair_queue",
    LeftBehind.DELETED_TITLES: "deleted_item",
}


@dataclass(frozen=True)
class V0Data:
    """What v0 holds, row by row.

    Attributes:
        follows: ``followed_series``, oldest first.
        wanted: ``wanted``, oldest first.
        obligations: ``seed_obligation``, oldest first.
        ratio_states: ``ratio_state``.
        cross_seeds: ``cross_seed_history``.
        journeys: ``staging_provenance``.
        journal: ``destructive_op``, oldest first.
        titles: ``media_item`` with its ``dispatch_path``, the earliest entry date first.
        ingested: The ingest tracker, hash to entry.
        aired: Follow rowid and season to the episode numbers v0's aired cache lists.
        read: Rows counted in each table read above, by table name, apart from the reading itself.
        left_behind: Rows of what is carried nothing of.
    """

    follows: tuple[Row, ...]
    wanted: tuple[Row, ...]
    obligations: tuple[Row, ...]
    ratio_states: tuple[Row, ...]
    cross_seeds: tuple[Row, ...]
    journeys: tuple[Row, ...]
    journal: tuple[Row, ...]
    titles: tuple[Row, ...]
    ingested: Mapping[str, Any]
    aired: Mapping[tuple[int, int], frozenset[int]]
    read: Mapping[str, int]
    left_behind: Mapping[LeftBehind, int]


def _connect(path: Path) -> sqlite3.Connection:
    """Open a v0 store ``mode=ro``.

    A WAL store its last writer closed may have no side file left, which some SQLite builds refuse
    to open read-only. With no ``-wal`` content there is nothing outside the main file, so it is
    then opened ``immutable``: still ``mode=ro``, and nothing is created beside it.

    Args:
        path: The store.

    Returns:
        The open connection, its first page read.

    Raises:
        sqlite3.Error: The file is no database, or cannot be opened.
    """
    uri = path.resolve().as_uri()
    conn = sqlite3.connect(f"{uri}?mode=ro", uri=True, isolation_level=None)
    try:
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        return conn
    except sqlite3.Error as exc:
        conn.close()
        wal = path.with_name(path.name + "-wal")
        # Only « cannot open »: a locked store has a writer, and ``immutable`` would read past it.
        if getattr(exc, "sqlite_errorcode", 0) & 0xFF != _CANTOPEN or (wal.exists() and wal.stat().st_size):
            raise
    return sqlite3.connect(f"{uri}?mode=ro&immutable=1", uri=True, isolation_level=None)


@contextmanager
def _store(path: Path, schema: int) -> Iterator[sqlite3.Connection]:
    """Hold one v0 store open, read-only, at the schema this code reads, in one read transaction.

    Args:
        path: The store.
        schema: The only ``user_version`` accepted.

    Yields:
        The connection, rows by name.

    Raises:
        RepriseRefused: The store is absent, unreadable or at another schema number.
    """
    if not path.is_file():
        raise RepriseRefused(Refusal.SOURCE_MISSING, path=str(path))
    try:
        conn = _connect(path)
    except sqlite3.Error as exc:
        raise RepriseRefused(Refusal.SOURCE_UNREADABLE, path=str(path), error=str(exc)) from exc
    try:
        found = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if found != schema:
            raise RepriseRefused(Refusal.SOURCE_SCHEMA, path=str(path), found=found, known=schema)
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        yield conn
    except sqlite3.Error as exc:
        raise RepriseRefused(Refusal.SOURCE_UNREADABLE, path=str(path), error=str(exc)) from exc
    finally:
        conn.close()


def _rows(conn: sqlite3.Connection, sql: str) -> tuple[Row, ...]:
    """Run one SELECT.

    Args:
        conn: The store.
        sql: The query.

    Returns:
        Its rows as plain mappings.
    """
    return tuple(dict(row) for row in conn.execute(sql))


def _count(conn: sqlite3.Connection, table: str) -> int:
    """Count a table's rows.

    Args:
        conn: The store.
        table: A table name of this module's own.

    Returns:
        How many rows it holds.
    """
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608 — fixed table names


def _json_object(path: Path) -> Mapping[str, Any]:
    """Read a JSON object file.

    Args:
        path: The file.

    Returns:
        The object.

    Raises:
        RepriseRefused: The file is absent, unreadable or not a JSON object.
    """
    if not path.is_file():
        raise RepriseRefused(Refusal.SOURCE_MISSING, path=str(path))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RepriseRefused(Refusal.SOURCE_UNREADABLE, path=str(path), error=str(exc)) from exc
    if not isinstance(data, dict):
        raise RepriseRefused(Refusal.SOURCE_UNREADABLE, path=str(path), error=type(data).__name__)
    return data


def _trailer_entries(path: Path) -> int:
    """Count the entries of v0's trailers state.

    Args:
        path: ``trailers_state.json``; a folder may hold none.

    Returns:
        How many entries it holds, ``0`` without the file.
    """
    if not path.is_file():
        return 0
    entries = _json_object(path).get("entries")
    return len(entries) if isinstance(entries, dict) else 0


def read_source(data_dir: Path) -> V0Data:
    """Read v0's data folder.

    Args:
        data_dir: v0's data folder; v0 is production, so its stores carry the bare names.

    Returns:
        What it holds.

    Raises:
        RepriseRefused: A file is absent or unreadable, or a store is at another schema number.
    """
    acquire_path = data_dir / store_filename(StoreName.ACQUIRE, Environment.PROD)
    library_path = data_dir / store_filename(StoreName.LIBRARY, Environment.PROD)
    with _store(acquire_path, ACQUIRE_SCHEMA) as acquire, _store(library_path, LIBRARY_SCHEMA) as library:
        ingested = _json_object(tracker_file(data_dir))
        aired: dict[tuple[int, int], set[int]] = {}
        for row in acquire.execute("SELECT followed_id, season, episode FROM aired_episode"):
            aired.setdefault((row["followed_id"], row["season"]), set()).add(row["episode"])
        read = {
            table: _count(acquire, table)
            for table in (
                "followed_series",
                "wanted",
                "seed_obligation",
                "ratio_state",
                "cross_seed_history",
                "staging_provenance",
            )
        }
        read |= {table: _count(library, table) for table in ("destructive_op", "media_item")}
        read["ingested_torrents"] = len(ingested)
        left_behind = {item: _count(acquire, table) for item, table in _LEFT_IN_ACQUIRE.items()}
        left_behind |= {item: _count(library, table) for item, table in _LEFT_IN_LIBRARY.items()}
        left_behind[LeftBehind.TRAILERS] = _trailer_entries(data_dir / _TRAILERS_FILE)
        return V0Data(
            follows=_rows(acquire, "SELECT * FROM followed_series ORDER BY id"),
            wanted=_rows(acquire, "SELECT * FROM wanted ORDER BY id"),
            obligations=_rows(acquire, "SELECT * FROM seed_obligation ORDER BY id"),
            ratio_states=_rows(acquire, "SELECT * FROM ratio_state ORDER BY tracker_name"),
            cross_seeds=_rows(acquire, "SELECT * FROM cross_seed_history ORDER BY searched_at"),
            journeys=_rows(acquire, "SELECT * FROM staging_provenance ORDER BY grabbed_at, info_hash"),
            journal=_rows(library, "SELECT * FROM destructive_op ORDER BY ts, id"),
            titles=_rows(
                library,
                "SELECT m.id, m.kind, m.title, m.external_ids_json, m.date_created, a.value AS folder"
                " FROM media_item m LEFT JOIN item_attribute a ON a.item_id = m.id AND a.key = 'dispatch_path'"
                " ORDER BY m.date_created, m.id",
            ),
            ingested=ingested,
            aired={key: frozenset(episodes) for key, episodes in aired.items()},
            read=read,
            left_behind=left_behind,
        )

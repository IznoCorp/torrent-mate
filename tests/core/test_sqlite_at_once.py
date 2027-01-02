"""The library's long reads cross from SQLite once, not once a file: a page asks several of them together."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import personalscraper.indexer.migrations as migrations
from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.core.sqlite import rows_at_once
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.duplicates import find_provider_id_duplicates
from personalscraper.indexer.episode_files import episode_files
from personalscraper.indexer.library_view import live_episode_pairs


class _Counting(sqlite3.Cursor):
    """A cursor that counts the rows handed over."""

    handed = 0

    def fetchone(self) -> Any:
        """Count one."""
        row = super().fetchone()
        _Counting.handed += row is not None
        return row

    def fetchall(self) -> list[Any]:
        """Count them all."""
        rows = super().fetchall()
        _Counting.handed += len(rows)
        return rows

    def __next__(self) -> Any:
        """Count one."""
        row = super().__next__()
        _Counting.handed += 1
        return row


class _Connection(sqlite3.Connection):
    """A connection whose cursors count."""

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        """Run a statement on a counting cursor."""
        return self.cursor(_Counting).execute(sql, parameters)


def _library(episodes: int) -> sqlite3.Connection:
    """A library of one show.

    Args:
        episodes: How many episodes it holds, a file each.

    Returns:
        The connection, whose rows are counted.
    """
    conn = sqlite3.connect(":memory:", factory=_Connection, isolation_level=None)
    apply_migrations(conn, Path(migrations.__file__).parent)
    conn.execute(
        "INSERT INTO media_item(id,kind,title,title_sort,year,category_id,external_ids_json,date_created,date_modified)"
        """ VALUES (1,'show','T','T',2020,'x','{"tvdb": {"series_id": "1"}}',1,1)"""
    )
    conn.execute("INSERT INTO disk(uuid,label,mount_path,is_mounted) VALUES ('u','D','/nowhere',1)")
    conn.execute("INSERT INTO path(disk_id,rel_path) VALUES (1,'series/T (2020)/Saison 01')")
    conn.execute("INSERT INTO season(id,item_id,number) VALUES (1,1,1)")
    for number in range(1, episodes + 1):
        conn.execute("INSERT INTO episode(id,season_id,number) VALUES (?,1,?)", (number, number))
        conn.execute("INSERT INTO media_release(id,episode_id) VALUES (?,?)", (number, number))
        conn.execute(
            "INSERT INTO media_file(release_id,path_id,filename,size_bytes,mtime_ns,scan_generation,last_verified_at)"
            " VALUES (?,1,?,1000000000,1,1,1)",
            (number, f"S01E{number:02}.mkv"),
        )
    return conn


@pytest.mark.parametrize("read", [live_episode_pairs, episode_files, find_provider_id_duplicates])
def test_a_read_of_every_file_hands_over_no_more_for_more_files(read: Callable[[sqlite3.Connection], Any]) -> None:
    """Each file was a change of thread for every other read of the page."""
    handed = []
    for episodes in (3, 30):
        conn = _library(episodes)
        _Counting.handed = 0
        read(conn)
        handed.append(_Counting.handed)

    assert handed[0] == handed[1]


def test_the_files_are_said_in_their_order_and_the_pairs_whole() -> None:
    """Gathered, they read as they did."""
    conn = _library(12)

    assert [one.first for one in episode_files(conn)] == list(range(1, 13))
    assert live_episode_pairs(conn) == {1: {(1, number) for number in range(1, 13)}}


def test_a_show_s_catalogue_is_handed_over_in_one_row_and_in_order() -> None:
    """Two hundred shows were two hundred times their episodes."""
    conn = sqlite3.connect(":memory:", factory=_Connection)
    conn.execute("CREATE TABLE catalogue_episode(provider, provider_id, season INT, episode INT, air_date, title)")
    conn.executemany(
        "INSERT INTO catalogue_episode VALUES ('tvdb','1',?,?,'2020-01-01',NULL)", [(2, 1), (1, 2), (1, 1)]
    )
    _Counting.handed = 0

    listed = CatalogueStore._stored(conn, ("tvdb", "1"))

    assert [(one.season, one.episode) for one in listed] == [(1, 1), (1, 2), (2, 1)]
    assert _Counting.handed == 1


def test_the_rows_keep_their_values_and_none_is_an_empty_list() -> None:
    """Whole numbers, accents, quotes and NULL cross as they are."""
    conn = sqlite3.connect(":memory:")

    assert rows_at_once(conn, "SELECT ?, ?, NULL", ('é "q"\x00', 2**63 - 1), width=3) == [
        ['é "q"\x00', 2**63 - 1, None]
    ]
    assert rows_at_once(conn, "SELECT 1 WHERE 0", width=1) == []


@pytest.mark.parametrize("value", [1700005188.912637, 2.0, float("inf")])
def test_a_decimal_is_refused_rather_than_rounded(value: float) -> None:
    """SQLite writes one on fifteen digits: an instant would lose its microseconds, and be written back so."""
    with pytest.raises(TypeError):
        rows_at_once(sqlite3.connect(":memory:"), "SELECT ?", (value,), width=1)


@pytest.mark.parametrize(
    ("sql", "error"),
    [("SELECT missing FROM media_file", "no such column"), ("SELECT CAST(x'ff41' AS TEXT)", "decode")],
)
def test_what_sqlite_refuses_is_refused_as_before(sql: str, error: str) -> None:
    """The same error, raised where the rows are read, and the transaction it was read in still stands."""
    conn = _library(1)
    conn.execute("BEGIN")
    conn.execute("UPDATE media_item SET title = 'U'")

    with pytest.raises(sqlite3.OperationalError, match=error):
        rows_at_once(conn, sql, width=1)

    assert conn.in_transaction
    conn.execute("ROLLBACK")
    assert conn.execute("SELECT title FROM media_item").fetchone() == ("T",)


def test_a_reader_that_writes_as_it_goes_reads_what_was_there_when_it_asked() -> None:
    """The rows are all in hand before the first is given: what the loop writes moves none of them."""
    conn = _library(6)
    conn.execute("BEGIN")
    read = []

    for file_id, name in rows_at_once(conn, "SELECT id, filename FROM media_file", width=2):
        read.append(name)
        conn.execute("DELETE FROM media_file WHERE id > ?", (file_id,))

    assert sorted(read) == [f"S01E{number:02}.mkv" for number in range(1, 7)]
    assert conn.in_transaction

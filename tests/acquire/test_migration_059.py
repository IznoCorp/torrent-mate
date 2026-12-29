"""Migration 059 of ``acquire.db``: the two reasons a corrected film's publication is refused for.

``cross_seed_pair`` is rebuilt, its CHECK being fixed at its creation. These tests pin that every row and column goes
through it, and that the column takes every issue the domain names.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import get_args

import pytest

from personalscraper.acquire.domain import CrossSeedUploadIssue
from personalscraper.acquire.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import SqliteMigrationError, apply_migrations

#: One row with every column of the table filled.
_ROW = (
    *("a" * 40, "c411", "error", "creation_failed", "Release", "upload", 1.5, 2.5, "switch", "b" * 40),
    *("c" * 40, 3.5, 4.5, "Duplicate", 1, "sheet_changed"),
)


def _shipped_upto(number: int, where: Path) -> Path:
    """Copy the shipped scripts numbered up to *number* into *where*.

    Args:
        number: The last script to keep.
        where: A directory that does not exist yet.

    Returns:
        *where*.
    """
    where.mkdir()
    for script in sorted(Path(_MIGRATIONS_DIR).glob("*.sql")):
        if int(script.name.split("_", 1)[0]) <= number:
            shutil.copy(script, where / script.name)
    return where


def _store_before(tmp_path: Path) -> sqlite3.Connection:
    """Open a store at 058 that holds one pair.

    Args:
        tmp_path: The test's directory.

    Returns:
        Its connection.
    """
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, _shipped_upto(58, tmp_path / "before"))
    conn.execute(f"INSERT INTO cross_seed_pair VALUES ({', '.join('?' * len(_ROW))})", _ROW)
    return conn


def test_a_pair_goes_through_with_every_column(tmp_path: Path) -> None:
    """The table's columns, their order and its row are what they were."""
    conn = _store_before(tmp_path)
    columns = conn.execute("PRAGMA table_info(cross_seed_pair)").fetchall()

    apply_migrations(conn, _shipped_upto(59, tmp_path / "at59"))

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 59
    assert conn.execute("PRAGMA table_info(cross_seed_pair)").fetchall() == columns
    assert conn.execute("SELECT * FROM cross_seed_pair").fetchall() == [_ROW]


def test_the_column_takes_every_issue_the_domain_names(tmp_path: Path) -> None:
    """An issue the CHECK refuses fails the worker in place of saying why nothing was sent."""
    conn = _store_before(tmp_path)
    apply_migrations(conn, _shipped_upto(59, tmp_path / "at59"))

    for issue in get_args(CrossSeedUploadIssue):
        conn.execute("UPDATE cross_seed_pair SET upload_issue = ?", (issue,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE cross_seed_pair SET upload_issue = 'another'")


def test_a_failure_before_the_end_leaves_the_store_as_it_was(tmp_path: Path) -> None:
    """The former table and its row are kept: the rebuild is one transaction."""
    conn = _store_before(tmp_path)
    broken = _shipped_upto(59, tmp_path / "broken")
    script = next(broken.glob("059_*.sql"))
    body = script.read_text(encoding="utf-8")
    renamed = "ALTER TABLE cross_seed_pair_new RENAME TO cross_seed_pair;\n"
    assert renamed in body
    script.write_text(body.replace(renamed, "INSERT INTO no_such_table VALUES (1);\n"), encoding="utf-8")

    with pytest.raises(SqliteMigrationError):
        apply_migrations(conn, broken)

    reopened = sqlite3.connect(tmp_path / "acquire.db")
    try:
        assert reopened.execute("PRAGMA user_version").fetchone()[0] == 58
        assert reopened.execute("SELECT * FROM cross_seed_pair").fetchall() == [_ROW]
    finally:
        reopened.close()

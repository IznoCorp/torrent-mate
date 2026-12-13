"""Unit tests for ``018_reclassification_chains.sql`` — the records older than 017 are read as chains.

017 made each record it found a medium of its own. A medium moved twice before it then held two
media, and the first claimed the place it had only passed through. 018 gives one ``medium`` to the
records whose paths chain them: a move out of the folder an earlier move put a folder in, the first
one out of it since.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite import apply_migrations, open_db

_INSERT_016 = "INSERT INTO reclassification (media_id, from_path, to_path, at) VALUES (?, ?, ?, ?)"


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


@pytest.fixture
def before(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A store as the scripts before 017 leave it.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The open connection.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _scripts_up_to(tmp_path, 16))
    try:
        yield conn
    finally:
        conn.close()


def test_the_records_whose_paths_chain_them_become_one_medium_s(before: sqlite3.Connection, tmp_path: Path) -> None:
    """Three moves of one folder are one medium's; a move out of the place it had left is another's."""
    moves = [
        ("/s/movies/Film", "/s/autres/Film"),
        ("/s/movies/Other", "/s/autres/Other"),
        ("/s/autres/Film", "/s/ebooks/Film"),
        # Out of ``autres`` after the first folder left it: another folder, put there by hand.
        ("/s/autres/Film", "/s/audio/Film"),
        ("/s/ebooks/Film", "/s/apps/Film"),
    ]
    for at, (from_path, to_path) in enumerate(moves, start=100):
        before.execute(_INSERT_016, (f"{at}".rjust(16, "a"), from_path, to_path, at))
    before.commit()

    apply_migrations(before, _scripts_up_to(tmp_path, 18))

    assert before.execute("PRAGMA user_version").fetchone()[0] == 18
    rows = before.execute("SELECT from_path, to_path, medium FROM reclassification ORDER BY id").fetchall()
    assert [(row[0], row[1]) for row in rows] == moves
    first, other, second, passed_by, third = [row[2] for row in rows]
    assert first == second == third
    assert len({first, other, passed_by}) == 3

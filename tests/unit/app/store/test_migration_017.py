"""Unit tests for ``017_reclassification_medium.sql`` — each reclassification record names its medium.

The table is rebuilt: ``medium`` links one medium's moves, ``id`` keeps their order, and ``media_id``
is ``TEXT`` (014 declared it ``INTEGER``, which read a ``mediaId`` of digits back as a number). Every
record 016 held is kept, oldest first, each as a medium of its own: its paths alone do not say that
two records are one medium's.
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


def test_the_records_before_are_kept_oldest_first_each_a_medium_of_its_own(
    before: sqlite3.Connection, tmp_path: Path
) -> None:
    """No record is lost nor reordered, and two are never taken for one medium's from their paths."""
    # Written out of order: the times, not the rows, say which move came first.
    before.execute(_INSERT_016, ("b" * 16, "/s/autres/Film", "/s/ebooks/Film", 200))
    before.execute(_INSERT_016, ("a" * 16, "/s/movies/Film", "/s/autres/Film", 100))
    before.commit()

    apply_migrations(before, _scripts_up_to(tmp_path, 17))

    assert before.execute("PRAGMA user_version").fetchone()[0] == 17
    rows = before.execute(
        "SELECT media_id, from_path, to_path, at, medium FROM reclassification ORDER BY id"
    ).fetchall()
    assert [tuple(row[:4]) for row in rows] == [
        ("a" * 16, "/s/movies/Film", "/s/autres/Film", 100),
        ("b" * 16, "/s/autres/Film", "/s/ebooks/Film", 200),
    ]
    media = [row[4] for row in rows]
    assert all(isinstance(medium, str) and medium for medium in media)
    assert media[0] != media[1]


def test_a_media_id_of_digits_reads_back_as_the_text_it_was(before: sqlite3.Connection, tmp_path: Path) -> None:
    """A record 014's ``INTEGER`` turned into a number gets its sixteen digits back; a new one is kept as written."""
    before.execute(_INSERT_016, ("0012345678901234", "/s/movies/Old", "/s/autres/Old", 100))
    before.commit()
    assert before.execute("SELECT typeof(media_id) FROM reclassification").fetchone()[0] == "integer"

    apply_migrations(before, _scripts_up_to(tmp_path, 17))
    before.execute(
        "INSERT INTO reclassification (medium, media_id, from_path, to_path, at) VALUES (?, ?, ?, ?, ?)",
        ("medium-1", "0000000000000042", "/s/movies/New", "/s/autres/New", 200),
    )

    rows = before.execute("SELECT media_id FROM reclassification ORDER BY id").fetchall()
    assert [row[0] for row in rows] == ["0012345678901234", "0000000000000042"]

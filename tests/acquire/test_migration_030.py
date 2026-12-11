"""Migration 030: ``download_marks.gone_announced`` (K5 P13, additive).

The mark that says « this hash was announced gone from the client » (``TorrentRemoved``), so a later
reconcile pass, or the web process after an application removal, never announces it twice.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from personalscraper.acquire._download_marks import DownloadMarksStore
from personalscraper.core.sqlite import apply_migrations

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"


def test_the_column_is_added_and_defaults_to_not_announced(tmp_path: Path) -> None:
    """A fresh store has the column, and a mark row written without it reads 0."""
    conn = sqlite3.connect(str(tmp_path / "acquire.db"))
    apply_migrations(conn, MIGRATIONS_DIR)

    columns = {row[1]: row for row in conn.execute("PRAGMA table_info('download_marks')")}
    conn.execute("INSERT INTO download_marks (info_hash) VALUES ('aa')")

    assert "gone_announced" in columns
    assert conn.execute("SELECT gone_announced FROM download_marks").fetchone()[0] == 0
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 30
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 30").fetchone() is not None


def test_a_029_store_keeps_its_marks(tmp_path: Path) -> None:
    """The script only adds: a mark written under 029 survives, not announced."""
    before = tmp_path / "scripts"
    before.mkdir()
    for script in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if int(script.name.split("_", 1)[0]) < 30:
            shutil.copy(script, before / script.name)
    conn = sqlite3.connect(str(tmp_path / "acquire.db"))
    apply_migrations(conn, before)
    conn.execute("INSERT INTO download_marks (info_hash, started_emitted) VALUES ('bb', 1)")
    conn.commit()

    apply_migrations(conn, MIGRATIONS_DIR)

    assert conn.execute("SELECT started_emitted, gone_announced FROM download_marks").fetchall() == [(1, 0)]


def test_the_gone_mark_is_claimed_once_per_hash(tmp_path: Path) -> None:
    """``try_mark_gone`` answers True to the first asker of a hash only; another hash is its own claim."""
    conn = sqlite3.connect(str(tmp_path / "acquire.db"), isolation_level=None)
    apply_migrations(conn, MIGRATIONS_DIR)
    marks = DownloadMarksStore(conn)

    assert marks.try_mark_gone("AABB") is True
    assert marks.try_mark_gone("aabb") is False
    assert marks.try_mark_gone("ccdd") is True


def test_the_gone_mark_leaves_the_other_marks_alone_and_goes_with_its_row(tmp_path: Path) -> None:
    """The claim does not touch the progress flags, and a mark no open row holds is pruned with it."""
    conn = sqlite3.connect(str(tmp_path / "acquire.db"), isolation_level=None)
    apply_migrations(conn, MIGRATIONS_DIR)
    marks = DownloadMarksStore(conn)
    marks.try_advance_threshold("aabb", 50)

    marks.try_mark_gone("aabb")

    mark = marks.get("aabb")
    assert mark is not None and (mark.last_threshold, mark.started_emitted, mark.completed_emitted) == (
        50,
        False,
        False,
    )
    assert marks.prune_stale([]) == 1
    assert marks.try_mark_gone("aabb") is True

"""A folder deleted then re-created under another spelling is indexed as the disk spells it (row 951).

A deleted folder's ``path`` rows stay while they hold retired file rows. The scoped refresh looked a
path up under its stored spellings first and asked the filesystem whether one « exists »: a filesystem
that ignores case says yes for the old spelling of a folder re-created under another, so the walk
started from the old spelling and the new folder's files were indexed under it. On a filesystem that
tells the two apart, the old spelling read gone and the new folder was not walked at all. The spelling
the disk lists now wins.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.dispatch.post_maintenance import run_scoped_refresh
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, seed_disk


@pytest.fixture
def library(tmp_path: Path, test_config):
    """A migrated indexer DB plus a config whose first disk is rooted in ``tmp_path``."""
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    disk = cfg.disks[0]
    mount = Path(disk.path)
    mount.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    seed_disk(conn, disk.id, mount)
    conn.close()
    return cfg, disk.id, mount, db_path


def _make_show(mount: Path, name: str, episode: str) -> Path:
    """Create a show folder holding one episode.

    Args:
        mount: The disk's scan root.
        name: The show folder's name.
        episode: The episode's file name.

    Returns:
        The show folder.
    """
    season = mount / "series" / name / "Season 01"
    season.mkdir(parents=True)
    (season / episode).write_bytes(b"x" * 2048)
    return mount / "series" / name


def _files(db_path: Path) -> list[tuple[str, str, bool]]:
    """Read every file row: its folder as stored, its name, whether it is live.

    Args:
        db_path: The index.

    Returns:
        The rows, sorted.
    """
    conn = sqlite3.connect(db_path)
    try:
        return [
            (str(rel), str(name), deleted is None)
            for rel, name, deleted in conn.execute(
                "SELECT p.rel_path, mf.filename, mf.deleted_at FROM media_file mf JOIN path p ON p.id = mf.path_id "
                "ORDER BY 1, 2"
            )
        ]
    finally:
        conn.close()


def test_a_folder_re_created_under_another_spelling_is_indexed_as_the_disk_spells_it(library) -> None:
    """The new folder's file is live under the spelling the disk lists; the old spelling holds retired rows only."""
    cfg, label, mount, db_path = library
    old = _make_show(mount, "show a (2020)", "Show.A.S01E01.mkv")
    run_scoped_refresh(cfg, label, [old])
    shutil.rmtree(old)
    run_scoped_refresh(cfg, label, [old])
    assert _files(db_path) == [("series/show a (2020)/Season 01", "Show.A.S01E01.mkv", False)]

    fresh = _make_show(mount, "Show A (2020)", "Show.A.S01E01.1080p.mkv")
    report = run_scoped_refresh(cfg, label, [fresh])

    assert report.scanned == [fresh]
    assert report.removed == []
    live = [(rel, name) for rel, name, alive in _files(db_path) if alive]
    assert live == [("series/Show A (2020)/Season 01", "Show.A.S01E01.1080p.mkv")]


def test_a_deleted_folder_typed_as_it_was_stored_still_retires_its_rows(library) -> None:
    """Nothing listed under any spelling: the stored spelling is the one looked up, and its rows are retired."""
    cfg, label, mount, db_path = library
    show = _make_show(mount, "Show A (2020)", "Show.A.S01E01.mkv")
    keep = _make_show(mount, "Show B (2021)", "Show.B.S01E01.mkv")
    run_scoped_refresh(cfg, label, [show, keep])
    shutil.rmtree(show)

    report = run_scoped_refresh(cfg, label, [mount / "series" / "SHOW A (2020)"])

    assert report.files_removed == 1
    assert _files(db_path) == [
        ("series/Show A (2020)/Season 01", "Show.A.S01E01.mkv", False),
        ("series/Show B (2021)/Season 01", "Show.B.S01E01.mkv", True),
    ]

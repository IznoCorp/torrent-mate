"""An NFO or an image written for a medium the index does not hold yet waits for it, and is never marked done unread.

105 of them were in four days: the scrape publishes before the scan that gives the folder its row, and no accented
folder was ever found, the disk listing its name decomposed.
"""

from __future__ import annotations

import json
import sqlite3
import time
import unicodedata
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.indexer.config import IndexerConfig
from personalscraper.indexer.outbox._drain import FAILED_RETRY_WINDOW_S, drain, lost_failed_rows
from tests.commands._e2e_helpers import make_synthetic_db, seed_disk, seed_owned_folder

_FOLDER = "films/Amélie (2001)"


@pytest.fixture
def mount(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A disk that answers mounted, holding one film's folder with its NFO and poster.

    Args:
        tmp_path: The test's folder.
        monkeypatch: The test's patches.

    Returns:
        Its mount point.
    """
    monkeypatch.setattr("personalscraper.indexer.outbox._apply.is_mounted", lambda _path: True)
    root = tmp_path / "disk"
    (root / _FOLDER).mkdir(parents=True)
    for name in ("Amélie.nfo", "poster.jpg"):
        (root / _FOLDER / name).write_text("x")
    return root


@pytest.fixture
def conn(tmp_path: Path, mount: Path) -> Iterator[sqlite3.Connection]:
    """The index, which knows the disk alone.

    Args:
        tmp_path: The test's folder.
        mount: The disk.

    Yields:
        The connection.
    """
    db = sqlite3.connect(make_synthetic_db(tmp_path), isolation_level=None)
    seed_disk(db, "Disk1", mount)
    yield db
    db.close()


def _publish(conn: sqlite3.Connection, op: str, rel_path: str, *, age: int = 0, **more: object) -> None:
    """Write a row of the outbox.

    Args:
        conn: The index.
        op: Its operation.
        rel_path: The file.
        age: How long ago, in seconds.
        more: The rest of its payload.
    """
    disk = conn.execute("SELECT id FROM disk").fetchone()[0]
    conn.execute(
        "INSERT INTO index_outbox (source, op, payload_json, created_at, status)"
        " VALUES ('scraper', ?, ?, ?, 'pending')",
        (op, json.dumps({"disk_id": disk, "rel_path": rel_path, **more}), int(time.time()) - age),
    )


def _states(conn: sqlite3.Connection) -> list[str]:
    """The state of each row of the outbox.

    Args:
        conn: The index.

    Returns:
        They, in order.
    """
    return [row[0] for row in conn.execute("SELECT status FROM index_outbox ORDER BY id")]


def _said(conn: sqlite3.Connection, item: int) -> tuple[str, bool]:
    """What the library says of a medium's NFO and poster.

    Args:
        conn: The index.
        item: The medium.

    Returns:
        The NFO's state and whether a poster is known.
    """
    nfo, artwork = conn.execute("SELECT nfo_status, artwork_json FROM media_item WHERE id = ?", (item,)).fetchone()
    return nfo, bool(json.loads(artwork or "{}").get("poster"))


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_what_was_written_before_the_medium_is_known_is_kept_for_it(
    conn: sqlite3.Connection, mount: Path, form: str
) -> None:
    """The rows wait; the medium learnt, in either spelling of its accents, the next drain applies them.

    Killed by: marking them done at the first drain, and by comparing the folder's name byte for byte.
    """
    _publish(conn, "nfo_write", f"{_FOLDER}/Amélie.nfo", tmdb_id=194)
    _publish(conn, "artwork_write", f"{_FOLDER}/poster.jpg", kind="poster")

    stats = drain(conn, IndexerConfig())
    assert (stats.waiting, stats.failed, _states(conn)) == (2, 0, ["pending", "pending"])

    item = seed_owned_folder(conn, Path(unicodedata.normalize(form, str(mount / _FOLDER))))
    assert drain(conn, IndexerConfig()).applied == 2
    assert _states(conn) == ["done", "done"]
    assert _said(conn, item) == ("valid", True)


def test_a_medium_that_never_comes_is_counted(conn: sqlite3.Connection) -> None:
    """Past the day a failed row is retried for, it fails and library-doctor counts it."""
    _publish(conn, "nfo_write", f"{_FOLDER}/Amélie.nfo", age=FAILED_RETRY_WINDOW_S + 60)

    assert drain(conn, IndexerConfig()).failed == 1
    assert _states(conn) == ["failed"]
    assert len(lost_failed_rows(conn, int(time.time()))) == 1


def test_a_file_gone_since_waits_for_nothing(conn: sqlite3.Connection) -> None:
    """Its folder was renamed or deleted: there is nothing left to say of it."""
    _publish(conn, "nfo_write", "films/Le Fabuleux Destin (2001)/x.nfo")

    drain(conn, IndexerConfig())

    assert _states(conn) == ["done"]


def test_an_episodes_nfo_says_nothing_of_its_show(conn: sqlite3.Connection, mount: Path) -> None:
    """The show is known by its own folder: the season's row ends at once and the show keeps its NFO's state."""
    season = mount / "series" / "Le Bureau (2015)" / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E01.nfo").write_text("x")
    show = seed_owned_folder(conn, season.parent)
    _publish(conn, "nfo_write", "series/Le Bureau (2015)/Saison 01/S01E01.nfo")

    drain(conn, IndexerConfig())

    assert _states(conn) == ["done"]
    assert _said(conn, show) == ("missing", False)


def test_a_row_that_waits_stops_no_other(conn: sqlite3.Connection, mount: Path) -> None:
    """More rows waiting than a batch holds: those after them are applied in the same drain."""
    for number in range(120):
        _publish(conn, "artwork_write", f"{_FOLDER}/{number}/poster.jpg", kind="poster")
        (mount / _FOLDER / str(number)).mkdir()
        (mount / _FOLDER / str(number) / "poster.jpg").write_text("x")
    folder = mount / "films" / "Heat (1995)"
    folder.mkdir()
    (folder / "Heat.nfo").write_text("x")
    item = seed_owned_folder(conn, folder)
    _publish(conn, "nfo_write", "films/Heat (1995)/Heat.nfo")

    stats = drain(conn, IndexerConfig())

    assert (stats.waiting, stats.applied) == (120, 1)
    assert _said(conn, item)[0] == "valid"

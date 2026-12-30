"""A medium is described by its own folder, whatever folder below it a file is read in, and in whatever order.

Regression for the dev audit's D2: « Pinky and the Brain » (``Minus et Cortex (1995)``) was
indexed ``nfo_status='missing'`` with every artwork flag false although ``tvshow.nfo`` and
``poster.jpg`` sit at the show's root. Its ``extrafanart/`` folder (Kodi's extra backdrops) is
linked to the show's release, so enriching one of its files scanned the folder for an NFO,
found none and overwrote the status the root's files had just set. « Victorious » lost its own the
same way to an episode kept in a release folder (2026-12-30), and a film would to its ``CD1`` or ``BDMV``.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.scanner._modes import _enrich_one_file, _scan_disk_enrich
from personalscraper.indexer.schema import DiskRow

MIGRATIONS_DIR = Path(__file__).parent.parent.parent.parent / "personalscraper" / "indexer" / "migrations"

_NFO = "<tvshow><title>Show</title><uniqueid type='tvdb' default='true'>72880</uniqueid></tvshow>"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB seeded with the full migration chain.

    Returns:
        The connection.
    """
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, MIGRATIONS_DIR)
    return c


def _seed_show(conn: sqlite3.Connection) -> int:
    """Insert one anime show row.

    Args:
        conn: The index connection.

    Returns:
        Its ``media_item`` id.
    """
    cursor = conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, category_id, date_created, date_modified) "
        "VALUES ('show', 'Show', 'show', 'anime', 1, 1)"
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _seed_file(conn: sqlite3.Connection, path: Path) -> int:
    """Insert the ``media_file`` row of a file (the enrich pass reads only its id and path).

    Args:
        conn: The index connection.
        path: The file on disk.

    Returns:
        Its ``media_file`` id.
    """
    disk = conn.execute(
        "INSERT INTO disk (uuid, label, mount_path, last_seen_at, is_mounted, unreachable_strikes) "
        "VALUES ('u', 'D', '/d', 1, 1, 0) ON CONFLICT(uuid) DO UPDATE SET label = label RETURNING id"
    ).fetchone()[0]
    path_id = conn.execute(
        "INSERT INTO path (disk_id, rel_path) VALUES (?, ?) ON CONFLICT(disk_id, rel_path) DO UPDATE "
        "SET rel_path = rel_path RETURNING id",
        (disk, str(path.parent)),
    ).fetchone()[0]
    cursor = conn.execute(
        "INSERT INTO media_file (path_id, filename, size_bytes, mtime_ns, scan_generation, last_verified_at) "
        "VALUES (?, ?, 1, 1, 1, ?)",
        (path_id, path.name, int(time.time())),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


_FILM_NFO = "<movie><title>Film</title><uniqueid type='tmdb' default='true'>949</uniqueid></movie>"


@pytest.mark.parametrize("last", ["own folder last", "folder below last"])
@pytest.mark.parametrize(
    ("kind", "nfo", "below"),
    [
        ("show", "tvshow.nfo", "extrafanart/72880-1.jpg"),
        ("show", "tvshow.nfo", "Saison 01/S01E01 - Pilot.mkv"),
        ("show", "tvshow.nfo", "Show.S01.MULTi.1080p.WEB-GRP/Show.S01E20.mkv"),
        ("show", "tvshow.nfo", "Saison 01/Show.S01E20.MULTi-GRP/Show.S01E20.mkv"),
        ("movie", "Film.nfo", "CD1/film.cd1.avi"),
        ("movie", "Film.nfo", "BDMV/STREAM/00001.m2ts"),
        ("movie", "Film.nfo", "Film.1995.MULTi.1080p-GRP/film.mkv"),
    ],
)
def test_a_medium_is_described_by_its_own_folder_in_any_order(
    conn: sqlite3.Connection, tmp_path: Path, kind: str, nfo: str, below: str, last: str
) -> None:
    """Its NFO, its poster and its trailer stay known after a file of any folder below it."""
    folder = tmp_path / "Medium (1995)"
    (folder / below).parent.mkdir(parents=True)
    (folder / below).write_bytes(b"x")
    (folder / nfo).write_text(_NFO if kind == "show" else _FILM_NFO, encoding="utf-8")
    (folder / "poster.jpg").write_bytes(b"jpg")
    trailer = folder / ("Trailers/Medium-trailer.mp4" if kind == "show" else "Medium (1995)-trailer.mp4")
    trailer.parent.mkdir(exist_ok=True)
    trailer.write_bytes(b"x" * 200_000)
    item = _seed_show(conn)
    conn.execute("UPDATE media_item SET kind = ? WHERE id = ?", (kind, item))
    cache: dict = {}

    files = ["poster.jpg", below]
    for relative in files if last == "folder below last" else reversed(files):
        path = folder / relative
        _enrich_one_file(conn, _seed_file(conn, path), path, item, None, folder, cache)

    status, artwork = conn.execute("SELECT nfo_status, artwork_json FROM media_item WHERE id = ?", (item,)).fetchone()
    assert status == "valid"
    assert '"poster":true' in artwork
    assert conn.execute("SELECT count(*) FROM item_attribute WHERE key = 'trailer_found'").fetchone() == (1,)


def _enrich_pass(conn: sqlite3.Connection, mount: Path) -> None:
    """Run one enrich pass over the seeded disk.

    Args:
        conn: The index connection.
        mount: Its mount point.
    """
    disk = DiskRow(
        id=conn.execute("SELECT id FROM disk").fetchone()[0],
        uuid="u",
        label="D",
        mount_path=str(mount),
        last_seen_at=1,
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )
    _scan_disk_enrich(conn, disk, None, time.monotonic(), [False], 0)


@pytest.mark.parametrize("folder_there", [True, False], ids=["there", "gone"])
def test_a_medium_already_spoilt_is_put_right_by_the_next_enrich_pass(
    conn: sqlite3.Connection, tmp_path: Path, folder_there: bool
) -> None:
    """Every file of it is stamped, none is due: its folder is read again. One that is gone says nothing."""
    show = tmp_path / "anime" / "Show (1995)"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text(_NFO, encoding="utf-8")
    (show / "poster.jpg").write_bytes(b"jpg")
    file_id = _seed_file(conn, show / "poster.jpg")
    conn.execute("UPDATE media_file SET enriched_at = ? WHERE id = ?", (int(time.time()) + 1_000, file_id))
    item = _seed_show(conn)
    conn.execute("UPDATE media_item SET nfo_status = 'missing', artwork_json = '{\"poster\":false}'")
    recorded = show if folder_there else tmp_path / "anime" / "Gone (1995)"
    conn.executemany(
        "INSERT INTO item_attribute (item_id, key, value) VALUES (?, ?, ?)",
        [(item, "dispatch_path", str(recorded)), (item, "trailer_found", "/kept")],
    )

    _enrich_pass(conn, tmp_path)

    status, artwork = conn.execute("SELECT nfo_status, artwork_json FROM media_item").fetchone()
    assert (status, '"poster":true' in artwork) == (("valid", True) if folder_there else ("missing", False))
    trailers = conn.execute("SELECT count(*) FROM item_attribute WHERE key = 'trailer_found'").fetchone()
    assert trailers == (0 if folder_there else 1,), "the trailer is read with the rest"

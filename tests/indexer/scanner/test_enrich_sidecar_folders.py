"""A show's artwork sidecar folders never rewrite the show's NFO status and artwork.

Regression for the dev audit's D2: « Pinky and the Brain » (``Minus et Cortex (1995)``) was
indexed ``nfo_status='missing'`` with every artwork flag false although ``tvshow.nfo`` and
``poster.jpg`` sit at the show's root. Its ``extrafanart/`` folder (Kodi's extra backdrops) is
linked to the show's release, so enriching one of its files scanned the folder for an NFO,
found none and overwrote the status the root's files had just set.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.scanner._modes import _enrich_one_file, _resolve_item_root_dir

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


@pytest.mark.parametrize("folder", ["extrafanart", "extrathumbs", "Extrafanart"])
def test_an_artwork_sidecar_folder_drives_no_item_state(tmp_path: Path, folder: str) -> None:
    """A file inside Kodi's extra-artwork folders names no directory to read an item's NFO from."""
    assert _resolve_item_root_dir(tmp_path / "Show (1995)" / folder / "72880-1.jpg") is None


def test_enriching_a_sidecar_file_keeps_the_nfo_status_the_root_set(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """The root's files set ``valid`` and the poster; a file of ``extrafanart/`` enriched after leaves both."""
    show = tmp_path / "Show (1995)"
    (show / "extrafanart").mkdir(parents=True)
    (show / "tvshow.nfo").write_text(_NFO, encoding="utf-8")
    (show / "poster.jpg").write_bytes(b"jpg")
    (show / "extrafanart" / "72880-1.jpg").write_bytes(b"jpg")
    item = _seed_show(conn)
    cache: dict = {}

    for relative in ("poster.jpg", "extrafanart/72880-1.jpg"):
        path = show / relative
        _enrich_one_file(conn, _seed_file(conn, path), path, item, None, cache)

    status, artwork = conn.execute("SELECT nfo_status, artwork_json FROM media_item WHERE id = ?", (item,)).fetchone()
    assert status == "valid"
    assert '"poster":true' in artwork

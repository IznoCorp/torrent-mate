"""An ``app.db`` that already holds the devices takes what the remote keeps of a queue (``059``)."""

from __future__ import annotations

import shutil
from pathlib import Path

from personalscraper.app.store.store import _MIGRATIONS_DIR, AppStore
from personalscraper.core.sqlite import apply_migrations, open_db

#: The version an installed file stood at when the remote arrived.
_INSTALLED = 58


def test_an_installed_file_keeps_its_device_and_can_hold_its_queue(tmp_path: Path) -> None:
    """A file already past ``056`` never runs it again: the column must come by a migration of its own.

    Args:
        tmp_path: The test's temporary directory.
    """
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for script in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        if int(script.stem.split("_")[0]) <= _INSTALLED:
            shutil.copy(script, scripts / script.name)
    db_path = tmp_path / "app.db"
    conn = open_db(db_path)
    try:
        apply_migrations(conn, scripts)
        conn.execute("INSERT INTO plex_device (machine_id, name, seen_at) VALUES ('tv', 'Television', 1.0)")
        conn.commit()
        device = conn.execute("SELECT id FROM plex_device").fetchone()[0]
    finally:
        conn.close()

    store = AppStore(db_path)
    try:
        assert store.playback.held_queue(device) is None
        store.playback.hold_queue(device, "[1]")
        assert store.playback.held_queue(device) == "[1]"
    finally:
        store.close()

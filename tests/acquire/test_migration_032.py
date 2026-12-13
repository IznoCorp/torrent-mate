"""Tests for ``acquire.db`` migration 032: a cross-seed pair's own absence clock."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.core.sqlite import apply_migrations

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"


def test_a_031_store_opens_at_032_with_its_pairs_unchanged(tmp_path: Path) -> None:
    """A pair written under 031 reads the same once migrated, never seen absent."""
    before = tmp_path / "scripts"
    before.mkdir()
    for script in MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) <= 31:
            shutil.copy(script, before / script.name)
    db_path = tmp_path / "acquire.db"
    old = sqlite3.connect(str(db_path))
    apply_migrations(old, before)
    old.execute(
        "INSERT INTO cross_seed_pair (source_hash, tracker, state, via, at, entry_hash)"
        " VALUES ('aa', 'v3x', 'active', 'search', 10.5, 'bb')"
    )
    old.commit()
    rows = old.execute("SELECT * FROM cross_seed_pair").fetchall()
    assert old.execute("PRAGMA user_version").fetchone()[0] == 31
    old.close()

    store = ConcreteAcquireStore(db_path)
    pair = store.cross_seed_pairs.get("aa", "v3x")
    store.close()

    assert pair is not None
    assert (pair.state, pair.entry_hash, pair.absent_since) == ("active", "bb", None)
    new = sqlite3.connect(str(db_path))
    assert new.execute("PRAGMA user_version").fetchone()[0] >= 32
    assert new.execute("SELECT 1 FROM schema_version WHERE version = 32").fetchone() is not None
    assert [row[: len(rows[0])] for row in new.execute("SELECT * FROM cross_seed_pair")] == rows
    new.close()

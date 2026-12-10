"""Tests for ``acquire.db`` migration 036: a pair's upload issue also takes ``audio_codec_unknown``."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.core.sqlite import apply_migrations

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"

_INSERT = "INSERT INTO cross_seed_pair (source_hash, tracker, upload_issue) VALUES (?, 'c', ?)"
_PAIR = (
    "source_hash, tracker, state, reason, candidate, via, at, stopped_at, stop_cause, entry_hash, "
    "attempt_hash, attempt_at, absent_since, tracker_reason, upload_issue, adopted"
)


def _before(tmp_path: Path) -> sqlite3.Connection:
    """Return a database migrated up to 035, the scripts after it left out."""
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for script in MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name.split("_")[0]) < 36:
            shutil.copy(script, scripts / script.name)
    conn = sqlite3.connect(str(tmp_path / "acquire.db"))
    apply_migrations(conn, scripts)
    return conn


def test_a_store_before_036_keeps_every_pair(tmp_path: Path) -> None:
    """Every pair reads the same once migrated, its upload issue included."""
    old = _before(tmp_path)
    for index, issue in enumerate(("interrupted", "quality_unknown", None)):
        old.execute(
            "INSERT INTO cross_seed_pair (source_hash, tracker, state, reason, upload_issue, tracker_reason, adopted)"
            " VALUES (?, 'c411', 'error', 'creation_failed', ?, 'words', 1)",
            (f"s{index}", issue),
        )
    old.commit()
    pairs = old.execute(f"SELECT {_PAIR} FROM cross_seed_pair ORDER BY source_hash").fetchall()  # noqa: S608
    with pytest.raises(sqlite3.IntegrityError):
        old.execute(_INSERT, ("n", "audio_codec_unknown"))
    old.close()

    new = sqlite3.connect(str(tmp_path / "acquire.db"))
    apply_migrations(new, MIGRATIONS_DIR)
    assert new.execute("SELECT 1 FROM schema_version WHERE version = 36").fetchone() is not None
    assert new.execute(f"SELECT {_PAIR} FROM cross_seed_pair ORDER BY source_hash").fetchall() == pairs  # noqa: S608
    new.execute(_INSERT, ("n", "audio_codec_unknown"))
    with pytest.raises(sqlite3.IntegrityError):
        new.execute(_INSERT, ("m", "codec"))
    new.close()

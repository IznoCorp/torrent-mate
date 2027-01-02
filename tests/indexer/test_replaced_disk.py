"""A library disk that died and was replaced by an empty one: nothing is concluded before it is said."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.conf.models.disks import DiskConfig
from personalscraper.indexer import merkle
from personalscraper.indexer.commands import _bootstrap
from personalscraper.indexer.commands._bootstrap import ReplacedDiskRefused, adopt_replaced_disk
from tests.indexer.test_cli import _make_conn

OLD, NEW, OTHER = "OLD-VOLUME", "NEW-VOLUME", "OTHER-VOLUME"


@pytest.fixture
def index(tmp_path: Path) -> sqlite3.Connection:
    """An index of two disks, the first holding one file of a film."""
    conn = _make_conn(tmp_path / "library.db")
    for uuid, label in ((OLD, "one"), (OTHER, "two")):
        conn.execute(
            "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes)"
            " VALUES (?, ?, ?, 1, 'root', 1, 2)",
            (uuid, label, str(tmp_path / label)),
        )
        (tmp_path / label).mkdir()
    return conn


@pytest.fixture
def volume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Each disk's folder read as a mounted volume of its own; the first one's holds another identity."""
    monkeypatch.setattr(_bootstrap, "_resolve_volume_root", lambda path: Path(path))
    monkeypatch.setattr(_bootstrap, "is_mounted", lambda path: Path(path).is_dir())
    (tmp_path / "one" / merkle.SENTINEL_FILENAME).write_text(NEW)
    return tmp_path / "one"


def _disk(path: Path) -> DiskConfig:
    return DiskConfig(id=path.name, path=path, categories=["movies"])


def _row(conn: sqlite3.Connection, label: str) -> tuple[object, ...]:
    return tuple(
        conn.execute(
            "SELECT uuid, merkle_root, is_mounted, unreachable_strikes FROM disk WHERE label = ?", (label,)
        ).fetchone()
    )


def test_a_replacement_named_by_hand_takes_the_disk_s_place(index: sqlite3.Connection, volume: Path) -> None:
    """Its row keeps its files: the scan that follows counts what is missing, as on any disk."""
    with closing(index):
        adopt_replaced_disk(index, _disk(volume))
        assert _row(index, "one") == (NEW, None, 1, 0)
        assert _row(index, "two") == (OTHER, "root", 1, 2)


def test_the_disk_the_index_knows_is_not_a_replacement(index: sqlite3.Connection, volume: Path) -> None:
    """Asked by mistake, nothing changes."""
    (volume / merkle.SENTINEL_FILENAME).write_text(OLD)
    with closing(index), pytest.raises(ReplacedDiskRefused, match="same"):
        adopt_replaced_disk(index, _disk(volume))


def test_another_disk_of_the_library_is_never_taken_for_it(index: sqlite3.Connection, volume: Path) -> None:
    """Two disks mounted in each other's place: one would be read as emptied."""
    (volume / merkle.SENTINEL_FILENAME).write_text(OTHER)
    with closing(index):
        with pytest.raises(ReplacedDiskRefused, match="two"):
            adopt_replaced_disk(index, _disk(volume))
        assert _row(index, "one")[0] == OLD


def test_a_disk_that_is_away_is_not_replaced(index: sqlite3.Connection, volume: Path, tmp_path: Path) -> None:
    """Its path would lead to the system disk."""
    with closing(index):
        (volume / merkle.SENTINEL_FILENAME).unlink()
        volume.rmdir()
        with pytest.raises(ReplacedDiskRefused, match="not mounted"):
            adopt_replaced_disk(index, _disk(volume))
        assert _row(index, "one")[0] == OLD

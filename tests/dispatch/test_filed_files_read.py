"""``read_filed_files``: the quality of what was just filed is read at once, and in nobody's way.

The scan of a filing opens no file: a film filed on a Monday read « non lue » until the weekly enrichment.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.post_maintenance import read_filed_files, run_scoped_refresh
from personalscraper.indexer.db import indexer_lock
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.schema import MediaStreamRow
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, seed_disk


@pytest.fixture
def library(tmp_path: Path, test_config):
    """A migrated index holding two films nobody read, on a disk rooted in ``tmp_path``.

    Returns:
        The configuration, the disk's label, the two film folders and the index's path.
    """
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path)
    disk = config.disks[0]
    folders = []
    for name in ("Heat (1995)", "Ronin (1998)"):
        folder = Path(disk.path) / "films" / name
        folder.mkdir(parents=True)
        (folder / f"{name}.mkv").write_bytes(b"x" * 2048)
        folders.append(folder)
    with closing(sqlite3.connect(db_path)) as conn:
        seed_disk(conn, disk.id, Path(disk.path))
    run_scoped_refresh(config, disk.id, folders)
    return config, disk.id, folders, db_path


class _Reader:
    """A media reader that answers one 4K video, and looks at the index's locks while it reads."""

    def __init__(self, db_path: Path) -> None:
        """Hold the index.

        Args:
            db_path: The index.
        """
        self._db_path = db_path
        self.read: list[str] = []

    def extract_streams(self, path: Path) -> list[MediaStreamRow]:
        """Read a file, as another filing writes the index.

        Args:
            path: The file.

        Returns:
            Its video.
        """
        with indexer_lock(self._db_path, timeout=0), closing(sqlite3.connect(self._db_path, timeout=0)) as other:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        self.read.append(path.name)
        return [
            MediaStreamRow(
                id=0,
                file_id=0,
                idx=0,
                kind="video",
                codec="hevc",
                lang=None,
                channels=None,
                width=3840,
                height=2160,
                duration_ms=None,
                bitrate=None,
            )
        ]


@pytest.fixture
def reader(library, monkeypatch: pytest.MonkeyPatch) -> _Reader:
    """Put the fake reader in the place of the real one.

    Returns:
        The reader.
    """
    fake = _Reader(library[3])
    monkeypatch.setattr("personalscraper.indexer.scanner._modes.MediaInfoWrapper", lambda **_: fake)
    return fake


def _qualities(db_path: Path) -> dict[str, int | None]:
    """Read the height known of each file.

    Args:
        db_path: The index.

    Returns:
        The height of its video by file name, ``None`` while unread.
    """
    with closing(sqlite3.connect(db_path)) as conn:
        return dict(
            conn.execute(
                "SELECT mf.filename, ms.height FROM media_file mf LEFT JOIN media_stream ms ON ms.file_id = mf.id"
            )
        )


def test_only_the_filed_film_is_read_and_the_pages_are_told(library, reader: _Reader) -> None:
    """The film filed gets its quality, its neighbour is not opened; no lock is held while a file is read."""
    config, label, (heat, _ronin), db_path = library
    told: list[LibraryEpisodesCorrected] = []
    bus = EventBus()
    bus.subscribe(LibraryEpisodesCorrected, told.append)

    read_filed_files(config, {label: {heat}}, event_bus=bus)

    assert reader.read == ["Heat (1995).mkv"]
    assert _qualities(db_path) == {"Heat (1995).mkv": 2160, "Ronin (1998).mkv": None}
    assert [event.files for event in told] == [1]


def test_a_film_already_read_is_not_opened_again(library, reader: _Reader) -> None:
    """A second look opens nothing and tells nobody."""
    config, label, (heat, _ronin), _db_path = library
    read_filed_files(config, {label: {heat}}, event_bus=EventBus())
    told: list[LibraryEpisodesCorrected] = []
    bus = EventBus()
    bus.subscribe(LibraryEpisodesCorrected, told.append)

    read_filed_files(config, {label: {heat}}, event_bus=bus)

    assert reader.read == ["Heat (1995).mkv"]
    assert told == []


def test_what_the_budget_leaves_waits_for_the_weekly_pass(library, reader: _Reader) -> None:
    """No time left: nothing is opened, and the file stays to be read."""
    config, label, folders, db_path = library

    read_filed_files(config, {label: set(folders)}, event_bus=EventBus(), budget_seconds=0)

    assert reader.read == []
    assert set(_qualities(db_path).values()) == {None}


def test_a_failure_never_reaches_the_filing(library, monkeypatch: pytest.MonkeyPatch) -> None:
    """The index cannot be read: it is logged, the filing stands."""
    config, label, (heat, _ronin), _db_path = library

    def broken(*_: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("personalscraper.dispatch.post_maintenance._scopes_of", broken)

    read_filed_files(config, {label: {heat}}, event_bus=EventBus())

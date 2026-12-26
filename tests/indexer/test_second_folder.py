"""An id two folders name: the medium keeps its own folder, and the full scan alone says the id is held twice.

The index's folder of a medium is what the deletions, the obligations and the dispatch read: a scan that moves it to
whichever folder it read last points them at a copy. A temporary disk and an in-memory index only.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.duplicates import find_provider_id_duplicates, item_copies
from personalscraper.indexer.release_linker import find_item_for_path
from personalscraper.indexer.repos import disk_repo, item_repo
from personalscraper.indexer.scanner import ScanMode, scan
from personalscraper.indexer.scanner._modes._item_stage import stage_library_items
from personalscraper.indexer.scanner._modes.enrich import _enrich_one_file
from personalscraper.indexer.schema import DiskRow
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_MIGRATIONS = Path(__file__).resolve().parents[2] / "personalscraper" / "indexer" / "migrations"
_ORIGINAL = "Northern Lights (2025)"
# Sorted after the original: the last folder read is the copy.
_COPY = "Northern Lights copie (2025)"


def _show(root: Path, name: str, episodes: tuple[int, ...], *, tvdb: str = "4242", season: int = 1) -> Path:
    """Write a show's folder.

    Args:
        root: The category folder.
        name: The media folder.
        episodes: Its episodes, one video each.
        tvdb: The id its NFO names, empty for a folder with no NFO.
        season: The season holding them.

    Returns:
        The folder.
    """
    folder = root / name
    season_dir = folder / f"Saison {season:02d}"
    season_dir.mkdir(parents=True)
    if tvdb:
        (folder / "tvshow.nfo").write_text(
            f'<tvshow><title>Northern Lights</title><uniqueid type="tvdb">{tvdb}</uniqueid></tvshow>'
        )
    for number in episodes:
        stem = f"S{season:02d}E{number:02d} - Part {number}"
        (season_dir / f"{stem}.mkv").write_bytes(b"\x00" * (1000 + number))
        (season_dir / f"{stem}.nfo").write_text(f"<episodedetails><title>Part {number}</title></episodedetails>")
    return folder


def _disk_row(root: Path) -> DiskRow:
    """The index row of the test's disk.

    Args:
        root: Its mount point.

    Returns:
        The row.
    """
    return DiskRow(
        id=0,
        uuid="disk1",
        label="disk1",
        mount_path=str(root),
        last_seen_at=0,
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )


class _Library:
    """A disk of one category and its index."""

    def __init__(self, tmp_path: Path) -> None:
        """Lay the disk and open the index.

        Args:
            tmp_path: The test's directory.
        """
        self.disk = tmp_path / "Disk1"
        self.series = self.disk / "series"
        self.series.mkdir(parents=True)
        self.config = Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "torrents",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[DiskConfig(id="disk1", path=self.disk, categories=["tv_shows"])],
            categories={"tv_shows": CategoryConfig(folder_name="series")},
            staging_dirs=CANONICAL_STAGING_DIRS,
        )
        self.conn = sqlite3.connect(":memory:", isolation_level=None)
        apply_migrations(self.conn, _MIGRATIONS)
        disk_repo.insert(self.conn, _disk_row(self.disk))
        self.generation = 0

    def index(self) -> None:
        """Run « Indexer la médiathèque »: the full scan, no enrich pass."""  # french-ok: the button's own name
        self.generation += 1
        disk = disk_repo.get_by_label(self.conn, "disk1")
        assert disk is not None
        result = scan(
            disks=[disk],
            mode=ScanMode.full,
            generation=self.generation,
            conn=self.conn,
            config=self.config,
            event_bus=EventBus(),
        )
        assert result.status == "ok"

    def own_folder(self) -> list[str]:
        """The folder each medium is recorded in.

        Returns:
            The folders' names, by item.
        """
        rows = self.conn.execute("SELECT value FROM item_attribute WHERE key = 'dispatch_path' ORDER BY item_id")
        return [Path(row[0]).name for row in rows]


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Library:
    """The disk, holding the original folder, scanned once.

    Args:
        tmp_path: The test's directory.
        monkeypatch: Skips the disk's identity file, which lies at the volume's root.

    Returns:
        The library.
    """
    monkeypatch.setattr("personalscraper.indexer.scanner.guard_disk_mounted", lambda disk: None)
    one = _Library(tmp_path)
    _show(one.series, _ORIGINAL, (1, 2, 3))
    one.index()
    return one


def test_a_scan_leaves_the_medium_in_its_own_folder_and_says_the_double(library: _Library) -> None:
    """The folder read last does not become the medium's, and the double shows without an enrich pass.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The folder read last does not become the medium's, and the double shows without an enrich pass.
    """
    _show(library.series, _COPY, (1, 4))
    library.index()

    assert library.own_folder() == [_ORIGINAL]
    (group,) = find_provider_id_duplicates(library.conn)
    assert (group.provider, group.provider_id, len(group.rows)) == ("tvdb", "4242", 1)
    copies = {copy.folder: sorted(file.name for file in copy.files) for copy in item_copies(library.conn, 1)}
    assert set(copies) == {f"series/{_ORIGINAL}", f"series/{_COPY}"}
    assert [name for name in copies[f"series/{_COPY}"] if name.endswith(".mkv")] == [
        "Saison 01/S01E01 - Part 1.mkv",
        "Saison 01/S01E04 - Part 4.mkv",
    ]
    # The episode only the copy holds is one of the show's, with its title.
    assert library.conn.execute("SELECT title FROM episode WHERE number = 4").fetchone()[0] == "Part 4"


def test_a_copy_sorted_before_the_original_changes_nothing(library: _Library) -> None:
    """The names' order decides nothing.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The names' order decides nothing.
    """
    _show(library.series, "Aurora (2025)", (1,))
    library.index()
    library.index()

    assert library.own_folder() == [_ORIGINAL]
    assert library.conn.execute("SELECT title FROM media_item").fetchone()[0] == "Northern Lights"
    assert len(find_provider_id_duplicates(library.conn)) == 1


def test_once_the_original_is_gone_the_other_folder_is_the_mediums(library: _Library) -> None:
    """The recorded folder deleted from the disk, the next scan records the one that stays, as its own alone.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The recorded folder deleted from the disk, the next scan records the one that stays, as its own alone.
    """
    copy = _show(library.series, _COPY, (1, 4))
    library.index()
    shutil.rmtree(library.series / _ORIGINAL)
    library.index()

    assert library.own_folder() == [_COPY]
    assert item_repo.second_folders(library.conn) == []
    assert item_repo.find_id_by_dispatch_path(library.conn, str(copy)) == 1


def test_an_original_on_an_unplugged_disk_stays_the_mediums(library: _Library) -> None:
    """A folder that cannot be told gone is not replaced.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: A folder that cannot be told gone is not replaced.
    """
    away = "/Volumes/Away/series/Northern Lights (2025)"
    library.conn.execute(
        "INSERT INTO disk (uuid, label, mount_path, last_seen_at, is_mounted, unreachable_strikes)"
        " VALUES ('away', 'away', NULL, 0, 0, 0)"
    )
    library.conn.execute("UPDATE item_attribute SET value = ? WHERE key = 'dispatch_path'", (away,))
    library.conn.execute("UPDATE item_attribute SET value = 'away' WHERE key = 'dispatch_disk'")

    stage_library_items(library.conn, library.config)

    recorded = item_repo.get_attr(library.conn, 1, "dispatch_path")
    assert recorded is not None and recorded.value == away
    assert [folder for _id, folder in item_repo.second_folders(library.conn)] == [str(library.series / _ORIGINAL)]


def test_a_renamed_original_is_followed(library: _Library) -> None:
    """A folder renamed on the disk is no second one: the old name is gone.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: A folder renamed on the disk is no second one: the old name is gone.
    """
    renamed = library.series / "Northern Lights - Integrale (2025)"
    (library.series / _ORIGINAL).rename(renamed)
    library.index()

    assert library.own_folder() == [renamed.name]
    assert item_repo.second_folders(library.conn) == []


def test_a_folder_naming_no_id_never_takes_the_mediums_place(library: _Library) -> None:
    """The same title without an NFO, in another category folder: the medium keeps its folder and its facts.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The same title without an NFO, in another category folder: the medium keeps its folder and its facts.
    """
    (library.disk / "anime").mkdir()
    library.config.categories["anime"] = CategoryConfig(folder_name="anime")
    _show(library.disk / "anime", _ORIGINAL, (9,), tvdb="")
    library.index()

    paths = library.conn.execute("SELECT value FROM item_attribute WHERE key = 'dispatch_path'").fetchall()
    assert [row[0] for row in paths] == [str(library.series / _ORIGINAL)]
    rows = library.conn.execute("SELECT nfo_status, category_id FROM media_item").fetchall()
    assert [tuple(row) for row in rows] == [("valid", "tv_shows")]
    assert find_provider_id_duplicates(library.conn) == []


def test_a_second_folder_never_describes_the_medium(library: _Library) -> None:
    """The enrich pass reads the copy's streams, never its NFO nor its images into the medium's row.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The enrich pass reads the copy's streams, never its NFO nor its images into the medium's row.
    """
    (library.series / _ORIGINAL / "poster.jpg").write_bytes(b"\xff\xd8")
    copy = _show(library.series, _COPY, (1,))
    library.index()
    before = library.conn.execute("SELECT nfo_status, artwork_json FROM media_item").fetchone()
    (copy / "tvshow.nfo").unlink()
    video = copy / "Saison 01" / "S01E01 - Part 1.mkv"
    (file_id,) = library.conn.execute(
        "SELECT f.id FROM media_file f JOIN path p ON p.id = f.path_id WHERE f.filename = ? AND p.rel_path LIKE ?",
        (video.name, f"series/{_COPY}%"),
    ).fetchone()

    _enrich_one_file(library.conn, file_id, video, 1, None)

    assert library.conn.execute("SELECT nfo_status, artwork_json FROM media_item").fetchone() == before


def test_a_rebuild_gives_the_medium_back_its_own_folder(library: _Library) -> None:
    """The dispatch's rebuild drops the rows and stages them again: the recorded folder is the one that comes back.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The dispatch's rebuild drops the rows and stages them again: the recorded folder is the one that comes back.
    """
    _show(library.series, "Aurora (2025)", (1,))
    library.index()
    index = MediaIndex.__new__(MediaIndex)
    index._conn = library.conn
    index.rebuild(library.config.disks, library.config.categories)

    assert library.own_folder() == [_ORIGINAL]
    name = library.conn.execute("SELECT value FROM item_attribute WHERE key = 'dispatch_normalized_title'").fetchone()
    assert name[0] == "northern lights (2025)"


def test_a_folder_given_to_another_medium_is_no_longer_a_second_one(library: _Library) -> None:
    """The copy's NFO corrected, the next scan gives it a row of its own.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The copy's NFO corrected, the next scan gives it a row of its own.
    """
    copy = _show(library.series, _COPY, (1,))
    library.index()
    (copy / "tvshow.nfo").write_text(
        '<tvshow><title>Southern Lights</title><uniqueid type="tvdb">77</uniqueid></tvshow>'
    )
    library.index()

    assert library.own_folder() == [_ORIGINAL, _COPY]
    assert item_repo.second_folders(library.conn) == []
    found = find_item_for_path(library.conn, str(copy / "Saison 01"))
    assert found is not None and found[0] == 2

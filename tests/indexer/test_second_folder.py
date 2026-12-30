"""An id two folders name: the medium keeps its own folder, and the full scan alone says the id is held twice.

The index's folder of a medium is what the deletions, the obligations and the dispatch read: a scan that moves it to
whichever folder it read last points them at a copy. A temporary disk and an in-memory index only.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.duplicates import find_provider_id_duplicates, item_copies
from personalscraper.indexer.folder_identity import names_another_medium
from personalscraper.indexer.library_view import parse_ids
from personalscraper.indexer.release_linker import find_item_for_path, link_recorded_folders
from personalscraper.indexer.repos import disk_repo, item_repo
from personalscraper.indexer.scanner import ScanMode, scan
from personalscraper.indexer.scanner._modes._item_stage import stage_library_items
from personalscraper.indexer.scanner._modes.enrich import _enrich_one_file
from personalscraper.indexer.schema import DiskRow, ItemAttributeRow
from personalscraper.maintenance.rescraper import RescrapeAction, publish_rescrape_to_index
from personalscraper.trailers.purge_fs import _heal_index_gaps, _HealTarget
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

    def holds(self, item_id: int) -> set[str]:
        """The folders whose live files a medium holds: what its deletion takes from the disk.

        Args:
            item_id: The medium.

        Returns:
            The folders' names.
        """
        return {Path(copy.folder).name for copy in item_copies(self.conn, item_id)}

    def own_folder(self) -> list[str]:
        """The folder each medium is recorded in.

        Returns:
            The folders' names, by item.
        """
        rows = self.conn.execute("SELECT value FROM item_attribute WHERE key = 'dispatch_path' ORDER BY item_id")
        return [Path(row[0]).name for row in rows]


def _name(folder: Path, title: str, tvdb: str) -> None:
    """Correct the identity a show's NFO names.

    Args:
        folder: The show's folder.
        title: Its title.
        tvdb: Its id.
    """
    (folder / "tvshow.nfo").write_text(
        f'<tvshow><title>{title}</title><uniqueid type="tvdb">{tvdb}</uniqueid></tvshow>'
    )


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
    library.config.disks.append(DiskConfig(id="away", path=Path("/Volumes/Away"), categories=["tv_shows"]))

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

    _enrich_one_file(library.conn, file_id, video, 1, None, copy)

    assert library.conn.execute("SELECT nfo_status, artwork_json FROM media_item").fetchone() == before


def test_a_rebuild_gives_the_medium_back_its_own_folder(library: _Library) -> None:
    """The dispatch's rebuild drops the rows and stages them again: the recorded folder is the one that comes back.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: A rebuild drops the rows and stages them again: the recorded folder is the one that comes back.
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


def test_a_corrected_copys_files_leave_the_first_medium(library: _Library) -> None:
    """The copy's NFO corrected, its files are the new medium's: deleting the first one never takes the folder.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The copy's NFO corrected, its files are the new medium's, and the id is no longer held twice.
    """
    copy = _show(library.series, _COPY, (1, 4))
    library.index()
    _name(copy, "Southern Lights", "77")
    library.index()

    assert (library.holds(1), library.holds(2)) == ({_ORIGINAL}, {_COPY})
    assert find_provider_id_duplicates(library.conn) == []


def test_a_corrected_copys_files_leave_even_when_the_walk_fails(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The item stage gives the folder away before the walk: a walk that freezes leaves no file behind.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: A walk that fails after the item stage leaves no file of a corrected folder with the first medium.
    """
    copy = _show(library.series, _COPY, (1,))
    library.index()
    _name(copy, "Southern Lights", "77")

    def freeze(*_args: object) -> None:
        """Fail as a frozen disk does."""
        raise RuntimeError("frozen")

    monkeypatch.setattr("personalscraper.indexer.scanner._run_sequential_walk", freeze)
    with pytest.raises(RuntimeError, match="frozen"):
        library.index()

    assert (library.holds(1), library.holds(2)) == ({_ORIGINAL}, {_COPY})


@pytest.mark.parametrize("held", [False, True])
def test_a_corrected_original_leaves_its_medium_to_the_copy(library: _Library, held: bool) -> None:
    """The original's NFO corrected, its first medium is the copy's alone, whether the new id has a folder or not.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The original's NFO corrected, no medium of the first id records it or holds a file of it.
    """
    _show(library.series, _COPY, (1, 4))
    if held:
        _show(library.series, "Southern Lights (2025)", (7,), tvdb="77")
    library.index()
    _name(library.series / _ORIGINAL, "Southern Lights", "77")
    library.index()

    by_id = {
        str(json.loads(row[1])["tvdb"]["series_id"]): int(row[0])
        for row in library.conn.execute("SELECT id, external_ids_json FROM media_item")
    }
    assert set(by_id) == {"4242", "77"}
    assert library.holds(by_id["4242"]) == {_COPY}
    own = item_repo.get_attr(library.conn, by_id["4242"], "dispatch_path")
    assert own is not None and own.value == str(library.series / _COPY)
    assert library.holds(by_id["77"]) == {_ORIGINAL, *(["Southern Lights (2025)"] if held else [])}


def test_a_corrected_folder_is_found_in_either_spelling_of_its_accents(library: _Library) -> None:
    """The walk may read decomposed the accents the index records composed: the files still follow the folder.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: The files of a corrected folder follow it whatever the Unicode form each side is spelled in.
    """
    spelled = unicodedata.normalize("NFD", "\u00c9t\u00e9 polaire (2025)")
    copy = _show(library.series, spelled, (1,))
    library.index()
    composed = unicodedata.normalize("NFC", str(copy))
    other = library.conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, category_id, external_ids_json, date_created, date_modified)"
        " VALUES ('show', 'Other', 'Other', 'tv_shows', '{}', 0, 0)"
    ).lastrowid
    assert other is not None
    item_repo.upsert_attr(library.conn, ItemAttributeRow(item_id=other, key="dispatch_path", value=composed))

    assert link_recorded_folders(library.conn) == 3
    assert library.holds(1) == {_ORIGINAL}
    assert library.holds(other) == {unicodedata.normalize("NFC", spelled)}


def test_a_medium_leaves_a_disk_removed_from_the_configuration(library: _Library, tmp_path: Path) -> None:
    """A disk retired once its content was copied to another: the media are recorded on the new one.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: A folder recorded on a disk removed from the configuration gives way to the medium's copy.
    """
    new = tmp_path / "Disk2"
    shutil.copytree(library.disk, new)
    shutil.rmtree(library.disk)
    library.config.disks[:] = [DiskConfig(id="disk2", path=new, categories=["tv_shows"])]
    stage_library_items(library.conn, library.config)

    recorded = {key: item_repo.get_attr(library.conn, 1, key) for key in ("dispatch_path", "dispatch_disk")}
    assert {key: one.value for key, one in recorded.items() if one is not None} == {
        "dispatch_path": str(new / "series" / _ORIGINAL),
        "dispatch_disk": "disk2",
    }
    assert item_repo.second_folders(library.conn) == []


def test_a_corrected_copy_left_by_a_deletion_is_filed_by_the_next_indexing(library: _Library) -> None:
    """The first medium deleted but for the corrected folder: its row gone, the scan files the folder by its NFO.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: A corrected folder a deletion left, its first medium's row gone, is filed under the medium it names.
    """
    copy = _show(library.series, _COPY, (1, 4))
    library.index()
    _name(copy, "Southern Lights", "77")
    shutil.rmtree(library.series / _ORIGINAL)
    library.conn.execute("PRAGMA foreign_keys = ON")
    library.conn.execute("DELETE FROM media_item")
    library.index()

    [(item_id, ids)] = library.conn.execute("SELECT id, external_ids_json FROM media_item").fetchall()
    assert json.loads(ids)["tvdb"]["series_id"] == "77"
    assert library.holds(item_id) == {_COPY}
    [copied] = item_copies(library.conn, item_id)
    assert len([file for file in copied.files if file.name.endswith(".mkv")]) == 2


@pytest.mark.parametrize("through", ["rescrape", "trailers"])
def test_every_restaged_folder_leaves_a_disk_removed_from_the_configuration(
    library: _Library, tmp_path: Path, through: str
) -> None:
    """A rescrape and the trailers purge restage one folder: the medium leaves the retired disk at once.

    Killed by: staging the folder without the configured disks, which keeps the medium on the disk that is gone.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: A folder recorded on a disk removed from the configuration gives way to the medium's copy.
    """
    old = tmp_path / "Disk1"
    new = tmp_path / "Disk2"
    shutil.copytree(old, new)
    library.config.disks[:] = [DiskConfig(id="disk2", path=new, categories=["tv_shows"])]
    folder = new / "series" / _ORIGINAL
    if through == "rescrape":
        action = RescrapeAction(
            path=str(folder),
            title=_ORIGINAL,
            media_type="tvshow",
            disk="disk2",
            category="tv_shows",
            actions_taken=["nfo_regenerated"],
            actions_skipped=[],
            errors=[],
            tmdb_id=None,
            id_source="nfo",
            match_confidence=None,
        )
        publish_rescrape_to_index(
            library.conn,
            library.config,
            SimpleNamespace(items=[action]),  # type: ignore[arg-type]
        )
    else:
        # The purge opens the index by its path, and closes it.
        library.conn.backup(sqlite3.connect(tmp_path / "library.db"))
        library.conn = sqlite3.connect(tmp_path / "library.db", isolation_level=None)
        config = SimpleNamespace(disks=library.config.disks, indexer=SimpleNamespace(db_path=tmp_path / "library.db"))
        gap = _HealTarget(library.config.disks[0], "tv_shows", "show", folder)
        assert _heal_index_gaps(config, SimpleNamespace(event_bus=EventBus()), [gap]) == 1

    recorded = item_repo.get_attr(library.conn, 1, "dispatch_path")
    assert recorded is not None and recorded.value == str(folder)


def test_a_deletion_and_the_index_agree_on_what_a_folder_is(library: _Library) -> None:
    """Once the library is indexed, no folder a medium holds is said another medium, whatever its other ids.

    Killed by: a deletion asking every id to agree, which refuses for good a copy the index never parts.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: What a deletion refuses as another medium, the next full scan files apart.
    """
    ids = '<uniqueid type="tvdb">{}</uniqueid><uniqueid type="tmdb">{}</uniqueid>'
    original = library.series / _ORIGINAL
    stale = _show(library.series, _COPY, (1, 4))
    corrected = _show(library.series, "Southern Lights (2025)", (1,))
    for folder, tvdb, tmdb in ((original, 4242, 100), (stale, 4242, 200), (corrected, 77, 100)):
        (folder / "tvshow.nfo").write_text(f"<tvshow><title>T</title>{ids.format(tvdb, tmdb)}</tvshow>")
    held = {"tvdb": 4242, "tmdb": 100}

    assert [names_another_medium(one, "show", held) for one in (original, stale, corrected)] == [False, False, True]
    library.index()

    rows = library.conn.execute("SELECT id, external_ids_json FROM media_item ORDER BY id").fetchall()
    assert [library.holds(row[0]) for row in rows] == [{_ORIGINAL, _COPY}, {"Southern Lights (2025)"}]
    for item_id, external_ids in rows:
        for name in library.holds(item_id):
            assert not names_another_medium(library.series / name, "show", parse_ids(external_ids))


def test_a_film_corrected_under_another_nfo_name_is_settled_once_it_is_renamed(library: _Library) -> None:
    """The index reads a film's NFO by the film's name or its folder's: what a kept folder is told settles it.

    Design: docs/reference/indexer.md#two-folders-holding-one-id
    Contract: A film's NFO under another name is read by a deletion alone; named after the folder, the scan files it.
    """
    library.config.categories["movies"] = CategoryConfig(folder_name="films")
    library.config.disks[0].categories.append("movies")
    folder = library.disk / "films" / "Film (2020)"
    folder.mkdir(parents=True)
    (folder / "Film.mkv").write_bytes(b"x" * 1000)
    nfo = '<movie><title>Film</title><uniqueid type="tmdb">{}</uniqueid></movie>'
    named = folder / "Film (2020).nfo"
    named.write_text(nfo.format(11))
    library.index()
    named.unlink()
    (folder / "movie.nfo").write_text(nfo.format(12))

    def filed_under() -> dict[str, int | str]:
        """The ids the index gives the film after a full scan."""
        library.index()
        [row] = library.conn.execute("SELECT external_ids_json FROM media_item WHERE kind = 'movie'")
        return parse_ids(row[0])

    assert filed_under() == {"tmdb": 11}
    assert names_another_medium(folder, "movie", {"tmdb": 11})
    (folder / "movie.nfo").rename(named)
    assert filed_under() == {"tmdb": 12}

"""A library folder scraped in place under another identity gets the row its new NFO names, and only it moves."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.app.tunnels.corrected_index import OwedIndex, owe_corrected, refresh_corrected, tell_owed
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.post_maintenance import run_scoped_refresh
from personalscraper.indexer.db import indexer_lock
from personalscraper.indexer.duplicates import find_provider_id_duplicates
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.library_view import LibraryIndex, ListingOrder
from personalscraper.indexer.merkle import DiskMountStatus
from personalscraper.indexer.repos.item_repo import _ATTR_DISPATCH_PATH
from personalscraper.indexer.scanner import ScanMode, scan
from personalscraper.indexer.scanner._modes._item_stage import scan_and_stage_dir
from personalscraper.indexer.schema import DiskRow
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, seed_disk


@pytest.fixture
def config(tmp_path: Path, test_config: Config) -> Config:
    """A configuration whose first disk is a temporary folder the index knows.

    Args:
        tmp_path: The test's folder.
        test_config: The suite's configuration.

    Returns:
        The configuration.
    """
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    mount = Path(cfg.disks[0].path)
    mount.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    seed_disk(conn, cfg.disks[0].id, mount)
    conn.close()
    return cfg


def _show(config: Config, name: str, tvdb: str, episodes: tuple[int, ...]) -> Path:
    """Write a show's folder: its NFO naming *tvdb*, and one distinct file per episode of season 1.

    Args:
        config: The configuration.
        name: The folder's name.
        tvdb: The id its NFO names.
        episodes: The episodes.

    Returns:
        The folder.
    """
    folder = Path(config.disks[0].path) / config.category("tv_shows").folder_name / name
    season = folder / "Saison 01"
    season.mkdir(parents=True)
    for number in episodes:
        (season / f"S01E{number:02d} - x.mkv").write_bytes(f"{name}-{number}".encode() * 9000)
    _nfo(folder, tvdb)
    return folder


def _nfo(folder: Path, tvdb: str) -> None:
    """Write the NFO of a show's folder.

    Args:
        folder: The folder.
        tvdb: The id it names.
    """
    title = folder.name.split(" (")[0]
    (folder / "tvshow.nfo").write_text(
        f'<?xml version="1.0"?><tvshow><title>{title}</title><year>1994</year>'
        f'<uniqueid type="tvdb" default="true">{tvdb}</uniqueid></tvshow>',
        encoding="utf-8",
    )


def _index(config: Config, *folders: Path) -> None:
    """Stage and scan folders, as a full scan does.

    Args:
        config: The configuration.
        folders: The folders.
    """
    conn = sqlite3.connect(str(config.indexer.db_path), isolation_level=None)
    for folder in folders:
        scan_and_stage_dir(conn, folder, config.disks[0], "tv_shows", "show")
    conn.close()
    run_scoped_refresh(config, config.disks[0].id, list(folders))


def _held(config: Config) -> dict[str, set[str]]:
    """Every row's live files by the TVDB id it holds; a row with none reads an empty set.

    Args:
        config: The configuration.

    Returns:
        ``{tvdb id: {"<media folder>/<file>"}}``.
    """
    conn = sqlite3.connect(str(config.indexer.db_path))
    held: dict[str, set[str]] = {}
    for tvdb, rel_path, name in conn.execute(
        "SELECT json_extract(m.external_ids_json, '$.tvdb.series_id'), p.rel_path, f.filename FROM media_item m"
        " LEFT JOIN season s ON s.item_id = m.id LEFT JOIN episode e ON e.season_id = s.id"
        " LEFT JOIN media_release r ON r.episode_id = e.id"
        " LEFT JOIN media_file f ON f.release_id = r.id AND f.deleted_at IS NULL"
        " LEFT JOIN path p ON p.id = f.path_id"
    ):
        files = held.setdefault(str(tvdb), set())
        if name is not None:
            files.add(f"{rel_path.split('/')[1]}/{name[:6]}")
    conn.close()
    return held


@pytest.mark.parametrize("moved", ["Friends (1994)", "Friends [UNCUT] (1994)"])
@pytest.mark.parametrize("renamed", [None, "Joey (1994)"])
def test_one_folder_of_two_leaves_its_medium_and_the_other_stays(
    config: Config, moved: str, renamed: str | None
) -> None:
    """One row in two folders: the folder scraped as another medium holds that id, the other keeps its own.

    Killed by: refreshing the files alone (the folder's files stay under the medium it is no longer), and by
    staging without repointing the row (the row's own folder corrected renames the other folder's medium too).
    """
    first = _show(config, "Friends (1994)", "79168", (1, 2))
    second = _show(config, "Friends [UNCUT] (1994)", "79168", (1, 3))
    _index(config, first, second)
    conn = sqlite3.connect(str(config.indexer.db_path))
    assert len(find_provider_id_duplicates(conn)) == 1
    conn.close()
    folder = next(one for one in (first, second) if one.name == moved)
    stays = second if folder == first else first
    scraped = folder.rename(folder.with_name(renamed)) if renamed else folder
    _nfo(scraped, "70000")

    refresh_corrected(config, folder, scraped, "tvshow", event_bus=EventBus())

    numbers = {"Friends (1994)": (1, 2), "Friends [UNCUT] (1994)": (1, 3)}
    assert _held(config) == {
        "79168": {f"{stays.name}/S01E{number:02d}" for number in numbers[stays.name]},
        "70000": {f"{scraped.name}/S01E{number:02d}" for number in numbers[moved]},
    }
    conn = sqlite3.connect(str(config.indexer.db_path))
    assert find_provider_id_duplicates(conn) == []
    # Each row bears the name of the folder it has now, whichever it was first read from.
    titles = conn.execute(
        "SELECT json_extract(external_ids_json, '$.tvdb.series_id'), title FROM media_item"
    ).fetchall()
    assert dict(titles) == {"79168": stays.name[: -len(" (1994)")], "70000": scraped.name[: -len(" (1994)")]}
    conn.close()


def test_a_medium_in_one_folder_leaves_no_empty_row_behind(config: Config) -> None:
    """One folder corrected and renamed: the library holds the new medium alone.

    Killed by: keeping the row the folder left, which lists a medium the library no longer holds.
    """
    folder = _show(config, "Friends (1994)", "79168", (1, 2))
    _index(config, folder)
    scraped = folder.rename(folder.with_name("Joey (2004)"))
    _nfo(scraped, "70000")

    refresh_corrected(config, folder, scraped, "tvshow", event_bus=EventBus())

    assert _held(config) == {"70000": {"Joey (2004)/S01E01", "Joey (2004)/S01E02"}}


def test_a_folder_and_a_sheet_that_name_two_shows_are_shown_under_one_identity(config: Config) -> None:
    """The title and the year are both the folder's: a correction names the folder before it writes the sheet."""
    folder = _show(config, "Maid (2021)", "362696", (1,))
    (folder / "tvshow.nfo").write_text(
        '<?xml version="1.0"?><tvshow><title>The Virtues</title><year>2019</year>'
        '<uniqueid type="tvdb" default="true">362696</uniqueid></tvshow>',
        encoding="utf-8",
    )
    _index(config, folder)

    db_path = config.indexer.db_path
    assert db_path is not None
    with LibraryIndex(db_path).reader() as reader:
        page = reader.page(categories=frozenset(), query=None, order=ListingOrder.AZ, reversed_=False, page=0)

    assert [(one.title, one.year) for one in page.items] == [("Maid", 2021)]


def _records(config: Config) -> list[Path]:
    """What is written down for the index to be told.

    Args:
        config: The configuration.

    Returns:
        The records.
    """
    return sorted((config.paths.data_dir / "index-refreshes").glob("*.json"))


@pytest.fixture
def mounted(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Say whether the temporary disk is mounted: a folder of the system's own disk never is.

    Args:
        monkeypatch: The test's patches.

    Returns:
        A list whose last value is the answer, mounted at first.
    """
    said = [True]
    monkeypatch.setattr("personalscraper.app.tunnels.corrected_index.is_mounted", lambda _path: said[-1])
    monkeypatch.setattr("personalscraper.app.tunnels.filed_index.is_mounted", lambda _path: said[-1])
    return said


@pytest.mark.parametrize("renamed", [None, "Joey (2004)"])
def test_a_correction_made_during_a_scan_is_told_once_the_index_is_free(
    config: Config, mounted: list[bool], renamed: str | None
) -> None:
    """The scan holds the index: nothing is lost, and the next cycle after it ends tells it whole.

    Killed by: only logging the refusal; and by forgetting the rows the folder left, which no longer own it by then.
    """
    folder = _show(config, "Friends (1994)", "79168", (1, 2))
    _index(config, folder)
    db_path = config.indexer.db_path
    assert db_path is not None
    with sqlite3.connect(str(db_path)) as conn:  # a row an old version made: its files alone say what it owns
        conn.execute("DELETE FROM item_attribute WHERE key = ?", (_ATTR_DISPATCH_PATH,))
    scraped = folder.rename(folder.with_name(renamed)) if renamed else folder
    _nfo(scraped, "70000")

    with indexer_lock(db_path):
        refresh_corrected(config, folder, scraped, "tvshow", event_bus=EventBus())
        assert tell_owed(config, event_bus=EventBus()) == 0
        [record] = _records(config)
        since = record.stat().st_mtime_ns
        assert tell_owed(config, event_bus=EventBus()) == 0
        assert _records(config) == [record]
        assert record.stat().st_mtime_ns == since, "what is owed for a day is said by the age of its record"

    assert tell_owed(config, event_bus=EventBus()) == 1
    assert _held(config) == {"70000": {f"{scraped.name}/S01E01", f"{scraped.name}/S01E02"}}
    assert (_records(config), tell_owed(config, event_bus=EventBus())) == ([], 0)


def _dies(*_asked: object, **_options: object) -> None:
    """End the process, as a stop does.

    Raises:
        SystemExit: Always.
    """
    raise SystemExit(143)


@pytest.mark.parametrize("renamed", [None, "Joey (2004)"])
@pytest.mark.parametrize("where", ["dispatch.post_maintenance.run_scoped_refresh", "indexer.reidentify.retire_emptied"])
@pytest.mark.parametrize("stopped", ["worker", "supervisor"])
def test_stopped_on_the_second_of_two_folders_the_former_medium_leaves_the_library(
    config: Config, mounted: list[bool], renamed: str | None, where: str, stopped: str
) -> None:
    """Once the second folder has its new row nothing says whose it was: the row to retire is written down before.

    Killed by: writing down the correction alone, which left the former medium in the library with no file.
    """
    first = _show(config, "Friends (1994)", "79168", (1, 2))
    second = _show(config, "Friends [UNCUT] (1994)", "79168", (1, 3))
    _index(config, first, second)
    _nfo(first, "70000")
    refresh_corrected(config, first, first, "tvshow", event_bus=EventBus())
    scraped = second.rename(second.with_name(renamed)) if renamed else second
    _nfo(scraped, "70001")
    db_path = config.indexer.db_path
    assert db_path is not None
    if stopped == "supervisor":
        with indexer_lock(db_path):  # the worker could not tell it
            owe_corrected(config, second, scraped, "tvshow")
    with patch(f"personalscraper.{where}", side_effect=_dies), pytest.raises(SystemExit):
        if stopped == "supervisor":
            tell_owed(config, event_bus=EventBus())
        else:
            refresh_corrected(config, second, scraped, "tvshow", event_bus=EventBus())

    assert tell_owed(config, event_bus=EventBus()) == 1

    assert _held(config) == {
        "70000": {"Friends (1994)/S01E01", "Friends (1994)/S01E02"},
        "70001": {f"{scraped.name}/S01E01", f"{scraped.name}/S01E03"},
    }
    assert _records(config) == []


def test_what_a_worker_killed_outright_was_telling_is_told_by_the_supervisor(
    config: Config, mounted: list[bool]
) -> None:
    """It had time to write nothing: the record made before the index is touched says it, once its process is gone.

    Killed by: writing down only what a stop leaves time to; and by telling what a living worker is telling.
    """
    first = _show(config, "Friends (1994)", "79168", (1,))
    second = _show(config, "Friends [UNCUT] (1994)", "79168", (3,))
    _index(config, first, second)
    _nfo(first, "70000")
    refresh_corrected(config, first, first, "tvshow", event_bus=EventBus())
    _nfo(second, "70001")
    left: list[bytes] = []

    def keeps(*_asked: object, **_options: object) -> None:
        """Keep the record as the kill leaves it; the supervisor's cycle passes meanwhile."""
        assert tell_owed(config, event_bus=EventBus()) == 0, "a living worker has it"
        left.extend(one.read_bytes() for one in _records(config))
        _dies()

    with patch("personalscraper.indexer.reidentify.retire_emptied", keeps), pytest.raises(SystemExit):
        refresh_corrected(config, second, second, "tvshow", event_bus=EventBus())
    [record] = _records(config)
    record.write_bytes(left[0])

    with patch("personalscraper.app.tunnels.corrected_index.pid_alive", return_value=False):
        assert tell_owed(config, event_bus=EventBus()) == 1

    assert _held(config) == {"70000": {"Friends (1994)/S01E01"}, "70001": {"Friends [UNCUT] (1994)/S01E03"}}
    assert _records(config) == []


def test_a_folder_corrected_twice_during_a_scan_ends_under_its_last_name(config: Config, mounted: list[bool]) -> None:
    """The name between was never indexed: it stops neither the first name's end nor the last one's start."""
    folder = _show(config, "Friends (1994)", "79168", (1, 2))
    _index(config, folder)
    db_path = config.indexer.db_path
    assert db_path is not None
    with indexer_lock(db_path):
        for name, tvdb in (("Joey (2004)", "70000"), ("Episodes (2011)", "70001")):
            scraped = folder.rename(folder.with_name(name))
            _nfo(scraped, tvdb)
            refresh_corrected(config, folder, scraped, "tvshow", event_bus=EventBus())
            folder = scraped

    assert tell_owed(config, event_bus=EventBus()) == 2

    assert _held(config) == {"70001": {"Episodes (2011)/S01E01", "Episodes (2011)/S01E02"}}
    assert _records(config) == []


def test_an_absent_disk_is_waited_for(config: Config, mounted: list[bool]) -> None:
    """Its folders would read as gone: the index hears nothing of them until it is back."""
    folder = _show(config, "Friends (1994)", "79168", (1,))
    _index(config, folder)
    _nfo(folder, "70000")
    db_path = config.indexer.db_path
    assert db_path is not None
    with indexer_lock(db_path):
        refresh_corrected(config, folder, folder, "tvshow", event_bus=EventBus())

    mounted.append(False)
    assert (tell_owed(config, event_bus=EventBus()), len(_records(config))) == (0, 1)
    mounted.append(True)
    assert (tell_owed(config, event_bus=EventBus()), len(_records(config))) == (1, 0)


@pytest.mark.parametrize("renamed", [None, "Joey (2004)"])
def test_a_refresh_that_kept_failing_still_retires_the_former_medium(
    config: Config, mounted: list[bool], renamed: str | None
) -> None:
    """Twelve failures, the index free: the correction waits longer and longer, and is told whole once it can be.

    Killed by: handing the folder over as a filing past ten failures, which knows neither the rows to retire nor that
    the folder is another medium's: the former one stayed in the index.
    """
    folder = _show(config, "Friends (1994)", "79168", (1, 2))
    _index(config, folder)
    scraped = folder.rename(folder.with_name(renamed)) if renamed else folder
    _nfo(scraped, "70000")
    at = [time.time()]
    supervisor = OwedIndex(config, EventBus(), clock=lambda: at[-1])
    told = Mock(side_effect=OSError("unreadable"))
    with patch("personalscraper.dispatch.post_maintenance.run_scoped_refresh", told):
        refresh_corrected(config, folder, scraped, "tvshow", event_bus=EventBus())
        for _ in range(11):
            at.append(at[-1] + 86_401)
            supervisor.tell()
        tried = told.call_count
        supervisor.tell()
        assert told.call_count == tried, "it is not tried again at each cycle"

    at.append(at[-1] + 86_401)
    supervisor.tell()

    assert _held(config) == {"70000": {f"{scraped.name}/S01E01", f"{scraped.name}/S01E02"}}
    assert _records(config) == []


def _scan(config: Config, mode: ScanMode) -> None:
    """Pass over the whole library, as the index run that held the lock does.

    Args:
        config: The configuration.
        mode: The pass.
    """
    conn = sqlite3.connect(str(config.indexer.db_path), isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    columns = "id, uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes"
    row = conn.execute(f"SELECT {columns} FROM disk").fetchone()
    disk = DiskRow(**dict(zip(columns.split(", "), row, strict=True)))
    with patch("personalscraper.indexer.scanner.guard_disk_mounted", return_value=None):
        scan([disk], mode, 5, conn, event_bus=EventBus(), config=config)
    conn.close()


@pytest.mark.parametrize("mode", [ScanMode.full, ScanMode.incremental, ScanMode.quick])
@pytest.mark.parametrize("renamed", [None, "Gracepoint (2014)"])
def test_the_former_medium_leaves_the_library_though_the_scan_saw_the_new_folder_first(
    config: Config, mounted: list[bool], mode: ScanMode, renamed: str | None
) -> None:
    """The dev replay of 2026-12-28: the pass moved the videos, and the former show stayed with no file.

    What is owed is on the disk alone: whoever tells it next, a supervisor started since included, ends it.
    """
    folder = _show(config, "Vina (2008)", "79168", (1, 2))
    _index(config, folder)
    scraped = folder.rename(folder.with_name(renamed)) if renamed else folder
    _nfo(scraped, "70000")
    db_path = config.indexer.db_path
    assert db_path is not None
    with indexer_lock(db_path):
        refresh_corrected(config, folder, scraped, "tvshow", event_bus=EventBus())
        _scan(config, mode)

    read: list[dict[str, set[Path]]] = []
    with patch(
        "personalscraper.dispatch.post_maintenance.read_filed_files",
        lambda _c, folders, event_bus: read.append(folders),
    ):
        OwedIndex(config, EventBus()).tell()

    assert read == [{config.disks[0].id: {scraped}}], "the quality waits for the weekly enrichment"
    assert _held(config) == {"70000": {f"{scraped.name}/S01E01", f"{scraped.name}/S01E02"}}


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> list[DiskMountStatus]:
    """Say whether the temporary disk is proven to be the one the index knows.

    Args:
        monkeypatch: The test's patches.

    Returns:
        A list whose last value is the answer, proven at first.
    """
    said = [DiskMountStatus.MOUNTED_AND_VERIFIED]
    monkeypatch.setattr("personalscraper.indexer.merkle.verify_disk_mounted", lambda _disk: said[-1])
    return said


def test_a_medium_an_earlier_version_left_leaves_the_library(
    config: Config, mounted: list[bool], verified: list[DiskMountStatus]
) -> None:
    """Nothing was written down then: its folder is gone and its videos are another medium's, which says it."""
    folder = _show(config, "Vina (2008)", "79168", (1, 2))
    other = _show(config, "Friends (1994)", "79169", (1,))
    _index(config, folder, other)
    _nfo(folder.rename(folder.with_name("Gracepoint (2014)")), "70000")
    _scan(config, ScanMode.full)
    db_path = config.indexer.db_path
    assert db_path is not None
    bus, seen = _pages(config)
    index = OwedIndex(config, bus)

    with indexer_lock(db_path):
        index.tell()
    assert "79168" in _held(config)
    verified.append(DiskMountStatus.UNMOUNTED)
    index.tell()
    assert "79168" in _held(config)
    verified.append(DiskMountStatus.MOUNTED_AND_VERIFIED)
    seen.clear()
    index.tell()

    assert _held(config) == {
        "70000": {"Gracepoint (2014)/S01E01", "Gracepoint (2014)/S01E02"},
        "79169": {"Friends (1994)/S01E01"},
    }
    assert seen == [_held(config)], "the pages read the library again once it left"


def _pages(config: Config) -> tuple[EventBus, list[dict[str, set[str]]]]:
    """Read the library as an open page does: when it is told that the index holds something new.

    Args:
        config: The configuration.

    Returns:
        The bus, and what each read found.
    """
    bus, seen = EventBus(), list[dict[str, set[str]]]()
    bus.subscribe(LibraryEpisodesCorrected, lambda _event: seen.append(_held(config)))
    return bus, seen


def test_the_list_reads_the_new_medium_of_a_correction(config: Config, mounted: list[bool]) -> None:
    """The dev replay of 2026-12-30: the sheet said « C'est fait », the list behind it still showed the former film.

    Killed by: saying it only when a file was left to read, which a folder read already has not; or before the index
    holds the new medium, the page then keeping the former one.
    """
    folder = _show(config, "Friends (1994)", "79168", (1, 2))
    _index(config, folder)
    _nfo(folder, "70000")
    bus, seen = _pages(config)
    told = {"70000": {"Friends (1994)/S01E01", "Friends (1994)/S01E02"}}

    with patch("personalscraper.dispatch.post_maintenance.read_filed_files"):
        with indexer_lock(Path(str(config.indexer.db_path))):
            refresh_corrected(config, folder, folder, "tvshow", event_bus=bus)
        assert seen == [], "a scan holds the index: it says nothing new yet"

        tell_owed(config, event_bus=bus)

    assert seen == [told]


def _tmdb_nfo(folder: Path, tmdb: str) -> None:
    """Write the NFO of a show's folder, naming a TMDB id alone.

    Args:
        folder: The folder.
        tmdb: The id it names.
    """
    title = folder.name.split(" (")[0]
    (folder / "tvshow.nfo").write_text(
        f'<?xml version="1.0"?><tvshow><title>{title}</title><year>1994</year>'
        f'<uniqueid type="tmdb" default="true">{tmdb}</uniqueid></tvshow>',
        encoding="utf-8",
    )


def _tmdb_registry(aired: int) -> Mock:
    """A provider registry whose every client says a show aired *aired* episodes of one season.

    Args:
        aired: How many.

    Returns:
        The registry.
    """
    client = Mock()
    client.get_tv.return_value = Mock(series_status="Ended", seasons=[Mock(season_number=1)])
    client.get_episodes.return_value = [
        Mock(episode_number=number, air_date="1994-09-22", title="x") for number in range(1, aired + 1)
    ]
    return Mock(get=Mock(return_value=client))


@pytest.mark.parametrize("told_by", ["the worker", "the supervisor"])
def test_a_show_corrected_to_a_tmdb_id_alone_is_counted_at_once_under_it(config: Config, told_by: str) -> None:
    """Its catalogue is read as the correction ends, and nothing of the former identity stays on its row."""
    folder = _show(config, "Friends (1994)", "79168", (1, 2))
    _index(config, folder)
    _tmdb_nfo(folder, "1668")
    registry = _tmdb_registry(aired=3)

    if told_by == "the worker":
        refresh_corrected(config, folder, folder, "tvshow", event_bus=EventBus(), registry=registry)
    else:
        owe_corrected(config, folder, folder, "tvshow")
        with patch("personalscraper.app.tunnels.corrected_index.is_mounted", lambda _path: True):
            tell_owed(config, event_bus=EventBus(), registry=registry)

    conn = sqlite3.connect(str(config.indexer.db_path))
    rows = conn.execute("SELECT external_ids_json, canonical_provider FROM media_item").fetchall()
    conn.close()
    held = [({family: one["series_id"] for family, one in json.loads(ids).items()}, said) for ids, said in rows]
    assert held == [({"tmdb": "1668"}, "tmdb")]
    assert config.acquire.db_path is not None
    store = CatalogueStore(Path(config.acquire.db_path))
    try:
        listed = store.episodes("tmdb", "1668")
    finally:
        store.close()
    assert listed is not None and len(listed) == 3

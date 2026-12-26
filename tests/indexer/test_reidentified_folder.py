"""A library folder scraped in place under another identity gets the row its new NFO names, and only it moves."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.post_maintenance import run_scoped_refresh
from personalscraper.indexer.duplicates import find_provider_id_duplicates
from personalscraper.indexer.scanner._modes._item_stage import scan_and_stage_dir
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


def _kernels(config: Config) -> EngineKernels:
    """The engine's kernels over a configuration, with no client.

    Args:
        config: The configuration.

    Returns:
        The kernels.
    """
    return EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        decisions=None,
        destruction=None,
    )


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

    _kernels(config)._refresh_index(folder, scraped, "tvshow")

    numbers = {"Friends (1994)": (1, 2), "Friends [UNCUT] (1994)": (1, 3)}
    assert _held(config) == {
        "79168": {f"{stays.name}/S01E{number:02d}" for number in numbers[stays.name]},
        "70000": {f"{scraped.name}/S01E{number:02d}" for number in numbers[moved]},
    }
    conn = sqlite3.connect(str(config.indexer.db_path))
    assert find_provider_id_duplicates(conn) == []
    conn.close()


def test_a_medium_in_one_folder_leaves_no_empty_row_behind(config: Config) -> None:
    """One folder corrected and renamed: the library holds the new medium alone.

    Killed by: keeping the row the folder left, which lists a medium the library no longer holds.
    """
    folder = _show(config, "Friends (1994)", "79168", (1, 2))
    _index(config, folder)
    scraped = folder.rename(folder.with_name("Joey (2004)"))
    _nfo(scraped, "70000")

    _kernels(config)._refresh_index(folder, scraped, "tvshow")

    assert _held(config) == {"70000": {"Joey (2004)/S01E01", "Joey (2004)/S01E02"}}

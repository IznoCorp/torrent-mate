"""Row 818 (v0): a below-threshold film's library restore never hands it another film's identity.

When a staged film gets no confident match, the scraper may restore the NFO and artwork of a
library row (``scraper/_db_restore.py``). The dispatch then finds its target by the restored
NFO's ids and REPLACES that folder. These tests drive the real chain on real trees
(scrape → verify → dispatch) and assert that no filed folder is lost when the restore cannot
prove the identity: a namesake of another year (the title-alone lookup), or a library NFO
naming another filed film (route A). Titles and ids are invented.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import find_by_file_type, folder_name
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.dispatch.run import run_dispatch
from personalscraper.scraper.run import run_scrape
from tests._media_files import write_placeholder_media

# Minimum video size (bytes) to pass the verify "sample" size check (100 MB).
_MIN_VIDEO_BYTES = 100 * 1024 * 1024 + 1


@pytest.fixture(autouse=True)
def _offline_transport() -> object:
    """Keep the Scraper's construction offline (no TVDB bootstrap, no HTTP)."""
    mock_instance = MagicMock()
    mock_instance.__enter__.return_value = mock_instance
    mock_instance.post.return_value = {"data": {"token": "mock-jwt"}}
    mock_instance.get.return_value = {}
    with (
        patch("personalscraper.api.transport._http.HttpTransport", return_value=mock_instance),
        patch("personalscraper.api.metadata.tvdb.HttpTransport", return_value=mock_instance),
    ):
        yield


def _filed_movie(folder: Path, title: str, year: int, tmdb_id: str, marker: bytes) -> Path:
    """Create a filed library movie folder: a video, its ``<title>.nfo`` and two images.

    Args:
        folder: The library folder to create.
        title: The title written in the NFO and used for the file names.
        year: The year written in the NFO.
        tmdb_id: The TMDB id the NFO names (it may be another film's).
        marker: Bytes that make this folder's video unique.

    Returns:
        *folder*.
    """
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{title}.mkv").write_bytes(marker)
    (folder / f"{title}.nfo").write_text(
        f"<movie><title>{title}</title><year>{year}</year>"
        f'<uniqueid type="tmdb" default="true">{tmdb_id}</uniqueid><genre>Drama</genre>'
        "<fileinfo><streamdetails><video/></streamdetails></fileinfo></movie>",
        encoding="utf-8",
    )
    (folder / f"{title}-poster.jpg").write_bytes(b"\xff\xd8\xff" + marker)
    (folder / f"{title}-landscape.jpg").write_bytes(b"\xff\xd8\xff" + marker)
    return folder


def _snapshot(folder: Path) -> dict[str, str]:
    """Fingerprint every file under *folder*, keyed by its relative path.

    Args:
        folder: The folder to read.

    Returns:
        ``{relative path: sha256 of its bytes}``; empty when the folder is gone.
    """
    if not folder.is_dir():
        return {}
    return {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def _seed_row(
    conn: sqlite3.Connection,
    title: str,
    year: int,
    tmdb_id: str,
    folder: Path,
    modified: int,
) -> None:
    """Insert one movie row the way a library scan leaves it (key stored without the year).

    Args:
        conn: ``library.db`` connection (schema applied).
        title: The row's title (the folder's).
        year: The row's year (the folder's).
        tmdb_id: The TMDB id the scan read from the folder's NFO.
        folder: The dispatch path (on ``disk1``).
        modified: ``date_modified`` (epoch seconds); the newest row is the one a ``LIMIT 1`` keeps.
    """
    conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, nfo_status, external_ids_json, "
        "date_created, date_modified) VALUES ('movie', ?, ?, ?, ?, 'valid', ?, ?, ?)",
        (title, title, year, CID.MOVIES, f'{{"tmdb": {{"series_id": "{tmdb_id}"}}}}', modified, modified),
    )
    item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.executemany(
        "INSERT INTO item_attribute (item_id, key, value) VALUES (?, ?, ?)",
        [
            (item_id, "dispatch_disk", "disk1"),
            (item_id, "dispatch_path", str(folder)),
            (item_id, "dispatch_normalized_title", title.lower()),
        ],
    )


def _library_db(config: Config) -> Path:
    """Return the integration config's ``library.db`` path (always set by the fixture).

    Args:
        config: The integration config.

    Returns:
        The path.
    """
    db_path = config.indexer.db_path
    assert db_path is not None
    return db_path


def _seed_library(config: Config, rows: list[tuple[str, int, str, Path, int]]) -> None:
    """Create ``library.db`` (the dispatch's schema) and insert the given movie rows.

    Args:
        config: The integration config.
        rows: ``(title, year, tmdb_id, folder, modified)`` per row.
    """
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    MediaIndex(_library_db(config), event_bus=EventBus()).close()
    conn = sqlite3.connect(str(_library_db(config)))
    for title, year, tmdb_id, folder, modified in rows:
        _seed_row(conn, title, year, tmdb_id, folder, modified)
    conn.commit()
    conn.close()


def _stage_release(config: Config, staging_tree: Path, name: str, title: str) -> Path:
    """Stage a release of a film with no NFO: only its video.

    Args:
        config: The integration config.
        staging_tree: The staging root.
        name: The staged folder name (``Title (Year)``).
        title: The title, for the video's file name.

    Returns:
        The staged folder.
    """
    staged = staging_tree / folder_name(find_by_file_type(config, FileType.MOVIE)) / name
    staged.mkdir(parents=True)
    write_placeholder_media(staged / f"{title}.mkv", _MIN_VIDEO_BYTES)
    return staged


def _scrape_then_dispatch(config: Config) -> tuple[list[object], list[tuple[str, str]]]:
    """Run scrape (every provider below threshold) then dispatch (with its own verify).

    Args:
        config: The integration config.

    Returns:
        The dispatch results and the ``(staging_path, trigger)`` decision rows.
    """
    settings = MagicMock()
    settings.tmdb_api_key = "fake"
    settings.tvdb_api_key = "fake"
    with patch(
        "personalscraper.scraper.movie_service.MovieServiceMixin._match_movie_candidates", return_value=(None, [])
    ):
        run_scrape(settings, config=config, movies_only=True, event_bus=EventBus(), registry=MagicMock())
    _, results = run_dispatch(Settings(), config, dry_run=False, verified=None, event_bus=EventBus())
    conn = sqlite3.connect(str(_library_db(config)))
    try:
        decisions = conn.execute('SELECT staging_path, "trigger" FROM scrape_decision').fetchall()
    finally:
        conn.close()
    return list(results), decisions


def test_namesake_of_another_year_loses_no_folder(
    staging_tree: Path, fake_disks: list[Path], integration_config: Config, rsync_available: None
) -> None:
    """Two filed films of one title, 2011 and 2015 (newest); a 2011 release is staged with no NFO.

    The title-alone lookup restored the 2015 NFO, and the dispatch then REPLACED the 2015 folder
    with the 2011 release. The 2015 folder must stay whole, byte for byte.
    """
    config = integration_config
    movies = fake_disks[0] / config.category(CID.MOVIES).folder_name
    folder_2011 = _filed_movie(movies / "Orvel Tamsin (2011)", "Orvel Tamsin", 2011, "920011", b"film-2011")
    folder_2015 = _filed_movie(movies / "Orvel Tamsin (2015)", "Orvel Tamsin", 2015, "920015", b"film-2015")
    _seed_library(
        config,
        [
            ("Orvel Tamsin", 2011, "920011", folder_2011, 1_700_000_000),
            ("Orvel Tamsin", 2015, "920015", folder_2015, 1_700_000_100),
        ],
    )
    before_2015 = _snapshot(folder_2015)
    _stage_release(config, staging_tree, "Orvel Tamsin (2011)", "Orvel Tamsin")

    results, _ = _scrape_then_dispatch(config)

    assert _snapshot(folder_2015) == before_2015, f"the 2015 namesake was replaced; dispatch: {results}"


def test_route_a_library_nfo_naming_another_film_loses_no_folder(
    staging_tree: Path, fake_disks: list[Path], integration_config: Config, rsync_available: None
) -> None:
    """Route A: folder F holds film Y with an NFO naming film X; folder G holds the real X.

    A release of Y staged with no NFO, below threshold, must not take X's identity from F's NFO:
    G and F stay whole, byte for byte, and the staged film keeps its decision row.
    """
    config = integration_config
    movies = fake_disks[0] / config.category(CID.MOVIES).folder_name
    folder_f = _filed_movie(movies / "Quillon Vale (2000)", "Quillon Vale", 2000, "910001", b"film-y")
    folder_g = _filed_movie(movies / "Brask Harbor (1999)", "Brask Harbor", 1999, "910001", b"film-x")
    _seed_library(
        config,
        [
            ("Quillon Vale", 2000, "910001", folder_f, 1_700_000_000),
            ("Brask Harbor", 1999, "910001", folder_g, 1_700_000_100),
        ],
    )
    before_f, before_g = _snapshot(folder_f), _snapshot(folder_g)
    staged = _stage_release(config, staging_tree, "Quillon Vale (2000)", "Quillon Vale")

    results, decisions = _scrape_then_dispatch(config)

    assert _snapshot(folder_g) == before_g, f"the real film X was replaced; dispatch: {results}"
    assert _snapshot(folder_f) == before_f, f"folder F was replaced; dispatch: {results}"
    assert (str(staged), "below_threshold") in decisions, f"no decision row for the staged film: {decisions}"


def test_control_agreeing_restore_replaces_its_own_folder(
    staging_tree: Path, fake_disks: list[Path], integration_config: Config, rsync_available: None
) -> None:
    """Control: F's NFO agrees with its row and no other row holds its id; the restore is granted.

    The dispatch then replaces F with the staged release (the movie REPLACE rule), the unrelated
    folder untouched. It shows the chain really replaces here, so the « folder whole »
    assertions above can fail.
    """
    config = integration_config
    movies = fake_disks[0] / config.category(CID.MOVIES).folder_name
    folder_f = _filed_movie(movies / "Quillon Vale (2000)", "Quillon Vale", 2000, "910001", b"film-y")
    folder_other = _filed_movie(movies / "Brask Harbor (1999)", "Brask Harbor", 1999, "910009", b"other")
    _seed_library(
        config,
        [
            ("Quillon Vale", 2000, "910001", folder_f, 1_700_000_000),
            ("Brask Harbor", 1999, "910009", folder_other, 1_700_000_100),
        ],
    )
    before_other = _snapshot(folder_other)
    staged = _stage_release(config, staging_tree, "Quillon Vale (2000)", "Quillon Vale")
    staged_video = hashlib.sha256((staged / "Quillon Vale.mkv").read_bytes()).hexdigest()

    results, _ = _scrape_then_dispatch(config)

    assert _snapshot(folder_f).get("Quillon Vale.mkv") == staged_video, f"F was not replaced; dispatch: {results}"
    assert _snapshot(folder_other) == before_other

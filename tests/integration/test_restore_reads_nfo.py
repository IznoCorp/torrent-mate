"""Row 818: a below-threshold film's library restore never hands it another film's identity.

When a staged film gets no confident match, the scraper may restore the NFO and artwork of the
library row it provably is (``scraper/_db_restore.py``). The dispatch then finds its target by
the restored NFO's ids and REPLACES that folder. These tests drive the real chain on real trees
(scrape → verify → dispatch) and assert that no filed folder is lost when the restore cannot
prove the identity: a library NFO naming another film (route A), or two filed films of the same
title and year (route B). Titles and ids are invented.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.staging import find_by_file_type, folder_name
from personalscraper.config import Settings
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.dispatch.run import run_dispatch
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.scraper.decision_writer import DecisionWriter
from personalscraper.scraper.run import run_scrape
from tests._destruction_journal import RecordingJournal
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
    disk: str,
    folder: Path,
    modified: int,
    nfo_status: str = "valid",
) -> None:
    """Insert one movie row the way a library scan leaves it (key stored without the year).

    Args:
        conn: ``library.db`` connection (schema applied).
        title: The row's title (the folder's).
        year: The row's year (the folder's).
        tmdb_id: The TMDB id the scan read from the folder's NFO.
        disk: The dispatch disk id.
        folder: The dispatch path.
        modified: ``date_modified`` (epoch seconds); the newest row is the one a ``LIMIT 1`` keeps.
        nfo_status: The row's ``nfo_status`` (the dispatch's id lookup reads every status).
    """
    conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, nfo_status, external_ids_json, "
        "date_created, date_modified) VALUES ('movie', ?, ?, ?, ?, ?, ?, ?, ?)",
        (title, title, year, CID.MOVIES, nfo_status, f'{{"tmdb": {{"series_id": "{tmdb_id}"}}}}', modified, modified),
    )
    item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.executemany(
        "INSERT INTO item_attribute (item_id, key, value) VALUES (?, ?, ?)",
        [
            (item_id, "dispatch_disk", disk),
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


def _scrape_then_dispatch(config: Config, *, mounted: bool = True) -> tuple[list[object], list[tuple[str, str]]]:
    """Run scrape (every provider below threshold) then dispatch (with its own verify).

    The fake disks live under ``tmp_path``; where its nearest mount point is ``/`` (a Linux CI
    runner) ``_fs_probe.is_mounted`` reads them unmounted, their free space as 0, and the dispatch
    skips every replace (« disk full »). The mount probe is pinned so a replace really runs and the
    « folder whole » assertions can fail.

    Args:
        config: The integration config.
        mounted: What the disks' mount probe answers; ``False`` only for the control showing the pin matters.

    Returns:
        The dispatch results and the ``(staging_path, trigger)`` decision rows.
    """
    ensure_app_schema(config.app_db_path)
    settings = MagicMock()
    settings.tmdb_api_key = "fake"
    settings.tvdb_api_key = "fake"
    with patch(
        "personalscraper.scraper.movie_service.MovieServiceMixin._match_movie_candidates", return_value=(None, [])
    ):
        run_scrape(
            settings,
            config=config,
            movies_only=True,
            event_bus=EventBus(),
            registry=MagicMock(),
            journal=RecordingJournal(),
            decisions=DecisionWriter(config.app_db_path),
        )
    with patch("personalscraper.dispatch.disk_scanner._volume_is_mounted", return_value=mounted):
        _, results = run_dispatch(
            Settings(),
            config,
            dry_run=False,
            verified=None,
            event_bus=EventBus(),
            destruction=AppDestructionJournal(config.app_db_path),
        )
    conn = sqlite3.connect(str(config.app_db_path))
    try:
        decisions = conn.execute('SELECT staging_path, "trigger" FROM scrape_decision').fetchall()
    finally:
        conn.close()
    return list(results), decisions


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
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    index = MediaIndex(_library_db(config), event_bus=EventBus())
    index.close()
    conn = sqlite3.connect(str(_library_db(config)))
    _seed_row(conn, "Quillon Vale", 2000, "910001", "disk1", folder_f, 1_700_000_000)
    _seed_row(conn, "Brask Harbor", 1999, "910001", "disk1", folder_g, 1_700_000_100)
    conn.commit()
    conn.close()
    before_f, before_g = _snapshot(folder_f), _snapshot(folder_g)
    staged = _stage_release(config, staging_tree, "Quillon Vale (2000)", "Quillon Vale")

    results, decisions = _scrape_then_dispatch(config)

    assert _snapshot(folder_g) == before_g, f"the real film X was replaced; dispatch: {results}"
    assert _snapshot(folder_f) == before_f, f"folder F was replaced; dispatch: {results}"
    assert (str(staged), "below_threshold") in decisions, f"no decision row for the staged film: {decisions}"


def test_route_b_two_filed_films_of_one_title_and_year_lose_no_folder(
    staging_tree: Path,
    fake_disks: list[Path],
    integration_config: Config,
    rsync_available: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Route B: two filed films share title and year, with different ids.

    A release with no id, below threshold, matches both rows: neither folder is replaced, the
    staged film keeps its decision row.
    """
    disks = [
        d.model_copy(update={"categories": [*d.categories, CID.MOVIES]}) if d.id == "disk2" else d
        for d in integration_config.disks
    ]
    assert all(isinstance(d, DiskConfig) for d in disks)
    config = integration_config.model_copy(update={"disks": disks})
    movies_folder = config.category(CID.MOVIES).folder_name
    folder_one = _filed_movie(
        fake_disks[0] / movies_folder / "Orvel Tamsin (2011)", "Orvel Tamsin", 2011, "920001", b"one"
    )
    folder_two = _filed_movie(
        fake_disks[1] / movies_folder / "Orvel Tamsin (2011)", "Orvel Tamsin", 2011, "920002", b"two"
    )
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    index = MediaIndex(_library_db(config), event_bus=EventBus())
    index.close()
    conn = sqlite3.connect(str(_library_db(config)))
    _seed_row(conn, "Orvel Tamsin", 2011, "920001", "disk1", folder_one, 1_700_000_000)
    _seed_row(conn, "Orvel Tamsin", 2011, "920002", "disk2", folder_two, 1_700_000_100)
    conn.commit()
    conn.close()
    before_one, before_two = _snapshot(folder_one), _snapshot(folder_two)
    staged = _stage_release(config, staging_tree, "Orvel Tamsin (2011)", "Orvel Tamsin")

    with caplog.at_level(logging.WARNING, logger="scraper"):
        results, decisions = _scrape_then_dispatch(config)

    assert _snapshot(folder_one) == before_one, f"the first homonym was replaced; dispatch: {results}"
    assert _snapshot(folder_two) == before_two, f"the second homonym was replaced; dispatch: {results}"
    assert (str(staged), "below_threshold") in decisions, f"no decision row for the staged film: {decisions}"
    refusals = [r.message for r in caplog.records if "movie_db_restore_refused_ambiguous_row" in r.message]
    assert refusals and "title_year" in refusals[0], "the restore must give the ambiguity outcome"


def _agreeing_case(config: Config, fake_disks: list[Path], staging_tree: Path) -> tuple[Path, Path, Path]:
    """Seed F (its NFO and row agree, no other row holds its id), an unrelated folder, and stage F's film.

    Args:
        config: The integration config.
        fake_disks: The fake disk roots.
        staging_tree: The staging root.

    Returns:
        ``(F, the unrelated folder, the staged folder)``.
    """
    movies = fake_disks[0] / config.category(CID.MOVIES).folder_name
    folder_f = _filed_movie(movies / "Quillon Vale (2000)", "Quillon Vale", 2000, "910001", b"film-y")
    folder_other = _filed_movie(movies / "Brask Harbor (1999)", "Brask Harbor", 1999, "910009", b"other")
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    MediaIndex(_library_db(config), event_bus=EventBus()).close()
    conn = sqlite3.connect(str(_library_db(config)))
    _seed_row(conn, "Quillon Vale", 2000, "910001", "disk1", folder_f, 1_700_000_000)
    _seed_row(conn, "Brask Harbor", 1999, "910009", "disk1", folder_other, 1_700_000_100)
    conn.commit()
    conn.close()
    return folder_f, folder_other, _stage_release(config, staging_tree, "Quillon Vale (2000)", "Quillon Vale")


def test_control_unpinned_mount_probe_hides_the_replace(
    staging_tree: Path, fake_disks: list[Path], integration_config: Config, rsync_available: None
) -> None:
    """Control: with the disks read unmounted the agreeing restore's replace does not run (« disk full »).

    Shows why ``_scrape_then_dispatch`` pins the mount probe: unpinned, every « folder whole »
    assertion would pass whatever identity the restore handed over.
    """
    folder_f, _, _ = _agreeing_case(integration_config, fake_disks, staging_tree)
    before_f = _snapshot(folder_f)

    results, _ = _scrape_then_dispatch(integration_config, mounted=False)

    assert _snapshot(folder_f) == before_f
    assert any("full" in str(getattr(r, "reason", "")) for r in results), f"expected a disk-full skip: {results}"


def test_wrong_nfo_its_row_agrees_with_and_no_other_row_holds_replaces_nothing(
    staging_tree: Path, fake_disks: list[Path], integration_config: Config, rsync_available: None
) -> None:
    """NOT closed by row 818: F's NFO names film X, its row agrees, and no other row holds X.

    The restore still copies F's NFO (nothing can tell it is wrong from the index alone). This
    test pins what happens downstream: the dispatch finds F itself, the only folder holding X, and
    replaces it with the staged release of the film F holds (the same medium) — no OTHER filed
    folder is touched. The wrong ids travel with it. It is also the AGREEING CONTROL of the route
    tests: the restore is granted and the dispatch really replaces a filed folder.
    """
    config = integration_config
    folder_f, folder_other, staged = _agreeing_case(config, fake_disks, staging_tree)
    before_other = _snapshot(folder_other)
    staged_video = hashlib.sha256((staged / "Quillon Vale.mkv").read_bytes()).hexdigest()

    results, decisions = _scrape_then_dispatch(config)

    assert _snapshot(folder_other) == before_other, f"an unrelated folder was touched; dispatch: {results}"
    after_f = _snapshot(folder_f)
    assert after_f.get("Quillon Vale.mkv") == staged_video, f"F was not replaced by the release: {results}"
    assert "910001" in (folder_f / "Quillon Vale.nfo").read_text(encoding="utf-8")
    assert decisions == [], "a restored film creates no decision row"


def test_restored_nfo_named_after_another_title_stops_at_verify(
    staging_tree: Path, fake_disks: list[Path], integration_config: Config, rsync_available: None
) -> None:
    """Question f of row 818: a restored NFO whose file name is not the staged title's.

    The staged « Quillon Vale Remux (2000) » carries a partial NFO naming F's id, so the restore
    (id branch) copies F's « Quillon Vale.nfo ». Verify's ``nfo_present`` wants
    « Quillon Vale Remux.nfo »: its ERROR keeps the film out of the dispatch (nothing is moved,
    F stays whole, the release stays staged).
    """
    config = integration_config
    movies = fake_disks[0] / config.category(CID.MOVIES).folder_name
    folder_f = _filed_movie(movies / "Quillon Vale (2000)", "Quillon Vale", 2000, "910001", b"film-y")
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    MediaIndex(_library_db(config), event_bus=EventBus()).close()
    conn = sqlite3.connect(str(_library_db(config)))
    _seed_row(conn, "Quillon Vale", 2000, "910001", "disk1", folder_f, 1_700_000_000)
    conn.commit()
    conn.close()
    before_f = _snapshot(folder_f)
    staged = _stage_release(config, staging_tree, "Quillon Vale Remux (2000)", "Quillon Vale Remux")
    (staged / "release.nfo").write_text('<movie><uniqueid type="tmdb">910001</uniqueid></movie>', encoding="utf-8")

    results, _ = _scrape_then_dispatch(config)

    assert (staged / "Quillon Vale.nfo").is_file(), "the restore did not run: the question is not asked"
    assert results == [], f"the film reached the dispatch: {results}"
    assert _snapshot(folder_f) == before_f
    assert (staged / "Quillon Vale Remux.mkv").is_file()


def test_route_a_with_the_real_film_row_not_valid_loses_no_folder(
    staging_tree: Path, fake_disks: list[Path], integration_config: Config, rsync_available: None
) -> None:
    """Route A, the real X's row at ``nfo_status='invalid'``: the dispatch's id lookup still sees it.

    Correction round 1: the restore's « another row holds this id » count must read the rows the
    dispatch reads (every status), or F's NFO is copied and the dispatch replaces G.
    """
    config = integration_config
    movies = fake_disks[0] / config.category(CID.MOVIES).folder_name
    folder_f = _filed_movie(movies / "Quillon Vale (2000)", "Quillon Vale", 2000, "910001", b"film-y")
    folder_g = _filed_movie(movies / "Brask Harbor (1999)", "Brask Harbor", 1999, "910001", b"film-x")
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    MediaIndex(_library_db(config), event_bus=EventBus()).close()
    conn = sqlite3.connect(str(_library_db(config)))
    _seed_row(conn, "Quillon Vale", 2000, "910001", "disk1", folder_f, 1_700_000_000)
    _seed_row(conn, "Brask Harbor", 1999, "910001", "disk1", folder_g, 1_700_000_100, nfo_status="invalid")
    conn.commit()
    conn.close()
    before_f, before_g = _snapshot(folder_f), _snapshot(folder_g)
    staged = _stage_release(config, staging_tree, "Quillon Vale (2000)", "Quillon Vale")

    results, decisions = _scrape_then_dispatch(config)

    assert _snapshot(folder_g) == before_g, f"the real film X was replaced; dispatch: {results}"
    assert _snapshot(folder_f) == before_f, f"folder F was replaced; dispatch: {results}"
    assert (str(staged), "below_threshold") in decisions, f"no decision row for the staged film: {decisions}"


def test_route_b_with_one_homonym_row_not_valid_loses_no_folder(
    staging_tree: Path, fake_disks: list[Path], integration_config: Config, rsync_available: None
) -> None:
    """Route B, one homonym's row at ``nfo_status='missing'``: still two films of that title and year."""
    disks = [
        d.model_copy(update={"categories": [*d.categories, CID.MOVIES]}) if d.id == "disk2" else d
        for d in integration_config.disks
    ]
    config = integration_config.model_copy(update={"disks": disks})
    movies_folder = config.category(CID.MOVIES).folder_name
    folder_one = _filed_movie(
        fake_disks[0] / movies_folder / "Orvel Tamsin (2011)", "Orvel Tamsin", 2011, "920001", b"one"
    )
    folder_two = _filed_movie(
        fake_disks[1] / movies_folder / "Orvel Tamsin (2011)", "Orvel Tamsin", 2011, "920002", b"two"
    )
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    MediaIndex(_library_db(config), event_bus=EventBus()).close()
    conn = sqlite3.connect(str(_library_db(config)))
    _seed_row(conn, "Orvel Tamsin", 2011, "920001", "disk1", folder_one, 1_700_000_000)
    _seed_row(conn, "Orvel Tamsin", 2011, "920002", "disk2", folder_two, 1_700_000_100, nfo_status="missing")
    conn.commit()
    conn.close()
    before_one, before_two = _snapshot(folder_one), _snapshot(folder_two)
    staged = _stage_release(config, staging_tree, "Orvel Tamsin (2011)", "Orvel Tamsin")

    results, decisions = _scrape_then_dispatch(config)

    assert _snapshot(folder_one) == before_one, f"the valid homonym was replaced; dispatch: {results}"
    assert _snapshot(folder_two) == before_two, f"the other homonym was replaced; dispatch: {results}"
    assert (str(staged), "below_threshold") in decisions, f"no decision row for the staged film: {decisions}"

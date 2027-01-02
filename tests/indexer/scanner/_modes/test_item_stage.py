"""Tests for the scanner's item-stage mode."""

import json
import os
import sqlite3
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.core.artwork_naming import artwork_inventory
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.scanner._modes._item_stage import (
    ISSUE_NFO_INCOMPLETE,
    ISSUE_NFO_MISSING,
    _detect_issues,
    _ensure_disk_row,
    _nfo_facts,
    _read_episode_titles,
    _scan_seasons,
    build_item_row,
    scan_and_stage_dir,
    stage_library_items,
    upsert_item_with_attrs,
)
from personalscraper.indexer.scanner._modes._item_stage_types import (
    ISSUE_ACTORS_DIR,
    ISSUE_BAD_DIR_NAME,
    ISSUE_EMPTY_SUBDIR,
    ISSUE_JUNK_FILES,
    ISSUE_NTFS_UNSAFE,
    ISSUE_RELEASE_ARTIFACT,
)
from tests.conftest import LoggedEvents
from tests.fixtures.config import CANONICAL_STAGING_DIRS

# tests/indexer/scanner/_modes/ → parents[4] == repo root
MIGRATIONS_DIR = Path(__file__).resolve().parents[4] / "personalscraper" / "indexer" / "migrations"


def _make_db() -> sqlite3.Connection:
    """Real indexer schema (the baseline) via apply_migrations — never drifts.

    Foreign keys are on, as ``open_db`` sets them: the old chain's 009 left them on as a side effect of
    its table rebuild, which the baseline no longer does.
    """
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys=ON")
    apply_migrations(conn, MIGRATIONS_DIR)
    return conn


def test_build_item_row_routes_ids_and_canonical() -> None:
    """build_item_row routes provider IDs into external_ids_json + canonical."""
    row = build_item_row(
        title="The Godfather",
        kind="movie",
        year=1972,
        category_id="movies",
        tvdb_id=None,
        tmdb_id="238",
        nfo_default="tmdb",
        nfo_status="valid",
    )
    assert row["canonical_provider"] == "tmdb"
    assert row["title"] == "The Godfather"
    assert row["kind"] == "movie"
    # IDs live in external_ids_json (migration 005), NOT flat columns.
    assert json.loads(row["external_ids_json"])["tmdb"]["series_id"] == "238"


def test_upsert_item_with_attrs_creates_row() -> None:
    """upsert_item_with_attrs writes the media_item row and dispatch attrs."""
    conn = _make_db()
    row = build_item_row(
        title="Breaking Bad",
        kind="show",
        year=2008,
        category_id="tv_shows",
        tvdb_id="81189",
        tmdb_id="1396",
        nfo_default="tvdb",
        nfo_status="valid",
    )
    item_id = upsert_item_with_attrs(
        conn,
        row,
        attrs={
            item_repo._ATTR_DISPATCH_NORM_TITLE: "breaking bad",
            item_repo._ATTR_DISPATCH_DISK: "disk1",
            item_repo._ATTR_DISPATCH_PATH: "/mnt/disk1/series/Breaking Bad (2008)",
        },
    )
    assert isinstance(item_id, int)
    assert conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] == 1
    # show + tvdb_id → tvdb (kind beats the NFO-declared default).
    cp = conn.execute("SELECT canonical_provider FROM media_item WHERE id=?", (item_id,)).fetchone()[0]
    assert cp == "tvdb"
    # dispatch_normalized_title attr persisted (trailers / dispatch INNER JOIN on it).
    nt = conn.execute(
        "SELECT value FROM item_attribute WHERE item_id=? AND key=?",
        (item_id, item_repo._ATTR_DISPATCH_NORM_TITLE),
    ).fetchone()[0]
    assert nt == "breaking bad"


def _skips(events: list[dict[str, object]]) -> list[tuple[object, object]]:
    """Return the ``(folder, reason)`` of each folder skipped for holding no provider id.

    Args:
        events: The captured log events.

    Returns:
        One pair per skip event.
    """
    return [(e["media_dir"], e["reason"]) for e in events if e["event"] == "indexer.item.skipped_no_provider_id"]


def test_upsert_item_without_provider_id_is_refused() -> None:
    """A row holding no provider id is never created, and nothing is written for it."""
    conn = _make_db()
    row = build_item_row(
        title="Unknown Show",
        kind="show",
        year=None,
        category_id="tv_shows",
        tvdb_id=None,
        tmdb_id=None,
        nfo_default=None,
        nfo_status="missing",
    )

    with pytest.raises(item_repo.MissingProviderIdError):
        upsert_item_with_attrs(conn, row, attrs={}, issues=[{"type": "nfo_missing", "detail": None}])

    assert conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM item_issue").fetchone()[0] == 0


# ===========================================================================
# Migrated coverage from tests/library/test_scanner.py (lib-fold Phase 3).
#
# These tests were ported from the doomed legacy ``library`` scanner module's
# unit/integration suite onto the NEW entry points that absorbed that logic:
# ``scan_and_stage_dir`` (per-dir scan+stage, replaces scan_movie_dir /
# scan_tvshow_dir), ``stage_library_items`` (full library walk, replaces
# scan_library), ``_detect_issues`` (directory-hygiene detection), and
# ``_ensure_disk_row`` (DEV #50 disk-row reconciliation). The fixture shapes
# and assertions mirror the legacy tests, adapted to the new return values /
# DB writes. NONE of these import the legacy module being deleted.
# ===========================================================================


# ---------------------------------------------------------------------------
# Config fixture (mirrors test_scanner.scanner_config / test_full_pass1).
# ---------------------------------------------------------------------------


def _scanner_config(tmp_path: Path) -> Config:
    """Two-disk Config for the migrated stage_library_items walk tests.

    Mirrors ``test_scanner.scanner_config``: drive_a hosts movies, tv_shows and
    audiobooks; drive_b hosts animated tv shows. Folder names follow the
    ``default_label`` pattern ("films", "series", ...).

    Args:
        tmp_path: Pytest temporary directory.

    Returns:
        A :class:`Config` with two disks suitable for the migrated walk tests.
    """
    return Config(
        paths=PathConfig(
            torrent_complete_dir=tmp_path / "torrents",
            staging_dir=tmp_path / "staging",
            data_dir=tmp_path / ".data",
        ),
        disks=[
            DiskConfig(
                id="drive_a",
                path=tmp_path / "drive_a",
                categories=[CID.MOVIES, CID.TV_SHOWS, CID.AUDIOBOOKS],
            ),
            DiskConfig(
                id="drive_b",
                path=tmp_path / "drive_b",
                categories=[CID.TV_SHOWS_ANIMATION],
            ),
        ],
        categories={
            CID.MOVIES: CategoryConfig(folder_name="films"),
            CID.TV_SHOWS: CategoryConfig(folder_name="series"),
            CID.AUDIOBOOKS: CategoryConfig(folder_name="livres audios"),
            CID.TV_SHOWS_ANIMATION: CategoryConfig(folder_name="series animations"),
        },
        staging_dirs=CANONICAL_STAGING_DIRS,
    )


def _movie_cfg(tmp_path: Path) -> DiskConfig:
    """Return a single-disk DiskConfig hosting only the movies category."""
    return DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=[CID.MOVIES])


# ---------------------------------------------------------------------------
# stage_library_items — full library walk (replaces scan_library integration).
# ---------------------------------------------------------------------------


def test_stage_library_five_movies_two_shows(tmp_path: Path) -> None:
    """5 movies + 2 TV shows → correct row counts in all four tables.

    Migrated from ``test_scanner.test_five_movies_two_shows`` (drives
    ``stage_library_items`` instead of ``scan_library``).
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    films = disk_a / "films"
    series = disk_a / "series"
    films.mkdir(parents=True)
    series.mkdir(parents=True)

    for i in range(1, 6):
        movie = films / f"Movie {i} ({2010 + i})"
        movie.mkdir()
        (movie / f"Movie {i}.mkv").write_bytes(b"\x00" * 1000)
        (movie / f"Movie {i}.nfo").write_text(f'<movie><uniqueid type="tmdb">{100 + i}</uniqueid></movie>')

    for s in range(1, 3):
        show = series / f"Show {s} (202{s})"
        show.mkdir()
        (show / "tvshow.nfo").write_text(f'<tvshow><uniqueid type="tmdb">{200 + s}</uniqueid></tvshow>')
        (show / "poster.jpg").write_bytes(b"\x00")
        for sn in (1, 2):
            season_dir = show / f"Saison 0{sn}"
            season_dir.mkdir()
            for ep in range(1, 4):
                (season_dir / f"S0{sn}E0{ep} - Episode {ep}.mkv").write_bytes(b"\x00" * 100)
        (show / "season01-poster.jpg").write_bytes(b"\x00")

    staged = stage_library_items(conn, config, now_s=1000)

    assert staged == 7, f"expected 7 staged media dirs, got {staged}"
    count = conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0]
    assert count == 7, f"expected 7 media_item rows, got {count}"
    movie_count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind='movie'").fetchone()[0]
    show_count = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind='show'").fetchone()[0]
    assert movie_count == 5
    assert show_count == 2
    season_count = conn.execute("SELECT COUNT(*) FROM season").fetchone()[0]
    assert season_count == 4, f"expected 4 season rows, got {season_count}"
    episode_count = conn.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
    assert episode_count == 12, f"expected 12 episode rows, got {episode_count}"


def test_stage_library_skips_audiobooks(tmp_path: Path) -> None:
    """A full library walk does NOT index non-video categories (audiobooks).

    Audiobook author folders (``.m4b`` under ``livres audios``) are a configured
    category but are not movies/shows — the library/dispatch index must skip them
    so they never pollute the movie list as ``kind=movie`` rows.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    films = disk_a / "films"
    livres = disk_a / "livres audios"
    films.mkdir(parents=True)
    livres.mkdir(parents=True)

    # One real movie (must be indexed).
    movie = films / "A Movie (2020)"
    movie.mkdir()
    (movie / "A Movie.mkv").write_bytes(b"\x00" * 1000)
    (movie / "A Movie.nfo").write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')

    # One audiobook author folder (must be SKIPPED).
    book = livres / "Isaac Asimov"
    book.mkdir()
    (book / "Foundation.m4b").write_bytes(b"\x00" * 100)

    staged = stage_library_items(conn, config, now_s=1000)

    assert staged == 1, f"only the movie should be staged, got {staged}"
    titles = [r[0] for r in conn.execute("SELECT title FROM media_item ORDER BY title").fetchall()]
    assert titles == ["A Movie"], f"audiobook author folder must not be indexed, got {titles}"


def test_stage_library_purges_legacy_audiobook_rows(tmp_path: Path) -> None:
    """The full-scan walk purges stale non-video (audiobook) ``media_item`` rows.

    An older build staged audiobook author folders as ``kind=movie`` rows. The
    walk no longer produces them, so — being upsert-only — it must converge
    legacy data by deleting them rather than leaving them in the movie list.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    (config.disks[0].path / "films").mkdir(parents=True)

    # Seed a legacy audiobook row exactly as an old build would have staged it.
    conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, "
        "external_ids_json, date_created, date_modified, is_locked, preferred_lang) "
        "VALUES ('movie', 'Isaac Asimov', 'Isaac Asimov', NULL, 'audiobooks', '{}', 1, 1, 0, 'fr')"
    )
    assert conn.execute("SELECT COUNT(*) FROM media_item WHERE category_id = 'audiobooks'").fetchone()[0] == 1

    stage_library_items(conn, config, now_s=1000)

    remaining = conn.execute("SELECT COUNT(*) FROM media_item WHERE category_id = 'audiobooks'").fetchone()[0]
    assert remaining == 0, "legacy audiobook rows must be purged by the full-scan walk"


def test_stage_library_media_item_fields_populated(tmp_path: Path) -> None:
    """media_item rows carry correct title, year, category_id, nfo_status, kind, ids.

    Migrated from ``test_scanner.test_media_item_fields_populated``.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "films").mkdir(parents=True)
    movie = disk_a / "films" / "Inception (2010)"
    movie.mkdir()
    (movie / "Inception.mkv").write_bytes(b"\x00" * 1000)
    (movie / "Inception.nfo").write_text('<movie><uniqueid type="tmdb">27205</uniqueid></movie>')

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM media_item WHERE title = 'Inception'").fetchone()
    assert row is not None
    assert row["kind"] == "movie"
    assert row["year"] == 2010
    assert row["category_id"] == CID.MOVIES
    assert row["nfo_status"] == "valid"
    assert json.loads(row["external_ids_json"])["tmdb"]["series_id"] == "27205"


def test_stage_library_season_fields_populated(tmp_path: Path) -> None:
    """Season rows carry correct item_id, number, episode_count, has_poster.

    Migrated from ``test_scanner.test_season_fields_populated``.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "series").mkdir(parents=True)
    show = disk_a / "series" / "Fallout (2024)"
    show.mkdir()
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">106379</uniqueid></tvshow>')
    (show / "poster.jpg").write_bytes(b"\x00")
    s01 = show / "Saison 01"
    s01.mkdir()
    (s01 / "S01E01 - Pilot.mkv").write_bytes(b"\x00" * 100)
    (s01 / "S01E02 - Second.mkv").write_bytes(b"\x00" * 100)
    (show / "season01-poster.jpg").write_bytes(b"\x00")

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    item_row = conn.execute("SELECT id FROM media_item WHERE title = 'Fallout'").fetchone()
    assert item_row is not None
    season_row = conn.execute(
        "SELECT * FROM season WHERE item_id = ? AND number = 1",
        (item_row["id"],),
    ).fetchone()
    assert season_row is not None
    assert season_row["episode_count"] == 2
    assert season_row["has_poster"] == 1


def test_stage_library_episode_stubs_created(tmp_path: Path) -> None:
    """Episode stubs are inserted (one per video file per season).

    Migrated from ``test_scanner.test_episode_stubs_created``.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "series").mkdir(parents=True)
    show = disk_a / "series" / "TestShow (2023)"
    show.mkdir()
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">9999</uniqueid></tvshow>')
    s01 = show / "Saison 01"
    s01.mkdir()
    for ep in range(1, 6):
        (s01 / f"S01E0{ep}.mkv").write_bytes(b"\x00" * 100)

    stage_library_items(conn, config, now_s=1000)

    ep_count = conn.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
    assert ep_count == 5


def test_stage_library_provider_ids_columns_populated_from_nfo(tmp_path: Path) -> None:
    """Rich NFO populates external_ids_json + ratings_json + canonical_provider.

    Migrated from ``test_scanner.test_provider_ids_columns_populated_from_nfo``
    (P7 regression: all three families surfaced, ratings source-mapped,
    canonical from <uniqueid default="true">). The new path derives
    ``canonical_provider`` deterministically from kind+IDs (show with tvdb_id →
    'tvdb'), which agrees with the NFO-declared default here.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "series").mkdir(parents=True)
    show = disk_a / "series" / "Breaking Bad (2008)"
    show.mkdir()
    (show / "tvshow.nfo").write_text(
        "<tvshow>"
        '<uniqueid type="tvdb" default="true">81189</uniqueid>'
        '<uniqueid type="tmdb">1396</uniqueid>'
        '<uniqueid type="imdb">tt0903747</uniqueid>'
        "<ratings>"
        '<rating name="imdb" max="10"><value>9.5</value><votes>2000000</votes></rating>'
        '<rating name="themoviedb" max="10"><value>8.9</value><votes>1500</votes></rating>'
        "</ratings>"
        "</tvshow>"
    )

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM media_item WHERE title = 'Breaking Bad'").fetchone()
    assert row is not None
    eids = json.loads(row["external_ids_json"])
    assert eids["tvdb"]["series_id"] == "81189"
    assert eids["tmdb"]["series_id"] == "1396"
    assert eids["imdb"]["series_id"] == "tt0903747"
    assert row["canonical_provider"] == "tvdb"
    ratings = json.loads(row["ratings_json"])
    sources = {entry["source"] for entry in ratings["entries"]}
    assert sources == {"imdb", "tmdb"}


def test_stage_library_canonical_show_tmdb_default_normalized_to_tvdb(tmp_path: Path) -> None:
    """A show NFO declaring tmdb-default must still resolve to canonical_provider='tvdb'.

    Migrated from
    ``test_scanner.test_canonical_provider_insertion_path_normalizes_show_tmdb_default``
    (Phase 14.1): kind-deterministic SSOT beats the NFO-declared default.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "series").mkdir(parents=True)
    show = disk_a / "series" / "12 Monkeys (2015)"
    show.mkdir()
    (show / "tvshow.nfo").write_text(
        "<tvshow>"
        '<uniqueid default="true" type="tmdb">60948</uniqueid>'
        '<uniqueid type="tvdb">272644</uniqueid>'
        '<uniqueid type="imdb">tt3148266</uniqueid>'
        "</tvshow>"
    )
    s01 = show / "Saison 01"
    s01.mkdir()
    (s01 / "S01E01.mkv").write_bytes(b"\x00")

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT canonical_provider FROM media_item WHERE title = '12 Monkeys'").fetchone()
    assert row is not None
    assert row["canonical_provider"] == "tvdb", (
        f"Show with tvdb_id must yield canonical_provider='tvdb', got {row['canonical_provider']!r}"
    )


def test_stage_library_canonical_movie_tvdb_default_normalized_to_tmdb(tmp_path: Path) -> None:
    """A movie NFO declaring tvdb-default must still resolve to canonical_provider='tmdb'.

    Migrated from
    ``test_scanner.test_canonical_provider_insertion_path_normalizes_movie_tvdb_default``.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "films").mkdir(parents=True)
    movie = disk_a / "films" / "Inception (2010)"
    movie.mkdir()
    (movie / "Inception.nfo").write_text(
        "<movie>"
        '<uniqueid default="true" type="tvdb">99999</uniqueid>'
        '<uniqueid type="tmdb">27205</uniqueid>'
        '<uniqueid type="imdb">tt1375666</uniqueid>'
        "</movie>"
    )
    (movie / "Inception.mkv").write_bytes(b"\x00")

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT canonical_provider FROM media_item WHERE title = 'Inception'").fetchone()
    assert row is not None
    assert row["canonical_provider"] == "tmdb", (
        f"Movie with tmdb_id must yield canonical_provider='tmdb', got {row['canonical_provider']!r}"
    )


def test_stage_library_season_columns_refresh_on_rescan(tmp_path: Path) -> None:
    """Season columns (has_poster, episodes_with_nfo) refresh on every walk.

    Migrated from ``test_scanner.test_season_columns_refresh_on_rescan`` (P8):
    a row inserted before its poster/sibling-NFO landed must pick them up on
    the second walk (upsert_season, not INSERT OR IGNORE).
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "series").mkdir(parents=True)
    show = disk_a / "series" / "Fallout (2024)"
    show.mkdir()
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">106379</uniqueid></tvshow>')
    s01 = show / "Saison 01"
    s01.mkdir()
    (s01 / "S01E01 - Pilot.mkv").write_bytes(b"\x00")

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    before = conn.execute("SELECT has_poster, episodes_with_nfo FROM season WHERE number = 1").fetchone()
    assert before["has_poster"] == 0
    assert before["episodes_with_nfo"] == 0

    (show / "season01-poster.jpg").write_bytes(b"\x00")
    (s01 / "S01E01 - Pilot.nfo").write_text("<episodedetails><title>Pilot</title></episodedetails>")

    stage_library_items(conn, config, now_s=2000)

    after = conn.execute("SELECT has_poster, episodes_with_nfo FROM season WHERE number = 1").fetchone()
    assert after["has_poster"] == 1
    assert after["episodes_with_nfo"] == 1


def test_stage_library_episode_title_persisted_from_nfo(tmp_path: Path) -> None:
    """episode.title is read from the sibling NFO; episodes without an NFO get NULL.

    Migrated from ``test_scanner.test_episode_title_persisted_from_nfo`` (P9).
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "series").mkdir(parents=True)
    show = disk_a / "series" / "TestShow (2023)"
    show.mkdir()
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">9999</uniqueid></tvshow>')
    s01 = show / "Saison 01"
    s01.mkdir()
    (s01 / "S01E01 - Pilot.mkv").write_bytes(b"\x00")
    (s01 / "S01E01 - Pilot.nfo").write_text("<episodedetails><title>Pilot</title></episodedetails>")
    (s01 / "S01E02 - Second.mkv").write_bytes(b"\x00")
    (s01 / "S01E02 - Second.nfo").write_text("<episodedetails><title>The Second One</title></episodedetails>")
    (s01 / "S01E03 - Third.mkv").write_bytes(b"\x00")

    stage_library_items(conn, config, now_s=1000)

    rows = conn.execute(
        """
        SELECT e.number, e.title
        FROM episode e
        JOIN season s ON s.id = e.season_id
        JOIN media_item m ON m.id = s.item_id
        WHERE m.title = 'TestShow' AND s.number = 1
        ORDER BY e.number
        """
    ).fetchall()
    titles = {row[0]: row[1] for row in rows}
    assert titles[1] == "Pilot"
    assert titles[2] == "The Second One"
    assert titles[3] is None


def test_stage_library_unmounted_disk_skipped(tmp_path: Path) -> None:
    """Disks whose path does not exist are skipped; no rows inserted.

    Migrated from ``test_scanner.test_unmounted_disk_skipped``.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    # Neither drive_a nor drive_b directories are created.
    staged = stage_library_items(conn, config, now_s=1000)

    assert staged == 0
    count = conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0]
    assert count == 0


def test_stage_library_idempotent_second_call(tmp_path: Path) -> None:
    """Calling stage_library_items twice does not create duplicate media_item rows.

    Migrated from ``test_scanner.test_idempotent_second_call`` (upsert on
    (kind, title)).
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "films").mkdir(parents=True)
    movie = disk_a / "films" / "Dune (2021)"
    movie.mkdir()
    (movie / "Dune.mkv").write_bytes(b"\x00" * 1000)
    (movie / "Dune.nfo").write_text('<movie><uniqueid type="tmdb">438631</uniqueid></movie>')

    stage_library_items(conn, config, now_s=1000)
    stage_library_items(conn, config, now_s=2000)

    count = conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0]
    assert count == 1, f"expected 1 after two calls (upsert), got {count}"


def test_stage_library_skips_a_movie_without_nfo(tmp_path: Path, logged_events: LoggedEvents) -> None:
    """A movie with no NFO is skipped: no row, and its folder logged with its reason."""
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "films").mkdir(parents=True)
    movie = disk_a / "films" / "NoNfo (2024)"
    movie.mkdir()
    (movie / "NoNfo.mkv").write_bytes(b"\x00" * 1000)

    with logged_events() as events:
        staged = stage_library_items(conn, config, now_s=1000)

    assert staged == 0
    assert conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] == 0
    assert _skips(events) == [(str(movie), ISSUE_NFO_MISSING)]


def test_stage_library_dispatch_attrs_written_for_each_item(tmp_path: Path) -> None:
    """Each item gets dispatch_path + dispatch_disk + dispatch_normalized_title.

    Migrated from ``test_scanner.test_dispatch_attrs_written_for_each_item``:
    downstream INNER JOINs (trailers cross-disk index, dispatch media-index,
    release_linker) rely on these flex attributes.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "films").mkdir(parents=True)
    movie = disk_a / "films" / "Tenet (2020)"
    movie.mkdir()
    (movie / "Tenet.mkv").write_bytes(b"\x00" * 1000)
    (movie / "Tenet.nfo").write_text('<movie><uniqueid type="tmdb">577922</uniqueid></movie>')

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT id FROM media_item WHERE title = 'Tenet'").fetchone()
    assert row is not None
    attrs = {
        r["key"]: r["value"]
        for r in conn.execute(
            "SELECT key, value FROM item_attribute WHERE item_id = ?",
            (row["id"],),
        ).fetchall()
    }
    assert attrs.get(item_repo._ATTR_DISPATCH_PATH) == str(movie)
    assert attrs.get(item_repo._ATTR_DISPATCH_DISK) == config.disks[0].id
    assert attrs.get(item_repo._ATTR_DISPATCH_NORM_TITLE) == "tenet"


def test_stage_library_item_issue_rows_persisted_for_dirty_dir(tmp_path: Path) -> None:
    """A movie with .actors/ + junk file gets matching item_issue rows.

    Migrated from ``test_scanner.test_item_issue_rows_persisted_for_dirty_dir``.
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "films").mkdir(parents=True)
    movie = disk_a / "films" / "Dirty (2024)"
    movie.mkdir()
    (movie / "Dirty.mkv").write_bytes(b"\x00" * 1000)
    (movie / "Dirty.nfo").write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')
    (movie / ".actors").mkdir()
    (movie / ".DS_Store").write_text("")

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    item_row = conn.execute("SELECT id FROM media_item WHERE title = 'Dirty'").fetchone()
    assert item_row is not None
    issue_types = {
        r["type"]
        for r in conn.execute(
            "SELECT type FROM item_issue WHERE item_id = ?",
            (item_row["id"],),
        ).fetchall()
    }
    assert ISSUE_ACTORS_DIR in issue_types
    assert ISSUE_JUNK_FILES in issue_types


def test_stage_library_item_issue_drops_resolved_on_rescan(tmp_path: Path) -> None:
    """Cleaning up an issue between walks removes the matching item_issue row.

    Migrated from ``test_scanner.test_item_issue_drops_resolved_issues_on_rescan``
    (upsert_item_with_attrs DELETEs the whole issue set on every scan).
    """
    conn = _make_db()
    config = _scanner_config(tmp_path)
    disk_a = config.disks[0].path
    (disk_a / "films").mkdir(parents=True)
    movie = disk_a / "films" / "Cleaned (2024)"
    movie.mkdir()
    (movie / "Cleaned.mkv").write_bytes(b"\x00" * 1000)
    (movie / "Cleaned.nfo").write_text('<movie><uniqueid type="tmdb">2</uniqueid></movie>')
    actors_dir = movie / ".actors"
    actors_dir.mkdir()

    stage_library_items(conn, config, now_s=1000)

    conn.row_factory = sqlite3.Row
    item_row = conn.execute("SELECT id FROM media_item WHERE title = 'Cleaned'").fetchone()
    assert item_row is not None
    item_id = item_row["id"]
    before = {r["type"] for r in conn.execute("SELECT type FROM item_issue WHERE item_id = ?", (item_id,)).fetchall()}
    assert ISSUE_ACTORS_DIR in before

    actors_dir.rmdir()
    stage_library_items(conn, config, now_s=2000)

    after = {r["type"] for r in conn.execute("SELECT type FROM item_issue WHERE item_id = ?", (item_id,)).fetchall()}
    assert ISSUE_ACTORS_DIR not in after


# ---------------------------------------------------------------------------
# scan_and_stage_dir — per-media-dir scan+stage (replaces scan_movie_dir /
# scan_tvshow_dir). Drives a single directory directly.
# ---------------------------------------------------------------------------


def test_scan_and_stage_dir_complete_movie(tmp_path: Path) -> None:
    """A complete movie dir → one valid-NFO media_item row, no hygiene issues.

    Migrated from ``test_scanner.TestScanMovieDir.test_complete_movie``
    (drives ``scan_and_stage_dir`` and asserts on DB writes instead of the
    legacy ``LibraryItem`` return).
    """
    conn = _make_db()
    disk_cfg = _movie_cfg(tmp_path)
    movie = tmp_path / "films" / "The Matrix (1999)"
    movie.mkdir(parents=True)
    (movie / "The Matrix.mkv").write_bytes(b"\x00" * 1000)
    (movie / "The Matrix.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
    (movie / "The Matrix-poster.jpg").write_bytes(b"\x00")
    (movie / "The Matrix-landscape.jpg").write_bytes(b"\x00")

    item_id = scan_and_stage_dir(conn, movie, disk_cfg, CID.MOVIES, "movie", now_s=1000)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM media_item WHERE id = ?", (item_id,)).fetchone()
    assert row["title"] == "The Matrix"
    assert row["year"] == 1999
    assert row["kind"] == "movie"
    assert row["nfo_status"] == "valid"
    assert row["category_id"] == CID.MOVIES
    assert json.loads(row["external_ids_json"])["tmdb"]["series_id"] == "603"
    artwork = json.loads(row["artwork_json"])
    assert artwork["poster"] is True
    assert artwork["landscape"] is True
    # A complete movie dir carries no item_issue rows.
    issue_count = conn.execute("SELECT COUNT(*) FROM item_issue WHERE item_id = ?", (item_id,)).fetchone()[0]
    assert issue_count == 0
    # No seasons for a movie.
    season_count = conn.execute("SELECT COUNT(*) FROM season WHERE item_id = ?", (item_id,)).fetchone()[0]
    assert season_count == 0


@pytest.mark.parametrize("name", ["loop", "loop.mkv", "loop.nfo"])
def test_a_link_that_loops_on_itself_fails_nothing_of_its_folder(tmp_path: Path, name: str) -> None:
    """Neither a file nor a folder: the rest of the folder is read as if it were not there."""
    (tmp_path / "poster.jpg").write_bytes(b"x")
    season = tmp_path / "Season 01"
    season.mkdir()
    (season / "Show S01E01.mkv").write_bytes(b"x")
    before = (artwork_inventory(tmp_path), _detect_issues(tmp_path, "Show", 2020, True), _scan_seasons(tmp_path))
    for folder in (tmp_path, season):
        (folder / name).symlink_to(folder / name)

    assert (
        artwork_inventory(tmp_path),
        _detect_issues(tmp_path, "Show", 2020, True),
        _scan_seasons(tmp_path),
    ) == before
    assert set(_read_episode_titles(season)) == {1}


def test_scan_and_stage_dir_missing_nfo_skipped(tmp_path: Path, logged_events: LoggedEvents) -> None:
    """A movie dir with no NFO → no row, skipped for ``nfo_missing``."""
    conn = _make_db()
    disk_cfg = _movie_cfg(tmp_path)
    movie = tmp_path / "films" / "NoNfo (2024)"
    movie.mkdir(parents=True)
    (movie / "NoNfo.mkv").write_bytes(b"\x00" * 1000)

    with logged_events() as events:
        item_id = scan_and_stage_dir(conn, movie, disk_cfg, CID.MOVIES, "movie", now_s=1000)

    assert item_id is None
    assert conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] == 0
    assert _skips(events) == [(str(movie), ISSUE_NFO_MISSING)]


def test_scan_and_stage_dir_incomplete_nfo_skipped(tmp_path: Path, logged_events: LoggedEvents) -> None:
    """A movie dir whose NFO holds no usable ``<uniqueid>`` → no row, skipped for ``nfo_incomplete``."""
    conn = _make_db()
    disk_cfg = _movie_cfg(tmp_path)
    movie = tmp_path / "films" / "Incomplete (2024)"
    movie.mkdir(parents=True)
    (movie / "Incomplete.mkv").write_bytes(b"\x00" * 1000)
    # Present NFO but no usable <uniqueid> → is_nfo_complete is False.
    (movie / "Incomplete.nfo").write_text("<movie><title>Incomplete</title></movie>")

    with logged_events() as events:
        item_id = scan_and_stage_dir(conn, movie, disk_cfg, CID.MOVIES, "movie", now_s=1000)

    assert item_id is None
    assert conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] == 0
    assert _skips(events) == [(str(movie), ISSUE_NFO_INCOMPLETE)]


def test_scan_and_stage_dir_complete_show_seasons_episodes(tmp_path: Path) -> None:
    """A complete show dir stages the show row + season + episode rows.

    Migrated from ``test_scanner.TestScanTvshowDir.test_complete_show``.
    """
    conn = _make_db()
    disk_cfg = DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=[CID.TV_SHOWS])
    show = tmp_path / "series" / "Fallout (2024)"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">106379</uniqueid></tvshow>')
    (show / "poster.jpg").write_bytes(b"\x00")
    (show / "landscape.jpg").write_bytes(b"\x00")
    s01 = show / "Saison 01"
    s01.mkdir()
    (s01 / "S01E01 - The Beginning.mkv").write_bytes(b"\x00" * 1000)
    (s01 / "S01E01 - The Beginning.nfo").write_text("<episodedetails/>")
    (show / "season01-poster.jpg").write_bytes(b"\x00")

    item_id = scan_and_stage_dir(conn, show, disk_cfg, CID.TV_SHOWS, "show", now_s=1000)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM media_item WHERE id = ?", (item_id,)).fetchone()
    assert row["title"] == "Fallout"
    assert row["year"] == 2024
    assert row["kind"] == "show"
    assert row["nfo_status"] == "valid"
    artwork = json.loads(row["artwork_json"])
    assert artwork["poster"] is True
    season = conn.execute("SELECT * FROM season WHERE item_id = ? AND number = 1", (item_id,)).fetchone()
    assert season is not None
    assert season["episode_count"] == 1
    assert season["has_poster"] == 1
    assert season["episodes_with_nfo"] == 1


def test_scan_and_stage_dir_show_multiple_seasons(tmp_path: Path) -> None:
    """A show with two season dirs → two season rows with matching episode counts.

    Migrated from ``test_scanner.TestScanTvshowDir.test_show_multiple_seasons``.
    """
    conn = _make_db()
    disk_cfg = DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=[CID.TV_SHOWS])
    show = tmp_path / "series" / "Show (2020)"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">1</uniqueid></tvshow>')
    (show / "poster.jpg").write_bytes(b"\x00")
    for sn in (1, 2):
        s = show / f"Saison 0{sn}"
        s.mkdir()
        for ep in range(1, 4):
            (s / f"S0{sn}E0{ep} - Ep.mkv").write_bytes(b"\x00" * 100)

    item_id = scan_and_stage_dir(conn, show, disk_cfg, CID.TV_SHOWS, "show", now_s=1000)

    conn.row_factory = sqlite3.Row
    seasons = conn.execute(
        "SELECT number, episode_count FROM season WHERE item_id = ? ORDER BY number", (item_id,)
    ).fetchall()
    assert len(seasons) == 2
    assert seasons[0]["episode_count"] == 3
    assert seasons[1]["episode_count"] == 3


def test_scan_and_stage_dir_specials_dir_produces_season_zero(tmp_path: Path) -> None:
    """A ``Specials/`` dir must produce a season row (number=0) + its episode rows.

    Regression for FIX L1: ``SEASON_DIR_RE`` was widened to match ``Specials``,
    but ``_scan_seasons`` parsed the number with ``int(name.split()[-1])`` and
    silently dropped ``Specials`` (``int("Specials")`` raised). The fix wires
    ``season_number_from_dir`` (Specials → 0) and threads the *real* season
    directory through so episodes are read from ``Specials/`` (not a
    reconstructed ``Saison 00/``).
    """
    conn = _make_db()
    disk_cfg = DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=[CID.TV_SHOWS])
    show = tmp_path / "series" / "Specials Show (2021)"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">42</uniqueid></tvshow>')
    specials = show / "Specials"
    specials.mkdir()
    (show / "season-specials-poster.jpg").write_bytes(b"image")
    (specials / "S00E01 - Behind the Scenes.mkv").write_bytes(b"\x00" * 100)
    (specials / "S00E01 - Behind the Scenes.nfo").write_text(
        "<episodedetails><title>Behind the Scenes</title></episodedetails>"
    )

    item_id = scan_and_stage_dir(conn, show, disk_cfg, CID.TV_SHOWS, "show", now_s=1000)

    conn.row_factory = sqlite3.Row
    # Season 0 row exists for the Specials dir.
    season = conn.execute(
        "SELECT * FROM season WHERE item_id = ? AND number = 0",
        (item_id,),
    ).fetchone()
    assert season is not None, "Specials/ dir must create a season row with number=0"
    assert season["episode_count"] == 1
    assert season["has_poster"] == 1
    # The episode row exists and its title was read from the REAL Specials/ NFO
    # (proves the season dir was threaded through, not reconstructed as Saison 00).
    ep = conn.execute(
        "SELECT number, title FROM episode WHERE season_id = ?",
        (season["id"],),
    ).fetchone()
    assert ep is not None
    assert ep["number"] == 1
    assert ep["title"] == "Behind the Scenes"


# ---------------------------------------------------------------------------
# _detect_issues — directory-hygiene detection (port of scanner._detect_issues).
# Returns ``(deduped issue list, actors_dir bool)``.
# ---------------------------------------------------------------------------


def test_detect_issues_actors_dir(tmp_path: Path) -> None:
    """``.actors/`` subdir → ISSUE_ACTORS_DIR + actors_dir bool True.

    Migrated from ``test_scanner.TestScanMovieDir.test_movie_with_actors_dir``.
    """
    movie = tmp_path / "Movie (2024)"
    movie.mkdir()
    (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
    (movie / ".actors").mkdir()
    (movie / ".actors" / "Actor.jpg").write_bytes(b"\x00")

    issues, actors_dir = _detect_issues(movie, "Movie", 2024, is_tvshow=False, category_id=CID.MOVIES)

    assert actors_dir is True
    assert ISSUE_ACTORS_DIR in issues


def test_detect_issues_empty_subdir(tmp_path: Path) -> None:
    """An empty subdir in a movie → ISSUE_EMPTY_SUBDIR.

    Migrated from ``test_scanner.TestScanMovieDir.test_movie_with_empty_subdir``.
    """
    movie = tmp_path / "Movie (2024)"
    movie.mkdir()
    (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
    (movie / "Subs").mkdir()

    issues, _ = _detect_issues(movie, "Movie", 2024, is_tvshow=False, category_id=CID.MOVIES)

    assert ISSUE_EMPTY_SUBDIR in issues


def test_detect_issues_junk_files(tmp_path: Path) -> None:
    """A ``.DS_Store`` junk file → ISSUE_JUNK_FILES.

    Migrated from ``test_scanner.TestScanMovieDir.test_movie_with_junk_files``.
    """
    movie = tmp_path / "Movie (2024)"
    movie.mkdir()
    (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
    (movie / ".DS_Store").write_bytes(b"\x00")

    issues, _ = _detect_issues(movie, "Movie", 2024, is_tvshow=False, category_id=CID.MOVIES)

    assert ISSUE_JUNK_FILES in issues


def test_detect_issues_bad_dir_name(tmp_path: Path) -> None:
    """A movie dir with no ``(Year)`` → ISSUE_BAD_DIR_NAME.

    Migrated from ``test_scanner.TestScanMovieDir.test_movie_bad_dir_name``.
    The year=None signal comes from parse_title_year, passed in here directly.
    """
    movie = tmp_path / "Some Movie"
    movie.mkdir()
    (movie / "movie.mkv").write_bytes(b"\x00" * 1000)

    issues, _ = _detect_issues(movie, "Some Movie", None, is_tvshow=False, category_id=CID.MOVIES)

    assert ISSUE_BAD_DIR_NAME in issues


def test_detect_issues_macos_resource_forks_flagged(tmp_path: Path) -> None:
    """MacOS resource fork files (``._*``) → ISSUE_JUNK_FILES.

    Migrated from ``test_scanner.TestScanMovieDir.test_macos_resource_forks_flagged``.
    """
    movie = tmp_path / "Movie (2024)"
    movie.mkdir()
    (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
    (movie / "._Movie.mkv").write_bytes(b"\x00" * 100)

    issues, _ = _detect_issues(movie, "Movie", 2024, is_tvshow=False, category_id=CID.MOVIES)

    assert ISSUE_JUNK_FILES in issues


def test_detect_issues_audiobook_no_year_not_flagged(tmp_path: Path) -> None:
    """Audiobooks by author name (no year) must NOT flag bad_dir_naming.

    Migrated from ``test_scanner.TestScanMovieDir.test_audiobook_no_year_not_flagged``.
    """
    book = tmp_path / "Isaac Asimov"
    book.mkdir()
    (book / "Foundation.mp3").write_bytes(b"\x00" * 1000)

    issues, _ = _detect_issues(book, "Isaac Asimov", None, is_tvshow=False, category_id=CID.AUDIOBOOKS)

    assert ISSUE_BAD_DIR_NAME not in issues


def test_detect_issues_ntfs_unsafe_filename_flagged(tmp_path: Path) -> None:
    """A file with an NTFS-illegal ':' → ISSUE_NTFS_UNSAFE.

    Migrated from ``test_scanner.TestNtfsUnsafeDetection.test_ntfs_unsafe_filename_flagged``.
    """
    movie = tmp_path / "Movie (2024)"
    movie.mkdir()
    (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
    (movie / "Spirale : L'Héritage.txt").write_bytes(b"\x00")

    issues, _ = _detect_issues(movie, "Movie", 2024, is_tvshow=False, category_id=CID.MOVIES)

    assert ISSUE_NTFS_UNSAFE in issues


def test_detect_issues_release_artifact_for_non_season_empty_dir_in_show(tmp_path: Path) -> None:
    """A non-season empty dir inside a show → ISSUE_RELEASE_ARTIFACT (not EMPTY_SUBDIR).

    Covers the ``is_tvshow`` branch of _detect_issues, which the legacy
    movie-only tests never exercised directly.
    """
    show = tmp_path / "Show (2024)"
    show.mkdir()
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">1</uniqueid></tvshow>')
    (show / "empty_release_dir").mkdir()  # non-season empty dir

    issues, _ = _detect_issues(show, "Show", 2024, is_tvshow=True, category_id=CID.TV_SHOWS)

    assert ISSUE_RELEASE_ARTIFACT in issues
    assert ISSUE_EMPTY_SUBDIR not in issues


# ---------------------------------------------------------------------------
# _ensure_disk_row — DEV #50 disk-row reconciliation (SELECT-by-label).
# ---------------------------------------------------------------------------


def test_ensure_disk_row_no_duplicate_when_row_has_real_uuid(tmp_path: Path) -> None:
    """No duplicate row when a bootstrap row already exists with a real VolumeUUID.

    Migrated from
    ``test_scanner.TestEnsureDiskRowNoDuplicate.test_ensure_disk_row_no_duplicate_when_row_has_real_uuid``
    (DEV #50): bootstrap inserts uuid=VolumeUUID, label=disk_cfg.id; the
    by-label lookup must find it so no second row is inserted.
    """
    conn = _make_db()
    disk_cfg = DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=[CID.MOVIES])

    real_uuid = "F7E3C03C-1234-5678-ABCD-000000000001"
    conn.execute(
        "INSERT INTO disk (uuid, label, mount_path, last_seen_at, merkle_root, is_mounted, unreachable_strikes) "
        "VALUES (?, ?, ?, ?, NULL, 1, 0)",
        (real_uuid, disk_cfg.id, str(disk_cfg.path), 1000),
    )

    result = _ensure_disk_row(conn, disk_cfg, now_s=2000)

    disk_count = conn.execute("SELECT COUNT(*) FROM disk").fetchone()[0]
    assert disk_count == 1, (
        f"Expected 1 disk row after _ensure_disk_row, got {disk_count} (DEV #50 regression: duplicate row was inserted)"
    )
    assert result.uuid == real_uuid
    assert result.label == disk_cfg.id


def test_ensure_disk_row_inserts_when_no_existing_row(tmp_path: Path) -> None:
    """A new disk row is inserted when no row exists for the label.

    Migrated from
    ``test_scanner.TestEnsureDiskRowNoDuplicate.test_ensure_disk_row_inserts_when_no_existing_row``.
    """
    conn = _make_db()
    disk_cfg = DiskConfig(id="drive_b", path=tmp_path / "drive_b", categories=[CID.TV_SHOWS])

    result = _ensure_disk_row(conn, disk_cfg, now_s=1000)

    disk_count = conn.execute("SELECT COUNT(*) FROM disk").fetchone()[0]
    assert disk_count == 1, f"Expected 1 disk row after insert, got {disk_count}"
    assert result.label == disk_cfg.id
    assert result.id > 0


def test_ensure_disk_row_idempotent_when_row_uses_config_id_as_uuid(tmp_path: Path) -> None:
    """Idempotent when the existing row used uuid=disk_cfg.id (library fallback path).

    Migrated from
    ``test_scanner.TestEnsureDiskRowNoDuplicate.test_ensure_disk_row_idempotent_when_row_already_uses_config_id_as_uuid``.
    """
    conn = _make_db()
    disk_cfg = DiskConfig(id="drive_c", path=tmp_path / "drive_c", categories=[CID.MOVIES])

    _ensure_disk_row(conn, disk_cfg, now_s=1000)
    _ensure_disk_row(conn, disk_cfg, now_s=2000)

    disk_count = conn.execute("SELECT COUNT(*) FROM disk").fetchone()[0]
    assert disk_count == 1, f"Expected 1 disk row after two _ensure_disk_row calls, got {disk_count}"


# ---------------------------------------------------------------------------
# date_metadata_refreshed population (rescrape-target feature, Phase 2.1).
# Regression: build_item_row previously hardcoded None for this column so the
# rescrape predicate (date_metadata_refreshed IS NULL) always matched every
# item, preventing incremental re-scrapes. The fix populates the scan epoch
# when nfo_status == 'valid', leaving None for invalid/missing NFO items.
# ---------------------------------------------------------------------------


def test_build_item_row_valid_nfo_sets_date_refreshed() -> None:
    """build_item_row sets date_metadata_refreshed to scan_epoch when nfo_status='valid'.

    Regression for the always-None bug: the rescrape candidate predicate
    (``date_metadata_refreshed IS NULL``) must NOT match items with a valid
    NFO after a scan.
    """
    row = build_item_row(
        title="Some Movie",
        kind="movie",
        year=2020,
        category_id="movies",
        tvdb_id=None,
        tmdb_id="12345",
        nfo_default="tmdb",
        nfo_status="valid",
        scan_epoch=12345,
    )
    assert row["date_metadata_refreshed"] == 12345, (
        f"Expected date_metadata_refreshed=12345 for nfo_status='valid', got {row['date_metadata_refreshed']!r}"
    )


def test_build_item_row_invalid_nfo_keeps_date_refreshed_none() -> None:
    """build_item_row keeps date_metadata_refreshed=None when nfo_status is not 'valid'.

    Items with a missing or invalid NFO must remain rescrape candidates
    (the IS NULL predicate must still match them).
    """
    for bad_status in ("missing", "invalid"):
        row = build_item_row(
            title="Some Movie",
            kind="movie",
            year=2020,
            category_id="movies",
            tvdb_id=None,
            tmdb_id=None,
            nfo_default=None,
            nfo_status=bad_status,  # type: ignore[arg-type]
            scan_epoch=12345,
        )
        assert row["date_metadata_refreshed"] is None, (
            f"Expected date_metadata_refreshed=None for nfo_status={bad_status!r}, "
            f"got {row['date_metadata_refreshed']!r}"
        )


def test_scan_and_stage_dir_valid_nfo_sets_date_refreshed(tmp_path: Path) -> None:
    """scan_and_stage_dir threads the run timestamp into date_metadata_refreshed for a valid NFO.

    Integration test: proves the scan epoch travels from the now_s argument
    through scan_and_stage_dir → build_item_row → upsert_item_with_attrs and
    lands in the persisted media_item row.
    """
    conn = _make_db()
    disk_cfg = _movie_cfg(tmp_path)
    movie = tmp_path / "films" / "Blade Runner (1982)"
    movie.mkdir(parents=True)
    (movie / "Blade Runner.mkv").write_bytes(b"\x00" * 1000)
    # Complete NFO with a valid <uniqueid> → nfo_status='valid'.
    (movie / "Blade Runner.nfo").write_text('<movie><uniqueid type="tmdb">78</uniqueid></movie>')

    run_timestamp = 99999
    item_id = scan_and_stage_dir(conn, movie, disk_cfg, CID.MOVIES, "movie", now_s=run_timestamp)

    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT date_metadata_refreshed FROM media_item WHERE id = ?", (item_id,)).fetchone()
    assert row is not None
    assert row["date_metadata_refreshed"] == run_timestamp, (
        f"Expected date_metadata_refreshed={run_timestamp}, got {row['date_metadata_refreshed']!r}"
    )


# ---------------------------------------------------------------------------
# Truthful episode counting + phantom purge (2026-07-15, Friends S9 « 49 eps »)
# ---------------------------------------------------------------------------


def _seed_show_with_season(tmp_path: Path, filenames: list[str]) -> Config:
    """Build a one-show library whose Saison 09 contains *filenames*."""
    config = _scanner_config(tmp_path)
    series = config.disks[0].path / "series"
    show = series / "Friends (1994)"
    season = show / "Saison 09"
    season.mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tvdb">79168</uniqueid></tvshow>')
    for name in filenames:
        (season / name).write_bytes(b"\x00" * 100)
    return config


def test_stage_library_duplicates_do_not_inflate_episode_count(tmp_path: Path) -> None:
    """Duplicate variants of one episode count as ONE episode, not three.

    Live incident: Friends S9 (23 real episodes) reached « 49 épisodes »
    because episode_count was the raw video-file count and range-insert then
    fabricated phantom rows 24..49.
    """
    conn = _make_db()
    config = _seed_show_with_season(
        tmp_path,
        [
            "S09E01 - Un.mkv",
            "S09E02 - Deux.mkv",
            "S09E02 - Deux (1).mkv",  # duplicate variant of E02
            "S09E23-24 - Finale.mkv",  # span covers two episodes
        ],
    )

    stage_library_items(conn, config, now_s=1000)

    row = conn.execute("SELECT episode_count FROM season WHERE number = 9").fetchone()
    assert row[0] == 4, f"expected 4 distinct episodes (1,2,23,24), got {row[0]}"
    numbers = [r[0] for r in conn.execute("SELECT number FROM episode ORDER BY number")]
    assert numbers == [1, 2, 23, 24], f"only evidenced numbers may exist, got {numbers}"


def test_stage_library_purges_phantom_episode_rows(tmp_path: Path) -> None:
    """A rescan deletes legacy fabricated episode rows with no file evidence.

    Pre-fix scans inserted ``range(1, file_count+1)`` rows; those phantoms
    (no release, no on-disk number) persisted forever because the upsert
    never deletes. The item stage must self-heal them.
    """
    conn = _make_db()
    config = _seed_show_with_season(tmp_path, ["S09E01 - Un.mkv", "S09E02 - Deux.mkv"])

    # First pass creates the season; then simulate the legacy corruption.
    stage_library_items(conn, config, now_s=1000)
    season_id = conn.execute("SELECT id FROM season WHERE number = 9").fetchone()[0]
    conn.executemany(
        "INSERT OR IGNORE INTO episode (season_id, number, title) VALUES (?, ?, NULL)",
        [(season_id, n) for n in range(3, 50)],
    )
    assert conn.execute("SELECT COUNT(*) FROM episode").fetchone()[0] == 49

    # Rescan → phantoms purged, evidenced rows kept.
    stage_library_items(conn, config, now_s=2000)

    numbers = [r[0] for r in conn.execute("SELECT number FROM episode ORDER BY number")]
    assert numbers == [1, 2], f"phantom rows must be purged on rescan, got {numbers}"


def test_stage_library_purge_spares_release_linked_rows(tmp_path: Path) -> None:
    """The purge never deletes an episode row referenced by a media_release.

    A release link is ownership evidence even when the current directory
    listing lacks a parseable file for that number (e.g. the file was linked
    by the walk under a name the title-reader skipped).
    """
    conn = _make_db()
    config = _seed_show_with_season(tmp_path, ["S09E01 - Un.mkv"])

    stage_library_items(conn, config, now_s=1000)
    season_id = conn.execute("SELECT id FROM season WHERE number = 9").fetchone()[0]
    cur = conn.execute(
        "INSERT INTO episode (season_id, number, title) VALUES (?, 7, NULL)",
        (season_id,),
    )
    conn.execute("INSERT INTO media_release (episode_id) VALUES (?)", (cur.lastrowid,))

    stage_library_items(conn, config, now_s=2000)

    numbers = [r[0] for r in conn.execute("SELECT number FROM episode ORDER BY number")]
    assert numbers == [1, 7], f"release-linked rows must survive the purge, got {numbers}"


def test_stage_library_purges_stale_seasons_without_dirs(tmp_path: Path) -> None:
    """A season row whose directory vanished (and holds no releases) is purged.

    Live shape (2026-07-15): « New Girl » kept DB seasons 1-3/5-6 full of
    phantom episodes although only ``Saison 04`` exists on disk — the
    per-season purge never visits a season without a directory.
    """
    conn = _make_db()
    config = _seed_show_with_season(tmp_path, ["S09E01 - Un.mkv"])

    stage_library_items(conn, config, now_s=1000)
    item_id = conn.execute("SELECT item_id FROM season WHERE number = 9").fetchone()[0]
    # Legacy corruption: seasons with no on-disk dir, phantom episodes, no releases.
    for stale_number in (1, 2):
        cur = conn.execute(
            "INSERT INTO season (item_id, number, episode_count) VALUES (?, ?, 5)",
            (item_id, stale_number),
        )
        conn.executemany(
            "INSERT INTO episode (season_id, number, title) VALUES (?, ?, NULL)",
            [(cur.lastrowid, n) for n in range(1, 6)],
        )
    assert conn.execute("SELECT COUNT(*) FROM season").fetchone()[0] == 3

    stage_library_items(conn, config, now_s=2000)

    numbers = [r[0] for r in conn.execute("SELECT number FROM season ORDER BY number")]
    assert numbers == [9], f"stale seasons must be purged on rescan, got {numbers}"
    ep_count = conn.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
    assert ep_count == 1, "their phantom episodes must cascade away"


@pytest.mark.parametrize(
    ("files", "filed_elsewhere", "rows"),
    [
        pytest.param(["S09E01 - Un.mkv"], (2, 3), 3, id="episodes-on-another-disk"),
        pytest.param(["Bonus.mkv", "Interview.mkv"], (), 0, id="files-with-no-episode-number"),
    ],
)
def test_a_scan_never_writes_a_season_count_its_rows_do_not_hold(
    tmp_path: Path, files: list[str], filed_elsewhere: tuple[int, ...], rows: int
) -> None:
    """A second full scan leaves the count equal to the rows: it used to write what this one folder holds.

    ``library-fix-season-counts`` corrected the count, the next full scan made it wrong again, and its dry run said
    zero or one according to which had come last.
    """
    conn = _make_db()
    config = _seed_show_with_season(tmp_path, files)
    stage_library_items(conn, config, now_s=1000)
    season_id = conn.execute("SELECT id FROM season WHERE number = 9").fetchone()[0]
    for number in filed_elsewhere:
        cur = conn.execute("INSERT INTO episode (season_id, number, title) VALUES (?, ?, NULL)", (season_id, number))
        conn.execute("INSERT INTO media_release (episode_id) VALUES (?)", (cur.lastrowid,))

    stage_library_items(conn, config, now_s=2000)

    held = conn.execute("SELECT COUNT(*) FROM episode WHERE season_id = ?", (season_id,)).fetchone()[0]
    count = conn.execute("SELECT episode_count FROM season WHERE id = ?", (season_id,)).fetchone()[0]
    assert (held, count) == (rows, rows)


def test_stage_library_stale_season_with_release_survives(tmp_path: Path) -> None:
    """A dir-less season whose episodes hold releases is NEVER purged.

    Multi-disk shows keep one media_item; walking disk A must not destroy
    seasons whose files live on disk B — the release link is the evidence.
    """
    conn = _make_db()
    config = _seed_show_with_season(tmp_path, ["S09E01 - Un.mkv"])

    stage_library_items(conn, config, now_s=1000)
    item_id = conn.execute("SELECT item_id FROM season WHERE number = 9").fetchone()[0]
    cur = conn.execute(
        "INSERT INTO season (item_id, number, episode_count) VALUES (?, 2, 1)",
        (item_id,),
    )
    stale_season_id = cur.lastrowid
    cur = conn.execute(
        "INSERT INTO episode (season_id, number, title) VALUES (?, 1, NULL)",
        (stale_season_id,),
    )
    conn.execute("INSERT INTO media_release (episode_id) VALUES (?)", (cur.lastrowid,))

    stage_library_items(conn, config, now_s=2000)

    numbers = [r[0] for r in conn.execute("SELECT number FROM season ORDER BY number")]
    assert numbers == [2, 9], f"release-backed seasons must survive, got {numbers}"


def test_stage_library_indexes_existing_media_whatever_the_disk_categories(tmp_path: Path) -> None:
    """A disk's existing media are staged even when its categories no longer list them.

    A disk's ``categories`` gate where NEW media go (dispatch eligibility), not
    what is indexed: a frozen disk configured ``["audiobooks"]`` still holds
    series whose new episodes land there. Walking only the configured
    categories left every such item un-refreshed, and a rebuild dropped them.
    """
    conn = _make_db()
    config = Config(
        paths=PathConfig(
            torrent_complete_dir=tmp_path / "torrents",
            staging_dir=tmp_path / "staging",
            data_dir=tmp_path / ".data",
        ),
        disks=[
            DiskConfig(id="open_disk", path=tmp_path / "open_disk", categories=[CID.MOVIES, CID.TV_SHOWS]),
            DiskConfig(id="frozen_disk", path=tmp_path / "frozen_disk", categories=[CID.AUDIOBOOKS]),
        ],
        categories={
            CID.MOVIES: CategoryConfig(folder_name="films"),
            CID.TV_SHOWS: CategoryConfig(folder_name="series"),
            CID.AUDIOBOOKS: CategoryConfig(folder_name="audiobooks"),
        },
        staging_dirs=CANONICAL_STAGING_DIRS,
    )
    (tmp_path / "open_disk" / "films").mkdir(parents=True)
    show = tmp_path / "frozen_disk" / "series" / "Frozen Show (2019)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tvdb">4242</uniqueid></tvshow>')
    (show / "Saison 01" / "S01E01 - Pilot.mkv").write_bytes(b"\x00" * 100)

    stage_library_items(conn, config, now_s=1000)
    stage_library_items(conn, config, now_s=2000)

    rows = conn.execute(
        "SELECT m.id, m.kind, m.category_id, m.date_modified, a.value FROM media_item m "
        "JOIN item_attribute a ON a.item_id = m.id AND a.key = 'dispatch_disk'"
    ).fetchall()
    assert len(rows) == 1, f"the frozen disk's show must be one staged item, got {rows}"
    _id, kind, category_id, date_modified, dispatch_disk = rows[0]
    assert (kind, category_id, dispatch_disk) == ("show", CID.TV_SHOWS, "frozen_disk")
    assert date_modified == 2000, "the second full scan must refresh the item"


# ---------------------------------------------------------------------------
# The NFO facts the index keeps: overview, poster_url, date_provider_read.
# ---------------------------------------------------------------------------

_NFO_MTIME = 1_700_000_000.0
_SCAN_STAMP = 1_800_000_000


def _facts(conn: sqlite3.Connection, item_id: int) -> tuple[str | None, str | None, float | None]:
    """Return ``(overview, poster_url, date_provider_read)`` of one media_item row."""
    row = conn.execute(
        "SELECT overview, poster_url, date_provider_read FROM media_item WHERE id = ?", (item_id,)
    ).fetchone()
    return tuple(row)


def _movie_with_nfo(tmp_path: Path, body: str) -> Path:
    """Create ``films/Arrival (2016)`` holding a movie NFO whose mtime is ``_NFO_MTIME``."""
    movie = tmp_path / "films" / "Arrival (2016)"
    movie.mkdir(parents=True)
    (movie / "Arrival.mkv").write_bytes(b"\x00" * 1000)
    nfo = movie / "Arrival.nfo"
    nfo.write_text(f'<movie><uniqueid type="tmdb">329865</uniqueid>{body}</movie>')
    os.utime(nfo, (_NFO_MTIME, _NFO_MTIME))
    return movie


def test_scan_fills_overview_and_poster_from_the_nfo(tmp_path: Path) -> None:
    """``<plot>`` fills ``overview`` and the first poster thumb fills ``poster_url``."""
    conn = _make_db()
    movie = _movie_with_nfo(
        tmp_path,
        "<plot>A linguist meets the visitors.</plot>"
        '<thumb aspect="landscape">https://img/landscape.jpg</thumb>'
        '<thumb aspect="poster" preview="https://img/w342/p1.jpg">https://img/p1.jpg</thumb>'
        '<thumb aspect="poster">https://img/p2.jpg</thumb>',
    )

    item_id = scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=_SCAN_STAMP)

    overview, poster_url, _ = _facts(conn, item_id)
    assert overview == "A linguist meets the visitors."
    assert poster_url == "https://img/p1.jpg"


def test_scan_date_provider_read_is_the_nfo_mtime_not_the_scan_clock(tmp_path: Path) -> None:
    """``date_provider_read`` is the NFO file's mtime, never the scan stamp."""
    conn = _make_db()
    movie = _movie_with_nfo(tmp_path, "<plot>x</plot>")

    item_id = scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=_SCAN_STAMP)

    _, _, date_provider_read = _facts(conn, item_id)
    assert date_provider_read != _SCAN_STAMP
    assert date_provider_read == _NFO_MTIME


def test_scan_nfo_without_plot_or_poster_leaves_them_null(tmp_path: Path) -> None:
    """An NFO with no ``<plot>`` (or an empty one) and no poster thumb → both NULL."""
    conn = _make_db()
    movie = _movie_with_nfo(tmp_path, "<plot>  </plot>")

    item_id = scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=_SCAN_STAMP)

    overview, poster_url, date_provider_read = _facts(conn, item_id)
    assert overview is None
    assert poster_url is None
    assert date_provider_read == _NFO_MTIME


def test_scan_show_poster_skips_season_thumbs(tmp_path: Path) -> None:
    """A show's poster is its own first poster thumb, not a season's."""
    conn = _make_db()
    disk_cfg = DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=[CID.TV_SHOWS])
    show = tmp_path / "series" / "Severance (2022)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "tvshow.nfo").write_text(
        '<tvshow><uniqueid type="tvdb">371980</uniqueid><plot>Work and life, split.</plot>'
        '<thumb aspect="poster" type="season" season="1">https://img/s1.jpg</thumb>'
        '<thumb aspect="poster">https://img/show.jpg</thumb></tvshow>'
    )

    item_id = scan_and_stage_dir(conn, show, disk_cfg, CID.TV_SHOWS, "show", now_s=_SCAN_STAMP)

    overview, poster_url, _ = _facts(conn, item_id)
    assert overview == "Work and life, split."
    assert poster_url == "https://img/show.jpg"


def test_rescan_without_an_nfo_keeps_the_previous_facts(tmp_path: Path) -> None:
    """A re-scan that reads no NFO keeps the facts already stored (COALESCE)."""
    conn = _make_db()
    movie = _movie_with_nfo(tmp_path, '<plot>Kept.</plot><thumb aspect="poster">https://img/p.jpg</thumb>')
    disk_cfg = _movie_cfg(tmp_path)
    item_id = scan_and_stage_dir(conn, movie, disk_cfg, CID.MOVIES, "movie", now_s=_SCAN_STAMP)
    (movie / "Arrival.nfo").unlink()

    rescanned_id = scan_and_stage_dir(conn, movie, disk_cfg, CID.MOVIES, "movie", now_s=_SCAN_STAMP + 60)

    assert rescanned_id == item_id
    assert _facts(conn, item_id) == ("Kept.", "https://img/p.jpg", _NFO_MTIME)


def test_unreadable_nfo_yields_no_provider_read_date(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An NFO that fails to parse yields no fact at all, its mtime included."""
    movie = _movie_with_nfo(tmp_path, "<plot>x</plot>")

    def _raise(*_args: object, **_kwargs: object) -> None:
        raise ET.ParseError("not well-formed")

    monkeypatch.setattr("personalscraper.indexer.scanner._modes._item_stage.read_nfo_root", _raise)

    assert _nfo_facts(movie / "Arrival.nfo") == {"overview": None, "poster_url": None, "date_provider_read": None}


# ---------------------------------------------------------------------------
# The title every screen says (row 413): the NFO's, not the folder's.
# ---------------------------------------------------------------------------


def test_a_filed_show_reads_back_under_the_title_its_nfo_names_not_its_folders(tmp_path: Path) -> None:
    """The folder drops the colon the filesystem refuses; the library, its search and the sheet's row keep it.

    Row 413: the follow and the sheet before filing said « The Rookie : Le Flic de Los Angeles », the library
    and the filed sheet « The Rookie Le Flic de Los Angeles » (the folder's title). One medium, one title.
    """
    from personalscraper.indexer.db import ensure_library_schema
    from personalscraper.indexer.library_view import LibraryIndex

    db_path = tmp_path / "library.db"
    ensure_library_schema(db_path)
    conn = sqlite3.connect(db_path)
    disk_cfg = DiskConfig(id="drive_a", path=tmp_path / "drive_a", categories=[CID.TV_SHOWS])
    show = tmp_path / "series" / "The Rookie Le Flic de Los Angeles (2018)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "tvshow.nfo").write_text(
        '<tvshow><title>The Rookie : Le Flic de Los Angeles</title><uniqueid type="tvdb">350665</uniqueid>'
        "<plot>A man starts over.</plot></tvshow>"
    )
    item_id = scan_and_stage_dir(conn, show, disk_cfg, CID.TV_SHOWS, "show", now_s=_SCAN_STAMP)
    assert item_id is not None
    conn.commit()
    conn.close()

    with LibraryIndex(db_path).reader() as reader:
        holders = reader.holders("tvdb", "350665", "show")

    assert [holder.title for holder in holders] == ["The Rookie : Le Flic de Los Angeles"]


# ---------------------------------------------------------------------------
# Old-style (pre-<uniqueid>) movie NFOs: the folder-named NFO and its legacy id tags give the film an item.
# ---------------------------------------------------------------------------

_LEGACY_BODY = "<movie><title>Sample Film</title><id>tt0000001</id><tmdbid>12345</tmdbid></movie>"


def _legacy_movie(tmp_path: Path, nfo_name: str, body: str = _LEGACY_BODY, folder: str = "Sample Film (1995)") -> Path:
    """Create a movie folder holding one video and one NFO named ``nfo_name``.

    Args:
        tmp_path: Pytest temporary directory.
        nfo_name: File name of the NFO written in the folder.
        body: The NFO content.
        folder: The folder name.

    Returns:
        The movie folder.
    """
    movie = tmp_path / "drive_a" / "films" / folder
    movie.mkdir(parents=True)
    (movie / f"{folder}.mkv").write_bytes(b"\x00" * 1000)
    (movie / nfo_name).write_text(body)
    return movie


def test_old_style_folder_named_nfo_gives_the_film_an_item(tmp_path: Path) -> None:
    """« Title (Year).nfo » with ``<id>tt…</id>`` and ``<tmdbid>`` and no ``<uniqueid>`` → one item (row 749).

    Red on develop: only ``<title>.nfo`` was read, and only with a ``<uniqueid>``, so the folder gave
    no item and the film was on no screen. The item keeps ``nfo_status`` « invalid »: its NFO is
    still to be rewritten by the scraper.
    """
    conn = _make_db()
    movie = _legacy_movie(tmp_path, "Sample Film (1995).nfo")

    item_id = scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000)

    assert item_id is not None
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM media_item WHERE id = ?", (item_id,)).fetchone()
    ids = json.loads(row["external_ids_json"])
    assert ids["imdb"]["series_id"] == "tt0000001"
    assert ids["tmdb"]["series_id"] == "12345"
    assert row["canonical_provider"] == "tmdb"
    assert row["nfo_status"] == "invalid"
    assert row["overview"] is None and row["date_provider_read"] is None
    issues = [r[0] for r in conn.execute("SELECT type FROM item_issue WHERE item_id = ?", (item_id,))]
    assert ISSUE_NFO_INCOMPLETE in issues


def test_old_style_nfo_named_after_the_parsed_title_is_read_too(tmp_path: Path) -> None:
    """The legacy tags of ``<title>.nfo`` (the other accepted name) give the item as well."""
    conn = _make_db()
    movie = _legacy_movie(tmp_path, "Sample Film.nfo")

    assert scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000) is not None


def test_old_style_nfo_of_a_folder_name_that_does_not_parse(tmp_path: Path) -> None:
    """A folder with no « (YYYY) » is named by its whole name: its NFO, named the same, is read."""
    conn = _make_db()
    movie = _legacy_movie(tmp_path, "Sample Film HD.nfo", folder="Sample Film HD")

    item_id = scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000)

    assert item_id is not None
    row = conn.execute("SELECT title, year FROM media_item WHERE id = ?", (item_id,)).fetchone()
    assert (row[0], row[1]) == ("Sample Film HD", None)


def test_standard_nfo_wins_over_the_old_style_one(tmp_path: Path) -> None:
    """A complete ``<uniqueid>`` NFO and an old-style one disagree: the standard one gives every id."""
    conn = _make_db()
    movie = _legacy_movie(tmp_path, "Sample Film (1995).nfo")
    (movie / "Sample Film.nfo").write_text('<movie><uniqueid type="tmdb">777</uniqueid></movie>')

    item_id = scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000)

    ids = json.loads(conn.execute("SELECT external_ids_json FROM media_item WHERE id = ?", (item_id,)).fetchone()[0])
    assert ids["tmdb"]["series_id"] == "777"
    assert "imdb" not in ids or not ids["imdb"].get("series_id")


def test_standard_nfo_named_after_the_folder_gives_the_item(tmp_path: Path) -> None:
    """A complete standard NFO under the folder's own name is read (it used to give no identity)."""
    conn = _make_db()
    movie = _legacy_movie(
        tmp_path,
        "Sample Film (1995).nfo",
        '<movie><title>Sample : Film</title><uniqueid type="tmdb">777</uniqueid></movie>',
    )

    item_id = scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000)

    assert item_id is not None
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT nfo_status FROM media_item WHERE id = ?", (item_id,)).fetchone()
    assert row["nfo_status"] == "valid"
    # The display title comes from that same NFO, not from the absent ``<title>.nfo``.
    display = conn.execute(
        "SELECT value FROM item_attribute WHERE item_id = ? AND key = ?", (item_id, item_repo._ATTR_DISPLAY_TITLE)
    ).fetchone()
    assert display is not None and display["value"] == "Sample : Film"


@pytest.mark.parametrize(
    "body",
    [
        "<movie><id>tt0000001</id><imdbid>tt0000002</imdbid></movie>",
        "<movie><tmdbid>1</tmdbid><tmdbid>2</tmdbid></movie>",
    ],
)
def test_old_style_nfo_naming_two_ids_of_one_provider_gives_no_id_and_says_why(
    tmp_path: Path, logged_events: LoggedEvents, body: str
) -> None:
    """Two disagreeing tags: no id is guessed; the folder is skipped for ``nfo_legacy_ids_conflict`` and counted."""
    conn = _make_db()
    movie = _legacy_movie(tmp_path, "Sample Film (1995).nfo", body)
    skipped: dict[str, int] = {}

    with logged_events() as events:
        item_id = scan_and_stage_dir(
            conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000, skipped=skipped
        )

    assert item_id is None
    assert conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] == 0
    assert _skips(events) == [(str(movie), "nfo_legacy_ids_conflict")]
    assert skipped == {"nfo_legacy_ids_conflict": 1}


@pytest.mark.parametrize(
    "body",
    [
        "<movie><id>12345</id></movie>",  # digits-only <id>: TVDB or TMDB, not guessed
        "<movie><tvdbid>79168</tvdbid></movie>",  # a film has no TVDB id
        "<movie><tmdbid>0</tmdbid><id>None</id></movie>",  # placeholders
        "<tvshow><id>tt0000001</id></tvshow>",  # not a movie root
    ],
)
def test_old_style_nfo_with_no_usable_tag_stays_skipped_with_its_reason(
    tmp_path: Path, logged_events: LoggedEvents, body: str
) -> None:
    """An old-style NFO naming no id the scanner may take gives no item, said ``nfo_incomplete``."""
    conn = _make_db()
    movie = _legacy_movie(tmp_path, "Sample Film (1995).nfo", body)
    skipped: dict[str, int] = {}

    with logged_events() as events:
        item_id = scan_and_stage_dir(
            conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000, skipped=skipped
        )

    assert item_id is None
    assert _skips(events) == [(str(movie), ISSUE_NFO_INCOMPLETE)]
    assert skipped == {ISSUE_NFO_INCOMPLETE: 1}


def test_two_old_style_nfos_naming_different_ids_give_no_id_and_say_why(
    tmp_path: Path, logged_events: LoggedEvents
) -> None:
    """``<title>.nfo`` and ``<folder>.nfo`` name two different tmdb ids: none is picked, the conflict is said."""
    conn = _make_db()
    movie = _legacy_movie(tmp_path, "Sample Film (1995).nfo", "<movie><tmdbid>2</tmdbid></movie>")
    (movie / "Sample Film.nfo").write_text("<movie><tmdbid>1</tmdbid></movie>")
    skipped: dict[str, int] = {}

    with logged_events() as events:
        item_id = scan_and_stage_dir(
            conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000, skipped=skipped
        )

    assert item_id is None
    assert conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] == 0
    assert _skips(events) == [(str(movie), "nfo_legacy_ids_conflict")]
    assert skipped == {"nfo_legacy_ids_conflict": 1}


def _assert_unreadable_skip(tmp_path: Path, logged_events: LoggedEvents, movie: Path) -> None:
    """Scan *movie* and check it gives no item, skipped and counted for ``nfo_unreadable``.

    Args:
        tmp_path: Pytest temporary directory.
        logged_events: The log capture fixture.
        movie: The movie folder.
    """
    conn = _make_db()
    skipped: dict[str, int] = {}

    with logged_events() as events:
        item_id = scan_and_stage_dir(
            conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000, skipped=skipped
        )

    assert item_id is None
    assert conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] == 0
    assert _skips(events) == [(str(movie), "nfo_unreadable")]
    assert skipped == {"nfo_unreadable": 1}


@pytest.mark.parametrize("broken", ["Sample Film.nfo", "Sample Film (1995).nfo"])
def test_an_old_style_nfo_beside_a_candidate_that_is_not_xml_gives_no_id(
    tmp_path: Path, logged_events: LoggedEvents, broken: str
) -> None:
    """One candidate does not parse (ParseError): the other's legacy ids are not taken; ``nfo_unreadable`` is said."""
    movie = _legacy_movie(tmp_path, "Sample Film (1995).nfo")
    (movie / "Sample Film.nfo").write_text(_LEGACY_BODY)
    (movie / broken).write_text("<<not xml")

    _assert_unreadable_skip(tmp_path, logged_events, movie)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_an_old_style_nfo_beside_a_candidate_that_cannot_be_read_gives_no_id(
    tmp_path: Path, logged_events: LoggedEvents
) -> None:
    """One candidate raises a read error (OSError): the other's legacy ids are not taken; ``nfo_unreadable`` is said."""
    movie = _legacy_movie(tmp_path, "Sample Film (1995).nfo")
    unreadable = movie / "Sample Film.nfo"
    unreadable.write_text('<movie><uniqueid type="tmdb">999</uniqueid></movie>')
    unreadable.chmod(0)
    try:
        _assert_unreadable_skip(tmp_path, logged_events, movie)
    finally:
        unreadable.chmod(0o644)


def test_a_truncated_standard_nfo_does_not_hand_the_identity_to_the_old_style_one(
    tmp_path: Path, logged_events: LoggedEvents
) -> None:
    """The review's probe: ``<title>.nfo`` naming tmdb 999 cut short, legacy ``<folder>.nfo`` naming 12345 → no id.

    Red at bf35f4bfd: the folder took tmdb 12345 from the legacy file, a guess, as the cut file may name another film.
    """
    movie = _legacy_movie(tmp_path, "Sample Film (1995).nfo")
    (movie / "Sample Film.nfo").write_text('<movie><uniqueid type="tmdb">999</uniq')

    _assert_unreadable_skip(tmp_path, logged_events, movie)


def test_a_complete_standard_nfo_still_wins_beside_a_truncated_candidate(tmp_path: Path) -> None:
    """The standard rule is unchanged: a complete ``<uniqueid>`` NFO gives the identity whatever the other file is."""
    conn = _make_db()
    movie = _legacy_movie(
        tmp_path,
        "Sample Film (1995).nfo",
        '<movie><title>Sample Film</title><uniqueid type="tmdb">777</uniqueid></movie>',
    )
    (movie / "Sample Film.nfo").write_text("<movie><tmdbid>12")

    item_id = scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000)

    ids = json.loads(conn.execute("SELECT external_ids_json FROM media_item WHERE id = ?", (item_id,)).fetchone()[0])
    assert ids["tmdb"]["series_id"] == "777"


def test_old_style_nfo_under_another_name_gives_no_identity(tmp_path: Path) -> None:
    """A stray old-style NFO (a name that is neither the title's nor the folder's) is not read."""
    conn = _make_db()
    movie = _legacy_movie(tmp_path, "Another Film (2001).nfo")

    assert scan_and_stage_dir(conn, movie, _movie_cfg(tmp_path), CID.MOVIES, "movie", now_s=1000) is None


def test_old_style_nfo_of_a_show_is_not_read(tmp_path: Path) -> None:
    """The legacy tags are a movie rule: ``tvshow.nfo`` keeps needing its ``<uniqueid>``."""
    conn = _make_db()
    show = tmp_path / "drive_a" / "series" / "Sample Show (2020)"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text("<tvshow><id>tt0000001</id><tmdbid>5</tmdbid></tvshow>")

    assert scan_and_stage_dir(conn, show, _movie_cfg(tmp_path), CID.TV_SHOWS, "show", now_s=1000) is None


def test_stage_library_counts_the_folders_it_cannot_identify_per_reason(tmp_path: Path) -> None:
    """``stage_library_items`` hands the count per reason of the folders left without an item."""
    conn = _make_db()
    config = _scanner_config(tmp_path)
    films = config.disks[0].path / "films"
    films.mkdir(parents=True)
    for name, nfo_body in (
        ("Gets Item (1995)", _LEGACY_BODY),
        ("Conflict One (1996)", "<movie><tmdbid>1</tmdbid><tmdbid>2</tmdbid></movie>"),
        ("Conflict Two (1997)", "<movie><tmdbid>3</tmdbid><tmdbid>4</tmdbid></movie>"),
        ("No Nfo (1998)", None),
    ):
        folder = films / name
        folder.mkdir()
        (folder / f"{name}.mkv").write_bytes(b"\x00" * 10)
        if nfo_body is not None:
            (folder / f"{name}.nfo").write_text(nfo_body)
    skipped: dict[str, int] = {}

    staged = stage_library_items(conn, config, now_s=1000, skipped=skipped)

    assert staged == 1
    assert skipped == {"nfo_legacy_ids_conflict": 2, ISSUE_NFO_MISSING: 1}


def _staged_folder(tmp_path: Path, kind: str) -> tuple[Path, DiskConfig, str]:
    """Make one complete movie or show folder.

    Args:
        tmp_path: The test's directory.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        The folder, its disk and its category.
    """
    category = CID.MOVIES if kind == "movie" else CID.TV_SHOWS
    disk_cfg = DiskConfig(id="drive_a", path=tmp_path, categories=[category])
    folder = tmp_path / "library" / "Invented (2020)"
    inside = folder if kind == "movie" else folder / "Saison 01"
    inside.mkdir(parents=True)
    if kind == "movie":
        (folder / "Invented.nfo").write_text('<movie><title>Invented</title><uniqueid type="tmdb">1</uniqueid></movie>')
        (folder / "Invented.mkv").write_bytes(b"")
    else:
        (folder / "tvshow.nfo").write_text('<tvshow><title>Invented</title><uniqueid type="tvdb">1</uniqueid></tvshow>')
        (inside / "Invented - S01E01.mkv").write_bytes(b"")
        (inside / "Invented - S01E01.nfo").write_text("<episodedetails><title>One</title></episodedetails>")
    (folder / "poster.jpg").write_bytes(b"")
    return folder, disk_cfg, category


@pytest.mark.parametrize("kind", ["movie", "show"])
def test_staging_a_folder_reads_each_sheet_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    """Seven readings of one sheet are seven trips to a slow disk, for each of thousands of folders."""
    folder, disk_cfg, category = _staged_folder(tmp_path, kind)
    read: list[str] = []
    read_bytes = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda path: read.append(path.name) or read_bytes(path))

    assert scan_and_stage_dir(_make_db(), folder, disk_cfg, category, kind, now_s=1000) is not None

    assert read
    assert len(read) == len(set(read))


@pytest.mark.parametrize("kind", ["movie", "show"])
def test_staging_a_folder_asks_the_disk_nothing_about_a_listed_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """A listing says what each name is: asking again, file by file, is thousands of calls for nothing."""
    folder, disk_cfg, category = _staged_folder(tmp_path, kind)
    asked: list[str] = []
    stat = os.stat

    def counted(path: object, *args: object, **kwargs: object) -> os.stat_result:
        """Note the name asked about, then answer.

        Args:
            path: The file asked about.
            *args: Passed on.
            **kwargs: Passed on.

        Returns:
            Its status.
        """
        asked.append(os.path.basename(str(path)))
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", counted)

    assert scan_and_stage_dir(_make_db(), folder, disk_cfg, category, kind, now_s=1000) is not None

    assert [name for name in asked if name.endswith((".mkv", ".jpg"))] == []

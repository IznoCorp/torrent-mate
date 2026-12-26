"""product-intent § 7: the library repair commands journal what they delete and overwrite.

``library-rescrape``, ``library-validate --fix`` and ``library-fix-nfo`` run on one tmp library,
first dry (the journal stays empty), then for real (one row per act). Providers are mocked.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.indexer.destructive_journal import AppDestructionJournal, list_recent
from personalscraper.verify.library_checks import validate_library
from tests.commands._e2e_helpers import (
    _make_minimal_show_details,
    make_synthetic_db,
    make_test_config_with_db,
    mock_tmdb_client,
    mock_tvdb_client,
    run_cli,
)

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"

_EPISODE_NFO = (
    "<episodedetails><title>One</title><season>1</season><episode>1</episode>"
    '<uniqueid type="tvdb">1</uniqueid></episodedetails>\n'
)


def _add_item(db_path: Path, kind: str, title: str, category_id: str, media_dir: Path) -> int:
    """Index one medium with its ``dispatch_path`` and return its id."""
    conn = sqlite3.connect(db_path)
    try:
        item_id = conn.execute(
            "INSERT INTO media_item (kind, title, title_sort, category_id, date_created, date_modified) "
            "VALUES (?, ?, ?, ?, 1, 1)",
            (kind, title, title, category_id),
        ).lastrowid
        conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)",
            (item_id, str(media_dir)),
        )
        conn.commit()
    finally:
        conn.close()
    assert item_id is not None
    return item_id


def test_library_repair_commands_journal_their_deletions_and_overwrites(tmp_path, test_config, monkeypatch) -> None:
    """A dry run writes no row; a real run writes one row per file deleted or written over."""
    (tmp_path / ".data").mkdir(exist_ok=True)
    mock_tmdb_client(monkeypatch)
    tvdb = mock_tvdb_client(monkeypatch)
    # The stored TVDB id must return the folder's own show, or the rescrape writes nothing (row 929).
    tvdb.get_series.return_value = _make_minimal_show_details(title="Show")
    tvdb.get_series_episodes.return_value = SeasonDetails(
        provider="tvdb",
        tv_id="121361",
        season_number=1,
        episodes=[
            EpisodeInfo(episode_number=n, title=t, overview="", season_number=1, external_ids={"tvdb": str(900 + n)})
            for n, t in ((1, "One"), (2, "Two"))
        ],
    )
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path)

    show = tmp_path / "drive_a" / "cat_tv_shows" / "Show (2008)"
    season = show / "Saison 01"
    season.mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><title>Show</title><uniqueid type="tvdb">121361</uniqueid></tvshow>')
    (show / "poster.jpg").write_bytes(b"x")
    (show / "extra.mkv").write_bytes(b"x")  # not named like an episode: makes the rename pass run
    (season / "Show.S01E01.mkv").write_bytes(b"x")
    (season / "Show.S01E01.nfo").write_text(_EPISODE_NFO)
    (season / "Show.S01E01-thumb.jpg").write_bytes(b"x")
    (season / "S01E02 - Two.mkv").write_bytes(b"x")
    (season / "S01E02 - Two.nfo").write_bytes(b"")
    (show / "Subs").mkdir()
    film = tmp_path / "drive_a" / "cat_movies" / "Film (2020)"
    film.mkdir(parents=True)
    (film / "Film.nfo").write_text("<movie><title>Film</title></movie>\nhttps://www.themoviedb.org/movie/1\n")
    (film / "Film.nfo.bak").write_text("an older backup")
    show_id = _add_item(db_path, "show", "Show", "tv_shows", show)
    _add_item(db_path, "movie", "Film", "movies", film)

    def run_all(apply: bool) -> None:
        with patch(_PATCH_LOAD_CONFIG, return_value=config):
            rescrape = ["library-rescrape", "--item-id", str(show_id), *([] if apply else ["--dry-run"])]
            result = run_cli(rescrape)
            assert result.exit_code == 0, result.output
            validate_library(
                config,
                fix=True,
                apply=apply,
                journal=AppDestructionJournal(config.app_db_path),
                only=frozenset({"no_empty_dirs"}),
            )
            result = run_cli(["library-fix-nfo", "--db", str(db_path), *(["--apply"] if apply else [])])
            assert result.exit_code == 0, result.output

    run_all(apply=False)
    assert list_recent(config.app_db_path) == []

    run_all(apply=True)

    assert sorted((str(r["op"]), str(r["path"]), str(r["actor"])) for r in list_recent(config.app_db_path)) == sorted(
        (op, str(path), "maintenance")
        for op, path in (
            # The rescrape journals its intent before each overwrite, then the act: two rows a sheet.
            ("metadata-refresh", show / "tvshow.nfo"),
            ("metadata-refresh", show / "tvshow.nfo"),
            ("metadata-refresh", season / "S01E02 - Two.nfo"),
            ("metadata-refresh", season / "S01E02 - Two.nfo"),
            # The renamed episode's NFO was kept under its new name first: writing it again overwrites it.
            ("metadata-refresh", season / "S01E01 - One.nfo"),
            ("metadata-refresh", season / "S01E01 - One.nfo"),
            ("delete", season / "Show.S01E01.nfo"),
            ("delete", season / "Show.S01E01-thumb.jpg"),
            ("move", season / "Show.S01E01.mkv"),
            ("delete", show / "Subs"),
            ("metadata-refresh", film / "Film.nfo"),
            ("metadata-refresh", film / "Film.nfo.bak"),
        )
    )


def test_library_repair_commands_journal_their_renames_and_moves(tmp_path, test_config, monkeypatch) -> None:
    """A real run writes one ``move`` row per file or folder renamed; a dry run or a rename left undone writes none."""
    (tmp_path / ".data").mkdir(exist_ok=True)
    mock_tmdb_client(monkeypatch)
    tvdb = mock_tvdb_client(monkeypatch)
    # The stored TVDB id must return the folder's own show, or the rescrape writes nothing (row 929).
    tvdb.get_series.return_value = _make_minimal_show_details(title="Show")
    tvdb.get_series_episodes.return_value = SeasonDetails(
        provider="tvdb",
        tv_id="121361",
        season_number=1,
        episodes=[
            EpisodeInfo(episode_number=n, title=t, overview="", season_number=1, external_ids={"tvdb": str(900 + n)})
            for n, t in ((1, "One"), (2, "Two"))
        ],
    )
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path)

    show = tmp_path / "drive_a" / "cat_tv_shows" / "Show (2008)"
    season = show / "Saison 01"
    season.mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><title>Show</title><uniqueid type="tvdb">121361</uniqueid></tvshow>')
    (show / "poster.jpg").write_bytes(b"x")
    (show / "extra.mkv").write_bytes(b"x")  # not named like an episode: makes the rename pass run
    (show / "Show.S01E01.mkv").write_bytes(b"x")
    (show / "Show.S01E01.fr.srt").write_bytes(b"x")
    (season / "Show.S01E02.mkv").write_bytes(b"x")  # its destination is taken: left where it is
    (season / "S01E02 - Two.mkv").write_bytes(b"x")
    movies = tmp_path / "drive_a" / "cat_movies"
    misnamed = movies / "Film.2020"
    misnamed.mkdir(parents=True)
    (misnamed / "Film.nfo").write_text("<movie><title>Film</title><year>2020</year></movie>")
    other = movies / "Other (2019)"
    other.mkdir()
    (other / "Other?.txt").write_bytes(b"x")
    show_id = _add_item(db_path, "show", "Show", "tv_shows", show)

    def run_all(apply: bool) -> None:
        with patch(_PATCH_LOAD_CONFIG, return_value=config):
            rescrape = ["library-rescrape", "--item-id", str(show_id), *([] if apply else ["--dry-run"])]
            result = run_cli(rescrape)
            assert result.exit_code == 0, result.output
            validate_library(
                config,
                fix=True,
                apply=apply,
                journal=AppDestructionJournal(config.app_db_path),
                only=frozenset({"dir_naming", "ntfs_safe_names"}),
            )

    run_all(apply=False)
    assert list_recent(config.app_db_path) == []

    run_all(apply=True)

    moves = [r for r in list_recent(config.app_db_path) if r["op"] == "move"]
    assert sorted((str(r["path"]), str(r["detail"]), str(r["actor"])) for r in moves) == sorted(
        (str(old), f"{command}: {old} -> {new}", "maintenance")
        for command, old, new in (
            ("library-rescrape", show / "Show.S01E01.mkv", season / "S01E01 - One.mkv"),
            ("library-rescrape", show / "Show.S01E01.fr.srt", season / "S01E01 - One.fr.srt"),
            ("library-validate", misnamed, movies / "Film (2020)"),
            ("library-validate", other / "Other?.txt", other / "Other.txt"),
        )
    )


def _show_needing_repair(tmp_path: Path, test_config, monkeypatch) -> tuple[object, Path, int]:
    """Index one show whose NFOs, sidecars and episode names a real rescrape repairs, providers mocked.

    Args:
        tmp_path: The test's directory.
        test_config: The base test configuration.
        monkeypatch: Pytest's monkeypatch, for the provider mocks.

    Returns:
        The configuration, the library database and the show's item id.
    """
    (tmp_path / ".data").mkdir(exist_ok=True)
    mock_tmdb_client(monkeypatch)
    tvdb = mock_tvdb_client(monkeypatch)
    # The stored TVDB id must return the folder's own show, or the rescrape writes nothing (row 929).
    tvdb.get_series.return_value = _make_minimal_show_details(title="Show")
    tvdb.get_series_episodes.return_value = SeasonDetails(
        provider="tvdb",
        tv_id="121361",
        season_number=1,
        episodes=[
            EpisodeInfo(episode_number=n, title=t, overview="", season_number=1, external_ids={"tvdb": str(900 + n)})
            for n, t in ((1, "One"), (2, "Two"))
        ],
    )
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path)
    show = tmp_path / "drive_a" / "cat_tv_shows" / "Show (2008)"
    season = show / "Saison 01"
    season.mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><title>Show</title><uniqueid type="tvdb">121361</uniqueid></tvshow>')
    (show / "poster.jpg").write_bytes(b"x")
    (show / "extra.mkv").write_bytes(b"x")  # not named like an episode: makes the rename pass run
    (season / "Show.S01E01.mkv").write_bytes(b"x")
    (season / "Show.S01E01.nfo").write_text(_EPISODE_NFO)
    (season / "S01E02 - Two.mkv").write_bytes(b"x")
    (season / "S01E02 - Two.nfo").write_bytes(b"")
    return config, db_path, _add_item(db_path, "show", "Show", "tv_shows", show)


def test_library_rescrape_journals_the_runs_uid(tmp_path, test_config, monkeypatch) -> None:
    """A rescrape the runner launched journals its NFO overwrites, sidecar deletions and moves under the run's uid."""
    config, db_path, show_id = _show_needing_repair(tmp_path, test_config, monkeypatch)
    monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", "rescraperun")

    with patch(_PATCH_LOAD_CONFIG, return_value=config):
        result = run_cli(["library-rescrape", "--item-id", str(show_id)])

    assert result.exit_code == 0, result.output
    rows = list_recent(config.app_db_path)
    assert {str(r["op"]) for r in rows} == {"metadata-refresh", "delete", "move"}
    assert {(r["actor"], r["run_uid"]) for r in rows} == {("maintenance", "rescraperun")}


def test_library_rescrape_outside_a_run_journals_no_uid(tmp_path, test_config, monkeypatch) -> None:
    """A rescrape typed by hand journals its rows under no run uid rather than a phantom one."""
    config, db_path, show_id = _show_needing_repair(tmp_path, test_config, monkeypatch)
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)

    with patch(_PATCH_LOAD_CONFIG, return_value=config):
        result = run_cli(["library-rescrape", "--item-id", str(show_id)])

    assert result.exit_code == 0, result.output
    rows = list_recent(config.app_db_path)
    assert {str(r["op"]) for r in rows} == {"metadata-refresh", "delete", "move"}
    assert {r["run_uid"] for r in rows} == {None}
